"""Selenium end-to-end smoke test: one order through all five roles.

Prerequisites:
    - Running server at --base-url (a fresh database is recommended).
    - selenium installed and Microsoft Edge available.

Usage:
    python scripts/ui_smoke.py --base-url http://127.0.0.1:8800
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

ROOT = Path(__file__).resolve().parent.parent


class UiSmoke:
    def __init__(self, base_url: str, results_path: Path):
        self.base_url = base_url.rstrip("/")
        self.results_path = results_path
        self.driver = self._make_driver()
        self.wait = WebDriverWait(self.driver, 25)
        self.results: list[dict] = []

    def _make_driver(self):
        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1000")
        options.add_argument("--lang=zh-CN")
        options.add_argument("--hide-scrollbars")
        options.add_argument("--disable-gpu")
        options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        return webdriver.Edge(options=options)

    # ---- API helpers ----
    def api_login(self, phone: str) -> str:
        response = requests.post(
            self.base_url + "/api/auth/login",
            json={"phone": phone, "password": "123456"},
            timeout=20,
        )
        response.raise_for_status()
        return response.json()["data"]["token"]

    def api_get(self, token: str, path: str):
        response = requests.get(self.base_url + path, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        response.raise_for_status()
        return response.json()["data"]

    # ---- browser helpers ----
    def wait_css(self, selector: str, timeout: int = 25):
        return WebDriverWait(self.driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, selector))
        )

    def click(self, selector: str):
        for _ in range(4):
            try:
                element = WebDriverWait(self.driver, 20).until(EC.element_to_be_clickable((By.CSS_SELECTOR, selector)))
                element.click()
                return
            except StaleElementReferenceException:
                time.sleep(0.25)
        raise TimeoutException(f"could not click {selector}")

    def settle(self, seconds: float = 0.35):
        time.sleep(seconds)
        try:
            WebDriverWait(self.driver, 5).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".loading"))
            )
        except TimeoutException:
            pass

    def login(self, phone: str, expected_selector: str):
        self.wait_css("#loginForm")
        self.click(f'[data-action="demo-login"][data-phone="{phone}"]')
        self.wait_css(expected_selector)
        self.settle()

    def logout(self):
        self.settle()
        self.click('[data-action="logout"]')
        self.wait_css("#loginForm")

    # ---- test steps ----
    def record_step(self, case_id: str, title: str, func):
        started = time.time()
        try:
            func()
        except Exception as exc:  # noqa: BLE001
            self.results.append(
                {
                    "case_id": case_id,
                    "title": title,
                    "outcome": "failed",
                    "duration_seconds": round(time.time() - started, 3),
                    "error": str(exc),
                }
            )
            raise
        self.results.append(
            {
                "case_id": case_id,
                "title": title,
                "outcome": "passed",
                "duration_seconds": round(time.time() - started, 3),
            }
        )

    def run(self):
        self.driver.get(self.base_url + "/")
        time.sleep(0.5)
        admin_token = self.api_login("13500000001")
        stats_before = self.api_get(admin_token, "/api/admin/stats")
        student_token = self.api_login("13800000001")
        state: dict = {}

        def ui_001():
            self.login("13800000001", ".shop-card")
            assert len(self.driver.find_elements(By.CSS_SELECTOR, ".shop-card")) >= 5

        def ui_002():
            self.click('[data-action="open-shop"][data-id="1"]')
            self.wait_css(".dish-row")
            self.click('[data-action="cart-plus"][data-id="101"]')
            time.sleep(0.2)
            self.click('[data-action="checkout"]')
            self.wait_css(".modal-sheet")
            Select(self.wait_css("#checkout-building")).select_by_value("1")
            self.wait_css("#checkout-room").send_keys("305")
            self.wait_css("#checkout-note").send_keys("UI smoke")

        def ui_003():
            self.click('[data-action="submit-order"]')
            self.wait_css(".order-hero")
            self.wait_css('[data-action="pay-order"]')
            orders = self.api_get(student_token, "/api/orders?page_size=50")["items"]
            latest = max(orders, key=lambda item: item["id"])
            assert latest["status"] == "PENDING_PAYMENT", latest["status"]
            state["order_id"] = latest["id"]
            state["order_no"] = latest["order_no"]

        def ui_004():
            self.click('[data-action="pay-order"]')
            self.wait_css(".pickup-code")
            code = self.wait_css(".pickup-code strong").text.strip()
            assert len(code) == 4 and code.isdigit(), code
            state["pickup_code"] = code
            detail = self.api_get(student_token, f"/api/orders/{state['order_id']}")
            assert detail["status"] == "PAID", detail["status"]
            self.wait_css('[data-action="cancel-order"]')

        def ui_005():
            self.logout()
            self.login("13900000001", ".stat-grid")
            order_id = state["order_id"]
            self.click(f'[data-action="shop-accept"][data-id="{order_id}"]')
            self.wait_css(f'[data-action="shop-ready"][data-id="{order_id}"]')
            self.click(f'[data-action="shop-ready"][data-id="{order_id}"]')
            time.sleep(0.5)
            self.settle()
            detail = self.api_get(student_token, f"/api/orders/{order_id}")
            assert detail["status"] == "READY_FOR_PICKUP", detail["status"]

        def ui_006():
            self.logout()
            self.login("13700000001", ".task-list")
            order_id = state["order_id"]
            self.click(f'[data-action="runner-claim"][data-id="{order_id}"]')
            self.wait_css(f'[data-action="runner-deliver"][data-id="{order_id}"]')
            self.click(f'[data-action="runner-deliver"][data-id="{order_id}"]')
            self.wait_css('[data-action="runner-tab"][data-tab="done"].active')
            detail = self.api_get(student_token, f"/api/orders/{order_id}")
            assert detail["status"] == "AT_BUILDING", detail["status"]

        def ui_007():
            self.logout()
            self.login("13600000001", ".task-list")
            order_id = state["order_id"]
            self.click(f'[data-action="dorm-claim"][data-id="{order_id}"]')
            self.wait_css(f'[data-action="dorm-complete-open"][data-id="{order_id}"]')
            self.click(f'[data-action="dorm-complete-open"][data-id="{order_id}"]')
            self.wait_css("#pickup-code-input").send_keys(state["pickup_code"])
            self.click('[data-action="dorm-complete-submit"]')
            self.wait_css('[data-action="dorm-tab"][data-tab="done"].active')
            detail = self.api_get(student_token, f"/api/orders/{order_id}")
            assert detail["status"] == "COMPLETED", detail["status"]

        def ui_008():
            self.logout()
            self.login("13500000001", ".stat-grid")
            stats_after = self.api_get(admin_token, "/api/admin/stats")
            assert stats_after["total_orders"] == stats_before["total_orders"] + 1
            assert stats_after["completed_orders"] == stats_before["completed_orders"] + 1
            page_text = self.driver.find_element(By.TAG_NAME, "main").text
            assert "已完成" in page_text
            state["stats_after"] = stats_after

        def ui_009():
            self.logout()
            self.login("13800000001", ".shop-card")
            self.click('[data-action="student-tab"][data-tab="orders"]')
            self.wait_css(".order-list")
            card = self.wait_css(f'[data-action="open-order"][data-id="{state["order_id"]}"]')
            text = card.text
            assert "已送达" in text, text

        steps = [
            ("UI-001", "登录学生账号并展示店铺列表", ui_001),
            ("UI-002", "进入店铺、加购并打开结算弹窗", ui_002),
            ("UI-003", "提交订单并进入待支付详情", ui_003),
            ("UI-004", "模拟支付后显示取餐码", ui_004),
            ("UI-005", "食堂窗口接单并出餐", ui_005),
            ("UI-006", "校内配送员接取任务并送达宿舍楼", ui_006),
            ("UI-007", "宿舍送餐员输入取餐码完成配送", ui_007),
            ("UI-008", "管理员统计的完成订单数增加 1", ui_008),
            ("UI-009", "学生订单列表显示已送达", ui_009),
        ]
        failed = False
        error = None
        for case_id, title, func in steps:
            try:
                self.record_step(case_id, title, func)
            except Exception as exc:  # noqa: BLE001
                failed = True
                error = str(exc)
                break
        return {
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "base_url": self.base_url,
            "browser": "Microsoft Edge (headless)",
            "total": len(self.results),
            "passed": sum(1 for item in self.results if item["outcome"] == "passed"),
            "failed": sum(1 for item in self.results if item["outcome"] == "failed"),
            "aborted": failed,
            "error": error,
            "steps": self.results,
            "order_id": state.get("order_id"),
            "order_no": state.get("order_no"),
        }

    def close(self):
        try:
            logs = self.driver.get_log("browser")
            severe = [entry for entry in logs if entry.get("level") == "SEVERE"]
            if severe:
                print("Browser SEVERE logs:")
                for entry in severe:
                    print(" ", entry.get("message"))
        except Exception as exc:  # noqa: BLE001
            print("could not read browser logs:", exc)
        self.driver.quit()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Selenium UI smoke flow")
    parser.add_argument("--base-url", default="http://127.0.0.1:8800")
    parser.add_argument("--results", default=str(ROOT / "evidence" / "ui_smoke_results.json"))
    args = parser.parse_args(argv)
    smoke = UiSmoke(args.base_url, Path(args.results))
    try:
        result = smoke.run()
    finally:
        smoke.close()
    results_path = Path(args.results)
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("total", "passed", "failed", "aborted", "error")}, ensure_ascii=False))
    if result["failed"] or result["aborted"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
