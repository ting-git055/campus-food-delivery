from tests.helpers import (
    accept_order,
    arrive_gate,
    create_order,
    db_rows,
    dorm_claim,
    dorm_complete,
    get_order,
    make_at_building_order,
    make_canteen_ready_order,
    make_order,
    make_out_for_delivery_order,
    make_paid_order,
    ok,
    pay_order,
    ready_order,
    runner_claim,
    runner_deliver,
)


def test_full_canteen_flow(api, student, canteen, runner, dorm, server):
    """TC-FLOW-001 食堂订单完整配送流程状态与任务闭环"""
    order = make_paid_order(api, student, items=[{"dish_id": 101, "qty": 2}])
    order_id = order["id"]
    assert order["status"] == "PAID"
    accept_order(api, canteen, order_id)
    ready = ready_order(api, canteen, order_id)
    assert ready["status"] == "READY_FOR_PICKUP"

    open_tasks = ok(api.get("/api/runner/tasks?scope=open", token=runner))["items"]
    assert any(task["order_id"] == order_id for task in open_tasks)

    claimed = runner_claim(api, runner, order_id)
    assert claimed["status"] == "PICKED_UP"
    assert claimed["runner"]["id"] == 9

    delivered = runner_deliver(api, runner, order_id)
    assert delivered["status"] == "AT_BUILDING"

    dorm_tasks = ok(api.get("/api/dorm/tasks?scope=open", token=dorm))["items"]
    assert any(task["order_id"] == order_id for task in dorm_tasks)
    claimed_dorm = dorm_claim(api, dorm, order_id)
    assert claimed_dorm["status"] == "OUT_FOR_DELIVERY"
    assert claimed_dorm["dorm"]["id"] == 11

    detail = get_order(api, student, order_id)
    completed = dorm_complete(api, dorm, order_id, detail["pickup_code"])
    assert completed["status"] == "COMPLETED"

    final = get_order(api, student, order_id)
    assert final["status"] == "COMPLETED"
    transitions = [event["to_status"] for event in final["events"]]
    assert transitions == [
        "PENDING_PAYMENT",
        "PAID",
        "ACCEPTED",
        "READY_FOR_PICKUP",
        "PICKED_UP",
        "AT_BUILDING",
        "OUT_FOR_DELIVERY",
        "COMPLETED",
    ]
    from_status = [event["from_status"] for event in final["events"]]
    assert from_status == [None] + transitions[:-1]
    for field in (
        "paid_at",
        "accepted_at",
        "ready_at",
        "picked_up_at",
        "at_building_at",
        "out_for_delivery_at",
        "completed_at",
    ):
        assert final[field], field

    tasks = db_rows(
        server.db_path,
        "SELECT stage, status, assignee_id FROM delivery_tasks WHERE order_id = ? ORDER BY id",
        (order_id,),
    )
    assert tasks == [
        {"stage": "CAMPUS", "status": "COMPLETED", "assignee_id": 9},
        {"stage": "DORM", "status": "COMPLETED", "assignee_id": 11},
    ]


def test_full_merchant_flow(api, student, merchant, runner, dorm):
    """TC-FLOW-002 校外商家订单到校门后由校内接力配送"""
    order = make_paid_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    order_id = order["id"]
    accept_order(api, merchant, order_id)
    ready = arrive_gate(api, merchant, order_id)
    assert ready["status"] == "READY_FOR_PICKUP"
    last_event = ready["events"][-1]
    assert last_event["actor_role"] == "MERCHANT"
    assert last_event["to_status"] == "READY_FOR_PICKUP"
    assert "校门" in last_event["note"]
    assert ready["delivery_fee_cents"] == 200

    runner_claim(api, runner, order_id)
    runner_deliver(api, runner, order_id)
    dorm_claim(api, dorm, order_id)
    detail = get_order(api, student, order_id)
    dorm_complete(api, dorm, order_id, detail["pickup_code"])
    final = get_order(api, student, order_id)
    assert final["status"] == "COMPLETED"
    assert final["runner"]["id"] == 9
    assert final["dorm"]["id"] == 11


def test_accept_before_payment_rejected(api, student, canteen):
    """TC-FLOW-003 未支付订单不能接单"""
    order = make_order(api, student)
    response = api.post(f"/api/orders/{order['id']}/accept", token=canteen)
    assert response.status_code == 409
    assert response.json()["code"] == 1007


def test_ready_before_accept_rejected(api, student, canteen):
    """TC-FLOW-004 未接单不能出餐"""
    order = make_paid_order(api, student)
    response = api.post(f"/api/orders/{order['id']}/ready", token=canteen)
    assert response.status_code == 409


def test_merchant_cannot_use_canteen_ready(api, student, merchant):
    """TC-FLOW-005 商家订单不能调用食堂出餐接口"""
    order = make_paid_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    accept_order(api, merchant, order["id"])
    response = api.post(f"/api/orders/{order['id']}/ready", token=merchant)
    assert response.status_code == 403


def test_canteen_cannot_use_merchant_arrive_gate(api, student, canteen):
    """TC-FLOW-006 食堂订单不能调用商家到校门接口"""
    order = make_paid_order(api, student)
    accept_order(api, canteen, order["id"])
    response = api.post(f"/api/orders/{order['id']}/arrive-gate", token=canteen)
    assert response.status_code == 403


def test_runner_claim_before_ready(api, student, runner):
    """TC-FLOW-007 出餐前没有可接取的校园配送任务"""
    order = make_paid_order(api, student)
    response = api.post(f"/api/runner/tasks/{order['id']}/claim", token=runner)
    assert response.status_code == 404
    assert response.json()["code"] == 1004


def test_other_shop_cannot_accept(api, student, canteen2):
    """TC-FLOW-008 其他店铺不能接本店订单"""
    order = make_paid_order(api, student)
    response = api.post(f"/api/orders/{order['id']}/accept", token=canteen2)
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_other_shop_cannot_ready(api, student, canteen, canteen2):
    """TC-FLOW-009 其他店铺不能操作本店出餐"""
    order = make_canteen_ready_order(api, student, canteen)
    response = api.post(f"/api/orders/{order['id']}/ready", token=canteen2)
    assert response.status_code == 403


def test_runner_cannot_deliver_without_claim(api, student, canteen, runner):
    """TC-FLOW-010 未接取的校园配送任务不能直接送达"""
    order = make_canteen_ready_order(api, student, canteen)
    response = api.post(f"/api/runner/orders/{order['id']}/deliver-building", token=runner)
    assert response.status_code == 403


def test_runner_cannot_claim_twice(api, student, canteen, runner, runner2):
    """TC-FLOW-011 已接取的校园配送任务不能被再次接取"""
    order = make_canteen_ready_order(api, student, canteen)
    runner_claim(api, runner, order["id"])
    response = api.post(f"/api/runner/tasks/{order['id']}/claim", token=runner2)
    assert response.status_code == 409
    assert response.json()["code"] == 1005


def test_runner_cannot_claim_dorm_task(api, student, runner):
    """TC-FLOW-012 校内配送员不能接取楼内配送任务"""
    order = make_order(api, student)
    response = api.post(f"/api/dorm/tasks/{order['id']}/claim", token=runner)
    assert response.status_code == 403


def test_dorm_claim_before_arrival_rejected(api, student, canteen, dorm):
    """TC-FLOW-013 餐未到宿舍楼时不能接楼内任务"""
    order = make_canteen_ready_order(api, student, canteen)
    response = api.post(f"/api/dorm/tasks/{order['id']}/claim", token=dorm)
    assert response.status_code == 404


def test_other_building_dorm_cannot_claim(api, student, canteen, runner, dorm2):
    """TC-FLOW-014 其他宿舍楼送餐员不能接本楼任务"""
    order = make_at_building_order(api, student, canteen, runner)
    response = api.post(f"/api/dorm/tasks/{order['id']}/claim", token=dorm2)
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_runner_cannot_complete_dorm_delivery(api, student, canteen, runner, dorm):
    """TC-FLOW-015 校内配送员不能确认宿舍门口送达"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    response = api.post(
        f"/api/dorm/orders/{order['id']}/complete",
        token=runner,
        payload={"pickup_code": order["pickup_code"]},
    )
    assert response.status_code == 403


def test_wrong_pickup_code_rejected(api, student, canteen, runner, dorm, server):
    """TC-FLOW-016 取餐码错误不能完成配送"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    response = api.post(
        f"/api/dorm/orders/{order['id']}/complete",
        token=dorm,
        payload={"pickup_code": "0000"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == 1009
    detail = get_order(api, student, order["id"])
    assert detail["status"] == "OUT_FOR_DELIVERY"
    task = db_rows(
        server.db_path,
        "SELECT status FROM delivery_tasks WHERE order_id = ? AND stage = 'DORM'",
        (order["id"],),
    )[0]
    assert task["status"] == "CLAIMED"


def test_other_dorm_cannot_complete(api, student, canteen, runner, dorm, dorm2):
    """TC-FLOW-017 未指派的宿舍送餐员不能确认送达"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    response = api.post(
        f"/api/dorm/orders/{order['id']}/complete",
        token=dorm2,
        payload={"pickup_code": order["pickup_code"]},
    )
    assert response.status_code == 403


def test_double_complete_rejected(api, student, canteen, runner, dorm):
    """TC-FLOW-018 已完成订单不能重复确认送达"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    dorm_complete(api, dorm, order["id"], order["pickup_code"])
    response = api.post(
        f"/api/dorm/orders/{order['id']}/complete",
        token=dorm,
        payload={"pickup_code": order["pickup_code"]},
    )
    assert response.status_code == 409


def test_runner_open_task_hides_contact(api, student, canteen, runner):
    """TC-FLOW-019 校园配送待接任务不泄露房间与联系电话"""
    order = make_canteen_ready_order(api, student, canteen)
    open_tasks = ok(api.get("/api/runner/tasks?scope=open", token=runner))["items"]
    task = next(item for item in open_tasks if item["order_id"] == order["id"])
    assert "room" not in task
    assert "contact_phone" not in task
    assert "student_name" not in task
    assert "pickup_code" not in task

    runner_claim(api, runner, order["id"])
    mine = ok(api.get("/api/runner/tasks?scope=mine", token=runner))["items"]
    claimed = next(item for item in mine if item["order_id"] == order["id"])
    assert claimed["room"] == "305"
    assert claimed["contact_phone"]
    assert claimed["student_name"]


def test_dorm_open_task_hides_room(api, student, canteen, runner, dorm):
    """TC-FLOW-020 楼内待接任务不泄露房间，接取后可见"""
    order = make_at_building_order(api, student, canteen, runner)
    open_tasks = ok(api.get("/api/dorm/tasks?scope=open", token=dorm))["items"]
    task = next(item for item in open_tasks if item["order_id"] == order["id"])
    assert "room" not in task
    assert "contact_phone" not in task

    dorm_claim(api, dorm, order["id"])
    mine = ok(api.get("/api/dorm/tasks?scope=mine", token=dorm))["items"]
    claimed = next(item for item in mine if item["order_id"] == order["id"])
    assert claimed["room"] == "305"
    assert claimed["contact_phone"]
    assert claimed["student_name"]


def test_task_scope_invalid(api, runner, dorm):
    """TC-FLOW-021 任务列表非法 scope 参数被拒绝"""
    for token, path in ((runner, "/api/runner/tasks"), (dorm, "/api/dorm/tasks")):
        response = api.get(path + "?scope=bad", token=token)
        assert response.status_code == 400
        assert response.json()["code"] == 1001


def test_order_accept_by_student_forbidden(api, student):
    """TC-FLOW-022 学生账号不能代替商家接单"""
    order = make_paid_order(api, student)
    response = api.post(f"/api/orders/{order['id']}/accept", token=student)
    assert response.status_code == 403
    assert response.json()["code"] == 1003


def test_cancel_paid_order_after_accept_flow(api, student, canteen):
    """TC-FLOW-023 订单进入备餐后取消被拒绝"""
    order = make_paid_order(api, student)
    accept_order(api, canteen, order["id"])
    response = api.post(f"/api/orders/{order['id']}/cancel", token=student, payload={})
    assert response.status_code == 409
    assert get_order(api, student, order["id"])["status"] == "ACCEPTED"


def test_paid_order_can_be_cancelled_via_flow(api, student, server):
    """TC-FLOW-024 待接单订单取消后库存回补"""
    order = make_order(api, student, items=[{"dish_id": 104, "qty": 2}])
    pay_order(api, student, order["id"])
    response = api.post(f"/api/orders/{order['id']}/cancel", token=student, payload={"reason": "不要了"})
    data = ok(response)
    assert data["status"] == "CANCELLED"
    assert data["cancel_reason"] == "不要了"
    assert data["events"][-1]["from_status"] == "PAID"


def test_ready_order_reaches_runner_open_list(api, student, canteen, merchant, runner):
    """TC-FLOW-025 食堂与商家出餐后都会生成校园配送任务"""
    canteen_order = make_canteen_ready_order(api, student, canteen)
    merchant_order = make_paid_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    accept_order(api, merchant, merchant_order["id"])
    arrive_gate(api, merchant, merchant_order["id"])
    tasks = ok(api.get("/api/runner/tasks?scope=open", token=runner))["items"]
    ids = {task["order_id"] for task in tasks}
    assert canteen_order["id"] in ids
    assert merchant_order["id"] in ids
