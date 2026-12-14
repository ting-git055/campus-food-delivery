"""Stdlib-only HTTP server for the campus ordering / delivery test system.

Run:
    python -m sut.server --port 8800 --db data/campus.db

The API is intentionally small, but it models the real business flow:
student places an order -> shop accepts / prepares / marks ready (or the
external merchant's rider arrives at the gate) -> campus runner picks it up
and brings it to the dorm building -> the building's dorm deliverer brings it
to the door and verifies the student's pickup code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import traceback
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import db as dbmod

VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_BODY_BYTES = 1024 * 1024
SESSION_DAYS = 7
PHONE_RE = re.compile(r"1\d{10}")


# ---------------------------------------------------------------------------
# Errors / helpers
# ---------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status: int, code: int, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class _IdemReplay(Exception):
    def __init__(self, data):
        super().__init__("idempotent replay")
        self.data = data


def _future_iso(days: int = SESSION_DAYS) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _request_hash(endpoint: str, body) -> str:
    return hashlib.sha256((endpoint + "\n" + _canonical(body)).encode("utf-8")).hexdigest()


class Api:
    def __init__(self, db_path: str | os.PathLike[str], quiet: bool = False):
        self.db_path = str(db_path)
        self.quiet = quiet

    # ------------------------------------------------------------------
    # small utilities
    # ------------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        return dbmod.connect(self.db_path)

    def _now(self) -> str:
        return dbmod.now_iso()

    @staticmethod
    def _public_user(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "phone": row["phone"],
            "name": row["name"],
            "role": row["role"],
            "shop_id": row["shop_id"],
            "building_id": row["building_id"],
        }

    def _tx(self, fn):
        """Run ``fn(conn)`` in a BEGIN IMMEDIATE transaction."""
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(conn)
            except _IdemReplay as replay:
                conn.execute("ROLLBACK")
                return replay.data
            except Exception:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return result
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    @staticmethod
    def _int(value, field: str, lo: int | None = None, hi: int | None = None) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ApiError(400, 1001, f"{field} 必须是整数")
        if lo is not None and value < lo:
            raise ApiError(400, 1001, f"{field} 不能小于 {lo}")
        if hi is not None and value > hi:
            raise ApiError(400, 1001, f"{field} 不能大于 {hi}")
        return value

    @staticmethod
    def _str(value, field: str, min_len: int, max_len: int, *, strip: bool = True) -> str:
        if not isinstance(value, str):
            raise ApiError(400, 1001, f"{field} 必须是字符串")
        if strip:
            value = value.strip()
        if len(value) < min_len:
            raise ApiError(400, 1001, f"{field} 不能为空")
        if len(value) > max_len:
            raise ApiError(400, 1001, f"{field} 长度不能超过 {max_len}")
        return value

    @staticmethod
    def _q_str(query: dict, name: str, default: str | None = None) -> str | None:
        values = query.get(name)
        return values[0] if values else default

    @staticmethod
    def _q_int(query: dict, name: str, default: int, lo: int, hi: int) -> int:
        values = query.get(name)
        if not values:
            return default
        try:
            value = int(values[0])
        except (TypeError, ValueError):
            raise ApiError(400, 1001, f"{name} 必须是整数")
        if value < lo or value > hi:
            raise ApiError(400, 1001, f"{name} 超出范围（{lo}-{hi}）")
        return value

    @staticmethod
    def _idem_header(value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if len(value) > 100:
            raise ApiError(400, 1001, "Idempotency-Key 长度不能超过 100")
        return value

    def _idem_check(self, conn: sqlite3.Connection, user_id: int, endpoint: str, key: str | None, body) -> None:
        if not key:
            return
        req_hash = _request_hash(endpoint, body)
        row = conn.execute(
            "SELECT request_hash, response_json FROM idempotency_keys "
            "WHERE user_id = ? AND endpoint = ? AND key = ?",
            (user_id, endpoint, key),
        ).fetchone()
        if row is None:
            return
        if row["request_hash"] != req_hash:
            raise ApiError(409, 1008, "幂等键已被使用，但本次请求内容与首次不一致")
        raise _IdemReplay(json.loads(row["response_json"]))

    def _idem_store(self, conn: sqlite3.Connection, user_id: int, endpoint: str, key: str | None, body, data) -> None:
        if not key:
            return
        conn.execute(
            "INSERT INTO idempotency_keys (user_id, endpoint, key, request_hash, response_json, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (user_id, endpoint, key, _request_hash(endpoint, body), json.dumps(data, ensure_ascii=False), self._now()),
        )

    # ------------------------------------------------------------------
    # auth
    # ------------------------------------------------------------------
    def authenticate(self, headers) -> dict:
        raw = headers.get("Authorization") or ""
        match = re.fullmatch(r"Bearer\s+(\S+)", raw.strip())
        if not match:
            raise ApiError(401, 1002, "未登录或登录已过期")
        token = match.group(1)
        with closing(self._conn()) as conn:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token = ? AND s.expires_at > ?",
                (token, self._now()),
            ).fetchone()
        if row is None:
            raise ApiError(401, 1002, "未登录或登录已过期")
        user = self._public_user(row)
        user["_session_token"] = token
        return user

    # ------------------------------------------------------------------
    # HTTP dispatch
    # ------------------------------------------------------------------
    def dispatch(self, method: str, path: str, query: dict, body, headers):
        path = path.rstrip("/") or "/"
        for route_method, pattern, handler_name, need_auth in ROUTES:
            if route_method != method:
                continue
            match = pattern.fullmatch(path)
            if not match:
                continue
            user = self.authenticate(headers) if need_auth else None
            idem = self._idem_header(headers.get("Idempotency-Key"))
            handler = getattr(self, handler_name)
            return handler(user, match.groups(), query, body, idem)

        for route_method, pattern, _handler_name, _need_auth in ROUTES:
            if pattern.fullmatch(path):
                raise ApiError(405, 1005, f"{method} 方法不支持，请使用 {route_method}")
        raise ApiError(404, 1004, "接口不存在")

    # ------------------------------------------------------------------
    # health / auth endpoints
    # ------------------------------------------------------------------
    def health(self, user, params, query, body, idem):
        return {"status": "ok", "version": VERSION, "time": self._now(), "database": "sqlite"}

    def register(self, user, params, query, body, idem):
        body = body or {}
        phone = self._str(body.get("phone"), "手机号", 1, 20)
        if not PHONE_RE.fullmatch(phone):
            raise ApiError(400, 1001, "手机号格式不正确，应为 11 位数字")
        password = self._str(body.get("password"), "密码", 6, 20, strip=False)
        name = self._str(body.get("name"), "姓名", 1, 20)
        # NOTE: role is deliberately not read from the request. New accounts
        # are always students; staff accounts are provisioned by the platform.
        with closing(self._conn()) as conn:
            exists = conn.execute("SELECT 1 FROM users WHERE phone = ?", (phone,)).fetchone()
            if exists:
                raise ApiError(409, 1005, "手机号已注册")
            try:
                cur = conn.execute(
                    "INSERT INTO users (phone, password_hash, name, role, shop_id, building_id, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (phone, dbmod.hash_password(password), name, "STUDENT", None, None, self._now()),
                )
                row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            except sqlite3.IntegrityError:
                raise ApiError(409, 1005, "手机号已注册")
        return self._public_user(row)

    def login(self, user, params, query, body, idem):
        body = body or {}
        phone = self._str(body.get("phone"), "手机号", 1, 20)
        password = self._str(body.get("password"), "密码", 1, 50, strip=False)
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
            if row is None or not dbmod.verify_password(password, row["password_hash"]):
                raise ApiError(401, 1002, "手机号或密码错误")
            token = secrets.token_urlsafe(32)
            conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                (token, row["id"], self._now(), _future_iso()),
            )
        return {"token": token, "user": self._public_user(row)}

    def logout(self, user, params, query, body, idem):
        token = user.get("_session_token")
        with closing(self._conn()) as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        return {"logged_out": True}

    def me(self, user, params, query, body, idem):
        return {k: v for k, v in user.items() if k != "_session_token"}

    # ------------------------------------------------------------------
    # catalog
    # ------------------------------------------------------------------
    def list_shops(self, user, params, query, body, idem):
        shop_type = self._q_str(query, "type")
        if shop_type is not None and shop_type not in ("CANTEEN", "MERCHANT"):
            raise ApiError(400, 1001, "type 只能是 CANTEEN 或 MERCHANT")
        with closing(self._conn()) as conn:
            if shop_type:
                rows = conn.execute("SELECT * FROM shops WHERE type = ? ORDER BY id", (shop_type,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM shops ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def get_shop(self, user, params, query, body, idem):
        shop_id = int(params[0])
        with closing(self._conn()) as conn:
            shop = conn.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()
            if shop is None:
                raise ApiError(404, 1004, "店铺不存在")
            if user["role"] == "STUDENT":
                dishes = conn.execute(
                    "SELECT * FROM dishes WHERE shop_id = ? AND status = 'ON' ORDER BY id", (shop_id,)
                ).fetchall()
            else:
                dishes = conn.execute("SELECT * FROM dishes WHERE shop_id = ? ORDER BY id", (shop_id,)).fetchall()
        return {"shop": dict(shop), "dishes": [dict(d) for d in dishes]}

    def list_buildings(self, user, params, query, body, idem):
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT * FROM buildings ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # order creation / payment / cancellation
    # ------------------------------------------------------------------
    def create_order(self, user, params, query, body, idem):
        if user["role"] != "STUDENT":
            raise ApiError(403, 1003, "只有学生账号可以下单")
        body = body or {}
        endpoint = "POST /api/orders"

        def work(conn: sqlite3.Connection):
            self._idem_check(conn, user["id"], endpoint, idem, body)

            shop_id = self._int(body.get("shop_id"), "shop_id")
            raw_items = body.get("items")
            if not isinstance(raw_items, list) or not raw_items:
                raise ApiError(400, 1001, "items 不能为空")
            if len(raw_items) > 30:
                raise ApiError(400, 1001, "单个订单最多 30 个菜品条目")
            merged: dict[int, int] = {}
            for idx, raw_item in enumerate(raw_items):
                if not isinstance(raw_item, dict):
                    raise ApiError(400, 1001, f"items[{idx}] 必须是对象")
                dish_id = self._int(raw_item.get("dish_id"), f"items[{idx}].dish_id")
                qty = self._int(raw_item.get("qty"), f"items[{idx}].qty", 1, 99)
                merged[dish_id] = merged.get(dish_id, 0) + qty
                if merged[dish_id] > 99:
                    raise ApiError(400, 1001, f"菜品 {dish_id} 的数量不能超过 99")
            if len(merged) > 20:
                raise ApiError(400, 1001, "单个订单最多包含 20 种菜品")

            building_id = self._int(body.get("building_id"), "building_id")
            room = self._str(body.get("room"), "room", 1, 30)
            note = body.get("note", "")
            if note is None:
                note = ""
            note = self._str(note, "note", 0, 100)
            contact_phone = body.get("contact_phone", user["phone"])
            contact_phone = self._str(contact_phone, "contact_phone", 1, 20)
            if not PHONE_RE.fullmatch(contact_phone):
                raise ApiError(400, 1001, "contact_phone 格式不正确")

            shop = conn.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()
            if shop is None:
                raise ApiError(404, 1004, "店铺不存在")
            if shop["status"] != "OPEN":
                raise ApiError(409, 1005, "店铺休息中，暂不接单")
            building = conn.execute("SELECT * FROM buildings WHERE id = ?", (building_id,)).fetchone()
            if building is None:
                raise ApiError(400, 1001, "宿舍楼不存在")

            subtotal = 0
            lines = []
            for dish_id, qty in merged.items():
                dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
                if dish is None or dish["shop_id"] != shop_id:
                    raise ApiError(400, 1001, "菜品不存在或不属于该店铺")
                if dish["status"] != "ON":
                    raise ApiError(400, 1001, f"菜品「{dish['name']}」已下架")
                cur = conn.execute(
                    "UPDATE dishes SET stock = stock - ? WHERE id = ? AND status = 'ON' AND stock >= ?",
                    (qty, dish_id, qty),
                )
                if cur.rowcount != 1:
                    raise ApiError(409, 1006, f"菜品「{dish['name']}」库存不足")
                line_subtotal = dish["price_cents"] * qty
                subtotal += line_subtotal
                lines.append((dish_id, dish["name"], dish["price_cents"], qty, line_subtotal))

            if subtotal < shop["min_order_cents"]:
                raise ApiError(
                    400,
                    1001,
                    f"未达到起送价 {shop['min_order_cents'] / 100:.2f} 元",
                )

            delivery_fee = shop["delivery_fee_cents"]
            total = subtotal + delivery_fee
            now = self._now()
            order_no = "CF" + datetime.now(timezone.utc).strftime("%y%m%d%H%M%S") + secrets.token_hex(2).upper()
            pickup_code = f"{1000 + secrets.randbelow(9000)}"
            cur = conn.execute(
                "INSERT INTO orders (order_no, student_id, shop_id, building_id, room, contact_phone, note, "
                "status, subtotal_cents, delivery_fee_cents, total_cents, pickup_code, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    order_no,
                    user["id"],
                    shop_id,
                    building_id,
                    room,
                    contact_phone,
                    note,
                    "PENDING_PAYMENT",
                    subtotal,
                    delivery_fee,
                    total,
                    pickup_code,
                    now,
                ),
            )
            order_id = cur.lastrowid
            conn.executemany(
                "INSERT INTO order_items (order_id, dish_id, dish_name, unit_price_cents, qty, subtotal_cents) "
                "VALUES (?,?,?,?,?,?)",
                [(order_id, *line) for line in lines],
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, None, "PENDING_PAYMENT", user["id"], "STUDENT", "用户提交订单", now),
            )
            data = self._order_detail(conn, order_id, user)
            self._idem_store(conn, user["id"], endpoint, idem, body, data)
            return data

        return self._tx(work)

    def pay_order(self, user, params, query, body, idem):
        if user["role"] != "STUDENT":
            raise ApiError(403, 1003, "只有学生账号可以支付")
        order_id = int(params[0])
        body = body or {}
        endpoint = f"POST /api/orders/{order_id}/pay"

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if order["student_id"] != user["id"]:
                raise ApiError(403, 1003, "无权操作该订单")
            self._idem_check(conn, user["id"], endpoint, idem, body)
            if order["status"] != "PENDING_PAYMENT":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许支付")
            now = self._now()
            conn.execute(
                "UPDATE orders SET status = 'PAID', paid_at = ? WHERE id = ? AND status = 'PENDING_PAYMENT'",
                (now, order_id),
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "PENDING_PAYMENT", "PAID", user["id"], "STUDENT", "模拟支付成功", now),
            )
            data = self._order_detail(conn, order_id, user)
            self._idem_store(conn, user["id"], endpoint, idem, body, data)
            return data

        return self._tx(work)

    def cancel_order(self, user, params, query, body, idem):
        if user["role"] != "STUDENT":
            raise ApiError(403, 1003, "只有学生账号可以取消自己的订单")
        order_id = int(params[0])
        body = body or {}
        reason = body.get("reason", "")
        if reason is None:
            reason = ""
        reason = self._str(reason, "reason", 0, 100)

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if order["student_id"] != user["id"]:
                raise ApiError(403, 1003, "无权操作该订单")
            if order["status"] not in ("PENDING_PAYMENT", "PAID"):
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许取消")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'CANCELLED', cancelled_at = ?, cancel_reason = ? "
                "WHERE id = ? AND status IN ('PENDING_PAYMENT','PAID')",
                (now, reason, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            items = conn.execute("SELECT dish_id, qty FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
            for item in items:
                conn.execute("UPDATE dishes SET stock = stock + ? WHERE id = ?", (item["qty"], item["dish_id"]))
            note = "用户取消订单" + ("，模拟退款已发起" if order["status"] == "PAID" else "")
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, order["status"], "CANCELLED", user["id"], "STUDENT", note, now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    # ------------------------------------------------------------------
    # shop-side state transitions
    # ------------------------------------------------------------------
    def _shop_order(self, conn: sqlite3.Connection, order_id: int, user: dict, allowed_types) -> sqlite3.Row:
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            raise ApiError(404, 1004, "订单不存在")
        if user["role"] not in allowed_types:
            raise ApiError(403, 1003, "当前角色无权执行该操作")
        if user["shop_id"] != order["shop_id"]:
            raise ApiError(403, 1003, "无权操作其他店铺的订单")
        return order

    def accept_order(self, user, params, query, body, idem):
        order_id = int(params[0])

        def work(conn: sqlite3.Connection):
            order = self._shop_order(conn, order_id, user, ("CANTEEN", "MERCHANT"))
            if order["status"] != "PAID":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许接单")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'ACCEPTED', accepted_at = ? WHERE id = ? AND status = 'PAID'",
                (now, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "PAID", "ACCEPTED", user["id"], user["role"], "店铺已接单", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    def ready_order(self, user, params, query, body, idem):
        order_id = int(params[0])
        if user["role"] != "CANTEEN":
            raise ApiError(403, 1003, "只有食堂窗口可以操作出餐")
        with closing(self._conn()) as conn:
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if user["shop_id"] != order["shop_id"]:
                raise ApiError(403, 1003, "无权操作其他店铺的订单")

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order["status"] != "ACCEPTED":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许出餐")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'READY_FOR_PICKUP', ready_at = ? WHERE id = ? AND status = 'ACCEPTED'",
                (now, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            conn.execute(
                "INSERT INTO delivery_tasks (order_id, stage, building_id, status, created_at) VALUES (?,?,?,?,?)",
                (order_id, "CAMPUS", None, "OPEN", now),
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "ACCEPTED", "READY_FOR_PICKUP", user["id"], "CANTEEN", "窗口已出餐，等待校内配送员取餐", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    def arrive_gate(self, user, params, query, body, idem):
        order_id = int(params[0])
        if user["role"] != "MERCHANT":
            raise ApiError(403, 1003, "只有校外商家可以操作到校门")
        with closing(self._conn()) as conn:
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if user["shop_id"] != order["shop_id"]:
                raise ApiError(403, 1003, "无权操作其他店铺的订单")

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order["status"] != "ACCEPTED":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许到校门操作")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'READY_FOR_PICKUP', ready_at = ? WHERE id = ? AND status = 'ACCEPTED'",
                (now, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            conn.execute(
                "INSERT INTO delivery_tasks (order_id, stage, building_id, status, created_at) VALUES (?,?,?,?,?)",
                (order_id, "CAMPUS", None, "OPEN", now),
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    order_id,
                    "ACCEPTED",
                    "READY_FOR_PICKUP",
                    user["id"],
                    "MERCHANT",
                    "商家骑手已送达校门口，等待校内配送员取货",
                    now,
                ),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    # ------------------------------------------------------------------
    # runner endpoints
    # ------------------------------------------------------------------
    def _task_query(self) -> str:
        return (
            "SELECT t.id AS task_id, t.stage, t.status AS task_status, t.assignee_id, "
            "t.created_at AS task_created_at, t.claimed_at, t.completed_at, "
            "o.id AS order_id, o.order_no, o.status AS order_status, o.room, o.contact_phone, "
            "o.total_cents, o.student_id, o.shop_id, o.building_id, "
            "s.name AS shop_name, s.type AS shop_type, s.location AS shop_location, "
            "b.name AS building_name, b.zone AS building_zone, u.name AS student_name, "
            "(SELECT COALESCE(SUM(oi.qty),0) FROM order_items oi WHERE oi.order_id = o.id) AS items_count "
            "FROM delivery_tasks t "
            "JOIN orders o ON o.id = t.order_id "
            "JOIN shops s ON s.id = o.shop_id "
            "JOIN buildings b ON b.id = o.building_id "
            "JOIN users u ON u.id = o.student_id "
        )

    @staticmethod
    def _task_view(row: sqlite3.Row, include_contact: bool) -> dict:
        data = {
            "task_id": row["task_id"],
            "stage": row["stage"],
            "task_status": row["task_status"],
            "assignee_id": row["assignee_id"],
            "order_id": row["order_id"],
            "order_no": row["order_no"],
            "order_status": row["order_status"],
            "shop": {
                "id": row["shop_id"],
                "name": row["shop_name"],
                "type": row["shop_type"],
                "location": row["shop_location"],
            },
            "building": {
                "id": row["building_id"],
                "name": row["building_name"],
                "zone": row["building_zone"],
            },
            "items_count": row["items_count"],
            "total_cents": row["total_cents"],
            "created_at": row["task_created_at"],
            "claimed_at": row["claimed_at"],
            "completed_at": row["completed_at"],
        }
        if include_contact:
            data.update(
                room=row["room"],
                contact_phone=row["contact_phone"],
                student_name=row["student_name"],
            )
        return data

    def _task_list(self, stage: str, user: dict, query: dict) -> dict:
        scope = self._q_str(query, "scope", "open")
        if scope not in ("open", "mine", "done"):
            raise ApiError(400, 1001, "scope 只能是 open、mine 或 done")
        base = self._task_query() + "WHERE t.stage = ? "
        if stage == "CAMPUS":
            if scope == "open":
                sql = base + "AND t.status = 'OPEN' AND o.status = 'READY_FOR_PICKUP' ORDER BY t.id"
                args = (stage,)
            elif scope == "mine":
                sql = base + "AND t.status = 'CLAIMED' AND t.assignee_id = ? ORDER BY t.id DESC"
                args = (stage, user["id"])
            else:
                sql = base + "AND t.status = 'COMPLETED' AND t.assignee_id = ? ORDER BY t.id DESC LIMIT 20"
                args = (stage, user["id"])
        else:
            building_id = user["building_id"]
            if building_id is None:
                raise ApiError(403, 1003, "当前账号未绑定宿舍楼")
            if scope == "open":
                sql = base + "AND t.building_id = ? AND t.status = 'OPEN' AND o.status = 'AT_BUILDING' ORDER BY t.id"
                args = (stage, building_id)
            elif scope == "mine":
                sql = base + "AND t.building_id = ? AND t.status = 'CLAIMED' AND t.assignee_id = ? ORDER BY t.id DESC"
                args = (stage, building_id, user["id"])
            else:
                sql = (
                    base
                    + "AND t.building_id = ? AND t.status = 'COMPLETED' AND t.assignee_id = ? "
                    "ORDER BY t.id DESC LIMIT 20"
                )
                args = (stage, building_id, user["id"])
        with closing(self._conn()) as conn:
            rows = conn.execute(sql, args).fetchall()
        include_contact = scope != "open"
        return {"items": [self._task_view(row, include_contact) for row in rows], "total": len(rows)}

    def runner_tasks(self, user, params, query, body, idem):
        if user["role"] != "RUNNER":
            raise ApiError(403, 1003, "只有校内配送员可以查看配送任务")
        return self._task_list("CAMPUS", user, query)

    def runner_claim(self, user, params, query, body, idem):
        if user["role"] != "RUNNER":
            raise ApiError(403, 1003, "只有校内配送员可以接取任务")
        order_id = int(params[0])

        def work(conn: sqlite3.Connection):
            task = conn.execute(
                "SELECT t.*, o.status AS order_status FROM delivery_tasks t "
                "JOIN orders o ON o.id = t.order_id "
                "WHERE t.order_id = ? AND t.stage = 'CAMPUS'",
                (order_id,),
            ).fetchone()
            if task is None:
                raise ApiError(404, 1004, "该订单暂无校园配送任务")
            if task["status"] != "OPEN" or task["order_status"] != "READY_FOR_PICKUP":
                raise ApiError(409, 1005, "任务已被接取或当前不可接取")
            now = self._now()
            cur = conn.execute(
                "UPDATE delivery_tasks SET status = 'CLAIMED', assignee_id = ?, claimed_at = ? "
                "WHERE id = ? AND status = 'OPEN'",
                (user["id"], now, task["id"]),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1005, "任务已被其他配送员接取")
            cur = conn.execute(
                "UPDATE orders SET status = 'PICKED_UP', runner_id = ?, picked_up_at = ? "
                "WHERE id = ? AND status = 'READY_FOR_PICKUP'",
                (user["id"], now, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1005, "订单状态已变化，请刷新后重试")
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "READY_FOR_PICKUP", "PICKED_UP", user["id"], "RUNNER", "校内配送员已取餐", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    def runner_deliver(self, user, params, query, body, idem):
        if user["role"] != "RUNNER":
            raise ApiError(403, 1003, "只有校内配送员可以操作配送")
        order_id = int(params[0])

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if order["runner_id"] != user["id"]:
                raise ApiError(403, 1003, "无权操作未指派的订单")
            if order["status"] != "PICKED_UP":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许送达宿舍楼")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'AT_BUILDING', at_building_at = ? "
                "WHERE id = ? AND status = 'PICKED_UP' AND runner_id = ?",
                (now, order_id, user["id"]),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            conn.execute(
                "UPDATE delivery_tasks SET status = 'COMPLETED', completed_at = ? "
                "WHERE order_id = ? AND stage = 'CAMPUS' AND status = 'CLAIMED' AND assignee_id = ?",
                (now, order_id, user["id"]),
            )
            conn.execute(
                "INSERT INTO delivery_tasks (order_id, stage, building_id, status, created_at) VALUES (?,?,?,?,?)",
                (order_id, "DORM", order["building_id"], "OPEN", now),
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "PICKED_UP", "AT_BUILDING", user["id"], "RUNNER", "校内配送员已送达宿舍楼下", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    # ------------------------------------------------------------------
    # dorm deliverer endpoints
    # ------------------------------------------------------------------
    def dorm_tasks(self, user, params, query, body, idem):
        if user["role"] != "DORM":
            raise ApiError(403, 1003, "只有宿舍楼送餐员可以查看楼内任务")
        return self._task_list("DORM", user, query)

    def dorm_claim(self, user, params, query, body, idem):
        if user["role"] != "DORM":
            raise ApiError(403, 1003, "只有宿舍楼送餐员可以接取楼内任务")
        if user["building_id"] is None:
            raise ApiError(403, 1003, "当前账号未绑定宿舍楼")
        order_id = int(params[0])

        def work(conn: sqlite3.Connection):
            task = conn.execute(
                "SELECT t.*, o.status AS order_status FROM delivery_tasks t "
                "JOIN orders o ON o.id = t.order_id "
                "WHERE t.order_id = ? AND t.stage = 'DORM'",
                (order_id,),
            ).fetchone()
            if task is None:
                raise ApiError(404, 1004, "该订单暂无楼内配送任务")
            if task["building_id"] != user["building_id"]:
                raise ApiError(403, 1003, "只能接取本宿舍楼的任务")
            if task["status"] != "OPEN" or task["order_status"] != "AT_BUILDING":
                raise ApiError(409, 1005, "任务已被接取或当前不可接取")
            now = self._now()
            cur = conn.execute(
                "UPDATE delivery_tasks SET status = 'CLAIMED', assignee_id = ?, claimed_at = ? "
                "WHERE id = ? AND status = 'OPEN'",
                (user["id"], now, task["id"]),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1005, "任务已被其他送餐员接取")
            cur = conn.execute(
                "UPDATE orders SET status = 'OUT_FOR_DELIVERY', dorm_id = ?, out_for_delivery_at = ? "
                "WHERE id = ? AND status = 'AT_BUILDING'",
                (user["id"], now, order_id),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1005, "订单状态已变化，请刷新后重试")
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "AT_BUILDING", "OUT_FOR_DELIVERY", user["id"], "DORM", "楼内送餐员已接单", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    def dorm_complete(self, user, params, query, body, idem):
        if user["role"] != "DORM":
            raise ApiError(403, 1003, "只有宿舍楼送餐员可以确认送达")
        order_id = int(params[0])
        body = body or {}
        pickup_code = body.get("pickup_code")
        if not isinstance(pickup_code, str):
            raise ApiError(400, 1001, "pickup_code 必须是字符串")

        def work(conn: sqlite3.Connection):
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if order["dorm_id"] != user["id"]:
                raise ApiError(403, 1003, "无权操作未指派的订单")
            if order["status"] != "OUT_FOR_DELIVERY":
                raise ApiError(409, 1007, f"当前状态 {order['status']} 不允许确认送达")
            if pickup_code.strip() != order["pickup_code"]:
                raise ApiError(400, 1009, "取餐码错误")
            now = self._now()
            cur = conn.execute(
                "UPDATE orders SET status = 'COMPLETED', completed_at = ? "
                "WHERE id = ? AND status = 'OUT_FOR_DELIVERY' AND dorm_id = ?",
                (now, order_id, user["id"]),
            )
            if cur.rowcount != 1:
                raise ApiError(409, 1007, "订单状态已变化，请刷新后重试")
            conn.execute(
                "UPDATE delivery_tasks SET status = 'COMPLETED', completed_at = ? "
                "WHERE order_id = ? AND stage = 'DORM' AND status = 'CLAIMED' AND assignee_id = ?",
                (now, order_id, user["id"]),
            )
            conn.execute(
                "INSERT INTO order_events (order_id, from_status, to_status, actor_id, actor_role, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (order_id, "OUT_FOR_DELIVERY", "COMPLETED", user["id"], "DORM", "已送达宿舍门口，取餐码验证通过", now),
            )
            return self._order_detail(conn, order_id, user)

        return self._tx(work)

    # ------------------------------------------------------------------
    # queries
    # ------------------------------------------------------------------
    def _order_detail(self, conn: sqlite3.Connection, order_id: int, viewer: dict, include_events: bool = True) -> dict:
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        shop = conn.execute("SELECT * FROM shops WHERE id = ?", (order["shop_id"],)).fetchone()
        building = conn.execute("SELECT * FROM buildings WHERE id = ?", (order["building_id"],)).fetchone()
        student = conn.execute("SELECT id, name FROM users WHERE id = ?", (order["student_id"],)).fetchone()
        items = conn.execute(
            "SELECT dish_id, dish_name, unit_price_cents, qty, subtotal_cents FROM order_items "
            "WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
        runner = None
        if order["runner_id"] is not None:
            row = conn.execute("SELECT id, name FROM users WHERE id = ?", (order["runner_id"],)).fetchone()
            runner = dict(row) if row else None
        dorm = None
        if order["dorm_id"] is not None:
            row = conn.execute("SELECT id, name FROM users WHERE id = ?", (order["dorm_id"],)).fetchone()
            dorm = dict(row) if row else None

        data = {
            "id": order["id"],
            "order_no": order["order_no"],
            "student_id": order["student_id"],
            "student_name": student["name"] if student else None,
            "status": order["status"],
            "shop": dict(shop),
            "building": dict(building),
            "room": order["room"],
            "contact_phone": order["contact_phone"],
            "note": order["note"],
            "subtotal_cents": order["subtotal_cents"],
            "delivery_fee_cents": order["delivery_fee_cents"],
            "total_cents": order["total_cents"],
            "items": [dict(item) for item in items],
            "runner": runner,
            "dorm": dorm,
            "created_at": order["created_at"],
            "paid_at": order["paid_at"],
            "accepted_at": order["accepted_at"],
            "ready_at": order["ready_at"],
            "picked_up_at": order["picked_up_at"],
            "at_building_at": order["at_building_at"],
            "out_for_delivery_at": order["out_for_delivery_at"],
            "completed_at": order["completed_at"],
            "cancelled_at": order["cancelled_at"],
            "cancel_reason": order["cancel_reason"],
        }
        if viewer["role"] == "STUDENT" and viewer["id"] == order["student_id"]:
            data["pickup_code"] = order["pickup_code"]
        if include_events:
            events = conn.execute(
                "SELECT from_status, to_status, actor_id, actor_role, note, created_at FROM order_events "
                "WHERE order_id = ? ORDER BY id",
                (order_id,),
            ).fetchall()
            data["events"] = [dict(e) for e in events]
        return data

    def _can_view_order(self, order: sqlite3.Row, user: dict) -> bool:
        if user["role"] == "ADMIN":
            return True
        if user["role"] == "STUDENT":
            return order["student_id"] == user["id"]
        if user["role"] in ("CANTEEN", "MERCHANT"):
            return user["shop_id"] == order["shop_id"]
        if user["role"] == "RUNNER":
            return order["runner_id"] == user["id"]
        if user["role"] == "DORM":
            return order["dorm_id"] == user["id"]
        return False

    def get_order(self, user, params, query, body, idem):
        order_id = int(params[0])
        with closing(self._conn()) as conn:
            order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                raise ApiError(404, 1004, "订单不存在")
            if not self._can_view_order(order, user):
                raise ApiError(403, 1003, "无权查看该订单")
            return self._order_detail(conn, order_id, user)

    def list_orders(self, user, params, query, body, idem):
        status = self._q_str(query, "status")
        if status is not None and status not in dbmod.ORDER_STATUSES:
            raise ApiError(400, 1001, "status 参数不合法")
        page = self._q_int(query, "page", 1, 1, 1_000_000)
        page_size = self._q_int(query, "page_size", 20, 1, 50)

        where = []
        args: list = []
        if user["role"] == "STUDENT":
            where.append("student_id = ?")
            args.append(user["id"])
        elif user["role"] in ("CANTEEN", "MERCHANT"):
            if user["shop_id"] is None:
                raise ApiError(403, 1003, "当前账号未绑定店铺")
            where.append("shop_id = ?")
            args.append(user["shop_id"])
        elif user["role"] == "ADMIN":
            pass
        else:
            raise ApiError(403, 1003, "当前角色无权查看订单列表")
        if status:
            where.append("status = ?")
            args.append(status)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""
        with closing(self._conn()) as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM orders {where_sql}", args).fetchone()[0]
            rows = conn.execute(
                f"SELECT id FROM orders {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, (page - 1) * page_size],
            ).fetchall()
            items = [self._order_detail(conn, row["id"], user, include_events=False) for row in rows]
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def admin_stats(self, user, params, query, body, idem):
        if user["role"] != "ADMIN":
            raise ApiError(403, 1003, "只有管理员可以查看统计数据")
        with closing(self._conn()) as conn:
            counts = {status: 0 for status in dbmod.ORDER_STATUSES}
            for row in conn.execute("SELECT status, COUNT(*) AS c FROM orders GROUP BY status").fetchall():
                counts[row["status"]] = row["c"]
            total = sum(counts.values())
            revenue = conn.execute(
                "SELECT COALESCE(SUM(total_cents), 0) FROM orders WHERE status = 'COMPLETED'"
            ).fetchone()[0]
            completed_rows = conn.execute(
                "SELECT paid_at, completed_at FROM orders WHERE status = 'COMPLETED'"
            ).fetchall()
            durations = [
                dbmod.seconds_between(row["paid_at"], row["completed_at"])
                for row in completed_rows
                if row["paid_at"] and row["completed_at"]
            ]
            durations = [d for d in durations if d is not None]
            avg_delivery = round(sum(durations) / len(durations), 1) if durations else None
            shop_rows = conn.execute(
                "SELECT s.id, s.name, s.type, COUNT(o.id) AS orders, "
                "COALESCE(SUM(CASE WHEN o.status = 'COMPLETED' THEN 1 ELSE 0 END), 0) AS completed_orders, "
                "COALESCE(SUM(CASE WHEN o.status = 'COMPLETED' THEN o.total_cents ELSE 0 END), 0) AS revenue_cents "
                "FROM shops s LEFT JOIN orders o ON o.shop_id = s.id "
                "GROUP BY s.id ORDER BY s.id"
            ).fetchall()
            open_campus = conn.execute(
                "SELECT COUNT(*) FROM delivery_tasks WHERE stage = 'CAMPUS' AND status = 'OPEN'"
            ).fetchone()[0]
            open_dorm = conn.execute(
                "SELECT COUNT(*) FROM delivery_tasks WHERE stage = 'DORM' AND status = 'OPEN'"
            ).fetchone()[0]
        active = total - counts["COMPLETED"] - counts["CANCELLED"]
        return {
            "total_orders": total,
            "active_orders": active,
            "completed_orders": counts["COMPLETED"],
            "cancelled_orders": counts["CANCELLED"],
            "revenue_cents": revenue,
            "avg_delivery_seconds": avg_delivery,
            "status_counts": counts,
            "shop_stats": [dict(row) for row in shop_rows],
            "open_campus_tasks": open_campus,
            "open_dorm_tasks": open_dorm,
            "generated_at": self._now(),
        }

    # ------------------------------------------------------------------
    # static files
    # ------------------------------------------------------------------
    def serve_static(self, handler: "Handler", path: str) -> None:
        path = unquote(path)
        if path == "/":
            rel = "index.html"
        elif path.startswith("/assets/"):
            rel = path[len("/assets/"):]
        elif path == "/favicon.ico":
            handler.send_response(204)
            handler.end_headers()
            return
        else:
            handler._send_json(404, {"code": 1004, "message": "页面不存在", "data": None})
            return
        target = (WEB_DIR / rel).resolve()
        web_root = WEB_DIR.resolve()
        if web_root not in target.parents or not target.is_file():
            handler._send_json(404, {"code": 1004, "message": "页面不存在", "data": None})
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".ico": "image/x-icon",
        }.get(target.suffix, "application/octet-stream")
        data = target.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(data)


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------
def _r(pattern: str) -> re.Pattern:
    return re.compile(pattern)


ROUTES = [
    ("GET", _r(r"/api/health"), "health", False),
    ("POST", _r(r"/api/auth/register"), "register", False),
    ("POST", _r(r"/api/auth/login"), "login", False),
    ("POST", _r(r"/api/auth/logout"), "logout", True),
    ("GET", _r(r"/api/auth/me"), "me", True),
    ("GET", _r(r"/api/shops"), "list_shops", True),
    ("GET", _r(r"/api/shops/(\d+)"), "get_shop", True),
    ("GET", _r(r"/api/buildings"), "list_buildings", True),
    ("POST", _r(r"/api/orders"), "create_order", True),
    ("GET", _r(r"/api/orders"), "list_orders", True),
    ("GET", _r(r"/api/orders/(\d+)"), "get_order", True),
    ("POST", _r(r"/api/orders/(\d+)/pay"), "pay_order", True),
    ("POST", _r(r"/api/orders/(\d+)/cancel"), "cancel_order", True),
    ("POST", _r(r"/api/orders/(\d+)/accept"), "accept_order", True),
    ("POST", _r(r"/api/orders/(\d+)/ready"), "ready_order", True),
    ("POST", _r(r"/api/orders/(\d+)/arrive-gate"), "arrive_gate", True),
    ("GET", _r(r"/api/runner/tasks"), "runner_tasks", True),
    ("POST", _r(r"/api/runner/tasks/(\d+)/claim"), "runner_claim", True),
    ("POST", _r(r"/api/runner/orders/(\d+)/deliver-building"), "runner_deliver", True),
    ("GET", _r(r"/api/dorm/tasks"), "dorm_tasks", True),
    ("POST", _r(r"/api/dorm/tasks/(\d+)/claim"), "dorm_claim", True),
    ("POST", _r(r"/api/dorm/orders/(\d+)/complete"), "dorm_complete", True),
    ("GET", _r(r"/api/admin/stats"), "admin_stats", True),
]


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    api: Api = None  # set on the dynamically-created subclass
    server_version = "CampusFoodTest/1.0"

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Idempotency-Key")

    def _send_json(self, status: int, payload: dict):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle(self, method: str):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            if method == "GET":
                self.api.serve_static(self, parsed.path)
                return
            self._send_json(405, {"code": 1005, "message": "方法不允许", "data": None})
            return

        body = None
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._send_json(400, {"code": 1001, "message": "Content-Length 不合法", "data": None})
                return
            if length > MAX_BODY_BYTES:
                self._send_json(413, {"code": 1001, "message": "请求体过大", "data": None})
                return
            raw = self.rfile.read(length) if length > 0 else b""
            if raw:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(400, {"code": 1001, "message": "请求体不是合法 JSON", "data": None})
                    return
                if not isinstance(body, dict):
                    self._send_json(400, {"code": 1001, "message": "请求体必须是 JSON 对象", "data": None})
                    return
            else:
                body = {}
        query = parse_qs(parsed.query, keep_blank_values=True)
        try:
            data = self.api.dispatch(method, parsed.path, query, body, self.headers)
            self._send_json(200, {"code": 0, "message": "ok", "data": data})
        except ApiError as exc:
            self._send_json(exc.status, {"code": exc.code, "message": exc.message, "data": None})
        except Exception:  # pragma: no cover - defensive
            if not self.api.quiet:
                traceback.print_exc()
            self._send_json(500, {"code": 1500, "message": "服务器内部错误", "data": None})

    def log_message(self, format, *args):  # noqa: A002
        if not self.api.quiet:
            super().log_message(format, *args)


def create_server(host: str, port: int, db_path: str | os.PathLike[str], seed: bool = True, quiet: bool = False):
    dbmod.init_db(db_path, seed=seed)
    api = Api(db_path, quiet=quiet)
    handler_class = type("BoundHandler", (Handler,), {"api": api})
    server = ThreadingHTTPServer((host, port), handler_class)
    server.daemon_threads = True
    return server, api


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Campus food delivery test system")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument("--db", default=str(dbmod.DEFAULT_DB))
    parser.add_argument("--reset", action="store_true", help="delete the database before starting")
    parser.add_argument("--no-seed", action="store_true", help="do not insert demo data into an empty database")
    parser.add_argument("--quiet", action="store_true", help="disable request logging")
    args = parser.parse_args(argv)

    if args.reset:
        db_file = Path(args.db)
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_file) + suffix)
            if candidate.exists():
                candidate.unlink()

    server, _api = create_server(args.host, args.port, args.db, seed=not args.no_seed, quiet=args.quiet)
    print(f"Campus food delivery test system listening on http://{args.host}:{args.port}", flush=True)
    print(f"Demo database: {args.db}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
