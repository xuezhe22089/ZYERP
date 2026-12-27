# -*- coding: utf-8 -*-
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

import database
import inspection_api
from auth import get_current_user, require_roles
from common import _require_reason
from schemas import ScrapRequestIn, VoidIn
from services.stock_tx import (_scrap_production_tx, _void_order_tx,
                               _void_production_tx)

router = APIRouter()

SCRAP_REQUEST_TYPE_LABELS = {
    "production": "生产记录报废",
    "order": "出库单报废",
}


SCRAP_ACTION_LABELS = {
    "scrap": "生产记录报废",
    "void": "录入错误作废",
}


def _scrap_request_type_label(request_type, action="scrap"):
    if request_type == "production":
        return SCRAP_ACTION_LABELS.get((action or "scrap").strip(), "生产记录报废")
    return SCRAP_REQUEST_TYPE_LABELS.get(request_type, request_type or "")


def _scrap_request_row_label(row):
    keys = row.keys() if hasattr(row, "keys") else []
    action = (row["action"] if "action" in keys else "scrap") or "scrap"
    return _scrap_request_type_label(row["request_type"], action)


def _scrap_request_detail(conn, row):
    data = dict(row)
    data["request_type_label"] = _scrap_request_type_label(
        data.get("request_type"), data.get("action") or "scrap"
    )
    data["target"] = {}
    if data.get("request_type") == "production":
        rec = conn.execute(
            "SELECT * FROM production_records WHERE id=?",
            (data.get("target_id"),),
        ).fetchone()
        lot = conn.execute(
            "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1",
            (data.get("target_id"),),
        ).fetchone()
        reports = []
        if lot is not None:
            reports = conn.execute(
                """SELECT report_no FROM inspection_reports
                   WHERE finished_lot_id=? AND COALESCE(report_status, '')<>'已作废'
                   ORDER BY id ASC""",
                (lot["id"],),
            ).fetchall()
        if rec is not None:
            data["target"] = {
                "kind": "production",
                "id": rec["id"],
                "batch_no": rec["batch_no"],
                "product_name": rec["product_name"],
                "production_date": rec["production_date"],
                "finished_tons": rec["finished_tons"],
                "business_status": rec["business_status"],
                "status_reason": rec["status_reason"],
                "lot_status": lot["lot_status"] if lot is not None else "",
                "qty_remaining": lot["qty_remaining"] if lot is not None else 0,
                "frozen_qty": float(data.get("frozen_qty") or 0),
                "action": data.get("action") or "scrap",
                "unvoided_report_count": len(reports),
                "unvoided_report_nos": [r["report_no"] for r in reports],
            }
    elif data.get("request_type") == "order":
        order = conn.execute("SELECT * FROM orders WHERE id=?", (data.get("target_id"),)).fetchone()
        if order is not None:
            items = conn.execute(
                """SELECT product_name, batch_no, bags, weight_tons, amount
                   FROM order_items WHERE order_id=? ORDER BY id""",
                (order["id"],),
            ).fetchall()
            data["target"] = {
                "kind": "order",
                "id": order["id"],
                "order_no": order["order_no"],
                "order_date": order["order_date"],
                "sales_region": order["sales_region"],
                "customer_name": order["customer_name"],
                "total_bags": round(sum(float(it["bags"] or 0) for it in items), 2),
                "total_weight": order["total_weight"],
                "total_amount": order["total_amount"],
                "voided": order["voided"],
                "void_reason": order["void_reason"],
                "items": [dict(it) for it in items],
            }
    return data


@router.get("/api/scrap-requests")
def list_scrap_requests(
    status: str = "",
    limit: int = 200,
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    sql = "SELECT * FROM scrap_requests WHERE 1=1"
    params = []
    status = (status or "").strip()
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY CASE status WHEN '待审批' THEN 0 ELSE 1 END, id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 200), 500)))
    conn = database.connect()
    try:
        rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["request_type_label"] = _scrap_request_row_label(row)
            result.append(item)
        return result
    finally:
        conn.close()


@router.get("/api/scrap-requests/mine")
def list_my_scrap_requests(
    status: str = "",
    user: Dict[str, Any] = Depends(get_current_user),
):
    sql = "SELECT * FROM scrap_requests WHERE applicant_id=?"
    params = [user["id"]]
    status = (status or "").strip()
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT 200"
    conn = database.connect()
    try:
        rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["request_type_label"] = _scrap_request_row_label(row)
            result.append(item)
        return result
    finally:
        conn.close()


@router.get("/api/scrap-requests/{request_id}")
def get_scrap_request(request_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        row = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="报废申请不存在")
        return _scrap_request_detail(conn, row)
    finally:
        conn.close()


@router.post("/api/scrap-requests")
def create_scrap_request(payload: ScrapRequestIn, user: Dict[str, Any] = Depends(get_current_user)):
    request_type = (payload.request_type or "").strip()
    if request_type not in SCRAP_REQUEST_TYPE_LABELS:
        raise HTTPException(status_code=400, detail="报废申请类型不正确")
    if request_type == "production":
        require_roles(user, ["生产员"])
    else:
        require_roles(user, ["出库员"])
    action = (payload.action or "").strip() or "scrap"
    if request_type == "production":
        if action not in SCRAP_ACTION_LABELS:
            raise HTTPException(status_code=400, detail="生产处理方式不正确")
    else:
        action = "scrap"
    reason = _require_reason(payload.reason, "报废申请")
    now = database.now_str()
    with database.tx() as conn:
        duplicate = conn.execute(
            """SELECT id FROM scrap_requests
               WHERE request_type=? AND target_id=? AND status='待审批' LIMIT 1""",
            (request_type, payload.target_id),
        ).fetchone()
        if duplicate is not None:
            raise HTTPException(status_code=400, detail="该记录已有待审批的报废申请，请等待管理员处理")
        frozen_qty = 0.0
        if request_type == "production":
            rec = conn.execute(
                "SELECT * FROM production_records WHERE id=?", (payload.target_id,)
            ).fetchone()
            if rec is None:
                raise HTTPException(status_code=404, detail="生产记录不存在")
            if (rec["business_status"] or "正常").strip() != "正常":
                raise HTTPException(status_code=400, detail="该生产记录%s，不能申请处理" % rec["business_status"])
            lot = conn.execute(
                "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1",
                (payload.target_id,),
            ).fetchone()
            if lot is None:
                raise HTTPException(status_code=400, detail="生产记录未关联成品批次，无法申请处理")
            if (lot["lot_status"] or "正常").strip() != "正常":
                raise HTTPException(status_code=400, detail="成品批次%s，不能申请处理" % lot["lot_status"])
            order = conn.execute(
                """SELECT o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id
                   WHERE oi.finished_lot_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id LIMIT 1""",
                (lot["id"],),
            ).fetchone()
            if order is not None:
                raise HTTPException(
                    status_code=400,
                    detail="成品批次已用于有效出库单（%s），已出库不能申请处理；如为录入错误请先作废出库单"
                    % order["order_no"],
                )
            frozen_qty = round(float(lot["qty_remaining"] or 0), 3)
            if frozen_qty <= 0.0005:
                raise HTTPException(status_code=400, detail="成品批次已无可冻结库存")
            conn.execute("UPDATE finished_lots SET qty_remaining=0 WHERE id=?", (lot["id"],))
            target_no = rec["batch_no"] or ""
            target_summary = "%s · 冻结成品 %.2f 吨" % (
                rec["product_name"] or "", frozen_qty
            )
            action_text = "申请生产报废" if action == "scrap" else "申请生产录入手误作废"
        else:
            order = conn.execute("SELECT * FROM orders WHERE id=?", (payload.target_id,)).fetchone()
            if order is None:
                raise HTTPException(status_code=404, detail="出库单不存在")
            if int(order["voided"] or 0):
                raise HTTPException(status_code=400, detail="该出库单已作废，不能申请报废")
            target_no = order["order_no"] or ""
            target_summary = "%s · %s · %.2f 吨" % (
                order["customer_name"] or "",
                order["sales_region"] or "",
                float(order["total_weight"] or 0),
            )
            action_text = "申请出库单报废"
        cur = conn.execute(
            """INSERT INTO scrap_requests(request_type, action, target_id, frozen_qty, target_no, target_summary, reason,
                                          applicant_id, applicant_name, applicant_username, applicant_role,
                                          status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '待审批', ?)""",
            (
                request_type,
                action,
                payload.target_id,
                frozen_qty,
                target_no,
                target_summary,
                reason,
                user["id"],
                user.get("display_name") or user.get("username") or "",
                user.get("username") or "",
                user.get("role") or "",
                now,
            ),
        )
        request_id = cur.lastrowid
        database.log_action(
            conn,
            user,
            action_text,
            "%s %s；冻结成品库存 %.2f 吨；原因：%s" % (target_no, target_summary, frozen_qty, reason),
        )
        row = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        return _scrap_request_detail(conn, row)


@router.post("/api/scrap-requests/{request_id}/approve")
def approve_scrap_request(request_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        req = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        if req is None:
            raise HTTPException(status_code=404, detail="报废申请不存在")
        if req["status"] != "待审批":
            raise HTTPException(status_code=400, detail="该申请%s，不能重复审批" % req["status"])
        auto_voided_reports = []
        if req["request_type"] == "production":
            action = (req["action"] if "action" in req.keys() else "scrap") or "scrap"
            rec = conn.execute(
                "SELECT * FROM production_records WHERE id=?", (req["target_id"],)
            ).fetchone()
            if rec is None:
                raise HTTPException(status_code=404, detail="生产记录不存在")
            lot = conn.execute(
                "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1",
                (req["target_id"],),
            ).fetchone()
            if lot is None:
                raise HTTPException(status_code=400, detail="生产记录未关联成品批次，无法执行")
            order = conn.execute(
                """SELECT o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id
                   WHERE oi.finished_lot_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id LIMIT 1""",
                (lot["id"],),
            ).fetchone()
            if order is not None:
                raise HTTPException(
                    status_code=400,
                    detail="成品批次已用于有效出库单（%s），已出库不能执行该申请" % order["order_no"],
                )
            label = "报废" if action != "void" else "录入手误作废"
            report_reason = "随生产%s申请 #%d 自动作废：%s" % (label, request_id, req["reason"])
            auto_voided_reports = inspection_api.void_reports_for_lot_tx(
                conn, lot["id"], report_reason, user
            )
            frozen_qty = float(req["frozen_qty"] or 0) if "frozen_qty" in req.keys() else 0.0
            if action == "void":
                result = _void_production_tx(
                    conn, req["target_id"], req["reason"], user, frozen_qty=frozen_qty
                )
            else:
                result = _scrap_production_tx(
                    conn, req["target_id"], req["reason"], user, frozen_qty=frozen_qty
                )
            result["auto_voided_reports"] = auto_voided_reports
        elif req["request_type"] == "order":
            result = _void_order_tx(conn, req["target_id"], req["reason"], user)
        else:
            raise HTTPException(status_code=400, detail="报废申请类型不正确")
        now = database.now_str()
        reviewer = user.get("display_name") or user.get("username") or ""
        conn.execute(
            """UPDATE scrap_requests
               SET status='已批准', reviewer_id=?, reviewer_name=?, review_reason=?, reviewed_at=?
               WHERE id=?""",
            (user["id"], reviewer, "同意", now, request_id),
        )
        database.log_action(
            conn,
            user,
            "批准报废申请",
            "%s %s；原因：%s" % (req["target_no"], _scrap_request_row_label(req), req["reason"]),
        )
        row = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        detail = _scrap_request_detail(conn, row)
    return {"ok": True, "request": detail, "result": result}


@router.post("/api/scrap-requests/{request_id}/reject")
def reject_scrap_request(
    request_id: int,
    payload: VoidIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "驳回")
    with database.tx() as conn:
        req = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        if req is None:
            raise HTTPException(status_code=404, detail="报废申请不存在")
        if req["status"] != "待审批":
            raise HTTPException(status_code=400, detail="该申请%s，不能重复审批" % req["status"])
        restored_qty = 0.0
        if req["request_type"] == "production":
            frozen_qty = float(req["frozen_qty"] or 0) if "frozen_qty" in req.keys() else 0.0
            if frozen_qty > 0.0005:
                lot = conn.execute(
                    "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1",
                    (req["target_id"],),
                ).fetchone()
                if lot is None:
                    raise HTTPException(status_code=400, detail="生产记录未关联成品批次，无法解冻")
                if (lot["lot_status"] or "正常").strip() != "正常":
                    raise HTTPException(status_code=400, detail="成品批次%s，无法解冻" % lot["lot_status"])
                new_rem = round(float(lot["qty_remaining"] or 0) + frozen_qty, 3)
                if new_rem > float(lot["qty_in"] or 0) + 0.001:
                    raise HTTPException(status_code=400, detail="成品批次库存异常，无法解冻")
                conn.execute(
                    "UPDATE finished_lots SET qty_remaining=? WHERE id=?",
                    (new_rem, lot["id"]),
                )
                restored_qty = frozen_qty
        now = database.now_str()
        reviewer = user.get("display_name") or user.get("username") or ""
        conn.execute(
            """UPDATE scrap_requests
               SET status='已驳回', reviewer_id=?, reviewer_name=?, review_reason=?, reviewed_at=?
               WHERE id=?""",
            (user["id"], reviewer, reason, now, request_id),
        )
        database.log_action(
            conn,
            user,
            "驳回报废申请",
            "%s %s；驳回原因：%s；解冻成品库存 %.2f 吨" % (
                req["target_no"], _scrap_request_row_label(req), reason, restored_qty
            ),
        )
        row = conn.execute("SELECT * FROM scrap_requests WHERE id=?", (request_id,)).fetchone()
        detail = _scrap_request_detail(conn, row)
    return {"ok": True, "request": detail, "restored_qty": restored_qty}
