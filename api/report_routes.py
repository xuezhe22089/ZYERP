# -*- coding: utf-8 -*-
import random
import re
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response

import database
import excel_export
import inspection_api
import print_screenshot
from auth import get_current_user, require_roles
from common import (get_settings_dict, parse_date_or_400,
                    xlsx_response, xlsm_response)
from schemas import CombinedExportIn
from services.queries import fetch_order_detail, fetch_production_rows

router = APIRouter()

@router.get("/api/sales")
def list_sales(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        rows = conn.execute(
            """SELECT s.*, ir.report_no AS report_no
               FROM sales_records s
               LEFT JOIN inspection_reports ir ON ir.id = s.inspection_report_id
               WHERE COALESCE(s.voided, 0)=0
               ORDER BY s.order_id DESC, s.id ASC"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.get("/api/stock-ledger")
def list_stock_ledger(limit: int = 300, item_type: str = "", user: Dict[str, Any] = Depends(get_current_user)):
    conn = database.connect()
    try:
        sql = "SELECT * FROM stock_ledger"
        params = []
        if item_type in ("raw", "finished"):
            sql += " WHERE item_type = ?"
            params.append(item_type)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


@router.get("/api/dashboard")
def dashboard(start_date: str = "", end_date: str = "", user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        today = database.today_str()
        start = start_date.strip() or today
        end = end_date.strip() or today
        if start_date.strip() and not end_date.strip():
            end = start
        if end_date.strip() and not start_date.strip():
            start = end
        for label, text in (("起始日期", start), ("截止日期", end)):
            try:
                datetime.strptime(text, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="%s 格式应为 YYYY-MM-DD" % label)
        range_days = (datetime.strptime(end, "%Y-%m-%d") - datetime.strptime(start, "%Y-%m-%d")).days + 1
        range_days = max(1, range_days)

        raw_stock = conn.execute("SELECT COALESCE(SUM(qty_remaining), 0) AS s FROM raw_lots").fetchone()["s"]
        finished_stock = conn.execute("SELECT COALESCE(SUM(qty_remaining), 0) AS s FROM finished_lots").fetchone()["s"]
        today_inbound = conn.execute(
            "SELECT COALESCE(SUM(net_weight), 0) AS s FROM weigh_tickets WHERE inbound_date=? AND COALESCE(voided, 0)=0", (today,)
        ).fetchone()["s"]
        today_inbound_count = conn.execute(
            "SELECT COUNT(*) AS c FROM weigh_tickets WHERE inbound_date=? AND COALESCE(voided, 0)=0", (today,)
        ).fetchone()["c"]
        today_prod = conn.execute(
            "SELECT COALESCE(SUM(finished_tons), 0) AS s FROM production_records WHERE production_date=? AND COALESCE(business_status, '正常')='正常'", (today,)
        ).fetchone()["s"]
        today_sales = conn.execute(
            "SELECT COALESCE(SUM(total_amount), 0) AS s FROM orders WHERE order_date=? AND COALESCE(voided, 0)=0", (today,)
        ).fetchone()["s"]
        today_orders = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE order_date=? AND COALESCE(voided, 0)=0", (today,)
        ).fetchone()["c"]
        total_inbound_tons = conn.execute(
            "SELECT COALESCE(SUM(net_weight), 0) AS s FROM weigh_tickets WHERE COALESCE(voided, 0)=0"
        ).fetchone()["s"]
        total_inbound_count = conn.execute(
            "SELECT COUNT(*) AS c FROM weigh_tickets WHERE COALESCE(voided, 0)=0"
        ).fetchone()["c"]
        range_inbound_tons = conn.execute(
            "SELECT COALESCE(SUM(net_weight), 0) AS s FROM weigh_tickets WHERE inbound_date BETWEEN ? AND ? AND COALESCE(voided, 0)=0",
            (start, end),
        ).fetchone()["s"]
        range_inbound_count = conn.execute(
            "SELECT COUNT(*) AS c FROM weigh_tickets WHERE inbound_date BETWEEN ? AND ? AND COALESCE(voided, 0)=0",
            (start, end),
        ).fetchone()["c"]
        range_avg_tons = round(float(range_inbound_tons) / range_days, 2)

        counts = {
            "orders": conn.execute("SELECT COUNT(*) AS c FROM orders WHERE COALESCE(voided, 0)=0").fetchone()["c"],
            "productions": conn.execute(
                "SELECT COUNT(*) AS c FROM production_records WHERE COALESCE(business_status, '正常')='正常'"
            ).fetchone()["c"],
            "raw_tickets": conn.execute("SELECT COUNT(*) AS c FROM weigh_tickets WHERE COALESCE(voided, 0)=0").fetchone()["c"],
        }

        variety_rows = conn.execute(
            """SELECT v.id AS variety_id, v.name, v.yield_rate,
                      COALESCE(SUM(l.qty_remaining), 0) AS remaining,
                      COALESCE(SUM(l.qty_in), 0) AS qty_in,
                      COALESCE(SUM(l.qty_used), 0) AS qty_used,
                      (SELECT COALESCE(SUM(w.net_weight), 0) FROM weigh_tickets w
                       WHERE w.variety_id=v.id AND w.inbound_date=? AND COALESCE(w.voided, 0)=0) AS today_tons,
                      (SELECT COALESCE(SUM(w.net_weight), 0) FROM weigh_tickets w
                       WHERE w.variety_id=v.id AND w.inbound_date BETWEEN ? AND ? AND COALESCE(w.voided, 0)=0) AS range_tons,
                      (SELECT COALESCE(SUM(w.net_weight), 0) FROM weigh_tickets w
                       WHERE w.variety_id=v.id AND COALESCE(w.voided, 0)=0) AS total_tons,
                      (SELECT COUNT(*) FROM weigh_tickets w WHERE w.variety_id=v.id AND COALESCE(w.voided, 0)=0) AS total_count
               FROM raw_varieties v LEFT JOIN raw_lots l ON l.variety_id = v.id
               GROUP BY v.id ORDER BY v.id""",
            (today, start, end),
        ).fetchall()
        raw_by_variety = []
        for r in variety_rows:
            d = dict(r)
            total_tons = float(d["total_tons"])
            ratio = round(total_tons / float(total_inbound_tons), 4) if float(total_inbound_tons) > 0 else 0
            d["ratio"] = ratio
            raw_by_variety.append(d)

        recent_orders = conn.execute(
            "SELECT id, order_no, customer_name, sales_region, total_weight, total_amount, order_date, created_at FROM orders WHERE COALESCE(voided, 0)=0 ORDER BY id DESC LIMIT 5"
        ).fetchall()
        recent_production = conn.execute(
            "SELECT id, seq, batch_no, product_name, finished_tons, production_date FROM production_records WHERE COALESCE(business_status, '正常')='正常' ORDER BY id DESC LIMIT 5"
        ).fetchall()
        recent_tickets = conn.execute(
            """SELECT w.id, w.ticket_no, w.inbound_date, w.farmer_name, w.net_weight, v.name AS variety_name
               FROM weigh_tickets w JOIN raw_varieties v ON v.id = w.variety_id
               WHERE COALESCE(w.voided, 0)=0
               ORDER BY w.id DESC LIMIT 5"""
        ).fetchall()

        pending_inspection = conn.execute(
            "SELECT COUNT(*) AS c FROM finished_lots WHERE qty_remaining > 0.0005 AND COALESCE(lot_status, '正常')='正常' AND inspection_status <> '合格'"
        ).fetchone()["c"]

        settings = get_settings_dict(conn)
        alerts = []
        raw_threshold = _parse_stock_warn(settings.get("stock_warn_raw_tons", ""))
        finished_threshold = _parse_stock_warn(settings.get("stock_warn_finished_tons", ""))
        if raw_threshold is not None:
            if float(raw_stock) <= 0:
                alerts.append({"level": "red", "text": "原粮库存为 0"})
            elif float(raw_stock) < raw_threshold:
                alerts.append({"level": "warn", "text": "原粮库存 %.2f 吨，低于预警阈值 %.2f 吨" % (float(raw_stock), raw_threshold)})
        if finished_threshold is not None:
            if float(finished_stock) <= 0:
                alerts.append({"level": "red", "text": "成品库存为 0"})
            elif float(finished_stock) < finished_threshold:
                alerts.append({"level": "warn", "text": "成品库存 %.2f 吨，低于预警阈值 %.2f 吨" % (float(finished_stock), finished_threshold)})

        return {
            "today": today,
            "start_date": start,
            "end_date": end,
            "raw_stock": round(float(raw_stock), 3),
            "finished_stock": round(float(finished_stock), 3),
            "today_inbound": round(float(today_inbound), 3),
            "today_inbound_count": today_inbound_count,
            "today_production": round(float(today_prod), 3),
            "today_sales": round(float(today_sales), 2),
            "today_orders": today_orders,
            "total_inbound_tons": round(float(total_inbound_tons), 3),
            "total_inbound_count": total_inbound_count,
            "range_inbound_tons": round(float(range_inbound_tons), 3),
            "range_inbound_count": range_inbound_count,
            "range_days": range_days,
            "range_avg_tons": range_avg_tons,
            "counts": counts,
            "raw_by_variety": raw_by_variety,
            "recent_orders": [dict(r) for r in recent_orders],
            "recent_production": [dict(r) for r in recent_production],
            "recent_tickets": [dict(r) for r in recent_tickets],
            "pending_inspection": pending_inspection,
            "alerts": alerts,
        }
    finally:
        conn.close()


def _parse_stock_warn(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def get_order_for_output(conn, order_id):
    order = fetch_order_detail(conn, order_id)
    order["company_name"] = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司") + "（出库单）"
    return order


@router.get("/api/orders/{order_id}/export")
def export_order(order_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        order = get_order_for_output(conn, order_id)
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_outbound_xlsx(
        order, margins=excel_export.get_report_margins(settings, "workbook")))
    return xlsm_response(buf, "出库单_%s.xlsm" % order["order_no"])


@router.get("/api/export/production")
def export_production(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = fetch_production_rows(conn, active_only=True)
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_production_xlsx(
        rows, margins=excel_export.get_report_margins(settings, "production")))
    fname = "生产明细_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


def fetch_valid_inspection_cert_no(conn, finished_lot_id):
    if not finished_lot_id:
        return ""
    row = conn.execute(
        """SELECT report_no FROM inspection_reports
           WHERE finished_lot_id=?
             AND report_status='已签发'
             AND result='合格'
             AND COALESCE(voided_at, '')=''
           ORDER BY id DESC LIMIT 1""",
        (finished_lot_id,),
    ).fetchone()
    return row["report_no"] if row is not None else ""


@router.get("/api/export/retention-ledger")
def export_retention_ledger(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        rows = fetch_production_rows(conn, active_only=True)
        if not rows:
            raise HTTPException(status_code=400, detail="暂无可导出的正常生产记录")
        for row in rows:
            row["inspection_cert_no"] = fetch_valid_inspection_cert_no(
                conn, row.get("finished_lot_id")
            )
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_retention_ledger_xlsx(
        rows,
        settings=settings,
        production_margins=excel_export.get_report_margins(settings, "production"),
        retention_margins=excel_export.get_report_margins(settings, "retention_ledger"),
    ))
    fname = "产品留样台账_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


@router.get("/api/export/sales")
def export_sales(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM sales_records WHERE COALESCE(voided, 0)=0 ORDER BY seq, id").fetchall()]
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_sales_xlsx(
        rows, margins=excel_export.get_report_margins(settings, "sales")))
    fname = "销售记录_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


@router.get("/api/export/workbook")
def export_workbook(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM orders WHERE COALESCE(voided, 0)=0 ORDER BY id ASC").fetchall()]
        if not ids:
            raise HTTPException(status_code=400, detail="还没有出库单")
        orders = [get_order_for_output(conn, oid) for oid in ids]
        prod_rows = fetch_production_rows(conn, active_only=True)
        sales_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM sales_records WHERE COALESCE(voided, 0)=0 ORDER BY seq, id"
            ).fetchall()
        ]
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_combined_xlsx(
        orders, prod_rows, sales_rows,
        margins=excel_export.get_report_margins(settings, "workbook")))
    fname = "合并导出_全部_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    return xlsm_response(buf, fname)


@router.post("/api/export/combined")
def export_combined(payload: CombinedExportIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    ids = []
    for oid in payload.order_ids:
        if oid not in ids:
            ids.append(oid)
    if not ids:
        raise HTTPException(status_code=400, detail="请至少选择一张出库单")
    ids.sort()
    conn = database.connect()
    try:
        placeholders = ",".join("?" for _ in ids)
        found = conn.execute(
            "SELECT id FROM orders WHERE id IN (%s) AND COALESCE(voided, 0)=0 ORDER BY id ASC" % placeholders, ids
        ).fetchall()
        real_ids = [r["id"] for r in found]
        if not real_ids:
            raise HTTPException(status_code=404, detail="所选出库单不存在或已作废")
        if len(real_ids) != len(ids):
            raise HTTPException(status_code=400, detail="所选出库单中有已作废单据，不能导出")
        orders = [get_order_for_output(conn, oid) for oid in real_ids]
        prod_rows = fetch_production_rows(conn, active_only=True)
        sales_raw = conn.execute(
            "SELECT * FROM sales_records WHERE COALESCE(voided, 0)=0 AND order_id IN (%s) ORDER BY order_id ASC, id ASC"
            % ",".join("?" for _ in real_ids),
            real_ids,
        ).fetchall()
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    seq_map = dict((oid, idx) for idx, oid in enumerate(real_ids, start=1))
    sales_rows = []
    for r in sales_raw:
        d = dict(r)
        d["seq"] = seq_map.get(r["order_id"], 1)
        sales_rows.append(d)
    buf = excel_export.to_xlsm(excel_export.build_combined_xlsx(
        orders, prod_rows, sales_rows,
        margins=excel_export.get_report_margins(settings, "workbook")))
    fname = "合并导出_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    return xlsm_response(buf, fname)


RAW_INSPECTION_RANGES = {
    "impurity": (0.1, 0.9),
    "moisture": (13.0, 14.5),
    "brown_rice_rate": (77.0, 81.0),
    "head_rice_rate": (55.0, 60.0),
    "yellow_kernel": (0.0, 0.8),
    "mixed_rate": (0.0, 4.0),
    "outer_brown": (0.0, 3.0),
}


def raw_inspection_report_no(ticket):
    day = re.sub(r"[^0-9]", "", str(ticket.get("inbound_date") or ""))[:8]
    if len(day) != 8:
        day = datetime.now().strftime("%Y%m%d")
    return "ZY-%s-%03d" % (day, int(ticket.get("id") or 0))


def _raw_inspection_random_values():
    out = {"appearance": "正常", "result": "合格", "conclusion": excel_export.RAW_INSPECTION_CONCLUSION}
    for key, (low, high) in RAW_INSPECTION_RANGES.items():
        value = random.randint(int(round(low * 10)), int(round(high * 10))) / 10.0
        out[key] = round(value, 1)
    return out


def ensure_raw_inspection_result(conn, ticket, user=None):
    ticket_id = int(ticket["id"])
    row = conn.execute(
        "SELECT * FROM raw_inspection_results WHERE weigh_ticket_id=?", (ticket_id,)
    ).fetchone()
    if row is not None:
        return dict(row)
    values = _raw_inspection_random_values()
    now = database.now_str()
    operator = (user or {}).get("display_name") or (user or {}).get("username") or ""
    conn.execute(
        """INSERT OR IGNORE INTO raw_inspection_results(
               weigh_ticket_id, appearance, impurity, moisture, brown_rice_rate,
               head_rice_rate, yellow_kernel, mixed_rate, outer_brown, result,
               conclusion, created_by, created_by_name, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ticket_id, values["appearance"], values["impurity"], values["moisture"],
            values["brown_rice_rate"], values["head_rice_rate"], values["yellow_kernel"],
            values["mixed_rate"], values["outer_brown"], values["result"],
            values["conclusion"], (user or {}).get("id"), operator, now, now,
        ),
    )
    row = conn.execute(
        "SELECT * FROM raw_inspection_results WHERE weigh_ticket_id=?", (ticket_id,)
    ).fetchone()
    return dict(row)


def parse_raw_inspection_ids(text):
    ids = []
    for part in re.split(r"[,\s]+", (text or "").strip()):
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            raise HTTPException(status_code=400, detail="ids 参数格式错误")
        if value <= 0:
            raise HTTPException(status_code=400, detail="ids 参数格式错误")
        if value not in ids:
            ids.append(value)
    return ids


def fetch_raw_inspection_rows(conn, ids=None, start_date="", end_date="", variety_id=None):
    sql = """SELECT w.*, v.name AS variety_name, r.weigh_ticket_id AS result_ticket_id
             FROM weigh_tickets w
             JOIN raw_varieties v ON v.id = w.variety_id
             LEFT JOIN raw_inspection_results r ON r.weigh_ticket_id = w.id
             WHERE COALESCE(w.voided, 0)=0"""
    params: List[Any] = []
    if ids:
        sql += " AND w.id IN (%s)" % ",".join("?" for _ in ids)
        params.extend(ids)
    if start_date.strip():
        parse_date_or_400(start_date, "起始日期")
        sql += " AND w.inbound_date >= ?"
        params.append(start_date.strip())
    if end_date.strip():
        parse_date_or_400(end_date, "结束日期")
        sql += " AND w.inbound_date <= ?"
        params.append(end_date.strip())
    if variety_id:
        sql += " AND w.variety_id = ?"
        params.append(variety_id)
    sql += " ORDER BY w.inbound_date ASC, w.id ASC"
    rows = []
    for r in conn.execute(sql, params).fetchall():
        d = dict(r)
        d["report_no"] = raw_inspection_report_no(d)
        d["has_result"] = bool(d.get("result_ticket_id"))
        rows.append(d)
    return rows


@router.get("/api/raw-grain-inspections")
def list_raw_grain_inspections(
    start_date: str = "",
    end_date: str = "",
    variety_id: Optional[int] = None,
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        return fetch_raw_inspection_rows(
            conn, start_date=start_date, end_date=end_date, variety_id=variety_id
        )
    finally:
        conn.close()


@router.get("/api/export/raw-grain-inspection")
def export_raw_grain_inspection(
    ids: str = "",
    start_date: str = "",
    end_date: str = "",
    variety_id: Optional[int] = None,
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    id_list = parse_raw_inspection_ids(ids)
    conn = database.connect()
    try:
        rows = fetch_raw_inspection_rows(
            conn, ids=id_list or None, start_date=start_date, end_date=end_date,
            variety_id=variety_id,
        )
        if id_list:
            found_ids = set(int(r["id"]) for r in rows)
            if any(i not in found_ids for i in id_list):
                raise HTTPException(status_code=404, detail="所选入库明细不存在或已作废")
        if not rows:
            raise HTTPException(status_code=400, detail="还没有可导出的原粮入库明细")
        settings = get_settings_dict(conn)
        reports = []
        for row in rows:
            result = ensure_raw_inspection_result(conn, row, user)
            sampler = (row.get("handler") or "").strip()
            if not sampler:
                sampler = (settings.get("default_handler") or settings.get("inspection_inspector") or "").strip()
            report = dict(row)
            report["sampler"] = sampler
            report["conclusion"] = result.get("conclusion") or excel_export.RAW_INSPECTION_CONCLUSION
            for key in RAW_INSPECTION_RANGES:
                report[key] = result.get(key)
            report["appearance"] = result.get("appearance") or "正常"
            reports.append(report)
        conn.commit()
    finally:
        conn.close()
    buf = excel_export.build_raw_grain_inspections_xlsx(
        reports, margins=excel_export.get_report_margins(settings, "raw_grain_inspection"))
    if len(reports) == 1:
        fname = "稻谷检验报告_%s.xlsx" % reports[0].get("ticket_no", reports[0].get("id"))
    else:
        fname = "稻谷检验报告_%s.xlsx" % datetime.now().strftime("%Y%m%d")
    return xlsx_response(buf, fname)


def fetch_raw_ledger_rows(conn):
    """原粮（原料）收购记录数据：来自原粮检斤入库，按入库日期和录入顺序编号。"""
    rows = conn.execute(
        """SELECT w.*, v.name AS variety_name
           FROM weigh_tickets w JOIN raw_varieties v ON v.id = w.variety_id
           WHERE COALESCE(w.voided, 0)=0
           ORDER BY w.inbound_date ASC, w.id ASC"""
    ).fetchall()
    out = []
    for idx, r in enumerate(rows, start=1):
        d = dict(r)
        d["seq"] = idx
        out.append(d)
    return out


def fetch_inspection_records(conn, settings):
    """进货查验记录数据：每条检斤入库生成一张，字段映射与原 VBA 模块_进货查验一致。"""
    records = []
    for r in fetch_raw_ledger_rows(conn):
        buyer = (r.get("buyer") or "").strip() or settings.get("inspection_buyer") or settings.get("default_buyer") or ""
        records.append(
            {
                "variety_name": r["variety_name"],
                "inbound_date": r["inbound_date"],
                "farmer_name": r["farmer_name"],
                "address": r.get("address") or "",
                "net_weight": r["net_weight"],
                "buyer": buyer,
            }
        )
    return records


@router.get("/api/export/raw-ledger")
def export_raw_ledger(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        rows = fetch_raw_ledger_rows(conn)
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    if not rows:
        raise HTTPException(status_code=400, detail="还没有原粮入库记录，无法生成原粮收购记录")
    buf = excel_export.to_xlsm(excel_export.build_raw_ledger_xlsx(
        rows, margins=excel_export.get_report_margins(settings, "raw_ledger")))
    fname = "原粮收购记录_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


@router.get("/api/export/inbound")
def export_inbound(
    start_date: str = "",
    end_date: str = "",
    variety_id: Optional[int] = None,
    farmer: str = "",
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        sql = """SELECT w.*, v.name AS variety_name
               FROM weigh_tickets w JOIN raw_varieties v ON v.id = w.variety_id
               WHERE COALESCE(w.voided, 0)=0"""
        params: List[Any] = []
        if start_date.strip():
            parse_date_or_400(start_date, "起始日期")
            sql += " AND w.inbound_date >= ?"
            params.append(start_date.strip())
        if end_date.strip():
            parse_date_or_400(end_date, "截止日期")
            sql += " AND w.inbound_date <= ?"
            params.append(end_date.strip())
        if variety_id:
            sql += " AND w.variety_id = ?"
            params.append(variety_id)
        if farmer.strip():
            sql += " AND w.farmer_name LIKE ?"
            params.append("%" + farmer.strip() + "%")
        sql += " ORDER BY w.inbound_date ASC, w.id ASC"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    if not rows:
        raise HTTPException(status_code=400, detail="还没有原粮入库明细")
    buf = excel_export.to_xlsm(excel_export.build_inbound_detail_xlsx(
        rows, margins=excel_export.get_report_margins(settings, "inbound")))
    fname = "入库明细_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


@router.get("/api/export/inspection")
def export_inspection(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        settings = get_settings_dict(conn)
        records = fetch_inspection_records(conn, settings)
    finally:
        conn.close()
    if not records:
        raise HTTPException(status_code=400, detail="还没有原粮入库记录，无法生成进货查验记录")
    buf = excel_export.to_xlsm(excel_export.build_inspection_xlsx(
        records, settings, margins=excel_export.get_report_margins(settings, "inspection")))
    fname = "进货查验记录_%s.xlsm" % datetime.now().strftime("%Y%m%d")
    return xlsm_response(buf, fname)


@router.get("/api/export/regulatory")
def export_regulatory(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        settings = get_settings_dict(conn)
        raw_rows = fetch_raw_ledger_rows(conn)
        inspection_records = fetch_inspection_records(conn, settings)
        prod_rows = fetch_production_rows(conn, active_only=True)
        sales_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM sales_records WHERE COALESCE(voided, 0)=0 ORDER BY seq, id"
            ).fetchall()
        ]
        reports = inspection_api.fetch_reports_flat(conn)
        trace_rows = inspection_api.fetch_trace_flat_rows(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(
        excel_export.build_regulatory_xlsx(
            raw_rows, inspection_records, prod_rows, sales_rows, settings,
            reports=reports, trace_rows=trace_rows,
            margins=excel_export.get_report_margins(settings, "regulatory"),
        )
    )
    fname = "监管台账_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    return xlsm_response(buf, fname)


@router.get("/api/export/full-data")
def export_full_data(user: Dict[str, Any] = Depends(get_current_user)):
    """全量数据完整导出：数据汇总 + 全部业务/台账/库存/基础资料分表。"""
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        settings = get_settings_dict(conn)
        inbound_rows = [
            dict(r) for r in conn.execute(
                """SELECT w.*, v.name AS variety_name
                   FROM weigh_tickets w JOIN raw_varieties v ON v.id = w.variety_id
                   WHERE COALESCE(w.voided, 0)=0
                   ORDER BY w.inbound_date ASC, w.id ASC"""
            ).fetchall()
        ]
        raw_ledger_rows = fetch_raw_ledger_rows(conn)
        inspection_records = fetch_inspection_records(conn, settings)
        production_rows = fetch_production_rows(conn, active_only=True)
        sales_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM sales_records WHERE COALESCE(voided, 0)=0 ORDER BY seq ASC, id ASC"
            ).fetchall()
        ]
        reports = [dict(r) for r in inspection_api.fetch_reports_flat(conn)]
        trace_rows = [dict(r) for r in inspection_api.fetch_trace_flat_rows(conn)]
        raw_lots = [
            dict(r) for r in conn.execute(
                """SELECT l.*, v.name AS variety_name
                   FROM raw_lots l LEFT JOIN raw_varieties v ON v.id = l.variety_id
                   ORDER BY l.batch_date ASC, l.id ASC"""
            ).fetchall()
        ]
        finished_lots = [
            dict(r) for r in conn.execute(
                """SELECT fl.*, pr.seq AS production_seq, ir.report_no AS latest_report_no
                   FROM finished_lots fl
                   LEFT JOIN production_records pr ON pr.id = fl.production_id
                   LEFT JOIN inspection_reports ir ON ir.id = fl.latest_report_id
                   ORDER BY fl.production_date ASC, fl.id ASC"""
            ).fetchall()
        ]
        ledger_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM stock_ledger ORDER BY ts ASC, id ASC"
            ).fetchall()
        ]
        order_ids = [
            r["id"] for r in conn.execute(
                "SELECT id FROM orders WHERE COALESCE(voided, 0)=0 ORDER BY order_date ASC, id ASC"
            ).fetchall()
        ]
        orders = [fetch_order_detail(conn, oid) for oid in order_ids]
        products = [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY id ASC").fetchall()]
        varieties = [dict(r) for r in conn.execute("SELECT * FROM raw_varieties ORDER BY id ASC").fetchall()]
    finally:
        conn.close()
    data = {
        "settings": settings,
        "inbound_rows": inbound_rows,
        "raw_ledger_rows": raw_ledger_rows,
        "inspection_records": inspection_records,
        "production_rows": production_rows,
        "sales_rows": sales_rows,
        "reports": reports,
        "trace_rows": trace_rows,
        "raw_lots": raw_lots,
        "finished_lots": finished_lots,
        "ledger_rows": ledger_rows,
        "orders": orders,
        "products": products,
        "varieties": varieties,
    }
    buf = excel_export.to_xlsm(excel_export.build_full_data_xlsx(
        data, margins=excel_export.get_report_margins(settings, "full_data")))
    fname = "全量数据_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    return xlsm_response(buf, fname)


@router.get("/print/{order_id}", response_class=HTMLResponse)
def print_order(order_id: int, autoprint: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        order = fetch_order_detail(conn, order_id)
        company = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司")
    finally:
        conn.close()
    return HTMLResponse(excel_export.render_print_order(order, company, autoprint=bool(autoprint)))


@router.get("/print/production/{record_id}", response_class=HTMLResponse)
def print_production(
        record_id: int, autoprint: int = 0,
        user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = fetch_production_rows(conn)
        record = next((r for r in rows if int(r.get("id") or 0) == int(record_id)), None)
        if record is None:
            raise HTTPException(status_code=404, detail="生产记录不存在")
        status = record.get("business_status") or "正常"
        if status != "正常":
            raise HTTPException(
                status_code=400,
                detail="该生产记录%s，不能打印生产记录单" % status,
            )
        company = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司")
    finally:
        conn.close()
    return HTMLResponse(
        excel_export.render_print_production(record, company, autoprint=bool(autoprint))
    )


def _load_inbound_print_data(conn, ticket_id):
    row = conn.execute(
        """SELECT w.*, v.name AS variety_name, l.batch_no AS batch_no
           FROM weigh_tickets w
           JOIN raw_varieties v ON v.id = w.variety_id
           LEFT JOIN raw_lots l ON l.id = w.raw_lot_id
           WHERE w.id = ?""",
        (ticket_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="检斤单不存在")
    ticket = dict(row)
    company = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司")
    return ticket, company


@router.get("/print/inbound/{ticket_id}", response_class=HTMLResponse)
def print_inbound_ticket(ticket_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "入库员"])
    conn = database.connect()
    try:
        ticket, company = _load_inbound_print_data(conn, ticket_id)
    finally:
        conn.close()
    return HTMLResponse(excel_export.render_print_ticket(ticket, company, for_web=True))


@router.get("/api/raw/inbound/{ticket_id}/screenshot")
def screenshot_inbound_ticket(ticket_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "入库员"])
    conn = database.connect()
    try:
        ticket, company = _load_inbound_print_data(conn, ticket_id)
    finally:
        conn.close()
    try:
        png = print_screenshot.ticket_preview_png(ticket, company)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    filename = "检斤单_%s.png" % (ticket.get("ticket_no") or ticket_id)
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": "inline; filename*=UTF-8''%s" % quote(filename),
    }
    return Response(content=png, media_type="image/png", headers=headers)


@router.get("/print/inspection/{report_id}", response_class=HTMLResponse)
def print_inspection_report(report_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        report = conn.execute(
            "SELECT * FROM inspection_reports WHERE id=?", (report_id,)
        ).fetchone()
        if report is None:
            raise HTTPException(status_code=404, detail="检验报告不存在")
        items = conn.execute(
            "SELECT * FROM inspection_report_items WHERE report_id=? ORDER BY line_no",
            (report_id,),
        ).fetchall()
        settings = get_settings_dict(conn)
        company = settings.get("company_name", "五常市志盈米业有限公司")
    finally:
        conn.close()
    report_dict = dict(report)
    items_dict = [dict(i) for i in items]
    return HTMLResponse(excel_export.render_print_inspection_report(report_dict, items_dict, company))


@router.get("/print/inspection-record/{ticket_id}", response_class=HTMLResponse)
def print_inspection_record(ticket_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        row = conn.execute(
            """SELECT w.*, v.name AS variety_name
               FROM weigh_tickets w
               JOIN raw_varieties v ON v.id = w.variety_id
               WHERE w.id = ?""",
            (ticket_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="检斤单不存在")
        ticket = dict(row)
        settings = get_settings_dict(conn)
        company = settings.get("company_name", "五常市志盈米业有限公司")
    finally:
        conn.close()
    return HTMLResponse(excel_export.render_print_inspection_record(ticket, settings, company))


@router.get("/api/report-margins")
def get_report_margins_api(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    return {"items": excel_export.report_margin_items(settings)}


@router.put("/api/report-margins")
def update_report_margins_api(payload: Dict[str, Any], user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, dict) or not items:
        raise HTTPException(status_code=400, detail="请提交报表页边距设置")
    specs = dict((spec["key"], spec) for spec in excel_export.REPORT_MARGIN_SPECS)
    updates = {}
    changed_labels = []
    for key, values in items.items():
        if key not in specs:
            raise HTTPException(status_code=400, detail="未知报表类型：%s" % key)
        if not isinstance(values, dict):
            raise HTTPException(status_code=400, detail="页边距格式不正确：%s" % specs[key]["label"])
        for side in excel_export.REPORT_MARGIN_SIDES:
            if side not in values:
                raise HTTPException(status_code=400, detail="缺少页边距项：%s" % specs[key]["label"])
            try:
                mm = float(values[side])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="页边距必须是数字：%s" % specs[key]["label"])
            if mm < 0 or mm > 50:
                raise HTTPException(status_code=400, detail="页边距需在 0 至 50 毫米之间：%s" % specs[key]["label"])
            text = ("%.2f" % mm).rstrip("0").rstrip(".")
            updates[excel_export.report_margin_setting_key(key, side)] = text or "0"
        changed_labels.append(specs[key]["label"])
    if not updates:
        raise HTTPException(status_code=400, detail="没有可保存的页边距设置")
    with database.tx() as conn:
        for key, value in updates.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                (key, value),
            )
        database.log_action(conn, user, "修改报表页边距", "、".join(changed_labels))
        settings = get_settings_dict(conn)
    return {"ok": True, "items": excel_export.report_margin_items(settings)}
