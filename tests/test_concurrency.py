import threading
from concurrent.futures import ThreadPoolExecutor

import requests

from tests.helpers import (
    db_execute,
    db_rows,
    dish_stock,
    get_order,
    make_at_building_order,
    make_canteen_ready_order,
    make_order,
    make_out_for_delivery_order,
    runner_claim,
)


def _call(base_url, job):
    headers = {"Authorization": f"Bearer {job['token']}"}
    headers.update(job.get("headers") or {})
    return requests.post(
        base_url + job["path"],
        json=job.get("payload"),
        headers=headers,
        timeout=60,
    )


def _run_concurrently(base_url, jobs):
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        barrier.wait()
        return _call(base_url, job)

    with ThreadPoolExecutor(max_workers=len(jobs)) as executor:
        return list(executor.map(worker, jobs))


def _claim_jobs(order_id, tokens):
    return [
        {"path": f"/api/runner/tasks/{order_id}/claim", "token": tokens[i % len(tokens)]}
        for i in range(8)
    ]


def test_concurrent_runner_claim(api, server, student, canteen, runner, runner2):
    """TC-CONC-001 并发抢校园配送任务只有一人成功"""
    order = make_canteen_ready_order(api, student, canteen)
    responses = _run_concurrently(server.url, _claim_jobs(order["id"], [runner, runner2]))
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 7
    final = get_order(api, student, order["id"])
    assert final["status"] == "PICKED_UP"
    assert final["runner"]["id"] in (9, 10)
    assert db_rows(
        server.db_path,
        "SELECT COUNT(*) AS c FROM delivery_tasks WHERE order_id = ? AND stage = 'CAMPUS'",
        (order["id"],),
    )[0]["c"] == 1


def test_concurrent_dorm_claim(api, server, student, canteen, runner, dorm, dorm_second):
    """TC-CONC-002 并发抢楼内任务只有一人成功"""
    order = make_at_building_order(api, student, canteen, runner)
    jobs = [
        {"path": f"/api/dorm/tasks/{order['id']}/claim", "token": [dorm, dorm_second][i % 2]}
        for i in range(8)
    ]
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 7
    final = get_order(api, student, order["id"])
    assert final["status"] == "OUT_FOR_DELIVERY"
    assert final["dorm"]["id"] in (11, 15)


def test_concurrent_last_item_stock(api, server, student, student2, student3):
    """TC-CONC-003 最后一件库存被并发抢购时只有一单成功"""
    db_execute(server.db_path, "UPDATE dishes SET stock = 1 WHERE id = 101")
    tokens = [student, student2, student3]
    jobs = []
    for i in range(9):
        jobs.append(
            {
                "path": "/api/orders",
                "token": tokens[i % len(tokens)],
                "payload": {
                    "shop_id": 1,
                    "items": [{"dish_id": 101, "qty": 1}],
                    "building_id": 1,
                    "room": "305",
                },
            }
        )
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 8
    assert all(response.json()["code"] == 1006 for response in responses if response.status_code == 409)
    assert dish_stock(server, 101) == 0
    assert db_rows(server.db_path, "SELECT COUNT(*) AS c FROM orders")[0]["c"] == 1


def test_concurrent_cancel_restores_stock_once(api, server, student):
    """TC-CONC-004 并发取消订单只回补一次库存"""
    order = make_order(api, student, items=[{"dish_id": 101, "qty": 2}])
    assert dish_stock(server, 101) == 48
    jobs = [{"path": f"/api/orders/{order['id']}/cancel", "token": student, "payload": {"reason": "并发取消"}} for _ in range(6)]
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 5
    assert dish_stock(server, 101) == 50
    assert db_rows(
        server.db_path,
        "SELECT COUNT(*) AS c FROM order_events WHERE order_id = ? AND to_status = 'CANCELLED'",
        (order["id"],),
    )[0]["c"] == 1


def test_concurrent_idempotent_order_creation(api, server, student):
    """TC-CONC-005 相同幂等键并发下单只生成一个订单"""
    payload = {
        "shop_id": 1,
        "items": [{"dish_id": 101, "qty": 1}],
        "building_id": 1,
        "room": "305",
    }
    jobs = [
        {
            "path": "/api/orders",
            "token": student,
            "payload": payload,
            "headers": {"Idempotency-Key": "concurrent-key-1"},
        }
        for _ in range(8)
    ]
    responses = _run_concurrently(server.url, jobs)
    assert all(response.status_code == 200 for response in responses)
    ids = {response.json()["data"]["id"] for response in responses}
    assert len(ids) == 1
    assert db_rows(server.db_path, "SELECT COUNT(*) AS c FROM orders")[0]["c"] == 1
    assert dish_stock(server, 101) == 49


def test_concurrent_pay_only_one_success(api, server, student):
    """TC-CONC-006 并发支付只产生一次支付事件"""
    order = make_order(api, student, items=[{"dish_id": 103, "qty": 1}])
    jobs = [{"path": f"/api/orders/{order['id']}/pay", "token": student} for _ in range(6)]
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 5
    events = db_rows(
        server.db_path,
        "SELECT * FROM order_events WHERE order_id = ? AND to_status = 'PAID'",
        (order["id"],),
    )
    assert len(events) == 1
    assert get_order(api, student, order["id"])["status"] == "PAID"


def test_concurrent_deliver_to_building_only_one_success(api, server, student, canteen, runner):
    """TC-CONC-007 并发送达宿舍楼只生成一条楼内任务"""
    order = make_canteen_ready_order(api, student, canteen)
    runner_claim(api, runner, order["id"])
    jobs = [{"path": f"/api/runner/orders/{order['id']}/deliver-building", "token": runner} for _ in range(6)]
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 5
    assert get_order(api, student, order["id"])["status"] == "AT_BUILDING"
    assert db_rows(
        server.db_path,
        "SELECT COUNT(*) AS c FROM delivery_tasks WHERE order_id = ? AND stage = 'DORM'",
        (order["id"],),
    )[0]["c"] == 1


def test_concurrent_complete_only_one_success(api, server, student, canteen, runner, dorm):
    """TC-CONC-008 并发确认送达只产生一次完成事件"""
    order = make_out_for_delivery_order(api, student, canteen, runner, dorm)
    jobs = [
        {
            "path": f"/api/dorm/orders/{order['id']}/complete",
            "token": dorm,
            "payload": {"pickup_code": order["pickup_code"]},
        }
        for _ in range(6)
    ]
    responses = _run_concurrently(server.url, jobs)
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 5
    events = db_rows(
        server.db_path,
        "SELECT * FROM order_events WHERE order_id = ? AND to_status = 'COMPLETED'",
        (order["id"],),
    )
    assert len(events) == 1
    assert get_order(api, student, order["id"])["status"] == "COMPLETED"
