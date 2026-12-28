# -*- coding: utf-8 -*-
"""波次 0 基线测试 A：契约快照 / 启动入口 / init_db / 备份线程。

所有服务与数据库操作均在 harness 的临时副本中进行，不触碰源码 data/ 与 dist/。
运行：
    .\.venv38\Scripts\python.exe tests\audit\test_contract_startup.py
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

BASELINE_DIR = ROOT / "out" / "refactor" / "baseline"
MARKER = "AGENT_A_JSON:"


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _first_diff(a, b, path="$"):
    """返回两个 JSON 值的第一个差异描述；相等返回 None。"""
    if type(a) is not type(b):
        return "%s: type %s != %s" % (path, type(a).__name__, type(b).__name__)
    if isinstance(a, dict):
        ka, kb = set(a.keys()), set(b.keys())
        if ka != kb:
            only_a = sorted(ka - kb)
            only_b = sorted(kb - ka)
            return "%s: keys differ only_current=%s only_baseline=%s" % (
                path,
                only_a[:10],
                only_b[:10],
            )
        for key in sorted(ka):
            diff = _first_diff(a[key], b[key], "%s.%s" % (path, key))
            if diff:
                return diff
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return "%s: len %d != %d" % (path, len(a), len(b))
        for idx, (x, y) in enumerate(zip(a, b)):
            diff = _first_diff(x, y, "%s[%d]" % (path, idx))
            if diff:
                return diff
        return None
    if a != b:
        return "%s: %r != %r" % (path, a, b)
    return None


def _run_copy_script(work, script, extra_args=None):
    args = [sys.executable, "-c", script, str(work)]
    if extra_args:
        args.extend(extra_args)
    proc = subprocess.run(
        args,
        cwd=str(work),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    return proc.returncode, stdout, stderr


def _parse_marker(stdout, stderr, rc):
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    raise AssertionError(
        "子进程未输出结果标记 rc=%s\nstdout:\n%s\nstderr:\n%s" % (rc, stdout, stderr)
    )


def _fresh_work():
    work = Path(tempfile.mkdtemp(prefix="zyerp_agentA_"))
    harness.copy_project(work)
    return work


def _norm_path(path):
    """Windows 下统一大小写与分隔符后比较路径归属。"""
    return os.path.normcase(str(Path(path).resolve()))


def _is_inside(path, parent):
    return _norm_path(path).startswith(_norm_path(parent))


# ---------------------------------------------------------------- 1. 契约快照


def test_contract_snapshot_matches_baseline():
    out_dir = Path(tempfile.mkdtemp(prefix="zyerp_agentA_contract_"))
    try:
        summary = harness.snapshot_contract(out_dir)
        baseline_meta = _load_json(BASELINE_DIR / "meta.json")
        baseline_routes = _load_json(BASELINE_DIR / "routes.json")
        baseline_openapi = _load_json(BASELINE_DIR / "openapi.json")

        current_meta = _load_json(out_dir / "meta.json")
        current_routes = _load_json(out_dir / "routes.json")
        current_openapi = _load_json(out_dir / "openapi.json")

        assert summary["title"] == baseline_meta["title"], (
            "title 不一致: %r != %r" % (summary["title"], baseline_meta["title"])
        )
        assert summary["version"] == baseline_meta["version"], (
            "version 不一致: %r != %r" % (summary["version"], baseline_meta["version"])
        )
        assert summary["route_count"] == baseline_meta["route_count"], (
            "route_count 不一致: %r != %r"
            % (summary["route_count"], baseline_meta["route_count"])
        )
        assert current_meta == baseline_meta, "meta.json 不一致: %s" % _first_diff(
            current_meta, baseline_meta
        )

        assert current_openapi.get("info", {}).get("title") == baseline_meta["title"]
        assert current_openapi.get("info", {}).get("version") == baseline_meta["version"]

        openapi_diff = _first_diff(current_openapi, baseline_openapi)
        assert openapi_diff is None, "OpenAPI 与基线不一致: %s" % openapi_diff

        assert len(current_routes) == baseline_meta["route_count"], (
            "路由数量 %d != 基线 %d" % (len(current_routes), baseline_meta["route_count"])
        )
        routes_diff = _first_diff(current_routes, baseline_routes)
        assert routes_diff is None, "路由清单与基线不一致: %s" % routes_diff
    finally:
        shutil.rmtree(str(out_dir), ignore_errors=True)


# ---------------------------------------------------------------- 2. 入口与启动


def test_startup_health_login_static_redirects():
    with harness.RunningApp() as app:
        anon = app.client()

        # /api/health
        status, _headers, body = anon.get("/api/health")
        assert status == 200, "health status=%s body=%r" % (status, body)
        assert isinstance(body, dict), "health 非 JSON: %r" % (body,)
        assert body.get("ok") is True, "health ok=%r" % (body.get("ok"),)
        assert body.get("app") == "zyerp", "health app=%r" % (body.get("app"),)
        assert body.get("version") == "1.3.6", "health version=%r" % (body.get("version"),)
        assert isinstance(body.get("db"), dict), "health 缺少 db 信息"
        assert _is_inside(body["db"].get("db_path", ""), app.work), (
            "health db_path 不在临时副本内: %r" % (body["db"].get("db_path"),)
        )

        # 未登录 /api/me -> 401
        status, _headers, body = anon.get("/api/me")
        assert status == 401, "匿名 /api/me status=%s body=%r" % (status, body)

        # admin 登录与 /api/me
        login_client = app.client()
        status, _headers, body = login_client.login()
        assert status == 200, "admin 登录失败 status=%s body=%r" % (status, body)
        assert isinstance(body, dict) and body.get("ok") is True, "登录响应异常: %r" % (body,)
        assert body.get("user", {}).get("username") == "admin", "登录用户异常: %r" % (body,)

        admin = app.admin_client()
        status, _headers, body = admin.get("/api/me")
        assert status == 200, "/api/me status=%s body=%r" % (status, body)
        assert body.get("username") == "admin", "/api/me username=%r" % (body.get("username"),)
        assert body.get("role") == "管理员", "/api/me role=%r" % (body.get("role"),)
        assert isinstance(body.get("id"), int) and body["id"] > 0, "/api/me id=%r" % (body.get("id"),)

        # /login 页面
        status, headers, raw = anon.get("/login", raw=True)
        assert status == 200, "/login status=%s" % (status,)
        assert "text/html" in headers.get("content-type", ""), (
            "/login content-type=%r" % (headers.get("content-type"),)
        )
        login_html = raw.decode("utf-8", "replace")
        assert "<html" in login_html.lower(), "/login 不是 HTML 页面"
        assert "登录" in login_html, "/login 页面缺少登录标题"
        assert "版本号：1.3.6" in login_html, "/login 页面缺少版本号标识"

        # /static 真实文件（逐字节一致）
        status, headers, raw = anon.get("/static/css/app.css", raw=True)
        assert status == 200, "/static/css/app.css status=%s" % (status,)
        assert "text/css" in headers.get("content-type", ""), (
            "static content-type=%r" % (headers.get("content-type"),)
        )
        expected_css = (ROOT / "static" / "css" / "app.css").read_bytes()
        assert raw == expected_css, "/static/css/app.css 内容与源码不一致"

        # 首页 "/" 未登录：307 -> /dashboard，且非 API 响应带 no-store
        anon_nr = app.client(follow_redirects=False)
        status, headers, _body = anon_nr.get("/")
        assert status == 307, "匿名 / status=%s" % (status,)
        assert headers.get("location") == "/dashboard", (
            "匿名 / location=%r" % (headers.get("location"),)
        )
        assert headers.get("cache-control") == "no-store", (
            "匿名 / cache-control=%r" % (headers.get("cache-control"),)
        )

        # 首页 "/" 已登录（管理员）：307 -> /dashboard，跟随重定向得到看板页面
        admin_nr = app.admin_client(follow_redirects=False)
        status, headers, _body = admin_nr.get("/")
        assert status == 307, "管理员 / status=%s" % (status,)
        assert headers.get("location") == "/dashboard", (
            "管理员 / location=%r" % (headers.get("location"),)
        )

        status, headers, raw = admin.get("/", raw=True)
        assert status == 200, "管理员跟随 / 重定向 status=%s" % (status,)
        assert "text/html" in headers.get("content-type", ""), (
            "管理员首页 content-type=%r" % (headers.get("content-type"),)
        )
        home_html = raw.decode("utf-8", "replace")
        assert "<html" in home_html.lower(), "首页不是 HTML"
        assert "看板" in home_html, "首页内容不是 dashboard 页面"


# ---------------------------------------------------------------- 3. init_db


REQUIRED_TABLES = [
    "users",
    "sessions",
    "settings",
    "raw_varieties",
    "products",
    "raw_lots",
    "finished_lots",
    "orders",
    "stock_ledger",
    "scrap_requests",
    "inspection_reports",
]

EXPECTED_DEFAULT_SETTINGS = {
    "company_name": "五常市志盈米业有限公司",
    "default_quality_manager": "许国庆",
    "default_buyer": "李明",
    "default_handler": "许国庆",
    "default_keeper": "李顺志",
    "inspection_verifier": "许国庆",
    "inspection_inspector": "李顺志",
    "inspection_approver": "许国庆",
    "default_sampling_place": "成品库",
    "stock_warn_raw_tons": "",
    "stock_warn_finished_tons": "",
}

INIT_DB_SCRIPT = r"""
import json, sqlite3, sys
sys.path.insert(0, sys.argv[1])
import database

database.init_db()
database.init_db()  # 二次调用应保持幂等
conn = sqlite3.connect(str(database.DB_PATH))
conn.row_factory = sqlite3.Row
try:
    tables = sorted(r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"))
    users = [dict(r) for r in conn.execute(
        "SELECT username, display_name, role, enabled FROM users")]
    settings = {r["key"]: r["value"] for r in conn.execute(
        "SELECT key, value FROM settings")}
    varieties = [r["name"] for r in conn.execute(
        "SELECT name FROM raw_varieties ORDER BY id")]
finally:
    conn.close()
print("AGENT_A_JSON:" + json.dumps({
    "tables": tables,
    "users": users,
    "settings": settings,
    "varieties": varieties,
    "db_path": str(database.DB_PATH),
}, ensure_ascii=False))
"""


def test_init_db_creates_tables_admin_settings():
    work = _fresh_work()
    try:
        rc, stdout, stderr = _run_copy_script(work, INIT_DB_SCRIPT)
        assert rc == 0, "init_db 子进程失败 rc=%s\nstdout:\n%s\nstderr:\n%s" % (
            rc, stdout, stderr
        )
        data = _parse_marker(stdout, stderr, rc)

        assert _is_inside(data["db_path"], work), (
            "init_db 使用了非临时库: %r" % (data["db_path"],)
        )
        for table in REQUIRED_TABLES:
            assert table in data["tables"], "缺少表 %s（现有表: %s）" % (
                table, data["tables"]
            )

        assert len(data["users"]) == 1, "空库应只种一个 admin，实际: %r" % (data["users"],)
        admin = data["users"][0]
        assert admin["username"] == "admin", "默认用户不是 admin: %r" % (admin,)
        assert admin["role"] == "管理员", "默认用户角色异常: %r" % (admin,)
        assert admin["enabled"] == 1, "默认 admin 未启用: %r" % (admin,)

        for key, expected in EXPECTED_DEFAULT_SETTINGS.items():
            assert key in data["settings"], "缺少默认 settings 项 %s" % key
            assert data["settings"][key] == expected, (
                "settings[%s]=%r != %r" % (key, data["settings"][key], expected)
            )

        for name in ("稻花香2号", "中科发五水稻", "香7", "绥粳18"):
            assert name in data["varieties"], "缺少默认原粮品种 %s" % name
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------- 4. 备份线程


BACKUP_THREAD_SCRIPT = r"""
import json, os, sqlite3, sys, threading
sys.path.insert(0, sys.argv[1])

captured = []

class RecordingThread(object):
    def __init__(self, *args, **kwargs):
        target = kwargs.get("target")
        if target is None and args:
            target = args[0]
        captured.append({
            "target": getattr(target, "__name__", None),
            "daemon": kwargs.get("daemon"),
            "started": False,
        })
        self._target = target

    def start(self):
        captured[-1]["started"] = True

    def join(self, *args, **kwargs):
        pass

    def is_alive(self):
        return False

threading.Thread = RecordingThread

import main
import database

result = {
    "captured": captured,
    "app_version": main.app.version,
    "has_backup_loop": callable(getattr(main, "_backup_loop", None)),
    "backup_callable": callable(getattr(database, "backup_database", None)),
}
if result["backup_callable"]:
    dest = database.backup_database(kind="manual")
    result["backup_dest"] = str(dest)
    result["backup_exists"] = os.path.isfile(str(dest))
    conn = sqlite3.connect(str(dest))
    try:
        result["backup_tables"] = sorted(
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        )
    finally:
        conn.close()
print("AGENT_A_JSON:" + json.dumps(result, ensure_ascii=False))
"""


def test_backup_thread_and_backup_database():
    work = _fresh_work()
    try:
        rc, stdout, stderr = _run_copy_script(work, BACKUP_THREAD_SCRIPT)
        assert rc == 0, "导入 main 子进程失败 rc=%s\nstdout:\n%s\nstderr:\n%s" % (
            rc, stdout, stderr
        )
        data = _parse_marker(stdout, stderr, rc)

        assert data["app_version"] == "1.3.6", "app.version=%r" % (data["app_version"],)
        assert data["has_backup_loop"] is True, "main 缺少可调用的 _backup_loop"

        loops = [t for t in data["captured"] if t["target"] == "_backup_loop"]
        assert len(loops) == 1, "导入 main 应恰好启动一个 _backup_loop 线程，实际: %r" % (
            data["captured"],
        )
        loop = loops[0]
        assert loop["daemon"] is True, "_backup_loop 线程不是 daemon: %r" % (loop,)
        assert loop["started"] is True, "_backup_loop 线程未启动: %r" % (loop,)

        assert data["backup_callable"] is True, "database.backup_database 不可调用"
        assert data["backup_exists"] is True, "backup_database 未生成备份文件: %r" % (
            data.get("backup_dest"),
        )
        assert _is_inside(data["backup_dest"], work), "备份写到了临时副本之外: %r" % (
            data["backup_dest"],
        )
        assert "users" in data["backup_tables"], "备份库缺少 users 表: %r" % (
            data["backup_tables"],
        )
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


# ---------------------------------------------------------------- 运行入口


def main():
    tests = [
        ("contract_snapshot_matches_baseline", test_contract_snapshot_matches_baseline),
        ("startup_health_login_static_redirects", test_startup_health_login_static_redirects),
        ("init_db_creates_tables_admin_settings", test_init_db_creates_tables_admin_settings),
        ("backup_thread_and_backup_database", test_backup_thread_and_backup_database),
    ]
    failed = 0
    started = time.time()
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print("PASS %s (%.2fs)" % (name, time.time() - t0))
        except Exception as exc:
            failed += 1
            print("FAIL %s (%.2fs): %s: %s" % (
                name, time.time() - t0, type(exc).__name__, exc
            ))
    total = len(tests)
    print("SUMMARY test_contract_startup: %d/%d passed, %d failed, %.2fs" % (
        total - failed, total, failed, time.time() - started
    ))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
