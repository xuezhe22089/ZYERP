# -*- coding: utf-8 -*-
"""生产管理页集成回归：产品关键字过滤选择、右侧原粮批次双击填入。

离屏 PyQt5 + 隔离临时副本/临时数据库，不写正式 data。
用法：
    $env:QT_QPA_PLATFORM='offscreen'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_ui_production_product_select.py
"""
import os
import random
import shutil
import socket
import sys
import tempfile
import time
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_FILES = ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py", "inspection_api.py", "excel_export.py", "security.py", "run_server.py", "print_screenshot.py"]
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


def free_port(start=8220, end=8260):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def main():
    work = tempfile.mkdtemp(prefix="zyerp_prod_ui_")
    copy_project(work)
    port = free_port()
    os.chdir(work)
    sys.path.insert(0, work)
    errors = []
    try:
        from PyQt5.QtWidgets import QTableWidget
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        import desktop.app as dapp
        from desktop.api_client import ApiError
        from desktop.widgets import dialogs as _dlg

        _dlg.info = lambda *a, **k: None
        _dlg.warn = lambda *a, **k: None
        _dlg.error = lambda *a, **k: errors.append(a)
        _dlg.confirm = lambda *a, **k: True
        _dlg.prompt_text = lambda *a, **k: ""

        ctx = dapp.build_context([], start_server=True, port=port)
        try:
            ctx.api.login("admin", "admin123")
            for payload in (
                {"name": "五常稻花香", "spec_kg": 10, "standard": "GB/T19266",
                 "eagle_mark": True, "quality_grade": "一等"},
                {"name": "珍珠米", "spec_kg": 5, "standard": "GB/T1354",
                 "eagle_mark": False, "quality_grade": "二等"},
            ):
                ctx.api.post("/api/products", payload)
            varieties = ctx.api.get("/api/raw-varieties")
            vid = varieties[0]["id"]
            today = time.strftime("%Y-%m-%d")
            ctx.api.post("/api/raw/inbound", {
                "inbound_date": today, "variety_id": vid, "farmer_name": "集成测试农户",
                "gross_weight": 10.5, "tare_weight": 0.5, "unit_price": 3000.0,
                "handler": "经手人", "buyer": "采购员",
            })

            win = dapp.open_main_window(ctx)
            win.show()
            ctx.app.processEvents()
            win.switch_module("production", force=True)
            page = win.current_page()
            page.refresh()
            ctx.app.processEvents()

            combo = page.product_combo
            check(combo.count() == 2, "生产页加载 2 个可用产品")
            check(not hasattr(page, "standard_combo") and not hasattr(page, "grade_edit")
                  and not hasattr(page, "eagle_check"),
                  "生产页已移除执行标准、质量等级和鹰标输入控件")

            # 模拟用户输入关键字筛选
            combo.setEditText("珍珠")
            ctx.app.processEvents()
            check(combo.count() == 1 and "珍珠米" in combo.itemText(0),
                  "输入关键字后产品下拉只保留匹配项")
            check(combo.current_product() is None,
                  "输入关键字未确认前不误选旧产品")

            # 真实鼠标点击下拉弹出项
            combo.showPopup()
            ctx.app.processEvents()
            view = combo.view()
            idx = combo.model().index(0, 0)
            rect = view.visualRect(idx)
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
            ctx.app.processEvents()
            cur = combo.current_product()
            check(isinstance(cur, dict) and cur.get("name") == "珍珠米",
                  "鼠标点击下拉项后 current_product 为珍珠米")
            check("珍珠米" in combo.currentText(), "选中后产品框显示珍珠米")
            check(cur.get("standard") == "GB/T1354-2018"
                  and cur.get("quality_grade") == "一级" and cur.get("eagle_mark") is False,
                  "选中产品后标准、质量等级和鹰标均来自产品资料")
            # 右侧“可用原粮批次”双击填入当前组
            page.refresh()
            ctx.app.processEvents()
            panel = page._active_right_panel
            tables = panel.findChildren(QTableWidget) if panel is not None else []
            check(len(tables) >= 1 and tables[0].rowCount() >= 1,
                  "右侧栏显示可用原粮批次表格")
            errors.clear()
            tables[0].cellDoubleClicked.emit(0, 0)
            ctx.app.processEvents()
            check(not errors, "双击右侧原粮批次行不弹异常（无 AttributeError）")
            check(page.v1_combo.currentData() == vid
                  and isinstance(page.lot1_combo.currentData(), dict),
                  "双击右侧原粮批次后自动填入第一组品种与批次")
            page.finished_tons_edit.setValue(1.0)
            payload, _selected_product = page._build_payload()
            check(not any(k in payload for k in ("standard", "eagle_mark", "quality_grade")),
                  "生产保存 payload 不再提交标准、鹰标和质量等级")

            # ---- 产品资料更新联动生产管理/出库 ----
            products = ctx.api.get("/api/products")
            pearl = [p for p in products if p.get("name") == "珍珠米"][0]
            raw_lots = ctx.api.get("/api/raw/lots", params={"only_available": 1})
            raw_lot = raw_lots[0]
            ctx.api.post("/api/production", {
                "product_id": pearl["id"], "production_date": today,
                "finished_tons": 0.2,
                "standard": "GB/T19266-2024", "eagle_mark": True, "quality_grade": "优质一等",
                "usages": [{"raw_variety_id": raw_lot["variety_id"],
                            "raw_lot_id": raw_lot["id"], "input_qty": 0.05}],
            })
            prod_before = [p for p in ctx.api.get("/api/production")
                           if p.get("product_id") == pearl["id"]][0]
            check(prod_before.get("standard") == "GB/T1354-2018"
                  and prod_before.get("eagle_mark") == "否"
                  and prod_before.get("quality_grade") == "一级",
                  "生产接口忽略旧字段覆盖，始终按产品资料写入标准和鹰标")
            win.switch_module("settings", force=True)
            ctx.app.processEvents()
            settings_page = win.current_page()
            settings_page.update_product(pearl["id"], {
                "name": "珍珠米（新）", "spec_kg": 7.5, "standard": "GB/T19266",
                "eagle_mark": True, "quality_grade": "特等", "active": True,
            })
            ctx.app.processEvents()

            win.switch_module("production", force=True)
            ctx.app.processEvents()
            page = win.current_page()
            cur = page.product_combo.current_product()
            check(isinstance(cur, dict) and cur.get("id") == pearl["id"]
                  and cur.get("name") == "珍珠米（新）" and cur.get("spec_kg") == 7.5,
                  "产品资料更新后切回生产页，产品下拉同步为新名称/规格且保持当前选择")
            check(cur.get("standard") == "GB/T19266-2024"
                  and cur.get("quality_grade") == "优质一等" and cur.get("eagle_mark") is True,
                  "产品资料更新后生产页读到的标准和鹰标同步为新值")
            lot_row = [l for l in page.finished_lots if l.get("product_id") == pearl["id"]]
            check(bool(lot_row) and lot_row[0].get("product_name") == "珍珠米（新）"
                  and abs(float(lot_row[0].get("spec_kg") or 0) - 7.5) < 1e-9,
                  "产品资料更新后成品批次库存显示新名称/规格")
            prod_row = [p for p in page.productions if p.get("product_id") == pearl["id"]]
            check(bool(prod_row) and prod_row[0].get("product_name") == "珍珠米（新）",
                  "产品资料更新后生产明细记录同步新名称")

            win.switch_module("outbound", force=True)
            ctx.app.processEvents()
            out_page = win.current_page()
            out_lots = [l for l in out_page._lots if l.get("product_id") == pearl["id"]]
            check(bool(out_lots) and out_lots[0].get("product_name") == "珍珠米（新）"
                  and abs(float(out_lots[0].get("spec_kg") or 0) - 7.5) < 1e-9,
                  "产品资料更新后切到出库页，成品批次列表同步新名称/规格")
        finally:
            try:
                if ctx.stop_backend:
                    ctx.stop_backend()
            except Exception:
                pass
            time.sleep(0.3)
    except Exception:
        traceback.print_exc()
        _failed.append("执行异常")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print("\nPRODUCTION PRODUCT SELECT: %d passed, %d failed" % (_passed, len(_failed)))
    if _failed:
        print("FAILED CHECKS:")
        for item in _failed:
            print("  - " + item)
    return 0 if not _failed else 1


if __name__ == "__main__":
    sys.exit(main())
