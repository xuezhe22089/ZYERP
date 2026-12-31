# -*- coding: utf-8 -*-
"""作废 / 报废全流程端到端测试（仅在临时副本的空白数据库上运行）。

覆盖：
- 原粮报废扣减库存、按原报废数量回退、原因必填、重复回退拦截
- 原粮检斤单作废（单车、拆车整组）、有生产领用/未回退报废时拦截、冲回批次成本与均价
- 生产报废（不退原粮、成品库存归零、不可检验出库）
- 生产作废（退原粮、冲回成品、有报告/出库时拦截）
- 出库单作废（成品退回、销售同步作废、检验报告解锁后可作废）
- 非管理员禁止操作、导出与列表过滤
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_e2e import Client, check, full_items, read_xlsx_parts


def main():
    from datetime import date
    today = date.today().isoformat()
    admin = Client()
    status, _, data = admin.post("/api/login", {"username": "admin", "password": "admin123"})
    check(status == 200 and data["user"]["role"] == "管理员", "管理员登录成功")
    admin.post("/api/users", {"username": "prod1", "display_name": "生产员", "password": "123456", "role": "生产员"})
    admin.post("/api/users", {"username": "out1", "display_name": "出库员", "password": "123456", "role": "出库员"})

    status, _, varieties = admin.get("/api/raw-varieties")
    v = [x for x in varieties if x.get("active", 1)][0]
    variety_id = v["id"]
    yield_rate = float(v["yield_rate"])

    status, _, data = admin.post("/api/products", {
        "name": "报废测试大米", "spec_kg": 10, "standard": "GB/T19266",
        "eagle_mark": True,
    })
    check(status == 200, "创建测试产品成功")
    status, _, products = admin.get("/api/products")
    product = [p for p in products if p["name"] == "报废测试大米"][0]
    product_id = product["id"]

    base = {
        "inbound_date": today, "variety_id": variety_id, "farmer_name": "报废测试农户",
        "unit_price": 5000.0, "handler": "测试经手人", "buyer": "测试买受人",
    }
    # ---------------- 原粮入库与批次合并 ----------------
    status, _, t1 = admin.post("/api/raw/inbound", dict(base, farmer_name="作废单农户", gross_weight=20.0, tare_weight=0.1))
    check(status == 200, "第一张检斤单入库成功")
    t1_id = t1["ticket_id"]
    lot_id = t1["raw_lot_id"]
    status, _, t2 = admin.post("/api/raw/inbound", dict(base, gross_weight=10.0, tare_weight=0.2))
    check(status == 200 and t2["raw_lot_id"] == lot_id, "同日同品种第二张检斤单并入同一原粮日批次")

    # 拆车两张：同品种同日也并入同一日批次
    split_group = "VOID-SPLIT-TEST"
    status, _, s1 = admin.post("/api/raw/inbound", dict(
        base, gross_weight=5.0, tare_weight=0.3,
        split_group=split_group, split_car_no=1, split_car_total=2, split_amount=23500.0,
    ))
    check(status == 200 and s1.get("raw_lot_id") == lot_id, "拆车第一车入库并关联日批次")
    status, _, s2 = admin.post("/api/raw/inbound", dict(
        base, gross_weight=6.0, tare_weight=0.4,
        split_group=split_group, split_car_no=2, split_car_total=2, split_amount=28000.0,
    ))
    check(status == 200 and s2.get("raw_lot_id") == lot_id, "拆车第二车入库并关联同一日批次")
    s1_id, s2_id = s1["ticket_id"], s2["ticket_id"]

    def get_lot():
        status_, _, rows = admin.get("/api/raw/lots")
        return [r for r in rows if r["id"] == lot_id][0]

    lot = get_lot()
    check(abs(lot["qty_in"] - 40.0) < 0.001 and abs(lot["qty_remaining"] - 40.0) < 0.001,
          "四张检斤单合并后批次累计入库 40 吨")
    check(abs(lot["total_cost"] - 200000.0) < 0.01 and abs(lot["avg_price"] - 5000.0) < 0.01,
          "批次总成本 20 万、加权均价 5000")

    # ---------------- 原粮报废 / 回退 ----------------
    status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 5, "reason": ""})
    check(status == 400, "原粮报废原因必填")
    status, _, data = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 50, "reason": "超量"})
    check(status == 400 and "超过" in data.get("detail", ""), "原粮报废数量超过可用库存被拦截")
    status, _, scrap1 = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 5, "reason": "受潮报废"})
    check(status == 200 and scrap1.get("ok"), "原粮报废 5 吨成功")
    lot = get_lot()
    check(abs(lot["qty_remaining"] - 35.0) < 0.001 and abs(lot["qty_scrapped"] - 5.0) < 0.001,
          "原粮报废后剩余 35 吨、累计报废 5 吨")

    status, _, data = admin.post("/api/raw/inbound/%d/void" % s1_id, {"reason": "误录"})
    check(status == 400 and "回退报废" in data.get("detail", ""), "有未回退报废时检斤单作废被拦截")
    status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1["scrap_id"], {"reason": ""})
    check(status == 400, "原粮报废回退原因必填")
    status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1["scrap_id"], {"reason": "实为虚惊"})
    check(status == 200 and abs(data["qty_remaining"] - 40.0) < 0.001, "回退按原报废 5 吨加回库存")
    lot = get_lot()
    check(abs(lot["qty_remaining"] - 40.0) < 0.001 and abs(lot["qty_scrapped"]) < 0.001,
          "回退后剩余 40 吨、累计报废归零")
    status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap1["scrap_id"], {"reason": "重复"})
    check(status == 400, "重复回退原粮报废被拦截")

    status, _, scrap2 = admin.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 2, "reason": "霉变"})
    check(status == 200, "再次报废 2 吨成功")
    status, _, data = admin.post("/api/raw/scraps/%d/revert" % scrap2["scrap_id"], {"reason": "重新检验合格"})
    check(status == 200, "回退第二笔报废成功")

    # 非管理员不能作废检斤单
    prod = Client()
    status, _, data = prod.post("/api/login", {"username": "prod1", "password": "123456"})
    check(status == 200, "生产员登录成功")
    status, _, data = prod.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "越权"})
    check(status == 403, "生产员不能作废原粮检斤单")
    status, _, data = prod.post("/api/raw/scraps", {"raw_lot_id": lot_id, "qty": 1, "reason": "越权"})
    check(status == 403, "生产员不能原粮报废")

    # 作废单车检斤单 t1
    status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": ""})
    check(status == 400, "检斤单作废原因必填")
    status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "农户信息录错"})
    check(status == 200 and data["voided_count"] == 1, "单车检斤单作废成功")
    lot = get_lot()
    check(abs(lot["qty_in"] - 20.1) < 0.001 and abs(lot["qty_remaining"] - 20.1) < 0.001,
          "作废 19.9 吨后批次累计入库与剩余均为 20.1 吨")
    check(abs(lot["total_cost"] - 100500.0) < 0.01 and abs(lot["avg_price"] - 5000.0) < 0.01,
          "作废后批次总成本冲回为 100500、均价仍为 5000")
    status, _, data = admin.post("/api/raw/inbound/%d/void" % t1_id, {"reason": "重复"})
    check(status == 400, "重复作废检斤单被拦截")

    # 作废拆车整组
    status, _, data = admin.post("/api/raw/inbound/%d/void" % s1_id, {"reason": "拆车整组录错"})
    check(status == 200 and data["voided_count"] == 2, "作废拆车任一车自动整组作废两车")
    lot = get_lot()
    check(abs(lot["qty_in"] - 9.8) < 0.001 and abs(lot["qty_remaining"] - 9.8) < 0.001,
          "拆车整组作废后批次仅剩 t2 的 9.8 吨")
    status, _, data = admin.post("/api/raw/inbound/%d/void" % s2_id, {"reason": "重复"})
    check(status == 400, "已作废拆车组不能再部分作废")

    # 重新入库 20.2 吨补足到 30 吨
    status, _, t3 = admin.post("/api/raw/inbound", dict(base, farmer_name="新录农户", gross_weight=20.5, tare_weight=0.3))
    check(status == 200 and t3["raw_lot_id"] == lot_id, "重新录入新检斤单并入同一日批次")
    t3_id = t3["ticket_id"]
    lot = get_lot()
    check(abs(lot["qty_in"] - 30.0) < 0.001 and abs(lot["qty_remaining"] - 30.0) < 0.001,
          "新单并入后批次库存恢复 30 吨")

    # 列表与导出过滤
    status, _, rows = admin.get("/api/raw/inbound?include_voided=0&limit=200")
    check(all(not r.get("voided") for r in rows), "入库列表 include_voided=0 不返回作废单")
    status, _, rows = admin.get("/api/raw/inbound?include_voided=1&limit=200")
    check(any(r["id"] == t1_id and int(r["voided"]) == 1 for r in rows), "入库列表保留作废单记录")
    status, _, content = admin.request("GET", "/api/export/raw-ledger", raw=True)
    _, strings, _ = read_xlsx_parts(content)
    check("作废单农户" not in strings, "原粮收购导出不包含作废检斤单")
    status, _, content = admin.request("GET", "/api/export/inbound", raw=True)
    _, strings, _ = read_xlsx_parts(content)
    check("作废单农户" not in strings and "新录农户" in strings, "入库明细导出只包含有效检斤单")

    # ---------------- 生产报废 / 作废 ----------------
    raw_before_p = get_lot()["qty_remaining"]
    status, _, p1 = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 1.0}],
    })
    check(status == 200, "生产记录 p1 保存成功")
    p1_id = p1["production_id"]
    status, _, p2 = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 0.5,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 1.0}],
    })
    check(status == 200, "生产记录 p2 保存成功")
    p2_id = p2["production_id"]
    status, _, prods = admin.get("/api/production")
    p1_row = [p for p in prods if p["id"] == p1_id][0]
    p2_row = [p for p in prods if p["id"] == p2_id][0]
    p1_lot_id = p1_row["finished_lot_id"]
    p2_lot_id = p2_row["finished_lot_id"]
    raw_after_p2 = get_lot()["qty_remaining"]
    check(raw_after_p2 < raw_before_p, "生产领用后原粮库存下降")

    # 有有效生产领用时不能作废原粮检斤单
    status, _, data = admin.post("/api/raw/inbound/%d/void" % t3_id, {"reason": "测试"})
    check(status == 400 and "有效生产领用" in data.get("detail", ""), "有有效生产领用时检斤单作废被拦截")

    status, _, data = prod.post("/api/production/%d/scrap" % p2_id, {"reason": "越权"})
    check(status == 403, "生产员不能报废生产记录")
    status, _, data = prod.post("/api/production/%d/void" % p2_id, {"reason": "越权"})
    check(status == 403, "生产员不能作废生产记录")
    status, _, data = admin.post("/api/production/%d/scrap" % p2_id, {"reason": ""})
    check(status == 400, "生产报废原因必填")
    status, _, data = admin.post("/api/production/%d/scrap" % p2_id, {"reason": "过期报废"})
    check(status == 200 and data["business_status"] == "已报废", "生产报废 p2 成功")
    check(abs(get_lot()["qty_remaining"] - raw_after_p2) < 0.001,
          "生产报废不退回原粮，原粮剩余不变")
    status, _, lots = admin.get("/api/finished-lots")
    p2_lot = [x for x in lots if x["id"] == p2_lot_id][0]
    check(p2_lot["lot_status"] == "已报废" and abs(p2_lot["qty_remaining"]) < 0.001
          and p2_lot["shippable"] is False,
          "生产报废后成品批次标记已报废、可售数量归零且禁止出库")
    status, _, data = admin.get("/api/inspection-reports/template?finished_lot_id=%d" % p2_lot_id)
    check(status == 400, "已报废成品批次不能新建检验报告")
    status, _, data = admin.post("/api/production/%d/void" % p2_id, {"reason": "测试"})
    check(status == 400, "已报废生产记录不能再作废")
    status, _, data = admin.post("/api/orders", {
        "sales_region": "黑龙江省", "customer_name": "报废测试客户", "order_date": today,
        "items": [{"finished_lot_id": p2_lot_id, "bags": 1, "unit_price": 12.5}],
    })
    check(status == 400, "已报废成品批次不能出库")

    # 生产作废：有未作废检验报告时拦截，报告作废后放行并退原粮
    status, _, data = admin.get("/api/inspection-reports/template?finished_lot_id=%d" % p1_lot_id)
    check(status == 200, "正常成品批次可获取检验报告模板")
    status, _, draft = admin.post("/api/inspection-reports", {
        "finished_lot_id": p1_lot_id, "action": "draft", "items": [],
    })
    check(status == 200 and draft["report_status"] == "草稿", "为 p1 创建检验报告草稿")
    status, _, data = admin.post("/api/production/%d/void" % p1_id, {"reason": "生产录错"})
    check(status == 400 and "未作废检验报告" in data.get("detail", ""), "有未作废报告时生产作废被拦截")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % draft["id"], {"reason": ""})
    check(status == 400, "检验报告作废原因必填")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % draft["id"], {"reason": "生产记录作废"})
    check(status == 200 and data["report_status"] == "已作废", "草稿报告作废成功并保留编号")
    raw_before_p1_void = get_lot()["qty_remaining"]
    status, _, data = admin.post("/api/production/%d/void" % p1_id, {"reason": ""})
    check(status == 400, "生产作废原因必填")
    status, _, data = admin.post("/api/production/%d/void" % p1_id, {"reason": "投料录错"})
    check(status == 200 and data["business_status"] == "已作废", "生产作废 p1 成功")
    check(get_lot()["qty_remaining"] > raw_before_p1_void, "生产作废退回原粮，原粮库存增加")
    status, _, lots = admin.get("/api/finished-lots")
    p1_lot = [x for x in lots if x["id"] == p1_lot_id][0]
    check(p1_lot["lot_status"] == "已作废" and abs(p1_lot["qty_remaining"]) < 0.001
          and p1_lot["shippable"] is False, "生产作废后成品批次标记已作废、数量归零且禁止出库")
    status, _, data = admin.post("/api/production/%d/void" % p1_id, {"reason": "重复"})
    check(status == 400, "重复作废生产记录被拦截")
    status, _, data = admin.post("/api/inspection-reports", {
        "finished_lot_id": p1_lot_id, "action": "draft", "items": [],
    })
    check(status == 400, "已作废成品批次不能新建检验报告")

    # ---------------- 生产入库 -> 检验 -> 出库 -> 出库作废 -> 报告解锁 ----------------
    status, _, p3 = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 1.0}],
    })
    check(status == 200, "生产记录 p3 保存成功")
    p3_id = p3["production_id"]
    status, _, prods = admin.get("/api/production")
    p3_row = [p for p in prods if p["id"] == p3_id][0]
    p3_lot_id = p3_row["finished_lot_id"]
    status, _, report = admin.post("/api/inspection-reports", {
        "finished_lot_id": p3_lot_id, "action": "sign", "items": full_items(),
    })
    check(status == 200 and report["report_status"] == "已签发" and report["result"] == "合格",
          "p3 检验报告签发合格")
    report_id = report["id"]
    status, _, lots = admin.get("/api/finished-lots")
    p3_remaining_before = [x for x in lots if x["id"] == p3_lot_id][0]["qty_remaining"]
    status, _, order = admin.post("/api/orders", {
        "sales_region": "黑龙江省", "customer_name": "报废测试客户", "order_date": today,
        "contact": "张三", "phone": "13800000000",
        "items": [{"finished_lot_id": p3_lot_id, "bags": 2, "unit_price": 12.5}],
    })
    check(status == 200 and order["order_no"], "p3 成品出库单保存成功")
    order_id = order["id"]
    status, _, lots = admin.get("/api/finished-lots")
    p3_remaining_shipped = [x for x in lots if x["id"] == p3_lot_id][0]["qty_remaining"]
    check(p3_remaining_shipped < p3_remaining_before, "出库后成品批次库存下降")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % report_id, {"reason": "作废出库"})
    check(status == 400 and "锁定" in data.get("detail", ""), "已出库报告仍被锁定不能作废")

    out = Client()
    status, _, data = out.post("/api/login", {"username": "out1", "password": "123456"})
    check(status == 200, "出库员登录成功")
    status, _, data = out.post("/api/orders/%d/void" % order_id, {"reason": "越权"})
    check(status == 403, "出库员不能作废出库单")
    status, _, data = admin.post("/api/orders/%d/void" % order_id, {"reason": ""})
    check(status == 400, "出库单作废原因必填")
    status, _, data = admin.post("/api/orders/%d/void" % order_id, {"reason": "客户取消"})
    check(status == 200 and data.get("voided") == 1, "出库单作废成功")
    status, _, lots = admin.get("/api/finished-lots")
    p3_remaining_after_void = [x for x in lots if x["id"] == p3_lot_id][0]["qty_remaining"]
    check(abs(p3_remaining_after_void - p3_remaining_before) < 0.001,
          "出库作废后退回原成品批次，库存恢复到出库前")
    status, _, detail = admin.get("/api/orders/%d" % order_id)
    check(status == 400, "已作废出库单不能打开原单编辑")
    status, _, orders = admin.get("/api/orders")
    ord_row = [o for o in orders if o["id"] == order_id][0]
    check(int(ord_row["voided"]) == 1, "出库单列表保留作废单及作废标记")
    status, _, sales = admin.get("/api/sales")
    check(all(s.get("order_id") != order_id for s in sales), "销售记录同步作废，不再出现在有效销售列表")
    status, _, content = admin.request("GET", "/api/export/sales", raw=True)
    _, strings, _ = read_xlsx_parts(content)
    check("报废测试客户" not in strings, "销售导出不包含作废出库单")
    status, _, data = admin.request("GET", "/api/orders/%d/export" % order_id, raw=True)
    check(status == 400, "已作废出库单不能导出")
    status, _, data = admin.post("/api/orders/%d/void" % order_id, {"reason": "重复"})
    check(status == 400, "重复作废出库单被拦截")

    status, _, rep = admin.get("/api/inspection-reports/%d" % report_id)
    check(rep["report"].get("shipped") is False
          and all(s.get("order_id") != order_id for s in rep.get("shipping", [])),
          "出库单作废后检验报告解除出库锁定")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % report_id, {"reason": "重新检验"})
    check(status == 200 and data["report_status"] == "已作废", "解锁后的检验报告可作废")
    status, _, rep = admin.get("/api/inspection-reports/%d" % report_id)
    report_data = rep["report"]
    check(bool(report_data.get("voided_at")) and report_data.get("voided_by_name"),
          "检验报告保留作废时间和操作人")

    # 报告作废且无出库占用后，p3 可生产报废（不再退原粮）
    raw_before_p3_scrap = get_lot()["qty_remaining"]
    status, _, data = admin.post("/api/production/%d/scrap" % p3_id, {"reason": "成品过期"})
    check(status == 200 and data["business_status"] == "已报废", "解除占用后 p3 可生产报废")
    check(abs(get_lot()["qty_remaining"] - raw_before_p3_scrap) < 0.001,
          "p3 生产报废仍不退原粮")

    # 库存流水包含各冲回记录
    status, _, ledger = admin.get("/api/stock-ledger?limit=300")
    types = set(r.get("change_type") for r in ledger)
    for needed in ("原粮入库冲回", "原粮报废", "原粮报废回退", "生产领用冲回", "生产入库冲回", "生产报废", "销售出库冲回"):
        check(needed in types, "库存流水包含 %s" % needed)
    check(any(r.get("change_type") == "销售出库冲回" and r.get("source_type") == "order_void"
              for r in ledger), "销售出库冲回记录关联作废出库单")

    # 最后再报废 1 吨，验证有效报废记录保留
    remaining = get_lot()["qty_remaining"]
    if remaining > 1.0:
        status, _, scrap_active = admin.post("/api/raw/scraps", {
            "raw_lot_id": lot_id, "qty": 1.0, "reason": "结余报废"})
        check(status == 200, "有效原粮报废记录创建成功")
        status, _, scraps = admin.get("/api/raw/scraps")
        row = [s for s in scraps if s["id"] == scrap_active["scrap_id"]][0]
        check(row["status"] == "有效" and row["created_by_name"] == "admin"
              and row["reason"] == "结余报废", "原粮报废记录保留原因、操作人与有效状态")
        status, _, scraps_all = admin.get("/api/raw/scraps")
        reverted = [s for s in scraps_all if s["status"] == "已回退"]
        check(len(reverted) >= 2 and all(s.get("reverted_at") and s.get("revert_reason") for s in reverted),
              "已回退的报废记录保留回退时间与回退原因")

    # 作废/报废数据不出现在追溯有效链中
    status, _, chains = admin.get("/api/trace?q=%s" % p1_row["batch_no"])
    check(status == 200 and len(chains.get("chains") or []) == 0,
          "已作废生产批次不进入有效追溯结果")
    status, _, chains = admin.get("/api/trace?q=%s" % p3_row["batch_no"])
    check(status == 200 and len(chains.get("chains") or []) == 0,
          "已报废生产批次不进入有效追溯结果")

    # 看板统计排除作废单
    status, _, board = admin.get("/api/dashboard")
    activity_keys = [a.get("type_key") for a in board.get("recent_activity", [])]
    check(status == 200 and len(activity_keys) == 2 and all(k == "inbound" for k in activity_keys)
          and board.get("kpis", {}).get("today_production", {}).get("count") == 0
          and board.get("kpis", {}).get("today_outbound", {}).get("count") == 0,
          "看板最近动态和今日统计排除作废检斤单、作废出库单、作废与报废生产")

    print("\nALL VOID/SCRAP TESTS PASSED")


if __name__ == "__main__":
    main()
