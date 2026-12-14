import re

from tests.helpers import (
    accept_order,
    cancel_order,
    create_order,
    db_rows,
    db_scalar,
    dish_stock,
    get_order,
    make_order,
    make_paid_order,
    ok,
    pay_order,
)


def test_create_order_success(api, student, server):
    """TC-ORD-001 正常下单创建待支付订单并扣减库存"""
    data = ok(
        create_order(
            api,
            student,
            shop_id=1,
            items=[{"dish_id": 101, "qty": 2}, {"dish_id": 104, "qty": 1}],
            building_id=1,
            room="305",
            note="少辣",
        )
    )
    assert data["status"] == "PENDING_PAYMENT"
    assert data["subtotal_cents"] == 3200
    assert data["delivery_fee_cents"] == 150
    assert data["total_cents"] == 3350
    assert re.fullmatch(r"\d{4}", data["pickup_code"])
    assert len(data["items"]) == 2
    assert data["items"][0]["qty"] == 2
    assert data["items"][0]["subtotal_cents"] == 3000
    assert len(data["events"]) == 1
    assert data["events"][0]["to_status"] == "PENDING_PAYMENT"
    assert dish_stock(server, 101) == 48
    assert dish_stock(server, 104) == 99


def test_server_ignores_forged_money_fields(api, student):
    """TC-ORD-002 服务端忽略客户端伪造的金额与状态字段"""
    response = api.post(
        "/api/orders",
        token=student,
        payload={
            "shop_id": 1,
            "items": [
                {
                    "dish_id": 101,
                    "qty": 1,
                    "price_cents": 1,
                    "unit_price_cents": 1,
                    "subtotal_cents": 1,
                }
            ],
            "building_id": 1,
            "room": "305",
            "subtotal_cents": 1,
            "delivery_fee_cents": 0,
            "total_cents": 1,
            "status": "COMPLETED",
            "student_id": 99,
        },
    )
    data = ok(response)
    assert data["student_id"] == 1
    assert data["subtotal_cents"] == 1500
    assert data["delivery_fee_cents"] == 150
    assert data["total_cents"] == 1650
    assert data["status"] == "PENDING_PAYMENT"


def test_merchant_order_fee(api, student):
    """TC-ORD-003 校外商家订单按店铺规则计算配送费"""
    data = ok(create_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}], building_id=2, room="201"))
    assert data["shop"]["type"] == "MERCHANT"
    assert data["subtotal_cents"] == 2200
    assert data["delivery_fee_cents"] == 200
    assert data["total_cents"] == 2400


def test_duplicate_dish_items_are_merged(api, student, server):
    """TC-ORD-004 同一菜品重复条目合并数量只扣一次库存"""
    data = ok(create_order(api, student, items=[{"dish_id": 101, "qty": 1}, {"dish_id": 101, "qty": 2}]))
    assert len(data["items"]) == 1
    assert data["items"][0]["qty"] == 3
    assert data["subtotal_cents"] == 4500
    assert dish_stock(server, 101) == 47


def test_empty_items_rejected(api, student):
    """TC-ORD-005 空购物车下单被拒绝"""
    response = create_order(api, student, items=[])
    assert response.status_code == 400
    assert response.json()["code"] == 1001


def test_shop_not_found(api, student):
    """TC-ORD-006 不存在的店铺不能下单"""
    response = create_order(api, student, shop_id=999, items=[{"dish_id": 101, "qty": 1}])
    assert response.status_code == 404
    assert response.json()["code"] == 1004


def test_closed_shop_rejected(api, student):
    """TC-ORD-007 休息中的店铺不能接单"""
    response = create_order(api, student, shop_id=6, items=[{"dish_id": 601, "qty": 1}])
    assert response.status_code == 409
    assert response.json()["code"] == 1005


def test_dish_not_belonging_to_shop(api, student):
    """TC-ORD-008 菜品不属于当前店铺被拒绝"""
    response = create_order(api, student, shop_id=1, items=[{"dish_id": 201, "qty": 1}])
    assert response.status_code == 400


def test_off_shelf_dish_rejected(api, student):
    """TC-ORD-009 下架菜品不能下单"""
    response = create_order(api, student, shop_id=1, items=[{"dish_id": 105, "qty": 1}])
    assert response.status_code == 400


def test_insufficient_stock_rejected(api, student, server):
    """TC-ORD-010 库存不足下单失败且库存不变"""
    response = create_order(api, student, shop_id=5, items=[{"dish_id": 501, "qty": 31}])
    assert response.status_code == 409
    assert response.json()["code"] == 1006
    assert dish_stock(server, 501) == 30


def test_min_order_not_met(api, student):
    """TC-ORD-011 未达到起送价被拒绝"""
    response = create_order(api, student, shop_id=2, items=[{"dish_id": 203, "qty": 4}])
    assert response.status_code == 400
    assert response.json()["code"] == 1001


def test_min_order_exact_boundary(api, student):
    """TC-ORD-012 恰好达到起送价可以下单"""
    data = ok(create_order(api, student, shop_id=2, items=[{"dish_id": 203, "qty": 5}]))
    assert data["subtotal_cents"] == 1000
    assert data["delivery_fee_cents"] == 150
    assert data["total_cents"] == 1150


def test_quantity_zero_rejected(api, student):
    """TC-ORD-013 数量为 0 被拒绝"""
    response = create_order(api, student, items=[{"dish_id": 103, "qty": 0}])
    assert response.status_code == 400


def test_quantity_over_99_rejected(api, student):
    """TC-ORD-014 数量为 100 被拒绝"""
    response = create_order(api, student, items=[{"dish_id": 103, "qty": 100}])
    assert response.status_code == 400


def test_quantity_upper_boundary(api, student):
    """TC-ORD-015 数量 99 在边界内可以下单"""
    data = ok(create_order(api, student, items=[{"dish_id": 103, "qty": 99}]))
    assert data["items"][0]["qty"] == 99
    assert data["subtotal_cents"] == 29700


def test_merged_quantity_over_99_rejected(api, student):
    """TC-ORD-016 重复菜品合并后超过 99 被拒绝"""
    response = create_order(
        api,
        student,
        items=[{"dish_id": 103, "qty": 60}, {"dish_id": 103, "qty": 40}],
    )
    assert response.status_code == 400


def test_building_not_found(api, student):
    """TC-ORD-017 不存在的宿舍楼被拒绝"""
    response = create_order(api, student, building_id=99)
    assert response.status_code == 400
    assert response.json()["code"] == 1001


def test_room_required(api, student):
    """TC-ORD-018 房间号为空被拒绝"""
    response = create_order(api, student, room="   ")
    assert response.status_code == 400


def test_room_too_long(api, student):
    """TC-ORD-019 房间号超过 30 个字符被拒绝"""
    response = create_order(api, student, room="1" * 31)
    assert response.status_code == 400


def test_invalid_contact_phone(api, student):
    """TC-ORD-020 联系电话格式错误被拒绝"""
    response = create_order(api, student, contact_phone="12345")
    assert response.status_code == 400


def test_note_too_long(api, student):
    """TC-ORD-021 备注超过 100 个字符被拒绝"""
    response = create_order(api, student, note="a" * 101)
    assert response.status_code == 400


def test_non_student_cannot_create_order(api, canteen):
    """TC-ORD-022 非学生账号不能下单"""
    response = create_order(api, canteen)
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_order_list_is_scoped_to_student(api, student, student2):
    """TC-ORD-023 学生订单列表只返回自己的订单"""
    ok(create_order(api, student))
    ok(create_order(api, student2))
    mine = ok(api.get("/api/orders", token=student))
    other = ok(api.get("/api/orders", token=student2))
    assert mine["total"] == 1
    assert other["total"] == 1
    assert mine["items"][0]["student_id"] == 1
    assert other["items"][0]["student_id"] == 2


def test_order_list_status_filter(api, student):
    """TC-ORD-024 订单列表支持按状态筛选"""
    pending = make_order(api, student)
    paid = make_order(api, student)
    pay_order(api, student, paid["id"])
    paid_data = ok(api.get("/api/orders?status=PAID", token=student))
    cancelled_data = ok(api.get("/api/orders?status=CANCELLED", token=student))
    assert paid_data["total"] == 1
    assert paid_data["items"][0]["id"] == paid["id"]
    assert cancelled_data["total"] == 0
    assert pending["id"] != paid["id"]


def test_order_list_pagination(api, student):
    """TC-ORD-025 订单列表分页返回正确数量"""
    for _ in range(3):
        ok(create_order(api, student, items=[{"dish_id": 103, "qty": 1}]))
    page1 = ok(api.get("/api/orders?page=1&page_size=2", token=student))
    page2 = ok(api.get("/api/orders?page=2&page_size=2", token=student))
    assert page1["total"] == 3
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 1
    assert page1["items"][0]["id"] != page2["items"][0]["id"]


def test_order_list_invalid_query_params(api, student):
    """TC-ORD-026 非法状态与分页参数被拒绝"""
    for query in ("status=UNKNOWN", "page=0", "page_size=51", "page=abc"):
        response = api.get(f"/api/orders?{query}", token=student)
        assert response.status_code == 400, query


def test_order_detail_access(api, student, student2):
    """TC-ORD-027 订单详情只有本人可以查看"""
    order = make_order(api, student)
    own = ok(api.get(f"/api/orders/{order['id']}", token=student))
    assert own["id"] == order["id"]
    assert "pickup_code" in own
    response = api.get(f"/api/orders/{order['id']}", token=student2)
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_idempotent_order_creation(api, student, server):
    """TC-ORD-028 相同幂等键重复提交返回同一订单"""
    body_items = [{"dish_id": 101, "qty": 1}]
    first = ok(create_order(api, student, items=body_items, idem="idem-order-1"))
    second = ok(create_order(api, student, items=body_items, idem="idem-order-1"))
    assert first["id"] == second["id"]
    assert db_scalar(server.db_path, "SELECT COUNT(*) FROM orders WHERE student_id = 1") == 1
    assert dish_stock(server, 101) == 49


def test_idempotency_key_conflict(api, student, server):
    """TC-ORD-029 幂等键相同但请求内容不同返回冲突"""
    ok(create_order(api, student, items=[{"dish_id": 101, "qty": 1}], idem="idem-conflict-1"))
    response = create_order(api, student, items=[{"dish_id": 101, "qty": 2}], idem="idem-conflict-1")
    assert response.status_code == 409
    assert response.json()["code"] == 1008
    assert db_scalar(server.db_path, "SELECT COUNT(*) FROM orders WHERE student_id = 1") == 1
    assert dish_stock(server, 101) == 49


def test_idempotency_key_is_scoped_by_user(api, student, student2, server):
    """TC-ORD-030 不同用户使用相同幂等键互不影响"""
    first = ok(create_order(api, student, items=[{"dish_id": 101, "qty": 1}], idem="shared-key"))
    second = ok(create_order(api, student2, items=[{"dish_id": 101, "qty": 1}], idem="shared-key"))
    assert first["id"] != second["id"]
    assert db_scalar(server.db_path, "SELECT COUNT(*) FROM orders") == 2


def test_order_no_unique_and_pickup_code_format(api, student):
    """TC-ORD-031 订单号唯一且取餐码为 4 位数字"""
    first = ok(create_order(api, student, items=[{"dish_id": 103, "qty": 1}]))
    second = ok(create_order(api, student, items=[{"dish_id": 103, "qty": 1}]))
    assert first["order_no"] != second["order_no"]
    for order in (first, second):
        assert re.fullmatch(r"\d{4}", order["pickup_code"])
        assert re.fullmatch(r"CF\d{12}[0-9A-F]{4}", order["order_no"])


def test_order_database_consistency(api, student, server):
    """TC-ORD-032 订单金额、明细、事件与库存数据一致"""
    data = ok(
        create_order(
            api,
            student,
            items=[{"dish_id": 101, "qty": 2}, {"dish_id": 104, "qty": 1}],
        )
    )
    order_row = db_rows(server.db_path, "SELECT * FROM orders WHERE id = ?", (data["id"],))[0]
    item_rows = db_rows(server.db_path, "SELECT * FROM order_items WHERE order_id = ?", (data["id"],))
    event_rows = db_rows(server.db_path, "SELECT * FROM order_events WHERE order_id = ?", (data["id"],))
    assert order_row["total_cents"] == order_row["subtotal_cents"] + order_row["delivery_fee_cents"]
    assert sum(item["subtotal_cents"] for item in item_rows) == order_row["subtotal_cents"]
    assert all(item["subtotal_cents"] == item["unit_price_cents"] * item["qty"] for item in item_rows)
    assert len(event_rows) == 1
    assert dish_stock(server, 101) == 48


def test_cancel_pending_order_restores_stock(api, student, server):
    """TC-ORD-033 取消待支付订单回补库存"""
    before = dish_stock(server, 101)
    order = make_order(api, student, items=[{"dish_id": 101, "qty": 2}])
    assert dish_stock(server, 101) == before - 2
    data = cancel_order(api, student, order["id"], reason="点错了")
    assert data["status"] == "CANCELLED"
    assert data["cancel_reason"] == "点错了"
    assert dish_stock(server, 101) == before
    events = data["events"]
    assert events[-1]["to_status"] == "CANCELLED"


def test_cancel_paid_order_restores_stock_and_refund_event(api, student, server):
    """TC-ORD-034 取消已支付订单回补库存并记录模拟退款"""
    before = dish_stock(server, 101)
    order = make_paid_order(api, student, items=[{"dish_id": 101, "qty": 1}])
    data = cancel_order(api, student, order["id"])
    assert data["status"] == "CANCELLED"
    assert dish_stock(server, 101) == before
    last_event = data["events"][-1]
    assert last_event["from_status"] == "PAID"
    assert last_event["to_status"] == "CANCELLED"
    assert "退款" in last_event["note"]


def test_cancel_by_other_student_forbidden(api, student, student2):
    """TC-ORD-035 非本人不能取消订单"""
    order = make_order(api, student)
    response = api.post(f"/api/orders/{order['id']}/cancel", token=student2, payload={})
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_cancel_after_accepted_rejected(api, student, canteen):
    """TC-ORD-036 商家接单后学生不能取消"""
    order = make_paid_order(api, student)
    accept_order(api, canteen, order["id"])
    response = api.post(f"/api/orders/{order['id']}/cancel", token=student, payload={})
    assert response.status_code == 409
    assert response.json()["code"] == 1007


def test_double_cancel_restores_stock_once(api, student, server):
    """TC-ORD-037 重复取消只回补一次库存"""
    before = dish_stock(server, 101)
    order = make_order(api, student, items=[{"dish_id": 101, "qty": 2}])
    ok(api.post(f"/api/orders/{order['id']}/cancel", token=student, payload={}))
    second = api.post(f"/api/orders/{order['id']}/cancel", token=student, payload={})
    assert second.status_code == 409
    assert dish_stock(server, 101) == before
    counts = db_rows(
        server.db_path,
        "SELECT COUNT(*) AS c FROM order_events WHERE order_id = ? AND to_status = 'CANCELLED'",
        (order["id"],),
    )
    assert counts[0]["c"] == 1


def test_pay_order_state_and_event(api, student):
    """TC-ORD-038 支付后状态、支付时间与事件正确"""
    order = make_order(api, student)
    data = pay_order(api, student, order["id"])
    assert data["status"] == "PAID"
    assert data["paid_at"]
    assert [event["to_status"] for event in data["events"]] == ["PENDING_PAYMENT", "PAID"]


def test_double_pay_rejected(api, student):
    """TC-ORD-039 重复支付被拒绝"""
    order = make_order(api, student)
    pay_order(api, student, order["id"])
    response = api.post(f"/api/orders/{order['id']}/pay", token=student)
    assert response.status_code == 409
    assert response.json()["code"] == 1007
    data = get_order(api, student, order["id"])
    assert len([event for event in data["events"] if event["to_status"] == "PAID"]) == 1


def test_pay_other_user_order_forbidden(api, student, student2, canteen):
    """TC-ORD-040 非本人或非学生账号不能支付订单"""
    order = make_order(api, student)
    forbidden_student = api.post(f"/api/orders/{order['id']}/pay", token=student2)
    forbidden_staff = api.post(f"/api/orders/{order['id']}/pay", token=canteen)
    assert forbidden_student.status_code == 403
    assert forbidden_staff.status_code == 403


def test_pay_idempotency(api, student):
    """TC-ORD-041 支付幂等键重放返回首次结果"""
    order = make_order(api, student)
    first = pay_order(api, student, order["id"], idem="pay-key-1")
    second = pay_order(api, student, order["id"], idem="pay-key-1")
    assert first["status"] == "PAID"
    assert second["status"] == "PAID"
    data = get_order(api, student, order["id"])
    assert len([event for event in data["events"] if event["to_status"] == "PAID"]) == 1


def test_pay_cancelled_order_rejected(api, student):
    """TC-ORD-042 已取消订单不能支付"""
    order = make_order(api, student)
    cancel_order(api, student, order["id"])
    response = api.post(f"/api/orders/{order['id']}/pay", token=student)
    assert response.status_code == 409


def test_too_many_item_entries_rejected(api, student):
    """TC-ORD-043 单次提交超过 30 个条目被拒绝"""
    items = [{"dish_id": 101, "qty": 1} for _ in range(31)]
    response = create_order(api, student, items=items)
    assert response.status_code == 400


def test_invalid_json_body_rejected(api, student):
    """TC-ORD-044 非法 JSON 请求体返回 400"""
    response = api.session.post(
        api.base_url + "/api/orders",
        data="{not-json",
        headers={"Authorization": f"Bearer {student}", "Content-Type": "application/json"},
        timeout=30,
    )
    assert response.status_code == 400
    assert response.json()["code"] == 1001
