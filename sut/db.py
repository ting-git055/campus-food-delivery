"""SQLite schema and seed data for the campus food delivery test system.

The runtime deliberately uses only the Python standard library so the project
can be cloned and run without installing any third-party package.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "campus.db"

ROLES = ("STUDENT", "CANTEEN", "MERCHANT", "RUNNER", "DORM", "ADMIN")

# Precomputed hash of the demo password "123456" (salt: campus-food-demo-salt).
# Demo accounts all share this password; registration still hashes per user.
DEMO_PASSWORD_HASH = (
    "pbkdf2$campus-food-demo-salt$"
    "b8c600281fa980b3be8fac4c5e8ca2db7f7ab0e38826cf7b22895a662d134355"
)

ORDER_STATUSES = (
    "PENDING_PAYMENT",
    "PAID",
    "ACCEPTED",
    "READY_FOR_PICKUP",
    "PICKED_UP",
    "AT_BUILDING",
    "OUT_FOR_DELIVERY",
    "COMPLETED",
    "CANCELLED",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('STUDENT','CANTEEN','MERCHANT','RUNNER','DORM','ADMIN')),
    shop_id INTEGER,
    building_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS buildings (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    zone TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shops (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('CANTEEN','MERCHANT')),
    location TEXT NOT NULL,
    min_order_cents INTEGER NOT NULL DEFAULT 0 CHECK (min_order_cents >= 0),
    delivery_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (delivery_fee_cents >= 0),
    status TEXT NOT NULL CHECK (status IN ('OPEN','CLOSED')) DEFAULT 'OPEN'
);

CREATE TABLE IF NOT EXISTS dishes (
    id INTEGER PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES shops(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    stock INTEGER NOT NULL CHECK (stock >= 0),
    status TEXT NOT NULL CHECK (status IN ('ON','OFF')) DEFAULT 'ON'
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL UNIQUE,
    student_id INTEGER NOT NULL REFERENCES users(id),
    shop_id INTEGER NOT NULL REFERENCES shops(id),
    building_id INTEGER NOT NULL REFERENCES buildings(id),
    room TEXT NOT NULL,
    contact_phone TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN (
        'PENDING_PAYMENT','PAID','ACCEPTED','READY_FOR_PICKUP','PICKED_UP',
        'AT_BUILDING','OUT_FOR_DELIVERY','COMPLETED','CANCELLED'
    )),
    subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
    delivery_fee_cents INTEGER NOT NULL CHECK (delivery_fee_cents >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    pickup_code TEXT NOT NULL,
    runner_id INTEGER,
    dorm_id INTEGER,
    cancel_reason TEXT,
    created_at TEXT NOT NULL,
    paid_at TEXT,
    accepted_at TEXT,
    ready_at TEXT,
    picked_up_at TEXT,
    at_building_at TEXT,
    out_for_delivery_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    CHECK (total_cents = subtotal_cents + delivery_fee_cents)
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    dish_id INTEGER NOT NULL,
    dish_name TEXT NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    subtotal_cents INTEGER NOT NULL,
    CHECK (subtotal_cents = unit_price_cents * qty)
);

CREATE TABLE IF NOT EXISTS order_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    from_status TEXT,
    to_status TEXT NOT NULL,
    actor_id INTEGER,
    actor_role TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS delivery_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    stage TEXT NOT NULL CHECK (stage IN ('CAMPUS','DORM')),
    building_id INTEGER,
    status TEXT NOT NULL CHECK (status IN ('OPEN','CLAIMED','COMPLETED')) DEFAULT 'OPEN',
    assignee_id INTEGER,
    created_at TEXT NOT NULL,
    claimed_at TEXT,
    completed_at TEXT,
    UNIQUE (order_id, stage)
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    user_id INTEGER NOT NULL,
    endpoint TEXT NOT NULL,
    key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, endpoint, key)
);

CREATE INDEX IF NOT EXISTS idx_orders_student ON orders(student_id);
CREATE INDEX IF NOT EXISTS idx_orders_shop ON orders(shop_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_tasks_stage_status ON delivery_tasks(stage, status);
CREATE INDEX IF NOT EXISTS idx_events_order ON order_events(order_id);
"""


def now_iso() -> str:
    """Current UTC time as a sortable ISO-8601 string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def seconds_between(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    return max(0.0, (_parse_iso(end) - _parse_iso(start)).total_seconds())


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 50_000)
    return f"pbkdf2${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, expected = stored.split("$", 2)
    except ValueError:
        return False
    if scheme != "pbkdf2":
        return False
    actual = hash_password(password, salt).split("$", 2)[2]
    return secrets.compare_digest(actual, expected)


def connect(db_path: str | os.PathLike[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=20, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init_db(db_path: str | os.PathLike[str], seed: bool = True) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        if seed:
            count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count == 0:
                seed_demo_data(conn)
    finally:
        conn.close()


def seed_demo_data(conn: sqlite3.Connection) -> None:
    now = now_iso()
    buildings = [
        (1, "梅园1号楼", "A区"),
        (2, "梅园2号楼", "A区"),
        (3, "兰园1号楼", "B区"),
    ]
    conn.executemany("INSERT INTO buildings (id, name, zone) VALUES (?,?,?)", buildings)

    shops = [
        # id, name, type, location, min_order_cents, delivery_fee_cents, status
        (1, "一食堂 · 兰州拉面", "CANTEEN", "一食堂一楼 3 号窗口", 0, 150, "OPEN"),
        (2, "一食堂 · 麻辣香锅", "CANTEEN", "一食堂二楼 8 号窗口", 1000, 150, "OPEN"),
        (3, "二食堂 · 自选快餐", "CANTEEN", "二食堂一楼东侧", 0, 150, "OPEN"),
        (4, "校外 · 黄焖鸡米饭", "MERCHANT", "东门校门口（外卖暂存点）", 2000, 200, "OPEN"),
        (5, "校外 · 轻食沙拉", "MERCHANT", "东门校门口（外卖暂存点）", 2500, 200, "OPEN"),
        (6, "二食堂 · 烧烤档", "CANTEEN", "二食堂二楼", 0, 150, "CLOSED"),
    ]
    conn.executemany(
        "INSERT INTO shops (id, name, type, location, min_order_cents, delivery_fee_cents, status) "
        "VALUES (?,?,?,?,?,?,?)",
        shops,
    )

    dishes = [
        # id, shop_id, name, description, price_cents, stock, status
        (101, 1, "牛肉拉面", "招牌清汤", 1500, 50, "ON"),
        (102, 1, "番茄鸡蛋面", "酸甜口", 1300, 50, "ON"),
        (103, 1, "凉拌小菜", "爽口解腻", 300, 100, "ON"),
        (104, 1, "卤蛋", "五香卤蛋", 200, 100, "ON"),
        (105, 1, "牛肉加量", "限时供应", 500, 20, "OFF"),
        (201, 2, "麻辣香锅（小份）", "微辣", 1800, 40, "ON"),
        (202, 2, "麻辣香锅（大份）", "中辣", 2600, 30, "ON"),
        (203, 2, "米饭", "东北大米", 200, 100, "ON"),
        (204, 2, "酸梅汤", "冰镇", 400, 80, "ON"),
        (301, 3, "一荤两素套餐", "每日现炒", 1400, 60, "ON"),
        (302, 3, "两荤一素套餐", "每日现炒", 1600, 60, "ON"),
        (303, 3, "米饭", "东北大米", 100, 200, "ON"),
        (401, 4, "黄焖鸡米饭（小份）", "招牌", 2200, 50, "ON"),
        (402, 4, "黄焖鸡米饭（大份）", "招牌", 2800, 40, "ON"),
        (403, 4, "加青菜", "时令青菜", 300, 100, "ON"),
        (404, 4, "米饭", "东北大米", 200, 100, "ON"),
        (501, 5, "鸡胸肉沙拉", "低脂", 2600, 30, "ON"),
        (502, 5, "牛肉沙拉", "高蛋白", 2900, 30, "ON"),
        (503, 5, "全麦面包", "手工", 400, 60, "ON"),
        (601, 6, "烤串拼盘", "10 串", 1800, 20, "ON"),
        (602, 6, "柠檬水", "冰镇", 500, 50, "ON"),
    ]
    conn.executemany(
        "INSERT INTO dishes (id, shop_id, name, description, price_cents, stock, status) "
        "VALUES (?,?,?,?,?,?,?)",
        dishes,
    )

    users = [
        # id, phone, password, name, role, shop_id, building_id
        (1, "13800000001", "123456", "王小明", "STUDENT", None, None),
        (2, "13800000002", "123456", "李小红", "STUDENT", None, None),
        (3, "13800000003", "123456", "张小刚", "STUDENT", None, None),
        (4, "13900000001", "123456", "兰州拉面窗口", "CANTEEN", 1, None),
        (5, "13900000002", "123456", "麻辣香锅窗口", "CANTEEN", 2, None),
        (6, "13900000003", "123456", "自选快餐窗口", "CANTEEN", 3, None),
        (7, "13900000004", "123456", "黄焖鸡商家", "MERCHANT", 4, None),
        (8, "13900000005", "123456", "轻食沙拉商家", "MERCHANT", 5, None),
        (9, "13700000001", "123456", "校内配送员陈师傅", "RUNNER", None, None),
        (10, "13700000002", "123456", "校内配送员赵师傅", "RUNNER", None, None),
        (11, "13600000001", "123456", "梅园1号楼刘阿姨", "DORM", None, 1),
        (12, "13600000002", "123456", "梅园2号楼孙阿姨", "DORM", None, 2),
        (13, "13600000003", "123456", "兰园1号楼周阿姨", "DORM", None, 3),
        (14, "13500000001", "123456", "平台管理员", "ADMIN", None, None),
        (15, "13600000004", "123456", "梅园1号楼王阿姨", "DORM", None, 1),
    ]
    for uid, phone, _password, name, role, shop_id, building_id in users:
        conn.execute(
            "INSERT INTO users (id, phone, password_hash, name, role, shop_id, building_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (uid, phone, DEMO_PASSWORD_HASH, name, role, shop_id, building_id, now),
        )


if __name__ == "__main__":  # pragma: no cover
    init_db(DEFAULT_DB)
    print(f"initialised {DEFAULT_DB}")
