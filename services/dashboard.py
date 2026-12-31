# -*- coding: utf-8 -*-
"""经营看板统一数据服务。

桌面端和网页端共用 `/api/dashboard` 返回的数据，所有统计口径、排序、
重量/规格格式化和库存预警判断都在服务端完成，前端只负责展示。
"""
import database
from common import get_settings_dict


def _round_qty(value):
    return round(float(value or 0), 3)


def _round_money(value):
    return round(float(value or 0), 2)


def _spec_text(value):
    number = float(value or 0)
    if number.is_integer():
        return "%dkg" % int(number)
    return ("%.3f" % number).rstrip("0").rstrip(".") + "kg"


def _parse_stock_warn(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value > 0 else None


def _build_stock_alerts(settings, raw_stock, finished_stock):
    alerts = []
    raw_threshold = _parse_stock_warn(settings.get("stock_warn_raw_tons", ""))
    finished_threshold = _parse_stock_warn(settings.get("stock_warn_finished_tons", ""))
    if raw_threshold is not None:
        if raw_stock <= 0:
            alerts.append({"level": "red", "text": "原粮库存为 0"})
        elif raw_stock < raw_threshold:
            alerts.append({
                "level": "warn",
                "text": "原粮库存 %.2f 吨，低于预警阈值 %.2f 吨" % (raw_stock, raw_threshold),
            })
    if finished_threshold is not None:
        if finished_stock <= 0:
            alerts.append({"level": "red", "text": "成品库存为 0"})
        elif finished_stock < finished_threshold:
            alerts.append({
                "level": "warn",
                "text": "成品库存 %.2f 吨，低于预警阈值 %.2f 吨" % (finished_stock, finished_threshold),
            })
    return alerts


def _fetch_recent_activity(conn, limit=8):
    inbound_rows = conn.execute(
        """SELECT w.id, w.ticket_no, w.farmer_name, w.net_weight, w.amount,
                  w.created_at, v.name AS variety_name
           FROM weigh_tickets w
           LEFT JOIN raw_varieties v ON v.id = w.variety_id
           WHERE COALESCE(w.voided, 0) = 0
           ORDER BY w.created_at DESC, w.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    production_rows = conn.execute(
        """SELECT pr.id, pr.batch_no, pr.product_name, pr.finished_tons, pr.created_at,
                  COALESCE(fl.lot_status, '正常') AS lot_status,
                  COALESCE(fl.inspection_status, '待检') AS inspection_status,
                  (SELECT sr.id FROM scrap_requests sr
                   WHERE sr.request_type = 'production' AND sr.target_id = pr.id
                     AND sr.status = '待审批' LIMIT 1) AS pending_request
           FROM production_records pr
           LEFT JOIN finished_lots fl ON fl.production_id = pr.id
           WHERE COALESCE(pr.business_status, '正常') = '正常'
           ORDER BY pr.created_at DESC, pr.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    order_rows = conn.execute(
        """SELECT id, order_no, customer_name, total_weight, total_amount, created_at
           FROM orders WHERE COALESCE(voided, 0) = 0
           ORDER BY created_at DESC, id DESC LIMIT ?""",
        (limit,),
    ).fetchall()

    items = []
    for row in inbound_rows:
        created_at = row["created_at"] or ""
        object_parts = [part for part in (row["farmer_name"], row["variety_name"]) if part]
        items.append((
            (created_at, 0, int(row["id"] or 0)),
            {
                "time": created_at[:16],
                "type": "入库",
                "type_key": "inbound",
                "target_no": row["ticket_no"] or "",
                "object": " / ".join(object_parts),
                "quantity": _round_qty(row["net_weight"]),
                "amount": _round_money(row["amount"]),
                "status": "正常",
            },
        ))
    for row in production_rows:
        created_at = row["created_at"] or ""
        if row["pending_request"]:
            status = "冻结"
        elif (row["lot_status"] or "正常") != "正常":
            status = row["lot_status"]
        elif (row["inspection_status"] or "待检") == "合格":
            status = "合格"
        else:
            status = "待检"
        items.append((
            (created_at, 1, int(row["id"] or 0)),
            {
                "time": created_at[:16],
                "type": "生产",
                "type_key": "production",
                "target_no": row["batch_no"] or "",
                "object": row["product_name"] or "",
                "quantity": _round_qty(row["finished_tons"]),
                "amount": None,
                "status": status,
            },
        ))
    for row in order_rows:
        created_at = row["created_at"] or ""
        items.append((
            (created_at, 2, int(row["id"] or 0)),
            {
                "time": created_at[:16],
                "type": "出库",
                "type_key": "outbound",
                "target_no": row["order_no"] or "",
                "object": row["customer_name"] or "",
                "quantity": _round_qty(row["total_weight"]),
                "amount": _round_money(row["total_amount"]),
                "status": "正常",
            },
        ))
    items.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in items[:limit]]


def build_dashboard(conn):
    today = database.today_str()
    month = today[:7]
    month_start = today[:8] + "01"

    raw_row = conn.execute(
        """SELECT COALESCE(SUM(qty_remaining), 0) AS tons,
                  COALESCE(SUM(CASE WHEN qty_remaining > 0.0005 THEN 1 ELSE 0 END), 0) AS batch_count
           FROM raw_lots"""
    ).fetchone()
    raw_stock = _round_qty(raw_row["tons"])
    raw_batch_count = int(raw_row["batch_count"] or 0)

    inbound_today_row = conn.execute(
        """SELECT COALESCE(SUM(net_weight), 0) AS tons, COUNT(*) AS count
           FROM weigh_tickets WHERE inbound_date = ? AND COALESCE(voided, 0) = 0""",
        (today,),
    ).fetchone()
    prod_today_row = conn.execute(
        """SELECT COALESCE(SUM(finished_tons), 0) AS tons, COUNT(*) AS count
           FROM production_records
           WHERE production_date = ? AND COALESCE(business_status, '正常') = '正常'""",
        (today,),
    ).fetchone()
    order_today_row = conn.execute(
        """SELECT COALESCE(SUM(total_weight), 0) AS tons,
                  COALESCE(SUM(total_amount), 0) AS amount, COUNT(*) AS count
           FROM orders WHERE order_date = ? AND COALESCE(voided, 0) = 0""",
        (today,),
    ).fetchone()
    order_month_row = conn.execute(
        """SELECT COALESCE(SUM(total_amount), 0) AS amount, COUNT(*) AS count
           FROM orders
           WHERE order_date BETWEEN ? AND ? AND COALESCE(voided, 0) = 0""",
        (month_start, today),
    ).fetchone()

    variety_rows = conn.execute(
        """SELECT v.id AS variety_id, v.name,
                  COALESCE(SUM(CASE WHEN l.qty_remaining > 0.0005 THEN l.qty_remaining ELSE 0 END), 0) AS remaining,
                  COALESCE(SUM(CASE WHEN l.qty_remaining > 0.0005 THEN 1 ELSE 0 END), 0) AS batch_count,
                  COALESCE((SELECT SUM(w.net_weight) FROM weigh_tickets w
                            WHERE w.variety_id = v.id AND w.inbound_date = ?
                              AND COALESCE(w.voided, 0) = 0), 0) AS today_inbound
           FROM raw_varieties v
           LEFT JOIN raw_lots l ON l.variety_id = v.id
           GROUP BY v.id ORDER BY remaining DESC, v.name ASC""",
        (today,),
    ).fetchall()
    raw_stock_by_variety = []
    for row in variety_rows:
        remaining = _round_qty(row["remaining"])
        today_inbound = _round_qty(row["today_inbound"])
        if remaining <= 0.0005 and today_inbound <= 0.0005:
            continue
        raw_stock_by_variety.append({
            "variety_id": row["variety_id"],
            "name": row["name"] or "",
            "remaining": remaining,
            "batch_count": int(row["batch_count"] or 0),
            "today_inbound": today_inbound,
        })

    finished_groups = {}

    def _finished_group(name, spec_kg):
        name = (name or "").strip() or "未命名产品"
        group = finished_groups.get(name)
        if group is None:
            group = {"name": name, "specs": set(), "tons": 0.0, "available_tons": 0.0}
            finished_groups[name] = group
        try:
            group["specs"].add(round(float(spec_kg or 0), 3))
        except (TypeError, ValueError):
            pass
        return group

    lot_rows = conn.execute(
        """SELECT product_name, spec_kg, qty_remaining,
                  COALESCE(lot_status, '正常') AS lot_status,
                  COALESCE(inspection_status, '待检') AS inspection_status
           FROM finished_lots WHERE qty_remaining > 0.0005"""
    ).fetchall()
    for row in lot_rows:
        qty = float(row["qty_remaining"] or 0)
        group = _finished_group(row["product_name"], row["spec_kg"])
        group["tons"] += qty
        if row["lot_status"] == "正常" and row["inspection_status"] == "合格":
            group["available_tons"] += qty

    frozen_rows = conn.execute(
        """SELECT pr.product_name, pr.spec_kg, sr.frozen_qty
           FROM scrap_requests sr
           JOIN production_records pr ON pr.id = sr.target_id
           WHERE sr.request_type = 'production' AND sr.status = '待审批'"""
    ).fetchall()
    for row in frozen_rows:
        qty = float(row["frozen_qty"] or 0)
        if qty <= 0.0005:
            continue
        group = _finished_group(row["product_name"], row["spec_kg"])
        group["tons"] += qty

    finished_stock_by_product = []
    for group in sorted(finished_groups.values(), key=lambda item: (-item["tons"], item["name"])):
        tons = _round_qty(group["tons"])
        available_tons = _round_qty(group["available_tons"])
        finished_stock_by_product.append({
            "name": group["name"],
            "specs": " / ".join(_spec_text(spec) for spec in sorted(group["specs"])),
            "tons": tons,
            "available_tons": available_tons,
            "pending_tons": _round_qty(max(tons - available_tons, 0)),
        })
    finished_total = _round_qty(sum(item["tons"] for item in finished_stock_by_product))
    finished_available = _round_qty(sum(item["available_tons"] for item in finished_stock_by_product))
    finished_pending = _round_qty(max(finished_total - finished_available, 0))

    pending_requests = conn.execute(
        "SELECT COUNT(*) AS count FROM scrap_requests WHERE status = '待审批'"
    ).fetchone()["count"]
    pending_inspection = conn.execute(
        """SELECT COUNT(*) AS count FROM finished_lots
           WHERE qty_remaining > 0.0005 AND COALESCE(lot_status, '正常') = '正常'
             AND COALESCE(inspection_status, '待检') <> '合格'"""
    ).fetchone()["count"]

    settings = get_settings_dict(conn)
    alerts = _build_stock_alerts(settings, raw_stock, finished_total)

    return {
        "today": today,
        "month": month,
        "generated_at": database.now_str(),
        "todos": {
            "pending_requests": int(pending_requests or 0),
            "pending_inspection": int(pending_inspection or 0),
            "alerts": alerts,
        },
        "kpis": {
            "raw_stock": {
                "tons": raw_stock,
                "batch_count": raw_batch_count,
                "today_inbound_tons": _round_qty(inbound_today_row["tons"]),
                "today_inbound_count": int(inbound_today_row["count"] or 0),
            },
            "finished_stock": {
                "tons": finished_total,
                "available_tons": finished_available,
                "pending_tons": finished_pending,
            },
            "today_production": {
                "tons": _round_qty(prod_today_row["tons"]),
                "count": int(prod_today_row["count"] or 0),
            },
            "today_outbound": {
                "tons": _round_qty(order_today_row["tons"]),
                "count": int(order_today_row["count"] or 0),
            },
            "today_sales": {
                "amount": _round_money(order_today_row["amount"]),
                "count": int(order_today_row["count"] or 0),
            },
            "month_sales": {
                "amount": _round_money(order_month_row["amount"]),
                "count": int(order_month_row["count"] or 0),
            },
        },
        "raw_stock_by_variety": raw_stock_by_variety,
        "finished_stock_by_product": finished_stock_by_product,
        "recent_activity": _fetch_recent_activity(conn),
    }