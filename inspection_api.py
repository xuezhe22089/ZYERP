# -*- coding: utf-8 -*-
"""出厂检验报告、批次追溯相关路由与共享函数（BE1 实现）。

鉴权直接读 sessions 表，避免与 main.py 循环导入；路由由 main.py 挂载：
app.include_router(inspection_api.router)。
"""
from datetime import datetime
import random
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

import database
import excel_export

router = APIRouter()

COOKIE_NAME = "zyerp_session"

ROLE_EDITOR = ["管理员"]
ROLE_VIEWER = ["管理员"]

DEFAULT_REPORT_ITEMS = [
    {"line_no": 1, "item_name": "净含量", "unit": "kg", "requirement": "±0.075"},
    {"line_no": 2, "item_name": "感官要求", "unit": "-", "requirement": "应符合标准要求"},
    {"line_no": 3, "item_name": "加工精度", "unit": "-", "requirement": "对照标样检验留皮程序"},
    {"line_no": 4, "item_name": "黄粒米", "unit": "%", "requirement": "≤0.05"},
    {"line_no": 5, "item_name": "不完善粒", "unit": "%", "requirement": "≤1.0"},
    {"line_no": 6, "item_name": "杂质总量", "unit": "%", "requirement": "≤0.05"},
    {"line_no": 7, "item_name": "糠粉", "unit": "%", "requirement": "≤0.02"},
    {"line_no": 8, "item_name": "矿物质", "unit": "%", "requirement": "0"},
    {"line_no": 9, "item_name": "水份", "unit": "%", "requirement": "≤15.5"},
    {"line_no": 10, "item_name": "碎米总量", "unit": "%", "requirement": "≤8.0"},
    {"line_no": 11, "item_name": "直链淀粉", "unit": "%", "requirement": "15-20"},
    {"line_no": 12, "item_name": "其他项目", "unit": "-", "requirement": ""},
]


# ----------------------------- 鉴权（自读 sessions，避免循环导入） -----------------------------


def _get_user(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="请先登录")
    conn = database.connect()
    try:
        row = conn.execute(
            """SELECT u.id, u.username, u.display_name, u.role, u.enabled, s.expires_at
               FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token = ?""",
            (token,),
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row["enabled"] or row["expires_at"] < database.now_str():
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def _require(user, roles):
    if user["role"] not in roles:
        raise HTTPException(status_code=403, detail="当前角色没有此操作权限")


def _settings(conn):
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings").fetchall()}


def _business_date_or_400(value, field_name, fallback=""):
    """检验业务日期（抽样/签发）：空值用 fallback，格式合法且不允许未来日期。"""
    text = (value or "").strip() or (fallback or "").strip() or database.today_str()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="%s 格式应为 YYYY-MM-DD" % field_name)
    if text > database.today_str():
        raise HTTPException(status_code=400, detail="%s不能为未来日期" % field_name)
    return text


# ----------------------------- 共享函数（契约 3.1） -----------------------------


def default_basis_for_standard(standard, conn=None):
    if conn is not None:
        return database.canonical_standard_name(conn, standard)
    return database.standard_full_name(standard)


def normalize_report_output(rep, conn=None):
    """报告对外统一输出完整执行标准、关联质量等级和固定抽样数量。"""
    d = dict(rep)
    base_standard = (d.get("standard") or "").strip()
    d["standard"] = default_basis_for_standard(base_standard, conn)
    if conn is not None:
        grade = database.standard_quality_grade(conn, d["standard"])
    else:
        grade = database.default_quality_grade_for_standard(d["standard"])
    if grade:
        d["quality_grade"] = grade
    d["sampling_qty"] = database.FIXED_SAMPLING_QTY
    d.pop("inspection_basis", None)
    return d


def compute_report_result(items):
    conclusions = [str(i.get("conclusion") or "") for i in items]
    if any(c == "不合格" for c in conclusions):
        return "不合格"
    if len(conclusions) == 12 and all(c == "合格" for c in conclusions):
        return "合格"
    return "待定"


def is_report_shipped(conn, report_id):
    row = conn.execute(
        """SELECT oi.id FROM order_items oi
           JOIN orders o ON o.id = oi.order_id
           WHERE oi.inspection_report_id=? AND COALESCE(o.voided, 0)=0 LIMIT 1""",
        (report_id,),
    ).fetchone()
    return row is not None


def lot_inspection_state(conn, lot_id):
    lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (lot_id,)).fetchone()
    if lot is None:
        return {
            "inspection_status": "",
            "latest_report_id": None,
            "report_no": None,
            "result": None,
            "shippable": False,
            "reason": "成品批次不存在",
        }
    status = lot["inspection_status"] or "待检"
    lot_status = lot["lot_status"] if "lot_status" in lot.keys() else "正常"
    latest_id = lot["latest_report_id"]
    report = None
    if latest_id:
        report = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (latest_id,)).fetchone()
    if lot_status != "正常":
        return {
            "inspection_status": status,
            "lot_status": lot_status,
            "latest_report_id": latest_id,
            "report_no": report["report_no"] if report else None,
            "result": report["result"] if report else None,
            "shippable": False,
            "reason": "成品批次%s，禁止检验和出库" % lot_status,
        }
    shippable = (
        status == "合格"
        and report is not None
        and report["report_status"] == "已签发"
        and report["result"] == "合格"
    )
    if shippable:
        reason = ""
    elif status == "不合格":
        reason = "检验不合格，禁止出库"
    elif status == "待检" or report is None:
        reason = "待检，请先填写出厂检验报告"
    else:
        reason = "检验报告不可用，禁止出库"
    return {
        "inspection_status": status,
        "lot_status": lot_status,
        "latest_report_id": latest_id,
        "report_no": report["report_no"] if report else None,
        "result": report["result"] if report else None,
        "shippable": shippable,
        "reason": reason,
    }


def assert_lot_shippable(conn, lot_row):
    state = lot_inspection_state(conn, lot_row["id"])
    if not state["shippable"]:
        raise HTTPException(
            status_code=400,
            detail="成品批次 %s %s" % (lot_row["batch_no"], state["reason"]),
        )
    report = conn.execute(
        "SELECT * FROM inspection_reports WHERE id=?", (state["latest_report_id"],)
    ).fetchone()
    return {
        "id": report["id"],
        "report_no": report["report_no"],
        "result": report["result"],
        "issue_date": report["issue_date"],
        "inspector": report["inspector"],
    }


def refresh_finished_lot_inspection(conn, finished_lot_id):
    """用最新一份已签发且非作废报告重算批次状态；无则回到待检。
    已报废/已作废的成品批次保持停用状态，不重置回待检。
    """
    lot = conn.execute("SELECT lot_status FROM finished_lots WHERE id=?", (finished_lot_id,)).fetchone()
    if lot is not None and (lot["lot_status"] or "正常") != "正常":
        return
    latest = conn.execute(
        """SELECT * FROM inspection_reports
           WHERE finished_lot_id=? AND report_status='已签发'
           ORDER BY id DESC LIMIT 1""",
        (finished_lot_id,),
    ).fetchone()
    if latest is not None:
        conn.execute(
            "UPDATE finished_lots SET inspection_status=?, latest_report_id=? WHERE id=?",
            (latest["result"], latest["id"], finished_lot_id),
        )
    else:
        conn.execute(
            "UPDATE finished_lots SET inspection_status='待检', latest_report_id=NULL WHERE id=?",
            (finished_lot_id,),
        )


def void_reports_for_lot_tx(conn, finished_lot_id, reason, user):
    """在调用方事务内作废某成品批次全部未作废检验报告，供生产报废/作废审批自动执行。"""
    rows = conn.execute(
        """SELECT * FROM inspection_reports
           WHERE finished_lot_id=? AND COALESCE(report_status, '')<>'已作废'
           ORDER BY id ASC""",
        (finished_lot_id,),
    ).fetchall()
    if not rows:
        return []
    for rep in rows:
        if is_report_shipped(conn, rep["id"]):
            raise HTTPException(
                status_code=400,
                detail="检验报告 %s 已用于出库，已锁定，不能自动作废，请先作废出库单" % rep["report_no"],
            )
    now = database.now_str()
    username = user.get("username", "")
    report_nos = []
    for rep in rows:
        conn.execute(
            """UPDATE inspection_reports SET report_status='已作废', void_reason=?, voided_at=?,
                   voided_by_name=?, updated_at=? WHERE id=?""",
            (reason, now, username, now, rep["id"]),
        )
        report_nos.append(rep["report_no"])
        database.log_action(conn, user, "出厂检验报告作废", "%s %s" % (rep["report_no"], reason))
    refresh_finished_lot_inspection(conn, finished_lot_id)
    return report_nos


# ----------------------------- 内部工具 -----------------------------


def _report_flags(conn, rep):
    shipped = is_report_shipped(conn, rep["id"])
    lot = conn.execute(
        "SELECT latest_report_id FROM finished_lots WHERE id=?", (rep["finished_lot_id"],)
    ).fetchone()
    is_latest = lot is not None and lot["latest_report_id"] == rep["id"]
    item_count = conn.execute(
        "SELECT COUNT(*) AS c FROM inspection_report_items WHERE report_id=?", (rep["id"],)
    ).fetchone()["c"]
    return {
        "shipped": bool(shipped),
        "locked": bool(shipped),
        "is_latest": bool(is_latest),
        "item_count": int(item_count),
    }


def _serialize_report(conn, rep):
    d = normalize_report_output(rep, conn)
    d.update(_report_flags(conn, rep))
    return d


def _suggest_report_no(conn, today):
    prefix = today.replace("-", "") + "-ZY"
    row = conn.execute(
        "SELECT report_no FROM inspection_reports WHERE report_no LIKE ? ORDER BY report_no DESC LIMIT 1",
        (prefix + "%",),
    ).fetchone()
    seq = 1
    if row is not None:
        try:
            seq = int(row["report_no"].rsplit("ZY", 1)[1]) + 1
        except ValueError:
            seq = 1
    return "%s%02d" % (prefix, seq)


def _normalize_items(submitted):
    by_line = {}
    for it in submitted or []:
        try:
            ln = int(it.get("line_no") or 0)
        except (TypeError, ValueError):
            ln = 0
        if ln >= 1:
            by_line[ln] = it
    items = []
    for default in DEFAULT_REPORT_ITEMS:
        ln = default["line_no"]
        sub = by_line.get(ln) or {}
        items.append(
            {
                "line_no": ln,
                "item_name": default["item_name"],
                "unit": default["unit"],
                "requirement": default["requirement"],
                "measured_value": str(sub.get("measured_value") or "").strip(),
                "conclusion": str(sub.get("conclusion") or "").strip(),
            }
        )
    return items


def _validate_sign(items):
    for it in items:
        if not it["measured_value"]:
            raise HTTPException(status_code=400, detail="签发前请填写全部 12 项实测值和单项结论")
        if it["conclusion"] not in ("合格", "不合格"):
            raise HTTPException(status_code=400, detail="签发前请填写全部 12 项实测值和单项结论")


def _auto_conclusion(result):
    if result == "合格":
        return "经检验，该批产品所检项目符合标准要求，判定为合格。"
    return "经检验，该批产品所检项目不符合标准要求，判定为不合格。"


def _signing_conclusion(result, text):
    """签发时校验人工结论与项目判定一致；为空则自动生成规范文字。"""
    text = (text or "").strip()
    if not text:
        return _auto_conclusion(result)
    if result == "合格" and "不合格" in text:
        raise HTTPException(status_code=400, detail="检验结论与检验项目判定不一致：存在不合格项目")
    if result == "不合格" and "不合格" not in text:
        raise HTTPException(status_code=400, detail="检验结论与检验项目判定不一致：存在不合格项目")
    return text


def _read_items(conn, report_id):
    return [
        dict(i)
        for i in conn.execute(
            "SELECT * FROM inspection_report_items WHERE report_id=? ORDER BY line_no", (report_id,)
        ).fetchall()
    ]


def _save_items(conn, report_id, items):
    conn.execute("DELETE FROM inspection_report_items WHERE report_id=?", (report_id,))
    for it in items:
        conn.execute(
            """INSERT INTO inspection_report_items(report_id, line_no, item_name, unit, requirement,
                   measured_value, conclusion) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (report_id, it["line_no"], it["item_name"], it["unit"], it["requirement"],
             it["measured_value"], it["conclusion"]),
        )


def build_qualified_items(lot_row):
    """按“一键填合格值”的同一规则生成 12 项实测值，单项结论全部合格。"""
    spec = float(lot_row["spec_kg"] or 0)
    spec_text = ("%.3f" % spec).rstrip("0").rstrip(".") if spec else ""
    values = {
        "净含量": spec_text,
        "感官要求": "符合",
        "加工精度": "精碾",
        "黄粒米": "%.2f" % (random.randint(1, 4) / 100.0),
        "不完善粒": "%.1f" % (random.randint(3, 8) / 10.0),
        "杂质总量": "%.2f" % (random.randint(1, 3) / 100.0),
        "糠粉": "%.3f" % (random.randint(5, 15) / 1000.0),
        "矿物质": "0",
        "水份": "%.1f" % (random.randint(135, 150) / 10.0),
        "碎米总量": "%.1f" % (random.randint(30, 65) / 10.0),
        "直链淀粉": "%.1f" % (random.randint(160, 190) / 10.0),
        "其他项目": "无",
    }
    return [
        {
            "line_no": d["line_no"],
            "item_name": d["item_name"],
            "unit": d["unit"],
            "requirement": d["requirement"],
            "measured_value": values.get(d["item_name"], ""),
            "conclusion": "合格",
        }
        for d in DEFAULT_REPORT_ITEMS
    ]


def create_qualified_signed_report(conn, lot_row, user):
    """为指定正常成品批次直接创建并签发一份合格的出厂检验报告。"""
    if lot_row is None:
        raise HTTPException(status_code=404, detail="成品批次不存在")
    if (lot_row["lot_status"] or "正常") != "正常":
        raise HTTPException(status_code=400, detail="该成品批次%s，不能新建检验报告" % lot_row["lot_status"])
    settings = _settings(conn)
    today = database.today_str()
    report_no = _suggest_report_no(conn, today)
    base_standard = (lot_row["standard"] or "").strip()
    full_standard = default_basis_for_standard(base_standard, conn)
    standard_grade = database.standard_quality_grade(conn, full_standard)
    quality_grade = standard_grade or lot_row["quality_grade"]
    items = build_qualified_items(lot_row)
    _validate_sign(items)
    result = compute_report_result(items)
    conclusion = _auto_conclusion(result)
    now = database.now_str()
    cur = conn.execute(
        """INSERT INTO inspection_reports(report_no, finished_lot_id, production_id, product_id,
               product_name, spec_kg, batch_no, production_date, standard, quality_grade,
               inspection_category, sampling_method, sampler, sampling_place, sampling_date,
               sampling_qty, sampling_base, inspector, inspection_basis, conclusion, report_status,
               result, approver, issue_date, void_reason, created_by, created_by_name, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            report_no, lot_row["id"], lot_row["production_id"], lot_row["product_id"],
            lot_row["product_name"], lot_row["spec_kg"], lot_row["batch_no"], lot_row["production_date"],
            base_standard, quality_grade, "出厂检验", "随机",
            settings.get("default_quality_manager", ""),
            settings.get("default_sampling_place", "成品库"),
            today, database.FIXED_SAMPLING_QTY, "",
            settings.get("inspection_inspector", ""),
            full_standard, conclusion, "已签发", result,
            settings.get("inspection_approver", ""), today, "",
            user["id"], user["username"], now, now,
        ),
    )
    report_id = cur.lastrowid
    _save_items(conn, report_id, items)
    refresh_finished_lot_inspection(conn, lot_row["id"])
    database.log_action(conn, user, "出厂检验报告签发", "%s（生产保存自动生成）" % report_no)
    return {
        "inspection_report_id": report_id,
        "inspection_report_no": report_no,
        "inspection_report_status": "已签发",
        "inspection_result": result,
    }


# ----------------------------- 请求模型 -----------------------------


class ReportIn(BaseModel):
    finished_lot_id: int = 0
    report_no: str = ""
    inspection_category: str = "出厂检验"
    sampling_method: str = "随机"
    sampler: str = ""
    sampling_place: str = ""
    sampling_date: str = ""
    sampling_base: str = ""
    inspector: str = ""
    conclusion: str = ""
    approver: str = ""
    issue_date: str = ""
    action: str = "draft"
    items: list = []


class VoidIn(BaseModel):
    reason: str = ""


# ----------------------------- 报告列表与模板 -----------------------------


@router.get("/api/inspection-reports")
def list_reports(
    status: str = "",
    result: str = "",
    finished_lot_id: int = 0,
    start_date: str = "",
    end_date: str = "",
    q: str = "",
    limit: int = 500,
    user: dict = Depends(_get_user),
):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        sql = "SELECT * FROM inspection_reports WHERE 1=1"
        params = []
        if status:
            sql += " AND report_status=?"
            params.append(status)
        if result:
            sql += " AND result=?"
            params.append(result)
        if finished_lot_id:
            sql += " AND finished_lot_id=?"
            params.append(finished_lot_id)
        if start_date:
            sql += " AND issue_date>=?"
            params.append(start_date)
        if end_date:
            sql += " AND issue_date<=?"
            params.append(end_date)
        if q:
            like = "%" + q + "%"
            sql += " AND (report_no LIKE ? OR product_name LIKE ? OR batch_no LIKE ? OR inspector LIKE ?)"
            params += [like, like, like, like]
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 2000)))
        rows = conn.execute(sql, params).fetchall()
        return [_serialize_report(conn, r) for r in rows]
    finally:
        conn.close()


@router.get("/api/inspection-reports/template")
def report_template(finished_lot_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_EDITOR)
    conn = database.connect()
    try:
        lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (finished_lot_id,)).fetchone()
        if lot is None:
            raise HTTPException(status_code=404, detail="成品批次不存在")
        if (lot["lot_status"] or "正常") != "正常":
            raise HTTPException(status_code=400, detail="该成品批次%s，不能新建检验报告" % lot["lot_status"])
        prod = conn.execute(
            "SELECT * FROM production_records WHERE id=?", (lot["production_id"],)
        ).fetchone()
        settings = _settings(conn)
        today = database.today_str()
        full_standard = default_basis_for_standard(lot["standard"], conn)
        standard_grade = database.standard_quality_grade(conn, full_standard)
        report = {
            "finished_lot_id": lot["id"],
            "production_id": lot["production_id"],
            "product_id": lot["product_id"],
            "product_name": lot["product_name"],
            "spec_kg": lot["spec_kg"],
            "batch_no": lot["batch_no"],
            "production_date": lot["production_date"],
            "standard": full_standard,
            "quality_grade": standard_grade or lot["quality_grade"],
            "inspection_category": "出厂检验",
            "sampling_method": "随机",
            "sampler": settings.get("default_quality_manager", ""),
            "sampling_place": settings.get("default_sampling_place", "成品库"),
            "sampling_date": today,
            "sampling_qty": database.FIXED_SAMPLING_QTY,
            "sampling_base": "",
            "inspector": settings.get("inspection_inspector", ""),
            "conclusion": "",
            "approver": settings.get("inspection_approver", ""),
            "issue_date": today,
            "report_no": _suggest_report_no(conn, today),
        }
        items = [
            {
                "line_no": d["line_no"],
                "item_name": d["item_name"],
                "unit": d["unit"],
                "requirement": d["requirement"],
                "measured_value": "",
                "conclusion": "",
            }
            for d in DEFAULT_REPORT_ITEMS
        ]
        usages = conn.execute(
            "SELECT * FROM production_raw_usage WHERE production_id=? ORDER BY line_no",
            (lot["production_id"],),
        ).fetchall()
        raw_lots = []
        seen_raw_lot_ids = set()
        for u in usages:
            if u["raw_lot_id"] in seen_raw_lot_ids:
                continue
            seen_raw_lot_ids.add(u["raw_lot_id"])
            rl = conn.execute("SELECT * FROM raw_lots WHERE id=?", (u["raw_lot_id"],)).fetchone()
            if rl is None:
                continue
            tickets = conn.execute(
                "SELECT ticket_no, farmer_name, net_weight FROM weigh_tickets WHERE raw_lot_id=? AND COALESCE(voided,0)=0 ORDER BY id",
                (rl["id"],),
            ).fetchall()
            raw_lots.append(
                {
                    "raw_lot_id": rl["id"],
                    "batch_no": rl["batch_no"],
                    "variety_name": u["raw_variety_name"],
                    "tickets": [dict(t) for t in tickets],
                }
            )
        production = {
            "seq": prod["seq"] if prod else None,
            "batch_no": prod["batch_no"] if prod else lot["batch_no"],
            "quality_manager": prod["quality_manager"] if prod else "",
        }
        return {
            "report": report,
            "items": items,
            "lot": dict(lot),
            "upstream": {"raw_lots": raw_lots, "production": production},
        }
    finally:
        conn.close()


# ----------------------------- 新建 / 详情 / 编辑 / 签发 / 作废 -----------------------------


@router.post("/api/inspection-reports")
def create_report(payload: ReportIn, user: dict = Depends(_get_user)):
    _require(user, ROLE_EDITOR)
    action = payload.action if payload.action in ("draft", "sign") else "draft"
    with database.tx() as conn:
        lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (payload.finished_lot_id,)).fetchone()
        if lot is None:
            raise HTTPException(status_code=404, detail="成品批次不存在")
        if (lot["lot_status"] or "正常") != "正常":
            raise HTTPException(status_code=400, detail="该成品批次%s，不能新建检验报告" % lot["lot_status"])
        settings = _settings(conn)
        items = _normalize_items(payload.items)
        report_no = (payload.report_no or "").strip()
        if not report_no:
            report_no = _suggest_report_no(conn, database.today_str())
        dup = conn.execute("SELECT id FROM inspection_reports WHERE report_no=?", (report_no,)).fetchone()
        if dup is not None:
            raise HTTPException(status_code=400, detail="报告编号已存在")

        result = "待定"
        conclusion = payload.conclusion.strip()
        sampling_date = _business_date_or_400(payload.sampling_date, "抽样日期")
        issue_date = _business_date_or_400(payload.issue_date, "签发日期")
        approver = payload.approver.strip() or settings.get("inspection_approver", "")
        status = "草稿"

        if action == "sign":
            _validate_sign(items)
            result = compute_report_result(items)
            conclusion = _signing_conclusion(result, conclusion)
            status = "已签发"

        base_standard = (lot["standard"] or "").strip()
        full_standard = default_basis_for_standard(base_standard, conn)
        standard_grade = database.standard_quality_grade(conn, full_standard)
        quality_grade = standard_grade or lot["quality_grade"]
        now = database.now_str()
        cur = conn.execute(
            """INSERT INTO inspection_reports(report_no, finished_lot_id, production_id, product_id,
                   product_name, spec_kg, batch_no, production_date, standard, quality_grade,
                   inspection_category, sampling_method, sampler, sampling_place, sampling_date,
                   sampling_qty, sampling_base, inspector, inspection_basis, conclusion, report_status,
                   result, approver, issue_date, void_reason, created_by, created_by_name, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                report_no, lot["id"], lot["production_id"], lot["product_id"], lot["product_name"],
                lot["spec_kg"], lot["batch_no"], lot["production_date"], base_standard, quality_grade,
                payload.inspection_category.strip() or "出厂检验",
                payload.sampling_method.strip() or "随机",
                payload.sampler.strip(),
                payload.sampling_place.strip() or settings.get("default_sampling_place", "成品库"),
                sampling_date,
                database.FIXED_SAMPLING_QTY,
                payload.sampling_base.strip(),
                payload.inspector.strip() or settings.get("inspection_inspector", ""),
                full_standard,
                conclusion, status, result, approver, issue_date, "",
                user["id"], user["username"], now, now,
            ),
        )
        report_id = cur.lastrowid
        _save_items(conn, report_id, items)
        if action == "sign":
            refresh_finished_lot_inspection(conn, lot["id"])
        database.log_action(
            conn, user,
            "出厂检验报告签发" if action == "sign" else "出厂检验报告保存草稿",
            report_no,
        )
        row = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        return _serialize_report(conn, row)


@router.get("/api/inspection-reports/{report_id}")
def get_report(report_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        rep = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        items = _read_items(conn, report_id)
        shipping = conn.execute(
            """SELECT oi.order_id, o.order_no, o.customer_name, o.order_date, oi.weight_tons
               FROM order_items oi JOIN orders o ON o.id=oi.order_id
               WHERE oi.inspection_report_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id""",
            (report_id,),
        ).fetchall()
        return {
            "report": _serialize_report(conn, rep),
            "items": items,
            "shipping": [dict(s) for s in shipping],
        }
    finally:
        conn.close()


@router.put("/api/inspection-reports/{report_id}")
def update_report(report_id: int, payload: ReportIn, user: dict = Depends(_get_user)):
    _require(user, ROLE_EDITOR)
    with database.tx() as conn:
        rep = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        if rep["report_status"] != "草稿":
            raise HTTPException(status_code=400, detail="已签发报告不能直接修改，请新建复检或更正报告")
        if is_report_shipped(conn, report_id):
            raise HTTPException(status_code=400, detail="报告已用于出库，已锁定")

        action = payload.action if payload.action in ("draft", "sign") else "draft"
        lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (rep["finished_lot_id"],)).fetchone()
        if lot is None or (lot["lot_status"] or "正常") != "正常":
            raise HTTPException(status_code=400, detail="该成品批次已停用，不能修改检验报告")
        settings = _settings(conn)
        items = _normalize_items(payload.items)
        report_no = (payload.report_no or "").strip() or rep["report_no"]
        if report_no != rep["report_no"]:
            dup = conn.execute(
                "SELECT id FROM inspection_reports WHERE report_no=? AND id<>?", (report_no, report_id)
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=400, detail="报告编号已存在")

        result = "待定"
        provided_conclusion = payload.conclusion.strip()
        conclusion = provided_conclusion or rep["conclusion"]
        status = "草稿"
        sampling_date = _business_date_or_400(payload.sampling_date, "抽样日期", rep["sampling_date"])
        issue_date = _business_date_or_400(payload.issue_date, "签发日期", rep["issue_date"])
        approver = payload.approver.strip() or rep["approver"] or settings.get("inspection_approver", "")

        if action == "sign":
            _validate_sign(items)
            result = compute_report_result(items)
            conclusion = _signing_conclusion(result, provided_conclusion)
            status = "已签发"

        base_standard = (rep["standard"] or "").strip()
        full_standard = default_basis_for_standard(base_standard, conn)
        standard_grade = database.standard_quality_grade(conn, full_standard)
        quality_grade = standard_grade or rep["quality_grade"]
        now = database.now_str()
        conn.execute(
            """UPDATE inspection_reports SET report_no=?, inspection_category=?, sampling_method=?, sampler=?,
                   sampling_place=?, sampling_date=?, sampling_qty=?, sampling_base=?, inspector=?,
                   inspection_basis=?, quality_grade=?, conclusion=?, report_status=?, result=?, approver=?,
                   issue_date=?, updated_at=? WHERE id=?""",
            (
                report_no,
                payload.inspection_category.strip() or rep["inspection_category"],
                payload.sampling_method.strip() or rep["sampling_method"],
                payload.sampler.strip() or rep["sampler"],
                payload.sampling_place.strip() or rep["sampling_place"],
                sampling_date,
                database.FIXED_SAMPLING_QTY,
                payload.sampling_base.strip() or rep["sampling_base"],
                payload.inspector.strip() or rep["inspector"],
                full_standard,
                quality_grade,
                conclusion, status, result, approver, issue_date, now, report_id,
            ),
        )
        _save_items(conn, report_id, items)
        if action == "sign":
            refresh_finished_lot_inspection(conn, lot["id"])
        database.log_action(
            conn, user,
            "出厂检验报告签发" if action == "sign" else "出厂检验报告保存草稿",
            report_no,
        )
        row = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        return _serialize_report(conn, row)


@router.post("/api/inspection-reports/{report_id}/sign")
def sign_report(report_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_EDITOR)
    with database.tx() as conn:
        rep = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        if rep["report_status"] != "草稿":
            raise HTTPException(status_code=400, detail="仅草稿报告可签发")
        lot = conn.execute("SELECT lot_status FROM finished_lots WHERE id=?", (rep["finished_lot_id"],)).fetchone()
        if lot is None or (lot["lot_status"] or "正常") != "正常":
            raise HTTPException(status_code=400, detail="该成品批次已停用，不能签发检验报告")
        items = _read_items(conn, report_id)
        _validate_sign(items)
        result = compute_report_result(items)
        conclusion = _signing_conclusion(result, rep["conclusion"])
        settings = _settings(conn)
        approver = rep["approver"] or settings.get("inspection_approver", "")
        _business_date_or_400(rep["sampling_date"], "抽样日期")
        issue_date = _business_date_or_400(rep["issue_date"], "签发日期")
        base_standard = (rep["standard"] or "").strip()
        full_standard = default_basis_for_standard(base_standard, conn)
        quality_grade = database.standard_quality_grade(conn, full_standard) or rep["quality_grade"]
        conn.execute(
            """UPDATE inspection_reports SET report_status='已签发', result=?, conclusion=?, approver=?,
                   issue_date=?, sampling_qty=?, inspection_basis=?, quality_grade=?,
                   updated_at=? WHERE id=?""",
            (result, conclusion, approver, issue_date, database.FIXED_SAMPLING_QTY,
             full_standard, quality_grade, database.now_str(), report_id),
        )
        refresh_finished_lot_inspection(conn, rep["finished_lot_id"])
        database.log_action(conn, user, "出厂检验报告签发", rep["report_no"])
        row = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        return _serialize_report(conn, row)


@router.post("/api/inspection-reports/{report_id}/void")
def void_report(report_id: int, payload: VoidIn = Body(default=None), user: dict = Depends(_get_user)):
    _require(user, ["管理员"])
    reason = (payload.reason if payload else "") or ""
    with database.tx() as conn:
        rep = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        if rep["report_status"] == "已作废":
            raise HTTPException(status_code=400, detail="该报告已作废，不能重复作废")
        if not reason.strip():
            raise HTTPException(status_code=400, detail="请填写作废原因")
        if is_report_shipped(conn, report_id):
            raise HTTPException(
                status_code=400,
                detail="该报告已用于出库，已锁定，不能作废，可先作废出库单",
            )
        now = database.now_str()
        conn.execute(
            """UPDATE inspection_reports SET report_status='已作废', void_reason=?, voided_at=?,
                   voided_by_name=?, updated_at=? WHERE id=?""",
            (reason.strip(), now, user.get("username", ""), now, report_id),
        )
        refresh_finished_lot_inspection(conn, rep["finished_lot_id"])
        database.log_action(conn, user, "出厂检验报告作废", "%s %s" % (rep["report_no"], reason))
        row = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        return _serialize_report(conn, row)


@router.get("/api/inspection-reports/{report_id}/export")
@router.post("/api/inspection-reports/{report_id}/export")
def export_report(report_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        rep = conn.execute("SELECT * FROM inspection_reports WHERE id=?", (report_id,)).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        report = normalize_report_output(rep, conn)
        items = _read_items(conn, report_id)
        settings = _settings(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_inspection_report_xlsx(
        report, items, settings,
        margins=excel_export.get_report_margins(settings, "inspection_report")))
    fname = "出厂检验报告_%s.xlsm" % rep["report_no"]
    headers = {
        "Content-Disposition": 'attachment; filename="export.xlsm"; filename*=UTF-8\'\'%s' % quote(fname),
        "Cache-Control": "no-store",
    }
    return Response(content=buf.getvalue(), media_type=excel_export.XLSM_MEDIA_TYPE, headers=headers)


@router.get("/api/export/inspection-reports")
def export_inspection_reports(
    status: str = "",
    result: str = "",
    finished_lot_id: int = 0,
    start_date: str = "",
    end_date: str = "",
    q: str = "",
    ids: str = "",
    include_void: int = 0,
    limit: int = 2000,
    user: dict = Depends(_get_user),
):
    """导出出厂检验报告：传 ids 导出勾选，不传 ids 按筛选条件导出全部。"""
    _require(user, ROLE_VIEWER)
    id_text = (ids or "").strip()
    selected_ids = []
    if id_text:
        for part in id_text.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                rid = int(part)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="报告 ID 格式不正确")
            if rid not in selected_ids:
                selected_ids.append(rid)
        if not selected_ids:
            raise HTTPException(status_code=400, detail="请选择要导出的报告")

    conn = database.connect()
    try:
        if selected_ids:
            marks = ",".join("?" for _ in selected_ids)
            rows = conn.execute(
                "SELECT * FROM inspection_reports WHERE id IN (%s)" % marks,
                selected_ids,
            ).fetchall()
            by_id = {row["id"]: row for row in rows}
            missing = [rid for rid in selected_ids if rid not in by_id]
            if missing:
                raise HTTPException(
                    status_code=404,
                    detail="报告不存在：%s" % "、".join(str(x) for x in missing),
                )
            report_rows = [by_id[rid] for rid in selected_ids]
        else:
            sql = "SELECT * FROM inspection_reports WHERE 1=1"
            params = []
            if status:
                sql += " AND report_status=?"
                params.append(status)
            elif not include_void:
                sql += " AND COALESCE(report_status, '')<>'已作废'"
            if result:
                sql += " AND result=?"
                params.append(result)
            if finished_lot_id:
                sql += " AND finished_lot_id=?"
                params.append(finished_lot_id)
            if start_date:
                sql += " AND issue_date>=?"
                params.append(start_date)
            if end_date:
                sql += " AND issue_date<=?"
                params.append(end_date)
            if q:
                like = "%" + q + "%"
                sql += " AND (report_no LIKE ? OR product_name LIKE ? OR batch_no LIKE ? OR inspector LIKE ?)"
                params += [like, like, like, like]
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(max(1, min(int(limit), 2000)))
            report_rows = conn.execute(sql, params).fetchall()

        if not report_rows:
            raise HTTPException(status_code=400, detail="没有符合条件的出厂检验报告")

        pairs = []
        for row in report_rows:
            report = normalize_report_output(row, conn)
            items = _read_items(conn, row["id"])
            pairs.append((report, items))
        settings = _settings(conn)
    finally:
        conn.close()

    buf = excel_export.to_xlsm(
        excel_export.build_inspection_reports_xlsx(
            pairs, settings,
            margins=excel_export.get_report_margins(settings, "inspection_report"),
        ))
    fname = "出厂检验报告汇总_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    headers = {
        "Content-Disposition": 'attachment; filename="export.xlsm"; filename*=UTF-8\'\'%s' % quote(fname),
        "Cache-Control": "no-store",
    }
    return Response(content=buf.getvalue(), media_type=excel_export.XLSM_MEDIA_TYPE, headers=headers)


# ----------------------------- 批次追溯 -----------------------------


def build_chain(conn, finished_lot_id):
    lot = conn.execute("SELECT * FROM finished_lots WHERE id=?", (finished_lot_id,)).fetchone()
    if lot is None:
        return None
    prod = conn.execute("SELECT * FROM production_records WHERE id=?", (lot["production_id"],)).fetchone()
    usages = conn.execute(
        "SELECT * FROM production_raw_usage WHERE production_id=? ORDER BY line_no",
        (lot["production_id"],),
    ).fetchall()

    usage_dicts = []
    raw_lot_ids = []
    for u in usages:
        usage_dicts.append(
            {
                "line_no": u["line_no"],
                "usage_group": (u["usage_group"] if "usage_group" in u.keys() else u["line_no"]),
                "raw_variety_id": u["raw_variety_id"],
                "raw_variety_name": u["raw_variety_name"],
                "raw_lot_id": u["raw_lot_id"],
                "raw_batch_no": u["raw_batch_no"],
                "raw_batch_date": u["raw_batch_date"],
                "yield_rate": u["yield_rate"],
                "ratio_percent": u["ratio_percent"],
                "input_qty": u["input_qty"],
                "raw_used_tons": u["raw_used_tons"],
            }
        )
        if u["raw_lot_id"] not in raw_lot_ids:
            raw_lot_ids.append(u["raw_lot_id"])

    productions = []
    if prod is not None:
        productions.append(
            {
                "id": prod["id"],
                "seq": prod["seq"],
                "batch_no": prod["batch_no"],
                "production_date": prod["production_date"],
                "product_name": prod["product_name"],
                "spec_kg": prod["spec_kg"],
                "finished_tons": prod["finished_tons"],
                "quality_manager": prod["quality_manager"],
                "usages": usage_dicts,
            }
        )

    raw_lots = []
    for rid in raw_lot_ids:
        rl = conn.execute(
            """SELECT l.*, v.name AS variety_name, v.yield_rate AS yield_rate
               FROM raw_lots l JOIN raw_varieties v ON v.id=l.variety_id WHERE l.id=?""",
            (rid,),
        ).fetchone()
        if rl is None:
            continue
        tickets = conn.execute(
            "SELECT * FROM weigh_tickets WHERE raw_lot_id=? AND COALESCE(voided,0)=0 ORDER BY id", (rid,)
        ).fetchall()
        raw_lots.append(
            {
                "id": rl["id"],
                "batch_no": rl["batch_no"],
                "batch_date": rl["batch_date"],
                "variety_name": rl["variety_name"],
                "yield_rate": rl["yield_rate"],
                "qty_in": rl["qty_in"],
                "qty_used": rl["qty_used"],
                "qty_remaining": rl["qty_remaining"],
                "avg_price": rl["avg_price"],
                "tickets": [dict(t) for t in tickets],
            }
        )

    report_rows = conn.execute(
        "SELECT * FROM inspection_reports WHERE finished_lot_id=? ORDER BY id", (finished_lot_id,)
    ).fetchall()
    reports = []
    for r in report_rows:
        reports.append(
            {
                "id": r["id"],
                "report_no": r["report_no"],
                "report_status": r["report_status"],
                "result": r["result"],
                "is_latest": lot["latest_report_id"] == r["id"],
                "inspector": r["inspector"],
                "approver": r["approver"],
                "issue_date": r["issue_date"],
                "sampling_date": r["sampling_date"],
                "conclusion": r["conclusion"],
                "shipped": bool(is_report_shipped(conn, r["id"])),
            }
        )

    order_items = conn.execute(
        """SELECT oi.* FROM order_items oi
           JOIN orders o ON o.id=oi.order_id
           WHERE oi.finished_lot_id=? AND COALESCE(o.voided,0)=0 ORDER BY oi.id""",
        (finished_lot_id,),
    ).fetchall()
    order_map = {}
    for oi in order_items:
        o = conn.execute("SELECT * FROM orders WHERE id=?", (oi["order_id"],)).fetchone()
        if o is None:
            continue
        rep = conn.execute(
            "SELECT report_no FROM inspection_reports WHERE id=?", (oi["inspection_report_id"],)
        ).fetchone()
        item = {
            "product_name": oi["product_name"],
            "batch_no": oi["batch_no"],
            "bags": oi["bags"],
            "weight_tons": oi["weight_tons"],
            "amount": oi["amount"],
            "inspection_report_id": oi["inspection_report_id"],
            "report_no": rep["report_no"] if rep else None,
        }
        if o["id"] not in order_map:
            order_map[o["id"]] = {
                "id": o["id"],
                "order_no": o["order_no"],
                "order_date": o["order_date"],
                "customer_name": o["customer_name"],
                "sales_region": o["sales_region"],
                "contact": o["contact"],
                "phone": o["phone"],
                "total_weight": o["total_weight"],
                "total_amount": o["total_amount"],
                "items": [],
            }
        order_map[o["id"]]["items"].append(item)
    orders = list(order_map.values())

    sales_rows = conn.execute(
        """SELECT s.*, r.report_no FROM sales_records s
           LEFT JOIN inspection_reports r ON r.id=s.inspection_report_id
           WHERE s.finished_lot_id=? AND COALESCE(s.voided,0)=0 ORDER BY s.id""",
        (finished_lot_id,),
    ).fetchall()
    sales = [
        {
            "order_no": s["order_no"],
            "customer_name": s["customer_name"],
            "sales_region": s["sales_region"],
            "product_name": s["product_name"],
            "batch_no": s["batch_no"],
            "spec_jin": s["spec_jin"],
            "bags": s["bags"],
            "inspection_report_id": s["inspection_report_id"],
            "report_no": s["report_no"],
            "remark": s["remark"],
        }
        for s in sales_rows
    ]

    latest_report = None
    if lot["latest_report_id"]:
        latest_report = conn.execute(
            "SELECT report_no FROM inspection_reports WHERE id=?", (lot["latest_report_id"],)
        ).fetchone()
    finished = {
        "id": lot["id"],
        "production_id": lot["production_id"],
        "batch_no": lot["batch_no"],
        "product_name": lot["product_name"],
        "spec_kg": lot["spec_kg"],
        "spec_jin": round(float(lot["spec_kg"]) * 2, 2),
        "production_date": lot["production_date"],
        "standard": lot["standard"],
        "eagle_mark": bool(lot["eagle_mark"]),
        "quality_grade": lot["quality_grade"],
        "qty_in": lot["qty_in"],
        "qty_remaining": lot["qty_remaining"],
        "inspection_status": lot["inspection_status"],
        "lot_status": lot["lot_status"] if "lot_status" in lot.keys() else "正常",
        "status_reason": lot["status_reason"] if "status_reason" in lot.keys() else "",
        "production_status": prod["business_status"] if prod is not None and "business_status" in prod.keys() else "正常",
        "latest_report_id": lot["latest_report_id"],
        "latest_report_no": latest_report["report_no"] if latest_report else None,
        "production_seq": prod["seq"] if prod else None,
    }
    return {
        "finished_lot": finished,
        "productions": productions,
        "raw_lots": raw_lots,
        "reports": reports,
        "orders": orders,
        "sales": sales,
    }


def _search_finished_lot_ids(conn, q):
    like = "%" + q + "%"
    ids = set()
    for r in conn.execute(
        """SELECT DISTINCT fl.id FROM weigh_tickets w
           JOIN production_raw_usage pu ON pu.raw_lot_id=w.raw_lot_id
           JOIN finished_lots fl ON fl.production_id=pu.production_id
           WHERE w.ticket_no LIKE ?""",
        (like,),
    ):
        ids.add(r["id"])
    for r in conn.execute(
        """SELECT DISTINCT fl.id FROM raw_lots l
           JOIN production_raw_usage pu ON pu.raw_lot_id=l.id
           JOIN finished_lots fl ON fl.production_id=pu.production_id
           WHERE l.batch_no LIKE ?""",
        (like,),
    ):
        ids.add(r["id"])
    for r in conn.execute(
        """SELECT fl.id FROM production_records p JOIN finished_lots fl ON fl.production_id=p.id
           WHERE p.batch_no LIKE ?""",
        (like,),
    ):
        ids.add(r["id"])
    for r in conn.execute("SELECT id FROM finished_lots WHERE batch_no LIKE ?", (like,)):
        ids.add(r["id"])
    for r in conn.execute(
        "SELECT finished_lot_id FROM inspection_reports WHERE report_no LIKE ?", (like,)
    ):
        ids.add(r["finished_lot_id"])
    for r in conn.execute(
        """SELECT DISTINCT oi.finished_lot_id FROM order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE COALESCE(o.voided,0)=0 AND (o.order_no LIKE ? OR o.customer_name LIKE ? OR o.sales_region LIKE ?)""",
        (like, like, like),
    ):
        ids.add(r["finished_lot_id"])
    if not ids:
        return []
    ids_list = sorted(ids)
    rows = conn.execute(
        "SELECT id FROM finished_lots WHERE id IN (%s) AND COALESCE(lot_status,'正常')='正常' ORDER BY id"
        % ",".join("?" for _ in ids_list),
        ids_list,
    ).fetchall()
    return [r["id"] for r in rows]


def _chains_by_raw_lot(conn, raw_lot_id):
    chains = []
    prod_ids = [
        r["production_id"]
        for r in conn.execute(
            """SELECT DISTINCT pu.production_id FROM production_raw_usage pu
               JOIN production_records pr ON pr.id=pu.production_id
               WHERE pu.raw_lot_id=? AND COALESCE(pr.business_status,'正常')<>'已作废'""",
            (raw_lot_id,),
        ).fetchall()
    ]
    for pid in prod_ids:
        for lot in conn.execute("SELECT id FROM finished_lots WHERE production_id=?", (pid,)):
            chain = build_chain(conn, lot["id"])
            if chain:
                chains.append(chain)
    return chains


def _chains_by_order(conn, order_id):
    order = conn.execute("SELECT voided FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None or int(order["voided"] or 0):
        return []
    lot_ids = [
        r["finished_lot_id"]
        for r in conn.execute(
            "SELECT DISTINCT finished_lot_id FROM order_items WHERE order_id=?", (order_id,)
        ).fetchall()
    ]
    chains = []
    for lid in lot_ids:
        chain = build_chain(conn, lid)
        if chain:
            chains.append(chain)
    return chains


@router.get("/api/trace")
def trace_search(q: str = "", user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        chains = []
        if q.strip():
            for fid in _search_finished_lot_ids(conn, q.strip()):
                chain = build_chain(conn, fid)
                if chain:
                    chains.append(chain)
        return {"query": q, "chains": chains}
    finally:
        conn.close()


@router.get("/api/trace/finished-lot/{lot_id}")
def trace_finished_lot(lot_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        chain = build_chain(conn, lot_id)
        if chain is None:
            raise HTTPException(status_code=404, detail="成品批次不存在")
        return chain
    finally:
        conn.close()


@router.get("/api/trace/raw-lot/{raw_lot_id}")
def trace_raw_lot(raw_lot_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        return {"chains": _chains_by_raw_lot(conn, raw_lot_id)}
    finally:
        conn.close()


@router.get("/api/trace/order/{order_id}")
def trace_order(order_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        return {"chains": _chains_by_order(conn, order_id)}
    finally:
        conn.close()


@router.get("/api/trace/report/{report_id}")
def trace_report(report_id: int, user: dict = Depends(_get_user)):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        rep = conn.execute(
            "SELECT finished_lot_id FROM inspection_reports WHERE id=?", (report_id,)
        ).fetchone()
        if rep is None:
            raise HTTPException(status_code=404, detail="报告不存在")
        chain = build_chain(conn, rep["finished_lot_id"])
        if chain is None:
            raise HTTPException(status_code=404, detail="成品批次不存在")
        return chain
    finally:
        conn.close()


@router.get("/api/trace/export")
def trace_export(
    finished_lot_id: int = 0,
    raw_lot_id: int = 0,
    order_id: int = 0,
    q: str = "",
    user: dict = Depends(_get_user),
):
    _require(user, ROLE_VIEWER)
    conn = database.connect()
    try:
        chains = []
        if finished_lot_id:
            chain = build_chain(conn, finished_lot_id)
            if chain:
                chains.append(chain)
        elif raw_lot_id:
            chains = _chains_by_raw_lot(conn, raw_lot_id)
        elif order_id:
            chains = _chains_by_order(conn, order_id)
        elif q.strip():
            for fid in _search_finished_lot_ids(conn, q.strip()):
                chain = build_chain(conn, fid)
                if chain:
                    chains.append(chain)
        if not chains:
            raise HTTPException(status_code=400, detail="没有匹配的追溯记录")
        settings = _settings(conn)
    finally:
        conn.close()
    buf = excel_export.to_xlsm(excel_export.build_trace_xlsx(
        chains, margins=excel_export.get_report_margins(settings, "trace")))
    fname = "批次追溯报告_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
    headers = {
        "Content-Disposition": 'attachment; filename="export.xlsm"; filename*=UTF-8\'\'%s' % quote(fname),
        "Cache-Control": "no-store",
    }
    return Response(content=buf.getvalue(), media_type=excel_export.XLSM_MEDIA_TYPE, headers=headers)


# ----------------------------- 监管台账扁平数据（供 BE2 导出） -----------------------------


def fetch_reports_flat(conn):
    rows = conn.execute("SELECT * FROM inspection_reports ORDER BY id DESC").fetchall()
    out = []
    for r in rows:
        items = conn.execute(
            "SELECT * FROM inspection_report_items WHERE report_id=? ORDER BY line_no", (r["id"],)
        ).fetchall()
        parts = []
        for it in items:
            parts.append("%s:%s/%s" % (it["item_name"], it["measured_value"] or "-", it["conclusion"] or "-"))
        d = dict(r)
        d["items_summary"] = "；".join(parts)
        out.append(d)
    return out


def fetch_trace_flat_rows(conn):
    lots = conn.execute(
        "SELECT * FROM finished_lots WHERE COALESCE(lot_status,'正常')='正常' ORDER BY id"
    ).fetchall()
    out = []
    for lot in lots:
        prod = conn.execute("SELECT * FROM production_records WHERE id=?", (lot["production_id"],)).fetchone()
        usages = conn.execute(
            "SELECT * FROM production_raw_usage WHERE production_id=? ORDER BY line_no",
            (lot["production_id"],),
        ).fetchall()
        raw_batches, raw_tickets, farmers, raw_lot_ids = [], [], [], []
        for u in usages:
            if u["raw_lot_id"] in raw_lot_ids:
                continue
            raw_lot_ids.append(u["raw_lot_id"])
            if u["raw_batch_no"]:
                raw_batches.append(u["raw_batch_no"])
            for t in conn.execute(
                "SELECT ticket_no, farmer_name FROM weigh_tickets WHERE raw_lot_id=? AND COALESCE(voided,0)=0 ORDER BY id",
                (u["raw_lot_id"],),
            ).fetchall():
                raw_tickets.append(t["ticket_no"])
                if t["farmer_name"] not in farmers:
                    farmers.append(t["farmer_name"])

        latest = None
        if lot["latest_report_id"]:
            latest = conn.execute(
                "SELECT * FROM inspection_reports WHERE id=?", (lot["latest_report_id"],)
            ).fetchone()
        if latest is None:
            latest = conn.execute(
                "SELECT * FROM inspection_reports WHERE finished_lot_id=? AND report_status='已签发' "
                "ORDER BY id DESC LIMIT 1",
                (lot["id"],),
            ).fetchone()

        order_nos, customers = [], []
        sales_tons, sales_amount = 0.0, 0.0
        for oi in conn.execute(
            """SELECT oi.* FROM order_items oi JOIN orders o ON o.id=oi.order_id
               WHERE oi.finished_lot_id=? AND COALESCE(o.voided,0)=0 ORDER BY oi.id""",
            (lot["id"],),
        ).fetchall():
            o = conn.execute("SELECT order_no, customer_name FROM orders WHERE id=?", (oi["order_id"],)).fetchone()
            if o:
                order_nos.append(o["order_no"])
                if o["customer_name"] not in customers:
                    customers.append(o["customer_name"])
            sales_tons += float(oi["weight_tons"] or 0)
            sales_amount += float(oi["amount"] or 0)

        out.append(
            {
                "finished_lot_id": lot["id"],
                "finished_batch_no": lot["batch_no"],
                "product_name": lot["product_name"],
                "production_seq": prod["seq"] if prod else None,
                "production_date": lot["production_date"],
                "finished_tons": lot["qty_in"],
                "raw_batches": ", ".join(raw_batches),
                "raw_tickets": ", ".join(raw_tickets),
                "farmers": ", ".join(farmers),
                "inspection_status": lot["inspection_status"],
                "latest_report_no": latest["report_no"] if latest else "",
                "result": latest["result"] if latest else "",
                "issue_date": latest["issue_date"] if latest else "",
                "inspector": latest["inspector"] if latest else "",
                "orders": ", ".join(order_nos),
                "customers": ", ".join(customers),
                "sales_tons": round(sales_tons, 3),
                "sales_amount": round(sales_amount, 2),
            }
        )
    return out
