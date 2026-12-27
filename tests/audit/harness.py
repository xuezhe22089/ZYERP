# -*- coding: utf-8 -*-
"""ZYERP 审计/重构隔离测试底座。

职责：
- 把源码复制到临时目录（绝不复制 data/）；
- 在临时目录初始化空数据库并把 admin 密码重置为测试密码；
- 用 Python 3.8 解释器在随机空闲端口启动 uvicorn main:app；
- 提供带 Cookie 的 HTTP 客户端；
- 在临时副本中导入 main:app 导出 OpenAPI 与全量路由清单；
- 退出时清理子进程和临时目录。

用法（在测试文件中）：
    from harness import RunningApp
    with RunningApp() as app:
        client = app.admin_client()
        status, headers, body = client.get("/api/health")
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "audit_admin_pw_2026"

COPY_FILES = [
    "main.py",
    "database.py",
    "inspection_api.py",
    "excel_export.py",
    "security.py",
    "run_server.py",
    "print_screenshot.py",
]
OPTIONAL_FILES = ["version.py", "common.py", "auth.py", "schemas.py"]
COPY_DIRS = ["static", "desktop", "templates"]
OPTIONAL_DIRS = ["api", "services"]


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def copy_project(dest):
    """复制源码到临时目录；不复制 data/backups/out/dist/.git 等。"""
    dest = Path(dest)
    for name in COPY_FILES + OPTIONAL_FILES:
        src = ROOT / name
        if src.is_file():
            shutil.copy2(str(src), str(dest / name))
    for name in COPY_DIRS + OPTIONAL_DIRS:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(
                str(src),
                str(dest / name),
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
    for name in ("data", "backups", "out"):
        (dest / name).mkdir(parents=True, exist_ok=True)
    return dest


def _prepare_db(work):
    """在临时副本里初始化数据库并把 admin 密码改成测试密码。"""
    script = r"""
import sys
sys.path.insert(0, sys.argv[1])
import database
import security

database.init_db()
salt, password_hash = security.hash_password(sys.argv[2])
conn = database.connect()
try:
    conn.execute(
        "UPDATE users SET salt=?, password_hash=? WHERE username='admin'",
        (salt, password_hash),
    )
    conn.commit()
finally:
    conn.close()
print("HARNESS_DB_READY")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(work), ADMIN_PASSWORD],
        cwd=str(work),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    output = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0 or "HARNESS_DB_READY" not in output:
        raise RuntimeError("prepare temp db failed:\n" + output)


def dump_contract(work):
    """在临时副本中导入 main:app，返回 title/version/openapi/全量路由。"""
    script = r"""
import json
import sys

sys.path.insert(0, sys.argv[1])
import main

app = main.app
routes = []
for route in app.routes:
    routes.append(
        {
            "path": getattr(route, "path", None),
            "name": getattr(route, "name", None),
            "methods": sorted(getattr(route, "methods", None) or []),
            "type": type(route).__name__,
        }
    )
routes.sort(key=lambda r: (str(r["path"]), r["name"] or "", ",".join(r["methods"]), r["type"]))
payload = {
    "title": app.title,
    "version": app.version,
    "openapi": app.openapi(),
    "routes": routes,
}
sys.stdout.write("HARNESS_CONTRACT_JSON:" + json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(work)],
        cwd=str(work),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    marker = "HARNESS_CONTRACT_JSON:"
    for line in stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker):])
    raise RuntimeError(
        "dump contract failed rc=%s\nstdout:\n%s\nstderr:\n%s"
        % (proc.returncode, stdout, stderr)
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client(object):
    """带 Cookie 的最小 HTTP 客户端，返回 (status, headers_lower, body)。"""

    def __init__(self, base_url, user_agent=None, follow_redirects=True):
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent or "ZYERP-Audit-Client"
        self.follow_redirects = follow_redirects
        self.jar = CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.jar)]
        if not follow_redirects:
            handlers.append(_NoRedirect())
        self.opener = urllib.request.build_opener(*handlers)
        self.last_url = None

    def request(self, method, path, data=None, timeout=30, raw=False):
        url = path if path.startswith("http") else self.base_url + path
        body = None
        headers = {"User-Agent": self.user_agent}
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            resp = self.opener.open(req, timeout=timeout)
            content = resp.read()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            self.last_url = resp.geturl()
        except urllib.error.HTTPError as exc:
            content = exc.read()
            status = exc.code
            resp_headers = {k.lower(): v for k, v in exc.headers.items()}
            self.last_url = exc.geturl() if hasattr(exc, "geturl") else url
        if raw:
            return status, resp_headers, content
        text = content.decode("utf-8", "replace")
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = text
        return status, resp_headers, parsed

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, data=None, **kwargs):
        return self.request("POST", path, data if data is not None else {}, **kwargs)

    def put(self, path, data=None, **kwargs):
        return self.request("PUT", path, data if data is not None else {}, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def login(self, username=ADMIN_USERNAME, password=ADMIN_PASSWORD):
        return self.post("/api/login", {"username": username, "password": password})


class RunningApp(object):
    """临时副本 + 临时空数据库 + 随机端口 uvicorn。"""

    def __init__(self, cleanup=True, startup_timeout=45):
        self.cleanup = cleanup
        self.startup_timeout = startup_timeout
        self.work = None
        self.port = None
        self.base_url = None
        self.proc = None
        self.log_path = None
        self._log_fh = None

    def start(self):
        self.work = Path(tempfile.mkdtemp(prefix="zyerp_audit_"))
        copy_project(self.work)
        _prepare_db(self.work)
        self.port = free_port()
        self.base_url = "http://127.0.0.1:%d" % self.port
        self.log_path = self.work / "out" / "uvicorn.log"
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        self._log_fh = open(str(self.log_path), "ab")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
            ],
            cwd=str(self.work),
            env=env,
            stdout=self._log_fh,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + self.startup_timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("uvicorn exited early:\n" + self.read_log())
            try:
                with urllib.request.urlopen(self.base_url + "/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        return self
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("uvicorn start timeout:\n" + self.read_log())

    def read_log(self):
        if self.log_path and Path(self.log_path).exists():
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        return ""

    def client(self, **kwargs):
        return Client(self.base_url, **kwargs)

    def admin_client(self, **kwargs):
        client = Client(self.base_url, **kwargs)
        status, _, body = client.login()
        if status != 200:
            raise RuntimeError("admin login failed: %s %s" % (status, body))
        return client

    def stop(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=8)
                except Exception:
                    self.proc.kill()
                    self.proc.wait(timeout=8)
            self.proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None
        if self.cleanup and self.work is not None:
            shutil.rmtree(str(self.work), ignore_errors=True)
            self.work = None

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()
        return False


def snapshot_contract(output_dir=None):
    """在临时副本中导出当前源码的契约快照到 JSON 文件。"""
    output_dir = Path(output_dir) if output_dir else (ROOT / "out" / "refactor")
    output_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="zyerp_contract_"))
    try:
        copy_project(work)
        _prepare_db(work)
        payload = dump_contract(work)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
    files = {
        "openapi.json": payload["openapi"],
        "routes.json": payload["routes"],
        "meta.json": {
            "title": payload["title"],
            "version": payload["version"],
            "route_count": len(payload["routes"]),
        },
    }
    for name, value in files.items():
        path = output_dir / name
        path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return {
        "output_dir": str(output_dir),
        "route_count": len(payload["routes"]),
        "title": payload["title"],
        "version": payload["version"],
    }


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "snapshot":
        target = sys.argv[2] if len(sys.argv) > 2 else None
        print(json.dumps(snapshot_contract(target), ensure_ascii=False))
    elif len(sys.argv) > 1 and sys.argv[1] == "smoke":
        with RunningApp() as app:
            print("work=" + str(app.work))
            print("base_url=" + app.base_url)
            c = app.admin_client()
            print(c.get("/api/health"))
            print(c.get("/api/me"))
    else:
        print("usage: python tests/audit/harness.py snapshot [output_dir] | smoke")
