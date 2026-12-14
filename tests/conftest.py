from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sut import db as dbmod  # noqa: E402
from tests.helpers import login  # noqa: E402


class Api:
    """Tiny HTTP client used by the black-box tests."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()

    def request(self, method: str, path: str, token: str | None = None, payload=None, headers=None):
        request_headers = dict(headers or {})
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        return self.session.request(
            method,
            self.base_url + path,
            json=payload,
            headers=request_headers,
            timeout=30,
        )

    def get(self, path: str, token: str | None = None, headers=None):
        return self.request("GET", path, token=token, headers=headers)

    def post(self, path: str, token: str | None = None, payload=None, headers=None):
        return self.request("POST", path, token=token, payload=payload, headers=headers)

    def close(self):
        self.session.close()


class ServerHandle:
    def __init__(self, base_url: str, db_path: Path, proc: subprocess.Popen, stdout_path: Path, stderr_path: Path):
        self.url = base_url
        self.db_path = db_path
        self.proc = proc
        self.stdout_path = stdout_path
        self.stderr_path = stderr_path

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


def _reset_database(db_path: Path) -> None:
    """Drop all application tables and re-seed the same database file.

    The server keeps no persistent SQLite connection (it opens one per
    request), so resetting the file between tests is fast and safe.
    """
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        for table in tables:
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        try:
            conn.execute("DELETE FROM sqlite_sequence")
        except sqlite3.OperationalError:
            pass
        conn.commit()
    finally:
        conn.close()
    dbmod.init_db(db_path, seed=True)


@pytest.fixture(scope="session")
def _server_process(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("campus-server")
    db_path = tmp_path / "campus-test.db"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONPATH"] = str(ROOT)
    stdout_path = tmp_path / "server.stdout.log"
    stderr_path = tmp_path / "server.stderr.log"
    stdout = open(stdout_path, "wb")
    stderr = open(stderr_path, "wb")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "sut.server",
            "--port",
            str(port),
            "--db",
            str(db_path),
            "--quiet",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=stdout,
        stderr=stderr,
    )
    stdout.close()
    stderr.close()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    ready = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            response = requests.get(base_url + "/api/health", timeout=1)
            if response.status_code == 200:
                ready = True
                break
        except requests.RequestException:
            pass
        time.sleep(0.1)

    if not ready:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        stderr_text = stderr_path.read_text(encoding="utf-8", errors="ignore")
        stdout_text = stdout_path.read_text(encoding="utf-8", errors="ignore")
        raise RuntimeError(f"server failed to start\nstdout:\n{stdout_text}\nstderr:\n{stderr_text}")

    handle = ServerHandle(base_url, db_path, proc, stdout_path, stderr_path)
    try:
        yield handle
    finally:
        handle.stop()


@pytest.fixture
def server(_server_process):
    """Shared server process, with a freshly seeded database for every test."""
    _reset_database(_server_process.db_path)
    return _server_process


@pytest.fixture
def api(server):
    client = Api(server.url)
    try:
        yield client
    finally:
        client.close()


# ---------------------------------------------------------------------------
# Actor tokens. They are lazily created only when a test asks for them.
# ---------------------------------------------------------------------------
def _actor(phone: str):
    def token_fixture(api):
        return login(api, phone)

    return token_fixture


student = pytest.fixture(name="student")(_actor("13800000001"))
student2 = pytest.fixture(name="student2")(_actor("13800000002"))
student3 = pytest.fixture(name="student3")(_actor("13800000003"))
canteen = pytest.fixture(name="canteen")(_actor("13900000001"))
canteen2 = pytest.fixture(name="canteen2")(_actor("13900000002"))
canteen3 = pytest.fixture(name="canteen3")(_actor("13900000003"))
merchant = pytest.fixture(name="merchant")(_actor("13900000004"))
merchant2 = pytest.fixture(name="merchant2")(_actor("13900000005"))
runner = pytest.fixture(name="runner")(_actor("13700000001"))
runner2 = pytest.fixture(name="runner2")(_actor("13700000002"))
dorm = pytest.fixture(name="dorm")(_actor("13600000001"))
dorm_second = pytest.fixture(name="dorm_second")(_actor("13600000004"))
dorm2 = pytest.fixture(name="dorm2")(_actor("13600000002"))
dorm3 = pytest.fixture(name="dorm3")(_actor("13600000003"))
admin = pytest.fixture(name="admin")(_actor("13500000001"))


# ---------------------------------------------------------------------------
# Test result collector: writes evidence/test_results.json when
# PYTEST_RESULTS_PATH is set. Case metadata comes from the first line of the
# test docstring, e.g. "TC-AUTH-001 登录成功返回 token".
# ---------------------------------------------------------------------------
_case_meta: dict[str, dict] = {}
_results: list[dict] = []


def pytest_collection_modifyitems(items):
    for item in items:
        doc = (getattr(item.function, "__doc__", "") or "").strip()
        first_line = doc.splitlines()[0].strip() if doc else item.name
        match = re.match(r"^(TC-[A-Z]+-\d+)\s+(.*)$", first_line)
        if match:
            case_id, title = match.group(1), match.group(2)
        else:
            case_id, title = "", first_line
        _case_meta[item.nodeid] = {"case_id": case_id, "title": title}


def pytest_runtest_logreport(report):
    if report.when != "call":
        return
    meta = _case_meta.get(report.nodeid, {})
    _results.append(
        {
            "nodeid": report.nodeid,
            "case_id": meta.get("case_id", ""),
            "title": meta.get("title", ""),
            "outcome": report.outcome,
            "duration_seconds": round(report.duration, 3),
        }
    )


def pytest_sessionfinish(session, exitstatus):
    result_path = os.environ.get("PYTEST_RESULTS_PATH")
    if not result_path:
        return
    output = Path(result_path)
    if not output.is_absolute():
        output = ROOT / output
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    for result in _results:
        counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "python": sys.version.split()[0],
        "total": len(_results),
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "exitstatus": int(exitstatus),
        "tests": sorted(_results, key=lambda item: item["nodeid"]),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
