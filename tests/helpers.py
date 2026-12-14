from __future__ import annotations

import sqlite3
from pathlib import Path


def ok(response):
    """Assert a successful business response and return its data payload."""
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 0, body
    return body["data"]


def login(api, phone: str, password: str = "123456") -> str:
    response = api.post("/api/auth/login", payload={"phone": phone, "password": password})
    data = ok(response)
    assert data["token"]
    return data["token"]


# ---------------------------------------------------------------------------
# Order building blocks
# ---------------------------------------------------------------------------
def create_order(
    api,
    student_token: str,
    *,
    shop_id: int = 1,
    items=None,
    building_id: int = 1,
    room: str = "305",
    note: str = "",
    contact_phone: str | None = None,
    idem: str | None = None,
):
    if items is None:
        items = [{"dish_id": 101, "qty": 1}]
    body = {
        "shop_id": shop_id,
        "items": items,
        "building_id": building_id,
        "room": room,
        "note": note,
    }
    if contact_phone is not None:
        body["contact_phone"] = contact_phone
    headers = {"Idempotency-Key": idem} if idem else None
    return api.post("/api/orders", token=student_token, payload=body, headers=headers)


def make_order(api, student_token: str, **kwargs) -> dict:
    return ok(create_order(api, student_token, **kwargs))


def get_order(api, token: str, order_id: int) -> dict:
    return ok(api.get(f"/api/orders/{order_id}", token=token))


def pay_order(api, student_token: str, order_id: int, idem: str | None = None) -> dict:
    headers = {"Idempotency-Key": idem} if idem else None
    return ok(api.post(f"/api/orders/{order_id}/pay", token=student_token, headers=headers))


def cancel_order(api, student_token: str, order_id: int, reason: str = "") -> dict:
    return ok(api.post(f"/api/orders/{order_id}/cancel", token=student_token, payload={"reason": reason}))


def accept_order(api, staff_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/orders/{order_id}/accept", token=staff_token))


def ready_order(api, canteen_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/orders/{order_id}/ready", token=canteen_token))


def arrive_gate(api, merchant_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/orders/{order_id}/arrive-gate", token=merchant_token))


def runner_claim(api, runner_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/runner/tasks/{order_id}/claim", token=runner_token))


def runner_deliver(api, runner_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/runner/orders/{order_id}/deliver-building", token=runner_token))


def dorm_claim(api, dorm_token: str, order_id: int) -> dict:
    return ok(api.post(f"/api/dorm/tasks/{order_id}/claim", token=dorm_token))


def dorm_complete(api, dorm_token: str, order_id: int, pickup_code: str) -> dict:
    return ok(
        api.post(
            f"/api/dorm/orders/{order_id}/complete",
            token=dorm_token,
            payload={"pickup_code": pickup_code},
        )
    )


def make_paid_order(api, student_token: str, **kwargs) -> dict:
    order = make_order(api, student_token, **kwargs)
    pay_order(api, student_token, order["id"])
    return get_order(api, student_token, order["id"])


def make_canteen_ready_order(api, student_token: str, canteen_token: str, **kwargs) -> dict:
    order = make_paid_order(api, student_token, **kwargs)
    accept_order(api, canteen_token, order["id"])
    ready_order(api, canteen_token, order["id"])
    return get_order(api, student_token, order["id"])


def make_merchant_ready_order(api, student_token: str, merchant_token: str, **kwargs) -> dict:
    kwargs.setdefault("shop_id", 4)
    kwargs.setdefault("items", [{"dish_id": 401, "qty": 1}])
    order = make_paid_order(api, student_token, **kwargs)
    accept_order(api, merchant_token, order["id"])
    arrive_gate(api, merchant_token, order["id"])
    return get_order(api, student_token, order["id"])


def make_at_building_order(api, student_token: str, canteen_token: str, runner_token: str, **kwargs) -> dict:
    order = make_canteen_ready_order(api, student_token, canteen_token, **kwargs)
    runner_claim(api, runner_token, order["id"])
    runner_deliver(api, runner_token, order["id"])
    return get_order(api, student_token, order["id"])


def make_out_for_delivery_order(
    api, student_token: str, canteen_token: str, runner_token: str, dorm_token: str, **kwargs
) -> dict:
    order = make_at_building_order(api, student_token, canteen_token, runner_token, **kwargs)
    dorm_claim(api, dorm_token, order["id"])
    return get_order(api, student_token, order["id"])


def make_completed_order(
    api, student_token: str, canteen_token: str, runner_token: str, dorm_token: str, **kwargs
) -> dict:
    order = make_out_for_delivery_order(api, student_token, canteen_token, runner_token, dorm_token, **kwargs)
    dorm_complete(api, dorm_token, order["id"], order["pickup_code"])
    return get_order(api, student_token, order["id"])


# ---------------------------------------------------------------------------
# Direct database helpers (for setup and data-consistency assertions)
# ---------------------------------------------------------------------------
def _connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def db_scalar(db_path, sql: str, params=()):
    conn = _connect(db_path)
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def db_rows(db_path, sql: str, params=()):
    conn = _connect(db_path)
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def db_execute(db_path, sql: str, params=()):
    conn = _connect(db_path)
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def dish_stock(server, dish_id: int) -> int:
    return int(db_scalar(server.db_path, "SELECT stock FROM dishes WHERE id = ?", (dish_id,)))
