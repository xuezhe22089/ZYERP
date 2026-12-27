# -*- coding: utf-8 -*-
"""检斤单拆分/拆车功能测试。

覆盖：
1) 纯逻辑：整数 0.01 吨单位拆车、金额尾差、皮重随机避重、边界规则（离屏，不起后端）；
2) 桌面 UI：生成清单、填入单车后表单联动正确，逐车保存后清单保留、状态置灰；
3) 后端累计：入库明细 n 条、单号连续、raw_lots 重量/金额/均价正确、stock_ledger 记录正确；
4) 40 吨拦截：未确认返回 409 不落库，确认后落库；
5) 旧库迁移：缺列旧库 init_db 后自动补列并可写入拆分字段。

用法：
    .venv38\\Scripts\\python.exe tests\\test_split_calculator.py
"""
import os
import random
import shutil
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = "2026-12-27"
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


def free_port(start=8171, end=8195):
    for port in range(start, end):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            s.close()
    raise RuntimeError("no free port")


# ----------------------------- 纯逻辑测试 -----------------------------


def _load_split_calc():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "split_calc_under_test", os.path.join(ROOT, "desktop", "split_calc.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pure_logic():
    print("\n== 纯逻辑：拆车与皮重 ==")
    sc = _load_split_calc()

    # 40.01 吨 -> 2 车，合计精确，每车 0.01~40.00
    d = sc.build_split(40.01, 2600, 0.5, 1.2, [], rng=random.Random(1))
    check(d["n"] == 2, "40.01 吨拆为 2 车")
    ws = [c["weight"] for c in d["cars"]]
    check(abs(sum(ws) - 40.01) < 1e-9, "两车重量合计精确等于 40.01")
    check(all(0.01 - 1e-9 <= w <= 40.00 + 1e-9 for w in ws), "每车重量在 0.01~40.00 吨区间")
    check(abs(d["total_amount"] - round(40.01 * 2600, 2)) < 1e-9, "总金额 = 数量 * 吨价")
    check(abs(sum(c["amount"] for c in d["cars"]) - d["total_amount"]) < 1e-9, "各车金额合计等于总金额")

    # 105.37 吨 / 2600 元每吨（斤价 1.3）-> 3 车
    d = sc.build_split(105.37, 2600, 0.5, 1.2, [], rng=random.Random(2))
    check(d["n"] == 3, "105.37 吨拆为 3 车")
    ws = [c["weight"] for c in d["cars"]]
    check(abs(sum(ws) - 105.37) < 1e-9, "三车重量合计精确等于 105.37")
    check(all(0.01 - 1e-9 <= w <= 40.00 + 1e-9 for w in ws), "每车重量在 0.01~40.00 吨区间")
    total_amt = round(105.37 * 2600, 2)
    check(abs(d["total_amount"] - total_amt) < 1e-9, "总金额 = 105.37 * 2600")
    expect = []
    acc = 0.0
    for i, w in enumerate(ws):
        if i < len(ws) - 1:
            expect.append(round(w * 2600, 2))
        else:
            expect.append(round(total_amt - acc, 2))
        acc = round(acc + expect[-1], 2)
    for i, car in enumerate(d["cars"]):
        check(abs(car["amount"] - expect[i]) < 1e-9, "第 %d 车金额符合尾差规则" % (i + 1))

    # 恰好 80.00 吨 -> 2 车，每车 40.00
    d = sc.build_split(80.00, 2600, 0.5, 1.2, [], rng=random.Random(3))
    check(d["n"] == 2 and d["cars"][0]["weight"] == 40.0 and d["cars"][1]["weight"] == 40.0,
          "80.00 吨拆为 2 车各 40.00")

    # 40.00 吨不拆分
    d = sc.build_split(40.00, 2600, 0.5, 1.2, [], rng=random.Random(4))
    check(d["n"] == 1 and d["cars"][0]["weight"] == 40.0, "40.00 吨不拆车")

    # 400 吨 -> 10 车，每车 40.00
    d = sc.build_split(400.0, 2600, 0.5, 1.2, [], rng=random.Random(5))
    check(d["n"] == 10, "400 吨拆为 10 车")
    check(all(abs(c["weight"] - 40.0) < 1e-9 for c in d["cars"]), "400 吨边界每车 40.00")

    # 皮重范围：填反自动交换，下限 <=0 修正 0.01
    check(sc.normalize_tare_range(1.2, 0.3) == (0.3, 1.2), "皮重最小最大填反自动交换")
    check(sc.normalize_tare_range(-1.0, 0.3) == (0.01, 0.3), "皮重下限 <=0 修正为 0.01")
    check(sc.normalize_tare_range("", 1.0) is None, "皮重任一为空返回 None（皮重全 0）")

    # 最小/最大留空 -> 皮重全 0
    check(sc.gen_split_tares(3, None, 1.0, [], rng=random.Random(6)) == [0.0, 0.0, 0.0],
          "皮重范围留空时各车皮重为 0")

    # 避开同日已用皮重，同批互不重复
    used = [0.60, 0.75]
    tares = sc.gen_split_tares(5, 0.5, 1.0, used, rng=random.Random(7))
    check(len(tares) == 5, "生成 5 个皮重")
    check(all(abs(t - u) > 1e-6 for t in tares for u in used), "皮重避开同日已用皮重")
    check(len(set(round(t, 2) for t in tares)) == 5, "同批皮重互不重复")

    # 区间内可选皮重不足：达到最大尝试次数后回退为范围内随机值，不崩溃
    tares = sc.gen_split_tares(5, 0.50, 0.51, [], rng=random.Random(8))
    check(len(tares) == 5, "可选皮重不足时仍返回 5 个皮重（800 次后回退）")
    check(all(0.50 - 1e-9 <= t <= 0.51 + 1e-9 for t in tares), "回退皮重仍在范围内")

    # 随机种子压力测试：车数、区间、合计、金额合计全部成立
    # 总价款和总数量同时固定：最后一车用金额反算单价补差
    fixed_amount = 150000.00
    fixed_qty = 53.19
    d = sc.build_split(fixed_qty, 2820.0, None, None, [], rng=random.Random(7),
                       total_amount=fixed_amount)
    check(d["n"] == 2, "53.19 吨拆为 2 车")
    check(abs(sum(c["weight"] for c in d["cars"]) - fixed_qty) < 1e-9,
          "总价款和数量同时固定时重量合计不变")
    check(abs(sum(c["amount"] for c in d["cars"]) - fixed_amount) < 1e-9,
          "总价款和数量同时固定时金额合计等于总价款")
    first = d["cars"][0]
    last = d["cars"][-1]
    check(abs(first["unit_price"] - 2820.0) < 1e-9, "前车使用标准吨价")
    check(abs(first["amount"] - round(first["weight"] * 2820.0, 2)) < 1e-9,
          "前车金额按标准吨价计算")
    check(abs(last["unit_price"] - round(last["amount"] / last["weight"], 4)) < 1e-4,
          "最后一车单价按剩余金额除以净重反算")
    check(abs(last["unit_price"] - 2820.0) > 1e-4,
          "最后一车单价吸收总价款与标准吨价的尾差")

    # 20 组随机种子压测
    for seed in range(20):
        qty = 40.01 + seed * 13.7
        d = sc.build_split(qty, 2600, 0.5, 1.2, [], rng=random.Random(seed))
        ws = [c["weight"] for c in d["cars"]]
        check(abs(sum(ws) - round(qty, 3)) < 1e-9, "种子 %d 重量合计精确" % seed)
        check(all(0.01 - 1e-9 <= w <= 40.00 + 1e-9 for w in ws), "种子 %d 单车不超上限" % seed)
        check(abs(sum(c["amount"] for c in d["cars"]) - d["total_amount"]) < 1e-9,
              "种子 %d 金额合计精确" % seed)


# ----------------------------- 旧库迁移测试 -----------------------------


def test_legacy_migration(db):
    print("\n== 旧库迁移：缺列自动补齐 ==")

    legacy_work = tempfile.mkdtemp(prefix="zyerp_split_legacy_")
    old_db = Path(legacy_work) / "legacy.db"
    conn = sqlite3.connect(str(old_db))
    conn.execute(
        """CREATE TABLE weigh_tickets(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_no TEXT NOT NULL UNIQUE,
            inbound_date TEXT NOT NULL,
            variety_id INTEGER NOT NULL,
            farmer_name TEXT NOT NULL,
            gross_weight REAL NOT NULL,
            tare_weight REAL NOT NULL,
            net_weight REAL NOT NULL,
            unit_price REAL NOT NULL,
            amount REAL NOT NULL,
            remark TEXT,
            raw_lot_id INTEGER,
            created_by INTEGER,
            created_at TEXT NOT NULL)"""
    )
    conn.execute(
        "INSERT INTO weigh_tickets(ticket_no, inbound_date, variety_id, farmer_name, gross_weight, "
        "tare_weight, net_weight, unit_price, amount, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("JJ20261226-001", TODAY, 1, "旧农户", 10.5, 0.5, 10.0, 2600.0, 26000.0, "2026-12-26 08:00:00"),
    )
    conn.commit()
    conn.close()

    old_path = db.DB_PATH
    try:
        db.DB_PATH = old_db
        db.init_db()
        conn = sqlite3.connect(str(old_db))
        conn.row_factory = sqlite3.Row
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(weigh_tickets)")}
        check("split_group" in cols and "split_car_no" in cols and "split_car_total" in cols,
              "旧库迁移补齐拆分三列")
        conn.execute(
            "INSERT INTO weigh_tickets(ticket_no, inbound_date, variety_id, farmer_name, gross_weight, "
            "tare_weight, net_weight, unit_price, amount, split_group, split_car_no, split_car_total, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("JJ20261227-001", TODAY, 1, "拆车农户", 20.5, 0.5, 20.0, 2600.0, 52000.0,
             "SPLIT-TEST", 1, 3, "2026-12-27 09:00:00"),
        )
        conn.commit()
        row = conn.execute("SELECT split_group, split_car_no, split_car_total FROM weigh_tickets WHERE ticket_no=?",
                           ("JJ20261227-001",)).fetchone()
        check(row[0] == "SPLIT-TEST" and row[1] == 1 and row[2] == 3, "新拆分字段可写入并读回")
        conn.close()
    finally:
        db.DB_PATH = old_path
        shutil.rmtree(legacy_work, ignore_errors=True)


# ----------------------------- 桌面 UI + 后端测试 -----------------------------


def main():
    test_pure_logic()

    work = tempfile.mkdtemp(prefix="zyerp_split_ui_")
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

    import desktop.app as dapp
    from desktop.api_client import ApiError
    from desktop.widgets import dialogs as _dlg

    _dlg.info = lambda *a, **k: None
    _dlg.warn = lambda *a, **k: None
    _dlg.error = lambda *a, **k: None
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

        # 先放一张普通单，保证单号从 001 起、皮重集合非空
        page.fill_form(vid, "普通农户", 10.0, 0.02, 5200.0, inbound_date=TODAY,
                       handler="李顺志", buyer="李明")
        page.submit()

        # 计算器录入 105.37 吨 / 斤价 1.3（吨价 2600）
        total = round(105.37 * 2600, 2)
        page.calc_total_edit.setText(str(total))
        page.calc_jin_price_edit.setText("1.3")
        ctx.app.processEvents()

        check(page.split_section.isVisible(), "数量超过 40 吨后拆分区可见")
        check(page.split_table.rowCount() == 3, "拆分清单为 3 车，实际 %d 车" % page.split_table.rowCount())
        check(abs(page._split_ton_price - 2600.0) < 1e-6, "清单吨价为 2600 元/吨")
        cars = page._split_cars
        check(len(cars) == 3, "内部拆车数据为 3 车")

        # 逐车填入并保存
        page.variety_combo.setCurrentIndex(1)
        page.farmer_edit.setText("拆车农户")
        page.handler_edit.setText("李顺志")
        page.buyer_edit.setText("李明")

        expected_weights = [c["weight"] for c in cars]
        expected_tares = [round(c["tare"], 3) for c in cars]

        for i in range(len(cars)):
            page._fill_split_car(i)
            ctx.app.processEvents()
            gross = round(page.gross_edit.value(), 3)
            tare = round(page.tare_edit.value(), 3)
            net = round(gross - tare, 3)
            check(abs(net - expected_weights[i]) < 1e-6, "第 %d 车填入后净重 %.3f" % (i + 1, net))
            check(abs(gross - tare - expected_weights[i]) < 1e-6, "第 %d 车毛重-皮重=净重" % (i + 1))
            check(abs(page.price_edit.value() - 2600.0) < 1e-6, "第 %d 车单价同步为 2600" % (i + 1))
            check(abs(page.jin_price_edit.value() - 1.3) < 1e-6, "第 %d 车斤价同步为 1.3" % (i + 1))
            check(page.net_label.text() == ("%.2f" % expected_weights[i]), "第 %d 车净重标签正确" % (i + 1))

            page.on_save()
            ctx.app.processEvents()
            check(page._split_saved[i] is True, "第 %d 车保存后标记已保存" % (i + 1))
            check(page.split_section.isVisible(), "保存后拆车清单未丢失")
            btn = page.split_table.cellWidget(i, 5)
            check(btn.text() == "已保存" and not btn.isEnabled(), "第 %d 车按钮置灰显示已保存" % (i + 1))

        # 校验入库明细
        tickets = [t for t in ctx.api.get("/api/raw/inbound", params={"start_date": TODAY, "end_date": TODAY})
                   if t.get("farmer_name") == "拆车农户"]
        check(len(tickets) == 3, "拆车产生 3 条入库明细，实际 %d 条" % len(tickets))
        tickets.sort(key=lambda t: t["ticket_no"])
        groups = {t.get("split_group") for t in tickets}
        check(len(groups) == 1 and groups.pop() is not None, "三车属于同一拆分批次")
        car_nos = [t.get("split_car_no") for t in tickets]
        check(car_nos == [1, 2, 3], "车号 1/2/3 正确，实际 %s" % car_nos)
        check(all(t.get("split_car_total") == 3 for t in tickets), "拆分总车数记录为 3")
        check(all(t["ticket_no"].startswith("JJ20261227-") for t in tickets), "单号前缀正确")

        saved_weights = [round(t["net_weight"], 3) for t in tickets]
        check(abs(sum(saved_weights) - 105.37) < 1e-6, "三车净重合计 105.37")
        saved_amounts = [round(t["amount"], 2) for t in tickets]
        check(abs(sum(saved_amounts) - round(105.37 * 2600, 2)) < 1e-6, "三车金额合计等于总金额")
        check(all(abs(t["tare_weight"] - tr) < 1e-6 for t, tr in zip(tickets, expected_tares)),
              "入库皮重与清单一致")

        # 原粮批次累计
        lots = ctx.api.get("/api/raw/lots")
        lot = [l for l in lots if l["variety_id"] == vid and l["batch_date"] == TODAY]
        check(len(lot) == 1, "当日同品种存在一个原粮批次")
        lot = lot[0]
        # 普通单净重 9.98（毛重 10.0 - 皮重 0.02）+ 拆车 105.37 吨
        ordinary_net = round(10.0 - 0.02, 3)
        expect_qty = round(ordinary_net + 105.37, 3)
        expect_cost = round(round(ordinary_net * 5200.0, 2) + round(105.37 * 2600, 2), 2)
        check(abs(float(lot["qty_in"]) - expect_qty) < 1e-6, "批次累计入库 %.3f 吨" % expect_qty)
        check(abs(float(lot["qty_remaining"]) - expect_qty) < 1e-6, "批次剩余 %.3f 吨" % expect_qty)
        check(abs(float(lot["total_cost"]) - expect_cost) < 1e-6, "批次累计金额 %.2f" % expect_cost)
        check(abs(float(lot["avg_price"]) - round(expect_cost / expect_qty, 2)) < 0.01, "批次加权均价合理")

        # 流水记录
        ledger = ctx.api.get("/api/stock-ledger", params={"item_type": "raw"})
        split_ledger = [r for r in ledger if r.get("source_type") == "weigh_ticket"]
        check(len(split_ledger) >= 3, "流水包含拆车三车入库记录")

        # ---------------- 40 吨拦截 ----------------
        # 直接调接口：未确认 -> 409 不落库
        before = len(ctx.api.get("/api/raw/inbound", params={"start_date": TODAY, "end_date": TODAY}))
        over_payload = {
            "inbound_date": TODAY, "variety_id": vid, "farmer_name": "超限农户",
            "gross_weight": 45.5, "tare_weight": 0.5, "unit_price": 2600.0,
            "handler": "李顺志", "buyer": "李明",
        }
        blocked = False
        try:
            ctx.api.post("/api/raw/inbound", over_payload)
        except ApiError as e:
            blocked = e.status == 409 and "40 吨" in (e.message or "")
        check(blocked, "净重 45.0 吨未确认时返回 409 拦截")
        after = len(ctx.api.get("/api/raw/inbound", params={"start_date": TODAY, "end_date": TODAY}))
        check(after == before, "拦截未产生入库记录")

        # 确认后落库
        over_payload["confirm_over_40"] = True
        res = ctx.api.post("/api/raw/inbound", over_payload)
        check(bool(res.get("ticket_no")), "确认超过 40 吨后可落库")

        # 前端分支：dialogs 取消 -> 不落库
        _dlg.confirm = lambda *a, **k: False
        page.fill_form(vid, "超限农户2", 45.5, 0.5, 2600.0, inbound_date=TODAY)
        denied = page.submit()
        check(isinstance(denied, dict) and denied.get("over_40") is True, "前端识别超过 40 吨待确认")
        _dlg.confirm = lambda *a, **k: True

        import database as db
        test_legacy_migration(db)

        check(len(browser_calls) == 0, "全程未调用浏览器")
        print("\nSPLIT CALCULATOR ALL PASSED: %d checks" % _passed[0])
        sys.stdout.flush()
    finally:
        try:
            if ctx.stop_backend:
                ctx.stop_backend()
        except Exception:
            pass
        import time
        time.sleep(0.5)
        shutil.rmtree(work, ignore_errors=True)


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
