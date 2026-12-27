# -*- coding: utf-8 -*-
from fastapi import HTTPException

def fetch_order_detail(conn, order_id, allow_voided=False):
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if int(row["voided"] or 0) and not allow_voided:
        raise HTTPException(status_code=400, detail="该出库单已作废，仅保留作废记录，不能查看原单用于业务操作")
    items = conn.execute(
        """SELECT oi.*, ir.report_no AS report_no
           FROM order_items oi
           LEFT JOIN inspection_reports ir ON ir.id = oi.inspection_report_id
           WHERE oi.order_id = ? ORDER BY oi.id""",
        (order_id,),
    ).fetchall()
    d = dict(row)
    d["items"] = [dict(i) for i in items]
    report_nos = []
    for i in items:
        no = i["report_no"] if "report_no" in i.keys() else None
        if no and no not in report_nos:
            report_nos.append(no)
    d["report_nos"] = report_nos
    d["total_bags"] = round(sum(float(i["bags"]) for i in items), 2)
    d["item_count"] = len(items)
    return d


def fetch_production_rows(conn, active_only=False):
    sql = "SELECT * FROM production_records"
    if active_only:
        sql += " WHERE COALESCE(business_status, '正常')='正常'"
    recs = conn.execute(sql + " ORDER BY seq, id").fetchall()
    out = []
    for rec in recs:
        usages = conn.execute(
            "SELECT * FROM production_raw_usage WHERE production_id = ? ORDER BY line_no",
            (rec["id"],),
        ).fetchall()
        lot = conn.execute(
            """SELECT fl.id AS finished_lot_id, fl.inspection_status, fl.latest_report_id,
                      fl.lot_status, fl.status_reason,
                      ir.report_no AS latest_report_no
               FROM finished_lots fl
               LEFT JOIN inspection_reports ir ON ir.id = fl.latest_report_id
               WHERE fl.production_id = ? ORDER BY fl.id LIMIT 1""",
            (rec["id"],),
        ).fetchone()
        item = dict(rec)
        item["finished_lot_id"] = lot["finished_lot_id"] if lot is not None else None
        item["inspection_status"] = lot["inspection_status"] if lot is not None else "待检"
        item["lot_status"] = (lot["lot_status"] if lot is not None else "正常") or "正常"
        item["lot_status_reason"] = lot["status_reason"] if lot is not None else ""
        item["latest_report_id"] = lot["latest_report_id"] if lot is not None else None
        item["latest_report_no"] = lot["latest_report_no"] if lot is not None else None
        item["business_status"] = item.get("business_status") or "正常"
        item["eagle_mark"] = "是" if rec["eagle_mark"] else "否"
        item["raw_variety1"] = ""
        item["raw_batch1"] = ""
        item["raw_used1"] = None
        item["raw_ratio1"] = None
        item["raw_variety2"] = ""
        item["raw_batch2"] = ""
        item["raw_used2"] = None
        item["raw_ratio2"] = None
        item["usages"] = [dict(u) for u in usages]
        groups = {}
        for u in usages:
            g = int(u["usage_group"]) if "usage_group" in u.keys() and u["usage_group"] else len(groups) + 1
            grp = groups.setdefault(g, {"variety": "", "batches": [], "used": 0.0, "ratio": None})
            if not grp["variety"]:
                grp["variety"] = u["raw_variety_name"] or ""
            batch_text = u["raw_batch_date"] or u["raw_batch_no"] or ""
            if batch_text and batch_text not in grp["batches"]:
                grp["batches"].append(batch_text)
            grp["used"] += float(u["raw_used_tons"] or 0)
            if grp["ratio"] is None and u["ratio_percent"] is not None:
                grp["ratio"] = u["ratio_percent"]
        for n in (1, 2):
            grp = groups.get(n)
            if grp:
                item["raw_variety%d" % n] = grp["variety"]
                item["raw_batch%d" % n] = "、".join(grp["batches"])
                item["raw_used%d" % n] = round(grp["used"], 3)
                item["raw_ratio%d" % n] = grp["ratio"]
        out.append(item)
    return out
