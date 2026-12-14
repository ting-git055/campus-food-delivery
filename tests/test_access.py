from tests.helpers import (
    accept_order,
    arrive_gate,
    create_order,
    dorm_claim,
    get_order,
    make_at_building_order,
    make_canteen_ready_order,
    make_order,
    make_out_for_delivery_order,
    make_paid_order,
    ok,
    runner_claim,
)


def test_shop_staff_can_view_own_shop_order(api, student, canteen, canteen2):
    """TC-SEC-001 店铺员工只能查看本店订单详情"""
    order = make_order(api, student)
    own = api.get(f"/api/orders/{order['id']}", token=canteen)
    other = api.get(f"/api/orders/{order['id']}", token=canteen2)
    assert own.status_code == 200
    assert ok(own)["id"] == order["id"]
    assert other.status_code == 403


def test_assigned_runner_can_view_order(api, student, canteen, runner, runner2):
    """TC-SEC-002 已接取任务的配送员才能查看订单"""
    order = make_canteen_ready_order(api, student, canteen)
    before = api.get(f"/api/orders/{order['id']}", token=runner)
    assert before.status_code == 403
    runner_claim(api, runner, order["id"])
    assigned = api.get(f"/api/orders/{order['id']}", token=runner)
    unassigned = api.get(f"/api/orders/{order['id']}", token=runner2)
    assert assigned.status_code == 200
    assert unassigned.status_code == 403


def test_assigned_dorm_can_view_order(api, student, canteen, runner, dorm, dorm2):
    """TC-SEC-003 已接楼内任务的送餐员才能查看订单"""
    order = make_at_building_order(api, student, canteen, runner)
    before = api.get(f"/api/orders/{order['id']}", token=dorm)
    assert before.status_code == 403
    dorm_claim(api, dorm, order["id"])
    assigned = api.get(f"/api/orders/{order['id']}", token=dorm)
    unassigned = api.get(f"/api/orders/{order['id']}", token=dorm2)
    assert assigned.status_code == 200
    assert unassigned.status_code == 403


def test_admin_can_view_any_order(api, student, admin):
    """TC-SEC-004 管理员可以查看任意订单详情"""
    order = make_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    data = ok(api.get(f"/api/orders/{order['id']}", token=admin))
    assert data["id"] == order["id"]


def test_runner_and_dorm_cannot_list_orders(api, student, canteen, runner, dorm):
    """TC-SEC-005 配送角色不能访问订单列表接口"""
    make_order(api, student)
    for token in (runner, dorm):
        response = api.get("/api/orders", token=token)
        assert response.status_code == 403


def test_pickup_code_hidden_from_non_student(api, student, canteen, runner, dorm, admin):
    """TC-SEC-006 取餐码只对学生本人可见"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    assert "pickup_code" in get_order(api, student, order["id"])
    for token in (canteen, runner, dorm, admin):
        data = ok(api.get(f"/api/orders/{order['id']}", token=token))
        assert "pickup_code" not in data


def test_students_cannot_access_task_lists(api, student):
    """TC-SEC-007 学生不能访问配送任务列表"""
    for path in ("/api/runner/tasks", "/api/dorm/tasks"):
        response = api.get(path, token=student)
        assert response.status_code == 403


def test_task_and_order_endpoints_require_auth(api):
    """TC-SEC-008 订单与任务接口未登录返回 401"""
    for path in ("/api/orders", "/api/orders/1", "/api/runner/tasks", "/api/dorm/tasks"):
        response = api.get(path)
        assert response.status_code == 401, path


def test_other_merchant_cannot_arrive_gate(api, student, merchant, merchant2):
    """TC-SEC-009 其他商家不能操作本店订单到校门"""
    order = make_paid_order(api, student, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    accept_order(api, merchant, order["id"])
    response = api.post(f"/api/orders/{order['id']}/arrive-gate", token=merchant2)
    assert response.status_code == 403


def test_student_cannot_call_staff_actions(api, student, canteen, runner, dorm):
    """TC-SEC-010 学生不能调用商家、配送与楼内操作接口"""
    order = make_paid_order(api, student)
    endpoints = [
        (f"/api/orders/{order['id']}/accept", student),
        (f"/api/orders/{order['id']}/ready", student),
        (f"/api/orders/{order['id']}/arrive-gate", student),
        (f"/api/runner/tasks/{order['id']}/claim", student),
        (f"/api/dorm/tasks/{order['id']}/claim", student),
        (f"/api/dorm/orders/{order['id']}/complete", student),
    ]
    for path, token in endpoints:
        response = api.post(path, token=token, payload={"pickup_code": "1234"})
        assert response.status_code == 403, path


def test_shop_order_lists_are_scoped(api, student, canteen, canteen2):
    """TC-SEC-011 店铺员工订单列表只返回本店订单"""
    first = ok(create_order(api, student, shop_id=1))
    second = ok(create_order(api, student, shop_id=2, items=[{"dish_id": 203, "qty": 5}]))
    first_list = ok(api.get("/api/orders?page_size=50", token=canteen))
    second_list = ok(api.get("/api/orders?page_size=50", token=canteen2))
    assert first_list["total"] == 1
    assert first_list["items"][0]["id"] == first["id"]
    assert second_list["total"] == 1
    assert second_list["items"][0]["id"] == second["id"]


def test_admin_order_list_contains_all_shops(api, student, student2, admin):
    """TC-SEC-012 管理员订单列表包含所有店铺订单"""
    first = make_order(api, student, shop_id=1)
    second = make_order(api, student2, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    data = ok(api.get("/api/orders?page_size=50", token=admin))
    ids = {item["id"] for item in data["items"]}
    assert first["id"] in ids and second["id"] in ids
    assert data["total"] == 2
