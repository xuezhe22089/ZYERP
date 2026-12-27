# -*- coding: utf-8 -*-
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

import database
import inspection_api
from auth import get_current_user, require_roles
from common import (_require_reason, get_settings_dict,
                    parse_business_date_or_400)
from schemas import ProductionIn, VoidIn
from services.queries import fetch_production_rows
from services.stock_tx import _scrap_production_tx, _void_production_tx

router = APIRouter()

@router.get("/api/production")
def list_production(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = fetch_production_rows(conn)
        rows.reverse()
        return rows
    finally:
        conn.close()


@router.post("/api/production")
def create_production(payload: ProductionIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    production_date = parse_business_date_or_400(payload.production_date, "生产日期")
    if not payload.usages:
        raise HTTPException(status_code=400, detail="请至少填写一组原粮领用")
    if len(payload.usages) > 2:
        raise HTTPException(status_code=400, detail="原粮领用最多两组")
    if payload.standard is not None and not payload.standard.strip():
        raise HTTPException(status_code=400, detail="请选择执行标准")
    finished_tons = round(float(payload.finished_tons), 3)
    if finished_tons <= 0:
        raise HTTPException(status_code=400, detail="成品数量必须大于 0")
    ratio_mode = any(u.ratio_percent is not None for u in payload.usages)
    if ratio_mode:
        if any(u.ratio_percent is None for u in payload.usages):
            raise HTTPException(status_code=400, detail="每组原粮领用都要填写投放比例")
        ratios = [round(float(u.ratio_percent), 4) for u in payload.usages]
        for idx, ratio in enumerate(ratios, start=1):
            if ratio <= 0:
                raise HTTPException(status_code=400, detail="第 %d 组投放比例必须大于 0" % idx)
        if len(ratios) == 1 and abs(ratios[0] - 100.0) > 0.001:
            raise HTTPException(status_code=400, detail="只有一组原粮领用时，投放比例必须为 100%")
        if len(ratios) == 2 and abs(sum(ratios) - 100.0) > 0.001:
            raise HTTPException(status_code=400, detail="两组原粮领用的投放比例合计必须等于 100%")

    with database.tx() as conn:
        product = conn.execute("SELECT * FROM products WHERE id=? AND active=1", (payload.product_id,)).fetchone()
        if product is None:
            raise HTTPException(status_code=400, detail="产品不存在，请先在基础资料中添加")
        settings = get_settings_dict(conn)

        eagle_mark = bool(payload.eagle_mark) if payload.eagle_mark is not None else bool(product["eagle_mark"])
        raw_standard = (payload.standard or product["standard"]).strip()
        standard = database.canonical_standard_name(conn, raw_standard)
        database.ensure_standard_exists(conn, standard)
        standard_grade = database.standard_quality_grade(conn, standard)
        quality_grade = (standard_grade or payload.quality_grade or product["quality_grade"] or "优质一等").strip()
        quality_manager = payload.quality_manager.strip() or settings.get("default_quality_manager", "")

        batch_no = payload.batch_no.strip()
        if not batch_no:
            suffix = 1
            while True:
                candidate = "%s-%d" % (production_date, suffix)
                if conn.execute(
                    "SELECT id FROM production_records WHERE batch_no=?", (candidate,)
                ).fetchone() is None:
                    batch_no = candidate
                    break
                suffix += 1
        elif conn.execute("SELECT id FROM production_records WHERE batch_no=?", (batch_no,)).fetchone() is not None:
            raise HTTPException(status_code=400, detail="生产批次号已存在")

        usage_rows = []
        lot_avail_cents = {}
        line_seq = 0
        for idx, u in enumerate(payload.usages, start=1):
            variety = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (u.raw_variety_id,)).fetchone()
            if variety is None:
                raise HTTPException(status_code=400, detail="第 %d 组原粮品种不存在" % idx)
            rate = float(variety["yield_rate"])
            if rate <= 0:
                raise HTTPException(status_code=400, detail="第 %d 组原粮品种出米率必须大于 0" % idx)
            if ratio_mode:
                ratio = round(float(u.ratio_percent), 4)
                allocated = round(finished_tons * ratio / 100.0, 3)
                if allocated <= 0:
                    raise HTTPException(status_code=400, detail="第 %d 组成品分摊量必须大于 0" % idx)
                input_qty = allocated
                raw_used = round(allocated / rate + 1e-9, 2)
            else:
                if u.input_qty is None or float(u.input_qty) <= 0:
                    raise HTTPException(status_code=400, detail="第 %d 组原粮扣减量必须大于 0" % idx)
                ratio = None
                input_qty = round(float(u.input_qty), 3)
                raw_used = round(input_qty / rate + 1e-9, 2)
            if raw_used <= 0:
                raise HTTPException(status_code=400, detail="第 %d 组原粮扣减量必须大于 0" % idx)
            need_cents = int(round(raw_used * 100))
            if need_cents <= 0:
                raise HTTPException(status_code=400, detail="第 %d 组原粮扣减量必须大于 0.00 吨" % idx)

            def _avail_cents(lot_row):
                lot_id = lot_row["id"]
                if lot_id not in lot_avail_cents:
                    lot_avail_cents[lot_id] = max(0, int(float(lot_row["qty_remaining"] or 0) * 100 + 1e-6))
                return lot_avail_cents[lot_id]

            plan = []
            if u.raw_lot_id:
                lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (u.raw_lot_id,)).fetchone()
                if lot is None or lot["variety_id"] != u.raw_variety_id:
                    raise HTTPException(status_code=400, detail="第 %d 组原粮批次不属于所选品种" % idx)
                avail = _avail_cents(lot)
                if avail < need_cents:
                    raise HTTPException(
                        status_code=400,
                        detail="原粮批次 %s 剩余 %.2f 吨，不够扣减 %.2f 吨"
                        % (lot["batch_date"] or lot["batch_no"], avail / 100.0, need_cents / 100.0),
                    )
                lot_avail_cents[lot["id"]] = avail - need_cents
                plan.append((lot, need_cents))
            else:
                lots = conn.execute(
                    """SELECT * FROM raw_lots
                       WHERE variety_id=? AND qty_remaining>0
                       ORDER BY batch_date ASC, batch_no ASC, id ASC""",
                    (variety["id"],),
                ).fetchall()
                for lot in lots:
                    _avail_cents(lot)
                total_avail = sum(lot_avail_cents[l["id"]] for l in lots)
                if total_avail < need_cents:
                    raise HTTPException(
                        status_code=400,
                        detail="原粮品种「%s」可用库存不足：需要 %.2f 吨，可用 %.2f 吨"
                        % (variety["name"], need_cents / 100.0, total_avail / 100.0),
                    )
                remaining_cents = need_cents
                for lot in lots:
                    if remaining_cents <= 0:
                        break
                    avail = lot_avail_cents[lot["id"]]
                    if avail <= 0:
                        continue
                    take = min(avail, remaining_cents)
                    lot_avail_cents[lot["id"]] = avail - take
                    remaining_cents -= take
                    plan.append((lot, take))

            total_input_milli = int(round(input_qty * 1000))
            allocated_milli = 0
            for pos, (lot, take_cents) in enumerate(plan):
                if pos == len(plan) - 1:
                    row_input_milli = total_input_milli - allocated_milli
                else:
                    row_input_milli = int(total_input_milli * take_cents / need_cents)
                    allocated_milli += row_input_milli
                line_seq += 1
                usage_rows.append(
                    {
                        "line_no": line_seq,
                        "usage_group": idx,
                        "raw_variety_id": variety["id"],
                        "raw_variety_name": variety["name"],
                        "yield_rate": rate,
                        "raw_lot_id": lot["id"],
                        "raw_batch_date": lot["batch_date"],
                        "raw_batch_no": lot["batch_no"],
                        "ratio_percent": ratio,
                        "input_qty": round(row_input_milli / 1000.0, 3),
                        "raw_used_tons": round(take_cents / 100.0, 2),
                    }
                )

        seq_row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM production_records").fetchone()
        seq = int(seq_row["m"]) + 1
        now = database.now_str()
        cur = conn.execute(
            """INSERT INTO production_records(seq, batch_no, production_date, product_id, product_name, spec_kg,
                                              standard, eagle_mark, quality_grade, finished_tons, quality_manager,
                                              remark, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                seq,
                batch_no,
                production_date,
                product["id"],
                product["name"],
                float(product["spec_kg"]),
                standard,
                1 if eagle_mark else 0,
                quality_grade,
                finished_tons,
                quality_manager,
                payload.remark.strip(),
                user["id"],
                now,
            ),
        )
        production_id = cur.lastrowid

        for ur in usage_rows:
            conn.execute(
                """INSERT INTO production_raw_usage(production_id, line_no, usage_group, raw_variety_id, raw_variety_name,
                                                    yield_rate, raw_lot_id, raw_batch_date, raw_batch_no,
                                                    ratio_percent, input_qty, raw_used_tons)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    production_id,
                    ur["line_no"],
                    ur["usage_group"],
                    ur["raw_variety_id"],
                    ur["raw_variety_name"],
                    ur["yield_rate"],
                    ur["raw_lot_id"],
                    ur["raw_batch_date"],
                    ur["raw_batch_no"],
                    ur["ratio_percent"],
                    ur["input_qty"],
                    ur["raw_used_tons"],
                ),
            )
            lot = conn.execute("SELECT * FROM raw_lots WHERE id=?", (ur["raw_lot_id"],)).fetchone()
            new_used = round(float(lot["qty_used"]) + ur["raw_used_tons"], 3)
            new_rem = round(float(lot["qty_remaining"]) - ur["raw_used_tons"], 3)
            conn.execute(
                "UPDATE raw_lots SET qty_used=?, qty_remaining=? WHERE id=?",
                (new_used, max(new_rem, 0.0), lot["id"]),
            )
            conn.execute(
                """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                            qty, source_type, source_id, source_no, operator, remark)
                   VALUES (?, 'raw', ?, ?, ?, '生产领用', 'out', ?, 'production', ?, ?, ?, ?)""",
                (
                    now,
                    lot["id"],
                    ur["raw_variety_name"],
                    ur["raw_batch_no"],
                    ur["raw_used_tons"],
                    production_id,
                    batch_no,
                    user["username"],
                    "成品 %.2f 吨 × 投放比例 %.2f%% ÷ 出米率 %.2f"
                    % (ur["input_qty"], ur["ratio_percent"], ur["yield_rate"])
                    if ur["ratio_percent"] is not None
                    else "投放 %.2f 吨 ÷ 出米率 %.2f" % (ur["input_qty"], ur["yield_rate"]),
                ),
            )

        conn.execute(
            """INSERT INTO finished_lots(production_id, product_id, product_name, spec_kg, batch_no, production_date,
                                         standard, eagle_mark, quality_grade, qty_in, qty_remaining,
                                         inspection_status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '待检', ?)""",
            (
                production_id,
                product["id"],
                product["name"],
                float(product["spec_kg"]),
                batch_no,
                production_date,
                standard,
                1 if eagle_mark else 0,
                quality_grade,
                finished_tons,
                finished_tons,
                now,
            ),
        )
        finished_lot_id = conn.execute("SELECT id FROM finished_lots WHERE batch_no=?", (batch_no,)).fetchone()["id"]
        conn.execute(
            """INSERT INTO stock_ledger(ts, item_type, item_id, item_name, batch_no, change_type, direction,
                                        qty, source_type, source_id, source_no, operator, remark)
               VALUES (?, 'finished', ?, ?, ?, '生产入库', 'in', ?, 'production', ?, ?, ?, ?)""",
            (
                now,
                finished_lot_id,
                product["name"],
                batch_no,
                finished_tons,
                production_id,
                batch_no,
                user["username"],
                "规格 %skg，鹰标：%s" % (product["spec_kg"], "是" if eagle_mark else "否"),
            ),
        )
        report_info = None
        inspection_status = "待检"
        if payload.auto_inspection_report:
            finished_lot_row = conn.execute(
                "SELECT * FROM finished_lots WHERE id=?", (finished_lot_id,)
            ).fetchone()
            report_info = inspection_api.create_qualified_signed_report(conn, finished_lot_row, user)
            inspection_status = "合格"
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            ("production_auto_inspection_report", "1" if payload.auto_inspection_report else "0"),
        )
        database.log_action(conn, user, "生产记录保存", "批次 %s %s %.2f吨" % (batch_no, product["name"], finished_tons))

    result = {
        "ok": True,
        "production_id": production_id,
        "batch_no": batch_no,
        "finished_lot_id": finished_lot_id,
        "inspection_status": inspection_status,
        "auto_inspection_report": bool(payload.auto_inspection_report),
    }
    if report_info:
        result.update(report_info)
    return result


@router.post("/api/production/{production_id}/void")
def void_production(
    production_id: int,
    payload: VoidIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "作废")
    with database.tx() as conn:
        pending = conn.execute(
            """SELECT id FROM scrap_requests
               WHERE request_type='production' AND target_id=? AND status='待审批' LIMIT 1""",
            (production_id,),
        ).fetchone()
        if pending is not None:
            raise HTTPException(status_code=400, detail="该生产记录有待审批申请，请先在管理申请中审批")
        result = _void_production_tx(conn, production_id, reason, user)
    return result


@router.post("/api/production/{production_id}/scrap")
def scrap_production(
    production_id: int,
    payload: VoidIn = Body(default=None),
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    reason = _require_reason(payload.reason if payload else "", "报废")
    with database.tx() as conn:
        pending = conn.execute(
            """SELECT id FROM scrap_requests
               WHERE request_type='production' AND target_id=? AND status='待审批' LIMIT 1""",
            (production_id,),
        ).fetchone()
        if pending is not None:
            raise HTTPException(status_code=400, detail="该生产记录有待审批申请，请先在管理申请中审批")
        result = _scrap_production_tx(conn, production_id, reason, user)
    return result


@router.get("/api/finished-lots")
def list_finished_lots(
    only_available: int = 0,
    product_id: Optional[int] = None,
    user: Dict[str, Any] = Depends(get_current_user),
):
    conn = database.connect()
    try:
        sql = """SELECT fl.*, pr.seq AS production_seq, ir.report_no AS latest_report_no
               FROM finished_lots fl
               LEFT JOIN production_records pr ON pr.id = fl.production_id
               LEFT JOIN inspection_reports ir ON ir.id = fl.latest_report_id
               WHERE 1=1"""
        params = []
        if only_available:
            sql += " AND fl.qty_remaining > 0.0005 AND COALESCE(fl.lot_status, '正常')='正常'"
        if product_id:
            sql += " AND fl.product_id = ?"
            params.append(product_id)
        sql += " ORDER BY fl.production_date ASC, fl.id ASC"
        rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["eagle_mark"] = bool(d["eagle_mark"])
            d["spec_jin"] = round(float(d["spec_kg"]) * 2, 2)
            state = inspection_api.lot_inspection_state(conn, r["id"])
            d["inspection_status"] = state["inspection_status"]
            d["latest_report_id"] = state["latest_report_id"]
            d["latest_report_no"] = state["report_no"]
            d["production_seq"] = d.get("production_seq")
            d["lot_status"] = state.get("lot_status", d.get("lot_status") or "正常")
            d["shippable"] = state["shippable"]
            d["status_reason"] = state["reason"]
            out.append(d)
        return out
    finally:
        conn.close()
