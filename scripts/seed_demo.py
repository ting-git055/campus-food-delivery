"""Populate a running demo server with realistic orders in several states.

Usage:
    python scripts/seed_demo.py --base-url http://127.0.0.1:8800

Requires a freshly started server (a fresh database). It talks to the public
HTTP API only, so it doubles as an executable description of the business
flow.
"""
from __future__ import annotations

import argparse
import sys
import time

import requests


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.tokens: dict[str, str] = {}

    def call(self, method: str, path: str, token: str | None = None, payload=None):
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        response = self.session.request(method, self.base_url + path, json=payload, headers=headers, timeout=30)
        if response.status_code != 200:
            raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text}")
        body = response.json()
        if body.get("code") != 0:
            raise RuntimeError(f"{method} {path} -> {body}")
        return body["data"]

    def login(self, phone: str) -> str:
        if phone not in self.tokens:
            data = self.call("POST", "/api/auth/login", payload={"phone": phone, "password": "123456"})
            self.tokens[phone] = data["token"]
        return self.tokens[phone]

    # ---- high-level helpers ----
    def create_order(self, student_phone: str, shop_id: int, items, building_id: int, room: str, note: str = ""):
        return self.call(
            "POST",
            "/api/orders",
            token=self.login(student_phone),
            payload={
                "shop_id": shop_id,
                "items": items,
                "building_id": building_id,
                "room": room,
                "note": note,
            },
        )

    def pay(self, student_phone: str, order: dict):
        return self.call("POST", f"/api/orders/{order['id']}/pay", token=self.login(student_phone))

    def accept(self, staff_phone: str, order: dict):
        return self.call("POST", f"/api/orders/{order['id']}/accept", token=self.login(staff_phone))

    def ready(self, canteen_phone: str, order: dict):
        return self.call("POST", f"/api/orders/{order['id']}/ready", token=self.login(canteen_phone))

    def arrive_gate(self, merchant_phone: str, order: dict):
        return self.call("POST", f"/api/orders/{order['id']}/arrive-gate", token=self.login(merchant_phone))

    def runner_claim(self, runner_phone: str, order: dict):
        return self.call("POST", f"/api/runner/tasks/{order['id']}/claim", token=self.login(runner_phone))

    def runner_deliver(self, runner_phone: str, order: dict):
        return self.call("POST", f"/api/runner/orders/{order['id']}/deliver-building", token=self.login(runner_phone))

    def dorm_claim(self, dorm_phone: str, order: dict):
        return self.call("POST", f"/api/dorm/tasks/{order['id']}/claim", token=self.login(dorm_phone))

    def dorm_complete(self, dorm_phone: str, student_phone: str, order: dict):
        detail = self.call("GET", f"/api/orders/{order['id']}", token=self.login(student_phone))
        return self.call(
            "POST",
            f"/api/dorm/orders/{order['id']}/complete",
            token=self.login(dorm_phone),
            payload={"pickup_code": detail["pickup_code"]},
        )

    def cancel(self, student_phone: str, order: dict, reason: str = ""):
        return self.call(
            "POST",
            f"/api/orders/{order['id']}/cancel",
            token=self.login(student_phone),
            payload={"reason": reason},
        )

    def completed_canteen(self, student, canteen, runner, dorm, shop_id, items, building_id, room, note="", wait=0.0):
        order = self.create_order(student, shop_id, items, building_id, room, note)
        self.pay(student, order)
        self.accept(canteen, order)
        self.ready(canteen, order)
        self.runner_claim(runner, order)
        self.runner_deliver(runner, order)
        self.dorm_claim(dorm, order)
        if wait:
            time.sleep(wait)
        return self.dorm_complete(dorm, student, order)


def seed(base_url: str) -> None:
    api = Client(base_url)
    orders: dict[str, dict] = {}

    # A. 食堂订单完整闭环
    orders["A"] = api.completed_canteen(
        "13800000001", "13900000001", "13700000001", "13600000001",
        shop_id=1,
        items=[{"dish_id": 101, "qty": 2}, {"dish_id": 104, "qty": 1}],
        building_id=1, room="305", note="少辣", wait=1.1,
    )

    # B. 校外商家已把餐送到校门，等待校内配送员
    orders["B"] = api.create_order(
        "13800000002", 4, [{"dish_id": 401, "qty": 1}], 1, "201", "多放青菜"
    )
    api.pay("13800000002", orders["B"])
    api.accept("13900000004", orders["B"])
    api.arrive_gate("13900000004", orders["B"])

    # C. 校内配送员已送到宿舍楼下，等待楼内送餐员
    orders["C"] = api.create_order("13800000003", 5, [{"dish_id": 501, "qty": 1}], 1, "118")
    api.pay("13800000003", orders["C"])
    api.accept("13900000005", orders["C"])
    api.arrive_gate("13900000005", orders["C"])
    api.runner_claim("13700000002", orders["C"])
    api.runner_deliver("13700000002", orders["C"])

    # D1. 食堂窗口已接单备餐中
    orders["D1"] = api.create_order("13800000002", 1, [{"dish_id": 102, "qty": 1}], 2, "402")
    api.pay("13800000002", orders["D1"])
    api.accept("13900000001", orders["D1"])

    # D2. 另一个食堂窗口已接单备餐中
    orders["D2"] = api.create_order(
        "13800000003", 2, [{"dish_id": 201, "qty": 1}, {"dish_id": 203, "qty": 1}], 1, "507"
    )
    api.pay("13800000003", orders["D2"])
    api.accept("13900000002", orders["D2"])

    # E. 食堂已出餐，等待校内配送员
    orders["E"] = api.create_order("13800000003", 1, [{"dish_id": 103, "qty": 1}], 1, "211")
    api.pay("13800000003", orders["E"])
    api.accept("13900000001", orders["E"])
    api.ready("13900000001", orders["E"])

    # F. 另一个食堂订单完整闭环
    orders["F"] = api.completed_canteen(
        "13800000003", "13900000003", "13700000002", "13600000002",
        shop_id=3, items=[{"dish_id": 301, "qty": 1}], building_id=2, room="118", wait=1.1,
    )

    # G. 学生取消的订单
    orders["G"] = api.create_order("13800000001", 1, [{"dish_id": 104, "qty": 1}], 1, "305")
    api.pay("13800000001", orders["G"])
    api.cancel("13800000001", orders["G"], "点错了")

    # H. 学生已支付，等待食堂接单
    orders["H"] = api.create_order("13800000001", 1, [{"dish_id": 102, "qty": 1}], 1, "305")
    api.pay("13800000001", orders["H"])

    # I. 已到宿舍楼下，由楼内送餐员配送中
    orders["I"] = api.create_order("13800000002", 4, [{"dish_id": 402, "qty": 1}], 1, "305")
    api.pay("13800000002", orders["I"])
    api.accept("13900000004", orders["I"])
    api.arrive_gate("13900000004", orders["I"])
    api.runner_claim("13700000001", orders["I"])
    api.runner_deliver("13700000001", orders["I"])
    api.dorm_claim("13600000001", orders["I"])

    admin_token = api.login("13500000001")
    stats = api.call("GET", "/api/admin/stats", token=admin_token)
    all_orders = {
        order["id"]: order
        for order in api.call("GET", "/api/orders?page_size=50", token=admin_token)["items"]
    }
    print("Demo orders seeded:")
    for name, order in orders.items():
        current = all_orders.get(order["id"], order)
        print(f"  {name}: id={current['id']:>2} order_no={current['order_no']} status={current['status']}")
    print(
        "Stats: "
        f"total={stats['total_orders']} completed={stats['completed_orders']} "
        f"cancelled={stats['cancelled_orders']} revenue_cents={stats['revenue_cents']} "
        f"open_campus={stats['open_campus_tasks']} open_dorm={stats['open_dorm_tasks']}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Seed demo orders into a running campus food server")
    parser.add_argument("--base-url", default="http://127.0.0.1:8800")
    args = parser.parse_args(argv)
    seed(args.base_url)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"seed failed: {exc}", file=sys.stderr)
        raise
