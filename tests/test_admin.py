from tests.helpers import (
    cancel_order,
    make_at_building_order,
    make_canteen_ready_order,
    make_completed_order,
    make_merchant_ready_order,
    make_order,
    make_paid_order,
    ok,
)


def test_admin_stats_initial(api, admin):
    """TC-ADM-001 初始运营统计全部为零"""
    stats = ok(api.get("/api/admin/stats", token=admin))
    assert stats["total_orders"] == 0
    assert stats["active_orders"] == 0
    assert stats["completed_orders"] == 0
    assert stats["cancelled_orders"] == 0
    assert stats["revenue_cents"] == 0
    assert stats["avg_delivery_seconds"] is None
    assert stats["open_campus_tasks"] == 0
    assert stats["open_dorm_tasks"] == 0
    assert len(stats["shop_stats"]) == 6
    assert all(value == 0 for value in stats["status_counts"].values())


def test_admin_stats_after_completed_order(api, admin, student, canteen, runner, dorm):
    """TC-ADM-002 完成订单后营收、完成数与店铺统计更新"""
    order = make_completed_order(api, student, canteen, runner, dorm)
    stats = ok(api.get("/api/admin/stats", token=admin))
    assert stats["total_orders"] == 1
    assert stats["completed_orders"] == 1
    assert stats["revenue_cents"] == order["total_cents"] == 1650
    assert stats["avg_delivery_seconds"] is not None
    first_shop = next(shop for shop in stats["shop_stats"] if shop["id"] == 1)
    assert first_shop["orders"] == 1
    assert first_shop["completed_orders"] == 1
    assert first_shop["revenue_cents"] == 1650


def test_admin_open_task_counts(api, admin, student, canteen, merchant, runner):
    """TC-ADM-003 统计中的待取餐与待楼内任务数量正确"""
    make_canteen_ready_order(api, student, canteen)
    make_merchant_ready_order(api, student, merchant)
    make_at_building_order(api, student, canteen, runner)
    stats = ok(api.get("/api/admin/stats", token=admin))
    assert stats["open_campus_tasks"] == 2
    assert stats["open_dorm_tasks"] == 1


def test_cancelled_order_not_counted_as_revenue(api, admin, student):
    """TC-ADM-004 已取消订单不计入完成数与营收"""
    order = make_paid_order(api, student)
    cancel_order(api, student, order["id"])
    stats = ok(api.get("/api/admin/stats", token=admin))
    assert stats["total_orders"] == 1
    assert stats["completed_orders"] == 0
    assert stats["cancelled_orders"] == 1
    assert stats["revenue_cents"] == 0
    assert stats["active_orders"] == 0
    assert stats["avg_delivery_seconds"] is None


def test_admin_stats_forbidden_for_other_roles(api, student, canteen, runner, dorm):
    """TC-ADM-005 非管理员不能访问运营统计"""
    for token in (student, canteen, runner, dorm):
        response = api.get("/api/admin/stats", token=token)
        assert response.status_code == 403
        assert response.json()["code"] == 1003


def test_admin_status_filter_and_pagination(api, admin, student, student2):
    """TC-ADM-006 管理员订单列表支持状态筛选与分页"""
    first = make_order(api, student, shop_id=1)
    second = make_order(api, student2, shop_id=4, items=[{"dish_id": 401, "qty": 1}])
    paid = make_paid_order(api, student, shop_id=1)
    paid_list = ok(api.get("/api/orders?status=PAID&page_size=50", token=admin))
    assert paid_list["total"] == 1
    assert paid_list["items"][0]["id"] == paid["id"]
    page = ok(api.get("/api/orders?page=1&page_size=2", token=admin))
    assert page["total"] == 3
    assert len(page["items"]) == 2
    all_ids = {item["id"] for item in ok(api.get("/api/orders?page=2&page_size=2", token=admin))["items"]}
    all_ids |= {item["id"] for item in page["items"]}
    assert {first["id"], second["id"], paid["id"]} <= all_ids
