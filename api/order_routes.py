# -*- coding: utf-8 -*-
from datetime import datetime, timedelta
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

import database
import inspection_api
from auth import get_current_user, require_roles
from common import (_require_reason, get_settings_dict,
                    parse_business_date_or_400)
from schemas import OrderIn, VoidIn
from services.queries import fetch_order_detail
from services.stock_tx import _void_order_tx

router = APIRouter()

@router.get("/api/orders")
def list_orders(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM orders ORDER BY id DESC LIMIT 300").fetchall()]
        return [fetch_order_detail(conn, oid, allow_voided=True) for oid in ids]
    finally:
        conn.close()


@router.get("/api/orders/{order_id}")
def get_order(order_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        return fetch_order_detail(conn, order_id)
    finally:
        conn.close()


@router.post("/api/orders")
def create_order(payload: OrderIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    sales_region = payload.sales_region.strip()
    customer_name = payload.customer_name.strip()
    if not sales_region:
        raise HTTPException(status_code=400, detail="请填写销售地区")
    if not customer_name:
        raise HTTPException(status_code=400, detail="请填写企业名称")
    if not payload.items:
        raise HTTPException(status_code=400, detail="请至少添加一行产品")
    if len(payload.items) > 8:
        raise HTTPException(status_code=400, detail="出库单最多 8 行产品")
    order_date = parse_business_date_or_400(payload.order_date, "出库日期")

    with database.tx() as conn:
        norm_items = []
        lot_requirements = {}
        for idx, it in enumerate(payload.items, start=1):
            lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (it.finished_lot_id,)).fetchone()
            if lot is None:
                raise HTTPException(status_code=400, detail="第 %d 行成品批次不存在" % idx)
            pending = conn.execute(
                """SELECT sr.id FROM scrap_requests sr
                   JOIN finished_lots fl ON fl.production_id=sr.target_id
                   WHERE sr.request_type='production' AND sr.status='待审批' AND fl.id=?
                   LIMIT 1""",
                (lot["id"],),
            ).fetchone()
            if pending is not None:
                raise HTTPException(
                    status_code=400,
                    detail="第 %d 行成品批次 %s 已提交处理申请，库存已冻结，不能出库" % (idx, lot["batch_no"]),
                )
            report = inspection_api.assert_lot_shippable(conn, lot)
            spec_jin = round(float(lot["spec_kg"]) * 2, 2)
            if float(it.bags) <= 0:
                raise HTTPException(status_code=400, detail="第 %d 行袋数必须为正整数" % idx)
            bags = round(float(it.bags), 2)
            weight_tons = round(spec_jin * bags / 2000.0, 3)
            if weight_tons <= 0:
                raise HTTPException(status_code=400, detail="第 %d 行重量必须大于 0" % idx)
            if not float(it.bags).is_integer():
                raise HTTPException(status_code=400, detail="第 %d 行袋数必须为正整数，不能填小数" % idx)
            if float(it.unit_price) <= 0:
                raise HTTPException(status_code=400, detail="第 %d 行单价必须大于 0" % idx)
            amount = round(spec_jin * bags * float(it.unit_price), 2)
            norm_items.append(
                {
                    "product_id": lot["product_id"],
                    "product_name": lot["product_name"],
                    "finished_lot_id": lot["id"],
                    "batch_no": lot["batch_no"],
                    "spec_jin": spec_jin,
                    "bags": bags,
                    "unit_price": round(float(it.unit_price), 4),
                    "weight_tons": weight_tons,
                    "amount": amount,
                    "standard": lot["standard"],
                    "eagle_mark": 1 if lot["eagle_mark"] else 0,
                    "remark": it.remark.strip(),
                    "inspection_report_id": report["id"],
                }
            )
            lot_requirements[lot["id"]] = lot_requirements.get(lot["id"], 0.0) + weight_tons

        # 短时间内的完全重复提交视为双击/重试，返回已创建的单据，避免重复扣库存
        cutoff = (datetime.now() - timedelta(seconds=5)).strftime("%Y-%m-%d %H:%M:%S")
        candidates = conn.execute(
            """SELECT * FROM orders
               WHERE created_by=? AND created_at>=? AND order_date=?
                 AND sales_region=? AND customer_name=? AND COALESCE(voided, 0)=0
               ORDER BY id DESC LIMIT 5""",
            (user["id"], cutoff, order_date, sales_region, customer_name),
        ).fetchall()
        req_weight = round(sum(i["weight_tons"] for i in norm_items), 3)
        req_amount = round(sum(i["amount"] for i in norm_items), 2)
        for cand in candidates:
            if abs(float(cand["total_weight"]) - req_weight) > 1e-6:
                continue
            if abs(float(cand["total_amount"]) - req_amount) > 0.005:
                continue
            cand_items = conn.execute(
                "SELECT * FROM order_items WHERE order_id=? ORDER BY id", (cand["id"],)
            ).fetchall()
            if len(cand_items) != len(norm_items):
                continue
            same = True
            for ci, ni in zip(cand_items, norm_items):
                if (int(ci["finished_lot_id"]) != int(ni["finished_lot_id"])
                        or abs(float(ci["bags"]) - float(ni["bags"])) > 1e-9
                        or abs(float(ci["unit_price"]) - float(ni["unit_price"])) > 1e-9
                        or (ci["remark"] or "") != ni["remark"]):
                    same = False
                    break
            if same:
                return fetch_order_detail(conn, cand["id"])

        for lot_id, need in lot_requirements.items():
            lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (lot_id,)).fetchone()
            if float(lot["qty_remaining"]) + 1e-6 < need:
                raise HTTPException(
                    status_code=400,
                    detail="成品批次 %s 剩余 %.2f 吨，不够出库 %.2f 吨" % (lot["batch_no"], lot["qty_remaining"], need),
                )

        total_weight = round(sum(i["weight_tons"] for i in norm_items), 3)
        total_amount = round(sum(i["amount"] for i in norm_items), 2)
        now_dt = datetime.now()
        created_at = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        prefix = order_date.replace("-", "")
        last = conn.execute(
            "SELECT order_no FROM orders WHERE order_no LIKE ? ORDER BY order_no DESC LIMIT 1",
            (prefix + "%",),
        ).fetchone()
        seq = 1
        if last is not None:
            try:
                seq = int(last["order_no"][len(prefix):]) + 1
            except ValueError:
                seq = 1
        order_no = prefix + ("%03d" % seq)

        sales_seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM sales_records").fetchone()
        sales_seq = int(sales_seq_row["m"]) + 1

        cur = conn.execute(
            """INSERT INTO orders(order_no, sales_region, customer_name, contact, phone, order_date, handler,
                                  keeper, remark, total_weight, total_amount, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                order_no,
                sales_region,
                customer_name,
                payload.contact.strip(),
                payload.phone.strip(),
                order_date,
                payload.handler.strip(),
                payload.keeper.strip(),
                payload.remark.strip(),
                total_weight,
                total_amount,
                user["id"],
                created_at,
            ),
        )
        order_id = cur.lastrowid

        for item in norm_items:
            conn.execute(
                """INSERT INTO order_items(order_id, product_id, product_name, finished_lot_id, batch_no, spec_jin,
                                           bags, unit_price, weight_tons, amount, standard, eagle_mark, remark,
                                           inspection_report_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    order_id,
                    item["product_id"],
                    item["product_name"],
                    item["finished_lot_id"],
                    item["batch_no"],
                    item["spec_jin"],
                    item["bags"],
                    item["unit_price"],
                    item["weight_tons"],
                    item["amount"],
                    item["standard"],
                    item["eagle_mark"],
                    item["remark"],
                    item["inspection_report_id"],
                ),
            )
            conn.execute(
                """INSERT INTO sales_records(seq, order_id, order_no, product_name, batch_no, eagle_mark, standard,
                                             spec_jin, bags, sales_region, customer_name, address, contact, phone,
                                             remark, finished_lot_id, inspection_report_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sales_seq,
                    order_id,
                    order_no,
                    item["product_name"],
                    item["batch_no"],
                    "是" if item["eagle_mark"] else "否",
                    item["standard"],
                    item["spec_jin"],
                    item["bags"],
                    sales_region,
                    customer_name,
                    "",
                    payload.contact.strip(),
                    payload.phone.strip(),
                    item["remark"] or payload.remark.strip(),
                    item["finished_lot_id"],
                    item["inspection_report_id"],
                    created_at,
                ),
            )

        for lot_id, qty in lot_requirements.items():
            lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (lot_id,)).fetchone()
            new_rem = round(float(lot["qty_remaining"]) - qty, 3)
            conn.execute("UPDATE finished_lots SET qty_remaining=? WHERE id=?", (max(new_rem, 0.0), lot_id))
            conn.execute(
                """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                            qty, source_type, source_id, source_no, operator, remark)
                   VALUES (?, 'finished', ?, ?, ?, '销售出库', 'out', ?, 'order', ?, ?, ?, ?)""",
                (
                    created_at,
                    lot_id,
                    lot["product_name"],
                    lot["batch_no"],
                    qty,
                    order_id,
                    order_no,
                    user["username"],
                    "企业：%s" % customer_name,
                ),
            )
        database.log_action(conn, user, "出库单保存", "%s %s %.2f吨 %.2f元" % (order_no, customer_name, total_weight, total_amount))

    conn = database.connect()
    try:
        detail = fetch_order_detail(conn, order_id)
        detail["company_name"] = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司") + "（出库单）"
    finally:
        conn.close()
    return detail


@router.post("/api/orders/{order_id}/void")
def void_order(
    order_id: int,
    payload: VoidIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "作废")
    with database.tx() as conn:
        result = _void_order_tx(conn, order_id, reason, user)
    return result
