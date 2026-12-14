from tests.helpers import ok


def test_shops_require_auth(api):
    """TC-CAT-001 店铺列表未登录不可访问"""
    response = api.get("/api/shops")
    assert response.status_code == 401


def test_list_shops(api, student):
    """TC-CAT-002 店铺列表返回食堂窗口与校外商家"""
    shops = ok(api.get("/api/shops", token=student))
    assert len(shops) == 6
    types = {shop["type"] for shop in shops}
    assert types == {"CANTEEN", "MERCHANT"}
    assert {shop["id"] for shop in shops} == {1, 2, 3, 4, 5, 6}


def test_filter_shops_by_type(api, student):
    """TC-CAT-003 按店铺类型筛选"""
    canteen = ok(api.get("/api/shops?type=CANTEEN", token=student))
    merchant = ok(api.get("/api/shops?type=MERCHANT", token=student))
    assert {shop["id"] for shop in canteen} == {1, 2, 3, 6}
    assert {shop["id"] for shop in merchant} == {4, 5}


def test_invalid_shop_type_filter(api, student):
    """TC-CAT-004 非法店铺类型参数被拒绝"""
    response = api.get("/api/shops?type=UNKNOWN", token=student)
    assert response.status_code == 400
    assert response.json()["code"] == 1001


def test_shop_detail_requires_auth(api):
    """TC-CAT-005 店铺详情未登录不可访问"""
    response = api.get("/api/shops/1")
    assert response.status_code == 401


def test_shop_detail_and_menu(api, student):
    """TC-CAT-006 店铺详情返回店铺信息与上架菜品"""
    data = ok(api.get("/api/shops/1", token=student))
    assert data["shop"]["name"] == "一食堂 · 兰州拉面"
    assert len(data["dishes"]) == 4
    assert all(dish["status"] == "ON" for dish in data["dishes"])
    assert all(dish["price_cents"] > 0 for dish in data["dishes"])


def test_student_cannot_see_off_shelf_dish(api, student, canteen):
    """TC-CAT-007 学生看不到下架菜品，店铺账号可以看到"""
    student_dishes = ok(api.get("/api/shops/1", token=student))["dishes"]
    staff_dishes = ok(api.get("/api/shops/1", token=canteen))["dishes"]
    assert 105 not in {dish["id"] for dish in student_dishes}
    assert 105 in {dish["id"] for dish in staff_dishes}


def test_shop_not_found(api, student):
    """TC-CAT-008 不存在的店铺返回 404"""
    response = api.get("/api/shops/999", token=student)
    assert response.status_code == 404
    assert response.json()["code"] == 1004


def test_buildings_list(api, student):
    """TC-CAT-009 宿舍楼列表可正常获取"""
    buildings = ok(api.get("/api/buildings", token=student))
    assert [building["id"] for building in buildings] == [1, 2, 3]


def test_buildings_require_auth(api):
    """TC-CAT-010 宿舍楼列表未登录不可访问"""
    response = api.get("/api/buildings")
    assert response.status_code == 401
