# -*- coding: utf-8 -*-
"""波次 0 基线等价性测试：生产 / 出库 / 报废申请事务链路。

全部通过 tests/audit/harness.py 的 RunningApp 在临时副本 + 临时空库 + 随机端口上运行，
不读写源码仓库 data/ 库，不依赖外部固定数据。

运行：
    $env:PYTHONIOENCODING='utf-8'; .\.venv38\Scripts\python.exe tests\audit\test_production_order_tx.py

覆盖场景：
1. 基础资料 -> 原粮入库 -> 生产保存（自动检验报告/可出库批次/原粮剩余/流水不变量）
2. 生产作废（报告拦截、报告作废后放行、原粮退回、成品冲回、重复作废无二次影响、无报告分支）
3. 生产报废（不退原粮、成品归零、流水、重复报废/作废被拒绝）
4. 出库单（手动签发报告 -> 出库 -> orders/sales/ledger/finished-lots 一致性 -> 作废冲回）
5. 报废申请（生产员提交冻结、冻结期拒出库/拒直接作废报废、驳回解冻、重新提交批准、
   自动作废检验报告、重复审批/重复申请被拒、action=void 分支）
"""
import os
import sqlite3
import sys
import traceback
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from harness import RunningApp

TODAY = date.today().isoformat()
TOL = 0.005
PASSED = []
FAILED = []


# ----------------------------- 断言与工具 -----------------------------

def check(cond, label):
    if cond:
        PASSED.append(label)
        print("  [OK] " + label)
    else:
        FAILED.append(label)
        print("  [FAIL] " + label)
    return bool(cond)


def near(a, b, tol=TOL):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def detail_of(data):
    if isinstance(data, dict):
        return str(data.get("detail", ""))
    return str(data)


def expect_ok(status, data, label):
    if status != 200:
        raise RuntimeError("%s 期望 200，实际 %s: %s" % (label, status, data))
    PASSED.append(label)
    print("  [OK] " + label)
    return data


def raw_used_for(finished_tons, rate):
    allocated = round(float(finished_tons) * 100.0 / 100.0, 3)
    return round(allocated / float(rate) + 1e-9, 2)


def full_items():
    return [
        {"line_no": i, "measured_value": "0.01", "conclusion": "合格"}
        for i in range(1, 13)
    ]


def db_rows(app, sql, params=()):
    db_path = app.work / "data" / "zyerp.db"
    conn = sqlite3.connect(str(db_path), timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


# ----------------------------- 业务请求封装 -----------------------------

def setup_base(client, tag):
    status, _, varieties = client.get("/api/raw-varieties")
    if status != 200 or not varieties:
        raise RuntimeError("获取原粮品种失败: %s %s" % (status, varieties))
    active = [v for v in varieties if v.get("active", 1)]
    variety = active[0] if active else varieties[0]
    status, _, standards = client.get("/api/standards")
    if status != 200 or not standards:
        raise RuntimeError("获取执行标准失败: %s %s" % (status, standards))
    std = None
    for s in standards:
        if "19266" in (s.get("name") or ""):
            std = s
            break
    if std is None:
        std = standards[0]
    product_name = "审计测试大米-%s" % tag
    status, _, data = client.post("/api/products", {
        "name": product_name,
        "spec_kg": 10,
        "standard": std["name"],
        "eagle_mark": True,
    })
    if status != 200:
        raise RuntimeError("创建产品失败: %s %s" % (status, data))
    status, _, products = client.get("/api/products")
    matched = [p for p in products if p["name"] == product_name]
    if not matched:
        raise RuntimeError("创建后未找到产品: %s" % product_name)
    return {
        "variety_id": variety["id"],
        "variety_name": variety["name"],
        "rate": float(variety["yield_rate"]),
        "standard": std["name"],
        "grade": std.get("quality_grade") or "优质一等",
        "product_id": matched[0]["id"],
        "product_name": product_name,
        "spec_kg": 10.0,
        "spec_jin": 20.0,
    }


def do_inbound(client, variety_id, net_tons, farmer="审计农户"):
    payload = {
        "inbound_date": TODAY,
        "variety_id": variety_id,
        "farmer_name": farmer,
        "unit_price": 5000.0,
        "handler": "审计经手人",
        "buyer": "审计买受人",
        "gross_weight": round(float(net_tons) + 0.1, 3),
        "tare_weight": 0.1,
        "confirm_duplicate_tare": True,
        "confirm_over_40": True,
    }
    status, _, data = client.post("/api/raw/inbound", payload)
    return status, data


def create_production(client, base, finished_tons, raw_lot_id=None, auto=False):
    payload = {
        "product_id": base["product_id"],
        "production_date": TODAY,
        "finished_tons": float(finished_tons),
        "standard": base["standard"],
        "quality_grade": base["grade"],
        "auto_inspection_report": bool(auto),
        "usages": [{
            "raw_variety_id": base["variety_id"],
            "raw_lot_id": raw_lot_id,
            "ratio_percent": 100.0,
        }],
    }
    status, _, data = client.post("/api/production", payload)
    return status, data


def get_raw_lot(client, lot_id):
    status, _, rows = client.get("/api/raw/lots")
    if status != 200:
        return None
    matched = [r for r in rows if r["id"] == lot_id]
    return matched[0] if matched else None


def get_finished_lot(client, lot_id):
    status, _, rows = client.get("/api/finished-lots")
    if status != 200:
        return None
    matched = [r for r in rows if r["id"] == lot_id]
    return matched[0] if matched else None


def get_finished_lots(client, only_available=False):
    path = "/api/finished-lots?only_available=1" if only_available else "/api/finished-lots"
    status, _, rows = client.get(path)
    return status, rows


def get_production_row(client, production_id):
    status, _, rows = client.get("/api/production")
    if status != 200:
        return None
    for r in rows:
        if r["id"] == production_id:
            return r
    return None


def get_order_row(client, order_id):
    status, _, rows = client.get("/api/orders")
    if status != 200:
        return None
    for r in rows:
        if r["id"] == order_id:
            return r
    return None


def get_ledger(client, query="?limit=1000"):
    status, _, rows = client.get("/api/stock-ledger" + query)
    if status != 200:
        return []
    return rows


def get_report(client, report_id):
    status, _, data = client.get("/api/inspection-reports/%d" % report_id)
    return status, data


def create_user_and_login(app, admin, username, display_name, role, password="123456"):
    status, _, data = admin.post("/api/users", {
        "username": username,
        "display_name": display_name,
        "password": password,
        "role": role,
    })
    expect_ok(status, data, "创建用户 %s(%s)" % (username, role))
    client = app.client()
    status, _, data = client.login(username, password)
    expect_ok(status, data, "用户 %s 登录" % username)
    return client


def check_invariants(app, client, tag):
    """关键表与库存流水的基线不变量（无待审批报废申请时）。"""
    status, _, raw_lots = client.get("/api/raw/lots")
    check(status == 200, "%s 不变量前置：读取原粮批次成功" % tag)
    if status != 200:
        return
    status, _, finished_lots = client.get("/api/finished-lots")
    check(status == 200, "%s 不变量前置：读取成品批次成功" % tag)
    if status != 200:
        return

    ledger_rows = db_rows(app, "SELECT item_type, item_id, direction, qty FROM stock_ledger")
    net = {}
    for row in ledger_rows:
        key = (row["item_type"], row["item_id"])
        qty = float(row["qty"] or 0)
        net[key] = net.get(key, 0.0) + (qty if row["direction"] == "in" else -qty)

    for lot in raw_lots:
        expected = float(lot["qty_in"] or 0) - float(lot["qty_used"] or 0) - float(lot["qty_scrapped"] or 0)
        check(near(expected, lot["qty_remaining"]),
              "%s 原粮批次 %s 数量恒等：入库-领用-报废=剩余" % (tag, lot["id"]))
        check(near(net.get(("raw", lot["id"]), 0.0), lot["qty_remaining"]),
              "%s 原粮批次 %s 流水净额=剩余" % (tag, lot["id"]))

    pending = db_rows(
        app,
        "SELECT target_id FROM scrap_requests WHERE request_type='production' AND status='待审批'",
    )
    pending_ids = set(int(r["target_id"]) for r in pending)
    for lot in finished_lots:
        if int(lot["production_id"]) in pending_ids:
            continue
        check(near(net.get(("finished", lot["id"]), 0.0), lot["qty_remaining"]),
              "%s 成品批次 %s 流水净额=剩余" % (tag, lot["id"]))


# ----------------------------- 场景 1 -----------------------------

def scenario_basic_production(app):
    admin = app.admin_client()
    base = setup_base(admin, "基础")
    finished = 1.0
    raw_need = raw_used_for(finished, base["rate"])

    status, data = do_inbound(admin, base["variety_id"], round(raw_need + 5.0, 2))
    data = expect_ok(status, data, "1.1 原粮入库成功")
    lot_id = data["raw_lot_id"]
    lot_before = get_raw_lot(admin, lot_id)
    check(lot_before is not None and near(lot_before["qty_in"], data["net_weight"]),
          "1.2 原粮批次入库量=检斤净重")
    check(near(lot_before["qty_remaining"], lot_before["qty_in"]) and near(lot_before["qty_used"], 0.0),
          "1.3 入库后原粮批次剩余=入库量、领用=0")

    status, prod = create_production(admin, base, finished, raw_lot_id=lot_id, auto=True)
    prod = expect_ok(status, prod, "1.4 生产保存成功")
    pid = prod["production_id"]
    flid = prod["finished_lot_id"]
    report_id = prod.get("inspection_report_id")
    report_no = prod.get("inspection_report_no")
    check(prod.get("inspection_status") == "合格", "1.5 自动报告生产返回检验状态合格")
    check(prod.get("auto_inspection_report") is True, "1.6 返回 auto_inspection_report=True")
    check(bool(report_id) and bool(report_no), "1.7 返回自动生成的检验报告 id 与编号")

    lot_after = get_raw_lot(admin, lot_id)
    check(near(lot_after["qty_remaining"], lot_before["qty_remaining"] - raw_need),
          "1.8 原粮批次剩余扣减 %.2f 吨" % raw_need)
    check(near(lot_after["qty_used"], raw_need), "1.9 原粮批次累计领用=%.2f 吨" % raw_need)

    row = get_production_row(admin, pid)
    check(row is not None and row.get("business_status") == "正常", "1.10 生产列表该记录业务状态正常")
    check(row is not None and row.get("finished_lot_id") == flid, "1.11 生产列表关联成品批次一致")
    usages = (row or {}).get("usages") or []
    check(len(usages) == 1 and usages[0].get("raw_lot_id") == lot_id,
          "1.12 生产领用明细指向指定原粮批次")
    check(len(usages) == 1 and near(usages[0].get("raw_used_tons"), raw_need)
          and near(usages[0].get("input_qty"), finished),
          "1.13 生产领用明细扣减量与成品分摊量正确")
    check(row is not None and row.get("inspection_status") == "合格", "1.14 生产列表检验状态合格")

    fl = get_finished_lot(admin, flid)
    check(fl is not None, "1.15 成品批次存在")
    check(fl is not None and near(fl["qty_in"], finished) and near(fl["qty_remaining"], finished),
          "1.16 成品批次数量=生产数量且剩余未扣减")
    check(fl is not None and fl["inspection_status"] == "合格", "1.17 成品批次检验状态合格")
    check(fl is not None and fl["lot_status"] == "正常", "1.18 成品批次业务状态正常")
    check(fl is not None and fl["shippable"] is True, "1.19 成品批次可出库 shippable=True")
    check(fl is not None and fl["latest_report_id"] == report_id
          and fl["production_id"] == pid, "1.20 成品批次关联最新报告与生产记录一致")

    status, avail_rows = get_finished_lots(admin, only_available=True)
    check(status == 200 and any(r["id"] == flid for r in avail_rows),
          "1.21 only_available=1 列表包含该可出库批次")

    status, detail = get_report(admin, report_id)
    check(status == 200, "1.22 可读取自动生成的检验报告")
    rep = (detail or {}).get("report") or {}
    items = (detail or {}).get("items") or []
    check(rep.get("report_status") == "已签发" and rep.get("result") == "合格",
          "1.23 自动报告状态已签发且结论合格")
    check(rep.get("finished_lot_id") == flid, "1.24 自动报告关联成品批次一致")
    check(len(items) == 12 and all((it.get("measured_value") or "").strip() for it in items)
          and all(it.get("conclusion") == "合格" for it in items),
          "1.25 自动报告 12 项实测值齐全且单项合格")

    check_invariants(app, admin, "1")


# ----------------------------- 场景 2 -----------------------------

def scenario_void_production(app):
    admin = app.admin_client()
    base = setup_base(admin, "生产作废")
    finished = 1.0
    raw_need = raw_used_for(finished, base["rate"])

    status, data = do_inbound(admin, base["variety_id"], round(raw_need * 3 + 3.0, 2))
    data = expect_ok(status, data, "2.1 原粮入库成功")
    lot_id = data["raw_lot_id"]
    lot_before = get_raw_lot(admin, lot_id)

    status, p1 = create_production(admin, base, finished, raw_lot_id=lot_id, auto=True)
    p1 = expect_ok(status, p1, "2.2 带自动报告生产记录保存成功")
    pid = p1["production_id"]
    flid = p1["finished_lot_id"]
    report_id = p1["inspection_report_id"]
    raw_after_p = get_raw_lot(admin, lot_id)["qty_remaining"]
    check(near(raw_after_p, lot_before["qty_remaining"] - raw_need),
          "2.3 生产后原粮剩余正确扣减")

    status, _, d = admin.post("/api/production/%d/void" % pid, {"reason": ""})
    check(status == 400 and "作废原因" in detail_of(d), "2.4 生产作废原因必填被拦截")
    status, _, d = admin.post("/api/production/%d/void" % pid, {"reason": "投料录错"})
    check(status == 400 and "未作废检验报告" in detail_of(d),
          "2.5 存在未作废检验报告时生产作废被拦截")

    status, _, d = admin.post("/api/inspection-reports/%d/void" % report_id, {"reason": "先作废报告"})
    check(status == 200 and d.get("report_status") == "已作废", "2.6 先作废检验报告成功")
    fl_after_report_void = get_finished_lot(admin, flid)
    check(fl_after_report_void["shippable"] is False
          and fl_after_report_void["inspection_status"] == "待检",
          "2.7 报告作废后成品批次转待检且不可出库")

    status, _, d = admin.post("/api/production/%d/void" % pid, {"reason": "投料录错"})
    check(status == 200 and d.get("business_status") == "已作废", "2.8 生产作废成功")
    check(d.get("batch_no") == p1.get("batch_no") and d.get("production_id") == pid,
          "2.9 生产作废响应批次与ID一致")

    lot_after_void = get_raw_lot(admin, lot_id)
    check(near(lot_after_void["qty_remaining"], lot_before["qty_remaining"]),
          "2.10 生产作废后原粮退回至生产前剩余")
    check(near(lot_after_void["qty_used"], 0.0), "2.11 生产作废后原粮累计领用归零")

    fl_after_void = get_finished_lot(admin, flid)
    check(near(fl_after_void["qty_remaining"], 0.0), "2.12 生产作废后成品批次数量归零")
    check(fl_after_void["lot_status"] == "已作废" and fl_after_void["shippable"] is False,
          "2.13 生产作废后成品批次标记已作废且禁止出库")
    check(fl_after_void["status_reason"] == "成品批次已作废，禁止检验和出库",
          "2.14 成品批次接口状态原因=已作废停用说明")
    db_fl = db_rows(app, "SELECT status_reason FROM finished_lots WHERE id=?", (flid,))
    check(len(db_fl) == 1 and db_fl[0]["status_reason"] == "投料录错",
          "2.14b 成品批次数据库保留原始作废原因")

    row = get_production_row(admin, pid)
    check(row is not None and row["business_status"] == "已作废"
          and row.get("status_reason") == "投料录错", "2.15 生产列表业务状态=已作废且记录原因")

    ledger = get_ledger(admin)
    orig_raw = [r for r in ledger if r["source_type"] == "production"
                and r["source_id"] == pid and r["change_type"] == "生产领用"]
    rev_raw = [r for r in ledger if r["source_type"] == "production_void"
               and r["source_id"] == pid and r["change_type"] == "生产领用冲回"]
    orig_fin = [r for r in ledger if r["source_type"] == "production"
                and r["source_id"] == pid and r["change_type"] == "生产入库"]
    rev_fin = [r for r in ledger if r["source_type"] == "production_void"
               and r["source_id"] == pid and r["change_type"] == "生产入库冲回"]
    check(len(orig_raw) == 1 and len(rev_raw) == 1, "2.16 生产领用与冲回流水各一条")
    check(len(rev_raw) == 1 and rev_raw[0]["item_type"] == "raw"
          and rev_raw[0]["direction"] == "in" and near(rev_raw[0]["qty"], raw_need)
          and rev_raw[0]["reversal_of_id"] == orig_raw[0]["id"],
          "2.17 原粮冲回流水数量/方向/关联原流水正确")
    check(len(orig_fin) == 1 and len(rev_fin) == 1, "2.18 生产入库与冲回流水各一条")
    check(len(rev_fin) == 1 and rev_fin[0]["item_type"] == "finished"
          and rev_fin[0]["direction"] == "out" and near(rev_fin[0]["qty"], finished)
          and rev_fin[0]["reversal_of_id"] == orig_fin[0]["id"],
          "2.19 成品冲回流水数量/方向/关联原流水正确")

    ledger_count = len(db_rows(app, "SELECT id FROM stock_ledger"))
    raw_before_dup = get_raw_lot(admin, lot_id)["qty_remaining"]
    status, _, d = admin.post("/api/production/%d/void" % pid, {"reason": "重复作废"})
    check(status == 400 and "不能作废" in detail_of(d), "2.20 重复作废生产记录被拒绝")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_before_dup),
          "2.21 重复作废后原粮剩余无变化")
    check(near(get_finished_lot(admin, flid)["qty_remaining"], 0.0),
          "2.22 重复作废后成品批次剩余仍为0")
    check(len(db_rows(app, "SELECT id FROM stock_ledger")) == ledger_count,
          "2.23 重复作废未新增库存流水")
    row_dup = get_production_row(admin, pid)
    check(row_dup is not None and row_dup["business_status"] == "已作废",
          "2.24 重复作废后生产业务状态保持已作废")

    # 无检验报告的生产记录可直接作废（待检分支）
    finished2 = 0.5
    raw_need2 = raw_used_for(finished2, base["rate"])
    status, p2 = create_production(admin, base, finished2, raw_lot_id=lot_id, auto=False)
    p2 = expect_ok(status, p2, "2.25 无报告生产记录保存成功")
    check(p2.get("inspection_status") == "待检", "2.26 未勾选自动报告时检验状态为待检")
    pid2 = p2["production_id"]
    flid2 = p2["finished_lot_id"]
    raw_before_p2_void = get_raw_lot(admin, lot_id)["qty_remaining"]
    status, _, d = admin.post("/api/production/%d/void" % pid2, {"reason": "无报告作废"})
    check(status == 200 and d.get("business_status") == "已作废", "2.27 无报告生产记录直接作废成功")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_before_p2_void + raw_need2),
          "2.28 无报告生产作废同样退回原粮")
    fl2 = get_finished_lot(admin, flid2)
    check(fl2["lot_status"] == "已作废" and near(fl2["qty_remaining"], 0.0)
          and fl2["shippable"] is False, "2.29 无报告生产作废后成品批次归零停用")
    ledger2 = get_ledger(admin)
    check(len([r for r in ledger2 if r["source_type"] == "production_void"
               and r["source_id"] == pid2 and r["change_type"] == "生产领用冲回"]) == 1
          and len([r for r in ledger2 if r["source_type"] == "production_void"
                   and r["source_id"] == pid2 and r["change_type"] == "生产入库冲回"]) == 1,
          "2.30 无报告生产作废写入两条冲回流水")

    check_invariants(app, admin, "2")


# ----------------------------- 场景 3 -----------------------------

def scenario_scrap_production(app):
    admin = app.admin_client()
    base = setup_base(admin, "生产报废")
    finished = 1.0
    raw_need = raw_used_for(finished, base["rate"])

    status, data = do_inbound(admin, base["variety_id"], round(raw_need + 5.0, 2))
    data = expect_ok(status, data, "3.1 原粮入库成功")
    lot_id = data["raw_lot_id"]

    status, p1 = create_production(admin, base, finished, raw_lot_id=lot_id, auto=True)
    p1 = expect_ok(status, p1, "3.2 带自动报告生产记录保存成功")
    pid = p1["production_id"]
    flid = p1["finished_lot_id"]
    report_id = p1["inspection_report_id"]
    raw_after_p = get_raw_lot(admin, lot_id)["qty_remaining"]
    lot_before_scrap = get_raw_lot(admin, lot_id)

    status, _, d = admin.post("/api/production/%d/scrap" % pid, {"reason": ""})
    check(status == 400 and "报废原因" in detail_of(d), "3.3 生产报废原因必填被拦截")
    status, _, d = admin.post("/api/production/%d/scrap" % pid, {"reason": "过期报废"})
    check(status == 400 and "未作废检验报告" in detail_of(d),
          "3.4 存在未作废检验报告时生产报废被拦截")
    check(near(get_finished_lot(admin, flid)["qty_remaining"], finished),
          "3.5 报废被拦截后成品库存未变化")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_after_p),
          "3.6 报废被拦截后原粮库存未变化")

    status, _, d = admin.post("/api/inspection-reports/%d/void" % report_id, {"reason": "报废前作废报告"})
    check(status == 200 and d.get("report_status") == "已作废", "3.7 报废前作废检验报告成功")

    status, _, d = admin.post("/api/production/%d/scrap" % pid, {"reason": "过期报废"})
    check(status == 200 and d.get("business_status") == "已报废", "3.8 生产报废成功")
    check(near(d.get("scrapped_qty"), finished), "3.9 生产报废响应扣减数量=成品数量")

    lot_after_scrap = get_raw_lot(admin, lot_id)
    check(near(lot_after_scrap["qty_remaining"], raw_after_p),
          "3.10 生产报废不退回原粮，原粮剩余不变")
    check(near(lot_after_scrap["qty_used"], lot_before_scrap["qty_used"]),
          "3.11 生产报废不改变原粮累计领用")
    check(near(lot_after_scrap["qty_in"] - lot_after_scrap["qty_used"] - lot_after_scrap["qty_scrapped"],
               lot_after_scrap["qty_remaining"]), "3.12 生产报废后原粮批次数量恒等")

    fl = get_finished_lot(admin, flid)
    check(fl["lot_status"] == "已报废" and near(fl["qty_remaining"], 0.0)
          and fl["shippable"] is False, "3.13 生产报废后成品批次已报废、剩余归零且禁止出库")
    check(fl["status_reason"] == "成品批次已报废，禁止检验和出库",
          "3.14 成品批次接口状态原因=已报废停用说明")
    db_fl = db_rows(app, "SELECT status_reason FROM finished_lots WHERE id=?", (flid,))
    check(len(db_fl) == 1 and db_fl[0]["status_reason"] == "过期报废",
          "3.14b 成品批次数据库保留原始报废原因")

    row = get_production_row(admin, pid)
    check(row is not None and row["business_status"] == "已报废"
          and row.get("status_reason") == "过期报废", "3.15 生产列表业务状态=已报废")

    ledger = get_ledger(admin)
    scrap_rows = [r for r in ledger if r["source_type"] == "production_scrap"
                  and r["source_id"] == pid and r["change_type"] == "生产报废"]
    check(len(scrap_rows) == 1 and scrap_rows[0]["item_type"] == "finished"
          and scrap_rows[0]["direction"] == "out" and near(scrap_rows[0]["qty"], finished),
          "3.16 生产报废流水一条且数量/方向正确")
    check(not any(r["source_type"] == "production_void" and r["source_id"] == pid for r in ledger),
          "3.17 生产报废未产生任何作废冲回流水")
    check(not any(r["source_type"] == "production" and r["source_id"] == pid
                  and r["change_type"] == "生产领用冲回" for r in ledger),
          "3.18 生产报废未冲回原粮领用流水")

    ledger_count = len(db_rows(app, "SELECT id FROM stock_ledger"))
    status, _, d = admin.post("/api/production/%d/scrap" % pid, {"reason": "重复报废"})
    check(status == 400 and "不能报废" in detail_of(d), "3.19 重复报废被拒绝")
    status, _, d = admin.post("/api/production/%d/void" % pid, {"reason": "已报废再作废"})
    check(status == 400 and "不能作废" in detail_of(d), "3.20 已报废记录不能再作废")
    check(near(get_finished_lot(admin, flid)["qty_remaining"], 0.0),
          "3.21 重复操作后成品剩余仍为0")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_after_p),
          "3.22 重复操作后原粮剩余不变")
    check(len(db_rows(app, "SELECT id FROM stock_ledger")) == ledger_count,
          "3.23 重复报废/作废未新增库存流水")
    row2 = get_production_row(admin, pid)
    check(row2 is not None and row2["business_status"] == "已报废",
          "3.24 重复操作后生产业务状态保持已报废")

    check_invariants(app, admin, "3")


# ----------------------------- 场景 4 -----------------------------

def scenario_order_flow(app):
    admin = app.admin_client()
    out_client = create_user_and_login(app, admin, "out1", "出库员", "出库员")
    prod_client = create_user_and_login(app, admin, "prod1", "生产员", "生产员")

    base = setup_base(admin, "出库")
    finished = 1.0
    raw_need = raw_used_for(finished, base["rate"])
    status, data = do_inbound(admin, base["variety_id"], round(raw_need + 5.0, 2))
    data = expect_ok(status, data, "4.1 原粮入库成功")
    lot_id = data["raw_lot_id"]

    status, p1 = create_production(admin, base, finished, raw_lot_id=lot_id, auto=False)
    p1 = expect_ok(status, p1, "4.2 待检生产记录保存成功")
    pid = p1["production_id"]
    flid = p1["finished_lot_id"]
    check(p1.get("inspection_status") == "待检", "4.3 新建生产默认检验状态待检")

    # 按 inspection_api 现有契约手动签发合格报告，使批次可出库
    status, _, report = admin.post("/api/inspection-reports", {
        "finished_lot_id": flid,
        "action": "sign",
        "items": full_items(),
    })
    report = expect_ok(status, report, "4.4 手动签发检验报告成功")
    report_id = report["id"]
    report_no = report["report_no"]
    check(report.get("report_status") == "已签发" and report.get("result") == "合格",
          "4.5 手动报告已签发且结论合格")
    fl_before = get_finished_lot(admin, flid)
    check(fl_before["inspection_status"] == "合格" and fl_before["shippable"] is True
          and fl_before["latest_report_id"] == report_id,
          "4.6 签发后成品批次合格、可出库且关联最新报告")

    bags = 2
    unit_price = 12.5
    expected_weight = round(base["spec_jin"] * bags / 2000.0, 3)
    expected_amount = round(base["spec_jin"] * bags * unit_price, 2)
    status, _, order = admin.post("/api/orders", {
        "sales_region": "黑龙江省",
        "customer_name": "审计出库客户",
        "order_date": TODAY,
        "contact": "张三",
        "phone": "13800000000",
        "remark": "审计出库",
        "items": [{
            "finished_lot_id": flid,
            "bags": bags,
            "unit_price": unit_price,
        }],
    })
    order = expect_ok(status, order, "4.7 创建出库单成功")
    oid = order["id"]
    order_no = order["order_no"]
    check(bool(order_no), "4.8 出库单生成单号")
    check(near(order.get("total_weight"), expected_weight), "4.9 出库单总重量正确")
    check(near(order.get("total_amount"), expected_amount), "4.10 出库单总金额正确")
    order_items = order.get("items") or []
    check(len(order_items) == 1, "4.11 出库单明细一行")
    if len(order_items) == 1:
        item = order_items[0]
        check(item["finished_lot_id"] == flid and item["batch_no"] == p1["batch_no"],
              "4.12 出库单明细关联成品批次/批号一致")
        check(near(item["weight_tons"], expected_weight) and near(item["amount"], expected_amount),
              "4.13 出库单明细重量/金额正确")
        check(item.get("inspection_report_id") == report_id,
              "4.14 出库单明细绑定签发的检验报告")
    check(order.get("report_nos") == [report_no], "4.15 出库单返回关联报告编号")

    status, _, orders = admin.get("/api/orders")
    check(status == 200, "4.16 可读取出库单列表")
    ord_row = [o for o in orders if o["id"] == oid]
    check(len(ord_row) == 1 and int(ord_row[0]["voided"]) == 0
          and ord_row[0]["order_no"] == order_no, "4.17 出库单列表包含该单且未作废")
    check(len(ord_row) == 1 and len(ord_row[0].get("items") or []) == 1
          and ord_row[0]["items"][0]["finished_lot_id"] == flid,
          "4.18 出库单列表明细与创建响应一致")

    status, _, detail = admin.get("/api/orders/%d" % oid)
    check(status == 200 and detail.get("id") == oid and detail.get("order_no") == order_no,
          "4.19 出库单详情接口返回正确单据")
    check(near(detail.get("total_weight"), expected_weight)
          and near(detail.get("total_amount"), expected_amount)
          and detail.get("customer_name") == "审计出库客户",
          "4.20 出库单详情字段一致")

    status, _, sales = admin.get("/api/sales")
    check(status == 200, "4.21 可读取销售记录")
    sales_rows = [s for s in sales if s.get("order_id") == oid]
    check(len(sales_rows) == 1, "4.22 销售记录新增一条")
    if len(sales_rows) == 1:
        srow = sales_rows[0]
        check(srow["finished_lot_id"] == flid and near(srow["bags"], bags)
              and int(srow.get("voided") or 0) == 0, "4.23 销售记录批次/袋数/有效状态正确")
        check(srow.get("order_no") == order_no and srow.get("report_no") == report_no,
              "4.24 销售记录关联单号与报告编号")

    ledger = get_ledger(admin, "?item_type=finished&limit=1000")
    ship_rows = [r for r in ledger if r["source_type"] == "order"
                 and r["source_id"] == oid and r["change_type"] == "销售出库"]
    check(len(ship_rows) == 1, "4.25 成品流水新增销售出库一条")
    orig_ship_id = None
    if len(ship_rows) == 1:
        ship = ship_rows[0]
        orig_ship_id = ship["id"]
        check(ship["item_id"] == flid and ship["direction"] == "out"
              and near(ship["qty"], expected_weight) and ship["source_no"] == order_no,
              "4.26 销售出库流水批次/方向/数量/单号正确")

    fl_after = get_finished_lot(admin, flid)
    check(near(fl_after["qty_remaining"], fl_before["qty_remaining"] - expected_weight),
          "4.27 出库后成品批次剩余正确扣减")
    check(near(fl_after["qty_remaining"], fl_after["qty_in"] - expected_weight),
          "4.28 成品批次剩余=入库-本次出库")
    check(fl_after["lot_status"] == "正常" and fl_after["shippable"] is True,
          "4.29 出库后成品批次仍正常且可出库")

    # 角色边界
    status, _, d = prod_client.post("/api/orders", {
        "sales_region": "黑龙江省", "customer_name": "越权客户", "order_date": TODAY,
        "items": [{"finished_lot_id": flid, "bags": 1, "unit_price": 12.5}],
    })
    check(status == 403, "4.30 生产员不能创建出库单")
    status, _, d = out_client.post("/api/orders/%d/void" % oid, {"reason": "越权"})
    check(status == 403, "4.31 出库员不能作废出库单")

    status, _, d = admin.post("/api/orders/%d/void" % oid, {"reason": ""})
    check(status == 400 and "作废原因" in detail_of(d), "4.32 出库单作废原因必填被拦截")
    fl_check = get_finished_lot(admin, flid)
    check(near(fl_check["qty_remaining"], fl_after["qty_remaining"]),
          "4.33 作废被拦截后成品库存不变")

    status, _, d = admin.post("/api/orders/%d/void" % oid, {"reason": "客户取消"})
    check(status == 200 and d.get("voided") == 1, "4.34 出库单作废成功")
    check(d.get("order_no") == order_no, "4.35 出库单作废响应单号一致")

    fl_voided = get_finished_lot(admin, flid)
    check(near(fl_voided["qty_remaining"], fl_before["qty_remaining"]),
          "4.36 出库单作废后成品库存退回出库前")
    check(near(fl_voided["qty_remaining"], fl_voided["qty_in"]),
          "4.37 出库单作废后成品剩余=入库量")
    check(fl_voided["lot_status"] == "正常" and fl_voided["shippable"] is True,
          "4.38 出库单作废后成品批次仍正常可出库")

    ord_voided = get_order_row(admin, oid)
    check(ord_voided is not None and int(ord_voided["voided"]) == 1
          and ord_voided["void_reason"] == "客户取消"
          and bool(ord_voided.get("voided_at"))
          and ord_voided.get("voided_by_name") == "admin",
          "4.39 出库单列表保留作废记录及原因/时间/操作人")
    db_order = db_rows(app, "SELECT * FROM orders WHERE id=?", (oid,))
    check(len(db_order) == 1 and int(db_order[0]["voided"]) == 1
          and db_order[0]["void_reason"] == "客户取消",
          "4.40 数据库 orders.voided/void_reason 同步")
    db_sales = db_rows(app, "SELECT * FROM sales_records WHERE order_id=?", (oid,))
    check(len(db_sales) == 1 and int(db_sales[0]["voided"]) == 1
          and db_sales[0]["void_reason"] == "客户取消"
          and bool(db_sales[0]["voided_at"]),
          "4.41 数据库 sales_records 同步作废")
    status, _, sales_after = admin.get("/api/sales")
    check(status == 200 and all(s.get("order_id") != oid for s in sales_after),
          "4.42 作废后有效销售列表不再包含该销售记录")
    status, _, d = admin.get("/api/orders/%d" % oid)
    check(status == 400 and "已作废" in detail_of(d), "4.43 已作废出库单详情接口拒绝打开")

    ledger_after = get_ledger(admin, "?item_type=finished&limit=1000")
    rev_rows = [r for r in ledger_after if r["source_type"] == "order_void"
                and r["source_id"] == oid and r["change_type"] == "销售出库冲回"]
    check(len(rev_rows) == 1, "4.44 成品流水新增销售出库冲回一条")
    if len(rev_rows) == 1:
        rev = rev_rows[0]
        check(rev["item_id"] == flid and rev["direction"] == "in"
              and near(rev["qty"], expected_weight) and rev["source_no"] == order_no
              and rev["reversal_of_id"] == orig_ship_id,
              "4.45 销售出库冲回流水批次/方向/数量/关联原流水正确")

    status, detail = get_report(admin, report_id)
    rep = (detail or {}).get("report") or {}
    shipping = (detail or {}).get("shipping") or []
    check(status == 200 and rep.get("shipped") is False
          and all(s.get("order_id") != oid for s in shipping),
          "4.46 出库单作废后检验报告解除出库锁定")

    ledger_count = len(db_rows(app, "SELECT id FROM stock_ledger"))
    status, _, d = admin.post("/api/orders/%d/void" % oid, {"reason": "重复作废"})
    check(status == 400 and "已作废" in detail_of(d), "4.47 重复作废出库单被拒绝")
    check(near(get_finished_lot(admin, flid)["qty_remaining"], fl_before["qty_remaining"]),
          "4.48 重复作废后成品库存无二次退回")
    check(len(db_rows(app, "SELECT id FROM stock_ledger")) == ledger_count,
          "4.49 重复作废未新增库存流水")
    check(int(get_order_row(admin, oid)["voided"]) == 1,
          "4.50 重复作废后订单作废标记保持")

    check_invariants(app, admin, "4")


# ----------------------------- 场景 5 -----------------------------

def scenario_scrap_request_flow(app):
    admin = app.admin_client()
    prod = create_user_and_login(app, admin, "prod1", "生产员", "生产员")
    out = create_user_and_login(app, admin, "out1", "出库员", "出库员")

    base = setup_base(admin, "报废申请")
    finished = 1.0
    raw_need = raw_used_for(finished, base["rate"])
    status, data = do_inbound(admin, base["variety_id"], round(raw_need * 2 + 5.0, 2))
    data = expect_ok(status, data, "5.1 原粮入库成功")
    lot_id = data["raw_lot_id"]

    status, pa = create_production(admin, base, finished, raw_lot_id=lot_id, auto=True)
    pa = expect_ok(status, pa, "5.2 生产记录 A（自动报告）保存成功")
    pid_a, flid_a = pa["production_id"], pa["finished_lot_id"]
    report_id_a, report_no_a = pa["inspection_report_id"], pa["inspection_report_no"]

    status, pb = create_production(admin, base, finished, raw_lot_id=lot_id, auto=True)
    pb = expect_ok(status, pb, "5.3 生产记录 B（自动报告）保存成功")
    pid_b, flid_b = pb["production_id"], pb["finished_lot_id"]
    report_id_b, report_no_b = pb["inspection_report_id"], pb["inspection_report_no"]
    raw_after_both = get_raw_lot(admin, lot_id)["qty_remaining"]
    check(near(raw_after_both, data["net_weight"] - raw_need * 2),
          "5.4 两条生产后原粮剩余正确")

    fl_a_before = get_finished_lot(admin, flid_a)
    check(near(fl_a_before["qty_remaining"], finished) and fl_a_before["shippable"] is True,
          "5.5 申请前成品批次 A 库存完整且可出库")

    # 管理员不能代生产员提交生产报废申请
    status, _, d = admin.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "越权",
    })
    check(status == 403, "5.6 管理员不能创建生产报废申请（需生产员）")

    status, _, req = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "成品过期",
    })
    req = expect_ok(status, req, "5.7 生产员提交生产报废申请成功")
    req_id = req["id"]
    check(req.get("status") == "待审批" and req.get("request_type") == "production"
          and req.get("action") == "scrap", "5.8 申请初始状态待审批、类型/动作正确")
    check(req.get("request_type_label") == "生产记录报废", "5.9 申请类型标签=生产记录报废")
    check(near(req.get("frozen_qty"), finished), "5.10 申请记录冻结数量=成品剩余")
    target = req.get("target") or {}
    check(target.get("kind") == "production" and target.get("id") == pid_a
          and target.get("batch_no") == pa["batch_no"], "5.11 申请目标关联生产记录正确")
    check(near(target.get("qty_remaining"), 0.0) and near(target.get("frozen_qty"), finished),
          "5.12 申请后目标成品批次剩余被冻结为0、冻结核对一致")
    check(target.get("unvoided_report_count") == 1
          and target.get("unvoided_report_nos") == [report_no_a],
          "5.13 申请详情列出未作废检验报告")
    check(req.get("applicant_username") == "prod1" and req.get("applicant_role") == "生产员",
          "5.14 申请记录申请人信息正确")

    fl_a_frozen = get_finished_lot(admin, flid_a)
    check(near(fl_a_frozen["qty_remaining"], 0.0), "5.15 冻结期间成品批次 qty_remaining=0")
    check(fl_a_frozen["lot_status"] == "正常", "5.16 冻结期间成品批次业务状态仍为正常")

    status, _, pending_list = admin.get("/api/scrap-requests?status=%E5%BE%85%E5%AE%A1%E6%89%B9")
    check(status == 200 and any(r["id"] == req_id for r in pending_list),
          "5.17 管理员待审批列表包含该申请")
    status, _, detail = admin.get("/api/scrap-requests/%d" % req_id)
    check(status == 200 and detail.get("id") == req_id and detail.get("status") == "待审批",
          "5.18 申请详情接口返回待审批状态")
    status, _, mine = prod.get("/api/scrap-requests/mine")
    check(status == 200 and any(r["id"] == req_id for r in mine),
          "5.19 生产员我的申请列表包含该申请")

    status, _, d = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "重复申请",
    })
    check(status == 400 and "已有待审批" in detail_of(d), "5.20 重复提交待审批申请被拒绝")

    # 冻结期间新建出库单被拒绝
    status, _, d = out.post("/api/orders", {
        "sales_region": "黑龙江省", "customer_name": "冻结期客户", "order_date": TODAY,
        "items": [{"finished_lot_id": flid_a, "bags": 1, "unit_price": 12.5}],
    })
    check(status == 400 and "冻结" in detail_of(d), "5.21 冻结期间新建出库单被拒绝")
    status, _, orders_now = admin.get("/api/orders")
    check(status == 200 and len(orders_now) == 0, "5.22 冻结期出库被拒后未生成出库单")

    # 冻结期间管理员不能直接作废/报废该生产记录
    status, _, d = admin.post("/api/production/%d/void" % pid_a, {"reason": "测试"})
    check(status == 400 and "待审批" in detail_of(d), "5.23 有待审批申请时直接作废生产被拒绝")
    status, _, d = admin.post("/api/production/%d/scrap" % pid_a, {"reason": "测试"})
    check(status == 400 and "待审批" in detail_of(d), "5.24 有待审批申请时直接报废生产被拒绝")
    row_a = get_production_row(admin, pid_a)
    check(row_a is not None and row_a["business_status"] == "正常",
          "5.25 冻结期间生产记录业务状态仍正常")

    # 驳回解冻
    status, _, d = admin.post("/api/scrap-requests/%d/reject" % req_id, {"reason": ""})
    check(status == 400 and "驳回" in detail_of(d), "5.26 驳回原因必填被拦截")
    status, _, rejected = admin.post("/api/scrap-requests/%d/reject" % req_id, {"reason": "资料不全"})
    rejected = expect_ok(status, rejected, "5.27 驳回报废申请成功")
    check(near(rejected.get("restored_qty"), finished), "5.28 驳回响应解冻数量=冻结数量")
    check(rejected["request"]["status"] == "已驳回"
          and rejected["request"]["review_reason"] == "资料不全",
          "5.29 申请状态=已驳回且记录驳回原因")

    fl_a_restored = get_finished_lot(admin, flid_a)
    check(near(fl_a_restored["qty_remaining"], finished), "5.30 驳回后成品批次库存解冻恢复")
    check(fl_a_restored["lot_status"] == "正常" and fl_a_restored["shippable"] is True,
          "5.31 驳回后成品批次正常且可出库")
    status, rep_detail = get_report(admin, report_id_a)
    check(status == 200 and rep_detail["report"]["report_status"] == "已签发",
          "5.32 驳回后检验报告仍保持已签发")

    status, _, d = admin.post("/api/scrap-requests/%d/approve" % req_id)
    check(status == 400 and "不能重复审批" in detail_of(d), "5.33 已驳回申请不能再批准")
    status, _, d = admin.post("/api/scrap-requests/%d/reject" % req_id, {"reason": "重复驳回"})
    check(status == 400 and "不能重复审批" in detail_of(d), "5.34 已驳回申请不能重复驳回")
    check(near(get_finished_lot(admin, flid_a)["qty_remaining"], finished),
          "5.35 重复审批被拒后成品库存保持解冻状态")

    # 重新提交并批准
    status, _, req2 = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "成品过期",
    })
    req2 = expect_ok(status, req2, "5.36 驳回后重新提交报废申请成功")
    req2_id = req2["id"]
    check(req2_id != req_id and req2.get("status") == "待审批"
          and near(req2.get("frozen_qty"), finished), "5.37 新申请待审批且冻结数量正确")
    status, _, d = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "再次重复",
    })
    check(status == 400 and "已有待审批" in detail_of(d), "5.38 新待审批期间再次提交被拒绝")
    check(near(get_finished_lot(admin, flid_a)["qty_remaining"], 0.0),
          "5.39 重新提交后成品库存再次冻结为0")

    status, _, approved = admin.post("/api/scrap-requests/%d/approve" % req2_id)
    approved = expect_ok(status, approved, "5.40 管理员批准生产报废申请成功")
    result = approved.get("result") or {}
    req_after = approved.get("request") or {}
    check(approved.get("ok") is True and result.get("business_status") == "已报废",
          "5.41 批准后执行生产报废，业务状态=已报废")
    check(near(result.get("scrapped_qty"), finished), "5.42 批准报废扣减数量=冻结数量")
    check(result.get("auto_voided_reports") == [report_no_a],
          "5.43 批准时自动作废该批次检验报告并返回编号")
    check(req_after.get("status") == "已批准" and req_after.get("review_reason") == "同意"
          and bool(req_after.get("reviewed_at")), "5.44 申请状态=已批准并记录审核信息")
    check((req_after.get("target") or {}).get("lot_status") == "已报废"
          and near((req_after.get("target") or {}).get("qty_remaining"), 0.0),
          "5.45 申请详情目标成品批次标记已报废且剩余为0")
    check(near(req_after.get("frozen_qty"), finished), "5.46 申请记录冻结数量保持")

    status, rep_detail = get_report(admin, report_id_a)
    rep_a = (rep_detail or {}).get("report") or {}
    check(status == 200 and rep_a.get("report_status") == "已作废",
          "5.47 批准后检验报告状态=已作废")
    void_reason_a = rep_a.get("void_reason") or ""
    check("自动作废" in void_reason_a and ("#%d" % req2_id) in void_reason_a,
          "5.48 自动作废原因包含申请编号")
    check(bool(rep_a.get("voided_at")) and rep_a.get("voided_by_name") == "admin"
          and rep_a.get("shipped") is False, "5.49 自动作废记录时间/操作人且未出库")

    fl_a_final = get_finished_lot(admin, flid_a)
    check(fl_a_final["lot_status"] == "已报废" and near(fl_a_final["qty_remaining"], 0.0)
          and fl_a_final["shippable"] is False, "5.50 批准后成品批次已报废、归零且禁止出库")
    check(fl_a_final["status_reason"] == "成品批次已报废，禁止检验和出库",
          "5.51 成品批次接口状态原因=已报废停用说明")
    db_fl_a = db_rows(app, "SELECT status_reason FROM finished_lots WHERE id=?", (flid_a,))
    check(len(db_fl_a) == 1 and db_fl_a[0]["status_reason"] == "成品过期",
          "5.51b 成品批次数据库保留申请原因")
    check(fl_a_final["inspection_status"] == "待检", "5.52 报告自动作废后成品批次检验状态回待检")
    check(fl_a_final["latest_report_id"] is None, "5.53 报告自动作废后成品批次不再关联报告")

    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_after_both),
          "5.54 批准生产报废不退原粮，原粮剩余不变")
    row_a_final = get_production_row(admin, pid_a)
    check(row_a_final is not None and row_a_final["business_status"] == "已报废",
          "5.55 生产列表记录业务状态=已报废")

    status, _, d = admin.post("/api/scrap-requests/%d/approve" % req2_id)
    check(status == 400 and "不能重复审批" in detail_of(d), "5.56 已批准申请不能重复审批")
    status, _, d = admin.post("/api/scrap-requests/%d/reject" % req2_id, {"reason": "重复"})
    check(status == 400 and "不能重复审批" in detail_of(d), "5.57 已批准申请不能驳回")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_after_both)
          and near(get_finished_lot(admin, flid_a)["qty_remaining"], 0.0),
          "5.58 重复审批被拒后库存状态无变化")

    status, _, d = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": pid_a, "reason": "再次申请",
    })
    check(status == 400 and "已报废" in detail_of(d) and "不能申请处理" in detail_of(d),
          "5.59 已报废生产记录不能再次申请处理")

    # action=void 分支：批准后执行生产作废、退回原粮并自动作废报告
    status, _, req_void = prod.post("/api/scrap-requests", {
        "request_type": "production", "action": "void", "target_id": pid_b, "reason": "录入错误",
    })
    req_void = expect_ok(status, req_void, "5.60 生产员提交生产作废申请(action=void)成功")
    req_void_id = req_void["id"]
    check(req_void.get("action") == "void" and req_void.get("request_type_label") == "录入错误作废",
          "5.61 action=void 申请标签=录入错误作废")
    check(near(req_void.get("frozen_qty"), finished)
          and (req_void.get("target") or {}).get("action") == "void",
          "5.62 action=void 申请冻结成品库存且目标动作正确")
    check(near(get_finished_lot(admin, flid_b)["qty_remaining"], 0.0),
          "5.63 action=void 申请冻结成品批次库存为0")

    status, _, approved_void = admin.post("/api/scrap-requests/%d/approve" % req_void_id)
    approved_void = expect_ok(status, approved_void, "5.64 管理员批准生产作废申请成功")
    result_v = approved_void.get("result") or {}
    check(result_v.get("business_status") == "已作废", "5.65 批准后执行生产作废，业务状态=已作废")
    check(result_v.get("auto_voided_reports") == [report_no_b],
          "5.66 批准作废时自动作废检验报告并返回编号")
    check((approved_void.get("request") or {}).get("status") == "已批准",
          "5.67 action=void 申请状态=已批准")

    status, rep_detail = get_report(admin, report_id_b)
    rep_b = (rep_detail or {}).get("report") or {}
    check(status == 200 and rep_b.get("report_status") == "已作废",
          "5.68 action=void 批准后检验报告已作废")
    fl_b_final = get_finished_lot(admin, flid_b)
    check(fl_b_final["lot_status"] == "已作废" and near(fl_b_final["qty_remaining"], 0.0)
          and fl_b_final["shippable"] is False, "5.69 action=void 批准后成品批次已作废、归零")
    check(near(get_raw_lot(admin, lot_id)["qty_remaining"], raw_after_both + raw_need),
          "5.70 action=void 批准后原粮退回 %.2f 吨" % raw_need)
    row_b_final = get_production_row(admin, pid_b)
    check(row_b_final is not None and row_b_final["business_status"] == "已作废",
          "5.71 action=void 批准后生产列表业务状态=已作废")

    ledger = get_ledger(admin)
    rev_b_raw = [r for r in ledger if r["source_type"] == "production_void"
                 and r["source_id"] == pid_b and r["change_type"] == "生产领用冲回"]
    rev_b_fin = [r for r in ledger if r["source_type"] == "production_void"
                 and r["source_id"] == pid_b and r["change_type"] == "生产入库冲回"]
    orig_b_fin = [r for r in ledger if r["source_type"] == "production"
                  and r["source_id"] == pid_b and r["change_type"] == "生产入库"]
    check(len(rev_b_raw) == 1 and near(rev_b_raw[0]["qty"], raw_need)
          and rev_b_raw[0]["direction"] == "in", "5.72 action=void 批准写入原粮冲回流水")
    check(len(rev_b_fin) == 1 and near(rev_b_fin[0]["qty"], finished)
          and len(orig_b_fin) == 1
          and rev_b_fin[0]["reversal_of_id"] == orig_b_fin[0]["id"],
          "5.73 action=void 批准写入成品冲回流水并关联原入库流水")

    status, _, d = admin.post("/api/scrap-requests/%d/approve" % req_void_id)
    check(status == 400 and "不能重复审批" in detail_of(d), "5.74 action=void 申请不能重复审批")

    db_reqs = db_rows(
        app,
        "SELECT id, status, frozen_qty, review_reason FROM scrap_requests WHERE id IN (?, ?, ?) ORDER BY id",
        (req_id, req2_id, req_void_id),
    )
    status_map = dict((r["id"], r["status"]) for r in db_reqs)
    check(status_map.get(req_id) == "已驳回" and status_map.get(req2_id) == "已批准"
          and status_map.get(req_void_id) == "已批准",
          "5.75 数据库 scrap_requests 状态与接口一致")

    check_invariants(app, admin, "5")


# ----------------------------- 入口 -----------------------------

SCENARIOS = [
    ("场景 1 基础数据/入库/生产保存与报告", scenario_basic_production),
    ("场景 2 生产作废", scenario_void_production),
    ("场景 3 生产报废", scenario_scrap_production),
    ("场景 4 出库单与作废", scenario_order_flow),
    ("场景 5 报废申请冻结/驳回/审批", scenario_scrap_request_flow),
]


def main():
    print("ZYERP 生产/出库/报废申请事务基线测试（日期 %s）" % TODAY)
    errors = []
    for name, fn in SCENARIOS:
        print("\n=== %s ===" % name)
        try:
            with RunningApp() as app:
                fn(app)
        except Exception as exc:
            errors.append((name, repr(exc)))
            print("  [ERROR] %s: %r" % (name, exc))
            traceback.print_exc()

    print("\n========== 汇总 ==========")
    print("场景数: %d" % len(SCENARIOS))
    print("通过断言: %d" % len(PASSED))
    print("失败断言: %d" % len(FAILED))
    if FAILED:
        for label in FAILED:
            print("  [FAIL] " + label)
    if errors:
        print("场景异常: %d" % len(errors))
        for name, err in errors:
            print("  [ERROR] %s: %s" % (name, err))
    if FAILED or errors:
        print("RESULT: FAILED")
        return 1
    print("RESULT: ALL PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
