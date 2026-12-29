# -*- coding: utf-8 -*-
"""ZYERP v2 PyQt5 桌面端冒烟测试（离屏运行，自建临时副本与临时端口，不碰正式库）。

流程：复制代码到临时目录 -> 进程内拉起后台服务 -> 断言未调用 webbrowser、未 import run_server
-> 登录 -> 主窗口 8 模块切换 -> 入库（含皮重重复 409 确认）-> 生产 -> 待检出库被拦截
-> 出厂检验报告签发 -> 出库成功 -> 报告锁定与复检快照 -> 追溯 -> 报表导出 -> 打印 HTML -> 系统管理。

用法：
    .venv38\\Scripts\\python.exe tests\\test_desktop_smoke.py
"""
import glob
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import zipfile
from datetime import date, timedelta

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt5.QtCore import QDate, Qt
from PyQt5 import sip
from PyQt5.QtWidgets import QApplication, QGroupBox, QPushButton, QScrollArea

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = date.today().strftime("%Y-%m-%d")
START_DATE = (date.today() - timedelta(days=7)).strftime("%Y-%m-%d")
PY_FILES = ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py", "inspection_api.py", "excel_export.py", "security.py", "run_server.py", "print_screenshot.py"]
DIRS = ["static", "desktop", "templates", "api", "services"]

_passed = [0]


def check(cond, label):
    if not cond:
        raise AssertionError("FAILED: " + label)
    _passed[0] += 1
    print("  [OK] " + label)


def copy_project(work):
    for name in PY_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(work, name))
    for name in DIRS:
        shutil.copytree(os.path.join(ROOT, name), os.path.join(work, name),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("data", "backups", "out"):
        os.makedirs(os.path.join(work, name), exist_ok=True)


def free_port(start=8145, end=8170):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def sheets_of(path):
    with zipfile.ZipFile(path) as zf:
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
    import re
    return re.findall(r'<sheet name="([^"]+)"', wb_xml)


def read_source(rel):
    """读取项目源码文本（用于源码级断言）。"""
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def strip_module_docstring(text):
    """去掉模块顶部三引号文档字符串（含前置 coding 声明行），便于检查代码正文是否残留旧字样。"""
    lines = text.splitlines()
    while lines and (lines[0].startswith("# -*-") or lines[0].startswith("#!")):
        lines = lines[1:]
    body = "\n".join(lines)
    m = re.match(r'\s*"""[\s\S]*?"""\n?', body)
    if m:
        body = body[m.end():]
    return body


def main():
    work = tempfile.mkdtemp(prefix="zyerp_desktop_smoke_")
    copy_project(work)
    port = free_port()
    sys.path.insert(0, work)
    os.chdir(work)
    import version as app_version
    from desktop.widgets.right_panel import RightPanel
    out_dir = os.path.join(work, "out")

    import webbrowser
    browser_calls = []

    def _blocked(*args, **kwargs):
        browser_calls.append(args)
        raise AssertionError("桌面端不允许调用浏览器: %r" % (args,))

    webbrowser.open = _blocked
    webbrowser.open_new = _blocked
    webbrowser.open_new_tab = _blocked

    import desktop.app as dapp
    from desktop.api_client import ApiError
    from desktop import printing
    from desktop.widgets import dialogs as _dlg
    # 离屏冒烟不允许模态弹窗阻塞：把交互对话框替换为无阻塞桩
    _dlg.info = lambda *a, **k: None
    _dlg.warn = lambda *a, **k: None
    _dlg.error = lambda *a, **k: None
    _dlg.confirm = lambda *a, **k: True
    _dlg.prompt_text = lambda *a, **k: ""

    def capture_web_print(fn):
        captured = []
        original = printing.open_html_preview

        def _fake(html, title="打印预览"):
            captured.append((title, html))
            return ""

        printing.open_html_preview = _fake
        try:
            fn()
        finally:
            printing.open_html_preview = original
        return captured

    ctx = dapp.build_context([], start_server=True, port=port)
    try:
        check(ctx.server_owned is True, "桌面进程内自行拉起本地服务（端口 %d）" % port)
        health = ctx.api.get("/api/health")
        check(health.get("ok") is True and health.get("app") == "zyerp", "/api/health 返回 zyerp 2.x 健康信息")
        check(health.get("version") == app_version.APP_VERSION, "/api/health 返回 version " + app_version.APP_VERSION)
        check("run_server" not in sys.modules, "桌面端未 import run_server")

        user = ctx.api.login("admin", "admin123")
        check(user.get("role") == "管理员", "ApiClient 登录管理员成功")
        from desktop.login_dialog import LoginDialog
        login_dialog = LoginDialog(ctx.api)
        check(login_dialog.version_label.text() == "版本号：" + app_version.APP_VERSION, "桌面登录窗口显示版本号 " + app_version.APP_VERSION)
        login_dialog.deleteLater()

        win = dapp.open_main_window(ctx)
        win.show()
        ctx.app.processEvents()
        check(len(win.MODULES) == 8, "主窗口 8 个模块导航齐全")

        expected = {
            "dashboard": "HomePage", "inbound": "InboundPage", "production": "ProductionPage",
            "outbound": "OutboundPage", "inspection": "InspectionPage", "inventory": "InventoryPage",
            "reports": "ReportsPage", "settings": "SettingsPage",
        }
        pages = {}
        for key, label in win.MODULES:
            ok = win.switch_module(key, force=True)
            ctx.app.processEvents()
            page = win.current_page()
            check(bool(ok) and type(page).__name__ == expected[key], "切换到模块 %s -> %s" % (label, expected[key]))
            page.refresh()
            ctx.app.processEvents()
            if key == "dashboard":
                check(page.start_edit.date() == QDate(2025, 1, 1), "工作台起始日期默认 2025-01-01（未改动前）")
                check(page.end_edit.date() == QDate.currentDate(), "工作台截止日期默认今天")
            pages[key] = page

        # ---------------- 首页看板区间 ----------------
        home = pages["dashboard"]
        home.start_edit.setDate(QDate.fromString(START_DATE, "yyyy-MM-dd"))
        home.end_edit.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        home.refresh()
        stats = home.stats
        check(stats.get("start_date") == START_DATE and stats.get("end_date") == TODAY, "首页看板按日期区间请求")
        check("range_inbound_tons" in stats and "range_avg_tons" in stats, "看板返回区间统计字段")
        check(isinstance(stats.get("raw_by_variety"), list) and isinstance(stats.get("alerts"), list), "看板返回分品种统计与预警列表")

        # ---------------- 系统管理：新增产品 ----------------
        st = pages["settings"]
        res = st.add_product({"name": "五常稻花香2号", "spec_kg": 10, "standard": "GB/T19266",
                              "eagle_mark": True, "quality_grade": "一等"})
        check(res.get("ok") is True, "设置页新增产品成功")
        products = ctx.api.get("/api/products")
        prod = [p for p in products if p["name"] == "五常稻花香2号"][0]
        check(
            prod["standard"] == "GB/T19266-2024" and prod["quality_grade"] == "优质一等",
            "设置页新增产品统一为完整执行标准和标准关联质量等级",
        )
        pid = prod["id"]
        varieties = ctx.api.get("/api/raw-varieties")
        vid = varieties[0]["id"]
        orig_rate = float(varieties[0]["yield_rate"])

        # ---------------- 原粮入库 ----------------
        inb = pages["inbound"]
        win.switch_module("inbound", force=True)
        inb.fill_form(vid, "张农户", 10.0, 0.02, 5200.0, id_card="230184199001011234",
                      phone="13800000001", address="五常市", handler="李顺志", buyer="李明",
                      inbound_date=TODAY)
        t1 = inb.submit()
        check(str(t1.get("ticket_no", "")).startswith("JJ" + TODAY.replace("-", "")), "入库页提交检斤单成功 %s" % t1.get("ticket_no"))
        inb.fill_form(vid, "李农户", 5.0, 0.02, 5200.0, inbound_date=TODAY)
        dup = inb.submit()
        check(dup.get("duplicate") is True and "皮重" in str(dup.get("detail", "")), "入库页皮重重复返回提醒（不落库）")
        t2 = inb.submit(confirm_duplicate=True)
        check(bool(t2.get("ticket_no")) and t2.get("duplicate_tare") is True, "确认重复皮重后入库成功")
        raw_lot_id = t2.get("raw_lot_id") or t1.get("raw_lot_id")
        inb.refresh()
        check(
            [name for name, _ in inb.bottom_tabs()] == ["入库明细", "原粮批次库存", "原粮报废记录"],
            "入库页底部包含明细、批次库存、报废记录三个标签",
        )
        win.resize(1280, 760)
        ctx.app.processEvents()
        ctx.app.processEvents()
        check(inb.filter_box.height() <= 44, "入库明细筛选栏压缩为紧凑单行")
        check(inb.detail_table.viewport().height() >= 120,
              "1280x760 下入库明细表可显示多行数据而不是只剩表头")
        win.resize(1440, 900)
        ctx.app.processEvents()
        ctx.app.processEvents()
        ticket_print_id = t2.get("ticket_id")
        html = ctx.api.get_html("/print/inbound/%d" % ticket_print_id)
        check("检斤单" in html and "李农户" in html and "data:image/png;base64," in html and "地址：" not in html,
              "网页端检斤单打印 HTML 含内嵌印章、不含地址")
        captured_inb = capture_web_print(
            lambda: inb._on_detail_action({"id": ticket_print_id, "voided": 0}, "print_action")
        )
        check(len(captured_inb) == 1 and captured_inb[0][1] == html,
              "电脑端入库打印操作直接使用网页端打印页 HTML")
        pix = printing.render_html_pixmap(html)
        check(not pix.isNull(), "检斤单 HTML 可在 Qt 中渲染为打印图像")
        check(
            inb.detail_columns[0]["key"] == "print_action"
            and inb.detail_columns[1]["key"] == "screenshot_action",
            "入库明细操作列在打印右侧增加截图",
        )
        if printing.find_edge():
            inb._on_detail_action({"id": ticket_print_id, "voided": 0}, "screenshot_action")
            ctx.app.processEvents()
            shot = QApplication.clipboard().image()
            check(
                not shot.isNull() and shot.width() >= 1000 and shot.height() >= 600,
                "点击截图把检斤单打印预览图片复制到电脑剪贴板",
            )

        # ---------------- 检斤单计算器 ----------------
        check(inb.calc_fields_text() == ("", "", "", ""), "计算器初始四个字段为空")
        inb.calc_total_edit.setText("5200")
        inb.calc_jin_price_edit.setText("1.3")
        check(inb.calc_fields_text() == ("5200", "1.3", "2600", "2"), "计算器 5200 元 / 1.3 元每斤 -> 2600 元每吨 / 2 吨")
        inb.calc_total_edit.setText("1")
        check(inb.calc_fields_text() == ("1", "1.3", "2600", "0"), "计算器 1 元 / 2600 元每吨 -> 数量 0（去尾零）")
        inb.calc_total_edit.setText("")
        check(inb.calc_fields_text()[3] == "", "清空总价款后数量为空")
        inb.calc_total_edit.setText("5200")
        check(inb.calc_fields_text()[3] == "2", "重新填入总价款后数量回到 2")
        inb.calc_jin_price_edit.setText("")
        check(inb.calc_fields_text()[2] == "" and inb.calc_fields_text()[3] == "", "清空斤价后元每吨与数量均为空")
        inb.calc_jin_price_edit.setText("0")
        check(inb.calc_fields_text()[2] == "0" and inb.calc_fields_text()[3] == "", "斤价 0 -> 元每吨 0、数量为空")
        inb.calc_jin_price_edit.setText("1.35025")
        inb.calc_total_edit.setText("5401")
        check(inb.calc_fields_text() == ("5401", "1.35025", "2700.5", "2"), "计算器 5401 元 / 1.35025 元每斤 -> 2700.5 元每吨 / 2 吨")
        # 原有单价 <-> 斤价双向换算未被破坏
        inb.price_edit.setValue(5200.0)
        check(abs(inb.jin_price_edit.value() - 2.6) < 1e-6, "单价 5200 元每吨 -> 斤价 2.6 元每斤")
        inb.jin_price_edit.setValue(1.3)
        check(abs(inb.price_edit.value() - 2600.0) < 0.01, "斤价 1.3 元每斤 -> 单价 2600 元每吨")
        # 只读属性
        check(inb.calc_total_edit.isReadOnly() is False, "总价款输入框可编辑")
        check(inb.calc_ton_price_edit.isReadOnly() is True, "元每吨输入框只读")
        check(inb.calc_qty_edit.isReadOnly() is False, "数量输入框可编辑")
        inb.clear_button.click()
        check(inb.calc_fields_text() == ("", "", "", ""), "点击清空按钮后计算器四字段为空")

        # ---------------- 原粮入库布局与闪退兜底 ----------------
        win.resize(1280, 760)
        ctx.app.processEvents()
        ctx.app.processEvents()
        inb_scroll = inb.findChild(QScrollArea)
        check(inb_scroll is not None, "原粮入库页使用滚动区域承载表单")
        check(inb.form_box.height() >= 450, "1280x760 下原粮入库表单保持完整高度（不压缩重叠）")
        check(inb.gross_edit.height() >= 30 and inb.farmer_edit.height() >= 30,
              "1280x760 下原粮入库输入框保持正常高度")
        check(inb_scroll.verticalScrollBar().maximum() > 0, "1280x760 下原粮入库页可纵向滚动查看计算器")
        check(inb_scroll.widget().width() <= inb_scroll.viewport().width(),
              "1280x760 下原粮入库页无横向裁切 %s/%s cols=%s page=%s cmin=%s form=%s/%s" % (
                  inb_scroll.widget().width(), inb_scroll.viewport().width(),
                  inb._form_columns, inb.width(),
                  inb_scroll.widget().minimumSizeHint().width(),
                  inb.form_box.width(), inb.form_box.minimumSizeHint().width()))
        win.resize(1440, 900)
        ctx.app.processEvents()
        ctx.app.processEvents()
        check(inb._form_columns == 3 and inb.form_box.height() >= 450 and
              inb.form_box.height() >= inb.form_box.minimumSizeHint().height() - 2,
              "1440x900 下原粮入库切到 3 列布局且表单完整不被压缩")

        os.environ["ZYERP_NO_ERROR_DIALOG"] = "1"
        def _boom_slot():
            raise RuntimeError("smoke slot exception caught")
        boom_btn = QPushButton("boom", win)
        boom_btn.clicked.connect(_boom_slot)
        boom_btn.click()
        ctx.app.processEvents()
        err_log = os.path.join(work, "data", "desktop_error.log")
        err_text = open(err_log, encoding="utf-8").read() if os.path.exists(err_log) else ""
        check("smoke slot exception caught" in err_text, "未捕获槽函数异常被 excepthook 拦截并记录日志，窗口不闪退")
        boom_btn.deleteLater()
        ctx.app.processEvents()

        # ---------------- 右侧栏生命周期回归：五页面两轮往返切换 ----------------
        def _read_err_log():
            return open(err_log, encoding="utf-8").read() if os.path.exists(err_log) else ""

        log_baseline = _read_err_log()
        FORBIDDEN = ("wrapped C/C++", "QVBoxLayout", "RuntimeError")

        def _check_panel_live(label):
            ctx.app.processEvents()
            check(win.panel_body_layout.count() == 1, "%s：右侧栏布局仅挂载 1 个面板" % label)
            check(win.panel_container.isVisible(), "%s：右侧栏容器可见" % label)
            panel = win.panel_body_layout.itemAt(0).widget()
            check(isinstance(panel, RightPanel), "%s：右侧栏挂载的是 RightPanel 实例" % label)
            tail = _read_err_log()[len(log_baseline):]
            check(not any(tok in tail for tok in FORBIDDEN),
                  "%s：错误日志相对基线无 C++ 控件 / 布局 / RuntimeError 新增" % label)

        panel_pages = ["inbound", "production", "inventory", "inspection", "outbound"]
        for round_no, order in enumerate((panel_pages, list(reversed(panel_pages))), start=1):
            for key in order:
                ok = win.switch_module(key, force=True)
                check(bool(ok), "第 %d 轮切换到模块 %s" % (round_no, key))
                _check_panel_live("第 %d 轮 %s" % (round_no, key))

        # 切回各业务页后调用刷新 / 联动回调，确认右侧栏可正常重建刷新，不报 deleted 错误
        win.switch_module("inbound", force=True)
        ctx.app.processEvents()
        inb.refresh()
        inb._on_variety_changed()
        _check_panel_live("回 inbound 刷新后")
        win.switch_module("production", force=True)
        ctx.app.processEvents()
        pages["production"].refresh()
        _check_panel_live("回 production 刷新后")
        win.switch_module("inventory", force=True)
        ctx.app.processEvents()
        pages["inventory"].refresh()
        _check_panel_live("回 inventory 刷新后")
        win.switch_module("outbound", force=True)
        ctx.app.processEvents()
        pages["outbound"].refresh()
        _check_panel_live("回 outbound 刷新后")

        # ---------------- 看板：两张入库单后的区间统计 ----------------
        win.switch_module("dashboard", force=True)
        home.refresh()
        check(win.current_key == "dashboard", "管理员进入后当前模块为工作台")
        check(win.page_title_label.text() == "五常市志盈米业 · 入库统计看板", "工作台页面标题正确")
        subtitle = win.page_subtitle_label.text()
        check(subtitle.startswith("数据来源：入库明细（净重 H 列）｜当前用户：") and "管理员" in subtitle
              and ("统计日期：" + QDate.currentDate().toString("yyyy-MM-dd")) in subtitle,
              "工作台副标题含数据来源、当前用户管理员与统计日期")
        home.start_edit.setDate(QDate.fromString(START_DATE, "yyyy-MM-dd"))
        home.end_edit.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        home.refresh()
        stats = home.stats
        check(stats.get("start_date") == START_DATE and stats.get("end_date") == TODAY,
              "看板区间设为 %s 至 %s" % (START_DATE, TODAY))
        check(stats.get("range_days") == 8, "看板区间天数为 8")
        ml = home.metric_labels
        check(ml["total_tons"].text() == "14.96", "看板总计入库重量 14.96 吨")
        check(ml["total_count"].text() == "2", "看板总计入库笔数 2")
        check(ml["today_tons"].text() == "14.96", "看板今日入库重量 14.96 吨")
        check(ml["today_count"].text() == "2", "看板今日入库笔数 2")
        check(ml["range_tons"].text() == "14.96", "看板区间入库重量 14.96 吨")
        check(ml["range_count"].text() == "2", "看板区间入库笔数 2")
        check(ml["range_avg"].text() == "1.87", "看板区间日均 14.960/8 = 1.87 吨")
        home.start_edit.setDate(QDate.fromString(START_DATE, "yyyy-MM-dd").addDays(1))
        ctx.app.processEvents()
        check(home.stats.get("range_days") == 7, "起始日期后移一天后区间天数为 7")
        check(ml["range_avg"].text() == "2.14", "区间日均 14.960/7 = 2.14 吨")
        home.start_edit.setDate(QDate.fromString(START_DATE, "yyyy-MM-dd"))
        ctx.app.processEvents()

        # 分品种表
        variety_titles = [home.variety_table._model.horizontalHeaderItem(i).text() for i in range(7)]
        check(variety_titles == ["品种", "今日入库（吨）", "区间入库（吨）", "累计入库（吨）", "累计笔数", "占比", "库内剩余（吨）"],
              "分品种表 7 列表头正确")
        vrows = home.variety_table.rows()
        check(len(vrows) == len(ctx.api.get("/api/raw-varieties")) + 1, "分品种表行数 = 品种数 + 1（合计行）")
        total_row = vrows[-1]
        check(total_row["name"] == "合计", "分品种表最后一行为合计")
        check(total_row["today_tons"] == "14.96" and total_row["range_tons"] == "14.96" and total_row["total_tons"] == "14.96",
              "合计行今日/区间/累计吨数均为 14.96")
        check(total_row["total_count"] == "2" and total_row["ratio"] == "100.00%" and total_row["remaining"] == "14.96",
              "合计行笔数 2、占比 100.00%、剩余 14.96")
        filled = [r for r in vrows[:-1] if r["total_tons"] != "0.00"]
        empty = [r for r in vrows[:-1] if r["total_tons"] == "0.00"]
        check(len(filled) == 1 and filled[0]["ratio"] == "100.00%", "有入库的品种占比 100.00%")
        check(all(r["ratio"] == "0.00%" for r in empty), "其余品种占比 0.00%")

        # 看板不含快捷入口 / 任务卡片 / 最近单据
        check(not hasattr(home, "orders_table") and not hasattr(home, "production_table") and not hasattr(home, "tickets_table"),
              "看板无最近单据/角色任务表")
        group_titles = [w.title() for w in home.findChildren(QGroupBox)]
        check(set(group_titles) == {"日期筛选", "分品种入库重量", "管理申请"}, "看板分组框标题集合正确：%s" % group_titles)
        check(hasattr(home, "requests_table") and hasattr(home, "approve_request_button")
              and hasattr(home, "reject_request_button"), "看板含管理申请表格与审批按钮")
        btn_texts = [w.text() for w in home.findChildren(QPushButton)]
        check(btn_texts == ["同意并执行报废", "驳回申请", "刷新申请",
                            "按入库明细重新生成《原粮记录》", "打开所在文件夹", "用 Excel 打开"],
              "看板按钮文本列表正确：%s" % btn_texts)
        home_code = strip_module_docstring(read_source("desktop/pages/home_page.py"))
        check("快捷入口" not in home_code, "看板源码正文不残留快捷入口字样")

        # 重新生成原粮记录
        ledger_path = os.path.join(out_dir, "原粮记录.xlsm")
        home.regenerate_raw_ledger_to(ledger_path)
        check(os.path.getsize(ledger_path) > 5000 and sheets_of(ledger_path) == ["原粮记录"], "按入库明细重新生成原粮记录 xlsm（仅原粮记录表）")

        # ---------------- 生产管理 ----------------
        prod_page = pages["production"]
        win.switch_module("production", force=True)
        prod_page.refresh()
        prod_page.use_second_check.setChecked(True)
        check(abs(prod_page.input1_edit.value() - 70) < 1e-6 and abs(prod_page.input2_edit.value() - 30) < 1e-6,
              "生产页启用第二组时默认投放比例 70% 与 30%")
        check(prod_page.input2_edit.isReadOnly() and not hasattr(prod_page, "lot1_pick")
              and not hasattr(prod_page, "lot2_pick"), "生产页第二组比例只读且已移除选择批次按钮")
        prod_page.input1_edit.setValue(80)
        check(abs(prod_page.input2_edit.value() - 20) < 1e-6 and "100%" in prod_page.ratio_sum_label.text(),
              "生产页修改第一组比例后第二组自动补足到 100%")
        prod_page.use_second_check.setChecked(False)
        prod_page.fill_form(pid, 2.0, [{"raw_variety_id": vid, "raw_lot_id": raw_lot_id, "ratio_percent": 100.0}],
                            production_date=TODAY, quality_manager="许国庆")
        check(abs(prod_page.input1_edit.value() - 100) < 1e-6 and "3.64" in prod_page.used1_label.text(),
              "生产页单品种投放比例固定 100% 并自动计算扣减原粮")
        p1 = prod_page.submit()
        check(p1.get("batch_no") == TODAY + "-1" and p1.get("inspection_status") == "待检", "生产页默认不勾选报告时保存生成待检成品批次")
        flots = ctx.api.get("/api/finished-lots", params={"only_available": 1})
        lot = [f for f in flots if f["batch_no"] == TODAY + "-1"][0]
        lot_id = lot["id"]
        prod_page.refresh()
        check(len(prod_page.bottom_tabs()) == 2, "生产页底部两个明细标签")
        prod_row = next(
            (i for i, r in enumerate(prod_page.productions)
             if r.get("id") == p1.get("production_id")), 0
        )
        if prod_page.productions:
            prod_page.production_table.selectRow(prod_row)
        ctx.app.processEvents()
        prod_print_html = ctx.api.get_html("/print/production/%d" % p1["production_id"])
        check(
            "生产记录单" in prod_print_html and p1["batch_no"] in prod_print_html
            and "五常稻花香2号" in prod_print_html and "原粮领用" in prod_print_html
            and "扣减原粮" in prod_print_html and "window.print" in prod_print_html,
            "网页端生产记录打印页含批次、产品与原粮领用",
        )
        captured_prod = capture_web_print(lambda: prod_page.on_print_preview())
        check(
            len(captured_prod) == 1 and captured_prod[0][1] == prod_print_html,
            "电脑端生产记录打印预览直接使用网页端打印页 HTML",
        )
        check("/print/production/" in read_source("static/production.html"),
              "网页端生产记录列表提供打印入口")

        # ---------------- 出库销售：待检拦截 ----------------
        out = pages["outbound"]
        win.switch_module("outbound", force=True)
        out.refresh()
        out.fill_order("黑龙江省哈尔滨市", "测试购货企业",
                       [{"finished_lot_id": lot_id, "bags": 100, "unit_price": 12.5, "remark": "第一行"}],
                       contact="王五", phone="13900000002", order_date=TODAY, handler="李顺志", keeper="李顺志")
        blocked = ""
        try:
            out.submit()
        except ApiError as exc:
            blocked = exc.message
        check("待检" in blocked or "至少添加一行" in blocked,
              "待检批次未进入出库候选，出库页无法提交：%s" % blocked)
        try:
            ctx.api.post("/api/orders", {
                "sales_region": "黑龙江省哈尔滨市", "customer_name": "绕过界面测试", "order_date": TODAY,
                "items": [{"finished_lot_id": lot_id, "bags": 1, "unit_price": 10}]})
            server_blocked = False
        except ApiError as exc:
            server_blocked = "待检" in exc.message
        check(server_blocked, "服务端直接下单同样被拦截（双重校验）")
        product_combo = out.detail_table.cellWidget(0, 0)
        check(out._current_lot(0) is None
              and product_combo is not None
              and product_combo.current_product() is None,
              "出库页产品/批次候选中不放出待检批次")

        # ---------------- 出厂检验中心：出厂检验报告 ----------------
        insp = pages["inspection"]
        win.switch_module("inspection", force=True)
        tpl = insp.select_lot(lot_id)
        check(bool(tpl) and len(tpl.get("items") or []) == 12, "选择成品批次后带出 12 项出厂检验项目")
        check((tpl.get("report") or {}).get("approver") == "许国庆" and (tpl.get("report") or {}).get("inspector") == "李顺志",
              "报告默认批准人许国庆、检验员李顺志")
        tpl_report_smoke = tpl.get("report") or {}
        check(
            tpl_report_smoke.get("standard") == "GB/T19266-2024"
            and tpl_report_smoke.get("quality_grade") == "优质一等"
            and tpl_report_smoke.get("sampling_qty") == "2kg"
            and "inspection_basis" not in tpl_report_smoke,
            "执行标准 GB/T19266 对应完整标准、优质一等和固定抽样数量 2kg",
        )
        insp.fill_report_items("10.0", "合格")
        rep = insp.submit_report("sign")
        rep_obj = rep.get("report") if isinstance(rep, dict) and rep.get("report") else rep
        report_id = rep_obj["id"]
        check(rep_obj["report_status"] == "已签发" and rep_obj["result"] == "合格", "出厂检验报告签发成功并判定合格 %s" % rep_obj["report_no"])
        check(
            rep_obj.get("standard") == "GB/T19266-2024"
            and rep_obj.get("quality_grade") == "优质一等"
            and rep_obj.get("sampling_qty") == "2kg"
            and "inspection_basis" not in rep_obj,
            "签发出厂检验报告保留完整执行标准、优质一等和固定抽样数量 2kg",
        )
        flots = ctx.api.get("/api/finished-lots", params={"only_available": 1})
        lot = [f for f in flots if f["id"] == lot_id][0]
        check(lot["inspection_status"] == "合格" and lot["latest_report_id"] == report_id, "成品批次状态联动为合格且指向最新报告")
        rhtml = ctx.api.get_html("/print/inspection/%d" % report_id)
        check("出厂检验报告" in rhtml and "直链淀粉" in rhtml and rep_obj["report_no"] in rhtml and "10kg" in rhtml, "出厂检验报告网页打印 HTML 含抬头、12 项、规格与报告编号")
        check(
            "GB/T19266-2024" in rhtml and "优质一等" in rhtml and "2kg" in rhtml and "检验依据" not in rhtml,
            "出厂检验报告网页打印 HTML 使用完整执行标准、优质一等与固定抽样数量且无检验依据",
        )
        check("负责人（批准人）" in rhtml and "签发日期：" in rhtml, "出厂检验报告网页打印 HTML 保留负责人与签发日期落款行")
        pix2 = printing.render_html_pixmap(rhtml)
        check(not pix2.isNull(), "出厂检验报告 HTML 可在 Qt 中渲染为打印图像")
        check(not hasattr(insp, "inspection_preview") and not hasattr(insp, "build_report_print_html")
              and not hasattr(insp, "build_inspection_print_html"),
              "出厂检验页已移除本地打印模板与内嵌预览控件")
        check(bool(insp._records), "出厂检验页已加载进货查验记录")
        if insp._records:
            record_row = insp.records_table.selected_row() or insp._records[0]
            record_html = ctx.api.get_html("/print/inspection-record/%d" % record_row["id"])
            captured_record = capture_web_print(lambda: insp._preview_record())
            check(
                len(captured_record) == 1 and captured_record[0][1] == record_html
                and "进货查验记录" in captured_record[0][1],
                "电脑端进货查验记录打印预览直接使用网页端打印页 HTML",
            )

        # 报告列表支持勾选、单击选中和批量导出
        insp._refresh_reports()
        ctx.app.processEvents()
        check(insp.reports_table.checkable is True, "电脑端报告列表启用勾选列")
        check("选择" in [c.get("title") for c in insp.reports_table._columns],
              "电脑端报告列表包含独立选择列")
        row0 = insp.reports_table._model.item(0, 0)
        if row0 is not None:
            row0.setCheckState(Qt.Checked)
            ctx.app.processEvents()
            check(len(insp.reports_table.checked_rows()) == 1
                  and "已选 1" in insp.report_list_label.text(),
                  "勾选报告后显示已选数量")
            row0.setCheckState(Qt.Unchecked)
        idx = insp.reports_table._model.index(0, 1)
        insp._on_report_row_clicked(idx)
        ctx.app.processEvents()
        check(bool(insp._current_report and (insp._current_report.get("report") or {}).get("id")),
              "单击报告列表行即可加载为当前报告")
        current_report_id = (insp._current_report.get("report") or {}).get("id")
        if current_report_id:
            current_report_html = ctx.api.get_html("/print/inspection/%d" % current_report_id)
            captured_report = capture_web_print(lambda: insp.on_print_preview())
            check(
                len(captured_report) == 1 and captured_report[0][1] == current_report_html,
                "电脑端出厂检验报告打印预览直接使用网页端打印页 HTML",
            )
        check(hasattr(insp, "btn_export_checked_reports") and hasattr(insp, "btn_export_all_reports"),
              "电脑端报告列表提供导出勾选和导出全部入口")
        check(dict(win.MODULES).get("inspection") == "出厂检验中心",
              "导航模块名称更新为出厂检验中心")
        check(insp.tabs.count() == 2 and insp.tabs.tabText(0) == "进货查验记录"
              and insp.tabs.tabText(1) == "出厂检验报告",
              "出厂检验中心只保留进货查验记录和出厂检验报告两个页签")
        check(not hasattr(insp, "export_center_panel"), "出厂检验中心不再保留导出中心面板")
        rp_entry = pages["reports"]
        expected_exports = {
            "inspection_reports", "inspection", "raw_grain_inspection",
            "raw_ledger", "inbound", "regulatory", "production",
            "retention_ledger", "sales", "full_data", "trace",
            "order_single", "combined", "workbook",
        }
        check(expected_exports.issubset(set(rp_entry.btn_map.keys())),
              "报表导出页聚合原导出中心全部入口并新增产品留样台账")
        check(rp_entry.btn_report_margins.text() == "页边距设置",
              "报表导出页包含页边距设置入口")
        check(rp_entry.orders_table.checkable is True,
              "报表导出页保留出库单勾选能力")

        # ---------------- 检验页右侧栏独立性回归：切走再切回 ----------------
        insp_internal = insp.upstream_panel
        ext_panel = insp._active_right_panel
        check(ext_panel is not None and ext_panel is not insp_internal,
              "检验页主窗口右侧栏与页面内部 upstream_panel 是两个独立对象")
        check(not sip.isdeleted(insp_internal), "切走前内部 upstream_panel 存活")
        win.switch_module("inventory", force=True)
        ctx.app.processEvents()
        win.switch_module("inspection", force=True)
        ctx.app.processEvents()
        check(not sip.isdeleted(insp_internal), "切走再切回后内部 upstream_panel 仍然存活")
        ext_after = insp._active_right_panel
        check(ext_after is not None and not sip.isdeleted(ext_after), "切回后主窗口右侧栏面板存活")
        check(ext_after is not insp_internal, "切回后主窗口右侧栏面板仍与内部面板独立")
        check(win.panel_body_layout.itemAt(0).widget() is ext_after, "主窗口右侧栏布局中挂载的是当前外部面板")
        insp._set_upstream_message("回归测试：报告已签发，内部与外部面板同步")
        ctx.app.processEvents()
        win.switch_module("outbound", force=True)
        ctx.app.processEvents()
        win.switch_module("inspection", force=True)
        ctx.app.processEvents()
        check(not sip.isdeleted(insp_internal), "再次切换后内部 upstream_panel 仍存活")
        ext_latest = insp._active_right_panel
        check(ext_latest is not None and not sip.isdeleted(ext_latest), "再次切换后主窗口外部面板存活")
        check(ext_latest is not insp_internal, "再次切换后外部面板仍为独立对象")
        check(win.panel_body_layout.itemAt(0).widget() is ext_latest, "再次切换后布局挂载的是最新外部面板")
        insp_tail = _read_err_log()[len(log_baseline):]
        check(not any(tok in insp_tail for tok in FORBIDDEN), "检验页切换过程无 C++ 控件 / 布局 / RuntimeError 新增")

        # ---------------- 出库成功 ----------------
        win.switch_module("outbound", force=True)
        out.refresh()
        out.fill_order("黑龙江省哈尔滨市", "测试购货企业",
                       [{"finished_lot_id": lot_id, "bags": 100, "unit_price": 12.5, "remark": "第一行"}],
                       contact="王五", phone="13900000002", order_date=TODAY, handler="李顺志", keeper="李顺志")
        order = out.submit()
        check(str(order.get("order_no", "")).startswith(TODAY.replace("-", "")) and abs(order.get("total_weight", 0) - 1.0) < 1e-6,
              "检验合格后出库单保存成功 %s，总重量 1.0 吨" % order.get("order_no"))
        detail = ctx.api.get("/api/orders/%d" % order["id"])
        d_items = detail.get("items") or detail.get("order", {}).get("items") or []
        check(d_items and d_items[0].get("inspection_report_id") == report_id, "出库单明细快照 inspection_report_id")
        sales = ctx.api.get("/api/sales")
        check(len(sales) == 1 and sales[0].get("inspection_report_id") == report_id and sales[0].get("finished_lot_id") == lot_id,
              "销售记录关联成品批次与检验报告")
        ohtml = ctx.api.get_html("/print/%d" % order["id"])
        check("出库单" in ohtml and "测试购货企业" in ohtml and order["order_no"] in ohtml and "五常稻花香2号" in ohtml,
              "网页端出库单打印 HTML 含抬头、企业、单号与明细产品")
        check(
            "margin: 4mm 10mm 12mm" in ohtml
            and "width:19.5%" in ohtml and "width:19%" in ohtml and "width:23%" in ohtml and "width:28%" in ohtml
            and "日期" not in ohtml
            and ohtml.index("销售地区") < ohtml.index("企业名称") < ohtml.index("出库单号"),
            "网页端出库单打印上边距 4mm、单行展示销售地区/企业名称/出库单号且不显示日期",
        )
        check(any(c.get("key") == "print_action" for c in out.orders_table._columns),
              "电脑端出库单列表包含打印操作列")
        check(not hasattr(out, "build_print_html") and not hasattr(out, "_build_current_order_dict"),
              "电脑端出库单已移除本地打印模板与草稿拼装")
        web_print_raw = ctx.api.request("GET", "/print/%d?autoprint=1" % order["id"], raw=True).decode("utf-8")
        captured_print_html = [
            html for _title, html in capture_web_print(
                lambda: out._on_orders_action({"id": order["id"], "voided": 0}, "print_action")
            )
        ]
        check(captured_print_html and captured_print_html[0] == web_print_raw
              and "margin: 4mm 10mm 12mm" in captured_print_html[0]
              and "五常稻花香2号" in captured_print_html[0] and "日期" not in captured_print_html[0],
              "电脑端出库单列表打印按钮通过网页端打印路由获取同版 HTML 并自动调起打印")
        captured_preview = capture_web_print(lambda: out.on_print_preview())
        check(len(captured_preview) == 1 and captured_preview[0][1] == ohtml,
              "电脑端出库单打印预览按钮使用网页端打印页 HTML")
        import excel_export
        print_order_data = detail.get("order") or dict(detail)
        print_order_data["items"] = d_items
        web_ohtml = excel_export.render_print_order(print_order_data, "五常市志盈米业有限公司", autoprint=True)
        check(
            "margin: 4mm 10mm 12mm" in web_ohtml
            and "日期" not in web_ohtml
            and "width:19%" in web_ohtml and "width:23%" in web_ohtml and "width:28%" in web_ohtml,
            "网页出库单打印上边距 4mm、单行信息与列宽更新且去除日期",
        )
        check('width:19.5%' in web_ohtml and "window.print()" in web_ohtml
              and '<script>window.addEventListener("load"' in web_ohtml,
              "网页出库单打印保留明细列宽并自动调起打印")
        check(order["order_no"] in web_print_raw and "日期" not in web_print_raw
              and "window.addEventListener(\"load\"" in web_print_raw,
              "网页端出库单打印路由返回新版自动打印页面")

        # ---------------- 锁定与复检 ----------------
        locked = ""
        try:
            ctx.api.post("/api/inspection-reports/%d/void" % report_id, {"reason": "测试"})
        except ApiError as exc:
            locked = exc.message
        check("锁定" in locked or "出库" in locked, "已出库报告永久锁定，不可作废：%s" % locked)
        lot = [f for f in ctx.api.get("/api/finished-lots", params={"only_available": 1}) if f["id"] == lot_id][0]
        insp.select_lot(lot_id)
        check((insp._current_lot or {}).get("id") == lot_id, "已出库批次仍可新建复检报告")
        insp.fill_report_items("9.8", "合格")
        rep2 = insp.submit_report("sign")
        rep2_obj = rep2.get("report") if isinstance(rep2, dict) and rep2.get("report") else rep2
        check(rep2_obj["id"] != report_id and rep2_obj["result"] == "合格", "复检报告签发成功，新报告编号 %s" % rep2_obj.get("report_no"))
        lot = [f for f in ctx.api.get("/api/finished-lots", params={"only_available": 1}) if f["id"] == lot_id][0]
        check(lot["latest_report_id"] == rep2_obj["id"] and lot["inspection_status"] == "合格", "最新签发报告决定批次状态")
        detail2 = ctx.api.get("/api/orders/%d" % order["id"])
        d_items2 = detail2.get("items") or detail2.get("order", {}).get("items") or []
        check(d_items2[0].get("inspection_report_id") == report_id, "历史出库单快照不随复检改变")

        # ---------------- 产品/品种/用户/设置/备份 ----------------
        st.update_product(pid, {"name": "五常稻花香2号（新包装）"})
        detail3 = ctx.api.get("/api/orders/%d" % order["id"])
        d_items3 = detail3.get("items") or detail3.get("order", {}).get("items") or []
        check(d_items3[0].get("product_name") == "五常稻花香2号", "产品改名不影响历史出库单快照品名")
        st.update_product(pid, {"name": "五常稻花香2号"})
        st.update_variety(vid, {"yield_rate": 0.5})
        v_after = [v for v in ctx.api.get("/api/raw-varieties") if v["id"] == vid][0]
        check(abs(float(v_after["yield_rate"]) - 0.5) < 1e-9, "原粮品种出米率可编辑")
        st.update_variety(vid, {"yield_rate": orig_rate})
        u = ctx.api.post("/api/users", {"username": "smoke_out", "display_name": "冒烟出库员", "password": "123456", "role": "出库员"})
        users = ctx.api.get("/api/users")
        uid = [x["id"] for x in users if x["username"] == "smoke_out"][0]
        st.update_user(uid, {"enabled": False})
        from desktop.api_client import ApiClient
        probe = ApiClient(ctx.api.base_url)
        disabled_ok = False
        try:
            probe.login("smoke_out", "123456")
        except ApiError as exc:
            disabled_ok = "停用" in exc.message or "禁用" in exc.message or exc.status == 400
        check(disabled_ok, "停用用户后无法登录")
        st.update_user(uid, {"enabled": True})
        check(probe.login("smoke_out", "123456").get("role") == "出库员", "重新启用后可登录")

        # ---------------- 角色权限与默认页 ----------------
        ctx.api.post("/api/users", {"username": "smoke_prod", "display_name": "冒烟生产员",
                                     "password": "123456", "role": "生产员"})
        probe_prod = ApiClient(ctx.api.base_url)
        check(probe_prod.login("smoke_prod", "123456").get("role") == "生产员", "生产员账号登录成功")
        from desktop.main_window import MainWindow
        win_prod = MainWindow(probe_prod)
        ctx.app.processEvents()
        check(win_prod.current_key == "production", "生产员默认进入生产管理")
        check("dashboard" not in win_prod._visible_keys, "生产员可见模块不含工作台")
        check("dashboard" not in win_prod._nav_buttons, "生产员导航按钮不含工作台")
        check(win_prod._visible_keys == ["production"], "生产员仅可见生产管理模块")
        check(win_prod.page_title_label.text() == "生产管理", "生产员页面标题为生产管理")

        win_out = MainWindow(probe)
        ctx.app.processEvents()
        check(win_out.current_key == "outbound", "出库员默认进入出库销售")
        check("dashboard" not in win_out._visible_keys, "出库员可见模块不含工作台")
        check(win_out._visible_keys == ["outbound"], "出库员仅可见出库销售模块")

        ctx.api.post("/api/users", {"username": "smoke_in", "display_name": "冒烟入库员",
                                     "password": "123456", "role": "入库员"})
        probe_in = ApiClient(ctx.api.base_url)
        check(probe_in.login("smoke_in", "123456").get("role") == "入库员", "入库员账号登录成功")
        win_in = MainWindow(probe_in)
        ctx.app.processEvents()
        check(win_in.current_key == "inbound", "入库员默认进入原粮入库")
        check("dashboard" not in win_in._visible_keys, "入库员可见模块不含工作台")
        check(win_in._visible_keys == ["inbound"], "入库员仅可见原粮入库模块")
        check(win_in.page_title_label.text() == "原粮入库", "入库员页面标题为原粮入库")

        check("dashboard" in win._visible_keys and len(win._nav_buttons) == 8, "管理员可见工作台且导航按钮共 8 个")

        win_prod.close()
        win_out.close()
        win_in.close()
        ctx.app.processEvents()

        sres = st.save_settings({
            "company_name": "五常市志盈米业有限公司",
            "stock_warn_finished_tons": "50",
            "retention_sampler": "李顺志",
            "retention_keeper": "许国庆",
        })
        check(sres.get("ok") is True, "系统配置修改成功")
        check(
            ctx.api.get("/api/settings").get("company_name") == "五常市志盈米业有限公司"
            and ctx.api.get("/api/settings").get("retention_sampler") == "李顺志"
            and ctx.api.get("/api/settings").get("retention_keeper") == "许国庆",
            "系统配置写回生效，含留样人与保管人全局字段",
        )
        logs = ctx.api.get("/api/logs", params={"username": "admin", "action": "登录"})
        check(isinstance(logs, list) and len(logs) >= 1, "操作日志支持筛选查询")
        bk = st.create_backup()
        check(bool(bk and str(bk.get("file", "")).startswith("zyerp_")), "手动备份成功 %s" % (bk or {}).get("file"))
        bks = ctx.api.get("/api/admin/backups")
        check(len(bks.get("backups") or []) >= 1 and bks.get("db", {}).get("db_path"), "备份列表与数据库信息可读取")
        lpath = os.path.join(out_dir, "操作日志.csv")
        lres = st.export_logs_to(lpath)
        check(os.path.getsize(lpath) > 50, "操作日志导出 CSV 成功")
        time.sleep(1.1)
        bk2 = st.create_backup()
        time.sleep(1.1)
        st.update_product(pid, {"quality_grade": "特等"})
        rres = st.restore_selected(bk2["file"])
        check(rres.get("ok") is True and rres.get("relogin_required") is True, "从备份一键恢复成功并要求重新登录")
        ctx.api.login("admin", "admin123")
        prod_after = [p for p in ctx.api.get("/api/products") if p["id"] == pid][0]
        check(prod_after["quality_grade"] == "优质一等", "恢复备份后数据回到备份时状态")

        # ---------------- 批次追溯 ----------------
        win.switch_module("inventory", force=True)
        inv = pages["inventory"]
        inv.refresh()
        win.open_trace(TODAY)
        ctx.app.processEvents()
        tw = inv.trace_widget
        chains = (tw.last_result or {}).get("chains") or []
        check(len(chains) >= 1 and chains[0]["finished_lot"]["id"] == lot_id, "全局搜索/追溯页按批次号查到完整链路")
        c0 = chains[0]
        check(len(c0.get("raw_lots") or []) >= 1 and len(c0.get("reports") or []) >= 1 and len(c0.get("orders") or []) >= 1,
              "链路包含原粮批次、检验报告、出库单")
        tpath = os.path.join(out_dir, "追溯报告.xlsm")
        tw.export_to(tpath)
        check(os.path.getsize(tpath) > 5000 and sheets_of(tpath) == ["原粮信息", "生产信息", "检验信息", "出库信息"], "批次追溯报告导出四表 xlsm")
        trace_res = ctx.api.get("/api/trace", params={"q": TODAY})
        check(len(trace_res.get("chains") or []) >= 1, "GET /api/trace 按批次号返回链路")

        # ---------------- 报表导出 ----------------
        win.switch_module("reports", force=True)
        rp = pages["reports"]
        rp.refresh()
        exports = [
            ("export_raw_ledger_to", ["原粮记录"], "raw_ledger.xlsm"),
            ("export_inspection_to", ["进货查验记录"], "inspection_records.xlsm"),
            ("export_regulatory_to", ["原粮记录", "进货查验记录", "生产明细", "销售记录", "出厂检验报告", "批次追溯明细"], "regulatory.xlsm"),
            ("export_inbound_to", None, "inbound_detail.xlsm"),
            ("export_production_to", None, "production.xlsm"),
            ("export_sales_to", None, "sales.xlsm"),
            ("export_workbook_to", None, "workbook.xlsm"),
        ]
        for fn, want_sheets, fname in exports:
            p = os.path.join(out_dir, fname)
            r = getattr(rp, fn)(p)
            ok = os.path.getsize(p) > 5000 and os.path.getsize(p) == r.get("size")
            if want_sheets:
                ok = ok and sheets_of(p) == want_sheets
            check(ok, "报表导出 %s（%d 字节）" % (fname, os.path.getsize(p)))
        p = os.path.join(out_dir, "combined.xlsm")
        rp.export_combined_to([order["id"]], p)
        check(os.path.getsize(p) > 5000, "勾选出库单合并导出成功")
        p = os.path.join(out_dir, "trace_from_reports.xlsm")
        rp.export_trace_to(TODAY, p)
        check(sheets_of(p) == ["原粮信息", "生产信息", "检验信息", "出库信息"], "报表页按关键词导出追溯报告成功")
        p = os.path.join(out_dir, "raw_inspection_all.xlsx")
        r = rp.export_raw_grain_inspection_to(None, p)
        check(os.path.getsize(p) > 5000 and os.path.getsize(p) == r.get("size")
              and len(sheets_of(p)) >= 1 and sheets_of(p)[0] == "检验报告_001",
              "报表页导出全部稻谷检验报告 xlsx 成功")
        raw_candidates = ctx.api.get("/api/raw-grain-inspections")
        check(len(raw_candidates) >= 1, "稻谷检验报告候选列表接口返回入库明细")
        p = os.path.join(out_dir, "raw_inspection_selected.xlsx")
        r = rp.export_raw_grain_inspection_to([raw_candidates[0]["id"]], p)
        check(os.path.getsize(p) > 5000 and os.path.getsize(p) == r.get("size")
              and sheets_of(p) == ["检验报告"],
              "报表页按勾选入库明细导出稻谷检验报告 xlsx 成功")
        check("raw_grain_inspection" in getattr(rp, "btn_map", {})
              and "稻谷检验报告" in rp.btn_map["raw_grain_inspection"].text(),
              "报表页包含稻谷检验报告导出按钮")
        check("retention_ledger" in getattr(rp, "btn_map", {})
              and "产品留样台账" in rp.btn_map["retention_ledger"].text(),
              "报表页包含产品留样台账导出按钮")
        p = os.path.join(out_dir, "retention_ledger.xlsm")
        r = rp.export_retention_ledger_to(p)
        check(os.path.getsize(p) > 5000 and os.path.getsize(p) == r.get("size")
              and sheets_of(p) == ["生产明细", "产品留样台账"],
              "报表页导出产品留样台账 xlsm 成功并含两张表")
        from openpyxl import load_workbook
        rwb = load_workbook(p)
        rws = rwb["产品留样台账"]
        check(
            rws["A3"].value == TODAY
            and rws["B3"].value == "五常稻花香2号"
            and rws["C3"].value == TODAY + "-1"
            and rws["D3"].value == "1公斤"
            and rws["E3"].value == "留样室"
            and rws["F3"].value == rep2_obj["report_no"]
            and rws["G3"].value == "李顺志"
            and rws["H3"].value == "许国庆",
            "产品留样台账按生产记录 1:1 填入留样信息与系统配置人员",
        )
        check(
            rws["A1"].value == "五常志盈米业产品留样台账"
            and rws["A2"].value == "留样日期"
            and rws["H2"].value == "保管人",
            "产品留样台账保留模板标题与表头版式",
        )
        margin_items = (ctx.api.get("/api/report-margins") or {}).get("items") or []
        check(any(it.get("key") == "retention_ledger" for it in margin_items),
              "报表导出页边距清单包含产品留样台账")
        check(
            getattr(rp, "btn_report_margins", None) is not None
            and rp.btn_report_margins.text() == "页边距设置"
            and rp.btn_report_margins.isEnabled(),
            "报表导出页包含页边距设置按钮",
        )
        p = os.path.join(out_dir, "order_single.xlsm")
        out.export_order_to(order["id"], p)
        check(os.path.getsize(p) > 5000, "单张出库单导出成功")
        p = os.path.join(out_dir, "report_single.xlsm")
        insp.export_report_to(report_id, p)
        check(os.path.getsize(p) > 5000, "单份出厂检验报告导出 xlsm 成功")
        p = os.path.join(out_dir, "report_selected.xlsm")
        insp.export_reports_to([report_id], p)
        check(os.path.getsize(p) > 5000 and sheets_of(p) == [rep_obj["report_no"]],
              "电脑端按勾选报告导出 xlsm 成功")
        p = os.path.join(out_dir, "report_all.xlsm")
        insp.export_all_reports_to(p)
        check(os.path.getsize(p) > 5000 and len(sheets_of(p)) >= 1,
              "电脑端导出全部出厂检验报告 xlsm 成功")

        # ---------------- 主题与版本一致性源码断言 ----------------
        theme_src = read_source("desktop/theme.py")
        for token in ["#F2F2F7", "#FFFFFF", "#007AFF", "#1C1C1E", "#8E8E93", "#E5E5EA",
                      "RADIUS_CARD = 14", "RADIUS_BUTTON = 12"]:
            check(token in theme_src, "主题源码含 %s" % token)
        old_greens = ["#1F7A4D", "#E8F3ED", "#DCE6DF", "#F2F6F3"]
        for color in old_greens:
            check(color not in theme_src, "主题源码不含旧绿色 %s" % color)
            check(color not in ctx.app.styleSheet(), "运行时样式表不含旧绿色 %s" % color)
        for py in sorted(glob.glob(os.path.join(ROOT, "desktop", "**", "*.py"), recursive=True)):
            with open(py, encoding="utf-8") as fh:
                code = strip_module_docstring(fh.read())
            for color in old_greens:
                check(color not in code, "桌面源码 %s 不含旧绿色 %s" % (os.path.basename(py), color))
        check("AA_EnableHighDpiScaling" in read_source("desktop/app.py"), "桌面 app.py 开启高分屏缩放")
        check("#007AFF" in ctx.app.styleSheet(), "运行时样式表含主色 #007AFF")
        inbound_html = read_source("static/inbound.html")
        for token in ["检斤单计算器", "calc_total", "calc_jin_price", "calc_ton_price", "calc_qty"]:
            check(token in inbound_html, "入库网页含计算器元素 %s" % token)
        inspection_html = read_source("static/inspection.html")
        for token in ["exportSelectedReportsBtn", "exportAllReportsBtn", "reportCheckAll",
                      "report-check", "downloadReportExport",
                      "window.location.replace('/records')"]:
            check(token in inspection_html, "出厂检验中心网页保留记录/报告元素或旧链接跳转 %s" % token)
        for token in ["panel-export", "expReportsSelectedBtn", "expOrderCombinedBtn",
                      "expInboundBtn", "expTraceBtn", 'data-tab="export"']:
            check(token not in inspection_html,
                  "出厂检验中心网页不再包含导出中心元素 %s" % token)
        check("出厂检验中心 · 志盈米业 ERP" in inspection_html,
              "网页标题更新为出厂检验中心")
        check("label: '出厂检验中心'" in read_source("static/js/common.js"),
              "网页导航名称更新为出厂检验中心")
        records_html = read_source("static/records.html")
        for token in ["rawInspectionCard", "exportRawInspectionSelectedBtn",
                      "rawInspectionCheckAll", "/api/export/raw-grain-inspection",
                      "expReportsSelectedBtn", "expReportBody", "expInspectionLedgerBtn",
                      "expInboundBtn", "expTraceBtn", "expOrderCombinedBtn",
                      "expRetentionLedgerBtn", "/api/export/retention-ledger"]:
            check(token in records_html, "报表导出网页聚合导出中心元素 %s" % token)
        admin_html = read_source("static/admin.html")
        check("retention_sampler" in admin_html and "retention_keeper" in admin_html,
              "网页端系统管理包含留样人与保管人配置字段")
        check("retention_sampler" in read_source("desktop/pages/settings_page.py")
              and "retention_keeper" in read_source("desktop/pages/settings_page.py"),
              "电脑端系统配置包含留样人与保管人配置字段")
        check('version=APP_VERSION' in read_source("main.py") and 'from version import APP_VERSION' in read_source("main.py"),
              "main.py 使用统一版本常量 APP_VERSION")

        # ---------------- 移动端仅录入（同一服务） ----------------
        import urllib.request
        import urllib.error
        import json

        def raw_get(path, ua):
            req = urllib.request.Request(ctx.api.base_url + path, headers={"User-Agent": ua})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status
            except urllib.error.HTTPError as exc:
                return exc.code

        mob_ua = "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 Chrome/109.0.0.0 Mobile Safari/537.36"
        check(raw_get("/api/orders", mob_ua) == 403, "桌面同进程服务仍对手机端只读接口返回 403（仅允许录入）")

        check(len(browser_calls) == 0, "全程未调用 webbrowser（电脑端不弹浏览器）")
        print("\nDESKTOP SMOKE ALL PASSED: %d checks" % _passed[0])
        sys.stdout.flush()
    finally:
        try:
            if ctx.stop_backend:
                ctx.stop_backend()
        except Exception:
            pass
        time.sleep(0.5)
        try:
            shutil.rmtree(work, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
        sys.stdout.flush()
        os._exit(0)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        os._exit(1)



