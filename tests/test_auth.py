from tests.helpers import db_execute, login, ok


def test_health_no_auth(api):
    """TC-AUTH-001 健康检查无需登录"""
    data = ok(api.get("/api/health"))
    assert data["status"] == "ok"
    assert data["version"]


def test_login_success(api):
    """TC-AUTH-002 正确账号密码登录成功"""
    response = api.post("/api/auth/login", payload={"phone": "13800000001", "password": "123456"})
    data = ok(response)
    assert data["token"]
    assert data["user"]["role"] == "STUDENT"
    assert data["user"]["phone"] == "13800000001"
    assert "password_hash" not in data["user"]


def test_login_wrong_password(api):
    """TC-AUTH-003 密码错误登录失败"""
    response = api.post("/api/auth/login", payload={"phone": "13800000001", "password": "wrong"})
    assert response.status_code == 401
    assert response.json()["code"] == 1002


def test_login_unknown_phone(api):
    """TC-AUTH-004 未注册手机号登录失败"""
    response = api.post("/api/auth/login", payload={"phone": "13899999999", "password": "123456"})
    assert response.status_code == 401
    assert response.json()["code"] == 1002


def test_login_missing_password(api):
    """TC-AUTH-005 缺少密码字段被拒绝"""
    response = api.post("/api/auth/login", payload={"phone": "13800000001"})
    assert response.status_code == 400
    assert response.json()["code"] == 1001


def test_me_success(api, student):
    """TC-AUTH-006 携带 token 获取当前用户信息"""
    data = ok(api.get("/api/auth/me", token=student))
    assert data["id"] == 1
    assert data["role"] == "STUDENT"
    assert "_session_token" not in data


def test_me_without_token(api):
    """TC-AUTH-007 未登录访问个人信息返回 401"""
    response = api.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["code"] == 1002


def test_me_invalid_token(api):
    """TC-AUTH-008 使用伪造 token 返回 401"""
    response = api.get("/api/auth/me", token="not-a-real-token")
    assert response.status_code == 401


def test_logout_invalidates_token(api, student):
    """TC-AUTH-009 退出后 token 立即失效"""
    ok(api.post("/api/auth/logout", token=student))
    response = api.get("/api/auth/me", token=student)
    assert response.status_code == 401


def test_register_success_ignores_role_injection(api):
    """TC-AUTH-010 学生注册成功且不能通过 role 字段提权"""
    response = api.post(
        "/api/auth/register",
        payload={
            "phone": "13800000009",
            "password": "abc123",
            "name": "新同学",
            "role": "ADMIN",
        },
    )
    data = ok(response)
    assert data["role"] == "STUDENT"
    assert data["id"] > 15
    token = login(api, "13800000009", "abc123")
    me = ok(api.get("/api/auth/me", token=token))
    assert me["role"] == "STUDENT"


def test_register_duplicate_phone(api):
    """TC-AUTH-011 重复手机号注册失败"""
    response = api.post(
        "/api/auth/register",
        payload={"phone": "13800000001", "password": "abc123", "name": "重复"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == 1005


def test_register_invalid_phone(api):
    """TC-AUTH-012 非法手机号注册失败"""
    for phone in ("1380000000", "1380000000a", "23800000001"):
        response = api.post(
            "/api/auth/register",
            payload={"phone": phone, "password": "abc123", "name": "测试"},
        )
        assert response.status_code == 400, phone


def test_register_password_too_short(api):
    """TC-AUTH-013 密码少于 6 位被拒绝"""
    response = api.post(
        "/api/auth/register",
        payload={"phone": "13800000010", "password": "12345", "name": "测试"},
    )
    assert response.status_code == 400


def test_register_password_too_long(api):
    """TC-AUTH-014 密码超过 20 位被拒绝"""
    response = api.post(
        "/api/auth/register",
        payload={"phone": "13800000011", "password": "a" * 21, "name": "测试"},
    )
    assert response.status_code == 400


def test_register_empty_name(api):
    """TC-AUTH-015 姓名为空被拒绝"""
    response = api.post(
        "/api/auth/register",
        payload={"phone": "13800000012", "password": "abc123", "name": "   "},
    )
    assert response.status_code == 400


def test_register_password_boundaries(api):
    """TC-AUTH-016 密码 6 位与 20 位边界可以注册"""
    for phone, password in (("13800000013", "123456"), ("13800000014", "a" * 20)):
        data = ok(
            api.post(
                "/api/auth/register",
                payload={"phone": phone, "password": password, "name": "边界测试"},
            )
        )
        assert data["role"] == "STUDENT"
        assert login(api, phone, password)


def test_login_sql_injection_attempt(api):
    """TC-AUTH-017 登录接口抗 SQL 注入"""
    response = api.post(
        "/api/auth/login",
        payload={"phone": "' OR 1=1 --", "password": "' OR 1=1 --"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == 1002


def test_expired_session_rejected(api, server, student):
    """TC-AUTH-018 过期会话 token 被拒绝"""
    ok(api.get("/api/auth/me", token=student))
    db_execute(server.db_path, "UPDATE sessions SET expires_at = '2000-01-01T00:00:00Z' WHERE token = ?", (student,))
    response = api.get("/api/auth/me", token=student)
    assert response.status_code == 401
    assert response.json()["code"] == 1002
