# -*- coding: utf-8 -*-
"""验证请求级认证缓存：同一请求只查询一次会话。

在临时副本中启动真实 uvicorn 服务，monkeypatch database.connect 统计查询次数：
- /api/me 带有效 Cookie：中间件与 get_current_user 共享缓存，只查 1 次；
- /dashboard 带有效 Cookie：中间件与页面处理器共享缓存，只查 1 次；
- 无 Cookie / 无效 Cookie：不重复查询，且 401 文案保持原样。
运行：
    .\.venv38\Scripts\python.exe tests\audit\test_auth_query_cache.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import harness  # noqa: E402

PROBE = r"""
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

sys.path.insert(0, os.getcwd())
import database
import main
import uvicorn

token = secrets.token_urlsafe(32)
conn = database.connect()
try:
    row = conn.execute("SELECT id FROM users WHERE username='admin'").fetchone()
    now = datetime.now()
    conn.execute(
        "INSERT INTO sessions(token, user_id, expires_at, created_at) VALUES (?,?,?,?)",
        (
            token,
            row["id"],
            (now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
            now.strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    conn.commit()
finally:
    conn.close()

real_connect = database.connect
counter = {"n": 0}


def counted_connect(*args, **kwargs):
    counter["n"] += 1
    return real_connect(*args, **kwargs)


database.connect = counted_connect

port = int(sys.argv[1])
server = uvicorn.Server(
    uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning")
)
thread = threading.Thread(target=server.run, daemon=True)
thread.start()
deadline = time.time() + 30
while not server.started:
    if time.time() > deadline:
        raise RuntimeError("server start timeout")
    time.sleep(0.1)


def call(path, cookie=None):
    headers = {}
    if cookie is not None:
        headers["Cookie"] = cookie
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), headers=headers, method="GET"
    )
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        status = resp.status
        body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read().decode("utf-8", "replace")
    try:
        parsed = json.loads(body)
    except Exception:
        parsed = None
    return status, parsed


def measure(label, path, cookie=None):
    counter["n"] = 0
    status, body = call(path, cookie)
    result[label] = {
        "status": status,
        "queries": counter["n"],
        "detail": body.get("detail") if isinstance(body, dict) else None,
    }


result = {}
valid_cookie = "zyerp_session=" + token
measure("me_with_cookie", "/api/me", valid_cookie)
measure("me_without_cookie", "/api/me")
measure("me_with_invalid_cookie", "/api/me", "zyerp_session=bad-token")
measure("dashboard_with_cookie", "/dashboard", valid_cookie)
measure("health_without_cookie", "/api/health")
server.should_exit = True
thread.join(5)
print("AUTH_CACHE_RESULT:" + json.dumps(result, ensure_ascii=False))
"""


def main():
    work = Path(tempfile.mkdtemp(prefix="zyerp_auth_cache_"))
    try:
        harness.copy_project(work)
        probe = work / "out" / "auth_cache_probe.py"
        probe.write_text(PROBE, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [sys.executable, str(probe), str(harness.free_port())],
            cwd=str(work),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        stdout = proc.stdout.decode("utf-8", "replace")
        stderr = proc.stderr.decode("utf-8", "replace")
        if proc.returncode != 0:
            print("PROBE FAILED rc=%s\nstdout:\n%s\nstderr:\n%s" % (
                proc.returncode, stdout, stderr
            ))
            return 1
        marker = "AUTH_CACHE_RESULT:"
        result = None
        for line in stdout.splitlines():
            if line.startswith(marker):
                result = json.loads(line[len(marker):])
                break
        if result is None:
            print("PROBE OUTPUT MISSING\nstdout:\n%s\nstderr:\n%s" % (stdout, stderr))
            return 1

        failures = []

        def expect(label, key, value):
            actual = result[label][key]
            if actual != value:
                failures.append("%s.%s: expected %r, got %r" % (label, key, value, actual))

        expect("me_with_cookie", "status", 200)
        expect("me_with_cookie", "queries", 1)
        expect("me_without_cookie", "status", 401)
        expect("me_without_cookie", "queries", 0)
        expect("me_without_cookie", "detail", "请先登录")
        expect("me_with_invalid_cookie", "status", 401)
        expect("me_with_invalid_cookie", "queries", 1)
        expect("me_with_invalid_cookie", "detail", "登录已失效，请重新登录")
        expect("dashboard_with_cookie", "status", 200)
        expect("dashboard_with_cookie", "queries", 1)
        expect("health_without_cookie", "status", 200)
        expect("health_without_cookie", "queries", 0)

        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        if failures:
            print("FAIL: " + "; ".join(failures))
            return 1
        print("SUMMARY test_auth_query_cache: ALL PASSED")
        return 0
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
