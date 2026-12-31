# -*- coding: utf-8 -*-
"""经营看板统一数据与桌面端/网页端一致性专项测试。

离屏 PyQt5 + 隔离临时副本/临时数据库，不写正式 data。
用法：
    $env:QT_QPA_PLATFORM='offscreen'
    D:\\ALL_project\\ZYERP\\.venv38\\Scripts\\python.exe tests\\test_dashboard_unified.py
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


def free_port(start=8300, end=8340):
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
    work = tempfile.mkdtemp(prefix="zyerp_dashboard_")
    copy_project(work)
    port = free_port()
    os.chdir(work)
    sys.path.insert(0, work)
    try:
        import desktop.app as dapp
        from desktop.widgets import dialogs as _dlg

        _dlg.info = lambda *a, **k: None
        _dlg.warn = lambda *a, **k: None
        _dlg.error = lambda *a, **k: None
        _dlg.confirm = lambda *a, **k: True
        _dlg.prompt_text = lambda *a, **k: ""

        ctx = dapp.build_context([], start_server=True, port=port)
        try:
            ctx.api.login("admin", "admin123")
            today = time.strftime("%Y-%m-%d")
            variety = ctx.api.get("/api/raw-varieties")[0]
            vid = variety["id"]
            ctx.api.post("/api/products", {
                "name": "看板测试米", "spec_kg": 5, "standard": "GB/T19266",
                "eagle_mark": True, "quality_grade": "优质一等",
            })
            product = [p for p in ctx.api.get("/api/products") if p["name"] == "看板测试米"][0]
            pid = product["id"]

            # 初始空看板
            empty = ctx.api.get("/api/dashboard")
            check(empty.get("kpis", {}).get("raw_stock", {}).get("tons") == 0
                  and empty.get("raw_stock_by_variety") == []
                  and empty.get("finished_stock_by_product") == []
                  and empty.get("recent_activity") == []
                  and empty.get("todos", {}).get("pending_requests") == 0,
                  "空数据库看板指标为零且列表为空")

            # 原粮入库 9.5 吨
            inbound = ctx.api.post("/api/raw/inbound", {
                "inbound_date": today, "variety_id": vid, "farmer_name": "看板测试农户",
                "gross_weight": 10.0, "tare_weight": 0.5, "unit_price": 3000.0,
                "handler": "经手人", "buyer": "采购员",
            })
            ticket_no = inbound["ticket_no"]
            raw_lot_id = inbound["raw_lot_id"]
            dash = ctx.api.get("/api/dashboard")
            for key in ("today", "month", "generated_at", "todos", "kpis",
                        "raw_stock_by_variety", "finished_stock_by_product", "recent_activity"):
                check(key in dash, "看板返回字段 %s" % key)
            raw_kpi = dash["kpis"]["raw_stock"]
            check(abs(raw_kpi["tons"] - 9.5) < 1e-6 and raw_kpi["batch_count"] == 1
                  and abs(raw_kpi["today_inbound_tons"] - 9.5) < 1e-6
                  and raw_kpi["today_inbound_count"] == 1,
                  "原粮库存指标统计正确")
            raw_rows = dash["raw_stock_by_variety"]
            raw_row = [r for r in raw_rows if r["variety_id"] == vid]
            check(len(raw_row) == 1 and abs(raw_row[0]["remaining"] - 9.5) < 1e-6
                  and raw_row[0]["batch_count"] == 1
                  and abs(raw_row[0]["today_inbound"] - 9.5) < 1e-6,
                  "原粮库存按品种汇总正确")
            check(len(dash["recent_activity"]) == 1 and dash["recent_activity"][0]["type_key"] == "inbound"
                  and dash["recent_activity"][0]["target_no"] == ticket_no
                  and "看板测试农户" in dash["recent_activity"][0]["object"]
                  and abs(dash["recent_activity"][0]["quantity"] - 9.5) < 1e-6,
                  "最近业务动态包含入库记录")

            # 合格成品生产 1.0 吨，自动签发报告
            prod_ok = ctx.api.post("/api/production", {
                "product_id": pid, "production_date": today, "finished_tons": 1.0,
                "quality_manager": "测试质检员", "usages": [
                    {"raw_variety_id": vid, "raw_lot_id": raw_lot_id, "ratio_percent": 100.0}
                ],
                "auto_inspection_report": True,
            })
            dash = ctx.api.get("/api/dashboard")
            check(abs(dash["kpis"]["today_production"]["tons"] - 1.0) < 1e-6
                  and dash["kpis"]["today_production"]["count"] == 1,
                  "今日生产指标正确")
            fin = dash["kpis"]["finished_stock"]
            check(abs(fin["tons"] - 1.0) < 1e-6 and abs(fin["available_tons"] - 1.0) < 1e-6
                  and abs(fin["pending_tons"]) < 1e-6
                  and dash["todos"]["pending_inspection"] == 0,
                  "合格成品全部计入可售库存")
            fin_rows = dash["finished_stock_by_product"]
            check(len(fin_rows) == 1 and fin_rows[0]["name"] == "看板测试米"
                  and fin_rows[0]["specs"] == "5kg"
                  and abs(fin_rows[0]["tons"] - 1.0) < 1e-6,
                  "成品库存按产品合并并显示去尾零规格")
            activity = dash["recent_activity"]
            check(len(activity) == 2 and activity[0]["type_key"] == "production"
                  and activity[0]["status"] == "合格"
                  and activity[0]["target_no"] == prod_ok["batch_no"],
                  "最近业务动态按时间倒序合并生产记录及检验状态")

            # 待检成品生产 0.5 吨，不生成报告
            ctx.api.post("/api/production", {
                "product_id": pid, "production_date": today, "batch_no": "DASH-PENDING",
                "finished_tons": 0.5, "quality_manager": "测试质检员", "usages": [
                    {"raw_variety_id": vid, "raw_lot_id": raw_lot_id, "ratio_percent": 100.0}
                ],
                "auto_inspection_report": False,
            })
            dash = ctx.api.get("/api/dashboard")
            fin = dash["kpis"]["finished_stock"]
            check(abs(fin["tons"] - 1.5) < 1e-6 and abs(fin["available_tons"] - 1.0) < 1e-6
                  and abs(fin["pending_tons"] - 0.5) < 1e-6
                  and dash["todos"]["pending_inspection"] == 1,
                  "待检成品计入待检库存并增加待检批次提示")
            check(dash["recent_activity"][0]["target_no"] == "DASH-PENDING"
                  and dash["recent_activity"][0]["status"] == "待检",
                  "最近生产动态显示待检状态")

            # 出库 0.5 吨，金额 3000 元
            lot = [fl for fl in ctx.api.get("/api/finished-lots", params={"product_id": pid})
                   if fl["batch_no"] == prod_ok["batch_no"]][0]
            order = ctx.api.post("/api/orders", {
                "sales_region": "五常", "customer_name": "看板测试客户", "order_date": today,
                "items": [{"finished_lot_id": lot["id"], "bags": 100, "unit_price": 3.0}],
            })
            dash = ctx.api.get("/api/dashboard")
            out_kpi = dash["kpis"]["today_outbound"]
            sales_kpi = dash["kpis"]["today_sales"]
            month_kpi = dash["kpis"]["month_sales"]
            check(abs(out_kpi["tons"] - 0.5) < 1e-6 and out_kpi["count"] == 1
                  and abs(sales_kpi["amount"] - 3000.0) < 1e-6 and sales_kpi["count"] == 1
                  and abs(month_kpi["amount"] - 3000.0) < 1e-6 and month_kpi["count"] == 1,
                  "今日出库、今日销售额和本月销售额统计正确")
            fin = dash["kpis"]["finished_stock"]
            check(abs(fin["tons"] - 1.0) < 1e-6 and abs(fin["available_tons"] - 0.5) < 1e-6
                  and abs(fin["pending_tons"] - 0.5) < 1e-6,
                  "出库后成品库存扣减并保留待检库存")
            activity = dash["recent_activity"]
            check(len(activity) == 4 and activity[0]["type_key"] == "outbound"
                  and activity[0]["target_no"] == order["order_no"]
                  and activity[0]["object"] == "看板测试客户"
                  and abs(activity[0]["amount"] - 3000.0) < 1e-6,
                  "最近业务动态包含出库记录")
            remaining_raw = round(sum(float(r["qty_remaining"]) for r in ctx.api.get("/api/raw/lots")), 3)
            check(abs(dash["kpis"]["raw_stock"]["tons"] - remaining_raw) < 1e-6,
                  "原粮库存与当前批次剩余合计一致")

            # 库存预警阈值
            ctx.api.put("/api/settings", {
                "stock_warn_raw_tons": "1000", "stock_warn_finished_tons": "100",
            })
            dash = ctx.api.get("/api/dashboard")
            alerts = dash["todos"]["alerts"]
            check(any("原粮库存" in a["text"] for a in alerts)
                  and any("成品库存" in a["text"] for a in alerts),
                  "库存低于阈值时返回原粮和成品预警")
            ctx.api.put("/api/settings", {"stock_warn_raw_tons": "", "stock_warn_finished_tons": ""})

            # 电脑端界面
            win = dapp.open_main_window(ctx)
            win.show()
            ctx.app.processEvents()
            win.switch_module("dashboard", force=True)
            page = win.current_page()
            page.refresh()
            ctx.app.processEvents()
            check(win.page_title_label.text() == "经营看板", "电脑端看板标题为经营看板")
            check(page.kpi_value_labels["raw_stock"].text() == "%.2f 吨" % remaining_raw,
                  "电脑端原粮库存卡片显示正确")
            check(page.kpi_value_labels["today_sales"].text() == "¥3,000.00"
                  and page.kpi_value_labels["month_sales"].text() == "¥3,000.00",
                  "电脑端同时显示今日销售额与本月销售额")
            check(page.kpi_value_labels["finished_stock"].text() == "1.00 吨"
                  and "可售 0.50 吨" in page.kpi_sub_labels["finished_stock"].text()
                  and "待检/冻结 0.50 吨" in page.kpi_sub_labels["finished_stock"].text(),
                  "电脑端成品库存拆分可售与待检冻结")
            raw_table_rows = page.raw_stock_table.rows()
            fin_table_rows = page.finished_stock_table.rows()
            check(len(raw_table_rows) == 1 and raw_table_rows[0]["remaining"] == "%.2f" % remaining_raw
                  and raw_table_rows[0]["today_inbound"] == "9.50",
                  "电脑端原粮库存表数据正确")
            check(len(fin_table_rows) == 1 and fin_table_rows[0]["specs"] == "5kg"
                  and fin_table_rows[0]["tons"] == "1.00" and fin_table_rows[0]["available_tons"] == "0.50"
                  and fin_table_rows[0]["pending_tons"] == "0.50",
                  "电脑端成品库存表数据正确")
            act_rows = page.activity_table.rows()
            check(len(act_rows) == 4 and act_rows[0]["type"] == "出库"
                  and act_rows[0]["amount"] == "3,000.00"
                  and act_rows[1]["type"] == "生产" and act_rows[1]["status"] == "待检"
                  and act_rows[-1]["type"] == "入库",
                  "电脑端最近业务动态表按时间倒序展示三类记录")
            check(page.todo_labels["pending_inspection"].text() == "待检/待签发批次：1 批",
                  "电脑端待办提醒显示待检批次数量")
            check(not hasattr(page, "start_edit") and not hasattr(page, "variety_table")
                  and not hasattr(page, "regenerate_raw_ledger_to")
                  and hasattr(page, "requests_table"),
                  "电脑端已移除旧日期区间看板控件并保留管理申请")

            with open(os.path.join(work, "static", "dashboard.html"), "r", encoding="utf-8") as fh:
                html = fh.read()
            check("待办提醒" in html and "最近业务动态" in html and "finishedBody" in html
                  and "stMonthSales" in html and "requestsCard" in html,
                  "网页端看板包含统一模块与管理申请")
            check("快捷入口" not in html and "今日原粮入库" not in html
                  and "recent_orders" not in html and "recent_production" not in html
                  and "quickLinks" not in html,
                  "网页端已移除旧看板无效代码")
            win.close()
        finally:
            try:
                if getattr(ctx, "stop_backend", None):
                    ctx.stop_backend()
            except Exception:
                pass
    except Exception:
        traceback.print_exc()
        _failed.append("异常")
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print("\nDASHBOARD UNIFIED: %d passed, %d failed" % (_passed, len(_failed)))
    if _failed:
        for item in _failed:
            print("  - " + item)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())