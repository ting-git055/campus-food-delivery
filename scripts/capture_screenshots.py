"""Capture README/portfolio screenshots with a headless Edge browser.

Prerequisites:
    - A server on --base-url with demo data created by scripts/seed_demo.py.
    - selenium installed and Microsoft Edge available.

Usage:
    python scripts/capture_screenshots.py --base-url http://127.0.0.1:8800
"""
from __future__ import annotations

import argparse
import base64
import math
import time
from pathlib import Path

import requests
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait


class Screenshotter:
    def __init__(self, base_url: str, out_dir: Path):
        self.base_url = base_url.rstrip("/")
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.driver = self._make_driver()
        self.wait = WebDriverWait(self.driver, 25)

    def _make_driver(self):
        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1440,1100")
        options.add_argument("--lang=zh-CN")
        options.add_argument("--hide-scrollbars")
        options.add_argument("--disable-gpu")
        options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        return webdriver.Edge(options=options)

    # ---- generic helpers ----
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

    def save(self, name: str, *, full_page: bool = False):
        self.driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(0.25)
        path = self.out_dir / name
        if full_page:
            metrics = self.driver.execute_cdp_cmd("Page.getLayoutMetrics", {})
            content = metrics.get("cssContentSize") or metrics.get("contentSize")
            width = math.ceil(content["width"])
            height = math.ceil(content["height"])
            self.driver.execute_cdp_cmd(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
            )
            time.sleep(0.3)
            result = self.driver.execute_cdp_cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
            self.driver.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
            path.write_bytes(base64.b64decode(result["data"]))
        else:
            self.driver.save_screenshot(str(path))
        print(f"saved {path}")

    def login(self, phone: str, expected_selector: str):
        self.wait_css("#loginForm")
        self.click(f'[data-action="demo-login"][data-phone="{phone}"]')
        self.wait_css(expected_selector)
        # Let the login toast fade so it does not clutter the screenshot.
        time.sleep(3.0)

    def logout(self):
        time.sleep(0.2)
        self.click('[data-action="logout"]')
        self.wait_css("#loginForm")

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

    # ---- pages ----
    def capture(self):
        self.driver.get(self.base_url + "/")
        time.sleep(0.6)
        self.save("01-login.png")

        self.login("13800000001", ".shop-card")
        self.save("02-student-shops.png")

        self.click('[data-action="open-shop"][data-id="1"]')
        self.wait_css(".dish-row")
        self.click('[data-action="cart-plus"][data-id="101"]')
        self.click('[data-action="cart-plus"][data-id="101"]')
        self.click('[data-action="cart-plus"][data-id="104"]')
        time.sleep(0.3)
        self.save("03-student-shop-detail.png")

        self.click('[data-action="checkout"]')
        self.wait_css(".modal-sheet")
        Select(self.wait_css("#checkout-building")).select_by_value("1")
        self.wait_css("#checkout-room").send_keys("305")
        self.wait_css("#checkout-note").send_keys("少辣，不要香菜")
        time.sleep(0.3)
        self.save("04-student-checkout.png")
        self.click('[data-action="close-modal"]')
        time.sleep(0.2)

        self.click('[data-action="back-shops"]')
        self.wait_css(".shop-card")
        self.click('[data-action="student-tab"][data-tab="orders"]')
        self.wait_css(".order-list")
        self.save("05-student-orders.png")

        student_token = self.api_login("13800000001")
        orders = self.api_get(student_token, "/api/orders?page_size=50")["items"]
        paid_order = next(order for order in orders if order["status"] == "PAID")
        completed_order = next(order for order in orders if order["status"] == "COMPLETED")

        self.click(f'[data-action="open-order"][data-id="{paid_order["id"]}"]')
        self.wait_css(".order-hero")
        self.save("06-student-order-detail.png")

        self.click('[data-action="back-orders"]')
        self.wait_css(".order-list")
        self.click(f'[data-action="open-order"][data-id="{completed_order["id"]}"]')
        self.wait_css(".order-hero")
        self.save("07-student-order-completed.png")

        self.logout()

        self.login("13900000001", ".stat-grid")
        self.wait_css(".task-card")
        self.save("08-canteen-workbench.png")
        self.logout()

        self.login("13900000004", ".stat-grid")
        self.wait_css(".task-card")
        self.save("09-merchant-workbench.png")
        self.logout()

        self.login("13700000001", ".task-list")
        self.save("10-runner-tasks.png")
        self.logout()

        self.login("13600000001", ".task-list")
        self.save("11-dorm-open-tasks.png")
        self.click('[data-action="dorm-tab"][data-tab="mine"]')
        self.wait_css(".task-list")
        time.sleep(0.3)
        self.save("12-dorm-my-tasks.png")
        self.logout()

        self.login("13500000001", ".stat-grid")
        self.save("13-admin-dashboard.png", full_page=True)
        self.logout()

        # Mobile-width screenshot of the student shop list.
        self.login("13800000001", ".shop-card")
        self.driver.execute_cdp_cmd(
            "Emulation.setDeviceMetricsOverride",
            {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
        )
        time.sleep(0.4)
        self.save("14-mobile-student-shops.png")
        self.driver.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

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
    parser = argparse.ArgumentParser(description="Capture portfolio screenshots")
    parser.add_argument("--base-url", default="http://127.0.0.1:8800")
    parser.add_argument("--out-dir", default=str(Path(__file__).resolve().parent.parent / "docs" / "screenshots"))
    args = parser.parse_args(argv)
    shot = Screenshotter(args.base_url, Path(args.out_dir))
    try:
        shot.capture()
    finally:
        shot.close()


if __name__ == "__main__":
    main()
