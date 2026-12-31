# -*- coding: utf-8 -*-
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

import database
from auth import get_current_user, require_roles
from common import (_require_reason, get_settings_dict,
                    parse_business_date_or_400, parse_date_or_400)
from schemas import RawInboundIn, RawScrapIn, RawScrapRevertIn, VoidIn

router = APIRouter()

def _first_ledger_id(conn, source_type, source_id, change_type):
    row = conn.execute(
        """SELECT id FROM stock_ledger
           WHERE source_type=? AND source_id=? AND change_type=?
           ORDER BY id DESC LIMIT 1""",
        (source_type, source_id, change_type),
    ).fetchone()
    return row["id"] if row else None


@router.get("/api/raw/inbound")
def list_raw_inbound(
    start_date: str = "",
    end_date: str = "",
    variety_id: Optional[int] = None,
    farmer: str = "",
    limit: int = 300,
    include_voided: int = 1,
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员", "入库员"])
    conn = database.connect()
    try:
        sql = """SELECT w.*, v.name AS variety_name, l.batch_no AS batch_no,
                      COALESCE(w.voided, 0) AS voided
               FROM weigh_tickets w
               JOIN raw_varieties v ON v.id = w.variety_id
               LEFT JOIN raw_lots l ON l.id = w.raw_lot_id
               WHERE 1=1"""
        params: List[Any] = []
        if not include_voided:
            sql += " AND COALESCE(w.voided, 0)=0"
        if start_date.strip():
            start_date = parse_date_or_400(start_date, "起始日期")
            sql += " AND w.inbound_date >= ?"
            params.append(start_date)
        if end_date.strip():
            end_date = parse_date_or_400(end_date, "截止日期")
            sql += " AND w.inbound_date <= ?"
            params.append(end_date)
        if variety_id:
            sql += " AND w.variety_id = ?"
            params.append(variety_id)
        if farmer.strip():
            sql += " AND w.farmer_name LIKE ?"
            params.append("%" + farmer.strip() + "%")
        sql += " ORDER BY w.id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 2000)))
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/raw/inbound/used-tares")
def raw_inbound_used_tares(date: str = "", user: Dict[str, Any] = Depends(get_current_user)):
    """只返回某日已用皮重清单，供手机端拆车计算器避开同日重复皮重。"""
    require_roles(user, ["管理员", "入库员"])
    day = parse_business_date_or_400(date, "入库日期")
    conn = database.connect()
    try:
        rows = conn.execute(
            "SELECT tare_weight FROM weigh_tickets WHERE inbound_date = ? AND COALESCE(voided, 0)=0 ORDER BY id",
            (day,),
        ).fetchall()
        tares = []
        for row in rows:
            val = round(float(row["tare_weight"] or 0), 2)
            if val > 0 and val not in tares:
                tares.append(val)
        return {"date": day, "tares": tares}
    finally:
        conn.close()


@router.post("/api/raw/inbound")
def create_raw_inbound(payload: RawInboundIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "入库员"])
    inbound_date = parse_business_date_or_400(payload.inbound_date, "入库日期")
    if payload.unit_price <= 0:
        raise HTTPException(status_code=400, detail="入库单价必须大于 0")
    farmer_name = payload.farmer_name.strip()
    if not farmer_name:
        raise HTTPException(status_code=400, detail="请填写农户姓名")
    gross_weight = round(payload.gross_weight, 3)
    tare_weight = round(payload.tare_weight, 3)
    net_weight = round(gross_weight - tare_weight, 3)
    if gross_weight <= 0:
        raise HTTPException(status_code=400, detail="毛重必须大于 0")
    if net_weight <= 0:
        raise HTTPException(status_code=400, detail="净重必须大于 0，请检查毛重和皮重")
    split_group = payload.split_group.strip() if payload.split_group else None
    split_provided = bool(split_group) or any(
        v is not None for v in (payload.split_car_no, payload.split_car_total, payload.split_amount)
    )
    split_complete = bool(split_group) and all(
        v is not None for v in (payload.split_car_no, payload.split_car_total, payload.split_amount)
    )
    if split_provided and not split_complete:
        raise HTTPException(status_code=400, detail="拆车批次、车号、总车数和金额必须同时提供")
    if split_provided:
        if payload.split_car_total < 2:
            raise HTTPException(status_code=400, detail="拆车总车数至少为 2")
        if not (1 <= payload.split_car_no <= payload.split_car_total):
            raise HTTPException(status_code=400, detail="拆车车号必须在 1 到总车数之间")
        if payload.unit_price <= 0:
            raise HTTPException(status_code=400, detail="拆车单价必须大于 0")
        # 拆车清单里该车金额是最终金额（最后一车含补差），不能再用标准吨价重算覆盖
        amount = round(float(payload.split_amount), 2)
        if amount <= 0:
            raise HTTPException(status_code=400, detail="拆车金额必须大于 0")
        if payload.split_car_no < payload.split_car_total:
            expected_amount = round(net_weight * payload.unit_price, 2)
            if abs(amount - expected_amount) > 0.005:
                raise HTTPException(status_code=400, detail="前序车辆金额必须按净重 × 标准吨价计算")
            effective_unit_price = round(payload.unit_price, 4)
        else:
            effective_unit_price = round(amount / net_weight, 4)
    else:
        amount = round(net_weight * payload.unit_price, 2)
        effective_unit_price = round(payload.unit_price, 4)
    if net_weight > 40.000 and not payload.confirm_over_40:
        raise HTTPException(
            status_code=409,
            detail="净重 %.2f 吨超过单车 40 吨上限，确认要按这一车保存吗？" % net_weight,
        )

    tare3 = round(tare_weight, 3)
    duplicate_tare = False
    with database.tx() as conn:
        variety = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (payload.variety_id,)).fetchone()
        if variety is None:
            raise HTTPException(status_code=400, detail="原粮品种不存在")
        if split_provided:
            group_rows = conn.execute(
                "SELECT split_car_total, variety_id, inbound_date, COALESCE(voided, 0) AS voided FROM weigh_tickets WHERE split_group=?",
                (split_group,),
            ).fetchall()
            if any(int(r["split_car_total"] or 0) != int(payload.split_car_total) for r in group_rows):
                raise HTTPException(status_code=400, detail="同一拆车批次的总车数不一致")
            if any(int(r["voided"] or 0) for r in group_rows):
                raise HTTPException(status_code=400, detail="该拆车批次已作废，请重新发起拆车录入")
            if any(r["variety_id"] != payload.variety_id or r["inbound_date"] != inbound_date
                   for r in group_rows):
                raise HTTPException(status_code=400, detail="同一拆车批次必须保持同一品种和入库日期")
            dup_split = conn.execute(
                "SELECT ticket_no FROM weigh_tickets WHERE split_group=? AND split_car_no=? AND COALESCE(voided, 0)=0",
                (split_group, payload.split_car_no),
            ).fetchone()
            if dup_split is not None:
                raise HTTPException(
                    status_code=400,
                    detail="该拆车批次第 %d 车已保存（%s）" % (payload.split_car_no, dup_split["ticket_no"]),
                )
        dup = conn.execute(
            """SELECT ticket_no FROM weigh_tickets
               WHERE variety_id=? AND inbound_date=? AND round(tare_weight,3)=?
                 AND COALESCE(voided, 0)=0
               ORDER BY id LIMIT 1""",
            (payload.variety_id, inbound_date, tare3),
        ).fetchone()
        if dup is not None:
            duplicate_tare = True
            if not payload.confirm_duplicate_tare:
                raise HTTPException(
                    status_code=409,
                    detail="同日同品种已有皮重 %.2f 吨的记录（%s），确认要重复录入吗？" % (tare3, dup["ticket_no"]),
                )
        settings = get_settings_dict(conn)
        manager = payload.manager.strip() or ""
        handler = payload.handler.strip() or settings.get("default_handler", "")
        buyer = payload.buyer.strip() or settings.get("default_buyer", "")

        prefix = "JJ" + inbound_date.replace("-", "") + "-"
        last = conn.execute(
            "SELECT ticket_no FROM weigh_tickets WHERE ticket_no LIKE ? ORDER BY ticket_no DESC LIMIT 1",
            (prefix + "%",),
        ).fetchone()
        seq = 1
        if last is not None:
            try:
                seq = int(last["ticket_no"].split("-")[-1]) + 1
            except ValueError:
                seq = 1
        ticket_no = prefix + ("%03d" % seq)

        lot = conn.execute(
            "SELECT * FROM raw_lots WHERE variety_id=? AND batch_date=?",
            (payload.variety_id, inbound_date),
        ).fetchone()
        if lot is None:
            batch_no = "%s-%02d" % (inbound_date.replace("-", ""), payload.variety_id)
            cur = conn.execute(
                """INSERT INTO raw_lots(variety_id, batch_date, batch_no, qty_in, qty_used, qty_remaining,
                                        total_cost, avg_price, created_at)
                   VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)""",
                (
                    payload.variety_id,
                    inbound_date,
                    batch_no,
                    net_weight,
                    net_weight,
                    amount,
                    round(amount / net_weight, 2),
                    database.now_str(),
                ),
            )
            raw_lot_id = cur.lastrowid
        else:
            new_qty = round(float(lot["qty_in"]) + net_weight, 3)
            new_rem = round(float(lot["qty_remaining"]) + net_weight, 3)
            new_cost = round(float(lot["total_cost"]) + amount, 2)
            raw_lot_id = lot["id"]
            batch_no = lot["batch_no"]
            conn.execute(
                """UPDATE raw_lots SET qty_in=?, qty_remaining=?, total_cost=?, avg_price=? WHERE id=?""",
                (new_qty, new_rem, new_cost, round(new_cost / new_qty, 2), raw_lot_id),
            )

        split_car_no = payload.split_car_no if payload.split_car_no is not None else None
        split_car_total = payload.split_car_total if payload.split_car_total is not None else None
        cur = conn.execute(
            """INSERT INTO weigh_tickets(ticket_no, inbound_date, variety_id, farmer_name, id_card, phone, address,
                                         gross_weight, tare_weight, net_weight, unit_price, amount, manager, handler,
                                         buyer, remark, raw_lot_id, split_group, split_car_no, split_car_total,
                                         created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ticket_no,
                inbound_date,
                payload.variety_id,
                farmer_name,
                payload.id_card.strip(),
                payload.phone.strip(),
                payload.address.strip(),
                gross_weight,
                tare_weight,
                net_weight,
                effective_unit_price,
                amount,
                manager,
                handler,
                buyer,
                payload.remark.strip(),
                raw_lot_id,
                split_group,
                split_car_no,
                split_car_total,
                user["id"],
                database.now_str(),
            ),
        )
        ticket_id = cur.lastrowid
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark)
               VALUES (?, 'raw', ?, ?, ?, '原粮入库', 'in', ?, 'weigh_ticket', ?, ?, ?, ?)""",
            (
                database.now_str(),
                raw_lot_id,
                variety["name"],
                batch_no,
                net_weight,
                ticket_id,
                ticket_no,
                user["username"],
                "农户：%s" % farmer_name,
            ),
        )
        database.log_action(conn, user, "原粮检斤入库", "%s %s %.2f吨" % (ticket_no, variety["name"], net_weight))

    return {
        "ok": True,
        "ticket_id": ticket_id,
        "ticket_no": ticket_no,
        "net_weight": net_weight,
        "amount": amount,
        "raw_lot_id": raw_lot_id,
        "duplicate_tare": duplicate_tare,
    }


@router.post("/api/raw/inbound/{ticket_id}/void")
def void_raw_inbound(
    ticket_id: int,
    payload: VoidIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "作废")
    with database.tx() as conn:
        ticket = conn.execute("SELECT * FROM weigh_tickets WHERE id=?", (ticket_id,)).fetchone()
        if ticket is None:
            raise HTTPException(status_code=404, detail="检斤单不存在")
        if int(ticket["voided"] or 0):
            raise HTTPException(status_code=400, detail="该检斤单已作废，不能重复操作")
        split_group = (ticket["split_group"] or "").strip()
        if split_group:
            group_rows = conn.execute(
                "SELECT * FROM weigh_tickets WHERE split_group=? ORDER BY split_car_no, id",
                (split_group,),
            ).fetchall()
            if any(int(r["voided"] or 0) for r in group_rows):
                raise HTTPException(status_code=400, detail="该拆车批次内已有作废记录，不能部分再作废")
            scope = list(group_rows)
        else:
            scope = [ticket]
        if not scope:
            raise HTTPException(status_code=400, detail="没有可作废的检斤单")

        lot_void_qty = {}
        lot_void_amount = {}
        for row in scope:
            lot_id = row["raw_lot_id"]
            if lot_id is None:
                raise HTTPException(status_code=400, detail="检斤单未关联原粮批次，无法自动冲回")
            lot_void_qty[lot_id] = lot_void_qty.get(lot_id, 0.0) + float(row["net_weight"] or 0)
            lot_void_amount[lot_id] = lot_void_amount.get(lot_id, 0.0) + float(row["amount"] or 0)

        for lot_id in lot_void_qty:
            usage = conn.execute(
                """SELECT pr.batch_no, pr.product_name, pr.business_status
                   FROM production_raw_usage pu
                   JOIN production_records pr ON pr.id = pu.production_id
                   WHERE pu.raw_lot_id=? AND COALESCE(pr.business_status, '正常') <> '已作废'
                   ORDER BY pr.id LIMIT 1""",
                (lot_id,),
            ).fetchone()
            if usage is not None:
                raise HTTPException(
                    status_code=400,
                    detail="原粮批次已有有效生产领用（%s %s），请先作废对应生产记录" % (
                        usage["batch_no"], usage["product_name"]),
                )
            scrap = conn.execute(
                "SELECT id FROM raw_scrap_records WHERE raw_lot_id=? AND status='有效' LIMIT 1",
                (lot_id,),
            ).fetchone()
            if scrap is not None:
                raise HTTPException(status_code=400, detail="原粮批次存在未回退的报废记录，请先回退报废")

            lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (lot_id,)).fetchone()
            if lot is None:
                raise HTTPException(status_code=400, detail="原粮批次不存在")
            void_qty = round(lot_void_qty[lot_id], 3)
            void_amount = round(lot_void_amount[lot_id], 2)
            new_qty_in = round(float(lot["qty_in"] or 0) - void_qty, 3)
            new_cost = round(float(lot["total_cost"] or 0) - void_amount, 2)
            new_rem = round(float(lot["qty_remaining"] or 0) - void_qty, 3)
            if new_qty_in < -0.0005 or new_rem < -0.0005:
                raise HTTPException(status_code=400, detail="原粮批次库存与检斤单不一致，无法作废")
            if abs(new_qty_in) < 0.0005:
                new_qty_in = 0.0
                new_cost = 0.0
                new_rem = 0.0
            elif abs(new_cost) < 0.005:
                new_cost = 0.0
            avg_price = round(new_cost / new_qty_in, 2) if new_qty_in > 0 else 0.0
            conn.execute(
                "UPDATE raw_lots SET qty_in=?, qty_remaining=?, total_cost=?, avg_price=? WHERE id=?",
                (new_qty_in, max(new_rem, 0.0), new_cost, avg_price, lot_id),
            )

        now = database.now_str()
        voided_ids = []
        for row in scope:
            conn.execute(
                """UPDATE weigh_tickets SET voided=1, void_reason=?, voided_at=?, voided_by_name=?
                   WHERE id=?""",
                (reason, now, user.get("username", ""), row["id"]),
            )
            orig_id = _first_ledger_id(conn, "weigh_ticket", row["id"], "原粮入库")
            variety = conn.execute(
                "SELECT name FROM raw_varieties WHERE id=?", (row["variety_id"],)
            ).fetchone()
            lot = conn.execute("SELECT batch_no FROM raw_lots WHERE id=?", (row["raw_lot_id"],)).fetchone()
            conn.execute(
                """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                            qty, source_type, source_id, source_no, operator, remark, reversal_of_id)
                   VALUES (?, 'raw', ?, ?, ?, '原粮入库冲回', 'out', ?, 'weigh_ticket_void', ?, ?, ?, ?, ?)""",
                (
                    now,
                    row["raw_lot_id"],
                    variety["name"] if variety else "",
                    lot["batch_no"] if lot else "",
                    row["net_weight"],
                    row["id"],
                    row["ticket_no"],
                    user.get("username", ""),
                    "作废原因：%s" % reason,
                    orig_id,
                ),
            )
            voided_ids.append(row["id"])
        database.log_action(
            conn,
            user,
            "作废原粮检斤单",
            "、".join(r["ticket_no"] for r in scope) + "；原因：" + reason,
        )
    return {"ok": True, "voided_ticket_ids": voided_ids, "voided_count": len(voided_ids)}


@router.get("/api/raw/lots")
def list_raw_lots(only_available: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员", "入库员"])
    conn = database.connect()
    try:
        sql = """SELECT l.*, v.name AS variety_name, v.yield_rate
                 FROM raw_lots l JOIN raw_varieties v ON v.id = l.variety_id"""
        if only_available:
            sql += " WHERE l.qty_remaining > 0.0005"
        sql += " ORDER BY l.batch_date ASC, l.variety_id ASC"
        return [dict(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


@router.get("/api/raw/scraps")
def list_raw_scraps(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "入库员"])
    conn = database.connect()
    try:
        rows = conn.execute(
            """SELECT s.*, l.batch_no, l.batch_date, l.qty_in, l.qty_remaining, l.qty_scrapped,
                      v.name AS variety_name
               FROM raw_scrap_records s
               JOIN raw_lots l ON l.id = s.raw_lot_id
               JOIN raw_varieties v ON v.id = l.variety_id
               ORDER BY s.id DESC"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.post("/api/raw/scraps")
def create_raw_scrap(payload: RawScrapIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason, "报废")
    qty = round(float(payload.qty or 0), 3)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="报废数量必须大于 0")
    with database.tx() as conn:
        lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (payload.raw_lot_id,)).fetchone()
        if lot is None:
            raise HTTPException(status_code=404, detail="原粮批次不存在")
        remaining = float(lot["qty_remaining"] or 0)
        if qty > remaining + 1e-6:
            raise HTTPException(
                status_code=400,
                detail="报废数量 %.2f 吨超过当前可用库存 %.2f 吨" % (qty, remaining),
            )
        new_rem = round(remaining - qty, 3)
        if abs(new_rem) < 0.0005:
            new_rem = 0.0
        new_scrapped = round(float(lot["qty_scrapped"] or 0) + qty, 3)
        now = database.now_str()
        cur = conn.execute(
            """INSERT INTO raw_scrap_records(raw_lot_id, qty, reason, status, created_by,
                                             created_by_name, created_at)
               VALUES (?, ?, ?, '有效', ?, ?, ?)""",
            (lot["id"], qty, reason, user["id"], user.get("username", ""), now),
        )
        scrap_id = cur.lastrowid
        conn.execute(
            "UPDATE raw_lots SET qty_remaining=?, qty_scrapped=? WHERE id=?",
            (new_rem, new_scrapped, lot["id"]),
        )
        variety = conn.execute("SELECT name FROM raw_varieties WHERE id=?", (lot["variety_id"],)).fetchone()
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark)
               VALUES (?, 'raw', ?, ?, ?, '原粮报废', 'out', ?, 'raw_scrap', ?, ?, ?, ?)""",
            (
                now,
                lot["id"],
                variety["name"] if variety else "",
                lot["batch_no"],
                qty,
                scrap_id,
                lot["batch_no"],
                user.get("username", ""),
                "报废原因：%s" % reason,
            ),
        )
        database.log_action(
            conn,
            user,
            "原粮报废",
            "%s 报废 %.2f 吨；原因：%s" % (lot["batch_no"], qty, reason),
        )
    return {"ok": True, "scrap_id": scrap_id, "qty": qty, "qty_remaining": new_rem, "qty_scrapped": new_scrapped}


@router.post("/api/raw/scraps/{scrap_id}/revert")
def revert_raw_scrap(
    scrap_id: int,
    payload: RawScrapRevertIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "回退操作")
    with database.tx() as conn:
        scrap = conn.execute("SELECT * FROM raw_scrap_records WHERE id=?", (scrap_id,)).fetchone()
        if scrap is None:
            raise HTTPException(status_code=404, detail="原粮报废记录不存在")
        if scrap["status"] != "有效":
            raise HTTPException(status_code=400, detail="该报废记录已回退，不能重复操作")
        lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (scrap["raw_lot_id"],)).fetchone()
        if lot is None:
            raise HTTPException(status_code=404, detail="原粮批次不存在")
        qty = float(scrap["qty"] or 0)
        new_rem = round(float(lot["qty_remaining"] or 0) + qty, 3)
        new_scrapped = round(max(float(lot["qty_scrapped"] or 0) - qty, 0.0), 3)
        if new_rem > float(lot["qty_in"] or 0) - float(lot["qty_used"] or 0) + 0.001:
            raise HTTPException(status_code=400, detail="回退后库存超过批次可用数量，无法回退")
        now = database.now_str()
        conn.execute(
            "UPDATE raw_lots SET qty_remaining=?, qty_scrapped=? WHERE id=?",
            (new_rem, new_scrapped, lot["id"]),
        )
        conn.execute(
            """UPDATE raw_scrap_records SET status='已回退', reverted_by=?, reverted_by_name=?,
                   reverted_at=?, revert_reason=? WHERE id=?""",
            (user["id"], user.get("username", ""), now, reason, scrap_id),
        )
        variety = conn.execute("SELECT name FROM raw_varieties WHERE id=?", (lot["variety_id"],)).fetchone()
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark, reversal_of_id)
               VALUES (?, 'raw', ?, ?, ?, '原粮报废回退', 'in', ?, 'raw_scrap_revert', ?, ?, ?, ?, ?)""",
            (
                now,
                lot["id"],
                variety["name"] if variety else "",
                lot["batch_no"],
                qty,
                scrap_id,
                lot["batch_no"],
                user.get("username", ""),
                "回退原因：%s；原报废原因：%s" % (reason, scrap["reason"] or ""),
                _first_ledger_id(conn, "raw_scrap", scrap_id, "原粮报废"),
            ),
        )
        database.log_action(
            conn,
            user,
            "原粮报废回退",
            "%s 加回 %.2f 吨；原因：%s" % (lot["batch_no"], qty, reason),
        )
    return {"ok": True, "scrap_id": scrap_id, "qty_remaining": new_rem, "qty_scrapped": new_scrapped}
