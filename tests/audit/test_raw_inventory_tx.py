# -*- coding: utf-8 -*-
"""原粮库存事务基线测试（波次 0，代理 C）。

覆盖：
1. 原粮入库：检斤单、日批次、成本均价、入库列表、库存流水、已用皮重、重复皮重/超 40 吨确认；
2. 原粮检斤单作废：原因必填、单车/拆车整组作废、批次与成本冲回、流水冲回关联、重复作废拦截、越权；
3. 原粮报废与回退：原因必填、数量边界、批次 qty_scrapped/qty_remaining、流水、重复回退拦截、越权；
4. 失败回滚：失败操作前后关键表（批次/检斤单/报废/流水/生产/成品批次/日志）完全不变；
5. 不变量：批次 qty_remaining = qty_in - qty_used - qty_scrapped，检斤单/报废/流水与批次一致。

所有测试通过 tests/audit/harness.RunningApp 在临时副本 + 临时空库 + 随机端口执行，
不读写源码仓库 data/ 与 dist/。使用 .venv38 运行：
    .\\.venv38\\Scripts\\python.exe tests\\audit\\test_raw_inventory_tx.py
"""
import json
import os
import sys
import time
import traceback
import urllib.parse
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from harness import RunningApp  # noqa: E402

TOL = 0.002
PRICE = 5000.0
IN_TYPES = ("原粮入库", "原粮报废回退", "生产领用冲回")
OUT_TYPES = ("原粮入库冲回", "原粮报废", "生产领用")
REVERSAL_TYPES = {
    "原粮入库冲回": "原粮入库",
    "原粮报废回退": "原粮报废",
    "生产领用冲回": "生产领用",
}


def today_str():
    return date.today().isoformat()


def yesterday_str():
    return (date.today() - timedelta(days=1)).isoformat()


def tomorrow_str():
    return (date.today() + timedelta(days=1)).isoformat()


def check(cond, label):
    if not cond:
        raise AssertionError("FAILED: " + label)
    print("  [OK] " + label)


def approx(a, b, tol=TOL):
    return abs(float(a) - float(b)) <= tol


def create_user(admin, username, role):
    status, _, data = admin.post(
        "/api/users",
        {"username": username, "display_name": username, "password": "123456", "role": role},
    )
    check(status == 200 and data.get("ok"), "创建%s账号 %s" % (role, username))


def login_as(app, username, password="123456", expected_role=None):
    client = app.client()
    status, _, data = client.login(username, password)
    check(status == 200, "%s 登录成功" % username)
    if expected_role is not None:
        check(data["user"]["role"] == expected_role, "%s 角色为%s" % (username, expected_role))
    return client


def first_variety(admin):
    status, _, rows = admin.get("/api/raw-varieties")
    check(status == 200 and len(rows) >= 1, "读取原粮品种列表")
    active = [r for r in rows if r.get("active", 1)]
    check(len(active) >= 1, "存在启用的原粮品种")
    return active[0], active


def inbound_payload(variety_id, inbound_date, farmer, gross, tare, price=PRICE, **extra):
    payload = {
        "inbound_date": inbound_date,
        "variety_id": variety_id,
        "farmer_name": farmer,
        "id_card": "230101199001010011",
        "phone": "13800000001",
        "address": "五常市",
        "gross_weight": gross,
        "tare_weight": tare,
        "unit_price": price,
        "handler": "测试经手人",
        "buyer": "测试买受人",
    }
    payload.update(extra)
    return payload


def do_inbound(admin, variety_id, inbound_date, farmer, gross, tare, price=PRICE, **extra):
    status, _, data = admin.post(
        "/api/raw/inbound",
        inbound_payload(variety_id, inbound_date, farmer, gross, tare, price, **extra),
    )
    check(status == 200 and data.get("ok"), "入库检斤单 %s 保存成功" % farmer)
    return data


def get_lot(admin, lot_id):
    status, _, rows = admin.get("/api/raw/lots")
    check(status == 200, "读取原粮批次列表")
    matches = [r for r in rows if r["id"] == lot_id]
    check(len(matches) == 1, "原粮批次 %s 存在" % lot_id)
    return matches[0]


def get_ticket(admin, ticket_id):
    status, _, rows = admin.get("/api/raw/inbound?include_voided=1&limit=2000")
    check(status == 200, "读取原粮入库列表（含作废）")
    matches = [r for r in rows if r["id"] == ticket_id]
    check(len(matches) == 1, "检斤单 %s 存在" % ticket_id)
    return matches[0]


def get_ledger_raw(admin):
    status, _, rows = admin.get("/api/stock-ledger?limit=1000&item_type=raw")
    check(status == 200, "读取原粮库存流水")
    return rows


def snapshot(admin):
    """抓取关键业务表（经接口）并归一化为字符串，用于失败回滚前后比较。"""
    endpoints = [
        ("raw_lots", "/api/raw/lots"),
        ("weigh_tickets", "/api/raw/inbound?include_voided=1&limit=2000"),
        ("raw_scraps", "/api/raw/scraps"),
        ("stock_ledger", "/api/stock-ledger?limit=1000"),
        ("production", "/api/production"),
        ("finished_lots", "/api/finished-lots"),
        ("operation_logs", "/api/logs?limit=1000"),
    ]
    data = {}
    for key, path in endpoints:
        status, _, body = admin.get(path)
        if status != 200:
            raise AssertionError("snapshot 读取 %s 失败: %s %s" % (path, status, body))
        data[key] = body
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def assert_unchanged(admin, before, label):
    after = snapshot(admin)
    if after != before:
        old = json.loads(before)
        new = json.loads(after)
        changed = [k for k in old if old[k] != new[k]]
        raise AssertionError("%s: 失败操作后数据发生变化: %s" % (label, ",".join(changed)))
    check(True, label + " 失败后关键表无变化")


def assert_invariants(admin, label):
    """校验原粮批次、检斤单、报废记录、流水之间可确认的确定性不变量。"""
    status, _, lots = admin.get("/api/raw/lots")
    if status != 200:
        raise AssertionError("读取批次失败: %s %s" % (status, lots))
    status, _, tickets = admin.get("/api/raw/inbound?include_voided=1&limit=2000")
    if status != 200:
        raise AssertionError("读取检斤单失败: %s %s" % (status, tickets))
    status, _, scraps = admin.get("/api/raw/scraps")
    if status != 200:
        raise AssertionError("读取报废记录失败: %s %s" % (status, scraps))
    status, _, ledger = admin.get("/api/stock-ledger?limit=1000&item_type=raw")
    if status != 200:
        raise AssertionError("读取原粮流水失败: %s %s" % (status, ledger))

    errors = []
    ledger_by_id = dict((r["id"], r) for r in ledger)

    # 1) 流水方向、正数、冲回关联
    for r in ledger:
        ct = r["change_type"]
        direction = r["direction"]
        if ct in IN_TYPES:
            expected_dir = "in"
        elif ct in OUT_TYPES:
            expected_dir = "out"
        else:
            errors.append("未知流水类型 %s id=%s" % (ct, r["id"]))
            continue
        if direction != expected_dir:
            errors.append("流水 id=%s 类型 %s 方向应为 %s 实际 %s" % (r["id"], ct, expected_dir, direction))
        if float(r["qty"] or 0) <= 0:
            errors.append("流水 id=%s 数量应大于 0 实际 %s" % (r["id"], r["qty"]))
        rev_id = r.get("reversal_of_id")
        if ct in REVERSAL_TYPES:
            if rev_id is None or rev_id not in ledger_by_id:
                errors.append("冲回流水 id=%s 未关联原流水 reversal_of_id=%s" % (r["id"], rev_id))
            else:
                orig = ledger_by_id[rev_id]
                if orig["change_type"] != REVERSAL_TYPES[ct]:
                    errors.append("流水 id=%s 冲回类型与原流水类型不匹配" % r["id"])
                if orig["direction"] == direction:
                    errors.append("流水 id=%s 冲回方向未与原流水相反" % r["id"])
                if orig["item_id"] != r["item_id"]:
                    errors.append("流水 id=%s 冲回批次与原流水不一致" % r["id"])
                if orig["source_id"] != r["source_id"]:
                    errors.append("流水 id=%s 冲回来源 id 与原流水不一致" % r["id"])
                if not approx(orig["qty"], r["qty"]):
                    errors.append("流水 id=%s 冲回数量与原流水不一致" % r["id"])
        else:
            if rev_id is not None:
                errors.append("普通流水 id=%s 不应有 reversal_of_id=%s" % (r["id"], rev_id))

    # 2) 检斤单与入库/冲回流水一致
    for t in tickets:
        tid = t["id"]
        in_rows = [
            r for r in ledger
            if r.get("source_type") == "weigh_ticket" and int(r.get("source_id") or 0) == tid
        ]
        void_rows = [
            r for r in ledger
            if r.get("source_type") == "weigh_ticket_void" and int(r.get("source_id") or 0) == tid
        ]
        if len(in_rows) != 1:
            errors.append("检斤单 %s 入库流水条数应为 1 实际 %d" % (tid, len(in_rows)))
        else:
            row = in_rows[0]
            if (row["change_type"] != "原粮入库" or row["direction"] != "in"
                    or not approx(row["qty"], t["net_weight"]) or row["item_id"] != t["raw_lot_id"]):
                errors.append("检斤单 %s 入库流水字段不一致" % tid)
        if int(t.get("voided") or 0):
            if len(void_rows) != 1:
                errors.append("已作废检斤单 %s 冲回流水条数应为 1 实际 %d" % (tid, len(void_rows)))
            else:
                vrow = void_rows[0]
                if (vrow["change_type"] != "原粮入库冲回" or vrow["direction"] != "out"
                        or not approx(vrow["qty"], t["net_weight"]) or vrow["item_id"] != t["raw_lot_id"]):
                    errors.append("已作废检斤单 %s 冲回流水字段不一致" % tid)
                if in_rows and vrow.get("reversal_of_id") != in_rows[0]["id"]:
                    errors.append("已作废检斤单 %s 冲回未关联原入库流水" % tid)
        else:
            if void_rows:
                errors.append("未作废检斤单 %s 不应存在冲回流水" % tid)

    # 3) 报废记录与报废/回退流水一致
    for s in scraps:
        sid = s["id"]
        scrap_rows = [
            r for r in ledger
            if r.get("source_type") == "raw_scrap" and int(r.get("source_id") or 0) == sid
        ]
        revert_rows = [
            r for r in ledger
            if r.get("source_type") == "raw_scrap_revert" and int(r.get("source_id") or 0) == sid
        ]
        if len(scrap_rows) != 1:
            errors.append("报废记录 %s 报废流水条数应为 1 实际 %d" % (sid, len(scrap_rows)))
        else:
            row = scrap_rows[0]
            if (row["change_type"] != "原粮报废" or row["direction"] != "out"
                    or not approx(row["qty"], s["qty"]) or row["item_id"] != s["raw_lot_id"]):
                errors.append("报废记录 %s 报废流水字段不一致" % sid)
        if s["status"] == "有效":
            if revert_rows:
                errors.append("有效报废记录 %s 不应存在回退流水" % sid)
        elif s["status"] == "已回退":
            if len(revert_rows) != 1:
                errors.append("已回退报废记录 %s 回退流水条数应为 1 实际 %d" % (sid, len(revert_rows)))
            else:
                rrow = revert_rows[0]
                if (rrow["change_type"] != "原粮报废回退" or rrow["direction"] != "in"
                        or not approx(rrow["qty"], s["qty"]) or rrow["item_id"] != s["raw_lot_id"]):
                    errors.append("已回退报废记录 %s 回退流水字段不一致" % sid)
                if scrap_rows and rrow.get("reversal_of_id") != scrap_rows[0]["id"]:
                    errors.append("已回退报废记录 %s 回退未关联原报废流水" % sid)
        else:
            errors.append("报废记录 %s 状态未知: %s" % (sid, s["status"]))

    # 4) 批次数量公式与来源汇总
    for lot in lots:
        lid = lot["id"]
        qty_in = float(lot["qty_in"] or 0)
        qty_used = float(lot["qty_used"] or 0)
        qty_scrapped = float(lot["qty_scrapped"] or 0)
        qty_remaining = float(lot["qty_remaining"] or 0)
        for name, value in (("qty_in", qty_in), ("qty_used", qty_used),
                            ("qty_scrapped", qty_scrapped), ("qty_remaining", qty_remaining)):
            if value < -TOL:
                errors.append("批次 %s %s 为负数: %s" % (lid, name, value))
        if not approx(qty_remaining, qty_in - qty_used - qty_scrapped):
            errors.append(
                "批次 %s 公式不成立: 剩余 %.3f != 入库 %.3f - 领用 %.3f - 报废 %.3f"
                % (lid, qty_remaining, qty_in, qty_used, qty_scrapped)
            )
        active_ticket_sum = sum(
            float(t["net_weight"] or 0)
            for t in tickets
            if int(t.get("voided") or 0) == 0 and t.get("raw_lot_id") == lid
        )
        if not approx(active_ticket_sum, qty_in):
            errors.append("批次 %s 有效检斤单净重合计 %.3f != qty_in %.3f" % (lid, active_ticket_sum, qty_in))
        active_scrap_sum = sum(
            float(s["qty"] or 0)
            for s in scraps
            if s["status"] == "有效" and s["raw_lot_id"] == lid
        )
        if not approx(active_scrap_sum, qty_scrapped):
            errors.append("批次 %s 有效报废合计 %.3f != qty_scrapped %.3f" % (lid, active_scrap_sum, qty_scrapped))
        signed_ledger = 0.0
        ledger_used_net = 0.0
        for r in ledger:
            if r.get("item_id") != lid:
                continue
            q = float(r["qty"] or 0)
            signed_ledger += q if r["direction"] == "in" else -q
            if r["change_type"] == "生产领用":
                ledger_used_net += q
            elif r["change_type"] == "生产领用冲回":
                ledger_used_net -= q
        if not approx(signed_ledger, qty_remaining):
            errors.append("批次 %s 流水净额 %.3f != qty_remaining %.3f" % (lid, signed_ledger, qty_remaining))
        if not approx(ledger_used_net, qty_used):
            errors.append("批次 %s 流水净领用 %.3f != qty_used %.3f" % (lid, ledger_used_net, qty_used))

    if errors:
        raise AssertionError("不变量校验失败[%s]: %s" % (label, "; ".join(errors[:12])))
    check(True, "%s 原粮批次/检斤单/报废/流水不变量成立（批次 %d，检斤单 %d，报废 %d，流水 %d）"
          % (label, len(lots), len(tickets), len(scraps), len(ledger)))


def test_inbound_baseline():
    with RunningApp() as app:
        admin = app.admin_client()
        today = today_str()
        variety, _ = first_variety(admin)
        vid = variety["id"]

        # 第一次入库：20 - 0.1 = 19.9 吨
        t1 = do_inbound(admin, vid, today, "基线农户甲", 20.0, 0.1)
        t1_id = t1["ticket_id"]
        lot_id = t1["raw_lot_id"]
        check(t1["ticket_no"] == "JJ%s-001" % today.replace("-", ""),
              "首张检斤单号按日期顺序生成 %s" % t1["ticket_no"])
        check(approx(t1["net_weight"], 19.9) and approx(t1["amount"], 99500.0),
              "首张检斤单净重 19.9 吨、金额 99500")
        check(t1["duplicate_tare"] is False, "首张检斤单无重复皮重标记")

        # 入库列表字段
        row = get_ticket(admin, t1_id)
        check(row["farmer_name"] == "基线农户甲" and row["variety_name"] == variety["name"],
              "入库列表返回农户与原粮品种名称")
        check(int(row["voided"]) == 0 and row["ticket_no"] == t1["ticket_no"],
              "新检斤单未作废且单号一致")
        check(approx(row["net_weight"], 19.9) and approx(row["amount"], 99500.0),
              "入库列表净重与金额正确")
        check(row["handler"] == "测试经手人" and row["buyer"] == "测试买受人",
              "入库列表保留经手人与买受人")

        # 原粮批次
        lot = get_lot(admin, lot_id)
        expected_batch_no = "%s-%02d" % (today.replace("-", ""), vid)
        check(lot["batch_no"] == expected_batch_no, "日批次号为日期-品种ID")
        check(lot["variety_name"] == variety["name"], "批次返回品种名称")
        check(approx(lot["qty_in"], 19.9) and approx(lot["qty_used"], 0)
              and approx(lot["qty_scrapped"], 0) and approx(lot["qty_remaining"], 19.9),
              "新批次入库 19.9、领用 0、报废 0、剩余 19.9")
        check(approx(lot["total_cost"], 99500.0) and approx(lot["avg_price"], 5000.0),
              "新批次总成本 99500、均价 5000")

        # 入库流水
        ledger = get_ledger_raw(admin)
        in_rows = [r for r in ledger if r["source_type"] == "weigh_ticket" and r["source_id"] == t1_id]
        check(len(in_rows) == 1, "入库生成一条原粮入库流水")
        lrow = in_rows[0]
        check(lrow["change_type"] == "原粮入库" and lrow["direction"] == "in",
              "入库流水类型为原粮入库且方向为 in")
        check(lrow["item_id"] == lot_id and lrow["item_name"] == variety["name"]
              and lrow["batch_no"] == lot["batch_no"], "入库流水关联正确批次与品种")
        check(approx(lrow["qty"], 19.9) and lrow["source_no"] == t1["ticket_no"]
              and lrow["operator"] == "admin", "入库流水数量、来源单号与操作人正确")
        check(lrow["reversal_of_id"] is None, "入库流水无冲回关联")
        check(lrow["remark"] == "农户：基线农户甲", "入库流水备注记录农户")

        # 已用皮重
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["date"] == today and data["tares"] == [0.1],
              "已用皮重返回当日 0.1")
        status, _, data = admin.get("/api/raw/inbound/used-tares")
        check(status == 200 and data["date"] == today and data["tares"] == [0.1],
              "已用皮重空日期默认取当天")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=2026/01/01")
        check(status == 400, "已用皮重非法日期格式返回 400")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % tomorrow_str())
        check(status == 400 and "未来日期" in data.get("detail", ""), "已用皮重未来日期返回 400")

        # 第二张同日同品种：并入同一日批次
        t2 = do_inbound(admin, vid, today, "基线农户乙", 10.0, 0.2)
        check(t2["ticket_no"] == "JJ%s-002" % today.replace("-", ""), "第二张检斤单号递增为 -002")
        check(t2["raw_lot_id"] == lot_id and t2["duplicate_tare"] is False,
              "同日同品种第二张单并入同一批次")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 29.7) and approx(lot["qty_remaining"], 29.7),
              "合并后批次入库与剩余 29.7")
        check(approx(lot["total_cost"], 148500.0) and approx(lot["avg_price"], 5000.0),
              "合并后总成本 148500、均价 5000")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["tares"] == [0.1, 0.2], "已用皮重按顺序返回 [0.1, 0.2]")

        # 重复皮重确认
        status, _, data = admin.post(
            "/api/raw/inbound", inbound_payload(vid, today, "重复皮重农户", 5.0, 0.1))
        check(status == 409 and "重复录入" in data.get("detail", ""),
              "同日同品种重复皮重未确认返回 409")
        before = snapshot(admin)
        status, _, data = admin.post(
            "/api/raw/inbound", inbound_payload(vid, today, "重复皮重农户", 5.0, 0.1))
        assert_unchanged(admin, before, "重复皮重未确认入库")
        t3 = do_inbound(admin, vid, today, "重复皮重农户", 5.0, 0.1, confirm_duplicate_tare=True)
        check(t3["duplicate_tare"] is True and t3["raw_lot_id"] == lot_id,
              "确认重复皮重后入库成功并标记 duplicate_tare")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 34.6) and approx(lot["total_cost"], 173000.0)
              and approx(lot["avg_price"], 5000.0), "重复皮重确认单并入后批次累计 34.6 吨")

        # 净重超过 40 吨确认
        status, _, data = admin.post(
            "/api/raw/inbound", inbound_payload(vid, today, "超重农户", 41.5, 0.5))
        check(status == 409 and "40" in data.get("detail", ""),
              "净重超过 40 吨未确认返回 409")
        before = snapshot(admin)
        status, _, data = admin.post(
            "/api/raw/inbound", inbound_payload(vid, today, "超重农户", 41.5, 0.5))
        assert_unchanged(admin, before, "超 40 吨未确认入库")
        t4 = do_inbound(admin, vid, today, "超重农户", 41.5, 0.5, confirm_over_40=True)
        check(approx(t4["net_weight"], 41.0) and approx(t4["amount"], 205000.0),
              "确认超 40 吨后按净重 41 吨入库")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 75.6) and approx(lot["qty_remaining"], 75.6)
              and approx(lot["total_cost"], 378000.0) and approx(lot["avg_price"], 5000.0),
              "超重确认单并入后批次累计 75.6 吨、成本 378000")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["tares"] == [0.1, 0.2, 0.5],
              "重复皮重仅返回一次且包含新皮重 0.5")

        # 未来日期拒绝
        before = snapshot(admin)
        status, _, data = admin.post(
            "/api/raw/inbound",
            inbound_payload(vid, tomorrow_str(), "未来农户", 10.0, 0.7))
        check(status == 400 and "未来日期" in data.get("detail", ""), "未来入库日期返回 400")
        assert_unchanged(admin, before, "未来日期入库")

        # 角色权限基线
        create_user(admin, "prod1", "生产员")
        create_user(admin, "out1", "出库员")
        prod = login_as(app, "prod1", expected_role="生产员")
        out = login_as(app, "out1", expected_role="出库员")
        anon = app.client()
        status, _, _ = prod.get("/api/raw/lots")
        check(status == 200, "生产员可读取原粮批次")
        status, _, _ = prod.get("/api/raw/inbound")
        check(status == 403, "生产员角色白名单不含原粮入库列表")
        status, _, _ = out.get("/api/raw/lots")
        check(status == 403, "出库员不可读取原粮批次")
        status, _, _ = out.get("/api/raw/inbound")
        check(status == 403, "出库员角色白名单不含原粮入库列表")
        status, _, _ = out.get("/api/stock-ledger")
        check(status == 403, "出库员角色白名单不含库存流水")
        status, _, _ = anon.get("/api/raw/lots")
        check(status == 401, "匿名不可读取原粮批次")
        before = snapshot(admin)
        status, _, data = prod.post(
            "/api/raw/inbound", inbound_payload(vid, today, "越权农户", 6.0, 0.8))
        check(status == 403, "生产员不可新增原粮入库")
        status, _, data = out.post(
            "/api/raw/inbound", inbound_payload(vid, today, "越权农户", 6.0, 0.8))
        check(status == 403, "出库员不可新增原粮入库")
        assert_unchanged(admin, before, "非管理员新增原粮入库")

        assert_invariants(admin, "入库基线")


def test_void_inbound_baseline():
    with RunningApp() as app:
        admin = app.admin_client()
        today = today_str()
        variety, _ = first_variety(admin)
        vid = variety["id"]

        t1 = do_inbound(admin, vid, today, "作废农户一", 20.0, 0.1)  # 19.9 / 99500
        t2 = do_inbound(admin, vid, today, "作废农户二", 10.0, 0.2)  # 9.8 / 49000
        t1_id, t2_id = t1["ticket_id"], t2["ticket_id"]
        lot_id = t1["raw_lot_id"]
        check(t2["raw_lot_id"] == lot_id, "两张检斤单并入同一日批次")

        create_user(admin, "prod1", "生产员")
        create_user(admin, "out1", "出库员")
        prod = login_as(app, "prod1", expected_role="生产员")
        out = login_as(app, "out1", expected_role="出库员")
        anon = app.client()

        status, _, _ = prod.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "越权"})
        check(status == 403, "生产员不可作废原粮检斤单")
        status, _, _ = out.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "越权"})
        check(status == 403, "出库员不可作废原粮检斤单")
        status, _, _ = anon.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "越权"})
        check(status == 401, "匿名不可作废原粮检斤单")

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": ""})
        check(status == 400 and "请填写作废原因" in data.get("detail", ""), "检斤单作废原因必填")
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "   "})
        check(status == 400 and "请填写作废原因" in data.get("detail", ""), "检斤单作废空白原因被拒绝")
        assert_unchanged(admin, before, "检斤单作废原因校验")

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/999999/void", {"reason": "不存在"})
        check(status == 404 and "检斤单不存在" in data.get("detail", ""), "作废不存在检斤单返回 404")
        assert_unchanged(admin, before, "作废不存在检斤单")

        # 单车作废
        status, _, data = admin.post(
            "/api/raw/inbound/%d/void" % t1_id, {"reason": "农户信息录错"})
        check(status == 200 and data.get("ok") and data["voided_count"] == 1
              and data["voided_ticket_ids"] == [t1_id], "单车检斤单作废成功")
        row = get_ticket(admin, t1_id)
        check(int(row["voided"]) == 1 and row["void_reason"] == "农户信息录错",
              "作废检斤单保留作废原因与标记")
        check(bool(row.get("voided_at")) and row["voided_by_name"] == "admin",
              "作废检斤单记录作废时间与操作人")
        status, _, rows = admin.get("/api/raw/inbound?include_voided=0&limit=2000")
        check(status == 200 and all(r["id"] != t1_id for r in rows), "默认有效列表排除作废检斤单")
        status, _, rows = admin.get("/api/raw/inbound?include_voided=1&limit=2000")
        check(status == 200 and any(r["id"] == t1_id for r in rows), "含作废列表保留作废检斤单")

        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 9.8) and approx(lot["qty_remaining"], 9.8),
              "作废 19.9 吨后批次入库与剩余为 9.8")
        check(approx(lot["total_cost"], 49000.0) and approx(lot["avg_price"], 5000.0),
              "作废后总成本冲回 49000、均价 5000")
        check(approx(lot["qty_used"], 0) and approx(lot["qty_scrapped"], 0),
              "作废后领用与报废仍为 0")

        ledger = get_ledger_raw(admin)
        orig = [r for r in ledger if r["source_type"] == "weigh_ticket" and r["source_id"] == t1_id]
        void_rows = [r for r in ledger
                     if r["source_type"] == "weigh_ticket_void" and r["source_id"] == t1_id]
        check(len(orig) == 1 and len(void_rows) == 1, "作废生成一条原粮入库冲回流水")
        vrow = void_rows[0]
        check(vrow["change_type"] == "原粮入库冲回" and vrow["direction"] == "out",
              "作废流水类型为原粮入库冲回且方向 out")
        check(approx(vrow["qty"], 19.9) and vrow["item_id"] == lot_id
              and vrow["source_no"] == t1["ticket_no"], "作废流水数量、批次与来源单号正确")
        check(vrow["reversal_of_id"] == orig[0]["id"], "作废流水 reversal_of_id 指向原入库流水")
        check(vrow["operator"] == "admin" and "作废原因：农户信息录错" in (vrow.get("remark") or ""),
              "作废流水记录操作人与作废原因")

        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["tares"] == [0.2], "作废后已用皮重排除原 0.1")

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "重复"})
        check(status == 400 and "已作废" in data.get("detail", ""), "重复作废检斤单被拒绝")
        assert_unchanged(admin, before, "重复作废检斤单")

        # 拆车整组作废
        split_group = "VOID-SPLIT-C"
        s1 = do_inbound(admin, vid, today, "拆车农户", 5.3, 0.3,
                        split_group=split_group, split_car_no=1, split_car_total=2,
                        split_amount=25000.0)  # 净重 5
        s2 = do_inbound(admin, vid, today, "拆车农户", 6.4, 0.4,
                        split_group=split_group, split_car_no=2, split_car_total=2,
                        split_amount=28000.0)  # 净重 6
        check(s1["raw_lot_id"] == lot_id and s2["raw_lot_id"] == lot_id,
              "拆车两车并入同一日批次")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 20.8) and approx(lot["total_cost"], 102000.0),
              "拆车入库后批次累计 20.8 吨、成本 102000")
        status, _, data = admin.post(
            "/api/raw/inbound/%d/void" % s1["ticket_id"], {"reason": "拆车整组录错"})
        check(status == 200 and data["voided_count"] == 2
              and sorted(data["voided_ticket_ids"]) == sorted([s1["ticket_id"], s2["ticket_id"]]),
              "作废拆车任一车自动整组作废两车")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 9.8) and approx(lot["qty_remaining"], 9.8)
              and approx(lot["total_cost"], 49000.0) and approx(lot["avg_price"], 5000.0),
              "拆车整组作废后批次恢复 9.8 吨、成本 49000")
        ledger = get_ledger_raw(admin)
        split_voids = [
            r for r in ledger if r["source_type"] == "weigh_ticket_void"
            and r["source_id"] in (s1["ticket_id"], s2["ticket_id"])
        ]
        check(len(split_voids) == 2 and all(r["change_type"] == "原粮入库冲回"
                                           and r["direction"] == "out" for r in split_voids),
              "拆车整组作废生成两条冲回流水")
        check(sorted(round(float(r["qty"]), 3) for r in split_voids) == [5.0, 6.0],
              "拆车冲回流水数量分别为 5 与 6 吨")
        before = snapshot(admin)
        status, _, data = admin.post(
            "/api/raw/inbound/%d/void" % s2["ticket_id"], {"reason": "重复"})
        check(status == 400, "已整组作废拆车单再次作废被拒绝")
        assert_unchanged(admin, before, "重复作废拆车单")

        # 全部作废后批次归零，再入库可复用同一日批次
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t2_id, {"reason": "剩余录错"})
        check(status == 200 and data["voided_count"] == 1, "作废最后一张有效检斤单成功")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 0) and approx(lot["qty_remaining"], 0)
              and approx(lot["total_cost"], 0) and approx(lot["avg_price"], 0),
              "批次全部作废后入库、剩余、成本、均价归零")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["tares"] == [], "全部作废后已用皮重为空")
        status, _, data = admin.post(
            "/api/raw/inbound", inbound_payload(vid, today, "重置农户", 10.0, 0.6))
        check(status == 200 and data["raw_lot_id"] == lot_id, "批次归零后新单复用同一日批次")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 9.4) and approx(lot["qty_remaining"], 9.4)
              and approx(lot["total_cost"], 47000.0) and approx(lot["avg_price"], 5000.0),
              "新单重新累计批次 9.4 吨、成本 47000、均价 5000")

        # 操作日志
        action_q = urllib.parse.quote("作废原粮检斤单")
        status, _, logs = admin.get("/api/logs?limit=200&action=" + action_q)
        check(status == 200 and len(logs) >= 3, "作废操作写入操作日志")
        check(any("农户信息录错" in (l.get("detail") or "") for l in logs),
              "操作日志记录作废原因")

        assert_invariants(admin, "作废基线")


def test_scrap_revert_baseline():
    with RunningApp() as app:
        admin = app.admin_client()
        today = today_str()
        variety, _ = first_variety(admin)
        vid = variety["id"]

        t1 = do_inbound(admin, vid, today, "报废农户", 20.5, 0.5)  # 20 吨 / 100000
        lot_id = t1["raw_lot_id"]
        check(approx(t1["net_weight"], 20.0) and approx(t1["amount"], 100000.0),
              "报废测试入库 20 吨、金额 100000")

        create_user(admin, "prod1", "生产员")
        create_user(admin, "out1", "出库员")
        prod = login_as(app, "prod1", expected_role="生产员")
        out = login_as(app, "out1", expected_role="出库员")
        anon = app.client()

        for client, status_code, label in (
            (prod, 403, "生产员不可原粮报废"),
            (out, 403, "出库员不可原粮报废"),
            (anon, 401, "匿名不可原粮报废"),
        ):
            status, _, _ = client.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 1, "reason": "越权"})
            check(status == status_code, label)

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 5, "reason": ""})
        check(status == 400 and "请填写报废原因" in data.get("detail", ""), "原粮报废原因必填")
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 5, "reason": "  "})
        check(status == 400 and "请填写报废原因" in data.get("detail", ""), "原粮报废空白原因被拒绝")
        assert_unchanged(admin, before, "原粮报废原因校验")

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 0, "reason": "零"})
        check(status == 400 and "必须大于 0" in data.get("detail", ""), "原粮报废数量 0 被拒绝")
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": -1, "reason": "负"})
        check(status == 400 and "必须大于 0" in data.get("detail", ""), "原粮报废负数被拒绝")
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 20.5, "reason": "超量"})
        check(status == 400 and "超过当前可用库存" in data.get("detail", ""),
              "原粮报废数量超过可用库存被拒绝")
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": 999999, "qty": 1, "reason": "不存在"})
        check(status == 404 and "原粮批次不存在" in data.get("detail", ""), "报废不存在批次返回 404")
        assert_unchanged(admin, before, "原粮报废参数校验")

        # 报废 5 吨
        status, _, scrap1 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 5, "reason": "受潮报废"})
        check(status == 200 and scrap1.get("ok") and approx(scrap1["qty"], 5.0)
              and approx(scrap1["qty_remaining"], 15.0) and approx(scrap1["qty_scrapped"], 5.0),
              "原粮报废 5 吨成功并返回剩余 15、累计报废 5")
        scrap1_id = scrap1["scrap_id"]
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_in"], 20.0) and approx(lot["qty_used"], 0)
              and approx(lot["qty_scrapped"], 5.0) and approx(lot["qty_remaining"], 15.0),
              "报废后批次入库 20、领用 0、报废 5、剩余 15")
        check(approx(lot["total_cost"], 100000.0) and approx(lot["avg_price"], 5000.0),
              "报废不改变批次总成本与均价")

        status, _, scraps = admin.get("/api/raw/scraps")
        check(status == 200, "读取原粮报废列表")
        srow = [s for s in scraps if s["id"] == scrap1_id][0]
        check(srow["raw_lot_id"] == lot_id and approx(srow["qty"], 5.0)
              and srow["reason"] == "受潮报废" and srow["status"] == "有效",
              "报废记录保存批次、数量、原因与有效状态")
        check(srow["created_by_name"] == "admin" and bool(srow["created_at"])
              and not srow.get("reverted_at") and not srow.get("revert_reason"),
              "有效报废记录记录创建人与时间且无回退信息")
        check(srow["batch_no"] == lot["batch_no"] and approx(srow["qty_remaining"], 15.0),
              "报废列表关联批次号与当前剩余")

        ledger = get_ledger_raw(admin)
        scrap_rows = [r for r in ledger
                      if r["source_type"] == "raw_scrap" and r["source_id"] == scrap1_id]
        check(len(scrap_rows) == 1, "报废生成一条原粮报废流水")
        s_ledger = scrap_rows[0]
        check(s_ledger["change_type"] == "原粮报废" and s_ledger["direction"] == "out"
              and approx(s_ledger["qty"], 5.0) and s_ledger["item_id"] == lot_id,
              "报废流水类型、方向、数量与批次正确")
        check(s_ledger["source_no"] == lot["batch_no"] and s_ledger["operator"] == "admin"
              and s_ledger["remark"] == "报废原因：受潮报废",
              "报废流水来源单号、操作人与原因正确")
        check(s_ledger["reversal_of_id"] is None, "报废流水无冲回关联")

        # 回退校验
        for client, status_code, label in (
            (prod, 403, "生产员不可回退原粮报废"),
            (out, 403, "出库员不可回退原粮报废"),
            (anon, 401, "匿名不可回退原粮报废"),
        ):
            status, _, _ = client.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "越权"})
            check(status == status_code, label)

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": ""})
        check(status == 400 and "请填写回退操作原因" in data.get("detail", ""), "原粮报废回退原因必填")
        status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "  "})
        check(status == 400 and "请填写回退操作原因" in data.get("detail", ""),
              "原粮报废空白回退原因被拒绝")
        status, _, data = admin.post("/api/raw/scraps/999999/revert", {"reason": "不存在"})
        check(status == 404 and "原粮报废记录不存在" in data.get("detail", ""),
              "回退不存在报废记录返回 404")
        assert_unchanged(admin, before, "原粮报废回退校验")

        # 回退 5 吨
        status, _, data = admin.post(
            "/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "实为虚惊"})
        check(status == 200 and data.get("ok") and approx(data["qty_remaining"], 20.0)
              and approx(data["qty_scrapped"], 0.0), "回退按原报废 5 吨加回库存")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_remaining"], 20.0) and approx(lot["qty_scrapped"], 0.0),
              "回退后批次剩余 20、累计报废归零")
        status, _, scraps = admin.get("/api/raw/scraps")
        srow = [s for s in scraps if s["id"] == scrap1_id][0]
        check(srow["status"] == "已回退" and srow["reverted_by_name"] == "admin"
              and bool(srow["reverted_at"]) and srow["revert_reason"] == "实为虚惊",
              "报废记录标记已回退并保留回退人、时间与原因")
        ledger = get_ledger_raw(admin)
        revert_rows = [r for r in ledger
                       if r["source_type"] == "raw_scrap_revert" and r["source_id"] == scrap1_id]
        check(len(revert_rows) == 1, "回退生成一条原粮报废回退流水")
        rrow = revert_rows[0]
        check(rrow["change_type"] == "原粮报废回退" and rrow["direction"] == "in"
              and approx(rrow["qty"], 5.0) and rrow["item_id"] == lot_id,
              "回退流水类型、方向、数量与批次正确")
        check(rrow["source_no"] == lot["batch_no"] and rrow["operator"] == "admin",
              "回退流水来源单号与操作人正确")
        check(rrow["reversal_of_id"] == s_ledger["id"], "回退流水 reversal_of_id 指向原报废流水")
        check("回退原因：实为虚惊" in (rrow.get("remark") or "")
              and "原报废原因：受潮报废" in (rrow.get("remark") or ""),
              "回退流水备注包含回退原因与原报废原因")

        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "重复"})
        check(status == 400 and "已回退" in data.get("detail", ""), "重复回退原粮报废被拒绝")
        assert_unchanged(admin, before, "重复回退原粮报废")

        # 全量报废与回退边界
        status, _, scrap2 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 20.0, "reason": "全批报废"})
        check(status == 200 and approx(scrap2["qty_remaining"], 0.0)
              and approx(scrap2["qty_scrapped"], 20.0), "全量报废后剩余归零、累计报废 20")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_remaining"], 0.0) and approx(lot["qty_scrapped"], 20.0),
              "全量报废后批次剩余 0、累计报废 20")
        before = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 0.1, "reason": "超额"})
        check(status == 400 and "超过当前可用库存" in data.get("detail", ""),
              "库存为 0 时再报废被拒绝")
        assert_unchanged(admin, before, "库存为 0 时报废")
        status, _, data = admin.post(
            "/api/raw/scraps/%d/revert" % scrap2["scrap_id"], {"reason": "重新检验"})
        check(status == 200 and approx(data["qty_remaining"], 20.0)
              and approx(data["qty_scrapped"], 0.0), "全量报废回退后恢复 20 吨")
        lot = get_lot(admin, lot_id)
        check(approx(lot["qty_remaining"], 20.0) and approx(lot["qty_scrapped"], 0.0),
              "全量回退后批次剩余 20、累计报废 0")

        assert_invariants(admin, "报废回退基线")


def test_failure_rollback():
    with RunningApp() as app:
        admin = app.admin_client()
        today = today_str()
        variety, active_varieties = first_variety(admin)
        vid = variety["id"]

        t1 = do_inbound(admin, vid, today, "回滚农户一", 20.1, 0.1)  # 20 吨
        t2 = do_inbound(admin, vid, today, "回滚农户二", 10.2, 0.2)  # 10 吨
        t1_id, t2_id = t1["ticket_id"], t2["ticket_id"]
        lot_id = t1["raw_lot_id"]

        status, _, prod_data = admin.post(
            "/api/products",
            {"name": "原粮回滚测试大米", "spec_kg": 10, "standard": "GB/T19266", "eagle_mark": True},
        )
        check(status == 200 and prod_data.get("ok"), "创建测试产品")
        status, _, products = admin.get("/api/products")
        product_id = [p for p in products if p["name"] == "原粮回滚测试大米"][0]["id"]

        # 基础失败操作不改变任何表
        base = snapshot(admin)
        for payload, expected, label in (
            ({"reason": ""}, 400, "作废空原因"),
            ({"reason": "   "}, 400, "作废空白原因"),
        ):
            status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, payload)
            check(status == expected, "失败操作：%s 返回 %s" % (label, expected))
            assert_unchanged(admin, base, label)
        status, _, data = admin.post("/api/raw/inbound/999999/void", {"reason": "不存在"})
        check(status == 404, "失败操作：作废不存在检斤单返回 404")
        assert_unchanged(admin, base, "作废不存在检斤单")
        for payload, expected, label in (
            ({"raw_lot_id": lot_id, "qty": 5, "reason": ""}, 400, "报废空原因"),
            ({"raw_lot_id": lot_id, "qty": 0, "reason": "零"}, 400, "报废零数量"),
            ({"raw_lot_id": lot_id, "qty": 999, "reason": "超量"}, 400, "报废超库存"),
            ({"raw_lot_id": 999999, "qty": 1, "reason": "不存在"}, 404, "报废不存在批次"),
        ):
            status, _, data = admin.post("/api/raw/scraps", payload)
            check(status == expected, "失败操作：%s 返回 %s" % (label, expected))
            assert_unchanged(admin, base, label)
        status, _, data = admin.post("/api/raw/scraps/999999/revert", {"reason": "不存在"})
        check(status == 404, "失败操作：回退不存在报废记录返回 404")
        assert_unchanged(admin, base, "回退不存在报废记录")

        # 存在有效报废时禁止作废检斤单
        status, _, scrap1 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 3, "reason": "受潮"})
        check(status == 200, "创建有效报废 3 吨")
        scrap1_id = scrap1["scrap_id"]
        snap = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "测试"})
        check(status == 400 and "未回退的报废记录" in data.get("detail", ""),
              "存在有效报废时作废检斤单被拒绝")
        assert_unchanged(admin, snap, "存在有效报废时作废检斤单")
        status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": ""})
        check(status == 400, "失败操作：回退空原因返回 400")
        assert_unchanged(admin, snap, "回退空原因")

        # 回退后重复回退被拒绝
        status, _, data = admin.post(
            "/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "检验合格"})
        check(status == 200, "回退报废记录成功")
        snap = snapshot(admin)
        status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1_id, {"reason": "重复"})
        check(status == 400, "失败操作：重复回退返回 400")
        assert_unchanged(admin, snap, "重复回退报废")

        # 作废 t1 后重复作废被拒绝
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "误录"})
        check(status == 200, "作废 t1 成功")
        snap = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "重复"})
        check(status == 400, "失败操作：重复作废返回 400")
        assert_unchanged(admin, snap, "重复作废检斤单")

        # 存在有效生产领用时禁止作废检斤单，且失败生产请求无半提交
        status, _, prod = admin.post("/api/production", {
            "product_id": product_id,
            "production_date": today,
            "finished_tons": 0.5,
            "usages": [{"raw_variety_id": vid, "raw_lot_id": lot_id, "input_qty": 1.0}],
        })
        check(status == 200 and prod.get("ok"), "创建生产领用记录")
        prod_id = prod["production_id"]
        snap = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t2_id, {"reason": "测试"})
        check(status == 400 and "有效生产领用" in data.get("detail", ""),
              "存在有效生产领用时作废检斤单被拒绝")
        assert_unchanged(admin, snap, "存在有效生产领用时作废检斤单")

        # 生产领用超过原粮库存：事务失败且无半提交
        status, _, data = admin.post("/api/production", {
            "product_id": product_id,
            "production_date": today,
            "finished_tons": 0.5,
            "usages": [{"raw_variety_id": vid, "raw_lot_id": lot_id, "input_qty": 100.0}],
        })
        check(status == 400 and "不够扣减" in data.get("detail", ""), "生产领用超过库存被拒绝")
        assert_unchanged(admin, snap, "生产领用超库存")

        # 生产领用批次与品种不匹配：事务失败且无半提交
        if len(active_varieties) >= 2:
            other_vid = active_varieties[1]["id"]
            status, _, data = admin.post("/api/production", {
                "product_id": product_id,
                "production_date": today,
                "finished_tons": 0.5,
                "usages": [{"raw_variety_id": other_vid, "raw_lot_id": lot_id, "input_qty": 1.0}],
            })
            check(status == 400 and "不属于所选品种" in data.get("detail", ""),
                  "生产领用批次品种不匹配被拒绝")
            assert_unchanged(admin, snap, "生产领用批次品种不匹配")

        # 生产报废后仍保留领用占用（business_status='已报废' 仍阻止原粮检斤单作废）
        status, _, data = admin.post("/api/production/%d/scrap" % prod_id, {"reason": ""})
        check(status == 400, "失败操作：生产报废空原因返回 400")
        assert_unchanged(admin, snap, "生产报废空原因")
        status, _, data = admin.post("/api/production/%d/scrap" % prod_id, {"reason": "成品报废"})
        check(status == 200 and data.get("business_status") == "已报废", "生产记录报废成功")
        snap = snapshot(admin)
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t2_id, {"reason": "测试"})
        check(status == 400 and "有效生产领用" in data.get("detail", ""),
              "生产记录已报废时仍阻止作废对应原粮检斤单")
        assert_unchanged(admin, snap, "生产已报废时作废检斤单")

        assert_invariants(admin, "失败回滚后")


def test_raw_invariants_flow():
    with RunningApp() as app:
        admin = app.admin_client()
        today = today_str()
        yesterday = yesterday_str()
        variety, active_varieties = first_variety(admin)
        vid = variety["id"]
        check(len(active_varieties) >= 2, "存在至少两个原粮品种用于多批次不变量")
        vid2 = active_varieties[1]["id"]

        # 入库：今日 v1 三张 + 拆车两张，今日 v2 一张，昨日 v1 一张
        t_a = do_inbound(admin, vid, today, "不变量农户A", 20.1, 0.1)   # 20
        t_b = do_inbound(admin, vid, today, "不变量农户B", 10.2, 0.2)   # 10
        check(t_a["raw_lot_id"] == t_b["raw_lot_id"], "今日 v1 检斤单共享批次")
        lot1 = t_a["raw_lot_id"]

        t_c = do_inbound(admin, vid2, today, "不变量农户C", 15.3, 0.3)  # 15
        lot2 = t_c["raw_lot_id"]
        check(lot2 != lot1, "不同品种生成不同批次")

        split_group = "INV-SPLIT-C"
        s1 = do_inbound(admin, vid, today, "不变量拆车", 5.4, 0.4,
                        split_group=split_group, split_car_no=1, split_car_total=2,
                        split_amount=25000.0)  # 净重 5
        s2 = do_inbound(admin, vid, today, "不变量拆车", 6.5, 0.5,
                        split_group=split_group, split_car_no=2, split_car_total=2,
                        split_amount=28000.0)  # 净重 6
        check(s1["raw_lot_id"] == lot1 and s2["raw_lot_id"] == lot1, "拆车两车并入今日 v1 批次")

        t_d = do_inbound(admin, vid, yesterday, "不变量昨日农户", 8.1, 0.1)  # 8
        lot3 = t_d["raw_lot_id"]
        check(lot3 not in (lot1, lot2), "不同日期生成不同批次")

        lot = get_lot(admin, lot1)
        check(approx(lot["qty_in"], 41.0) and approx(lot["qty_remaining"], 41.0),
              "今日 v1 批次累计入库 41 吨")
        check(approx(lot["total_cost"], 203000.0), "今日 v1 批次总成本 203000")
        assert_invariants(admin, "初始入库")

        # 报废 4 吨后回退
        status, _, sc1 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot1, "qty": 4, "reason": "受潮"})
        check(status == 200, "报废 4 吨成功")
        lot = get_lot(admin, lot1)
        check(approx(lot["qty_remaining"], 37.0) and approx(lot["qty_scrapped"], 4.0),
              "报废后剩余 37、累计报废 4")
        assert_invariants(admin, "报废 4 吨")
        status, _, data = admin.post(
            "/api/raw/scraps/%d/revert" % sc1["scrap_id"], {"reason": "复检合格"})
        check(status == 200, "回退 4 吨成功")
        lot = get_lot(admin, lot1)
        check(approx(lot["qty_remaining"], 41.0) and approx(lot["qty_scrapped"], 0.0),
              "回退后剩余 41、累计报废 0")
        assert_invariants(admin, "回退 4 吨")

        # 作废单车 t_b（10 吨）
        status, _, data = admin.post("/api/raw/inbound/%d/void" % t_b["ticket_id"], {"reason": "录错"})
        check(status == 200 and data["voided_count"] == 1, "作废单车 t_b 成功")
        lot = get_lot(admin, lot1)
        check(approx(lot["qty_in"], 31.0) and approx(lot["qty_remaining"], 31.0),
              "作废后今日 v1 批次入库与剩余 31")
        assert_invariants(admin, "作废单车")

        # 作废拆车整组（5 + 6 = 11 吨）
        status, _, data = admin.post("/api/raw/inbound/%d/void" % s1["ticket_id"], {"reason": "拆车录错"})
        check(status == 200 and data["voided_count"] == 2, "作废拆车整组成功")
        lot = get_lot(admin, lot1)
        check(approx(lot["qty_in"], 20.0) and approx(lot["qty_remaining"], 20.0),
              "拆车作废后今日 v1 批次入库与剩余 20")
        assert_invariants(admin, "作废拆车整组")

        # 保留一笔有效报废，随后做生产领用与生产作废
        status, _, sc2 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot1, "qty": 3, "reason": "霉变"})
        check(status == 200, "保留有效报废 3 吨")
        lot = get_lot(admin, lot1)
        check(approx(lot["qty_remaining"], 17.0) and approx(lot["qty_scrapped"], 3.0),
              "有效报废后剩余 17、累计报废 3")
        assert_invariants(admin, "有效报废 3 吨")

        status, _, prod_data = admin.post(
            "/api/products",
            {"name": "不变量测试大米", "spec_kg": 10, "standard": "GB/T19266", "eagle_mark": False},
        )
        check(status == 200, "创建不变量测试产品")
        status, _, products = admin.get("/api/products")
        product_id = [p for p in products if p["name"] == "不变量测试大米"][0]["id"]

        status, _, prod = admin.post("/api/production", {
            "product_id": product_id,
            "production_date": today,
            "finished_tons": 0.5,
            "usages": [{"raw_variety_id": vid2, "raw_lot_id": lot2, "input_qty": 1.0}],
        })
        check(status == 200 and prod.get("ok"), "生产领用 v2 批次成功")
        rate2 = float(active_varieties[1]["yield_rate"])
        expected_used = round(1.0 / rate2 + 1e-9, 2)
        lot = get_lot(admin, lot2)
        check(approx(lot["qty_used"], expected_used) and approx(lot["qty_remaining"], 15.0 - expected_used),
              "生产领用后 v2 批次领用 %.2f、剩余 %.2f" % (expected_used, 15.0 - expected_used))
        assert_invariants(admin, "生产领用")

        prod_id = prod["production_id"]
        status, _, data = admin.post(
            "/api/production/%d/void" % prod_id, {"reason": "投料录错"})
        check(status == 200 and data.get("business_status") == "已作废", "生产作废退回原粮成功")
        lot = get_lot(admin, lot2)
        check(approx(lot["qty_used"], 0.0) and approx(lot["qty_remaining"], 15.0),
              "生产作废后 v2 批次领用归零、剩余恢复 15")
        assert_invariants(admin, "生产作废退回原粮")

        # 昨日批次报废 1.5 吨，验证跨日期批次互不影响
        status, _, sc3 = admin.post(
            "/api/raw/scraps", {"raw_lot_id": lot3, "qty": 1.5, "reason": "昨日受潮"})
        check(status == 200, "昨日批次报废 1.5 吨成功")
        lot = get_lot(admin, lot3)
        check(approx(lot["qty_remaining"], 6.5) and approx(lot["qty_scrapped"], 1.5),
              "昨日批次剩余 6.5、累计报废 1.5")
        lot1_row = get_lot(admin, lot1)
        check(approx(lot1_row["qty_remaining"], 17.0) and approx(lot1_row["qty_scrapped"], 3.0),
              "今日 v1 批次不受昨日批次影响")
        assert_invariants(admin, "跨日期批次")

        # 当日已用皮重排除作废单（t_b/s1/s2 已作废，仅剩 t_a 0.1 与 t_c 0.3）
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % today)
        check(status == 200 and data["tares"] == [0.1, 0.3],
              "已用皮重仅保留未作废单的皮重 [0.1, 0.3]")
        status, _, data = admin.get("/api/raw/inbound/used-tares?date=%s" % yesterday)
        check(status == 200 and data["tares"] == [0.1], "昨日已用皮重 [0.1]")

        # 批次可用过滤
        status, _, avail = admin.get("/api/raw/lots?only_available=1")
        check(status == 200 and all(r["qty_remaining"] > 0.0005 for r in avail),
              "only_available=1 仅返回有剩余批次")

        assert_invariants(admin, "全流程结束")


TEST_FUNCS = [
    test_inbound_baseline,
    test_void_inbound_baseline,
    test_scrap_revert_baseline,
    test_failure_rollback,
    test_raw_invariants_flow,
]


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    failures = []
    total_start = time.time()
    for func in TEST_FUNCS:
        started = time.time()
        print("\n=== %s ===" % func.__name__)
        try:
            func()
        except Exception as exc:
            failures.append((func.__name__, exc))
            print("  [FAIL] %s: %s" % (func.__name__, exc))
            traceback.print_exc()
        else:
            print("  [PASS] %s (%.1fs)" % (func.__name__, time.time() - started))
    elapsed = time.time() - total_start
    print("\n===== RAW INVENTORY TX SUMMARY =====")
    print("passed=%d failed=%d elapsed=%.1fs" % (len(TEST_FUNCS) - len(failures), len(failures), elapsed))
    if failures:
        for name, exc in failures:
            print("FAILED: %s -> %s" % (name, exc))
        return 1
    print("ALL RAW INVENTORY TX TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
