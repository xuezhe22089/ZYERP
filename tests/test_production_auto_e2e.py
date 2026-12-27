# -*- coding: utf-8 -*-
"""生产原粮自动先进先出匹配 + 保存自动生成并签发合格检验报告 E2E 测试。

仅在临时副本空白数据库上运行，用法同 test_e2e.py：
    python tests/test_production_auto_e2e.py http://127.0.0.1:8123
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_e2e import Client, check


def main():
    from datetime import date, timedelta
    today = date.today()
    d_old = (today - timedelta(days=2)).isoformat()
    d_mid = (today - timedelta(days=1)).isoformat()
    d_now = today.isoformat()

    admin = Client()
    status, _, data = admin.post("/api/login", {"username": "admin", "password": "admin123"})
    check(status == 200, "管理员登录成功")

    def lot_rem(lot_id_):
        _, _, rows_ = admin.get("/api/raw/lots")
        return float([r for r in rows_ if r["id"] == lot_id_][0]["qty_remaining"])

    status, _, varieties = admin.get("/api/raw-varieties")
    v = [x for x in varieties if x.get("active", 1)][0]
    vid = v["id"]
    rate = float(v["yield_rate"])

    status, _, standards = admin.get("/api/standards")
    std = None
    for s in standards:
        if "19266" in s.get("name", ""):
            std = s
            break
    if std is None:
        std = standards[0]
    std_name = std["name"]
    std_grade = std.get("quality_grade") or ""

    status, _, data = admin.post("/api/products", {
        "name": "自动报告测试大米", "spec_kg": 10, "standard": std_name, "eagle_mark": True,
    })
    check(status == 200, "创建测试产品成功")
    status, _, products = admin.get("/api/products")
    product_id = [p for p in products if p["name"] == "自动报告测试大米"][0]["id"]

    base = {
        "variety_id": vid, "farmer_name": "自动匹配测试农户", "unit_price": 5000.0,
        "handler": "测试经手人", "buyer": "测试买受人",
    }
    # 三天各入一个同日批次，第一、二批各 1 吨，第三批足够多
    finished = 4.0
    raw_used = round(finished / rate + 1e-9, 2)

    def inbound(day, net_tons, farmer):
        status_, _, data_ = admin.post("/api/raw/inbound", dict(
            base, inbound_date=day, farmer_name=farmer,
            gross_weight=net_tons + 0.1, tare_weight=0.1))
        check(status_ == 200, "原粮入库 %s %.1f 吨成功" % (day, net_tons))
        return data_

    t_old = inbound(d_old, 1.0, "最早农户")
    t_mid = inbound(d_mid, 1.0, "中间农户")
    t_new = inbound(d_now, raw_used + 4.0, "最新农户")
    lot_old, lot_mid, lot_new = t_old["raw_lot_id"], t_mid["raw_lot_id"], t_new["raw_lot_id"]
    check(len({lot_old, lot_mid, lot_new}) == 3, "不同日期生成三个独立原粮日批次")

    # 1) 自动 FIFO 跨批次匹配 + 自动生成并签发合格报告 + 记忆勾选为 1
    status, _, p1 = admin.post("/api/production", {
        "product_id": product_id, "production_date": d_now, "finished_tons": finished,
        "standard": std_name, "quality_grade": std_grade, "auto_inspection_report": True,
        "usages": [{"raw_variety_id": vid, "raw_lot_id": None, "ratio_percent": 100.0}],
    })
    check(status == 200, "自动匹配生产记录保存成功: %s" % (p1.get("detail") if status != 200 else "OK"))
    check(p1.get("inspection_status") == "合格" and p1.get("auto_inspection_report") is True,
          "自动报告勾选后返回检验状态合格")
    check(bool(p1.get("inspection_report_id")) and bool(p1.get("inspection_report_no")),
          "返回自动生成的出厂检验报告编号")

    status, _, lots = admin.get("/api/raw/lots?only_available=1")
    lot_map = dict((r["id"], r) for r in lots)
    status, _, all_lots = admin.get("/api/raw/lots")
    all_map = dict((r["id"], r) for r in all_lots)
    check(abs(float(all_map[lot_old]["qty_remaining"])) < 0.001, "最早批次 1 吨全部扣完")
    check(abs(float(all_map[lot_mid]["qty_remaining"])) < 0.001, "第二批次 1 吨全部扣完")
    check(abs(float(all_map[lot_new]["qty_remaining"]) - (raw_used + 4.0 - (raw_used - 2.0))) < 0.01,
          "最新批次只扣剩余需求 %.2f 吨" % (raw_used - 2.0))

    status, _, prods = admin.get("/api/production")
    row1 = [r for r in prods if r["id"] == p1["production_id"]][0]
    usages = row1.get("usages") or []
    check(len(usages) == 3 and all(int(u.get("usage_group") or 0) == 1 for u in usages),
          "一次自动分摊写入三条领用明细且同属第 1 组")
    check([u["raw_lot_id"] for u in usages] == [lot_old, lot_mid, lot_new],
          "领用明细按批次日期先进先出顺序扣减")
    check(abs(sum(float(u["raw_used_tons"]) for u in usages) - raw_used) < 0.011,
          "三个批次扣减原粮合计 %.2f 吨" % raw_used)
    check(abs(sum(float(u["input_qty"]) for u in usages) - finished) < 0.002,
          "三个批次成品分摊合计 %.3f 吨" % finished)
    check(d_old in (row1.get("raw_batch1") or "") and d_mid in (row1.get("raw_batch1") or "")
          and d_now in (row1.get("raw_batch1") or ""), "生产列表原粮批次列展示跨批次日期")
    check(abs(float(row1.get("raw_used1") or 0) - raw_used) < 0.011, "生产列表原粮扣减列展示合计数")
    check(len(row1.get("usages") or []) == 3, "生产列表保留批次分摊明细")

    status, _, settings = admin.get("/api/settings")
    check(settings.get("production_auto_inspection_report") == "1", "勾选状态已持久化为 1")

    status, _, detail = admin.get("/api/inspection-reports/%d" % p1["inspection_report_id"])
    rep = detail["report"]
    items = detail["items"]
    check(rep["report_status"] == "已签发" and rep["result"] == "合格",
          "自动报告状态已签发且结论合格")
    check(rep["standard"] == std_name, "自动报告执行标准统一为完整执行标准：%s" % rep["standard"])
    if std_grade:
        check(rep.get("quality_grade") == std_grade, "自动报告质量等级跟随执行标准：%s" % std_grade)
    check(len(items) == 12 and all((it.get("measured_value") or "").strip() for it in items)
          and all(it.get("conclusion") == "合格" for it in items),
          "自动报告 12 项实测值齐全且单项全部合格")
    check(rep.get("sampling_qty") == "2kg" and bool(rep.get("conclusion")),
          "自动报告抽样数量固定 2kg 且含总结论")

    status, _, lots_after = admin.get("/api/finished-lots")
    fl = [x for x in lots_after if x["id"] == p1["finished_lot_id"]][0]
    check(fl["inspection_status"] == "合格", "自动生成报告后成品批次立即为合格可出库")

    # 2) 手动指定单一批次 + 不足拦截 + 不勾选报告生成待检 + 记忆 0
    status, _, fail = admin.post("/api/production", {
        "product_id": product_id, "production_date": d_now, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": vid, "raw_lot_id": lot_old, "ratio_percent": 100.0}],
    })
    check(status == 400 and "剩余" in fail.get("detail", ""), "手动选择已用完批次被拦截")

    status, _, before_rows = admin.get("/api/production")
    status, _, p2 = admin.post("/api/production", {
        "product_id": product_id, "production_date": d_now, "finished_tons": 2.0,
        "quality_grade": std_grade, "auto_inspection_report": False,
        "usages": [{"raw_variety_id": vid, "raw_lot_id": lot_new, "ratio_percent": 100.0}],
    })
    check(status == 200 and p2.get("inspection_status") == "待检", "手动指定批次保存为待检")
    status, _, after_rows = admin.get("/api/production")
    check(len(after_rows) == len(before_rows) + 1, "手动批次保存成功")
    row2 = [r for r in after_rows if r["id"] == p2["production_id"]][0]
    check(len(row2.get("usages") or []) == 1 and row2["usages"][0]["raw_lot_id"] == lot_new,
          "手动指定批次只扣减该批次")
    status, _, settings = admin.get("/api/settings")
    check(settings.get("production_auto_inspection_report") == "0", "取消勾选后记忆更新为 0")

    # 3) 两组比例：第一组 60%、第二组自动补足 40%，第二组同样支持自动匹配
    raw_before_p3 = lot_rem(lot_new)
    status, _, p3 = admin.post("/api/production", {
        "product_id": product_id, "production_date": d_now, "finished_tons": 1.0,
        "quality_grade": std_grade, "auto_inspection_report": True,
        "usages": [
            {"raw_variety_id": vid, "raw_lot_id": None, "ratio_percent": 60.0},
            {"raw_variety_id": vid, "raw_lot_id": None, "ratio_percent": 40.0},
        ],
    })
    check(status == 200 and p3.get("inspection_status") == "合格",
          "双组比例生产并自动签发成功: %s" % (p3.get("detail") if status != 200 else "OK"))
    row3 = [r for r in admin.get("/api/production")[2] if r["id"] == p3["production_id"]][0]
    g1 = [u for u in row3["usages"] if int(u.get("usage_group") or 0) == 1]
    g2 = [u for u in row3["usages"] if int(u.get("usage_group") or 0) == 2]
    check(bool(g1) and bool(g2), "两组领用明细分别记录 usage_group 1 和 2")
    check(abs(sum(float(u["raw_used_tons"]) for u in g1) - round(1.0 * 0.6 / rate + 1e-9, 2)) < 0.011,
          "第一组按 60% 比例扣减原粮")
    check(abs(sum(float(u["raw_used_tons"]) for u in g2) - round(1.0 * 0.4 / rate + 1e-9, 2)) < 0.011,
          "第二组按 40% 比例扣减原粮")
    check(abs(float(row3.get("raw_ratio1") or 0) - 60.0) < 0.001
          and abs(float(row3.get("raw_ratio2") or 0) - 40.0) < 0.001,
          "生产列表按组展示 60%/40% 比例")

    # 自动报告须先作废才能作废生产；同一批次被两组分摊时也按笔逐条冲回原粮
    status, _, data = admin.post("/api/production/%d/void" % p3["production_id"], {"reason": "测试作废"})
    check(status == 400 and "检验报告" in data.get("detail", ""), "自动签发报告的生产记录直接作废被拦截")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % p3["inspection_report_id"], {"reason": "测试作废"})
    check(status == 200, "自动生成报告可作废解锁")
    status, _, data = admin.post("/api/production/%d/void" % p3["production_id"], {"reason": "测试作废"})
    check(status == 200 and data.get("business_status") == "已作废", "同一批次多组分摊的生产记录可作废")
    check(abs(lot_rem(lot_new) - raw_before_p3) < 0.001, "生产作废按两条分摊明细全部退回原粮库存")
    status, _, ledger = admin.get("/api/stock-ledger?limit=300")
    rev_ids = [r.get("reversal_of_id") for r in ledger
               if r.get("source_type") == "production_void" and r.get("change_type") == "生产领用冲回"
               and r.get("source_id") == p3["production_id"]]
    check(len(rev_ids) == 2 and len(set(rev_ids)) == 2, "同一批次两条分摊冲回分别关联各自原始领用流水")

    # 4) 品种总库存不足时整笔拦截且不产生生产记录
    finished_before = len(admin.get("/api/production")[2])
    status, _, fail2 = admin.post("/api/production", {
        "product_id": product_id, "production_date": d_now, "finished_tons": 50.0,
        "usages": [{"raw_variety_id": vid, "raw_lot_id": None, "ratio_percent": 100.0}],
    })
    check(status == 400 and "可用库存不足" in fail2.get("detail", ""), "品种可用库存不足时提示缺口并拦截")
    check(len(admin.get("/api/production")[2]) == finished_before, "库存不足拦截后不产生生产记录")

    print("\nALL PRODUCTION AUTO MATCH / AUTO REPORT TESTS PASSED")


def product_std_guess(products, product_id):
    for p in products:
        if p["id"] == product_id:
            return p.get("standard") or ""
    return ""


if __name__ == "__main__":
    main()