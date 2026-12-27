# -*- coding: utf-8 -*-
"""ZYERP 1.3 验收补充测试：检斤单计算器（C-02）、拆车规则（C-05/C-06）与单车/随机皮重。

覆盖：
- C-02：未手填数量时数量自动 = 总价款 / 吨价；手填数量后修改总价款或斤价不覆盖；
  点击清空按钮 / 手动清空数量字段后恢复自动计算。
- 拆车区始终可见：初始、清空、拆车不可用等状态下 split_section 不再隐藏；
  清空与保存单据都保留最小/最大皮重范围输入值。
- 单车（数量 ≤ 40 吨）：显示 1 车清单与单车提示，不写拆车分组；
  点“填入数据”把皮重、毛重、单价带入主表单；保存为普通检斤单，
  落库 split_group / split_car_no / split_car_total 均为 None；保存后清单清空、皮重范围保留。
- 随机皮重：不填总价款/单价/数量，仅按皮重范围随机两位小数皮重；
  范围未填完整、最大皮重 ≤ 0 时给出状态提示且不改皮重；随机结果避开当日已用皮重；
  多车部分保存锁定时按钮禁用，全部保存或清空后恢复可用。
- C-05：总价款 150000、斤价 1.41、手填数量 53.19 的不变量（车重合计 53.190、
  金额合计 150000.00、前车标准吨价 2820、最后一车单价 = 末车金额 / 末车净重）；
  最后一车金额 <= 0 被 API 与界面拒绝且不落库。
- C-06：逐车保存后 weigh_tickets 合计与 raw_lots 金额/数量一致；
  数据库最后一车 amount 按 split_amount 落库。

测试隔离：复制源码到临时目录、使用临时端口与临时数据库，不污染工作副本 data。
确定性：固定日期、固定随机种子（纯逻辑）、不依赖系统当前日期。
用法：
    $env:PYTHONIOENCODING='utf-8'
    .venv38\\Scripts\\python.exe tests\\test_split_acceptance.py
"""
import os
import random
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import traceback

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = "2026-12-27"
PY_FILES = ["version.py", "main.py", "common.py", "auth.py", "schemas.py", "database.py", "inspection_api.py", "excel_export.py", "security.py", "run_server.py", "print_screenshot.py"]
DIRS = ["static", "desktop", "templates", "api", "services"]

_passed = [0]
_failures = []


def check(cond, label):
    """记录断言结果并继续执行，便于一次运行报告全部失败项。"""
    if cond:
        _passed[0] += 1
        print("  [OK] " + label)
    else:
        _failures.append(label)
        print("  [FAIL] " + label)


def copy_project(work):
    for name in PY_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(work, name))
    for name in DIRS:
        shutil.copytree(os.path.join(ROOT, name), os.path.join(work, name),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("data", "backups", "out"):
        os.makedirs(os.path.join(work, name), exist_ok=True)


def free_port(start=8196, end=8220):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


def _load_split_calc():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "split_calc_acceptance_under_test", os.path.join(ROOT, "desktop", "split_calc.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _find_variety_index(page, variety_id):
    for i in range(page.variety_combo.count()):
        if page.variety_combo.itemData(i) == variety_id:
            return i
    return -1


def _set_manual_qty(page, text):
    """模拟用户手工编辑数量输入框（setText 不会触发 textEdited 信号）。"""
    page.calc_qty_edit.setText(text)
    page.calc_qty_edit.textEdited.emit(text)


# ----------------------------- 纯逻辑不变量 -----------------------------


def test_split_logic_invariants():
    print("\n== 纯逻辑：C-05 拆车不变量（总价款 150000 / 吨价 2820） ==")
    sc = _load_split_calc()

    for seed in range(1, 6):
        d = sc.build_split(53.19, 2820.0, 0.5, 1.2, [], rng=random.Random(seed),
                           total_amount=150000.00)
        cars = d["cars"]
        check(d["n"] == 2 and len(cars) == 2, "种子 %d：53.19 吨拆为 2 车" % seed)
        check(abs(sum(c["weight"] for c in cars) - 53.190) < 1e-9,
              "种子 %d：车重合计 = 53.190" % seed)
        check(abs(sum(c["amount"] for c in cars) - 150000.00) < 1e-6,
              "种子 %d：金额合计 = 150000.00" % seed)
        check(all(abs(c["weight"] - round(c["weight"], 2)) < 1e-9
                  and 0.01 - 1e-9 <= c["weight"] <= 40.00 + 1e-9 for c in cars),
              "种子 %d：每车净重在 0.01~40.00 吨且精确到 0.01 吨" % seed)
        first = cars[0]
        last = cars[-1]
        check(abs(first["unit_price"] - 2820.0) < 1e-9,
              "种子 %d：前车单价 = 标准吨价 2820" % seed)
        check(abs(first["amount"] - round(first["weight"] * 2820.0, 2)) < 1e-9,
              "种子 %d：前车金额 = 净重 * 标准吨价" % seed)
        check(abs(last["amount"] - round(150000.00 - first["amount"], 2)) < 1e-9,
              "种子 %d：最后一车金额 = 总价款 - 前车金额" % seed)
        check(abs(last["unit_price"] - round(last["amount"] / last["weight"], 4)) < 1e-9,
              "种子 %d：最后一车单价 = 末车金额 / 末车净重" % seed)

    for seed in range(1, 4):
        d = sc.build_split(105.37, 2820.0, 0.5, 1.2, [], rng=random.Random(seed),
                           total_amount=150000.00)
        cars = d["cars"]
        check(d["n"] == 3 and len(cars) == 3, "种子 %d：105.37 吨拆为 3 车" % seed)
        check(abs(sum(c["weight"] for c in cars) - 105.370) < 1e-9,
              "种子 %d：3 车重量合计 = 105.370" % seed)
        check(abs(sum(c["amount"] for c in cars) - 150000.00) < 1e-6,
              "种子 %d：3 车金额合计 = 150000.00" % seed)
        check(all(abs(c["unit_price"] - 2820.0) < 1e-9
                  and abs(c["amount"] - round(c["weight"] * 2820.0, 2)) < 1e-9
                  for c in cars[:-1]),
              "种子 %d：所有前车均按标准吨价 2820 计算" % seed)
        last = cars[-1]
        check(abs(last["unit_price"] - round(last["amount"] / last["weight"], 4)) < 1e-9,
              "种子 %d：3 车时最后一车单价 = 末车金额 / 末车净重" % seed)

    check(sc.split_count(40.00) == 1, "40.00 吨不拆车")
    check(sc.split_count(40.01) == 2, "40.01 吨拆 2 车")
    check(sc.build_split(0, 2820.0)["n"] == 0, "总数量为 0 时返回空清单")
    check(sc.build_split(-1, 2820.0)["cars"] == [], "总数量为负数时返回空清单")
    d0 = sc.build_split(53.19, 2820.0, total_amount=0)
    check(bool(d0.get("error")) and not d0.get("cars"),
          "总价款为 0 时被拒绝并给出错误提示，不回退为数量 × 吨价")
    dlow = sc.build_split(53.19, 2820.0, total_amount=100.0)
    check(bool(dlow.get("error")) and dlow["cars"][-1]["amount"] <= 0,
          "总价款不足以覆盖前车金额时返回错误")


# ----------------------------- UI + API + 数据库 -----------------------------


def main():
    test_split_logic_invariants()

    work = tempfile.mkdtemp(prefix="zyerp_split_acceptance_")
    copy_project(work)
    port = free_port()
    sys.path.insert(0, work)
    os.chdir(work)

    import webbrowser
    browser_calls = []

    def _blocked(*args, **kwargs):
        browser_calls.append(args)
        raise AssertionError("桌面端不允许调用浏览器: %r" % (args,))

    webbrowser.open = _blocked
    webbrowser.open_new = _blocked
    webbrowser.open_new_tab = _blocked

    from PyQt5.QtCore import QDate

    import desktop.app as dapp
    from desktop.api_client import ApiError
    from desktop.widgets import dialogs as _dlg

    errors = []
    _dlg.info = lambda *a, **k: None
    _dlg.warn = lambda *a, **k: None
    _dlg.error = lambda *a, **k: errors.append(a)
    _dlg.confirm = lambda *a, **k: True
    _dlg.prompt_text = lambda *a, **k: ""

    ctx = dapp.build_context([], start_server=True, port=port)
    try:
        ctx.api.login("admin", "admin123")
        win = dapp.open_main_window(ctx)
        win.show()
        ctx.app.processEvents()
        win.switch_module("inbound", force=True)
        page = win.current_page()
        page.refresh()
        ctx.app.processEvents()

        varieties = ctx.api.get("/api/raw-varieties")
        vid = varieties[0]["id"]
        vidx = _find_variety_index(page, vid)
        check(vidx >= 0, "找到测试原粮品种")
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))

        # 记录页面发出的状态提示，供随机皮重等分支断言
        status_msgs = []
        page.status_message.connect(lambda m: status_msgs.append(m))

        def _used_tares():
            data = ctx.api.get("/api/raw/inbound/used-tares", params={"date": TODAY}) or {}
            return [round(float(x), 2) for x in (data.get("tares") or [])]

        # ---------------- C-02 计算器 ----------------
        print("\n== C-02 计算器：自动数量 / 手填保护 / 清空恢复 ==")
        check(page.calc_fields_text() == ("", "", "", ""), "初始计算器四字段为空")
        check(page.split_section.isVisible(), "初始拆车区始终可见")
        check(page.split_table.rowCount() == 0, "初始清单 0 行")
        check(page.split_tare_min_edit.text() == "" and page.split_tare_max_edit.text() == "",
              "初始皮重范围为空")

        page.calc_total_edit.setText("150000")
        page.calc_jin_price_edit.setText("1.41")
        ctx.app.processEvents()
        check(page.calc_fields_text() == ("150000", "1.41", "2820", "53.191"),
              "未手填数量时自动 = 总价款 / 吨价（150000 / 2820 -> 53.191）")
        check(page.split_section.isVisible() and page.split_table.rowCount() == 2,
              "自动数量 53.191 吨 > 40 吨显示 2 车清单")

        _set_manual_qty(page, "53.19")
        ctx.app.processEvents()
        check(page.calc_fields_text()[3] == "53.19", "手填数量 53.19 生效")
        page.calc_total_edit.setText("160000")
        ctx.app.processEvents()
        check(page.calc_fields_text()[3] == "53.19", "手填数量后修改总价款不覆盖数量")
        page.calc_jin_price_edit.setText("1.5")
        ctx.app.processEvents()
        check(page.calc_fields_text()[3] == "53.19", "手填数量后修改斤价不覆盖数量")
        check(page.calc_fields_text()[2] == "3000", "修改斤价仍更新元/每吨（1.5 -> 3000）")

        # 先填入皮重范围，验证清空后范围保留、拆车区不隐藏
        page.split_tare_min_edit.setText("0.5")
        page.split_tare_max_edit.setText("1.2")
        ctx.app.processEvents()
        page.clear_button.click()
        ctx.app.processEvents()
        check(page.calc_fields_text() == ("", "", "", ""), "点击清空按钮后计算器四字段为空")
        check(page.split_section.isVisible() and page.split_table.rowCount() == 0,
              "清空后拆车区仍可见、清单 0 行")
        check(page.split_tare_min_edit.text() == "0.5" and page.split_tare_max_edit.text() == "1.2",
              "清空后皮重范围保留（0.5 / 1.2）")
        check(page.random_tare_button.isEnabled() is True, "清空后随机皮重按钮恢复可用")
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        page.calc_total_edit.setText("5200")
        page.calc_jin_price_edit.setText("1.3")
        ctx.app.processEvents()
        check(page.calc_fields_text() == ("5200", "1.3", "2600", "2"),
              "清空按钮后重新填写恢复自动计算（5200 / 2600 -> 2）")

        _set_manual_qty(page, "53.19")
        page.calc_qty_edit.setText("")
        page.calc_qty_edit.textEdited.emit("")
        page.calc_total_edit.setText("7800")
        ctx.app.processEvents()
        check(page.calc_fields_text()[3] == "3",
              "手动清空数量字段后修改总价款恢复自动计算（7800 / 2600 -> 3）")

        # ---------------- C-05 不变量 + C-06 逐车保存 ----------------
        print("\n== C-05/C-06 拆车不变量与逐车保存 ==")
        page.clear_button.click()
        ctx.app.processEvents()
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        page.calc_total_edit.setText("150000")
        page.calc_jin_price_edit.setText("1.41")
        ctx.app.processEvents()
        _set_manual_qty(page, "53.19")
        page.split_tare_min_edit.setText("0.5")
        page.split_tare_max_edit.setText("1.2")
        ctx.app.processEvents()

        check(page.split_table.rowCount() == 2,
              "总价款 150000 / 斤价 1.41 / 数量 53.19 生成 2 车清单")
        check(abs(page._split_ton_price - 2820.0) < 1e-6, "标准吨价 = 1.41 * 2000 = 2820")
        cars = list(page._split_cars)
        check(len(cars) == 2, "内部拆车数据为 2 车")
        check(abs(sum(c["weight"] for c in cars) - 53.190) < 1e-9, "车重合计 = 53.190")
        check(abs(sum(c["amount"] for c in cars) - 150000.00) < 1e-6, "金额合计 = 150000.00")
        check(all(abs(c["weight"] - round(c["weight"], 2)) < 1e-9 for c in cars),
              "各车净重精确到 0.01 吨")
        first = cars[0]
        last = cars[-1]
        check(abs(first["unit_price"] - 2820.0) < 1e-9, "前车单价 = 标准吨价 2820")
        check(abs(first["amount"] - round(first["weight"] * 2820.0, 2)) < 1e-9,
              "前车金额 = 净重 * 标准吨价")
        check(abs(last["unit_price"] - last["amount"] / last["weight"]) <= 0.0001,
              "最后一车单价 = 末车金额 / 末车净重")
        check(abs(last["amount"] - round(150000.00 - first["amount"], 2)) < 1e-9,
              "最后一车金额 = 总价款 - 前车金额")

        for i, car in enumerate(cars):
            check(page.split_table.item(i, 2).text() == "%.2f" % car["weight"],
                  "清单第 %d 行净重显示 %.2f" % (i + 1, car["weight"]))
            expected_price = ("%.4f" % car["unit_price"]
                              if i == len(cars) - 1 else "%.2f" % car["unit_price"])
            check(page.split_table.item(i, 3).text() == expected_price,
                  "清单第 %d 行单价显示 %s" % (i + 1, expected_price))
            check(page.split_table.item(i, 4).text() == "%.2f" % car["amount"],
                  "清单第 %d 行金额显示 %.2f" % (i + 1, car["amount"]))
        totals_text = page.split_totals_label.text()
        check("合计：2 车" in totals_text, "合计行显示车数 2")
        check("合计车重：53.19 吨" in totals_text, "合计行显示车重 53.19 吨")
        check("合计金额：150000.00 元" in totals_text, "合计行显示金额 150000.00 元")

        page.variety_combo.setCurrentIndex(vidx)
        page.farmer_edit.setText("验收拆车农户")
        page.handler_edit.setText("李顺志")
        page.buyer_edit.setText("李明")
        for i, car in enumerate(cars):
            page._fill_split_car(i)
            ctx.app.processEvents()
            gross = round(page.gross_edit.value(), 3)
            tare = round(page.tare_edit.value(), 3)
            net = round(gross - tare, 3)
            check(abs(net - car["weight"]) < 1e-6,
                  "第 %d 车填入后净重 = %.3f" % (i + 1, car["weight"]))
            check(abs(page.price_edit.value() - car["unit_price"]) < 1e-4,
                  "第 %d 车填入后单价等于清单单价" % (i + 1))
            result = page.on_save()
            ctx.app.processEvents()
            check(isinstance(result, dict) and bool(result.get("ticket_no")),
                  "第 %d 车逐车保存成功" % (i + 1))
            check(page._split_saved[i] is True, "第 %d 车保存后标记已保存" % (i + 1))
            if i < len(cars) - 1:
                check(page.calc_total_edit.isEnabled() is False and page.variety_combo.isEnabled() is False,
                      "已保存部分车辆后总价款/数量/品种等输入被锁定")
                check(page.random_tare_button.isEnabled() is False,
                      "部分车辆已保存后随机皮重按钮被禁用")
            else:
                check(page.calc_total_edit.isEnabled() is True and page.variety_combo.isEnabled() is True,
                      "全部车辆保存后解锁输入，可开始新拆分")
                check(page.random_tare_button.isEnabled() is True,
                      "全部车辆保存后随机皮重按钮恢复可用")

        tickets = [t for t in ctx.api.get("/api/raw/inbound",
                                          params={"start_date": TODAY, "end_date": TODAY})
                   if t.get("farmer_name") == "验收拆车农户"]
        check(len(tickets) == 2, "拆车产生 2 条入库明细")
        tickets.sort(key=lambda t: t.get("split_car_no") or 0)
        groups = {t.get("split_group") for t in tickets}
        check(len(groups) == 1 and None not in groups, "两车属于同一拆分批次")
        saved_group = next(iter(groups))
        check([t.get("split_car_no") for t in tickets] == [1, 2], "车号 1/2 正确")
        check(all(t.get("split_car_total") == 2 for t in tickets), "拆分总车数记录为 2")
        check(abs(round(sum(float(t["net_weight"]) for t in tickets), 3) - 53.190) < 1e-9,
              "weigh_tickets 净重合计 = 53.190")
        check(abs(round(sum(float(t["amount"]) for t in tickets), 2) - 150000.00) < 1e-6,
              "weigh_tickets 金额合计 = 150000.00")
        for i, car in enumerate(cars):
            ticket = tickets[i]
            check(abs(float(ticket["net_weight"]) - car["weight"]) < 1e-6,
                  "第 %d 车 weigh_tickets.net_weight 等于清单净重" % (i + 1))
            check(abs(float(ticket["amount"]) - round(car["amount"], 2)) < 1e-6,
                  "第 %d 车 weigh_tickets.amount 等于清单金额 %.2f" % (i + 1, car["amount"]))
        last_ticket = tickets[-1]
        check(abs(float(last_ticket["unit_price"])
                  - round(float(last_ticket["amount"]) / float(last_ticket["net_weight"]), 4)) < 1e-6,
              "最后一车库内单价 = 落库金额 / 净重（四舍五入 4 位）")
        check(abs(float(last_ticket["amount"])
                  - round(float(last_ticket["net_weight"]) * 2820.0, 2)) > 1.0,
              "最后一车金额按补差金额落库而非标准吨价重算")

        lots = [l for l in ctx.api.get("/api/raw/lots")
                if l["variety_id"] == vid and l["batch_date"] == TODAY]
        check(len(lots) == 1, "当日同品种存在一个原粮批次")
        lot = lots[0]
        check(abs(float(lot["qty_in"]) - 53.190) < 1e-9, "raw_lots 数量合计 = 53.190")
        check(abs(float(lot["total_cost"]) - 150000.00) < 1e-6, "raw_lots 金额合计 = 150000.00")
        check(abs(float(lot["avg_price"]) - round(150000.00 / 53.190, 2)) < 0.01,
              "raw_lots 加权均价合理")

        db_path = os.path.join(work, "data", "zyerp.db")
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM weigh_tickets WHERE farmer_name=? AND inbound_date=? ORDER BY split_car_no",
            ("验收拆车农户", TODAY)).fetchall()
        check(len(rows) == 2, "数据库 weigh_tickets 存在 2 条拆车记录")
        if len(rows) == 2:
            check(abs(float(rows[-1]["amount"]) - round(last["amount"], 2)) < 1e-6,
                  "数据库最后一车 amount 按 split_amount 落库")
            check(abs(round(sum(float(r["net_weight"]) for r in rows), 3) - 53.190) < 1e-9,
                  "数据库净重合计 = 53.190")
            check(abs(round(sum(float(r["amount"]) for r in rows), 2) - 150000.00) < 1e-6,
                  "数据库金额合计 = 150000.00")
            check(abs(float(rows[-1]["unit_price"])
                      - round(float(rows[-1]["amount"]) / float(rows[-1]["net_weight"]), 4)) < 1e-6,
                  "数据库最后一车单价 = 金额 / 净重（四舍五入 4 位）")
        lot_row = conn.execute(
            "SELECT * FROM raw_lots WHERE variety_id=? AND batch_date=?", (vid, TODAY)).fetchone()
        check(lot_row is not None
              and abs(float(lot_row["qty_in"]) - 53.190) < 1e-9
              and abs(float(lot_row["total_cost"]) - 150000.00) < 1e-6,
              "数据库 raw_lots 数量/金额与拆车合计一致")
        conn.close()

        # ---------------- 单车（≤40 吨）：1 车清单、不写拆车分组 ----------------
        print("\n== 单车：≤40 吨显示 1 车、填入数据、普通检斤单落库 ==")
        page.clear_button.click()
        ctx.app.processEvents()
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        check(page.split_tare_min_edit.text() == "0.5" and page.split_tare_max_edit.text() == "1.2",
              "进入单车场景前皮重范围仍为 0.5 / 1.2")

        page.calc_total_edit.setText("5200")
        page.calc_jin_price_edit.setText("1.3")
        ctx.app.processEvents()
        check(page.calc_fields_text() == ("5200", "1.3", "2600", "2"),
              "5200 / 2600 自动数量 = 2 吨（单车）")
        check(page.split_section.isVisible(), "单车场景拆车区仍可见")
        check(page.split_table.rowCount() == 1, "≤40 吨显示 1 车清单")
        check(page._split_group is None, "单车不写拆车分组（_split_group 为 None）")
        single_hint = page.split_hint.text()
        check(("1 车" in single_hint) or ("不超过 40 吨" in single_hint),
              "hint 为单车提示（含“1 车”或“不超过 40 吨”）")
        single_cars = list(page._split_cars)
        check(len(single_cars) == 1, "内部单车数据 1 条")
        check(page.split_table.cellWidget(0, 5) is not None, "单车清单每行有“填入数据”按钮")

        page._fill_split_car(0)
        ctx.app.processEvents()
        single = single_cars[0]
        single_tare = round(float(single["tare"]), 3)
        check(abs(page.tare_edit.value() - single_tare) < 1e-6,
              "填入数据后皮重 = 清单皮重")
        check(abs(page.gross_edit.value() - round(single["weight"] + single_tare, 3)) < 1e-6,
              "填入数据后毛重 = 净重 + 皮重")
        check(abs(round(page.gross_edit.value() - page.tare_edit.value(), 3) - single["weight"]) < 1e-6,
              "填入数据后净重 = 清单净重")
        check(abs(page.price_edit.value() - single["unit_price"]) < 1e-4,
              "填入数据后单价 = 清单单价")

        page.variety_combo.setCurrentIndex(vidx)
        page.farmer_edit.setText("单车农户")
        page.handler_edit.setText("李顺志")
        page.buyer_edit.setText("李明")
        result = page.on_save()
        ctx.app.processEvents()
        check(isinstance(result, dict) and bool(result.get("ticket_no")), "单车保存成功")

        single_tickets = [t for t in ctx.api.get("/api/raw/inbound",
                                                 params={"start_date": TODAY, "end_date": TODAY})
                          if t.get("farmer_name") == "单车农户"]
        check(len(single_tickets) == 1, "单车只产生 1 条入库明细")
        if single_tickets:
            stk = single_tickets[0]
            check(stk.get("split_group") is None
                  and stk.get("split_car_no") is None
                  and stk.get("split_car_total") is None,
                  "单车落库 split_group / split_car_no / split_car_total 均为 None")
        check(page.split_section.isVisible(), "单车保存后拆车区仍可见")
        check(page.split_table.rowCount() == 0, "单车保存后清单清空")
        check(page.split_tare_min_edit.text() == "0.5" and page.split_tare_max_edit.text() == "1.2",
              "单车保存后皮重范围仍保留")

        # ---------------- 随机皮重：范围校验 / 区间两位小数 / 避重 / 按钮锁定 ----------------
        print("\n== 随机皮重：提示校验、区间两位小数、避开当日已用皮重 ==")
        page.clear_button.click()
        ctx.app.processEvents()
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))

        # 1) 皮重范围未填完整：提示先填写，且不改动 tare_edit
        status_msgs.clear()
        page.split_tare_min_edit.setText("")
        page.split_tare_max_edit.setText("")
        page.tare_edit.setValue(0)
        ctx.app.processEvents()
        tare_before = page.tare_edit.value()
        page._randomize_tare()
        ctx.app.processEvents()
        check(any("请先在检斤计算器填写最小皮重和最大皮重" in m for m in status_msgs),
              "皮重范围为空时提示先填写最小/最大皮重")
        check(page.tare_edit.value() == tare_before, "范围为空时不改动 tare_edit")

        # 2) 最大皮重为 0（规范化后上限 ≤ 0）：提示最大皮重必须大于 0，不改 tare_edit
        status_msgs.clear()
        page.split_tare_min_edit.setText("0")
        page.split_tare_max_edit.setText("0")
        ctx.app.processEvents()
        page._randomize_tare()
        ctx.app.processEvents()
        check(any("最大皮重必须大于 0" in m for m in status_msgs),
              "最大皮重为 0 时提示最大皮重必须大于 0")
        check(page.tare_edit.value() == tare_before, "最大皮重为 0 时不改动 tare_edit")

        # 3) 仅填皮重范围、计算器其余字段留空：随机皮重落在 [0.5, 1.2] 且为两位小数
        page.split_tare_min_edit.setText("0.5")
        page.split_tare_max_edit.setText("1.2")
        page.calc_total_edit.setText("")
        page.calc_jin_price_edit.setText("")
        page.calc_qty_edit.setText("")
        ctx.app.processEvents()
        used_now = _used_tares()
        random_values = []
        for _ in range(10):
            page._randomize_tare()
            ctx.app.processEvents()
            t = round(page.tare_edit.value(), 2)
            random_values.append(t)
            check(0.5 - 1e-9 <= t <= 1.2 + 1e-9, "随机皮重 %.2f 落在 [0.5, 1.2]" % t)
            check(abs(t - round(t, 2)) < 1e-9, "随机皮重 %.2f 为两位小数" % t)
            check(not any(abs(x - t) < 1e-9 for x in used_now),
                  "随机皮重 %.2f 不在当日已用皮重 %s 中" % (t, used_now))
        check(len(set(random_values)) >= 1, "多次随机产生有效皮重")

        # 4) 保存一张含该皮重的单据后，再随机必须避开新的已用清单
        page._randomize_tare()
        ctx.app.processEvents()
        t1 = round(page.tare_edit.value(), 2)
        page.variety_combo.setCurrentIndex(vidx)
        page.farmer_edit.setText("避重农户")
        page.handler_edit.setText("李顺志")
        page.buyer_edit.setText("李明")
        page.gross_edit.setValue(round(30.0 + t1, 3))
        page.price_edit.setValue(2600.0)
        page._recalc()
        result = page.on_save()
        ctx.app.processEvents()
        check(isinstance(result, dict) and bool(result.get("ticket_no")),
              "避重测试单据保存成功")
        used_after = _used_tares()
        check(any(abs(x - t1) < 1e-9 for x in used_after),
              "刚保存皮重 %.2f 进入当日已用清单" % t1)
        for _ in range(10):
            page._randomize_tare()
            ctx.app.processEvents()
            t = round(page.tare_edit.value(), 2)
            check(0.5 - 1e-9 <= t <= 1.2 + 1e-9, "保存后随机皮重 %.2f 仍在区间内" % t)
            check(not any(abs(x - t) < 1e-9 for x in used_after),
                  "保存后随机皮重 %.2f 避开已用皮重清单" % t)

        page.clear_button.click()
        ctx.app.processEvents()
        check(page.random_tare_button.isEnabled() is True, "清空后随机皮重按钮恢复可用")

        # ---------------- C-05 失败路径：API 拒绝 <=0 ----------------
        print("\n== C-05 失败路径：最后一车金额 <= 0 被拒绝 ==")

        def count_neg_tickets():
            return len([t for t in ctx.api.get("/api/raw/inbound",
                                               params={"start_date": TODAY, "end_date": TODAY})
                        if t.get("farmer_name") == "负金额农户"])

        before = count_neg_tickets()
        base_payload = {
            "inbound_date": TODAY,
            "variety_id": vid,
            "farmer_name": "负金额农户",
            "gross_weight": 20.0,
            "tare_weight": 0.5,
            "unit_price": 2820.0,
            "handler": "李顺志",
            "buyer": "李明",
            "split_group": "SPLIT-NEG-ACCEPTANCE",
            "split_car_no": 2,
            "split_car_total": 2,
        }
        for bad_amount, label in ((0.0, "0"), (-0.01, "负数")):
            payload = dict(base_payload)
            payload["split_amount"] = bad_amount
            status = None
            message = ""
            try:
                ctx.api.post("/api/raw/inbound", payload)
            except ApiError as exc:
                status = exc.status
                message = exc.message or ""
            check(status in (400, 422), "split_amount=%s 被拒绝（HTTP %s）" % (label, status))
            if bad_amount == 0.0:
                check(status == 400 and "拆车金额必须大于 0" in message,
                      "split_amount=0 返回 400 且提示拆车金额必须大于 0")
            check(count_neg_tickets() == before,
                  "split_amount=%s 被拒绝后未落库" % label)

        # ---------------- C-05 失败路径：界面不展示非法拆车清单 ----------------
        print("\n== C-05 失败路径：界面最后一车金额 <= 0 不展示不可保存 ==")
        page.clear_button.click()
        ctx.app.processEvents()
        page.inbound_date.setDate(QDate.fromString(TODAY, "yyyy-MM-dd"))
        page.calc_total_edit.setText("100")
        page.calc_jin_price_edit.setText("1.41")
        ctx.app.processEvents()
        _set_manual_qty(page, "53.19")
        ctx.app.processEvents()
        neg_cars = list(page._split_cars)
        check(neg_cars == [] and page.split_table.rowCount() == 0,
              "总价款 100 时最后一车金额 <= 0，不展示拆车清单")
        hint_text = page.split_hint.text()
        check("拆车不可用" in hint_text and "总价款过低" in hint_text,
              "拆车不可用并提示总价款过低")
        errors.clear()
        page.variety_combo.setCurrentIndex(vidx)
        page.farmer_edit.setText("负金额农户")
        page.handler_edit.setText("李顺志")
        page.buyer_edit.setText("李明")
        page._fill_split_car(1)
        ctx.app.processEvents()
        check(page._split_active_index is None, "非法拆车清单不可填入数据")
        check(page._split_saved == [], "非法拆车清单没有可保存车次")
        check(count_neg_tickets() == 0, "界面拒绝后负金额农户未落库")

        # ---------------- 服务端拆车元数据一致性 ----------------
        print("\n== C-06 服务端拆车字段一致性与重复车号校验 ==")
        base_split = {
            "inbound_date": TODAY, "variety_id": vid, "farmer_name": "拆车校验农户",
            "gross_weight": 20.0, "tare_weight": 0.5, "unit_price": 2820.0,
            "handler": "李顺志", "buyer": "李明",
            "split_group": "SPLIT-VALIDATE",
            "split_car_no": 1, "split_car_total": 2, "split_amount": 54990.0,
        }
        def count_validation_tickets():
            return len([t for t in ctx.api.get("/api/raw/inbound",
                                               params={"start_date": TODAY, "end_date": TODAY})
                        if t.get("farmer_name") == "拆车校验农户"])

        before_bad = count_validation_tickets()
        st, msg = None, ""
        try:
            ctx.api.post("/api/raw/inbound", dict(base_split, split_car_total=None, split_amount=None))
        except ApiError as exc:
            st, msg = exc.status, exc.message or ""
        check(st == 400, "拆车字段缺项被拒绝（HTTP %s）" % st)
        st, msg = None, ""
        try:
            ctx.api.post("/api/raw/inbound", dict(base_split, split_amount=1.0))
        except ApiError as exc:
            st, msg = exc.status, exc.message or ""
        check(st == 400 and "标准吨价" in msg, "前序车辆金额不符合净重 × 标准吨价时被拒绝")
        st, msg = None, ""
        try:
            ctx.api.post("/api/raw/inbound", dict(base_split, split_group=saved_group,
                                                  split_car_no=2, split_car_total=2,
                                                  split_amount=100.0))
        except ApiError as exc:
            st, msg = exc.status, exc.message or ""
        check(st == 400 and "已保存" in msg, "同一拆车批次重复车号被拒绝")
        check(count_validation_tickets() == before_bad, "非法拆车请求均未落库")

        check(len(browser_calls) == 0, "全程未调用浏览器")
    finally:
        try:
            if ctx.stop_backend:
                ctx.stop_backend()
        except Exception:
            pass
        time.sleep(0.5)
        shutil.rmtree(work, ignore_errors=True)

    print("\nSPLIT ACCEPTANCE: %d passed, %d failed" % (_passed[0], len(_failures)))
    if _failures:
        print("FAILED CHECKS:")
        for item in _failures:
            print("  - " + item)
    sys.stdout.flush()
    return 0 if not _failures else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        os._exit(1)
