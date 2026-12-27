# -*- coding: utf-8 -*-
from fastapi import HTTPException

import database


def get_production_record(conn, production_id):
    return conn.execute(
        "SELECT * FROM production_records WHERE id=?", (production_id,)
    ).fetchone()


def get_production_lot(conn, production_id):
    return conn.execute(
        "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1",
        (production_id,),
    ).fetchone()


def get_active_order_for_lot(conn, lot_id):
    """返回占用该成品批次的有效出库单（仅含 order_no），没有则返回 None。"""
    return conn.execute(
        """SELECT o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE oi.finished_lot_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id LIMIT 1""",
        (lot_id,),
    ).fetchone()


def get_pending_scrap_request(conn, request_type, target_id):
    return conn.execute(
        """SELECT id FROM scrap_requests
           WHERE request_type=? AND target_id=? AND status='待审批' LIMIT 1""",
        (request_type, target_id),
    ).fetchone()


def get_pending_production_scrap_for_lot(conn, finished_lot_id):
    return conn.execute(
        """SELECT sr.id FROM scrap_requests sr
           JOIN finished_lots fl ON fl.production_id=sr.target_id
           WHERE sr.request_type='production' AND sr.status='待审批' AND fl.id=?
           LIMIT 1""",
        (finished_lot_id,),
    ).fetchone()


def ensure_no_pending_production_request(conn, production_id):
    pending = get_pending_scrap_request(conn, "production", production_id)
    if pending is not None:
        raise HTTPException(status_code=400, detail="该生产记录有待审批申请，请先在管理申请中审批")


def validate_production_for_stock_action(conn, production_id, action_label):
    """成品生产作废/报废前的公共库存校验。

    校验顺序与文案与拆分前保持一致：
    生产记录存在 → 业务状态正常 → 成品批次存在 → 无未作废检验报告 → 未被有效出库单占用。
    action_label 使用“作废”或“报废”。
    """
    rec = get_production_record(conn, production_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="生产记录不存在")
    status = (rec["business_status"] or "正常").strip()
    if status != "正常":
        raise HTTPException(
            status_code=400,
            detail="该生产记录%s，不能%s" % (status, action_label),
        )
    lot = get_production_lot(conn, production_id)
    if lot is None:
        raise HTTPException(
            status_code=400,
            detail="生产记录未关联成品批次，无法%s" % action_label,
        )
    report = conn.execute(
        """SELECT report_no FROM inspection_reports
           WHERE finished_lot_id=? AND report_status<>'已作废' ORDER BY id DESC LIMIT 1""",
        (lot["id"],),
    ).fetchone()
    if report is not None:
        raise HTTPException(
            status_code=400,
            detail="成品批次存在未作废检验报告（%s），请先作废检验报告" % report["report_no"],
        )
    order = get_active_order_for_lot(conn, lot["id"])
    if order is not None:
        raise HTTPException(
            status_code=400,
            detail="成品批次已用于有效出库单（%s），请先作废出库单" % order["order_no"],
        )
    return rec, lot


def freeze_finished_lot(conn, lot):
    """冻结整批成品库存并返回冻结数量。"""
    frozen_qty = round(float(lot["qty_remaining"] or 0), 3)
    if frozen_qty <= 0.0005:
        raise HTTPException(status_code=400, detail="成品批次已无可冻结库存")
    conn.execute("UPDATE finished_lots SET qty_remaining=0 WHERE id=?", (lot["id"],))
    return frozen_qty


def unfreeze_finished_lot(conn, lot, frozen_qty):
    """解冻整批成品库存并返回解冻数量。"""
    if (lot["lot_status"] or "正常").strip() != "正常":
        raise HTTPException(
            status_code=400,
            detail="成品批次%s，无法解冻" % lot["lot_status"],
        )
    new_rem = round(float(lot["qty_remaining"] or 0) + frozen_qty, 3)
    if new_rem > float(lot["qty_in"] or 0) + 0.001:
        raise HTTPException(status_code=400, detail="成品批次库存异常，无法解冻")
    conn.execute(
        "UPDATE finished_lots SET qty_remaining=? WHERE id=?",
        (new_rem, lot["id"]),
    )
    return frozen_qty


def _void_production_tx(conn, production_id, reason, user, frozen_qty=0.0):
    rec, lot = validate_production_for_stock_action(conn, production_id, "作废")

    usages = conn.execute(
        "SELECT * FROM production_raw_usage WHERE production_id=? ORDER BY line_no",
        (production_id,),
    ).fetchall()
    now = database.now_str()
    username = user.get("username", "")
    orig_ledger_by_lot = {}
    for ledger_row in conn.execute(
        """SELECT id, item_id FROM stock_ledger
           WHERE source_type='production' AND source_id=? AND change_type='生产领用'
           ORDER BY id ASC""",
        (production_id,),
    ).fetchall():
        orig_ledger_by_lot.setdefault(ledger_row["item_id"], []).append(ledger_row["id"])
    for u in usages:
        raw_lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (u["raw_lot_id"],)).fetchone()
        if raw_lot is None:
            raise HTTPException(status_code=400, detail="原粮批次不存在，无法冲回原粮")
        qty = float(u["raw_used_tons"] or 0)
        new_used = round(max(float(raw_lot["qty_used"] or 0) - qty, 0.0), 3)
        new_rem = round(float(raw_lot["qty_remaining"] or 0) + qty, 3)
        if new_rem > float(raw_lot["qty_in"] or 0) - float(raw_lot["qty_scrapped"] or 0) + 0.001:
            raise HTTPException(status_code=400, detail="原粮批次库存异常，无法冲回领用")
        conn.execute(
            "UPDATE raw_lots SET qty_used=?, qty_remaining=? WHERE id=?",
            (new_used, new_rem, raw_lot["id"]),
        )
        orig_id = None
        pending = orig_ledger_by_lot.get(raw_lot["id"]) or []
        if pending:
            orig_id = pending.pop(0)
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark, reversal_of_id)
               VALUES (?, 'raw', ?, ?, ?, '生产领用冲回', 'in', ?, 'production_void', ?, ?, ?, ?, ?)""",
            (
                now,
                raw_lot["id"],
                u["raw_variety_name"],
                raw_lot["batch_no"],
                qty,
                production_id,
                rec["batch_no"],
                username,
                "生产作废，原粮退回；原因：%s" % reason,
                orig_id,
            ),
        )

    finished_qty = round(float(frozen_qty or 0), 3)
    if finished_qty <= 0.0005:
        finished_qty = float(lot["qty_remaining"] or lot["qty_in"] or 0)
    conn.execute(
        """UPDATE finished_lots SET qty_remaining=0, lot_status='已作废', status_reason=?, status_at=?
           WHERE id=?""",
        (reason, now, lot["id"]),
    )
    orig_in = conn.execute(
        """SELECT id FROM stock_ledger
           WHERE source_type='production' AND source_id=? AND change_type='生产入库'
             AND item_id=? ORDER BY id DESC LIMIT 1""",
        (production_id, lot["id"]),
    ).fetchone()
    conn.execute(
        """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                    qty, source_type, source_id, source_no, operator, remark, reversal_of_id)
           VALUES (?, 'finished', ?, ?, ?, '生产入库冲回', 'out', ?, 'production_void', ?, ?, ?, ?, ?)""",
        (
            now,
            lot["id"],
            lot["product_name"],
            lot["batch_no"],
            finished_qty,
            production_id,
            rec["batch_no"],
            username,
            "生产作废，成品库存冲回；原因：%s" % reason,
            orig_in["id"] if orig_in else None,
        ),
    )
    conn.execute(
        """UPDATE production_records SET business_status='已作废', status_reason=?, status_at=?,
               status_by_name=? WHERE id=?""",
        (reason, now, username, production_id),
    )
    database.log_action(
        conn,
        user,
        "作废生产记录",
        "批次 %s %s；原因：%s" % (rec["batch_no"], rec["product_name"], reason),
    )
    return {"ok": True, "production_id": production_id, "batch_no": rec["batch_no"], "business_status": "已作废"}


def _scrap_production_tx(conn, production_id, reason, user, frozen_qty=0.0):
    rec, lot = validate_production_for_stock_action(conn, production_id, "报废")
    qty = round(float(frozen_qty or 0), 3)
    if qty <= 0.0005:
        qty = round(float(lot["qty_remaining"] or 0), 3)
    if qty <= 0.0005:
        raise HTTPException(status_code=400, detail="成品批次已无可扣除库存")
    now = database.now_str()
    username = user.get("username", "")
    conn.execute(
        """UPDATE finished_lots SET qty_remaining=0, lot_status='已报废', status_reason=?, status_at=?
           WHERE id=?""",
        (reason, now, lot["id"]),
    )
    conn.execute(
        """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                    qty, source_type, source_id, source_no, operator, remark)
           VALUES (?, 'finished', ?, ?, ?, '生产报废', 'out', ?, 'production_scrap', ?, ?, ?, ?)""",
        (
            now,
            lot["id"],
            lot["product_name"],
            lot["batch_no"],
            qty,
            production_id,
            rec["batch_no"],
            username,
            "按过期垃圾处理，原粮不退回；原因：%s" % reason,
        ),
    )
    conn.execute(
        """UPDATE production_records SET business_status='已报废', status_reason=?, status_at=?,
               status_by_name=? WHERE id=?""",
        (reason, now, username, production_id),
    )
    database.log_action(
        conn,
        user,
        "生产报废",
        "批次 %s %s 扣除成品库存 %.2f 吨；原因：%s" % (
            rec["batch_no"], rec["product_name"], qty, reason),
    )
    return {"ok": True, "production_id": production_id, "batch_no": rec["batch_no"],
            "business_status": "已报废", "scrapped_qty": qty}


def _void_order_tx(conn, order_id, reason, user):
    order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        raise HTTPException(status_code=404, detail="出库单不存在")
    if int(order["voided"] or 0):
        raise HTTPException(status_code=400, detail="该出库单已作废，不能重复冲回")
    items = conn.execute(
        "SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order_id,)
    ).fetchall()
    now = database.now_str()
    username = user.get("username", "")
    for item in items:
        lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (item["finished_lot_id"],)).fetchone()
        if lot is None:
            raise HTTPException(status_code=400, detail="出库单关联的成品批次不存在，无法冲回")
        qty = float(item["weight_tons"] or 0)
        new_rem = round(float(lot["qty_remaining"] or 0) + qty, 3)
        if new_rem > float(lot["qty_in"] or 0) + 0.001:
            raise HTTPException(
                status_code=400,
                detail="成品批次 %s 冲回后库存超过入库数量，无法作废" % lot["batch_no"],
            )
        conn.execute(
            "UPDATE finished_lots SET qty_remaining=? WHERE id=?",
            (new_rem, lot["id"]),
        )
        orig = conn.execute(
            """SELECT id FROM stock_ledger
               WHERE source_type='order' AND source_id=? AND change_type='销售出库'
                 AND item_id=? ORDER BY id DESC LIMIT 1""",
            (order_id, lot["id"]),
        ).fetchone()
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark, reversal_of_id)
               VALUES (?, 'finished', ?, ?, ?, '销售出库冲回', 'in', ?, 'order_void', ?, ?, ?, ?, ?)""",
            (
                now,
                lot["id"],
                item["product_name"],
                item["batch_no"],
                qty,
                order_id,
                order["order_no"],
                username,
                "出库单作废，成品退回；原因：%s；原销售批次 %s" % (reason, item["batch_no"]),
                orig["id"] if orig else None,
            ),
        )
    conn.execute(
        """UPDATE sales_records SET voided=1, void_reason=?, voided_at=? WHERE order_id=?""",
        (reason, now, order_id),
    )
    conn.execute(
        """UPDATE orders SET voided=1, void_reason=?, voided_at=?, voided_by_name=? WHERE id=?""",
        (reason, now, username, order_id),
    )
    database.log_action(
        conn,
        user,
        "作废出库单",
        "%s %s；原因：%s" % (order["order_no"], order["customer_name"], reason),
    )
    return {"ok": True, "order_id": order_id, "order_no": order["order_no"], "voided": 1}
