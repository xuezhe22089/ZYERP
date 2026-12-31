# -*- coding: utf-8 -*-
"""ZYERP 1.3 独立验收验证脚本（不修改生产代码与 tests/ 已有文件）。

特点：
- 自动把项目源码复制到临时目录，在临时副本和临时 SQLite 数据库上启动服务，不污染工作副本 data。
- 覆盖 P0 关键项：C-02 计算器、C-05/C-06 拆车、C-11 手机计算器与拆车同步、
  B 登录/三角色/服务端权限/停用会话、C 皮重 409/40 吨 409/14 列导出、
  D 生产扣减与不足拦截、E 检验草稿/签发/作废/锁定/复检、F 出库拦截/库存不足/销售快照、
  G 库存/追溯/看板口径、J 备份恢复、K 手机 UA 限制。
- 每个断言打印 PASS/FAIL，并把证据写入 acceptance_evidence.json 与 acceptance_evidence/ 目录。

用法（工作目录为 ZYERP_work）：
    set PYTHONIOENCODING=utf-8
    set QT_QPA_PLATFORM=offscreen
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe verify_acceptance.py
"""
import importlib.util
import io
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from http.cookiejar import CookieJar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.abspath(__file__))
WORK = tempfile.mkdtemp(prefix="zyerp_acceptance_")
EVID_DIR = os.path.join(ROOT, "acceptance_evidence")
EVID_JSON = os.path.join(ROOT, "acceptance_evidence.json")
DB_PATH = os.path.join(WORK, "data", "zyerp.db")
BASE_URL = ""
SERVER_PROC = None
SERVER_LOG = None

ADMIN_PASS = "admin123"
PRODUCT_NAME = "验收专用大米"
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/109.0.0.0 Mobile Safari/537.36"
)
IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
D_SPLIT = "2026-12-20"
D_TARE = "2026-12-21"
D_PROD = "2026-12-22"
D_40 = "2026-12-23"
D_ORDER = "2026-12-24"
D_MOBILE1 = "2026-12-25"
D_MOBILE2 = "2026-12-26"

RESULTS = []
CTX = {}


# ----------------------------- 基础工具 -----------------------------


def _safe(value, limit=700):
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = repr(value)
    if len(text) > limit:
        text = text[:limit] + "...(truncated)"
    return text


def check(case, name, cond, actual=None, expected=None):
    status = "PASS" if cond else "FAIL"
    rec = {
        "case": case,
        "name": name,
        "status": status,
        "expected": _safe(expected),
        "actual": _safe(actual),
    }
    RESULTS.append(rec)
    line = "[%s] %s | %s" % (status, case, name)
    if actual is not None:
        line += " | actual=%s" % _safe(actual, 260)
    if not cond and expected is not None:
        line += " | expected=%s" % _safe(expected, 200)
    print(line)
    sys.stdout.flush()
    return bool(cond)


def approx(a, b, tol=1e-6):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def run_group(label, fn):
    try:
        fn()
    except Exception as exc:
        traceback.print_exc()
        check(label + "-ERR", "分组 %s 执行异常：%s" % (label, exc), False,
              actual="%s: %s" % (type(exc).__name__, exc))


def hget(headers, key):
    for k, v in (headers or {}).items():
        if k.lower() == key.lower():
            return v
    return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class Client(object):
    def __init__(self, base_url, user_agent=None):
        self.base = base_url.rstrip("/")
        self.ua = user_agent or "ZYERP-Acceptance-Desktop-Client"
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.no_redirect = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())

    def call(self, method, path, data=None, raw=False, follow=True, params=None):
        if params:
            path = path + ("&" if "?" in path else "?") + urllib.parse.urlencode(params)
        url = self.base + path
        body = None
        headers = {"User-Agent": self.ua}
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = self.opener if follow else self.no_redirect
        try:
            resp = opener.open(req, timeout=30)
            content = resp.read()
            status = resp.status
            hdrs = dict(resp.headers.items())
            final_url = resp.geturl()
        except urllib.error.HTTPError as exc:
            content = exc.read()
            status = exc.code
            hdrs = dict(exc.headers.items())
            final_url = url
        if raw:
            return status, hdrs, content, final_url
        try:
            parsed = json.loads(content.decode("utf-8"))
        except Exception:
            parsed = content.decode("utf-8", "replace")
        return status, hdrs, parsed, final_url


def login(client, username, password):
    st, _, data, _ = client.call("POST", "/api/login", {"username": username, "password": password})
    return st, data


def db_rows(sql, params=()):
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def db_one(sql, params=()):
    rows = db_rows(sql, params)
    return rows[0] if rows else None


def full_items(conclusion="合格"):
    return [{"line_no": i, "measured_value": "0.01", "conclusion": conclusion} for i in range(1, 13)]


def load_xlsx(content):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    out = {}
    try:
        for ws in wb.worksheets:
            out[ws.title] = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    return out


def xlsm_meta(content):
    zf = zipfile.ZipFile(io.BytesIO(content))
    names = zf.namelist()
    wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
    ct = zf.read("[Content_Types].xml").decode("utf-8")
    return {
        "sheet_names": re.findall(r'<sheet name="([^"]+)"', wb_xml),
        "macro_ct": "macroEnabled.main+xml" in ct,
        "has_vba": any("vbaProject" in n for n in names),
    }


def cell_str(v):
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    if v is None:
        return ""
    return str(v)


def save_evidence_file(name, content):
    os.makedirs(EVID_DIR, exist_ok=True)
    path = os.path.join(EVID_DIR, name)
    with open(path, "wb") as fh:
        fh.write(content)
    return path


# ----------------------------- 临时副本与服务 -----------------------------


def copy_project(dest):
    for name in ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py", "inspection_api.py", "excel_export.py", "print_screenshot.py",
                 "security.py", "run_server.py"]:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(dest, name))
    for name in ["static", "desktop"]:
        shutil.copytree(
            os.path.join(ROOT, name), os.path.join(dest, name),
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for name in ["api", "services"]:
        src = os.path.join(ROOT, name)
        if os.path.isdir(src):
            shutil.copytree(
                src, os.path.join(dest, name),
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
    for name in ["data", "backups", "out"]:
        os.makedirs(os.path.join(dest, name), exist_ok=True)


def free_port(start=8311, end=8399):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def start_server():
    global BASE_URL, SERVER_PROC, SERVER_LOG
    import security
    if not security.certificate_installed():
        raise RuntimeError("当前电脑没有安装有效的 ZYERP 证书，请先运行 tools\\installer\\导入证书.bat")
    port = free_port()
    BASE_URL = "http://127.0.0.1:%d" % port
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["ZYERP_PORT"] = str(port)
    env["QT_QPA_PLATFORM"] = "offscreen"
    SERVER_LOG = open(os.path.join(EVID_DIR, "server.log"), "wb")
    SERVER_PROC = subprocess.Popen(
        [sys.executable, "run_server.py", "--no-browser"],
        cwd=WORK, env=env, stdout=SERVER_LOG, stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 45
    last_err = None
    while time.time() < deadline:
        if SERVER_PROC.poll() is not None:
            raise RuntimeError("服务进程提前退出，exit=%s" % SERVER_PROC.returncode)
        try:
            with urllib.request.urlopen(BASE_URL + "/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception as exc:
            last_err = exc
        time.sleep(0.3)
    raise RuntimeError("服务启动超时: %r" % (last_err,))


def stop_server():
    global SERVER_PROC, SERVER_LOG
    if SERVER_PROC is not None:
        try:
            SERVER_PROC.terminate()
            try:
                SERVER_PROC.wait(timeout=6)
            except Exception:
                SERVER_PROC.kill()
        except Exception:
            pass
        SERVER_PROC = None
    if SERVER_LOG is not None:
        try:
            SERVER_LOG.close()
        except Exception:
            pass
        SERVER_LOG = None


# ----------------------------- B 登录 / 角色 / 权限 -----------------------------


def test_B():
    anon = Client(BASE_URL)
    st, _, data, _ = anon.call("GET", "/api/me")
    check("B-01", "未登录访问 /api/me 返回 401", st == 401, {"status": st, "body": data}, 401)
    st, _, data, _ = anon.call("GET", "/api/products")
    check("B-02", "未登录访问 /api/products 返回 401", st == 401, st, 401)
    st, _, data, _ = anon.call("POST", "/api/raw/inbound", {
        "variety_id": 1, "farmer_name": "未登录", "gross_weight": 1, "tare_weight": 0, "unit_price": 1})
    check("B-03", "未登录提交入库返回 401", st == 401, st, 401)

    admin = Client(BASE_URL)
    st, data = login(admin, "admin", "wrong-password")
    check("B-04", "错误密码登录被拒绝", st == 400, {"status": st, "body": data}, 400)
    st, data = login(admin, "admin", ADMIN_PASS)
    check("B-05", "默认管理员 admin 登录成功", st == 200 and data.get("user", {}).get("role") == "管理员",
          {"status": st, "body": data}, "200/管理员")
    CTX["admin"] = admin
    st, _, me, _ = admin.call("GET", "/api/me")
    check("B-06", "管理员 /api/me 返回本人信息", st == 200 and me.get("username") == "admin",
          {"status": st, "body": me}, "admin")

    st, _, varieties, _ = admin.call("GET", "/api/raw-varieties")
    check("B-07", "默认原粮品种为 4 个", st == 200 and len(varieties) == 4,
          {"status": st, "count": len(varieties) if isinstance(varieties, list) else varieties}, 4)
    vid1 = varieties[0]["id"]
    other = [v for v in varieties if v["id"] != vid1][0]
    CTX["vid1"] = vid1
    CTX["vid2"] = other["id"]
    CTX["rate2"] = float(other["yield_rate"])

    # 基础资料：产品与原粮批次（供后续 D/E/F/G 使用）
    st, _, data, _ = admin.call("POST", "/api/products", {
        "name": PRODUCT_NAME, "spec_kg": 10, "standard": "GB/T19266",
        "eagle_mark": True, "quality_grade": "一等",
    })
    check("B-08", "管理员新增产品成功", st == 200 and data.get("ok") is True, {"status": st, "body": data}, 200)
    st, _, products, _ = admin.call("GET", "/api/products")
    prod = [p for p in products if p["name"] == PRODUCT_NAME][0]
    pid = prod["id"]
    CTX["pid"] = pid
    check("B-09", "产品列表含新产品的 spec_jin/active 字段",
          prod.get("spec_jin") == 20.0 and prod.get("active") is True, prod, "spec_jin=20, active=True")

    inbound_base = {
        "inbound_date": D_PROD, "variety_id": CTX["vid2"], "farmer_name": "生产原料农户",
        "id_card": "230184199001011234", "phone": "13800000001", "address": "五常市验收村",
        "gross_weight": 100.5, "tare_weight": 0.5, "unit_price": 3000.0,
        "manager": "负责人甲", "handler": "经手人乙", "buyer": "采购员丙", "remark": "验收基础原料",
        "confirm_over_40": True,
    }
    st, _, data, _ = admin.call("POST", "/api/raw/inbound", inbound_base)
    check("B-10", "基础原粮入库成功并生成检斤单号",
          st == 200 and str(data.get("ticket_no", "")).startswith("JJ20261222-"),
          {"status": st, "body": data}, "200/JJ20261222-001")
    CTX["lot2"] = data.get("raw_lot_id")
    CTX["ticket_lot2"] = data.get("ticket_no")

    # 用户管理
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "prod1", "display_name": "验收生产员", "password": "123456", "role": "生产员"})
    check("B-11", "新增生产员账号成功", st == 200, {"status": st, "body": data}, 200)
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "out1", "display_name": "验收出库员", "password": "123456", "role": "出库员"})
    check("B-12", "新增出库员账号成功", st == 200, {"status": st, "body": data}, 200)
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "prod1", "display_name": "重复", "password": "123456", "role": "生产员"})
    check("B-13", "重复账号被拒绝", st == 400, {"status": st, "body": data}, 400)
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "badrole", "display_name": "坏角色", "password": "123456", "role": "超级管理员"})
    check("B-14", "非法角色被拒绝", st == 400, {"status": st, "body": data}, 400)
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "shortpw", "display_name": "短密码", "password": "123", "role": "生产员"})
    check("B-15", "短密码被拒绝", st == 400, {"status": st, "body": data}, 400)
    st, _, users, _ = admin.call("GET", "/api/users")
    prod_uid = [u["id"] for u in users if u["username"] == "prod1"][0]
    out_uid = [u["id"] for u in users if u["username"] == "out1"][0]
    check("B-16", "管理员可查看用户列表且包含三角色账号",
          st == 200 and len(users) >= 3 and {u["role"] for u in users} >= {"管理员", "生产员", "出库员"},
          [{"u": u["username"], "r": u["role"]} for u in users], ">=3 users")

    prod = Client(BASE_URL)
    st, data = login(prod, "prod1", "123456")
    check("B-17", "生产员登录成功", st == 200 and data.get("user", {}).get("role") == "生产员",
          {"status": st, "body": data}, "生产员")
    out = Client(BASE_URL)
    st, data = login(out, "out1", "123456")
    check("B-18", "出库员登录成功", st == 200 and data.get("user", {}).get("role") == "出库员",
          {"status": st, "body": data}, "出库员")
    CTX["prod"] = prod
    CTX["out"] = out

    # 管理员保护
    admin_id = me["id"]
    st, _, data, _ = admin.call("PUT", "/api/users/%d" % admin_id, {"enabled": False})
    check("B-19", "不能停用当前登录账号",
          st == 400 and "不能停用当前登录" in str(data.get("detail", "")), {"status": st, "body": data}, 400)
    st, _, data, _ = admin.call("PUT", "/api/users/%d" % admin_id, {"role": "生产员"})
    check("B-20", "不能降级最后一个启用的管理员",
          st == 400 and "至少保留一个启用的管理员" in str(data.get("detail", "")),
          {"status": st, "body": data}, 400)

    # 生产员越权矩阵
    prod_forbidden = [
        ("POST", "/api/raw/inbound", inbound_base, "生产员不能录原粮入库"),
        ("POST", "/api/products", {"name": "越权产品", "spec_kg": 5}, "生产员不能新增产品"),
        ("POST", "/api/users", {"username": "x1", "password": "123456", "role": "生产员"}, "生产员不能新增用户"),
        ("GET", "/api/users", None, "生产员不能查看用户列表"),
        ("GET", "/api/logs", None, "生产员不能查看操作日志"),
        ("GET", "/api/admin/backups", None, "生产员不能查看备份列表"),
        ("PUT", "/api/settings", {"company_name": "越权"}, "生产员不能修改系统设置(PUT)"),
        ("POST", "/api/admin/settings", {"company_name": "越权"}, "生产员不能修改系统设置(POST)"),
        ("POST", "/api/admin/clear-data", {"confirm": True}, "生产员不能清空业务数据"),
        ("POST", "/api/admin/backup", {}, "生产员不能手动备份"),
        ("POST", "/api/admin/restore", {"file": "x.db"}, "生产员不能恢复备份"),
        ("GET", "/api/export/raw-ledger", None, "生产员不能导出原粮收购记录"),
        ("GET", "/api/export/inbound", None, "生产员不能导出入库明细"),
        ("GET", "/api/export/inspection", None, "生产员不能导出进货查验记录"),
        ("GET", "/api/export/regulatory", None, "生产员不能导出监管台账"),
        ("POST", "/api/orders", {
            "sales_region": "x", "customer_name": "y",
            "items": [{"finished_lot_id": 1, "bags": 1, "unit_price": 1}]}, "生产员不能保存出库单"),
        ("POST", "/api/inspection-reports/1/void", {}, "生产员不能作废检验报告"),
    ]
    for idx, (method, path, body, label) in enumerate(prod_forbidden, start=1):
        st, _, data, _ = prod.call(method, path, body)
        check("B-P%02d" % idx, label, st == 403, {"status": st, "body": data}, 403)

    for idx, (path, label) in enumerate([
        ("/api/production", "生产员可查看生产记录"),
        ("/api/orders", "生产员可只读查看出库单列表"),
        ("/api/inspection-reports", "生产员可查看检验报告列表"),
        ("/api/products", "生产员可查看产品列表"),
    ], start=1):
        st, _, data, _ = prod.call("GET", path)
        check("B-PA%02d" % idx, label, st == 200, {"status": st, "body": data if st != 200 else "ok"}, 200)

    # 出库员越权矩阵
    out_forbidden = [
        ("POST", "/api/production", {
            "product_id": pid, "production_date": D_PROD, "finished_tons": 1.0,
            "usages": [{"raw_variety_id": CTX["vid2"], "raw_lot_id": CTX["lot2"], "input_qty": 0.1}]},
         "出库员不能保存生产记录"),
        ("POST", "/api/raw/inbound", inbound_base, "出库员不能录原粮入库"),
        ("POST", "/api/products", {"name": "越权产品2", "spec_kg": 5}, "出库员不能新增产品"),
        ("POST", "/api/users", {"username": "x2", "password": "123456", "role": "出库员"}, "出库员不能新增用户"),
        ("GET", "/api/users", None, "出库员不能查看用户列表"),
        ("GET", "/api/logs", None, "出库员不能查看操作日志"),
        ("PUT", "/api/settings", {"company_name": "越权"}, "出库员不能修改系统设置(PUT)"),
        ("POST", "/api/admin/settings", {"company_name": "越权"}, "出库员不能修改系统设置(POST)"),
        ("POST", "/api/admin/clear-data", {"confirm": True}, "出库员不能清空业务数据"),
        ("POST", "/api/admin/backup", {}, "出库员不能手动备份"),
        ("POST", "/api/admin/restore", {"file": "x.db"}, "出库员不能恢复备份"),
        ("GET", "/api/export/raw-ledger", None, "出库员不能导出原粮收购记录"),
        ("GET", "/api/export/inbound", None, "出库员不能导出入库明细"),
        ("GET", "/api/export/inspection", None, "出库员不能导出进货查验记录"),
        ("GET", "/api/export/regulatory", None, "出库员不能导出监管台账"),
        ("POST", "/api/inspection-reports", {"finished_lot_id": 1, "action": "draft"}, "出库员不能新建检验报告"),
        ("PUT", "/api/inspection-reports/1", {"action": "draft"}, "出库员不能编辑检验报告"),
        ("POST", "/api/inspection-reports/1/void", {}, "出库员不能作废检验报告"),
    ]
    for idx, (method, path, body, label) in enumerate(out_forbidden, start=1):
        st, _, data, _ = out.call(method, path, body)
        check("B-O%02d" % idx, label, st == 403, {"status": st, "body": data}, 403)

    for idx, (path, label) in enumerate([
        ("/api/orders", "出库员可查看出库单"),
        ("/api/inspection-reports", "出库员可只读查看检验报告"),
        ("/api/products", "出库员可查看产品列表"),
    ], start=1):
        st, _, data, _ = out.call("GET", path)
        check("B-OA%02d" % idx, label, st == 200, {"status": st, "body": data if st != 200 else "ok"}, 200)
    st, hdrs, content, _ = out.call("GET", "/api/export/production", raw=True)
    check("B-OA04", "出库员可导出生产明细报表", st == 200 and content[:2] == b"PK",
          {"status": st, "size": len(content)}, "200/PK")

    # 工作台仅管理员：服务端权限校验（README 工作台看板仅管理员）
    st, _, data, _ = prod.call("GET", "/api/dashboard")
    check("B-DASH-01", "生产员访问 /api/dashboard 应返回 403（工作台仅管理员）",
          st == 403, {"status": st, "body": data if st != 403 else "ok"}, 403)
    st, _, data, _ = out.call("GET", "/api/dashboard")
    check("B-DASH-02", "出库员访问 /api/dashboard 应返回 403（工作台仅管理员）",
          st == 403, {"status": st, "body": data if st != 403 else "ok"}, 403)
    st, _, data, _ = admin.call("GET", "/api/dashboard")
    check("B-DASH-03", "管理员访问 /api/dashboard 返回 200", st == 200, st, 200)

    # 停用用户会话立即失效
    st, _, data, _ = admin.call("POST", "/api/users", {
        "username": "tmp_disable", "display_name": "待停用", "password": "123456", "role": "出库员"})
    users = admin.call("GET", "/api/users")[2]
    tmp_uid = [u["id"] for u in users if u["username"] == "tmp_disable"][0]
    tmpc = Client(BASE_URL)
    st, data = login(tmpc, "tmp_disable", "123456")
    check("B-DIS-01", "临时账号登录成功", st == 200, {"status": st, "body": data}, 200)
    st, _, _, _ = tmpc.call("GET", "/api/me")
    check("B-DIS-02", "停用前临时账号 /api/me 可访问", st == 200, st, 200)
    st, _, data, _ = admin.call("PUT", "/api/users/%d" % tmp_uid, {"enabled": False})
    check("B-DIS-03", "管理员停用临时账号成功", st == 200, {"status": st, "body": data}, 200)
    st, _, data, _ = tmpc.call("GET", "/api/me")
    check("B-DIS-04", "停用后旧会话 /api/me 立即 401", st == 401, {"status": st, "body": data}, 401)
    st, _, data, _ = tmpc.call("GET", "/api/orders")
    check("B-DIS-05", "停用后旧会话访问业务接口 401", st == 401, {"status": st, "body": data}, 401)
    sess_count = db_one("SELECT COUNT(*) AS c FROM sessions WHERE user_id=?", (tmp_uid,))["c"]
    check("B-DIS-06", "停用后 sessions 表中该用户会话被删除", sess_count == 0, sess_count, 0)
    st, data = login(tmpc, "tmp_disable", "123456")
    check("B-DIS-07", "停用后账号不能登录", st == 400, {"status": st, "body": data}, 400)
    admin.call("PUT", "/api/users/%d" % tmp_uid, {"enabled": True})
    st, _, data, _ = tmpc.call("GET", "/api/me")
    check("B-DIS-08", "重新启用后旧 token 仍无效（需重新登录）", st == 401, {"status": st, "body": data}, 401)
    tmpc2 = Client(BASE_URL)
    st, data = login(tmpc2, "tmp_disable", "123456")
    check("B-DIS-09", "重新启用后重新登录成功", st == 200, {"status": st, "body": data}, 200)

    # 角色变更对现有会话立即生效
    admin.call("POST", "/api/users", {
        "username": "tmp_role", "display_name": "角色变更", "password": "123456", "role": "生产员"})
    role_uid = [u["id"] for u in admin.call("GET", "/api/users")[2] if u["username"] == "tmp_role"][0]
    rc = Client(BASE_URL)
    login(rc, "tmp_role", "123456")
    st, _, me_r, _ = rc.call("GET", "/api/me")
    check("B-ROLE-01", "角色变更前 /api/me 为生产员", st == 200 and me_r.get("role") == "生产员",
          {"status": st, "body": me_r}, "生产员")
    admin.call("PUT", "/api/users/%d" % role_uid, {"role": "出库员"})
    st, _, me_r, _ = rc.call("GET", "/api/me")
    check("B-ROLE-02", "管理员改角色后现有会话立即变为出库员",
          st == 200 and me_r.get("role") == "出库员", {"status": st, "body": me_r}, "出库员")
    st, _, data, _ = rc.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": CTX["vid2"], "raw_lot_id": CTX["lot2"], "input_qty": 0.1}]})
    check("B-ROLE-03", "改角色为出库员后原生产员会话不能再保存生产记录", st == 403,
          {"status": st, "body": data}, 403)


# ----------------------------- C 皮重 409 / 40 吨 409 / 14 列导出 -----------------------------


def test_C_tare_40_export():
    admin = CTX["admin"]
    vid1 = CTX["vid1"]
    vid2 = CTX["vid2"]

    p1 = {
        "inbound_date": D_TARE, "variety_id": vid1, "farmer_name": "皮重农户甲",
        "id_card": "230184199101010011", "phone": "13900000011", "address": "五常市甲村",
        "gross_weight": 10.0, "tare_weight": 0.123, "unit_price": 3200.0,
        "manager": "负责人甲", "handler": "经手人甲", "buyer": "采购员甲", "remark": "皮重首单",
    }
    st, _, t1, _ = admin.call("POST", "/api/raw/inbound", p1)
    check("C-TARE-01", "同日同品种首张检斤单入库成功",
          st == 200 and str(t1.get("ticket_no", "")).startswith("JJ20261221-001"),
          {"status": st, "body": t1}, "200/JJ20261221-001")
    before = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    p2 = dict(p1, farmer_name="皮重农户乙", gross_weight=9.0)
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", p2)
    check("C-TARE-02", "同日同品种同皮重未确认返回 409 且提示已有票号",
          st == 409 and "皮重" in str(d.get("detail", "")) and t1.get("ticket_no", "") in str(d.get("detail", "")),
          {"status": st, "body": d}, "409/含票号")
    after = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    check("C-TARE-03", "皮重 409 拦截未产生入库记录", after == before, {"before": before, "after": after}, before)
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", dict(p2, confirm_duplicate_tare=True))
    check("C-TARE-04", "确认重复皮重后入库成功且 duplicate_tare=true",
          st == 200 and d.get("duplicate_tare") is True and str(d.get("ticket_no", "")).endswith("-002"),
          {"status": st, "body": d}, "200/-002/duplicate_tare=true")
    p3 = dict(p1, variety_id=vid2, farmer_name="皮重农户丙", gross_weight=8.0)
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", p3)
    check("C-TARE-05", "不同品种同日同皮重不触发 409",
          st == 200 and d.get("duplicate_tare") is False, {"status": st, "body": d}, "200/duplicate_tare=false")

    p40 = {
        "inbound_date": D_40, "variety_id": vid1, "farmer_name": "超限农户",
        "gross_weight": 45.5, "tare_weight": 0.5, "unit_price": 2800.0,
    }
    before = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", p40)
    check("C-40T-01", "净重 45 吨未确认返回 409 并提示 40 吨上限",
          st == 409 and "40 吨" in str(d.get("detail", "")), {"status": st, "body": d}, "409/含40吨")
    after = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    check("C-40T-02", "超过 40 吨 409 拦截未落库", after == before, {"before": before, "after": after}, before)
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", dict(p40, confirm_over_40=True))
    row = db_one("SELECT net_weight, amount FROM weigh_tickets WHERE ticket_no=?", (d.get("ticket_no"),))
    check("C-40T-03", "确认超过 40 吨后落库且净重 45.000",
          st == 200 and row is not None and approx(row["net_weight"], 45.0, 1e-9),
          {"status": st, "body": d, "row": row}, "net=45.0")
    pexact = dict(p40, farmer_name="正好40吨农户", gross_weight=40.3, tare_weight=0.3)
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", pexact)
    row = db_one("SELECT net_weight FROM weigh_tickets WHERE ticket_no=?", (d.get("ticket_no"),))
    check("C-40T-04", "净重恰好 40.000 吨不触发 409 直接落库",
          st == 200 and row is not None and approx(row["net_weight"], 40.0, 1e-9),
          {"status": st, "body": d, "row": row}, "net=40.0")

    # 14 列入库明细导出
    st, hdrs, content, _ = admin.call(
        "GET", "/api/export/inbound", raw=True,
        params={"start_date": D_TARE, "end_date": D_TARE})
    ct = hget(hdrs, "Content-Type")
    check("C-EXP14-01", "入库明细导出返回无宏 xlsm",
          st == 200 and content[:2] == b"PK" and "macroEnabled" in ct,
          {"status": st, "ct": ct, "size": len(content)}, "200/xlsm")
    meta = xlsm_meta(content)
    check("C-EXP14-02", "入库明细工作簿无 VBA 且含「入库明细」表",
          meta["macro_ct"] and not meta["has_vba"] and meta["sheet_names"] == ["入库明细"],
          meta, "macroEnabled/no vba/[入库明细]")
    save_evidence_file("inbound_14col.xlsm", content)
    sheets = load_xlsx(content)
    rows = sheets.get("入库明细", [])
    want_headers = ["入库时间", "品种", "姓名", "身份证号", "联系电话", "毛重（吨）", "皮重（吨）",
                    "净重（吨）", "单价（元）", "金额（元）", "负责人", "经手人", "地址", "采购员"]
    header_row = [cell_str(c) for c in (rows[1] if len(rows) > 1 else [])]
    nonempty_headers = [c for c in header_row if c != ""]
    check("C-EXP14-03", "入库明细表头为 14 列且顺序正确",
          nonempty_headers == want_headers and len(nonempty_headers) == 14,
          {"row2": nonempty_headers}, want_headers)
    target = None
    for r in rows[2:]:
        if cell_str(r[2]) == "皮重农户甲":
            target = r
            break
    vals = [cell_str(c) for c in (target or [])]
    check("C-EXP14-04", "入库明细数据行含 14 列且字段值正确",
          target is not None and len([c for c in target if c is not None]) == 14
          and vals[0].startswith(D_TARE) and vals[1] == "稻花香2号" and vals[2] == "皮重农户甲"
          and vals[3] == "230184199101010011" and vals[4] == "13900000011"
          and approx(vals[5], 10.0, 1e-6) and approx(vals[6], 0.123, 1e-6)
          and approx(vals[7], 9.877, 1e-6) and approx(vals[8], 3200.0, 1e-6)
          and approx(vals[9], round(9.877 * 3200, 2), 1e-6)
          and vals[10] == "负责人甲" and vals[11] == "经手人甲"
          and vals[12] == "五常市甲村" and vals[13] == "采购员甲",
          vals, "皮重农户甲 14 列完整")
    all_vals = [cell_str(c) for r in rows for c in r]
    check("C-EXP14-05", "入库明细按日期区间过滤（仅皮重日，不含其他日期农户）",
          "皮重农户甲" in all_vals and "超限农户" not in all_vals and "生产原料农户" not in all_vals,
          {"has_tare": "皮重农户甲" in all_vals, "has_over40": "超限农户" in all_vals,
           "has_prod": "生产原料农户" in all_vals},
          "仅含皮重日数据")


# ----------------------------- C-02/C-05/C-06/C-11 计算器与拆车逻辑 -----------------------------


def _load_split_calc():
    path = os.path.join(WORK, "desktop", "split_calc.py")
    spec = importlib.util.spec_from_file_location("split_calc_under_acceptance", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_C_calc_logic():
    sc = _load_split_calc()
    ok_all = True
    bad = []
    for seed in [0, 1, 2, 7, 42, 99, 2026]:
        d = sc.build_split(53.19, 2820.0, None, None, [], rng=random.Random(seed),
                           total_amount=150000.0)
        ws = [c["weight"] for c in d["cars"]]
        amts = [c["amount"] for c in d["cars"]]
        first = d["cars"][0]
        last = d["cars"][-1]
        cond = (
            d["n"] == 2
            and approx(sum(ws), 53.19, 1e-9)
            and all(0.01 - 1e-9 <= w <= 40.0 + 1e-9 for w in ws)
            and approx(sum(amts), 150000.0, 1e-9)
            and approx(first["unit_price"], 2820.0, 1e-9)
            and approx(first["amount"], round(first["weight"] * 2820.0, 2), 1e-9)
            and approx(last["amount"], round(150000.0 - first["amount"], 2), 1e-9)
            and last["amount"] > 0
            and approx(last["unit_price"], round(last["amount"] / last["weight"], 4), 1e-4)
        )
        if not cond:
            ok_all = False
            bad.append({"seed": seed, "cars": d["cars"]})
    check("C-05-01", "150000/53.19 多随机种子：2 车、重量合计 53.19、金额合计 150000、最后一车补差",
          ok_all, bad or "7 seeds all invariant", "all invariant")
    d0 = sc.build_split(53.19, 2820.0, None, None, [], rng=random.Random(7), total_amount=150000.0)
    check("C-05-02", "最后一车单价吸收总价款与标准吨价尾差",
          abs(d0["cars"][-1]["unit_price"] - 2820.0) > 1e-4,
          {"first": d0["cars"][0], "last": d0["cars"][-1]}, "last unit_price != 2820")
    # 总价款过低导致最后一车金额 <= 0 时，build_split 当前行为（证据记录）
    dlow = sc.build_split(53.19, 2820.0, None, None, [], rng=random.Random(1), total_amount=1.0)
    check("C-06-01", "总价款过低时最后一车金额<=0（记录 build_split 行为）",
          dlow["cars"][-1]["amount"] <= 0, dlow["cars"], "last amount <= 0")

    admin = CTX["admin"]
    base = {
        "inbound_date": D_SPLIT, "variety_id": CTX["vid1"], "farmer_name": "拆车拒绝农户",
        "gross_weight": 10.0, "tare_weight": 0.5, "unit_price": 2820.0,
        "split_group": "SPLIT-REJECT", "split_car_no": 2, "split_car_total": 2,
    }
    before = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", dict(base, split_amount=0))
    check("C-06-02", "split_amount=0 被拒绝 400 且提示拆车金额必须大于 0",
          st == 400 and "拆车金额必须大于 0" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/拆车金额必须大于 0")
    st, _, d, _ = admin.call("POST", "/api/raw/inbound", dict(base, split_amount=-100.0))
    after = db_one("SELECT COUNT(*) AS c FROM weigh_tickets")["c"]
    check("C-06-03", "split_amount 负数被拒绝且不落库",
          st in (400, 422) and after == before,
          {"status": st, "body": d, "before": before, "after": after}, "400/422 且不落库")
    check("C-06-04", "split_amount 负数返回 400 且提示拆车金额必须大于 0（一致性）",
          st == 400 and "拆车金额必须大于 0" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/拆车金额必须大于 0")

    # C-11 手机端计算器与桌面端一致（支持手填数量、拆车清单、逐车保存）
    st, _, html_bytes, _ = admin.call("GET", "/inbound", raw=True)
    html = html_bytes.decode("utf-8", "replace")
    check("C-11-01", "手机端入库页含计算器四字段且数量可手填",
          st == 200 and 'id="calc_total"' in html and 'id="calc_jin_price"' in html
          and 'id="calc_ton_price"' in html
          and re.search(r'id="calc_qty"[^>]*readonly', html) is None,
          {"status": st, "readonly": re.search(r'id="calc_qty"[^>]*readonly', html) is not None},
          "calc_qty editable")
    check("C-11-02", "手机端计算器自动换算并同步拆车界面：吨价=斤价*2000、未手填数量=总价款/吨价、超 40 吨生成拆车清单",
          "jin * 2000" in html and "total / ton" in html
          and "calcQtyManual" in html
          and "split_section" in html and "split_table" in html
          and "/api/raw/inbound/used-tares" in html,
          {"has_ton_formula": "jin * 2000" in html, "has_qty_formula": "total / ton" in html,
           "has_manual_flag": "calcQtyManual" in html,
           "has_split": ("split_section" in html and "split_table" in html),
           "has_used_tares_api": "/api/raw/inbound/used-tares" in html},
          "手填锁定 + 自动计算 + 拆车清单")
    mob = Client(BASE_URL, MOBILE_UA)
    st, data = login(mob, "admin", ADMIN_PASS)
    st, _, mhtml_bytes, _ = mob.call("GET", "/inbound", raw=True)
    mhtml = mhtml_bytes.decode("utf-8", "replace")
    check("C-11-03", "手机 UA 仍可打开入库录入页（计算器与拆车随页面下发）",
          st == 200 and "检斤单计算器" in mhtml and 'id="calc_qty" readonly' not in mhtml
          and "split_section" in mhtml,
          {"status": st, "has_calc": "检斤单计算器" in mhtml, "has_split": "split_section" in mhtml}, "200/含计算器和拆车")
    st, _, tres, _ = mob.call("GET", "/api/raw/inbound/used-tares?date=" + D_PROD)
    check("C-11-04", "手机端可读取某日已用皮重清单",
          st == 200 and isinstance(tres, dict) and "tares" in tres,
          {"status": st, "body": tres}, "200/tares")


# ----------------------------- D 生产扣减与不足拦截 -----------------------------


def test_D_production():
    admin = CTX["admin"]
    pid = CTX["pid"]
    vid2 = CTX["vid2"]
    lot2 = CTX["lot2"]
    rate = CTX["rate2"]

    exp1 = round(3.0 / rate + 1e-9, 2)
    st, _, p1, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 20.0,
        "quality_manager": "许国庆", "remark": "验收第一锅",
        "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 3.0}],
    })
    check("D-01", "生产记录1保存成功并自动生成批次号=生产日期",
          st == 200 and p1.get("batch_no") == D_PROD and p1.get("inspection_status") == "待检",
          {"status": st, "body": p1}, "200/batch=2026-12-22/待检")
    fl1 = p1.get("finished_lot_id")
    CTX["fl1"] = fl1
    lot = db_one("SELECT * FROM raw_lots WHERE id=?", (lot2,))
    check("D-02", "扣减原粮 = 投放数量 ÷ 出米率（四舍五入 2 位）",
          approx(lot["qty_used"], exp1, 1e-9) and approx(lot["qty_remaining"], round(100.0 - exp1, 3), 1e-9),
          {"rate": rate, "expected_used": exp1, "lot": lot}, {"used": exp1})
    usage = db_one("SELECT * FROM production_raw_usage WHERE production_id=?", (p1.get("production_id"),))
    check("D-03", "生产领用明细记录 raw_used_tons 与出米率",
          usage is not None and approx(usage["raw_used_tons"], exp1, 1e-9)
          and approx(usage["yield_rate"], rate, 1e-9),
          usage, {"raw_used_tons": exp1, "yield_rate": rate})
    led = db_one("SELECT * FROM stock_ledger WHERE source_type='production' AND source_id=? AND direction='out'",
                 (p1.get("production_id"),))
    check("D-04", "原粮生产领用写入库存流水（out）",
          led is not None and approx(led["qty"], exp1, 1e-9) and led["item_type"] == "raw",
          led, {"qty": exp1, "direction": "out"})
    fl = db_one("SELECT * FROM finished_lots WHERE id=?", (fl1,))
    check("D-05", "成品批次生成：数量、待检状态、产品/批次快照正确",
          fl is not None and approx(fl["qty_in"], 20.0, 1e-9) and approx(fl["qty_remaining"], 20.0, 1e-9)
          and fl["inspection_status"] == "待检" and fl["batch_no"] == D_PROD
          and fl["product_name"] == PRODUCT_NAME and fl["production_id"] == p1.get("production_id"),
          fl, "qty=20/待检/batch=2026-12-22")

    exp2 = round(1.0 / rate + 1e-9, 2)
    st, _, p2, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 5.0,
        "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 1.0}],
    })
    check("D-06", "同日第二条生产记录批次自动加 -2",
          st == 200 and p2.get("batch_no") == D_PROD + "-2",
          {"status": st, "body": p2}, "200/2026-12-22-2")
    CTX["fl2"] = p2.get("finished_lot_id")
    lot = db_one("SELECT * FROM raw_lots WHERE id=?", (lot2,))
    check("D-07", "第二条生产累计扣减正确",
          approx(lot["qty_used"], round(exp1 + exp2, 3), 1e-9)
          and approx(lot["qty_remaining"], round(100.0 - exp1 - exp2, 3), 1e-9),
          {"expected_used": round(exp1 + exp2, 3), "lot": lot}, round(exp1 + exp2, 3))

    prod_count = db_one("SELECT COUNT(*) AS c FROM production_records")["c"]
    fin_count = db_one("SELECT COUNT(*) AS c FROM finished_lots")["c"]
    led_count = db_one("SELECT COUNT(*) AS c FROM stock_ledger")["c"]
    st, _, d, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 10.0,
        "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 1000.0}],
    })
    check("D-08", "原粮库存不足禁止生产并提示不够扣减",
          st == 400 and "不够扣减" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/不够扣减")
    lot_after = db_one("SELECT * FROM raw_lots WHERE id=?", (lot2,))
    check("D-09", "原粮不足拦截不产生任何部分扣减或生产记录",
          approx(lot_after["qty_remaining"], lot["qty_remaining"], 1e-9)
          and db_one("SELECT COUNT(*) AS c FROM production_records")["c"] == prod_count
          and db_one("SELECT COUNT(*) AS c FROM finished_lots")["c"] == fin_count
          and db_one("SELECT COUNT(*) AS c FROM stock_ledger")["c"] == led_count,
          {"lot_remaining": lot_after["qty_remaining"],
           "prod_count": db_one("SELECT COUNT(*) AS c FROM production_records")["c"]},
          {"lot_remaining": lot["qty_remaining"], "prod_count": prod_count})

    # 同一批次两组领用合计超库存，也应整体拒绝（事务回滚）
    st, _, d, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 10.0,
        "usages": [
            {"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 30.0},
            {"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 30.0},
        ],
    })
    lot_after2 = db_one("SELECT * FROM raw_lots WHERE id=?", (lot2,))
    check("D-10", "同批次两组领用合计超过剩余时整体拒绝且不部分扣减",
          st == 400 and "不够扣减" in str(d.get("detail", ""))
          and approx(lot_after2["qty_remaining"], lot_after["qty_remaining"], 1e-9),
          {"status": st, "body": d, "lot_remaining": lot_after2["qty_remaining"]},
          "400/不部分扣减")
    st, _, d, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 1.0,
        "usages": [
            {"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 0.1},
            {"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 0.1},
            {"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 0.1},
        ],
    })
    check("D-11", "原粮领用超过两组被拒绝", st == 400 and "最多两组" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/最多两组")
    st, _, d, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 1.0, "usages": []})
    check("D-12", "原粮领用为空被拒绝", st == 400 and "至少" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/至少一组")
    st, _, d, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "batch_no": D_PROD, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 0.1}],
    })
    check("D-13", "重复生产批次号被拒绝", st == 400 and "已存在" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/已存在")


# ----------------------------- E/F 检验与出库联动 -----------------------------


def _lot_state(admin, lot_id):
    st, _, lots, _ = admin.call("GET", "/api/finished-lots")
    if st != 200 or not isinstance(lots, list):
        return None
    for l in lots:
        if l.get("id") == lot_id:
            return l
    return None


def test_EF_inspection_outbound():
    admin = CTX["admin"]
    fl1 = CTX["fl1"]
    fl2 = CTX["fl2"]
    pid = CTX["pid"]

    order_pending = {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "验收购货企业",
        "contact": "张三", "phone": "13800000000", "order_date": D_ORDER,
        "handler": "验收经手人", "keeper": "验收保管员", "remark": "验收订单",
        "items": [{"finished_lot_id": fl1, "bags": 100, "unit_price": 12.5, "remark": "第一行"}],
    }
    st, _, d, _ = admin.call("POST", "/api/orders", order_pending)
    check("F-01", "待检成品批次禁止出库（服务端 400）",
          st == 400 and "待检" in str(d.get("detail", "")), {"status": st, "body": d}, "400/待检")
    check("F-02", "待检拦截未产生出库单/销售记录",
          db_one("SELECT COUNT(*) AS c FROM orders")["c"] == 0
          and db_one("SELECT COUNT(*) AS c FROM sales_records")["c"] == 0,
          {"orders": db_one("SELECT COUNT(*) AS c FROM orders")["c"]}, 0)

    st, _, tpl, _ = admin.call("GET", "/api/inspection-reports/template",
                               params={"finished_lot_id": fl1})
    check("E-01", "检验报告模板 12 项且默认人员/执行标准/质量等级正确",
          st == 200 and len(tpl.get("items", [])) == 12
          and tpl["report"]["sampler"] == "许国庆"
          and tpl["report"]["inspector"] == "李顺志"
          and tpl["report"]["approver"] == "许国庆"
          and tpl["report"]["standard"] == "GB/T19266-2024"
          and tpl["report"]["quality_grade"] == "优质一等"
          and tpl["report"]["sampling_qty"] == "2kg"
          and "inspection_basis" not in tpl["report"],
          {"status": st, "items": len(tpl.get("items", [])),
           "report": {k: tpl.get("report", {}).get(k) for k in
                      ("sampler", "inspector", "approver", "standard", "quality_grade", "sampling_qty", "report_no")}},
          "12项/默认人员/GB/T19266-2024/优质一等/2kg")
    check("E-02", "报告编号自动生成格式 YYYYMMDD-ZYnn",
          re.match(r"^\d{8}-ZY\d{2}$", str(tpl["report"]["report_no"])) is not None,
          tpl["report"]["report_no"], "YYYYMMDD-ZYnn")

    st, _, r1, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "action": "draft", "items": []})
    check("E-03", "检验报告草稿保存成功",
          st == 200 and r1.get("report_status") == "草稿" and r1.get("result") == "待定",
          {"status": st, "body": r1}, "200/草稿/待定")
    r1_id = r1["id"]
    r1_no = r1["report_no"]
    l1 = _lot_state(admin, fl1)
    check("E-04", "草稿不改变成品批次检验状态与最新报告",
          l1 is not None and l1["inspection_status"] == "待检" and l1["latest_report_id"] is None
          and l1["shippable"] is False,
          l1, "待检/latest=None/shippable=False")
    st, _, d, _ = admin.call("POST", "/api/orders", order_pending)
    check("F-03", "保存草稿后仍禁止出库", st == 400 and "待检" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/待检")
    st, _, d, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "report_no": r1_no, "action": "draft"})
    check("E-05", "重复报告编号被拒绝", st == 400 and "已存在" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/已存在")

    st, _, d, _ = admin.call("PUT", "/api/inspection-reports/%d" % r1_id,
                             {"action": "sign", "items": []})
    check("E-06", "缺实测值签发被拒绝", st == 400, {"status": st, "body": d}, 400)
    st, _, d, _ = admin.call("PUT", "/api/inspection-reports/%d" % r1_id,
                             {"action": "sign", "items": full_items()[:11]})
    check("E-07", "仅 11 项签发被拒绝", st == 400, {"status": st, "body": d}, 400)
    bad_concl = full_items()
    bad_concl[0]["conclusion"] = "未知"
    st, _, d, _ = admin.call("PUT", "/api/inspection-reports/%d" % r1_id,
                             {"action": "sign", "items": bad_concl})
    check("E-08", "非法单项结论签发被拒绝", st == 400, {"status": st, "body": d}, 400)
    st, _, rep, _ = admin.call("GET", "/api/inspection-reports/%d" % r1_id)
    check("E-09", "签发校验失败后报告仍为草稿",
          st == 200 and rep["report"]["report_status"] == "草稿", rep.get("report"), "草稿")

    bad_items = full_items()
    bad_items[3]["conclusion"] = "不合格"
    st, _, r1s, _ = admin.call("PUT", "/api/inspection-reports/%d" % r1_id,
                               {"action": "sign", "items": bad_items})
    check("E-10", "草稿改签含不合格项：整份判定不合格并自动生成结论",
          st == 200 and r1s.get("report_status") == "已签发" and r1s.get("result") == "不合格"
          and "不合格" in str(r1s.get("conclusion", "")),
          {"status": st, "body": {k: r1s.get(k) for k in ("report_status", "result", "conclusion")}},
          "已签发/不合格")
    items_saved = db_rows("SELECT * FROM inspection_report_items WHERE report_id=? ORDER BY line_no", (r1_id,))
    check("E-11", "签发后 12 项检验项目落库且实测值/结论齐全",
          len(items_saved) == 12 and all(i["measured_value"] and i["conclusion"] for i in items_saved),
          {"count": len(items_saved), "first": items_saved[0] if items_saved else None}, 12)
    l1 = _lot_state(admin, fl1)
    check("E-12", "不合格报告签发后批次联动为不合格且禁止出库",
          l1 is not None and l1["inspection_status"] == "不合格"
          and l1["latest_report_id"] == r1_id and l1["shippable"] is False,
          l1, "不合格/latest=r1/shippable=False")
    st, _, d, _ = admin.call("POST", "/api/orders", order_pending)
    check("F-04", "不合格批次出库被拦截", st == 400 and "不合格" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/不合格")

    st, _, r2, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "action": "sign", "items": full_items()})
    check("E-13", "新建复检合格报告签发成功（最新报告决定批次状态）",
          st == 200 and r2.get("report_status") == "已签发" and r2.get("result") == "合格",
          {"status": st, "body": {k: r2.get(k) for k in ("id", "report_no", "report_status", "result")}},
          "已签发/合格")
    r2_id = r2["id"]
    r2_no = r2["report_no"]
    l1 = _lot_state(admin, fl1)
    check("E-14", "复检合格后批次恢复合格并可出库",
          l1 is not None and l1["inspection_status"] == "合格"
          and l1["latest_report_id"] == r2_id and l1["shippable"] is True,
          l1, "合格/latest=r2/shippable=True")
    st, _, d, _ = admin.call("PUT", "/api/inspection-reports/%d" % r2_id, {"action": "draft"})
    check("E-15", "已签发报告不能直接修改", st == 400 and "不能直接修改" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/不能直接修改")
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/sign" % r2_id)
    check("E-16", "已签发报告不能重复签发", st == 400, {"status": st, "body": d}, 400)

    st, _, r3, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "action": "draft", "items": []})
    check("E-17", "已签发后再建草稿不影响批次状态",
          st == 200 and r3.get("report_status") == "草稿"
          and _lot_state(admin, fl1)["latest_report_id"] == r2_id,
          {"status": st, "body": r3.get("report_status"), "lot": _lot_state(admin, fl1)},
          "草稿不改变批次")
    r3_id = r3["id"]

    # fl2：不合格 -> 合格 -> 作废最新 -> 回退不合格 -> 复检合格 -> 作废旧报告不影响最新
    st, _, rbad, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl2, "action": "sign", "items": bad_items})
    check("E-18", "fl2 不合格报告签发成功", st == 200 and rbad.get("result") == "不合格",
          {"status": st, "body": rbad}, "不合格")
    rbad_id = rbad["id"]
    st, _, rgood, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl2, "action": "sign", "items": full_items()})
    check("E-19", "fl2 复检合格签发成功", st == 200 and rgood.get("result") == "合格",
          {"status": st, "body": rgood}, "合格")
    rgood_id = rgood["id"]
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/void" % rgood_id,
                             {"reason": "验收作废最新"})
    l2 = _lot_state(admin, fl2)
    check("E-20", "作废最新已签发报告后批次回退到上一份已签发报告（不合格）",
          st == 200 and d.get("report_status") == "已作废"
          and l2 is not None and l2["latest_report_id"] == rbad_id
          and l2["inspection_status"] == "不合格",
          {"status": st, "void": d.get("report_status"), "lot": l2}, "已作废/回退rbad/不合格")
    st, _, d, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "验收购货企业", "order_date": D_ORDER,
        "items": [{"finished_lot_id": fl2, "bags": 50, "unit_price": 12.5}]})
    check("F-05", "作废回退不合格后 fl2 出库被拦截",
          st == 400 and "不合格" in str(d.get("detail", "")), {"status": st, "body": d}, "400/不合格")
    st, _, rre, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl2, "action": "sign", "items": full_items()})
    check("E-21", "fl2 再次复检合格签发成功", st == 200 and rre.get("result") == "合格",
          {"status": st, "body": rre}, "合格")
    rre_id = rre["id"]
    rre_no = rre["report_no"]
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/void" % rbad_id, {"reason": "作废旧报告"})
    l2 = _lot_state(admin, fl2)
    check("E-22", "作废非最新旧报告不改变当前最新报告与批次状态",
          st == 200 and l2["latest_report_id"] == rre_id and l2["inspection_status"] == "合格",
          {"status": st, "void": d.get("report_status"), "lot": l2}, "latest=rre/合格")
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/void" % r3_id, {"reason": "作废草稿"})
    check("E-23", "管理员可作废未出库草稿报告且不影响批次最新报告",
          st == 200 and d.get("report_status") == "已作废"
          and _lot_state(admin, fl1)["latest_report_id"] == r2_id,
          {"status": st, "void": d.get("report_status"), "lot": _lot_state(admin, fl1)}, "已作废/latest=r2")

    # F 正常出库 O1（两行）
    payload_o1 = {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "验收购货企业",
        "contact": "张三", "phone": "13800000000", "order_date": D_ORDER,
        "handler": "验收经手人", "keeper": "验收保管员", "remark": "验收订单",
        "items": [
            {"finished_lot_id": fl1, "bags": 100, "unit_price": 12.5, "remark": "第一行"},
            {"finished_lot_id": fl2, "bags": 50, "unit_price": 12.5, "remark": "第二行"},
        ],
    }
    st, _, o1, _ = admin.call("POST", "/api/orders", payload_o1)
    check("F-06", "合格批次出库单保存成功并生成单号 20261224001",
          st == 200 and o1.get("order_no") == "20261224001",
          {"status": st, "body": {k: o1.get(k) for k in ("id", "order_no", "total_weight", "total_amount")}},
          "20261224001")
    check("F-07", "出库单总重量/总金额/行数/总袋数正确",
          approx(o1.get("total_weight"), 1.5, 1e-9) and approx(o1.get("total_amount"), 37500.0, 1e-9)
          and o1.get("item_count") == 2 and approx(o1.get("total_bags"), 150.0, 1e-9),
          {k: o1.get(k) for k in ("total_weight", "total_amount", "item_count", "total_bags")},
          "1.5t/37500/2行/150袋")
    items_by_lot = {i["finished_lot_id"]: i for i in o1.get("items", [])}
    i1 = items_by_lot.get(fl1, {})
    i2 = items_by_lot.get(fl2, {})
    check("F-08", "出库行快照规格/重量/金额/检验报告号正确",
          approx(i1.get("spec_jin"), 20.0, 1e-9) and approx(i1.get("weight_tons"), 1.0, 1e-9)
          and approx(i1.get("amount"), 25000.0, 1e-9)
          and i1.get("inspection_report_id") == r2_id and i1.get("report_no") == r2_no
          and approx(i2.get("weight_tons"), 0.5, 1e-9) and approx(i2.get("amount"), 12500.0, 1e-9)
          and i2.get("inspection_report_id") == rre_id and i2.get("report_no") == rre_no,
          {"fl1": {k: i1.get(k) for k in ("spec_jin", "weight_tons", "amount", "inspection_report_id", "report_no")},
           "fl2": {k: i2.get(k) for k in ("weight_tons", "amount", "inspection_report_id", "report_no")}},
          "fl1->r2, fl2->rre")
    st, _, sales, _ = admin.call("GET", "/api/sales")
    s_o1 = [s for s in sales if s.get("order_id") == o1.get("id")]
    s1 = [s for s in s_o1 if s.get("finished_lot_id") == fl1]
    s2 = [s for s in s_o1 if s.get("finished_lot_id") == fl2]
    check("F-09", "销售记录写入 finished_lot_id 与 inspection_report_id 快照",
          len(s_o1) == 2 and len(s1) == 1 and len(s2) == 1
          and s1[0]["inspection_report_id"] == r2_id and s1[0]["report_no"] == r2_no
          and s2[0]["inspection_report_id"] == rre_id and s2[0]["report_no"] == rre_no
          and s1[0]["product_name"] == PRODUCT_NAME and s1[0]["order_no"] == o1.get("order_no"),
          {"count": len(s_o1), "s1": s1[0] if s1 else None, "s2": s2[0] if s2 else None},
          "2 sales rows snapshot")
    l1 = _lot_state(admin, fl1)
    l2 = _lot_state(admin, fl2)
    check("F-10", "出库后成品批次库存正确扣减",
          approx(l1["qty_remaining"], 19.0, 1e-9) and approx(l2["qty_remaining"], 4.5, 1e-9),
          {"fl1_remaining": l1["qty_remaining"], "fl2_remaining": l2["qty_remaining"]},
          {"fl1": 19.0, "fl2": 4.5})
    led_o1 = db_rows("SELECT * FROM stock_ledger WHERE source_type='order' AND source_id=? ORDER BY id",
                     (o1.get("id"),))
    check("F-11", "出库写入成品库存流水（2 行，数量 1.0/0.5）",
          len(led_o1) == 2 and sorted(round(x["qty"], 3) for x in led_o1) == [0.5, 1.0],
          led_o1, [0.5, 1.0])

    # 库存不足拒绝
    ord_count = db_one("SELECT COUNT(*) AS c FROM orders")["c"]
    sales_count = db_one("SELECT COUNT(*) AS c FROM sales_records")["c"]
    led_count = db_one("SELECT COUNT(*) AS c FROM stock_ledger")["c"]
    st, _, d, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "库存不足企业", "order_date": D_ORDER,
        "items": [{"finished_lot_id": fl1, "bags": 100000, "unit_price": 12.5}]})
    check("F-12", "成品库存不足禁止出库并提示不够出库",
          st == 400 and "不够出库" in str(d.get("detail", "")), {"status": st, "body": d}, "400/不够出库")
    check("F-13", "库存不足拦截未产生出库单/销售/流水",
          db_one("SELECT COUNT(*) AS c FROM orders")["c"] == ord_count
          and db_one("SELECT COUNT(*) AS c FROM sales_records")["c"] == sales_count
          and db_one("SELECT COUNT(*) AS c FROM stock_ledger")["c"] == led_count
          and approx(_lot_state(admin, fl1)["qty_remaining"], 19.0, 1e-9),
          {"orders": db_one("SELECT COUNT(*) AS c FROM orders")["c"],
           "fl1_remaining": _lot_state(admin, fl1)["qty_remaining"]},
          {"orders": ord_count, "fl1_remaining": 19.0})
    st, _, d, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "同行合计超量企业", "order_date": D_ORDER,
        "items": [
            {"finished_lot_id": fl1, "bags": 1000, "unit_price": 12.5},
            {"finished_lot_id": fl1, "bags": 1000, "unit_price": 12.5},
        ]})
    check("F-14", "同一批次多行合计超过库存时整单拒绝且不部分扣减",
          st == 400 and "不够出库" in str(d.get("detail", ""))
          and approx(_lot_state(admin, fl1)["qty_remaining"], 19.0, 1e-9),
          {"status": st, "body": d, "fl1_remaining": _lot_state(admin, fl1)["qty_remaining"]},
          "400/不部分扣减")
    nine = [{"finished_lot_id": fl1, "bags": 1, "unit_price": 10} for _ in range(9)]
    st, _, d, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "九行企业", "order_date": D_ORDER,
        "items": nine})
    check("F-15", "出库单超过 8 行被拒绝", st == 400 and "最多 8 行" in str(d.get("detail", "")),
          {"status": st, "body": d}, "400/最多8行")

    # 已出库报告锁定
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/void" % r2_id, {"reason": "尝试作废"})
    check("E-24", "已用于出库的报告永久锁定不可作废",
          st == 400 and "锁定" in str(d.get("detail", "")), {"status": st, "body": d}, "400/锁定")
    st, _, d, _ = admin.call("PUT", "/api/inspection-reports/%d" % r2_id, {"action": "draft"})
    check("E-25", "已用于出库的报告不可修改", st == 400, {"status": st, "body": d}, 400)
    st, _, d, _ = admin.call("POST", "/api/inspection-reports/%d/sign" % r2_id)
    check("E-26", "已用于出库的报告不可重复签发", st == 400, {"status": st, "body": d}, 400)

    # 复检后历史快照不变；新出库单使用新报告
    st, _, r5, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "action": "sign", "items": full_items()})
    check("E-27", "已出库批次仍可新建复检合格报告", st == 200 and r5.get("result") == "合格",
          {"status": st, "body": r5}, "合格")
    r5_id = r5["id"]
    r5_no = r5["report_no"]
    l1 = _lot_state(admin, fl1)
    check("E-28", "复检后最新签发报告决定批次状态", l1["latest_report_id"] == r5_id
          and l1["inspection_status"] == "合格", l1, "latest=r5/合格")
    st, _, detail, _ = admin.call("GET", "/api/orders/%d" % o1["id"])
    di = [i for i in detail.get("items", []) if i["finished_lot_id"] == fl1][0]
    check("F-16", "复检后历史出库单报告快照不变",
          di.get("inspection_report_id") == r2_id and di.get("report_no") == r2_no,
          {k: di.get(k) for k in ("inspection_report_id", "report_no")}, {"id": r2_id, "no": r2_no})
    sales = admin.call("GET", "/api/sales")[2]
    s1 = [s for s in sales if s.get("order_id") == o1["id"] and s.get("finished_lot_id") == fl1][0]
    check("F-17", "复检后历史销售记录报告快照不变",
          s1["inspection_report_id"] == r2_id and s1["report_no"] == r2_no,
          {k: s1.get(k) for k in ("inspection_report_id", "report_no")}, {"id": r2_id, "no": r2_no})

    st, _, o2, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "验收购货企业", "order_date": D_ORDER,
        "items": [{"finished_lot_id": fl1, "bags": 10, "unit_price": 15.0}]})
    check("F-18", "复检后新出库单生成 20261224002 并使用最新报告 r5",
          st == 200 and o2.get("order_no") == "20261224002"
          and o2["items"][0].get("inspection_report_id") == r5_id
          and o2["items"][0].get("report_no") == r5_no
          and approx(o2.get("total_weight"), 0.1, 1e-9) and approx(o2.get("total_amount"), 3000.0, 1e-9),
          {"status": st, "order": {k: o2.get(k) for k in ("order_no", "total_weight", "total_amount")},
           "item": o2.get("items", [{}])[0] if isinstance(o2, dict) else None},
          "20261224002/r5/0.1t/3000")
    sales = admin.call("GET", "/api/sales")[2]
    s2 = [s for s in sales if s.get("order_id") == o2.get("id")][0]
    check("F-19", "新出库单销售记录快照关联最新报告 r5",
          s2["inspection_report_id"] == r5_id and s2["report_no"] == r5_no,
          {k: s2.get(k) for k in ("inspection_report_id", "report_no")}, {"id": r5_id, "no": r5_no})

    # 产品改名：历史出库/销售快照不变，当前成品批次同步主数据新名称
    st, _, d, _ = admin.call("PUT", "/api/products/%d" % pid, {"name": "验收改名大米"})
    check("F-20", "产品改名成功", st == 200 and d.get("ok") is True, {"status": st, "body": d}, 200)
    detail = admin.call("GET", "/api/orders/%d" % o1["id"])[2]
    sales = admin.call("GET", "/api/sales")[2]
    fl1_row = db_one("SELECT product_name FROM finished_lots WHERE id=?", (fl1,))
    check("F-21", "产品改名后历史出库单/销售记录快照不变，当前成品批次同步新名称",
          all(i["product_name"] == PRODUCT_NAME for i in detail["items"])
          and all(s["product_name"] == PRODUCT_NAME for s in sales if s["order_id"] == o1["id"])
          and fl1_row["product_name"] == "验收改名大米",
          {"order_names": [i["product_name"] for i in detail["items"]],
           "sales_names": [s["product_name"] for s in sales if s["order_id"] == o1["id"]],
           "lot_name": fl1_row["product_name"]}, {"order/sales": PRODUCT_NAME, "lot": "验收改名大米"})
    admin.call("PUT", "/api/products/%d" % pid, {"name": PRODUCT_NAME})

    # 为 G 的追溯口径缺陷准备一份最新草稿（不改批次状态）
    st, _, r6, _ = admin.call("POST", "/api/inspection-reports", {
        "finished_lot_id": fl1, "action": "draft", "items": []})
    check("E-29", "为追溯口径准备草稿报告成功且不影响批次最新签发报告",
          st == 200 and r6.get("report_status") == "草稿"
          and _lot_state(admin, fl1)["latest_report_id"] == r5_id,
          {"status": st, "r6": r6, "lot": _lot_state(admin, fl1)}, "草稿/latest=r5")

    CTX.update({
        "r1_id": r1_id, "r1_no": r1_no, "r2_id": r2_id, "r2_no": r2_no,
        "r5_id": r5_id, "r5_no": r5_no, "rre_id": rre_id, "rre_no": rre_no,
        "r6_id": r6["id"], "r6_no": r6["report_no"],
        "o1": o1, "o2": o2, "o1_id": o1["id"], "o2_id": o2["id"],
    })


# ----------------------------- G 库存 / 追溯 / 看板口径 -----------------------------


def test_G_inventory_trace_dashboard():
    admin = CTX["admin"]
    pid = CTX["pid"]
    vid2 = CTX["vid2"]
    lot2 = CTX["lot2"]
    fl1 = CTX["fl1"]
    fl2 = CTX["fl2"]
    o1_id = CTX["o1_id"]

    # 新增一个待检成品批次，供 pending_inspection 口径验证
    st, _, p3, _ = admin.call("POST", "/api/production", {
        "product_id": pid, "production_date": D_PROD, "finished_tons": 0.5,
        "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 0.29}]})
    check("G-01", "新增第三条生产记录批次自动 -3 且待检",
          st == 200 and p3.get("batch_no") == D_PROD + "-3",
          {"status": st, "body": p3}, "2026-12-22-3")
    fl3 = p3.get("finished_lot_id")
    CTX["fl3"] = fl3
    usage = db_one("SELECT raw_used_tons FROM production_raw_usage WHERE production_id=?", (p3.get("production_id"),))
    check("G-02", "0.29 吨 ÷ 0.58 出米率扣减 0.50 吨",
          approx(usage["raw_used_tons"], 0.5, 1e-9), usage, 0.5)

    # 将 fl2 剩余 4.5 吨全部出库，验证剩余为 0 时 only_available 隐藏
    st, _, o3, _ = admin.call("POST", "/api/orders", {
        "sales_region": "吉林省长春市", "customer_name": "验收清零企业", "order_date": D_ORDER,
        "items": [{"finished_lot_id": fl2, "bags": 450, "unit_price": 10.0}]})
    check("G-03", "fl2 剩余 4.5 吨全部出库成功",
          st == 200 and o3.get("order_no") == "20261224003"
          and approx(o3.get("total_weight"), 4.5, 1e-9),
          {"status": st, "body": {k: o3.get(k) for k in ("order_no", "total_weight")}}, "20261224003/4.5t")
    st, _, avail, _ = admin.call("GET", "/api/finished-lots?only_available=1")
    avail_ids = {f["id"] for f in avail}
    st2, _, allf, _ = admin.call("GET", "/api/finished-lots")
    fl2_all = [f for f in allf if f["id"] == fl2]
    check("G-04", "成品库存 only_available 隐藏剩余为 0 的批次，全部列表仍可见",
          st == 200 and st2 == 200 and fl2 not in avail_ids
          and fl1 in avail_ids and fl3 in avail_ids
          and all(f["qty_remaining"] > 0.0005 for f in avail)
          and fl2_all and approx(fl2_all[0]["qty_remaining"], 0.0, 1e-9),
          {"avail_ids": sorted(avail_ids), "fl2_remaining": fl2_all[0]["qty_remaining"] if fl2_all else None},
          "fl2 hidden, fl1/fl3 visible")

    # 库存口径：原粮/成品库存与流水勾稽
    raw_rec = db_rows(
        """SELECT l.id, l.batch_no, l.qty_remaining,
                  COALESCE((SELECT SUM(CASE WHEN s.direction='in' THEN s.qty ELSE -s.qty END)
                            FROM stock_ledger s WHERE s.item_type='raw' AND s.item_id=l.id), 0) AS led
           FROM raw_lots l ORDER BY l.id""")
    bad_raw = [r for r in raw_rec if abs(float(r["led"]) - float(r["qty_remaining"])) > 1e-6]
    check("G-05", "原粮批次剩余 = 原粮入库流水 - 生产领用流水（逐批次勾稽）",
          len(raw_rec) > 0 and not bad_raw, {"lots": len(raw_rec), "mismatch": bad_raw},
          "all reconcile")
    fin_rec = db_rows(
        """SELECT l.id, l.batch_no, l.qty_remaining,
                  COALESCE((SELECT SUM(CASE WHEN s.direction='in' THEN s.qty ELSE -s.qty END)
                            FROM stock_ledger s WHERE s.item_type='finished' AND s.item_id=l.id), 0) AS led
           FROM finished_lots l ORDER BY l.id""")
    bad_fin = [r for r in fin_rec if abs(float(r["led"]) - float(r["qty_remaining"])) > 1e-6]
    check("G-06", "成品批次剩余 = 生产入库流水 - 销售出库流水（逐批次勾稽）",
          len(fin_rec) > 0 and not bad_fin, {"lots": len(fin_rec), "mismatch": bad_fin},
          "all reconcile")
    raw_api = admin.call("GET", "/api/raw/lots")[2]
    check("G-07", "原粮批次库存接口与数据库口径一致",
          len(raw_api) == len(raw_rec) and all(
              approx(r["qty_remaining"], float(db_one("SELECT qty_remaining FROM raw_lots WHERE id=?", (r["id"],))["qty_remaining"]), 1e-9)
              for r in raw_api),
          {"api_count": len(raw_api), "db_count": len(raw_rec)}, len(raw_rec))

    # 批次追溯：8 类关键词
    lot2_row = db_one("SELECT batch_no FROM raw_lots WHERE id=?", (lot2,))
    trace_queries = [
        ("G-TRACE-01", "按检斤单号检索", CTX["ticket_lot2"], [fl1]),
        ("G-TRACE-02", "按原粮批次号检索", lot2_row["batch_no"], [fl1]),
        ("G-TRACE-03", "按生产批次号检索", D_PROD, [fl1]),
        ("G-TRACE-04", "按成品批次号检索", D_PROD + "-2", [fl2]),
        ("G-TRACE-05", "按报告编号检索", CTX["r2_no"], [fl1]),
        ("G-TRACE-06", "按出库单号检索", CTX["o1"]["order_no"], [fl1, fl2]),
        ("G-TRACE-07", "按客户名称检索", "验收购货企业", [fl1, fl2]),
        ("G-TRACE-08", "按销售地区检索", "黑龙江省哈尔滨市", [fl1, fl2]),
    ]
    for case, label, q, expected_ids in trace_queries:
        st, _, tr, _ = admin.call("GET", "/api/trace", params={"q": q})
        got_ids = []
        for ch in (tr.get("chains") if isinstance(tr, dict) else []) or []:
            fid = (ch.get("finished_lot") or {}).get("id")
            if fid is not None:
                got_ids.append(fid)
        check(case, label, st == 200 and all(x in got_ids for x in expected_ids),
              {"status": st, "query": q, "chain_lot_ids": sorted(set(got_ids))}, expected_ids)

    st, _, chain, _ = admin.call("GET", "/api/trace/finished-lot/%d" % fl1)
    chain_order_items = [
        it for o in (chain.get("orders") or []) for it in (o.get("items") or [])
    ] if isinstance(chain, dict) else []
    chain_ok = (
        st == 200 and isinstance(chain, dict)
        and (chain.get("finished_lot") or {}).get("id") == fl1
        and len(chain.get("raw_lots") or []) >= 1
        and len(chain.get("productions") or []) >= 1
        and len(chain.get("reports") or []) >= 3
        and len(chain.get("orders") or []) >= 2
        and len(chain.get("sales") or []) >= 1
        and any(it.get("report_no") == CTX["r2_no"] for it in chain_order_items)
    )
    check("G-TRACE-09", "成品批次追溯链含原粮/生产/检验/出库/销售及历史报告快照",
          chain_ok,
          {"status": st, "raw_lots": len(chain.get("raw_lots") or []),
           "productions": len(chain.get("productions") or []),
           "reports": len(chain.get("reports") or []),
           "orders": len(chain.get("orders") or []),
           "sales": len(chain.get("sales") or [])}, "链路齐全")
    st, _, ch, _ = admin.call("GET", "/api/trace/raw-lot/%d" % lot2)
    check("G-TRACE-10", "原粮批次追溯详情返回下游链路",
          st == 200 and len(ch.get("chains") or []) >= 1, {"status": st, "chains": len(ch.get("chains") or [])}, ">=1")
    st, _, ch, _ = admin.call("GET", "/api/trace/order/%d" % o1_id)
    check("G-TRACE-11", "出库单追溯详情返回链路",
          st == 200 and len(ch.get("chains") or []) >= 2, {"status": st, "chains": len(ch.get("chains") or [])}, ">=2")
    st, _, ch, _ = admin.call("GET", "/api/trace/report/%d" % CTX["r2_id"])
    check("G-TRACE-12", "报告编号追溯详情返回成品批次链路",
          st == 200 and (ch.get("finished_lot") or {}).get("id") == fl1,
          {"status": st, "finished_lot": (ch.get("finished_lot") or {}).get("id")}, fl1)

    st, hdrs, content, _ = admin.call("GET", "/api/trace/export", raw=True,
                                       params={"q": D_PROD})
    meta = xlsm_meta(content) if st == 200 and content[:2] == b"PK" else {}
    check("G-TRACE-13", "批次追溯导出为四表无宏 xlsm",
          st == 200 and content[:2] == b"PK" and meta.get("macro_ct") is True
          and meta.get("has_vba") is False
          and meta.get("sheet_names") == ["原粮信息", "生产信息", "检验信息", "出库信息"],
          {"status": st, "meta": meta}, "四表/无VBA")
    save_evidence_file("trace_export.xlsm", content)

    st, hdrs, content, _ = admin.call("GET", "/api/export/regulatory", raw=True)
    meta = xlsm_meta(content) if st == 200 and content[:2] == b"PK" else {}
    check("G-EXP-01", "合并监管台账导出为六表无宏 xlsm",
          st == 200 and content[:2] == b"PK" and meta.get("macro_ct") is True
          and meta.get("has_vba") is False
          and meta.get("sheet_names") == ["原粮记录", "进货查验记录", "生产明细", "销售记录", "出厂检验报告", "批次追溯明细"],
          {"status": st, "meta": meta}, "六表/无VBA")
    save_evidence_file("regulatory.xlsm", content)

    # 全量数据完整导出：数据汇总 + 全部业务/库存/基础资料分表
    st, hdrs, content, _ = admin.call("GET", "/api/export/full-data", raw=True)
    full_meta = xlsm_meta(content) if st == 200 and content[:2] == b"PK" else {}
    want_sheets = [
        "数据汇总", "入库明细", "原粮收购记录", "进货查验记录", "生产明细",
        "出厂检验报告", "销售记录", "出库单明细", "原粮批次库存", "成品批次库存",
        "库存流水", "批次追溯明细", "产品资料", "原粮品种",
    ]
    check("G-EXP-02", "全量数据导出为 14 表无宏 xlsm（汇总在前，分表在后）",
          st == 200 and content[:2] == b"PK" and full_meta.get("macro_ct") is True
          and full_meta.get("has_vba") is False
          and full_meta.get("sheet_names") == want_sheets,
          {"status": st, "meta": full_meta}, want_sheets)
    full_sheets = load_xlsx(content) if st == 200 and content[:2] == b"PK" else {}
    check("G-EXP-03", "全量数据工作簿所有分表均可读取",
          all(name in full_sheets for name in want_sheets)
          and len(full_sheets.get("数据汇总") or []) >= 3
          and len(full_sheets.get("入库明细") or []) >= 3,
          {"sheets": list(full_sheets.keys()),
           "summary_rows": len(full_sheets.get("数据汇总") or []),
           "inbound_rows": len(full_sheets.get("入库明细") or [])},
          "14 sheets / data rows")
    summary_rows = full_sheets.get("数据汇总") or []
    summary_map = {}
    for row in summary_rows[2:]:
        if len(row) >= 4 and row[1]:
            summary_map[str(row[1])] = row
    check("G-EXP-04", "全量数据汇总包含公司/入库/生产/销售/库存/检验等关键统计",
          "公司名称" in summary_map and "入库明细" in summary_map
          and "生产记录" in summary_map and "出厂检验报告" in summary_map
          and "销售记录" in summary_map and "原粮批次库存" in summary_map
          and "成品批次库存" in summary_map and "库存流水" in summary_map
          and "批次追溯明细" in summary_map,
          {k: summary_map.get(k) for k in ("入库明细", "生产记录", "出厂检验报告",
                                           "销售记录", "原粮批次库存", "成品批次库存", "库存流水")},
          "key metrics present")
    if "入库明细" in summary_map:
        summary_inbound_count = summary_map["入库明细"][2]
        check("G-EXP-05", "全量数据汇总的入库明细笔数与入库明细分表一致",
              int(summary_inbound_count) == max(0, len(full_sheets.get("入库明细") or []) - 2),
              {"summary_count": summary_inbound_count,
               "sheet_rows": max(0, len(full_sheets.get("入库明细") or []) - 2)},
              "equal")
    check("G-EXP-06", "全量数据分表含出库单明细/成品批次/库存流水/产品与品种",
          all(len(full_sheets.get(name) or []) >= 3 for name in
              ("出库单明细", "原粮批次库存", "成品批次库存", "库存流水", "产品资料", "原粮品种")),
          {name: len(full_sheets.get(name) or []) for name in
           ("出库单明细", "原粮批次库存", "成品批次库存", "库存流水", "产品资料", "原粮品种")},
          "all data rows")
    save_evidence_file("full_data.xlsm", content)

    # 批次追溯明细“最新报告”口径：应为最新已签发报告，而不是最新草稿
    try:
        import database as tmp_db
        import inspection_api as tmp_ia
        conn = tmp_db.connect()
        try:
            flat = tmp_ia.fetch_trace_flat_rows(conn)
        finally:
            conn.close()
        row = [r for r in flat if r["finished_lot_id"] == fl1][0]
        check("G-TRACE-FLAT-01",
              "监管台账/批次追溯明细的最新报告编号与结果取最新已签发报告（而非草稿）",
              row.get("latest_report_no") == CTX["r5_no"] and row.get("result") == "合格",
              {"finished_lot_id": fl1, "latest_report_no": row.get("latest_report_no"),
               "result": row.get("result"), "expected_report_no": CTX["r5_no"],
               "draft_report_no": CTX["r6_no"]},
              {"latest_report_no": CTX["r5_no"], "result": "合格"})
    except Exception as exc:
        check("G-TRACE-FLAT-01", "监管台账/批次追溯明细最新报告口径检查", False,
              "%s: %s" % (type(exc).__name__, exc), "最新已签发报告")

    # 看板口径
    today = datetime.now().strftime("%Y-%m-%d")
    month = today[:7]
    st, _, dash, _ = admin.call("GET", "/api/dashboard")
    required_keys = ["today", "month", "generated_at", "todos", "kpis",
                     "raw_stock_by_variety", "finished_stock_by_product", "recent_activity"]
    check("G-DASH-01", "看板返回统一数据字段",
          st == 200 and all(k in dash for k in required_keys),
          {"status": st, "keys": sorted(dash.keys()) if isinstance(dash, dict) else dash}, required_keys)

    raw_stock = round(db_one("SELECT COALESCE(SUM(qty_remaining),0) AS s FROM raw_lots")["s"], 3)
    raw_batch_count = db_one(
        "SELECT COUNT(*) AS c FROM raw_lots WHERE qty_remaining > 0.0005")["c"]
    today_in = round(db_one(
        "SELECT COALESCE(SUM(net_weight),0) AS s FROM weigh_tickets WHERE inbound_date=? AND COALESCE(voided,0)=0",
        (today,))["s"], 3)
    today_in_cnt = db_one(
        "SELECT COUNT(*) AS c FROM weigh_tickets WHERE inbound_date=? AND COALESCE(voided,0)=0",
        (today,))["c"]
    raw_kpi = dash.get("kpis", {}).get("raw_stock", {})
    check("G-DASH-02", "看板原粮库存、批次数和今日入库与数据库一致",
          approx(raw_kpi.get("tons"), raw_stock, 1e-6)
          and raw_kpi.get("batch_count") == raw_batch_count
          and approx(raw_kpi.get("today_inbound_tons"), today_in, 1e-6)
          and raw_kpi.get("today_inbound_count") == today_in_cnt,
          raw_kpi, {"tons": raw_stock, "batch_count": raw_batch_count,
                    "today_inbound_tons": today_in, "today_inbound_count": today_in_cnt})

    vrows = dash.get("raw_stock_by_variety", [])
    v_keys = ("variety_id", "name", "remaining", "batch_count", "today_inbound")
    check("G-DASH-03", "看板原粮库存按品种汇总且与总库存一致",
          all(all(k in v for k in v_keys) for v in vrows)
          and approx(sum(float(v.get("remaining", 0)) for v in vrows), raw_stock, 1e-6)
          and approx(sum(float(v.get("today_inbound", 0)) for v in vrows), today_in, 1e-6),
          {"rows": len(vrows), "sum_remaining": sum(float(v.get("remaining", 0)) for v in vrows),
           "sum_today_inbound": sum(float(v.get("today_inbound", 0)) for v in vrows)},
          {"remaining": raw_stock, "today_inbound": today_in})

    fin_avail = round(db_one(
        "SELECT COALESCE(SUM(qty_remaining),0) AS s FROM finished_lots "
        "WHERE qty_remaining > 0.0005 AND COALESCE(lot_status,'正常')='正常' "
        "AND COALESCE(inspection_status,'待检')='合格'")["s"], 3)
    fin_lot_total = round(db_one(
        "SELECT COALESCE(SUM(qty_remaining),0) AS s FROM finished_lots WHERE qty_remaining > 0.0005")["s"], 3)
    frozen = round(db_one(
        "SELECT COALESCE(SUM(frozen_qty),0) AS s FROM scrap_requests "
        "WHERE request_type='production' AND status='待审批'")["s"], 3)
    fin_total = round(fin_lot_total + frozen, 3)
    fin_pending = round(max(fin_total - fin_avail, 0), 3)
    fin_kpi = dash.get("kpis", {}).get("finished_stock", {})
    fin_rows = dash.get("finished_stock_by_product", [])
    check("G-DASH-04", "看板成品库存拆分可售与待检冻结，并按产品名称合并",
          approx(fin_kpi.get("tons"), fin_total, 1e-6)
          and approx(fin_kpi.get("available_tons"), fin_avail, 1e-6)
          and approx(fin_kpi.get("pending_tons"), fin_pending, 1e-6)
          and all(all(k in p for k in ("name", "specs", "tons", "available_tons", "pending_tons"))
                  for p in fin_rows)
          and approx(sum(float(p.get("tons", 0)) for p in fin_rows), fin_total, 1e-6)
          and approx(sum(float(p.get("available_tons", 0)) for p in fin_rows), fin_avail, 1e-6),
          {"kpi": fin_kpi, "rows": fin_rows},
          {"tons": fin_total, "available_tons": fin_avail, "pending_tons": fin_pending})

    today_prod = round(db_one(
        "SELECT COALESCE(SUM(finished_tons),0) AS s FROM production_records "
        "WHERE production_date=? AND COALESCE(business_status,'正常')='正常'", (today,))["s"], 3)
    today_prod_cnt = db_one(
        "SELECT COUNT(*) AS c FROM production_records "
        "WHERE production_date=? AND COALESCE(business_status,'正常')='正常'", (today,))["c"]
    today_out = round(db_one(
        "SELECT COALESCE(SUM(total_weight),0) AS s FROM orders "
        "WHERE order_date=? AND COALESCE(voided,0)=0", (today,))["s"], 3)
    today_out_cnt = db_one(
        "SELECT COUNT(*) AS c FROM orders WHERE order_date=? AND COALESCE(voided,0)=0", (today,))["c"]
    today_sales = round(db_one(
        "SELECT COALESCE(SUM(total_amount),0) AS s FROM orders "
        "WHERE order_date=? AND COALESCE(voided,0)=0", (today,))["s"], 2)
    month_sales = round(db_one(
        "SELECT COALESCE(SUM(total_amount),0) AS s FROM orders "
        "WHERE order_date BETWEEN ? AND ? AND COALESCE(voided,0)=0",
        (today[:8] + "01", today))["s"], 2)
    kpis = dash.get("kpis", {})
    check("G-DASH-05", "看板生产、出库、今日销售额和本月销售额与数据库一致",
          approx(kpis.get("today_production", {}).get("tons"), today_prod, 1e-6)
          and kpis.get("today_production", {}).get("count") == today_prod_cnt
          and approx(kpis.get("today_outbound", {}).get("tons"), today_out, 1e-6)
          and kpis.get("today_outbound", {}).get("count") == today_out_cnt
          and approx(kpis.get("today_sales", {}).get("amount"), today_sales, 1e-6)
          and approx(kpis.get("month_sales", {}).get("amount"), month_sales, 1e-6),
          kpis, {"today_prod": today_prod, "today_out": today_out, "today_sales": today_sales,
                 "month_sales": month_sales})

    pending_requests = db_one("SELECT COUNT(*) AS c FROM scrap_requests WHERE status='待审批'")["c"]
    pending_insp = db_one(
        "SELECT COUNT(*) AS c FROM finished_lots WHERE qty_remaining > 0.0005 "
        "AND COALESCE(lot_status,'正常')='正常' AND COALESCE(inspection_status,'待检')<>'合格'")["c"]
    todos = dash.get("todos", {})
    check("G-DASH-06", "看板待办数量与数据库一致",
          todos.get("pending_requests") == pending_requests
          and todos.get("pending_inspection") == pending_insp,
          todos, {"pending_requests": pending_requests, "pending_inspection": pending_insp})

    admin.call("PUT", "/api/settings", {"stock_warn_raw_tons": "1000", "stock_warn_finished_tons": "100"})
    st, _, dash2, _ = admin.call("GET", "/api/dashboard")
    alerts = dash2.get("todos", {}).get("alerts", []) if isinstance(dash2, dict) else []
    check("G-DASH-07", "库存低于预警阈值时看板返回原粮与成品预警",
          st == 200 and any("原粮库存" in a.get("text", "") and "低于预警阈值" in a.get("text", "") for a in alerts)
          and any("成品库存" in a.get("text", "") and "低于预警阈值" in a.get("text", "") for a in alerts),
          alerts, "两条 warn")
    admin.call("PUT", "/api/settings", {"stock_warn_raw_tons": "", "stock_warn_finished_tons": ""})

    activity = dash.get("recent_activity", [])
    activity_fields = ("time", "type", "type_key", "target_no", "object", "quantity", "amount", "status")
    activity_times = [a.get("time", "") for a in activity]
    check("G-DASH-08", "看板最近业务动态字段完整且按时间倒序，统计周期字段正确",
          dash.get("today") == today and dash.get("month") == month
          and bool(dash.get("generated_at"))
          and all(all(k in a for k in activity_fields) for a in activity)
          and activity_times == sorted(activity_times, reverse=True),
          {"today": dash.get("today"), "month": dash.get("month"),
           "activity_count": len(activity), "times": activity_times}, "字段完整且倒序")


# ----------------------------- C-02 / C-05 / C-06 桌面 UI 计算器与拆车 -----------------------------


def test_UI_calculator_and_split():
    import desktop.app as dapp
    from PyQt5.QtCore import QDate
    from desktop.widgets import dialogs as dlg

    dlg.info = lambda *a, **k: None
    dlg.warn = lambda *a, **k: None
    dlg.error = lambda *a, **k: None
    dlg.confirm = lambda *a, **k: True
    dlg.prompt_text = lambda *a, **k: ""

    ctx = dapp.build_context([], start_server=False)
    ctx.api.set_base_url(BASE_URL)
    ctx.api.login("admin", ADMIN_PASS)
    win = dapp.open_main_window(ctx)
    win.show()
    ctx.app.processEvents()
    win.switch_module("inbound", force=True)
    ctx.app.processEvents()
    page = win.current_page()
    page.refresh()
    ctx.app.processEvents()

    # ---- C-02 计算器 ----
    page.clear_button.click()
    ctx.app.processEvents()
    check("C-02-01", "清空后计算器四字段为空", page.calc_fields_text() == ("", "", "", ""),
          page.calc_fields_text(), ("", "", "", ""))
    page.calc_total_edit.setText("150000")
    page.calc_jin_price_edit.setText("1.41")
    ctx.app.processEvents()
    fields = page.calc_fields_text()
    check("C-02-02", "未手填数量时自动计算：150000 / (1.41*2000) -> 吨价 2820、数量 53.191",
          fields[2] == "2820" and fields[3] == "53.191", fields, ("150000", "1.41", "2820", "53.191"))
    page.calc_qty_edit.setText("53.19")
    page.calc_qty_edit.textEdited.emit("53.19")
    ctx.app.processEvents()
    check("C-02-03", "用户手填数量后进入手动模式且数量为 53.19",
          page._calc_qty_manual is True and page.calc_fields_text()[3] == "53.19",
          {"manual": page._calc_qty_manual, "fields": page.calc_fields_text()}, "manual=True/53.19")
    page.calc_total_edit.setText("160000")
    ctx.app.processEvents()
    fields = page.calc_fields_text()
    check("C-02-04", "手填数量后修改总价款不覆盖数量",
          fields[0] == "160000" and fields[2] == "2820" and fields[3] == "53.19",
          fields, ("160000", "1.41", "2820", "53.19"))
    page.calc_jin_price_edit.setText("1.5")
    ctx.app.processEvents()
    fields = page.calc_fields_text()
    check("C-02-05", "手填数量后修改斤价不覆盖数量（吨价同步为 3000）",
          fields[1] == "1.5" and fields[2] == "3000" and fields[3] == "53.19",
          fields, ("160000", "1.5", "3000", "53.19"))
    check("C-02-06", "手填数量 >40 吨时拆车清单可见（2 车）",
          page.split_section.isVisible() and page.split_table.rowCount() == 2,
          {"visible": page.split_section.isVisible(), "rows": page.split_table.rowCount()}, "2 rows")
    page.clear_button.click()
    ctx.app.processEvents()
    fields = page.calc_fields_text()
    check("C-02-07", "点击清空按钮后四字段清空并恢复自动模式",
          fields == ("", "", "", "") and page._calc_qty_manual is False,
          {"fields": fields, "manual": page._calc_qty_manual}, ("", "", "", "") + (False,))
    page.calc_total_edit.setText("5401")
    page.calc_jin_price_edit.setText("1.35025")
    ctx.app.processEvents()
    fields = page.calc_fields_text()
    check("C-02-08", "清空后重新输入恢复自动计算（5401 / 2700.5 -> 2）",
          fields == ("5401", "1.35025", "2700.5", "2"), fields, ("5401", "1.35025", "2700.5", "2"))

    # ---- C-05/C-06 拆车 UI + 落库 ----
    page.clear_button.click()
    ctx.app.processEvents()
    page.inbound_date.setDate(QDate.fromString(D_SPLIT, "yyyy-MM-dd"))
    page._select_variety(CTX["vid1"])
    page.farmer_edit.setText("拆车验收农户")
    page.handler_edit.setText("李顺志")
    page.buyer_edit.setText("李明")
    page.split_tare_min_edit.setText("0.5")
    page.split_tare_max_edit.setText("1.2")
    page.calc_total_edit.setText("150000")
    page.calc_jin_price_edit.setText("1.41")
    ctx.app.processEvents()
    page.calc_qty_edit.setText("53.19")
    page.calc_qty_edit.textEdited.emit("53.19")
    ctx.app.processEvents()
    cars = [dict(c) for c in page._split_cars]
    group = page._split_group
    weights = [c["weight"] for c in cars]
    amounts = [c["amount"] for c in cars]
    tares = [c["tare"] for c in cars]
    check("C-05-03", "拆车清单为 2 车，重量合计 53.190、金额合计 150000.00",
          len(cars) == 2 and approx(sum(weights), 53.19, 1e-9) and approx(sum(amounts), 150000.0, 1e-9),
          {"n": len(cars), "weights": weights, "amounts": amounts}, "2/53.19/150000")
    check("C-05-04", "拆车每车净重 <=40 吨且皮重在范围内互不重复",
          all(0.01 - 1e-9 <= w <= 40.0 + 1e-9 for w in weights)
          and len(set(round(t, 2) for t in tares)) == len(tares)
          and all(0.5 - 1e-9 <= t <= 1.2 + 1e-9 for t in tares),
          {"weights": weights, "tares": tares}, "<=40 / distinct in 0.5~1.2")
    check("C-05-05", "清单合计行显示车数/车重/金额",
          "合计：2 车" in page.split_totals_label.text()
          and "53.190" in page.split_totals_label.text()
          and "150000.00" in page.split_totals_label.text(),
          page.split_totals_label.text(), "合计：2车/53.190/150000.00")
    if cars:
        last = cars[-1]
        check("C-05-06", "最后一车单价 = 最后一车金额 ÷ 净重（4 位反算）",
              approx(last["unit_price"], round(last["amount"] / last["weight"], 4), 1e-4)
              and abs(last["unit_price"] - 2820.0) > 1e-4,
              last, "round(amount/weight,4) != 2820")

    saved_tickets = []
    for i in range(len(cars)):
        try:
            page._fill_split_car(i)
            ctx.app.processEvents()
            gross = page.gross_edit.value()
            tare = page.tare_edit.value()
            check("C-06-UI-%02d" % (i + 1),
                  "第 %d 车填入后毛重-皮重=净重且单价同步" % (i + 1),
                  approx(gross - tare, cars[i]["weight"], 1e-6)
                  and approx(page.price_edit.value(), cars[i]["unit_price"], 1e-4),
                  {"gross": gross, "tare": tare, "net": round(gross - tare, 3),
                   "price": page.price_edit.value()}, {"weight": cars[i]["weight"],
                                                       "unit_price": cars[i]["unit_price"]})
            res = page.on_save()
            ctx.app.processEvents()
            ok = isinstance(res, dict) and bool(res.get("ticket_no"))
            check("C-06-UI-S%02d" % (i + 1), "第 %d 车保存成功并标记已保存" % (i + 1),
                  ok and page._split_saved[i] is True and page.split_section.isVisible(),
                  {"result": res, "saved": page._split_saved, "visible": page.split_section.isVisible()},
                  "ticket_no/saved=True")
            if ok:
                saved_tickets.append(res)
        except Exception as exc:
            check("C-06-UI-E%02d" % (i + 1), "第 %d 车保存异常" % (i + 1), False,
                  "%s: %s" % (type(exc).__name__, exc), "保存成功")

    rows = db_rows("SELECT * FROM weigh_tickets WHERE split_group=? ORDER BY split_car_no", (group,))
    check("C-06-10", "拆车两车写入 weigh_tickets 且 split_group/car_no/total 正确",
          len(rows) == 2 and [r["split_car_no"] for r in rows] == [1, 2]
          and all(r["split_car_total"] == 2 for r in rows)
          and all(r["split_group"] == group for r in rows),
          [{k: r[k] for k in ("ticket_no", "split_group", "split_car_no", "split_car_total")} for r in rows],
          "2 rows car_no 1,2 total 2")
    check("C-06-11", "拆车两车净重合计 53.190、金额合计 150000.00",
          approx(sum(r["net_weight"] for r in rows), 53.19, 1e-9)
          and approx(sum(r["amount"] for r in rows), 150000.0, 1e-9),
          {"weights": [r["net_weight"] for r in rows], "amounts": [r["amount"] for r in rows]},
          "53.19/150000")
    if rows and cars:
        check("C-06-12", "split_amount 落库：各车 amount 与清单一致，最后一车补差金额落库",
              all(approx(rows[i]["amount"], cars[i]["amount"], 1e-9) for i in range(min(len(rows), len(cars))))
              and approx(rows[-1]["amount"], cars[-1]["amount"], 1e-9),
              {"db": [r["amount"] for r in rows], "ui": amounts}, amounts)
        check("C-06-13", "最后一车 ticket.unit_price 按金额 ÷ 净重反算写入",
              approx(rows[-1]["unit_price"], round(rows[-1]["amount"] / rows[-1]["net_weight"], 4), 1e-9),
              {"unit_price": rows[-1]["unit_price"],
               "calc": round(rows[-1]["amount"] / rows[-1]["net_weight"], 4)}, "round(amount/net,4)")
        check("C-06-14", "两车属于同一原粮批次 raw_lot_id",
              rows[0]["raw_lot_id"] == rows[1]["raw_lot_id"],
              [r["raw_lot_id"] for r in rows], "same lot")
    lot = db_one("SELECT * FROM raw_lots WHERE variety_id=? AND batch_date=?", (CTX["vid1"], D_SPLIT))
    check("C-06-15", "raw_lots 数量/金额/均价与拆车合计一致",
          lot is not None and approx(lot["qty_in"], 53.19, 1e-9)
          and approx(lot["qty_remaining"], 53.19, 1e-9)
          and approx(lot["total_cost"], 150000.0, 1e-9)
          and approx(lot["avg_price"], round(150000.0 / 53.19, 2), 1e-9),
          lot, {"qty": 53.19, "cost": 150000.0, "avg": round(150000.0 / 53.19, 2)})
    ticket_ids = [r["id"] for r in rows]
    led = db_rows("SELECT * FROM stock_ledger WHERE item_type='raw' AND source_type='weigh_ticket' AND source_id IN (%s) ORDER BY id"
                  % ",".join("?" for _ in ticket_ids), ticket_ids) if ticket_ids else []
    check("C-06-16", "库存流水含拆车两车入库记录且合计 53.190 吨",
          len(led) == 2 and approx(sum(x["qty"] for x in led), 53.19, 1e-9)
          and all(x["direction"] == "in" for x in led),
          [{"qty": x["qty"], "source_no": x["source_no"]} for x in led], "2 rows / 53.19")
    st, _, api_rows, _ = admin_api_get("/api/raw/inbound", {"start_date": D_SPLIT, "end_date": D_SPLIT})
    check("C-06-17", "入库明细接口按日期返回拆车 2 条且带拆分字段",
          st == 200 and len(api_rows) == 2
          and all(r.get("split_group") == group for r in api_rows)
          and sorted(r.get("split_car_no") for r in api_rows) == [1, 2],
          [{"ticket_no": r.get("ticket_no"), "split_car_no": r.get("split_car_no"),
            "amount": r.get("amount")} for r in api_rows] if isinstance(api_rows, list) else api_rows,
          "2 rows with split fields")

    try:
        win.close()
    except Exception:
        pass
    ctx.app.processEvents()


def admin_api_get(path, params=None):
    admin = CTX["admin"]
    st, _, data, _ = admin.call("GET", path, params=params)
    return st, {}, data, None


# ----------------------------- J 备份恢复 -----------------------------


def test_J_backup_restore():
    admin = CTX["admin"]
    st, _, bk, _ = admin.call("POST", "/api/admin/backup", {})
    backup_file = bk.get("file") if isinstance(bk, dict) else None
    check("J-01", "管理员手动备份成功并生成 zyerp_ 备份文件",
          st == 200 and bool(backup_file) and str(backup_file).startswith("zyerp_")
          and str(backup_file).endswith(".db"),
          {"status": st, "body": bk}, "200/zyerp_*.db")
    backup_path = os.path.join(WORK, "backups", str(backup_file))
    check("J-02", "备份文件实际存在且为完整 SQLite 数据库",
          os.path.isfile(backup_path) and os.path.getsize(backup_path) > 0,
          {"path": backup_path, "exists": os.path.isfile(backup_path)}, "exists")
    try:
        bconn = sqlite3.connect(backup_path)
        integrity = bconn.execute("PRAGMA integrity_check").fetchone()[0]
        bprod_count = bconn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        bconn.close()
    except Exception as exc:
        integrity = "ERR:%s" % exc
        bprod_count = -1
    cur_prod_count = db_one("SELECT COUNT(*) AS c FROM products")["c"]
    check("J-03", "备份库 integrity_check=ok 且数据与当前库一致",
          integrity == "ok" and bprod_count == cur_prod_count,
          {"integrity": integrity, "backup_products": bprod_count, "current_products": cur_prod_count},
          "ok / same count")

    st, _, info, _ = admin.call("GET", "/api/admin/backups")
    names = [b.get("name") for b in (info.get("backups") or [])] if isinstance(info, dict) else []
    check("J-04", "备份列表返回 db 信息与备份条目",
          st == 200 and isinstance(info, dict) and bool(info.get("db", {}).get("db_path"))
          and info.get("db", {}).get("db_size", 0) > 0 and backup_file in names,
          {"status": st, "db": info.get("db") if isinstance(info, dict) else None,
           "backup_names": names}, "db info + backup listed")

    for idx, (fname, label, expected_statuses) in enumerate([
        ("not_exists_123.db", "恢复不存在备份被拒绝", (400, 404)),
        ("../evil.db", "恢复路径穿越文件名被拒绝", (400,)),
        ("sub/evil.db", "恢复带子目录文件名被拒绝", (400,)),
        ("evil.txt", "恢复非 .db 文件名被拒绝", (400,)),
    ], start=1):
        st, _, d, _ = admin.call("POST", "/api/admin/restore", {"file": fname})
        check("J-05-%02d" % idx, label, st in expected_statuses,
              {"file": fname, "status": st, "body": d}, expected_statuses)

    st, _, d, _ = admin.call("POST", "/api/products", {
        "name": "备份后临时产品", "spec_kg": 5, "standard": "GB/T1354"})
    check("J-06", "备份后新增数据（用于验证恢复回滚）",
          st == 200 and db_one("SELECT COUNT(*) AS c FROM products WHERE name='备份后临时产品'")["c"] == 1,
          {"status": st, "body": d}, "created")

    st, _, d, _ = admin.call("POST", "/api/admin/restore", {"file": backup_file})
    check("J-07", "从选中备份恢复成功并要求重新登录",
          st == 200 and d.get("ok") is True and d.get("relogin_required") is True
          and str(d.get("safety_backup", "")).startswith("zyerp_"),
          {"status": st, "body": d}, "200/relogin_required=True/safety_backup")
    safety = d.get("safety_backup") if isinstance(d, dict) else None
    safety_path = os.path.join(WORK, "backups", str(safety))
    safety_has_temp = False
    if os.path.isfile(safety_path):
        try:
            sconn = sqlite3.connect(safety_path)
            safety_has_temp = sconn.execute(
                "SELECT COUNT(*) FROM products WHERE name='备份后临时产品'").fetchone()[0] == 1
            sconn.close()
        except Exception:
            safety_has_temp = False
    check("J-08", "恢复前自动生成安全备份且包含恢复前的最新数据",
          os.path.isfile(safety_path) and safety_has_temp,
          {"safety_backup": safety, "exists": os.path.isfile(safety_path), "has_temp": safety_has_temp},
          "exists/contains 备份后临时产品")
    check("J-09", "恢复后数据回到备份时状态（备份后新增产品消失）",
          db_one("SELECT COUNT(*) AS c FROM products WHERE name='备份后临时产品'")["c"] == 0
          and db_one("SELECT COUNT(*) AS c FROM products")["c"] == cur_prod_count,
          {"temp_count": db_one("SELECT COUNT(*) AS c FROM products WHERE name='备份后临时产品'")["c"],
           "product_count": db_one("SELECT COUNT(*) AS c FROM products")["c"]},
          {"temp_count": 0, "product_count": cur_prod_count})
    try:
        conn = sqlite3.connect(DB_PATH)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
    except Exception as exc:
        integrity = "ERR:%s" % exc
    check("J-10", "恢复后当前数据库 integrity_check=ok", integrity == "ok", integrity, "ok")

    # 旧会话失效：备份由当前登录会话创建，备份内包含该 session token
    st, _, me_old, _ = admin.call("GET", "/api/me")
    check("J-11", "恢复备份后旧会话立即失效（/api/me 返回 401）",
          st == 401, {"status": st, "body": me_old}, 401)
    st, _, prod_old, _ = admin.call("GET", "/api/products")
    check("J-12", "恢复备份后旧会话访问业务接口返回 401",
          st == 401, {"status": st, "body": prod_old if st != 401 else "ok"}, 401)

    admin_new = Client(BASE_URL)
    st, data = login(admin_new, "admin", ADMIN_PASS)
    check("J-13", "恢复备份后重新登录成功", st == 200 and data.get("user", {}).get("role") == "管理员",
          {"status": st, "body": data}, 200)
    CTX["admin"] = admin_new
    st, _, info2, _ = admin_new.call("GET", "/api/admin/backups")
    names2 = [b.get("name") for b in (info2.get("backups") or [])] if isinstance(info2, dict) else []
    check("J-14", "安全备份出现在备份列表中", safety in names2, {"safety": safety, "names": names2[:6]},
          "safety listed")


# ----------------------------- K 手机 UA 限制 -----------------------------


def test_K_mobile():
    admin = CTX["admin"]
    mob_admin = Client(BASE_URL, MOBILE_UA)
    st, data = login(mob_admin, "admin", ADMIN_PASS)
    check("K-01", "手机 UA 管理员登录成功", st == 200 and data.get("user", {}).get("role") == "管理员",
          {"status": st, "body": data}, 200)

    redirects = [
        ("K-02", "/dashboard", "/inbound", "手机管理员访问看板重定向到入库录入页"),
        ("K-03", "/records", "/inbound", "手机管理员访问报表导出重定向到入库录入页"),
        ("K-04", "/admin", "/inbound", "手机管理员访问系统管理重定向到入库录入页"),
        ("K-05", "/inspection", "/inbound", "手机管理员访问出厂检验中心重定向到入库录入页"),
        ("K-06", "/inventory", "/inbound", "手机管理员访问库存查询重定向到入库录入页"),
        ("K-07", "/print/1", "/inbound", "手机管理员访问打印页重定向到入库录入页"),
    ]
    for case, path, want_loc, label in redirects:
        st, hdrs, body, _ = mob_admin.call("GET", path, raw=True, follow=False)
        loc = hget(hdrs, "Location")
        check(case, label, st in (301, 302, 303, 307, 308) and loc == want_loc,
              {"status": st, "location": loc}, want_loc)
    st, _, body, _ = mob_admin.call("GET", "/inbound", raw=True)
    check("K-08", "手机管理员可进入原粮入库录入页",
          st == 200 and "原粮检斤入库" in body.decode("utf-8", "replace"), st, "200/原粮检斤入库")
    st, hdrs, body, _ = mob_admin.call("GET", "/outbound", raw=True)
    check("K-09", "手机管理员可进入出库单录入页",
          st == 200 and "新建出库单" in body.decode("utf-8", "replace"), st, "200/新建出库单")
    st, hdrs, body, _ = mob_admin.call("GET", "/entry", raw=True, follow=False)
    check("K-10", "手机访问 /entry 重定向到管理员入库录入页",
          st in (301, 302, 303, 307, 308) and hget(hdrs, "Location") == "/inbound",
          {"status": st, "location": hget(hdrs, "Location")}, "/inbound")

    mob_prod = Client(BASE_URL, MOBILE_UA)
    st, data = login(mob_prod, "prod1", "123456")
    check("K-11", "手机 UA 生产员登录成功", st == 200 and data.get("user", {}).get("role") == "生产员",
          {"status": st, "body": data}, 200)
    for case, path, want_loc, label in [
        ("K-12", "/dashboard", "/production", "手机生产员访问看板重定向到生产录入页"),
        ("K-13", "/inbound", "/production", "手机生产员访问入库页重定向到生产录入页"),
        ("K-14", "/outbound", "/production", "手机生产员访问出库页重定向到生产录入页"),
    ]:
        st, hdrs, body, _ = mob_prod.call("GET", path, raw=True, follow=False)
        loc = hget(hdrs, "Location")
        check(case, label, st in (301, 302, 303, 307, 308) and loc == want_loc,
              {"status": st, "location": loc}, want_loc)
    st, _, body, _ = mob_prod.call("GET", "/production", raw=True)
    check("K-15", "手机生产员可进入生产记录录入页",
          st == 200 and "生产记录录入" in body.decode("utf-8", "replace"), st, "200/生产记录录入")

    mob_out = Client(BASE_URL, MOBILE_UA)
    st, data = login(mob_out, "out1", "123456")
    check("K-16", "手机 UA 出库员登录成功", st == 200 and data.get("user", {}).get("role") == "出库员",
          {"status": st, "body": data}, 200)
    for case, path, want_loc, label in [
        ("K-17", "/dashboard", "/outbound", "手机出库员访问看板重定向到出库录入页"),
        ("K-18", "/production", "/outbound", "手机出库员访问生产页重定向到出库录入页"),
        ("K-19", "/inbound", "/outbound", "手机出库员访问入库页重定向到出库录入页"),
    ]:
        st, hdrs, body, _ = mob_out.call("GET", path, raw=True, follow=False)
        loc = hget(hdrs, "Location")
        check(case, label, st in (301, 302, 303, 307, 308) and loc == want_loc,
              {"status": st, "location": loc}, want_loc)
    st, _, body, _ = mob_out.call("GET", "/outbound", raw=True)
    check("K-20", "手机出库员可进入出库单录入页",
          st == 200 and "新建出库单" in body.decode("utf-8", "replace"), st, "200/新建出库单")

    blocked_paths = [
        ("GET", "/api/dashboard"),
        ("GET", "/api/orders"),
        ("GET", "/api/orders/1"),
        ("GET", "/api/production"),
        ("GET", "/api/raw/inbound"),
        ("GET", "/api/sales"),
        ("GET", "/api/stock-ledger"),
        ("GET", "/api/users"),
        ("GET", "/api/logs"),
        ("GET", "/api/admin/backups"),
        ("GET", "/api/export/production"),
        ("GET", "/api/export/sales"),
        ("GET", "/api/export/raw-ledger"),
        ("GET", "/api/export/inbound"),
        ("GET", "/api/export/inspection"),
        ("GET", "/api/export/regulatory"),
        ("GET", "/api/export/workbook"),
        ("GET", "/api/inspection-reports"),
        ("GET", "/api/inspection-reports/template?finished_lot_id=%d" % CTX["fl1"]),
        ("GET", "/api/inspection-reports/1"),
        ("GET", "/api/inspection-reports/1/export"),
        ("GET", "/api/trace?q=test"),
        ("GET", "/api/trace/finished-lot/%d" % CTX["fl1"]),
        ("GET", "/api/trace/export?q=test"),
        ("POST", "/api/products"),
        ("POST", "/api/raw-varieties"),
        ("PUT", "/api/settings"),
        ("POST", "/api/admin/settings"),
        ("POST", "/api/admin/backup"),
        ("POST", "/api/admin/restore"),
        ("POST", "/api/admin/clear-data"),
        ("POST", "/api/inspection-reports"),
        ("PUT", "/api/inspection-reports/1"),
        ("POST", "/api/inspection-reports/1/void"),
        ("POST", "/api/inspection-reports/1/sign"),
    ]
    bad_blocked = []
    for idx, (method, path) in enumerate(blocked_paths, start=1):
        body = {} if method in ("POST", "PUT") else None
        st, _, data, _ = mob_admin.call(method, path, body)
        detail = data.get("detail") if isinstance(data, dict) else str(data)
        if not (st == 403 and "手机端仅支持录入" in str(detail)):
            bad_blocked.append({"method": method, "path": path, "status": st, "detail": detail})
    check("K-21", "手机 UA 访问看板/列表/库存/导出/检验/追溯/管理接口一律 403 手机端仅支持录入",
          not bad_blocked, {"blocked_total": len(blocked_paths), "failures": bad_blocked},
          "all 403 with 手机端仅支持录入")

    allowed_gets = [
        "/api/me", "/api/settings", "/api/raw-varieties", "/api/products",
        "/api/raw/lots?only_available=1", "/api/finished-lots?only_available=1",
    ]
    bad_allowed = []
    for path in allowed_gets:
        st, _, data, _ = mob_admin.call("GET", path)
        if st != 200:
            bad_allowed.append({"path": path, "status": st, "body": data})
    check("K-22", "手机录入所需读取接口（个人信息/设置/品种/产品/批次）放行",
          not bad_allowed, {"paths": allowed_gets, "failures": bad_allowed}, "all 200")

    # 手机端入库录入 + 皮重 409 确认重发
    p_mob = {
        "inbound_date": D_MOBILE2, "variety_id": CTX["vid1"], "farmer_name": "手机验收农户",
        "gross_weight": 5.0, "tare_weight": 0.05, "unit_price": 3000.0,
    }
    st, _, d, _ = mob_admin.call("POST", "/api/raw/inbound", p_mob)
    check("K-23", "手机管理员可提交原粮入库", st == 200 and bool(d.get("ticket_no")),
          {"status": st, "body": d}, "200/ticket_no")
    st, _, d, _ = mob_admin.call("POST", "/api/raw/inbound", dict(p_mob, gross_weight=4.0))
    check("K-24", "手机端重复皮重返回 409", st == 409 and "皮重" in str(d.get("detail", "")),
          {"status": st, "body": d}, "409/皮重")
    st, _, d, _ = mob_admin.call("POST", "/api/raw/inbound", dict(p_mob, gross_weight=4.0, confirm_duplicate_tare=True))
    check("K-25", "手机端确认皮重后重发成功", st == 200 and d.get("duplicate_tare") is True,
          {"status": st, "body": d}, "200/duplicate_tare=true")

    # 手机端生产录入（生产员）
    st, _, d, _ = mob_prod.call("POST", "/api/production", {
        "product_id": CTX["pid"], "production_date": D_MOBILE1, "finished_tons": 0.2,
        "usages": [{"raw_variety_id": CTX["vid2"], "raw_lot_id": CTX["lot2"], "input_qty": 0.058}],
    })
    check("K-26", "手机生产员可提交生产记录并生成批次",
          st == 200 and d.get("batch_no") == D_MOBILE1,
          {"status": st, "body": d}, "200/batch=2026-12-25")

    # 手机端出库录入（出库员），使用合格可出库批次
    st, _, d, _ = mob_out.call("POST", "/api/orders", {
        "sales_region": "吉林省长春市", "customer_name": "手机验收企业", "order_date": D_MOBILE1,
        "items": [{"finished_lot_id": CTX["fl1"], "bags": 1, "unit_price": 10.0}],
    })
    ok_order = (st == 200 and str(d.get("order_no", "")).startswith("20261225")
                and d.get("items") and d["items"][0].get("inspection_report_id") == CTX["r5_id"])
    check("K-27", "手机出库员可提交出库单且快照最新合格报告 r5",
          ok_order, {"status": st, "body": d}, "200/20261225001/report=r5")
    st, _, d, _ = mob_out.call("POST", "/api/production", {
        "product_id": CTX["pid"], "production_date": D_MOBILE1, "finished_tons": 0.1,
        "usages": [{"raw_variety_id": CTX["vid2"], "raw_lot_id": CTX["lot2"], "input_qty": 0.058}],
    })
    check("K-28", "手机出库员仍不能提交生产记录（服务端角色 403）", st == 403,
          {"status": st, "body": d}, 403)

    # 手机端出库页只显示检验合格且可出库批次（页面过滤源码）
    st, _, html_bytes, _ = admin.call("GET", "/static/outbound.html", raw=True)
    out_html = html_bytes.decode("utf-8", "replace")
    check("K-29", "手机出库录入页过滤仅保留检验合格且 shippable 批次",
          st == 200 and "l.inspection_status === '合格' && l.shippable !== false" in out_html,
          {"status": st, "has_filter": "l.inspection_status === '合格' && l.shippable !== false" in out_html},
          "filter present")
    st, _, js_bytes, _ = admin.call("GET", "/static/js/common.js", raw=True)
    js = js_bytes.decode("utf-8", "replace")
    check("K-30", "手机端顶栏标识「手机录入端 · 仅限录入」存在",
          "手机录入端 · 仅限录入" in js, "手机录入端 · 仅限录入" in js, True)

    # /api/health 不在 README 手机端放行白名单内
    st, _, data, _ = mob_admin.call("GET", "/api/health")
    check("K-31", "手机 UA 访问 /api/health 应按白名单返回 403（README 仅列登录/退出/个人信息/改密/设置/品种产品批次/三类录入）",
          st == 403, {"status": st, "body": data}, 403)

    for case, ua, label in [
        ("K-32", IPHONE_UA, "iPhone UA 访问列表接口同样被 403 拦截"),
        ("K-33", "Mozilla/5.0 (Linux; android 13) Mobile Safari/537.36", "小写 android UA 同样被识别拦截"),
    ]:
        c = Client(BASE_URL, ua)
        login(c, "admin", ADMIN_PASS)
        st, _, data, _ = c.call("GET", "/api/orders")
        check(case, label, st == 403 and "手机端仅支持录入" in str(data.get("detail", "")),
              {"status": st, "body": data}, "403/手机端仅支持录入")


def test_L_duplicate_and_validation():
    admin = Client(BASE_URL)
    st, data = login(admin, "admin", ADMIN_PASS)
    check("L-00", "最终复核管理员登录成功", st == 200, st, 200)
    if st != 200:
        return
    st, _, lots, _ = admin.call("GET", "/api/finished-lots?only_available=1")
    cand = None
    for lot in lots or []:
        if lot.get("shippable") is True and float(lot.get("qty_remaining") or 0) > 0.5:
            cand = lot
            break
    check("L-01", "存在可用于复核的合格成品批次", cand is not None,
          [{"id": x.get("id"), "remaining": x.get("qty_remaining")} for x in (lots or [])[:3]],
          "shippable=True & remaining>0.5")
    if cand is None:
        return

    lot_id = cand["id"]
    before_rem = float(cand["qty_remaining"])
    before_orders = db_one("SELECT COUNT(*) AS c FROM orders")["c"]
    payload = {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "重复提交测试企业",
        "order_date": D_MOBILE2,
        "items": [{"finished_lot_id": lot_id, "bags": 10, "unit_price": 10.0}],
    }
    st1, _, o1, _ = admin.call("POST", "/api/orders", payload)
    st2, _, o2, _ = admin.call("POST", "/api/orders", payload)
    after_orders = db_one("SELECT COUNT(*) AS c FROM orders")["c"]
    lot_after = db_one("SELECT qty_remaining FROM finished_lots WHERE id=?", (lot_id,))
    check("L-04a", "5 秒内完全相同的重复出库提交返回同一张出库单",
          st1 == 200 and st2 == 200 and o1.get("id") == o2.get("id")
          and o1.get("order_no") == o2.get("order_no"),
          {"first": {"status": st1, "id": o1.get("id"), "no": o1.get("order_no")},
           "second": {"status": st2, "id": o2.get("id"), "no": o2.get("order_no")}},
          "same order")
    check("L-04b", "重复提交只生成一张出库单且库存只扣减一次",
          after_orders == before_orders + 1
          and approx(before_rem - float(lot_after["qty_remaining"]), 0.1, 1e-6),
          {"orders_before": before_orders, "orders_after": after_orders,
           "before_rem": before_rem, "after_rem": lot_after["qty_remaining"]},
          "orders+1, remaining-0.1")

    before = db_one("SELECT COUNT(*) AS c FROM orders")["c"]
    st, _, d, _ = admin.call("POST", "/api/orders", {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "零重量测试企业",
        "order_date": D_MOBILE2,
        "items": [{"finished_lot_id": lot_id, "bags": 0.01, "unit_price": 10.0}],
    })
    check("L-05", "四舍五入后重量为 0 的出库明细被拒绝",
          st == 400 and "重量必须大于 0" in str(d.get("detail", ""))
          and db_one("SELECT COUNT(*) AS c FROM orders")["c"] == before,
          {"status": st, "body": d}, "400/重量必须大于 0")

    st, _, raw_lots, _ = admin.call("GET", "/api/raw/lots?only_available=1")
    raw = None
    for r in raw_lots or []:
        if float(r.get("qty_remaining") or 0) > 0.5:
            raw = r
            break
    check("L-06", "存在可用于复核的原粮批次", raw is not None,
          [{"id": x.get("id"), "remaining": x.get("qty_remaining")} for x in (raw_lots or [])[:3]],
          "remaining>0.5")
    if raw is not None:
        st, _, p, _ = admin.call("POST", "/api/production", {
            "product_id": CTX["pid"], "production_date": D_MOBILE2,
            "finished_tons": 0.2,
            "usages": [{"raw_variety_id": raw["variety_id"], "raw_lot_id": raw["id"],
                        "input_qty": 0.05}],
        })
        check("L-07", "复核生产记录保存成功", st == 200 and bool(p.get("finished_lot_id")),
              {"status": st, "body": p}, "200/finished_lot_id")
        usage = db_one("SELECT * FROM production_raw_usage WHERE production_id=? ORDER BY id DESC LIMIT 1",
                       (p.get("production_id"),))
        led = db_one("SELECT * FROM stock_ledger WHERE source_type='production' AND source_id=? "
                     "AND item_type='raw' ORDER BY id DESC LIMIT 1", (p.get("production_id"),))
        check("L-08", "生产领用流水 batch_no 使用真实原粮批次号（不是批次日期）",
              usage is not None and led is not None
              and led["batch_no"] == usage["raw_batch_no"]
              and led["batch_no"] != usage["raw_batch_date"],
              {"usage_batch_no": usage["raw_batch_no"] if usage else None,
               "usage_batch_date": usage["raw_batch_date"] if usage else None,
               "ledger_batch_no": led["batch_no"] if led else None},
              "ledger.batch_no == raw_batch_no")
        bad_items = full_items()
        bad_items[0]["conclusion"] = "不合格"
        st, _, d, _ = admin.call("POST", "/api/inspection-reports", {
            "finished_lot_id": p.get("finished_lot_id"), "action": "sign",
            "conclusion": "合格", "items": bad_items,
        })
        check("L-09", "不合格项配人工结论“合格”被拒绝签发",
              st == 400 and "不一致" in str(d.get("detail", "")),
              {"status": st, "body": d}, "400/结论不一致")

    st, _, content, _ = admin.call(
        "GET", "/api/export/inbound", raw=True, params={"farmer": "生产原料农户"})
    rows = load_xlsx(content).get("入库明细", []) if st == 200 else []
    data_rows = rows[2:] if len(rows) > 2 else []
    check("L-10", "入库明细导出按农户筛选，只包含该农户记录",
          st == 200 and len(data_rows) >= 1
          and all(cell_str(r[2]) == "生产原料农户" for r in data_rows),
          {"status": st, "rows": len(data_rows),
           "farmers": sorted(set(cell_str(r[2]) for r in data_rows))},
          "all rows 生产原料农户")


# ----------------------------- 主流程 -----------------------------


def write_evidence():
    os.makedirs(EVID_DIR, exist_ok=True)
    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = [r for r in RESULTS if r["status"] != "PASS"]
    summary = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": BASE_URL,
        "work_copy": WORK,
        "total": len(RESULTS),
        "passed": passed,
        "failed": len(failed),
    }
    payload = {"summary": summary, "results": RESULTS}
    for path in (EVID_JSON, os.path.join(EVID_DIR, "results.json")):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    print("\n" + "=" * 72)
    print("SUMMARY total=%d passed=%d failed=%d" % (len(RESULTS), passed, len(failed)))
    for r in failed:
        print("FAILED: %s | %s | actual=%s | expected=%s" %
              (r["case"], r["name"], r["actual"], r["expected"]))
    print("EVIDENCE: %s" % EVID_JSON)
    print("=" * 72)
    sys.stdout.flush()


def main():
    os.makedirs(EVID_DIR, exist_ok=True)
    copy_project(WORK)
    sys.path.insert(0, WORK)
    os.chdir(WORK)
    try:
        start_server()
        check("ENV-01", "临时副本服务启动成功（/api/health=200）", True, BASE_URL, "200")
        run_group("B", test_B)
        run_group("C_TARE_40_EXP", test_C_tare_40_export)
        run_group("C_CALC", test_C_calc_logic)
        run_group("D", test_D_production)
        run_group("EF", test_EF_inspection_outbound)
        run_group("G", test_G_inventory_trace_dashboard)
        run_group("UI", test_UI_calculator_and_split)
        run_group("J", test_J_backup_restore)
        run_group("K", test_K_mobile)
        run_group("L", test_L_duplicate_and_validation)
    finally:
        stop_server()
        write_evidence()
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0 if all(r["status"] == "PASS" for r in RESULTS) else 1)
