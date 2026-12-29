# -*- coding: utf-8 -*-
"""出库销售页两级选择集成回归：产品（可搜索）→ 合格成品批次。

离屏 PyQt5 + 隔离临时副本/临时数据库，不写正式 data。
用法：
    $env:QT_QPA_PLATFORM='offscreen'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_ui_outbound_product_select.py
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


def free_port(start=8260, end=8300):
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
    work = tempfile.mkdtemp(prefix="zyerp_outbound_ui_")
    copy_project(work)
    port = free_port()
    os.chdir(work)
    sys.path.insert(0, work)
    errors = []
    try:
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QHeaderView

        import desktop.app as dapp
        from desktop.widgets import dialogs as _dlg

        _dlg.info = lambda *a, **k: None
        _dlg.warn = lambda *a, **k: None
        _dlg.error = lambda *a, **k: errors.append(a)
        _dlg.confirm = lambda *a, **k: True
        _dlg.prompt_text = lambda *a, **k: ""

        ctx = dapp.build_context([], start_server=True, port=port)
        try:
            ctx.api.login("admin", "admin123")
            products = {}
            for payload in (
                {"name": "珍珠米", "spec_kg": 5, "standard": "GB/T1354",
                 "eagle_mark": False, "quality_grade": "二等"},
                {"name": "稻花香", "spec_kg": 10, "standard": "GB/T19266",
                 "eagle_mark": True, "quality_grade": "一等"},
                {"name": "无库存产品", "spec_kg": 25, "standard": "GB/T1354",
                 "eagle_mark": False, "quality_grade": "一等"},
            ):
                ctx.api.post("/api/products", payload)
            for p in ctx.api.get("/api/products"):
                products[p["name"]] = p

            varieties = ctx.api.get("/api/raw-varieties")
            vid = varieties[0]["id"]
            today = time.strftime("%Y-%m-%d")
            ctx.api.post("/api/raw/inbound", {
                "inbound_date": today, "variety_id": vid, "farmer_name": "出库测试农户",
                "gross_weight": 20.5, "tare_weight": 0.5, "unit_price": 3000.0,
                "handler": "经手人", "buyer": "采购员",
            })
            raw_lots = ctx.api.get("/api/raw/lots", params={"only_available": 1})
            raw = raw_lots[0]

            def make_lot(product_id, tons, input_qty):
                out = ctx.api.post("/api/production", {
                    "product_id": product_id, "production_date": today,
                    "finished_tons": tons,
                    "usages": [{"raw_variety_id": raw["variety_id"],
                                "raw_lot_id": raw["id"], "input_qty": input_qty}],
                })
                lot_id = out.get("finished_lot_id")
                items = [{"line_no": i, "measured_value": "1", "conclusion": "合格"}
                         for i in range(1, 13)]
                ctx.api.post("/api/inspection-reports", {
                    "finished_lot_id": lot_id, "action": "sign", "items": items,
                })
                return lot_id

            lot_p1 = make_lot(products["珍珠米"]["id"], 2.0, 0.5)
            lot_p2a = make_lot(products["稻花香"]["id"], 1.5, 0.4)
            lot_p2b = make_lot(products["稻花香"]["id"], 1.0, 0.3)

            # 第三个产品无任何成品批次，不应出现在出库产品候选中
            win = dapp.open_main_window(ctx)
            win.show()
            ctx.app.processEvents()
            win.switch_module("outbound", force=True)
            page = win.current_page()
            page.refresh()
            ctx.app.processEvents()

            p_combo = page.detail_table.cellWidget(0, 0)
            l_combo = page.detail_table.cellWidget(0, 1)
            names = [p_combo.itemData(i).get("name") for i in range(p_combo.count())
                     if isinstance(p_combo.itemData(i), dict)]
            check(names and set(names) == {"珍珠米", "稻花香"} and "无库存产品" not in names,
                  "出库产品候选只包含有合格可出库库存的产品")
            display_texts = [p_combo.itemText(i) for i in range(p_combo.count())]
            check("珍珠米5kg" in display_texts and "稻花香10kg" in display_texts,
                  "出库产品下拉显示产品名+规格kg，无括号且整数不带 .0")
            check(p_combo.itemData(0) is None and "请选择产品" in p_combo.itemText(0),
                  "产品行默认显示占位项“请选择产品”")
            check(l_combo.count() == 1 and l_combo.currentData() is None,
                  "未选产品时成品批次保持未选择")
            check(p_combo.view().minimumWidth() >= 220
                  and page.detail_table.columnWidth(0) >= 220
                  and page.detail_table.columnWidth(1) >= 360,
                  "产品/批次列已加宽，弹出列表宽度可完整显示文字")
            header = page.detail_table.horizontalHeader()
            check(header.sectionResizeMode(0) == QHeaderView.Interactive
                  and header.sectionResizeMode(1) == QHeaderView.Interactive,
                  "产品与批次列支持拖动列宽")
            win.resize(1280, 760)
            ctx.app.processEvents()
            sb = page.detail_table.horizontalScrollBar()
            before_v = sb.value()
            check(sb.maximum() > 0, "窗口化时出库明细出现横向滚动条")
            sb.setValue(sb.maximum())
            ctx.app.processEvents()
            check(sb.value() > before_v, "横向滚动条左/右拖动可查看完整列")

            # 选择只有一个批次的产品：自动带出该批次并联动规格/标准/鹰标/报告
            idx_p1 = [i for i in range(p_combo.count())
                      if isinstance(p_combo.itemData(i), dict)
                      and p_combo.itemData(i).get("id") == products["珍珠米"]["id"]][0]
            p_combo.blockSignals(True)
            p_combo.setCurrentIndex(idx_p1)
            p_combo.blockSignals(False)
            p_combo.selection_changed.emit(p_combo.current_product())
            ctx.app.processEvents()
            check(l_combo.count() == 2 and l_combo.currentData()
                  and l_combo.currentData().get("id") == lot_p1,
                  "单一合格批次产品选择后自动带出该批次")
            check(page.detail_table.item(0, 2).text() == "10"
                  and page.detail_table.item(0, 7).text() == "GB/T1354-2018"
                  and page.detail_table.item(0, 8).text() == "否"
                  and page.detail_table.item(0, 9).text() != "",
                  "选中批次后自动带出规格/执行标准/鹰标/检验报告号")

            # 选择有多个批次的产品：批次列表只显示该产品的 2 个批次，不自动选
            idx_p2 = [i for i in range(p_combo.count())
                      if isinstance(p_combo.itemData(i), dict)
                      and p_combo.itemData(i).get("id") == products["稻花香"]["id"]][0]
            p_combo.blockSignals(True)
            p_combo.setCurrentIndex(idx_p2)
            p_combo.blockSignals(False)
            p_combo.selection_changed.emit(p_combo.current_product())
            ctx.app.processEvents()
            lot_ids = [l_combo.itemData(i).get("id") for i in range(1, l_combo.count())]
            check(l_combo.count() == 3 and set(lot_ids) == {lot_p2a, lot_p2b},
                  "多批次产品只显示该产品的合格可出库批次")
            check(l_combo.currentData() is None
                  and page.detail_table.item(0, 2).text() == "",
                  "多批次产品选择后不预先占用批次，原批次字段清空")
            l_combo.setCurrentIndex(2)
            ctx.app.processEvents()
            check(page.detail_table.item(0, 2).text() == "20"
                  and page.detail_table.item(0, 7).text() == "GB/T19266-2024"
                  and page.detail_table.item(0, 8).text() == "是",
                  "选择具体批次后规格/标准/鹰标联动正确")

            # 关键字过滤产品
            p_combo.setEditText("珍珠")
            ctx.app.processEvents()
            check(p_combo.count() == 1
                  and p_combo.itemData(0).get("name") == "珍珠米"
                  and p_combo.current_product() is None,
                  "输入关键字后只显示匹配产品，不误选旧产品")
            p_combo.setCurrentIndex(0)
            ctx.app.processEvents()
            check(p_combo.current_product()
                  and p_combo.current_product().get("id") == products["珍珠米"]["id"]
                  and l_combo.currentData()
                  and l_combo.currentData().get("id") == lot_p1,
                  "点击过滤结果后产品/批次联动到珍珠米")

            # 回到占位项应清空批次与行字段
            p_combo.setEditText("")
            ctx.app.processEvents()
            p_combo.setCurrentIndex(0)
            ctx.app.processEvents()
            check(p_combo.current_product() is None
                  and l_combo.count() == 1 and l_combo.currentData() is None
                  and page.detail_table.item(0, 2).text() == "",
                  "清空产品选择后批次与行字段清空")

            # 产品资料更新后重载：当前产品选择保留、显示新名称/规格
            ctx.api.put("/api/products/%d" % products["珍珠米"]["id"], {
                "name": "珍珠米（新）", "spec_kg": 7.5,
                "standard": "GB/T19266", "eagle_mark": True,
                "quality_grade": "特等", "active": True,
            })
            page.refresh()
            ctx.app.processEvents()
            p_combo = page.detail_table.cellWidget(0, 0)
            names2 = [p_combo.itemData(i).get("name") for i in range(p_combo.count())
                      if isinstance(p_combo.itemData(i), dict)]
            check("珍珠米（新）" in names2,
                  "产品资料更新后出库产品下拉显示新名称")
            updated_labels = [p_combo.itemText(i) for i in range(p_combo.count())
                              if isinstance(p_combo.itemData(i), dict)
                              and p_combo.itemData(i).get("name") == "珍珠米（新）"]
            check(updated_labels == ["珍珠米（新）7.5kg"],
                  "产品资料更新后出库下拉显示新名称并保留自带括号与规格 7.5kg")
            # 重新选中更新后的产品，规格应使用新规格 7.5kg -> 15 斤
            idx_new = [i for i in range(p_combo.count())
                       if isinstance(p_combo.itemData(i), dict)
                       and p_combo.itemData(i).get("name") == "珍珠米（新）"][0]
            p_combo.blockSignals(True)
            p_combo.setCurrentIndex(idx_new)
            p_combo.blockSignals(False)
            p_combo.selection_changed.emit(p_combo.current_product())
            ctx.app.processEvents()
            check(page.detail_table.item(0, 2).text() == "15"
                  and page.detail_table.item(0, 7).text() == "GB/T19266-2024",
                  "产品资料更新后新规格/标准在出库批次联动中生效")

            html = open(os.path.join(ROOT, "static", "outbound.html"), encoding="utf-8").read()
            check("function formatSpec(value)" in html and "ZY.esc(productLabel(p))" in html,
                  "网页端和手机端出库页产品下拉使用产品名+规格kg格式")
            check("formatSpec(lot.spec_kg)" in html and "formatSpec(l.spec_kg)" in html
                  and "formatSpec(it.spec_jin)" in html,
                  "网页端和手机端出库页批次提示、选批次弹窗和出库单规格去掉 .0")
            check("'（' + p.spec_kg + 'kg）" not in html,
                  "网页端和手机端出库页产品下拉不再显示外层括号")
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

    print("\nOUTBOUND PRODUCT SELECT: %d passed, %d failed" % (_passed, len(_failed)))
    if _failed:
        print("FAILED CHECKS:")
        for item in _failed:
            print("  - " + item)
    return 0 if not _failed else 1


if __name__ == "__main__":
    sys.exit(main())
