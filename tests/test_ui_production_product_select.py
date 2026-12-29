# -*- coding: utf-8 -*-
"""生产管理页集成回归：同名产品合并、二级重量选择、右侧原粮批次双击填入。

离屏 PyQt5 + 隔离临时副本/临时数据库，不写正式 data。
用法：
    $env:QT_QPA_PLATFORM='offscreen'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_ui_production_product_select.py
"""
import os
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
        from PyQt5.QtWidgets import QLabel, QTableWidget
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
                {"name": "珍珠米", "spec_kg": 10, "standard": "GB/T19266",
                 "eagle_mark": True, "quality_grade": "一等"},
            ):
                ctx.api.post("/api/products", payload)
            all_products = ctx.api.get("/api/products")
            five = [p for p in all_products if p.get("name") == "五常稻花香"][0]
            pearl5 = [p for p in all_products
                      if p.get("name") == "珍珠米" and abs(float(p.get("spec_kg")) - 5) < 1e-9][0]
            pearl10 = [p for p in all_products
                       if p.get("name") == "珍珠米" and abs(float(p.get("spec_kg")) - 10) < 1e-9][0]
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
            weight_combo = page.product_weight_combo
            name_texts = [combo.itemText(i) for i in range(combo.count())]
            check("五常稻花香" in name_texts and "珍珠米" in name_texts
                  and name_texts.count("珍珠米") == 1,
                  "生产页同名产品合并为一级名称选项")
            check(combo.itemData(0) is None and combo.itemText(0) == "请选择产品",
                  "生产页产品名称默认显示占位项“请选择产品”")
            check(not weight_combo.isEnabled() and page.current_product() is None,
                  "未选产品时重量下拉禁用且不误选产品")
            check(not hasattr(page, "standard_combo") and not hasattr(page, "grade_edit")
                  and not hasattr(page, "eagle_check"),
                  "生产页已移除执行标准、质量等级和鹰标输入控件")

            # 模拟用户输入关键字筛选产品名称
            combo.setEditText("珍珠")
            ctx.app.processEvents()
            check(combo.count() == 1 and combo.itemText(0) == "珍珠米",
                  "输入关键字后产品名称下拉只保留匹配项")
            check(combo.current_product() is None,
                  "输入关键字未确认前不误选旧产品")

            # 真实鼠标点击下拉弹出项，进入第二级重量选择
            combo.showPopup()
            ctx.app.processEvents()
            view = combo.view()
            idx = combo.model().index(0, 0)
            rect = view.visualRect(idx)
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
            ctx.app.processEvents()
            check(combo.current_product().get("name") == "珍珠米" and combo.currentText() == "珍珠米",
                  "鼠标点击名称后一级下拉显示珍珠米")
            weight_texts = [weight_combo.itemText(i) for i in range(weight_combo.count())]
            check(weight_texts == ["请选择重量", "5kg", "10kg"],
                  "同名多重量产品在二级下拉显示 5kg、10kg")
            check(page.current_product() is None,
                  "多重量产品只选名称未选重量时不产生当前产品")
            try:
                page._build_payload()
                check(False, "未选择重量时保存应被拦截")
            except ApiError as exc:
                check("重量" in exc.message, "未选择重量时保存被拦截并提示重量")

            weight_combo.setCurrentIndex(weight_texts.index("5kg"))
            ctx.app.processEvents()
            cur5 = page.current_product()
            check(isinstance(cur5, dict) and cur5.get("id") == pearl5["id"]
                  and weight_combo.currentText() == "5kg",
                  "选择 5kg 后得到对应 5kg 产品")
            check(cur5.get("standard") == "GB/T1354-2018"
                  and cur5.get("quality_grade") == "一级" and cur5.get("eagle_mark") is False,
                  "选中 5kg 后标准、质量等级和鹰标来自对应产品")
            weight_combo.setCurrentIndex(weight_texts.index("10kg"))
            ctx.app.processEvents()
            cur10 = page.current_product()
            check(isinstance(cur10, dict) and cur10.get("id") == pearl10["id"]
                  and cur10.get("standard") == "GB/T19266-2024"
                  and cur10.get("quality_grade") == "优质一等" and cur10.get("eagle_mark") is True,
                  "切换 10kg 后标准、等级和鹰标按具体重量联动")
            weight_combo.setCurrentIndex(weight_texts.index("5kg"))
            ctx.app.processEvents()

            # 单一重量产品自动选中
            combo.set_product_id("五常稻花香")
            combo.selection_changed.emit(combo.current_product())
            ctx.app.processEvents()
            check(weight_combo.count() == 1 and weight_combo.currentText() == "10kg"
                  and page.current_product().get("id") == five["id"],
                  "单一重量产品选择名称后自动选中 10kg")
            raw_lots_now = ctx.api.get("/api/raw/lots", params={"only_available": 1})
            page.fill_form(five["id"], 1.0, [{
                "raw_variety_id": vid, "raw_lot_id": raw_lots_now[0]["id"], "ratio_percent": 100.0,
            }])
            ctx.app.processEvents()
            check(page.current_product().get("id") == five["id"]
                  and weight_combo.currentText() == "10kg",
                  "fill_form 按产品 ID 同步名称和重量")
            page.fill_form(pearl5["id"], 0.5, [{
                "raw_variety_id": vid, "raw_lot_id": raw_lots_now[0]["id"], "ratio_percent": 100.0,
            }])
            ctx.app.processEvents()
            check(page.current_product().get("id") == pearl5["id"]
                  and combo.currentText() == "珍珠米" and weight_combo.currentText() == "5kg",
                  "fill_form 恢复同名多重量产品时同步选中具体重量")

            # 回到珍珠米 5kg 并测试刷新保持
            page.refresh()
            ctx.app.processEvents()
            check(page.current_product().get("id") == pearl5["id"]
                  and combo.currentText() == "珍珠米" and weight_combo.currentText() == "5kg",
                  "刷新后保留已选产品名称和重量")

            # 右侧“可用原粮批次”双击填入当前组
            panel = page._active_right_panel
            tables = panel.findChildren(QTableWidget) if panel is not None else []
            check(len(tables) >= 1 and tables[0].rowCount() >= 1,
                  "右侧栏显示可用原粮批次表格")
            panel_labels = [w.text() for w in panel.findChildren(QLabel)] if panel is not None else []
            check("规格：5 kg（10 斤）" in panel_labels,
                  "右侧产品规格提示整数不带 .0")
            errors.clear()
            tables[0].cellDoubleClicked.emit(0, 0)
            ctx.app.processEvents()
            check(not errors, "双击右侧原粮批次行不弹异常（无 AttributeError）")
            check(page.v1_combo.currentData() == vid
                  and isinstance(page.lot1_combo.currentData(), dict),
                  "双击右侧原粮批次后自动填入第一组品种与批次")
            page.finished_tons_edit.setValue(1.0)
            payload, _selected_product = page._build_payload()
            check(payload.get("product_id") == pearl5["id"],
                  "生产保存 payload 使用二级选择得到的 5kg 产品 ID")
            check(not any(k in payload for k in ("standard", "eagle_mark", "quality_grade")),
                  "生产保存 payload 不再提交标准、鹰标和质量等级")

            # ---- 产品资料更新联动生产管理/出库 ----
            raw_lots = ctx.api.get("/api/raw/lots", params={"only_available": 1})
            raw_lot = raw_lots[0]
            ctx.api.post("/api/production", {
                "product_id": pearl5["id"], "production_date": today,
                "finished_tons": 0.2,
                "standard": "GB/T19266-2024", "eagle_mark": True, "quality_grade": "优质一等",
                "usages": [{"raw_variety_id": raw_lot["variety_id"],
                            "raw_lot_id": raw_lot["id"], "input_qty": 0.05}],
            })
            prod_before = [p for p in ctx.api.get("/api/production")
                           if p.get("product_id") == pearl5["id"]][0]
            check(prod_before.get("standard") == "GB/T1354-2018"
                  and prod_before.get("eagle_mark") == "否"
                  and prod_before.get("quality_grade") == "一级",
                  "生产接口忽略旧字段覆盖，始终按产品资料写入标准和鹰标")
            page._load_productions()
            ctx.app.processEvents()
            spec_index = [i for i, c in enumerate(page.production_columns)
                          if c.get("key") == "spec_kg"][0]
            prod_model = page.production_table.model()
            prod_specs = [prod_model.item(r, spec_index).text() for r in range(prod_model.rowCount())]
            check("5" in prod_specs and "5.0" not in prod_specs,
                  "电脑端生产明细规格列 5.0 显示为 5")
            win.switch_module("settings", force=True)
            ctx.app.processEvents()
            settings_page = win.current_page()
            settings_page.update_product(pearl5["id"], {
                "name": "珍珠米（新）", "spec_kg": 7.5, "standard": "GB/T19266",
                "eagle_mark": True, "quality_grade": "特等", "active": True,
            })
            ctx.app.processEvents()

            win.switch_module("production", force=True)
            ctx.app.processEvents()
            page = win.current_page()
            cur = page.current_product()
            check(isinstance(cur, dict) and cur.get("id") == pearl5["id"]
                  and cur.get("name") == "珍珠米（新）" and cur.get("spec_kg") == 7.5,
                  "产品资料更新后切回生产页，同名二级选择同步为新名称/规格且保持当前选择")
            check(page.product_combo.currentText() == "珍珠米（新）"
                  and page.product_weight_combo.currentText() == "7.5kg",
                  "产品改名后一级显示珍珠米（新），二级显示 7.5kg")
            check(cur.get("standard") == "GB/T19266-2024"
                  and cur.get("quality_grade") == "优质一等" and cur.get("eagle_mark") is True,
                  "产品资料更新后生产页读到的标准和鹰标同步为新值")
            lot_row = [l for l in page.finished_lots if l.get("product_id") == pearl5["id"]]
            check(bool(lot_row) and lot_row[0].get("product_name") == "珍珠米（新）"
                  and abs(float(lot_row[0].get("spec_kg") or 0) - 7.5) < 1e-9,
                  "产品资料更新后成品批次库存显示新名称/规格")
            prod_row = [p for p in page.productions if p.get("product_id") == pearl5["id"]]
            check(bool(prod_row) and prod_row[0].get("product_name") == "珍珠米（新）",
                  "产品资料更新后生产明细记录同步新名称")
            finished_spec_index = [i for i, c in enumerate(page.finished_columns)
                                   if c.get("key") == "spec_kg"][0]
            finished_model = page.finished_table.model()
            finished_specs = [finished_model.item(r, finished_spec_index).text()
                              for r in range(finished_model.rowCount())]
            check("7.5" in finished_specs and "7.50" not in finished_specs,
                  "电脑端成品批次库存规格列去掉无意义尾零")

            html = open(os.path.join(ROOT, "static", "production.html"), encoding="utf-8").read()
            check('id="product_name"' in html and 'id="product_weight"' in html
                  and 'id="productMobileBtn"' in html and '<select id="product_id"' not in html,
                  "网页端生产页使用两级联动下拉和手机端产品选择按钮")
            check("function productNames()" in html and "function populateWeightSelect(name, keepId)" in html
                  and "function openMobileProductPicker()" in html
                  and "function openMobileWeightPicker(name)" in html,
                  "网页端和手机端实现同名合并、二级重量选择和手机两步弹层")
            check("规格：' + formatSpec(p.spec_kg) + ' kg（' + formatSpec(p.spec_jin) + ' 斤）" in html
                  and "ZY.esc(formatSpec(r.spec_kg)) + 'kg</td>" in html,
                  "网页端和手机端产品信息提示与生产列表规格去掉 .0")
            check("'（' + p.spec_kg + 'kg / '" not in html,
                  "网页端和手机端生产页不再显示旧括号格式")

            win.switch_module("outbound", force=True)
            ctx.app.processEvents()
            out_page = win.current_page()
            out_lots = [l for l in out_page._lots if l.get("product_id") == pearl5["id"]]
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