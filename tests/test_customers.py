# -*- coding: utf-8 -*-
"""客户资料功能回归：接口、权限、桌面端系统管理与出库客户选择。

用法：
    .venv38\\Scripts\\python.exe tests\\test_customers.py
"""
import http.cookiejar
import json
import os
import shutil
import socket
import sys
import tempfile
import time
import traceback
import urllib.request

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_FILES = ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py",
            "inspection_api.py", "excel_export.py", "security.py", "run_server.py", "print_screenshot.py"]
DIRS = ["static", "desktop", "templates", "api", "services"]
_passed = 0
_failed = []


def check(cond, label):
    global _passed
    if cond:
        _passed += 1
        print("  [OK] " + label)
    else:
        _failed.append(label)
        print("  [FAIL] " + label)


def copy_project(work):
    for name in PY_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(work, name))
    for name in DIRS:
        shutil.copytree(os.path.join(ROOT, name), os.path.join(work, name),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("data", "backups", "out"):
        os.makedirs(os.path.join(work, name), exist_ok=True)


def free_port(start=8320, end=8380):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def mobile_json(opener, base_url, method, path, payload=None):
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 Chrome/109.0.0.0 Mobile Safari/537.36",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(base_url + path, data=data, method=method, headers=headers)
    with opener.open(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def main():
    work = tempfile.mkdtemp(prefix="zyerp_customers_")
    copy_project(work)
    port = free_port()
    os.chdir(work)
    sys.path.insert(0, work)
    errors = []
    ctx = None
    try:
        import desktop.app as dapp
        from desktop.api_client import ApiClient, ApiError
        from desktop.widgets import dialogs as _dlg
        _dlg.info = lambda *a, **k: None
        _dlg.warn = lambda *a, **k: None
        _dlg.error = lambda *a, **k: errors.append(a)
        _dlg.confirm = lambda *a, **k: True

        ctx = dapp.build_context([], start_server=True, port=port)
        ctx.api.login("admin", "admin123")

        rows = ctx.api.get("/api/customers")
        check(rows == [], "客户资料空表初始化，名单不写死在代码里")

        hefei = ctx.api.post("/api/customers", {
            "name": "王总", "sales_region": "合肥", "contact": "王经理",
            "phone": "13800000001", "address": "合肥市", "remark": "重点客户",
        })["customer"]
        yichang = ctx.api.post("/api/customers", {
            "name": "王总", "sales_region": "宜昌",
        })["customer"]
        beijing = ctx.api.post("/api/customers", {
            "name": "张晓龙", "sales_region": "北京", "contact": "张总",
            "phone": "13900000002",
        })["customer"]
        check(hefei["id"] != yichang["id"] and hefei["active"] is True,
              "同名的两个“王总”可按不同销售地区同时存在")
        check(hefei["address"] == "合肥市" and yichang["contact"] == "",
              "客户资料空字段保持为空，不编造联系人电话")

        try:
            ctx.api.post("/api/customers", {"name": "王总", "sales_region": "合肥"})
            check(False, "同地区同名客户重复新增应拒绝")
        except ApiError as exc:
            check(exc.status == 400 and "已存在" in exc.message, "同地区同名客户重复新增被拒绝")

        try:
            ctx.api.post("/api/customers", {"name": "", "sales_region": "合肥"})
            check(False, "客户名称必填")
        except ApiError as exc:
            check(exc.status in (400, 422), "客户名称必填被拒绝")

        updated = ctx.api.put("/api/customers/%d" % yichang["id"], {
            "contact": "李经理", "phone": "13700000003", "remark": "宜昌客户",
        })["customer"]
        check(updated["contact"] == "李经理" and updated["phone"] == "13700000003",
              "编辑客户带出联系人电话并保存")

        inactive = ctx.api.post("/api/customers", {
            "name": "停用客户", "sales_region": "测试地区",
        })["customer"]
        ctx.api.put("/api/customers/%d" % inactive["id"], {"active": False})
        active_rows = ctx.api.get("/api/customers")
        all_rows = ctx.api.get("/api/customers", params={"include_inactive": 1})
        check(len(active_rows) == 3 and len(all_rows) == 4,
              "停用客户不出现在出库可选列表，管理列表可看到全部")
        check(all(r["name"] != "停用客户" for r in active_rows),
              "出库可选列表只包含启用客户")

        ctx.api.post("/api/users", {
            "username": "ck_test", "display_name": "出库测试", "password": "123456", "role": "出库员",
        })
        ctx.api.post("/api/users", {
            "username": "sc_test", "display_name": "生产测试", "password": "123456", "role": "生产员",
        })
        ck = ApiClient(ctx.api.base_url)
        ck.login("ck_test", "123456")
        ck_rows = ck.get("/api/customers")
        check(isinstance(ck_rows, list) and len(ck_rows) == 3, "出库员可以读取客户资料供出库选择")
        try:
            ck.post("/api/customers", {"name": "越权客户", "sales_region": "北京"})
            check(False, "出库员不能新增客户")
        except ApiError as exc:
            check(exc.status == 403, "出库员不能新增客户")
        sc = ApiClient(ctx.api.base_url)
        sc.login("sc_test", "123456")
        try:
            sc.get("/api/customers")
            check(False, "生产员不能读取客户资料")
        except ApiError as exc:
            check(exc.status == 403, "生产员不能读取客户资料")

        mobile_jar = http.cookiejar.CookieJar()
        mobile_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(mobile_jar))
        status, mobile_rows = mobile_json(mobile_opener, ctx.api.base_url, "POST", "/api/login",
                                          {"username": "admin", "password": "admin123"})
        check(status == 200, "手机端管理员登录成功")
        status, mobile_rows = mobile_json(mobile_opener, ctx.api.base_url, "GET", "/api/customers")
        check(status == 200 and isinstance(mobile_rows, list) and len(mobile_rows) == 3,
              "手机端出库页允许读取客户资料")

        win = dapp.open_main_window(ctx)
        win.show()
        ctx.app.processEvents()
        win.switch_module("settings", force=True)
        ctx.app.processEvents()
        settings = win.current_page()
        tab_names = [settings.tabs.tabText(i) for i in range(settings.tabs.count())]
        check("客户资料" in tab_names and tab_names[tab_names.index("客户资料") - 1] == "产品资料",
              "桌面端系统管理在产品资料后增加客户资料页签")
        settings.add_customer({
            "name": "宏顺粮油", "sales_region": "苏州", "contact": "顾经理",
            "phone": "13600000004", "address": "苏州市", "remark": "",
        })
        check(len(settings._customers) == 5 and len(settings.customers_table.rows()) == 5,
              "桌面端系统管理可新增客户并刷新表格")
        settings.update_customer(yichang["id"], {
            "name": "王总", "sales_region": "宜昌", "contact": "李经理",
            "phone": "13700000003", "address": "", "remark": "宜昌客户", "active": True,
        })
        check(any(c["id"] == yichang["id"] and c["contact"] == "李经理" for c in settings._customers),
              "桌面端系统管理可编辑客户资料")

        win.switch_module("outbound", force=True)
        ctx.app.processEvents()
        page = win.current_page()
        page.refresh()
        ctx.app.processEvents()
        combo = page.customer_combo
        labels = [combo.itemText(i) for i in range(1, combo.count())]
        check(combo.itemData(0) is None and "选择客户" in combo.itemText(0),
              "出库页客户选择框默认显示占位提示")
        check(len(labels) == 4 and "合肥 · 王总" in labels and "宜昌 · 王总" in labels
              and "苏州 · 宏顺粮油" in labels,
              "出库客户列表显示“销售地区 · 客户名称”，停用客户不出现")
        check("测试地区 · 停用客户" not in labels, "停用客户不出现在出库下拉")

        combo.setEditText("王总")
        ctx.app.processEvents()
        shown = [combo.itemData(i) for i in range(combo.count())]
        check(len(shown) == 2 and {c["sales_region"] for c in shown} == {"合肥", "宜昌"},
              "输入客户名称“王总”可搜索出两个地区的王总")
        combo.setEditText("宜昌")
        ctx.app.processEvents()
        shown = [combo.itemData(i) for i in range(combo.count()) if isinstance(combo.itemData(i), dict)]
        check(len(shown) == 1 and shown[0]["sales_region"] == "宜昌",
              "输入销售地区“宜昌”可过滤对应客户")
        combo._select_index(0)
        ctx.app.processEvents()
        check(combo.current_customer() and combo.current_customer().get("sales_region") == "宜昌",
              "从搜索结果选中宜昌王总")
        check(page.sales_region_edit.text() == "宜昌" and page.customer_edit.text() == "王总"
              and page.contact_edit.text() == "李经理" and page.phone_edit.text() == "13700000003",
              "选中客户带出销售地区、企业名称、联系人和电话")
        check(combo.currentText() == "宜昌 · 王总", "选中后客户选择框回显地区与客户名称")

        page.sales_region_edit.setText("荆州")
        page.sales_region_edit.textEdited.emit("荆州")
        ctx.app.processEvents()
        check(combo.current_customer() is None and "选择客户" in combo.currentText(),
              "手动修改销售地区导致与客户资料不一致时清空客户选择")
        check(page.customer_edit.text() == "王总",
              "手动修改字段后保留手动填写内容，不清空表单")

        combo.setEditText("合肥")
        ctx.app.processEvents()
        combo._select_index(0)
        ctx.app.processEvents()
        check(page.contact_edit.text() == "王经理" and page.phone_edit.text() == "13800000001",
              "重新选择合肥王总带出对应联系人和电话")
        page.contact_edit.setText("手动联系人")
        page.contact_edit.textEdited.emit("手动联系人")
        ctx.app.processEvents()
        check(combo.current_customer() is not None
              and combo.current_customer().get("sales_region") == "合肥",
              "手动修改联系人不清空客户选择")

        page.fill_order("南京", "王总", [])
        ctx.app.processEvents()
        check(combo.current_customer() is None and page.sales_region_edit.text() == "南京"
              and page.customer_edit.text() == "王总",
              "打开历史出库单且无匹配客户时清空选择并保留原单据字段")
        page.fill_order("合肥", "王总", [])
        ctx.app.processEvents()
        check(combo.current_customer() and combo.current_customer().get("sales_region") == "合肥",
              "打开历史出库单且存在匹配客户时自动选中")
        page._continue_next()
        ctx.app.processEvents()
        check(combo.current_customer() is None and page.sales_region_edit.text() == ""
              and page.customer_edit.text() == "",
              "继续下一单时客户选择与表单字段一起清空")

        admin_html = open(os.path.join(ROOT, "static", "admin.html"), encoding="utf-8").read()
        outbound_html = open(os.path.join(ROOT, "static", "outbound.html"), encoding="utf-8").read()
        css = open(os.path.join(ROOT, "static", "css", "app.css"), encoding="utf-8").read()
        check('id="customerBody"' in admin_html and "loadCustomers" in admin_html
              and "/api/customers?include_inactive=1" in admin_html,
              "网页端系统管理包含客户资料列表和加载逻辑")
        check('id="addCustomerBtn"' in admin_html and "/api/customers" in admin_html,
              "网页端系统管理包含新增客户入口")
        check('id="customerPickerBtn"' in outbound_html and "openCustomerPicker" in outbound_html
              and "custPickSearch" in outbound_html and "/api/customers" in outbound_html,
              "网页端和手机端出库页包含可搜索客户选择弹层")
        check("clearCustomerSelection" in outbound_html and "customerLabel(c)" in outbound_html
              and "clearCustomerSelection();" in outbound_html,
              "出库网页客户端按“地区 · 客户”展示并支持不一致清空")
        check("customer-pick-mask" in css and "align-items: flex-end" in css,
              "手机端客户选择弹层使用底部列表样式")
        check(not errors, "桌面端交互过程没有错误弹窗")
    except Exception:
        traceback.print_exc()
        _failed.append("执行异常")
    finally:
        try:
            if ctx is not None and ctx.stop_backend:
                ctx.stop_backend()
        except Exception:
            pass
        time.sleep(0.3)
        shutil.rmtree(work, ignore_errors=True)

    print("\nCUSTOMERS TEST: %d passed, %d failed" % (_passed, len(_failed)))
    if _failed:
        print("FAILED CHECKS:")
        for item in _failed:
            print("  - " + item)
    return 0 if not _failed else 1


if __name__ == "__main__":
    sys.exit(main())
