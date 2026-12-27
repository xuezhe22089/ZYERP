import io
import random
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import database
import excel_export
import inspection_api
import print_screenshot
import security

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
COOKIE_NAME = "zyerp_session"

database.init_db()

app = FastAPI(title="志盈米业进销存 ERP", version="0.1.2")
app.include_router(inspection_api.router)


def _backup_loop():
    while True:
        time.sleep(6 * 3600)
        try:
            database.backup_database()
        except Exception:
            pass


threading.Thread(target=_backup_loop, daemon=True).start()

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ----------------------------- 手机端仅录入 -----------------------------

MOBILE_UA_PATTERN = re.compile(
    r"(Android|iPhone|iPod|iPad|Mobile|Windows Phone|HarmonyOS|OpenHarmony|BlackBerry|Opera Mini|IEMobile)",
    re.I,
)
MOBILE_ENTRY_PAGES = {
    "管理员": ["inbound", "production", "outbound"],
    "生产员": ["production"],
    "出库员": ["outbound"],
}
MOBILE_ALLOWED_API = {
    ("POST", "/api/login"),
    ("POST", "/api/logout"),
    ("GET", "/api/me"),
    ("POST", "/api/change-password"),
    ("GET", "/api/settings"),
    ("GET", "/api/standards"),
    ("GET", "/api/raw-varieties"),
    ("GET", "/api/products"),
    ("GET", "/api/raw/lots"),
    ("GET", "/api/finished-lots"),
    ("GET", "/api/raw/inbound/used-tares"),
    ("POST", "/api/raw/inbound"),
    ("POST", "/api/production"),
    ("POST", "/api/orders"),
}
MOBILE_PAGE_SET = {"dashboard", "inbound", "production", "outbound", "inspection", "inventory", "records", "admin", "account"}
ROLE_API_ALLOWLIST = {
    "生产员": [
        re.compile(r"^/api/(login|logout|me|health|change-password|settings|standards|products|raw-varieties|finished-lots|production|export/production)$"),
        re.compile(r"^/api/raw/lots$"),
        re.compile(r"^/api/scrap-requests(/mine)?$"),
    ],
    "出库员": [
        re.compile(r"^/api/(login|logout|me|health|change-password|settings|finished-lots|sales|export/combined)$"),
        re.compile(r"^/api/orders(/\d+(/export)?)?$"),
        re.compile(r"^/api/scrap-requests(/mine)?$"),
    ],
}


def role_home_page(role) -> str:
    return {"管理员": "/dashboard", "生产员": "/production", "出库员": "/outbound"}.get(role or "", "/dashboard")


def role_api_allowed(role, path) -> bool:
    patterns = ROLE_API_ALLOWLIST.get(role)
    if not patterns:
        return True
    return any(rx.match(path) for rx in patterns)


def is_mobile_request(request: Request) -> bool:
    return bool(MOBILE_UA_PATTERN.search(request.headers.get("user-agent", "")))


def mobile_entry_home(role) -> str:
    pages = MOBILE_ENTRY_PAGES.get(role or "", [])
    return "/" + pages[0] if pages else "/login"


def _request_role(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    conn = database.connect()
    try:
        row = conn.execute(
            """SELECT u.role, u.enabled, s.expires_at
               FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token = ?""",
            (token,),
        ).fetchone()
        if row is None or not row["enabled"] or row["expires_at"] < database.now_str():
            return None
        return row["role"]
    finally:
        conn.close()


@app.middleware("http")
async def mobile_entry_only(request: Request, call_next):
    """手机浏览器登录后只允许进入录入页面（按角色），其余页面和 API 一律拦截。电脑端不受影响。"""
    path = request.url.path
    role = _request_role(request)
    if path.startswith("/api/") and role and not role_api_allowed(role, path):
        return JSONResponse(status_code=403, content={"detail": "当前角色没有此操作权限"})
    if is_mobile_request(request):
        if path.startswith("/api/"):
            if (request.method, path) not in MOBILE_ALLOWED_API:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "手机端仅支持录入，查看列表、库存、报表、导出和系统管理请在电脑端操作"},
                )
        elif request.method in ("GET", "HEAD"):
            if path in ("/", "/entry"):
                if not role:
                    return RedirectResponse("/login")
                if path == "/entry":
                    return RedirectResponse(mobile_entry_home(role))
                return RedirectResponse("/entry")
            elif path != "/login":
                if path.startswith("/print/"):
                    return RedirectResponse(mobile_entry_home(role) if role else "/login")
                name = path.lstrip("/").split("/")[0]
                if name in MOBILE_PAGE_SET and name != "account":
                    if not role:
                        return RedirectResponse("/login")
                    if name not in MOBILE_ENTRY_PAGES.get(role, []):
                        return RedirectResponse(mobile_entry_home(role))
    response = await call_next(request)
    if not path.startswith("/api/") and not path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ----------------------------- 通用工具 -----------------------------


def parse_date_or_400(value, field_name):
    text = (value or "").strip()
    if not text:
        return database.today_str()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="%s 格式应为 YYYY-MM-DD" % field_name)
    return text


def parse_business_date_or_400(value, field_name):
    """业务单据日期（入库/生产/出库）：格式合法且不允许填未来日期。"""
    text = parse_date_or_400(value, field_name)
    if text > database.today_str():
        raise HTTPException(status_code=400, detail="%s不能为未来日期" % field_name)
    return text


def get_settings_dict(conn):
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def user_public(row):
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def get_current_user(request: Request):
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


def require_roles(user, roles):
    if user["role"] not in roles:
        raise HTTPException(status_code=403, detail="当前角色没有此操作权限")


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


def xlsx_response(buf, filename):
    headers = {
        "Content-Disposition": 'attachment; filename="export.xlsx"; filename*=UTF-8\'\'%s' % quote(filename),
        "Cache-Control": "no-store",
    }
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


def xlsm_response(buf, filename):
    headers = {
        "Content-Disposition": 'attachment; filename="export.xlsm"; filename*=UTF-8\'\'%s' % quote(filename),
        "Cache-Control": "no-store",
    }
    return Response(
        content=buf.getvalue(),
        media_type=excel_export.XLSM_MEDIA_TYPE,
        headers=headers,
    )


# ----------------------------- 请求模型 -----------------------------


class LoginIn(BaseModel):
    username: str
    password: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str


class ProductIn(BaseModel):
    name: str
    spec_kg: float = Field(gt=0)
    standard: str = "GB/T1354-2018"
    eagle_mark: bool = False
    quality_grade: str = "优质一等"


class UserIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    role: str


class ResetPasswordIn(BaseModel):
    new_password: str


class RawInboundIn(BaseModel):
    inbound_date: str = ""
    variety_id: int
    farmer_name: str
    id_card: str = ""
    phone: str = ""
    address: str = ""
    gross_weight: float = Field(gt=0)
    tare_weight: float = Field(ge=0)
    unit_price: float
    manager: str = ""
    handler: str = ""
    buyer: str = ""
    remark: str = ""
    confirm_duplicate_tare: bool = False
    confirm_over_40: bool = False
    split_group: Optional[str] = None
    split_car_no: Optional[int] = None
    split_car_total: Optional[int] = None
    split_amount: Optional[float] = None


class VarietyIn(BaseModel):
    name: str
    yield_rate: float


class VarietyUpdateIn(BaseModel):
    name: Optional[str] = None
    yield_rate: Optional[float] = None
    active: Optional[bool] = None


class ProductUpdateIn(BaseModel):
    name: Optional[str] = None
    spec_kg: Optional[float] = None
    standard: Optional[str] = None
    eagle_mark: Optional[bool] = None
    quality_grade: Optional[str] = None
    active: Optional[bool] = None


class StandardIn(BaseModel):
    name: str
    quality_grade: str = ""
    basis: str = ""


class StandardUpdateIn(BaseModel):
    name: Optional[str] = None
    quality_grade: Optional[str] = None
    basis: Optional[str] = None


class UserUpdateIn(BaseModel):
    display_name: Optional[str] = None
    role: Optional[str] = None
    enabled: Optional[bool] = None


class UsageIn(BaseModel):
    raw_variety_id: int
    raw_lot_id: Optional[int] = None
    input_qty: Optional[float] = None
    ratio_percent: Optional[float] = None


class ProductionIn(BaseModel):
    product_id: int
    production_date: str = ""
    batch_no: str = ""
    quality_manager: str = ""
    eagle_mark: Optional[bool] = None
    standard: Optional[str] = None
    quality_grade: Optional[str] = None
    finished_tons: float = Field(gt=0)
    remark: str = ""
    usages: List[UsageIn] = Field(default_factory=list)
    auto_inspection_report: bool = False


class OrderItemIn(BaseModel):
    finished_lot_id: int
    bags: float
    unit_price: float
    remark: str = ""


class OrderIn(BaseModel):
    sales_region: str
    customer_name: str
    contact: str = ""
    phone: str = ""
    order_date: str = ""
    handler: str = ""
    keeper: str = ""
    remark: str = ""
    items: List[OrderItemIn]


class CombinedExportIn(BaseModel):
    order_ids: List[int]


class ConfirmIn(BaseModel):
    confirm: bool = False


class RestoreIn(BaseModel):
    file: str


class VoidIn(BaseModel):
    reason: str = ""


class ScrapRequestIn(BaseModel):
    request_type: str
    action: str = ""
    target_id: int
    reason: str = ""


class RawScrapIn(BaseModel):
    raw_lot_id: int
    qty: float
    reason: str = ""


class RawScrapRevertIn(BaseModel):
    reason: str = ""


def _require_reason(reason, label="操作"):
    text = (reason or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="请填写%s原因" % label)
    return text


def _first_ledger_id(conn, source_type, source_id, change_type):
    row = conn.execute(
        """SELECT id FROM stock_ledger
           WHERE source_type=? AND source_id=? AND change_type=?
           ORDER BY id DESC LIMIT 1""",
        (source_type, source_id, change_type),
    ).fetchone()
    return row["id"] if row else None


# ----------------------------- 登录与用户 -----------------------------


@app.post("/api/login")
def login(payload: LoginIn):
    username = payload.username.strip()
    conn = database.connect()
    try:
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if user is None or not user["enabled"] or not security.verify_password(payload.password, user["salt"], user["password_hash"]):
            raise HTTPException(status_code=400, detail="账号或密码错误")
        token = secrets.token_urlsafe(32)
        expires = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        now = database.now_str()
        conn.execute(
            "INSERT INTO sessions(token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (token, user["id"], expires, now),
        )
        database.log_action(conn, user, "登录", "登录成功")
        conn.commit()
        data = user_public(user)
    finally:
        conn.close()
    resp = JSONResponse({"ok": True, "user": data})
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=7 * 86400, path="/")
    return resp


@app.post("/api/logout")
def logout(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        conn = database.connect()
        try:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
        finally:
            conn.close()
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@app.get("/api/health")
def health():
    return {"ok": True, "app": "zyerp", "version": "0.1.2", "db": database.db_info()}


@app.get("/api/me")
def me(user: Dict[str, Any] = Depends(get_current_user)):
    return user


@app.post("/api/change-password")
def change_password(payload: ChangePasswordIn, user: Dict[str, Any] = Depends(get_current_user)):
    if len(payload.new_password) < 6:
        raise HTTPException(status_code=400, detail="新密码至少 6 位")
    with database.tx() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not security.verify_password(payload.old_password, row["salt"], row["password_hash"]):
            raise HTTPException(status_code=400, detail="原密码错误")
        salt, password_hash = security.hash_password(payload.new_password)
        conn.execute("UPDATE users SET salt=?, password_hash=? WHERE id=?", (salt, password_hash, user["id"]))
        database.log_action(conn, user, "修改密码", "修改本人密码")
    return {"ok": True}


@app.get("/api/users")
def list_users(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        rows = conn.execute(
            "SELECT id, username, display_name, role, enabled, created_at FROM users ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/users")
def create_user(payload: UserIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="请填写账号")
    if len(payload.password) < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    if payload.role not in ("管理员", "生产员", "出库员"):
        raise HTTPException(status_code=400, detail="角色只能是管理员、生产员或出库员")
    salt, password_hash = security.hash_password(payload.password)
    with database.tx() as conn:
        exists = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="账号已存在")
        conn.execute(
            """INSERT INTO users(username, display_name, salt, password_hash, role, enabled, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (username, payload.display_name.strip() or username, salt, password_hash, payload.role, database.now_str()),
        )
        database.log_action(conn, user, "新增用户", "%s（%s）" % (username, payload.role))
    return {"ok": True}


@app.post("/api/users/{user_id}/reset-password")
def reset_user_password(user_id: int, payload: ResetPasswordIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    if len(payload.new_password) < 6:
        raise HTTPException(status_code=400, detail="密码至少 6 位")
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        salt, password_hash = security.hash_password(payload.new_password)
        conn.execute("UPDATE users SET salt=?, password_hash=? WHERE id=?", (salt, password_hash, user_id))
        database.log_action(conn, user, "重置密码", "重置账号 %s" % target["username"])
    return {"ok": True}


@app.put("/api/users/{user_id}")
def update_user(user_id: int, payload: UserUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        new_role = payload.role if payload.role is not None else target["role"]
        if payload.role is not None and new_role not in ("管理员", "生产员", "出库员"):
            raise HTTPException(status_code=400, detail="角色只能是管理员、生产员或出库员")
        new_enabled = payload.enabled if payload.enabled is not None else bool(target["enabled"])
        new_display = (payload.display_name.strip() if payload.display_name is not None else target["display_name"]) or target["username"]

        if not new_enabled and target["id"] == user["id"]:
            raise HTTPException(status_code=400, detail="不能停用当前登录的账号")

        is_losing_admin = (target["role"] == "管理员") and (not new_enabled or new_role != "管理员")
        if is_losing_admin:
            other_admins = conn.execute(
                "SELECT COUNT(*) AS c FROM users WHERE role='管理员' AND enabled=1 AND id<>?",
                (target["id"],),
            ).fetchone()["c"]
            if other_admins == 0:
                raise HTTPException(status_code=400, detail="至少保留一个启用的管理员")

        conn.execute(
            "UPDATE users SET display_name=?, role=?, enabled=? WHERE id=?",
            (new_display, new_role, 1 if new_enabled else 0, target["id"]),
        )
        if not new_enabled:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (target["id"],))
        database.log_action(
            conn,
            user,
            "修改用户",
            "%s（%s，%s）" % (target["username"], new_role, "启用" if new_enabled else "停用"),
        )
        row = conn.execute("SELECT * FROM users WHERE id=?", (target["id"],)).fetchone()
    return {"ok": True, "user": dict(row)}


# ----------------------------- 基础资料 -----------------------------


@app.get("/api/settings")
def get_settings(user: Dict[str, Any] = Depends(get_current_user)):
    conn = database.connect()
    try:
        return get_settings_dict(conn)
    finally:
        conn.close()


@app.get("/api/raw-varieties")
def list_raw_varieties(include_inactive: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        sql = "SELECT * FROM raw_varieties"
        if not include_inactive:
            sql += " WHERE active=1"
        sql += " ORDER BY id"
        out = []
        for r in conn.execute(sql).fetchall():
            d = dict(r)
            d["active"] = bool(d["active"])
            out.append(d)
        return out
    finally:
        conn.close()


def _validate_yield_rate(rate):
    if rate is None:
        return
    if not (0 < float(rate) <= 1):
        raise HTTPException(status_code=400, detail="出米率需在 0 到 1 之间")


@app.post("/api/raw-varieties")
def create_raw_variety(payload: VarietyIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写品种名称")
    _validate_yield_rate(payload.yield_rate)
    with database.tx() as conn:
        exists = conn.execute("SELECT id FROM raw_varieties WHERE name=?", (name,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="品种名称已存在")
        cur = conn.execute(
            "INSERT INTO raw_varieties(name, yield_rate, active) VALUES (?, ?, 1)",
            (name, round(float(payload.yield_rate), 4)),
        )
        row = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (cur.lastrowid,)).fetchone()
        database.log_action(conn, user, "新增原粮品种", name)
    result = dict(row)
    result["active"] = bool(result["active"])
    return {"ok": True, "variety": result}


@app.put("/api/raw-varieties/{variety_id}")
def update_raw_variety(variety_id: int, payload: VarietyUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (variety_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="品种不存在")
        new_name = target["name"]
        if payload.name is not None:
            new_name = payload.name.strip()
            if not new_name:
                raise HTTPException(status_code=400, detail="请填写品种名称")
        new_rate = target["yield_rate"]
        if payload.yield_rate is not None:
            _validate_yield_rate(payload.yield_rate)
            new_rate = round(float(payload.yield_rate), 4)
        new_active = 1 if payload.active is None else (1 if payload.active else 0)

        if payload.name is not None:
            dup = conn.execute(
                "SELECT id FROM raw_varieties WHERE name=? AND id<>?", (new_name, target["id"])
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=400, detail="品种名称已存在")

        conn.execute(
            "UPDATE raw_varieties SET name=?, yield_rate=?, active=? WHERE id=?",
            (new_name, new_rate, new_active, target["id"]),
        )
        database.log_action(conn, user, "修改原粮品种", new_name)
        row = conn.execute("SELECT * FROM raw_varieties WHERE id=?", (target["id"],)).fetchone()
    result = dict(row)
    result["active"] = bool(result["active"])
    return {"ok": True, "variety": result}


@app.get("/api/standards")
def list_standards(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = conn.execute(
            """SELECT s.*,
                      (SELECT COUNT(*) FROM products p WHERE p.standard=s.name) AS product_count,
                      (SELECT COUNT(*) FROM production_records WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM finished_lots WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM inspection_reports WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM order_items WHERE standard=s.name) +
                      (SELECT COUNT(*) FROM sales_records WHERE standard=s.name) AS record_count
               FROM standards s ORDER BY s.id"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.post("/api/standards")
def create_standard(payload: StandardIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = database.standard_full_name(payload.name.strip(), payload.basis.strip())
    if not name:
        raise HTTPException(status_code=400, detail="请填写执行标准")
    if len(name) > 50:
        raise HTTPException(status_code=400, detail="执行标准不能超过 50 个字")
    quality_grade = payload.quality_grade.strip() or database.default_quality_grade_for_standard(name) or "优质一等"
    with database.tx() as conn:
        exists = conn.execute("SELECT id FROM standards WHERE name=?", (name,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="执行标准已存在")
        cur = conn.execute(
            "INSERT INTO standards(name, basis, quality_grade, created_at) VALUES (?, ?, ?, ?)",
            (name, name, quality_grade, database.now_str()),
        )
        database.log_action(conn, user, "新增执行标准", "%s（%s）" % (name, quality_grade))
        row = conn.execute("SELECT * FROM standards WHERE id=?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "standard": dict(row)}


@app.put("/api/standards/{standard_id}")
def update_standard(standard_id: int, payload: StandardUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM standards WHERE id=?", (standard_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="执行标准不存在")
        old_name = target["name"]
        old_grade = (target["quality_grade"] or "").strip() or database.default_quality_grade_for_standard(old_name)
        candidate_name = old_name if payload.name is None else payload.name.strip()
        if not candidate_name:
            raise HTTPException(status_code=400, detail="请填写执行标准")
        new_name = database.standard_full_name(candidate_name, payload.basis.strip() if payload.basis else "")
        if len(new_name) > 50:
            raise HTTPException(status_code=400, detail="执行标准不能超过 50 个字")
        if payload.quality_grade is not None:
            new_grade = payload.quality_grade.strip()
        else:
            new_grade = old_grade
        if not new_grade:
            new_grade = database.default_quality_grade_for_standard(new_name) or "优质一等"

        if new_name != old_name:
            dup = conn.execute(
                "SELECT id FROM standards WHERE name=? AND id<>?", (new_name, target["id"])
            ).fetchone()
            if dup is not None:
                raise HTTPException(status_code=400, detail="执行标准已存在")

        counts = {}
        if new_name != old_name:
            for table in (
                "products",
                "production_records",
                "finished_lots",
                "inspection_reports",
                "order_items",
                "sales_records",
            ):
                cur = conn.execute(
                    "UPDATE %s SET standard=? WHERE standard=?" % table,
                    (new_name, old_name),
                )
                counts[table] = cur.rowcount
            cur = conn.execute(
                "UPDATE inspection_reports SET inspection_basis=? WHERE standard=?",
                (new_name, new_name),
            )
            counts["inspection_basis"] = cur.rowcount
        if new_grade != old_grade or new_name != old_name:
            for table in ("products", "production_records", "finished_lots", "inspection_reports"):
                cur = conn.execute(
                    "UPDATE %s SET quality_grade=? WHERE standard=?" % table,
                    (new_grade, new_name),
                )
                counts["grade_" + table] = cur.rowcount
        conn.execute(
            "UPDATE standards SET name=?, basis=?, quality_grade=? WHERE id=?",
            (new_name, new_name, new_grade, target["id"]),
        )
        detail = "%s（%s）" % (old_name, old_grade)
        if new_name != old_name or new_grade != old_grade:
            detail += " -> %s（%s），全局同步" % (new_name, new_grade)
        database.log_action(conn, user, "修改执行标准", detail)
        row = conn.execute("SELECT * FROM standards WHERE id=?", (target["id"],)).fetchone()
    return {"ok": True, "standard": dict(row), "updated": counts}


@app.get("/api/products")
def list_products(include_inactive: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        sql = "SELECT * FROM products"
        if not include_inactive:
            sql += " WHERE active=1"
        sql += " ORDER BY name, spec_kg"
        out = []
        for r in conn.execute(sql).fetchall():
            d = dict(r)
            d["eagle_mark"] = bool(d["eagle_mark"])
            d["active"] = bool(d["active"])
            d["spec_jin"] = round(float(d["spec_kg"]) * 2, 2)
            out.append(d)
        return out
    finally:
        conn.close()


@app.post("/api/products")
def create_product(payload: ProductIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写产品名称")
    raw_standard = payload.standard.strip() or "GB/T1354-2018"
    with database.tx() as conn:
        standard = database.canonical_standard_name(conn, raw_standard)
        if not standard:
            raise HTTPException(status_code=400, detail="请选择执行标准")
        database.ensure_standard_exists(conn, standard)
        quality_grade = database.standard_quality_grade(conn, standard, payload.quality_grade.strip())
        exists = conn.execute(
            "SELECT id FROM products WHERE name=? AND spec_kg=?", (name, round(payload.spec_kg, 2))
        ).fetchone()
        if exists is not None:
            raise HTTPException(status_code=400, detail="同名称同规格的产品已存在")
        conn.execute(
            """INSERT INTO products(name, spec_kg, standard, eagle_mark, quality_grade, active, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)""",
            (
                name,
                round(payload.spec_kg, 2),
                standard,
                1 if payload.eagle_mark else 0,
                quality_grade,
                database.now_str(),
            ),
        )
        database.log_action(conn, user, "新增产品", "%s %skg" % (name, payload.spec_kg))
    return {"ok": True}


@app.put("/api/products/{product_id}")
def update_product(product_id: int, payload: ProductUpdateIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    with database.tx() as conn:
        target = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="产品不存在")
        new_name = target["name"]
        if payload.name is not None:
            new_name = payload.name.strip()
            if not new_name:
                raise HTTPException(status_code=400, detail="请填写产品名称")
        new_spec = target["spec_kg"]
        if payload.spec_kg is not None:
            if payload.spec_kg <= 0:
                raise HTTPException(status_code=400, detail="规格必须大于 0")
            new_spec = round(float(payload.spec_kg), 2)
        new_standard = target["standard"]
        if payload.standard is not None:
            raw_standard = payload.standard.strip()
            if not raw_standard:
                raise HTTPException(status_code=400, detail="请选择执行标准")
            new_standard = database.canonical_standard_name(conn, raw_standard)
            database.ensure_standard_exists(conn, new_standard)
        else:
            new_standard = database.canonical_standard_name(conn, new_standard)
        new_eagle = target["eagle_mark"]
        if payload.eagle_mark is not None:
            new_eagle = 1 if payload.eagle_mark else 0
        standard_grade = database.standard_quality_grade(conn, new_standard)
        if standard_grade:
            new_grade = standard_grade
        elif payload.quality_grade is not None:
            new_grade = payload.quality_grade.strip() or "优质一等"
        else:
            new_grade = target["quality_grade"]
        new_active = target["active"]
        if payload.active is not None:
            new_active = 1 if payload.active else 0

        dup = conn.execute(
            "SELECT id FROM products WHERE name=? AND spec_kg=? AND id<>?",
            (new_name, new_spec, target["id"]),
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=400, detail="同名称同规格的产品已存在")

        conn.execute(
            """UPDATE products SET name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?, active=?
               WHERE id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, new_active, target["id"]),
        )
        # 产品资料是主数据：同步当前库存批次与生产记录的产品字段；
        # 历史出库单/销售记录/检验报告保留当时快照，不随主数据改写。
        conn.execute(
            """UPDATE finished_lots SET product_name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?
               WHERE product_id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, target["id"]),
        )
        conn.execute(
            """UPDATE production_records SET product_name=?, spec_kg=?, standard=?, eagle_mark=?, quality_grade=?
               WHERE product_id=?""",
            (new_name, new_spec, new_standard, new_eagle, new_grade, target["id"]),
        )
        database.log_action(conn, user, "修改产品", "%s %skg" % (new_name, new_spec))
        row = conn.execute("SELECT * FROM products WHERE id=?", (target["id"],)).fetchone()
    result = dict(row)
    result["eagle_mark"] = bool(result["eagle_mark"])
    result["active"] = bool(result["active"])
    result["spec_jin"] = round(float(result["spec_kg"]) * 2, 2)
    return {"ok": True, "product": result}


# ----------------------------- 原粮检斤入库 -----------------------------


@app.get("/api/raw/inbound")
def list_raw_inbound(
    start_date: str = "",
    end_date: str = "",
    variety_id: Optional[int] = None,
    farmer: str = "",
    limit: int = 300,
    include_voided: int = 1,
    user: Dict[str, Any] = Depends(get_current_user),
):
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
        sql += " ORDER BY w.id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 2000)))
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/raw/inbound/used-tares")
def raw_inbound_used_tares(date: str = "", user: Dict[str, Any] = Depends(get_current_user)):
    """只返回某日已用皮重清单，供手机端拆车计算器避开同日重复皮重。"""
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


@app.post("/api/raw/inbound")
def create_raw_inbound(payload: RawInboundIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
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


@app.post("/api/raw/inbound/{ticket_id}/void")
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


@app.get("/api/raw/lots")
def list_raw_lots(only_available: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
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


@app.get("/api/raw/scraps")
def list_raw_scraps(user: Dict[str, Any] = Depends(get_current_user)):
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


@app.post("/api/raw/scraps")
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


@app.post("/api/raw/scraps/{scrap_id}/revert")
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


# ----------------------------- 生产记录 -----------------------------


@app.get("/api/production")
def list_production(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "生产员"])
    conn = database.connect()
    try:
        rows = fetch_production_rows(conn)
        rows.reverse()
        return rows
    finally:
        conn.close()


@app.post("/api/production")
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


def _void_production_tx(conn, production_id, reason, user, frozen_qty=0.0):
    rec = conn.execute("SELECT * FROM production_records WHERE id=?", (production_id,)).fetchone()
    if rec is None:
        raise HTTPException(status_code=404, detail="生产记录不存在")
    status = (rec["business_status"] or "正常").strip()
    if status != "正常":
        raise HTTPException(status_code=400, detail="该生产记录%s，不能作废" % status)
    lot = conn.execute(
        "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1", (production_id,)
    ).fetchone()
    if lot is None:
        raise HTTPException(status_code=400, detail="生产记录未关联成品批次，无法作废")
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
    order = conn.execute(
        """SELECT o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE oi.finished_lot_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id LIMIT 1""",
        (lot["id"],),
    ).fetchone()
    if order is not None:
        raise HTTPException(
            status_code=400,
            detail="成品批次已用于有效出库单（%s），请先作废出库单" % order["order_no"],
        )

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


@app.post("/api/production/{production_id}/void")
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


def _scrap_production_tx(conn, production_id, reason, user, frozen_qty=0.0):
    rec = conn.execute("SELECT * FROM production_records WHERE id=?", (production_id,)).fetchone()
    if rec is None:
        raise HTTPException(status_code=404, detail="生产记录不存在")
    status = (rec["business_status"] or "正常").strip()
    if status != "正常":
        raise HTTPException(status_code=400, detail="该生产记录%s，不能报废" % status)
    lot = conn.execute(
        "SELECT * FROM finished_lots WHERE production_id=? ORDER BY id LIMIT 1", (production_id,)
    ).fetchone()
    if lot is None:
        raise HTTPException(status_code=400, detail="生产记录未关联成品批次，无法报废")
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
    order = conn.execute(
        """SELECT o.order_no FROM order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE oi.finished_lot_id=? AND COALESCE(o.voided, 0)=0 ORDER BY oi.id LIMIT 1""",
        (lot["id"],),
    ).fetchone()
    if order is not None:
        raise HTTPException(
            status_code=400,
            detail="成品批次已用于有效出库单（%s），请先作废出库单" % order["order_no"],
        )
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


@app.post("/api/production/{production_id}/scrap")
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


# ----------------------------- 成品库存和出库单 -----------------------------


@app.get("/api/finished-lots")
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


@app.get("/api/orders")
def list_orders(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        ids = [r["id"] for r in conn.execute("SELECT id FROM orders ORDER BY id DESC LIMIT 300").fetchall()]
        return [fetch_order_detail(conn, oid, allow_voided=True) for oid in ids]
    finally:
        conn.close()


@app.get("/api/orders/{order_id}")
def get_order(order_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        return fetch_order_detail(conn, order_id)
    finally:
        conn.close()


@app.post("/api/orders")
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


@app.post("/api/orders/{order_id}/void")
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


# ----------------------------- 报废申请 -----------------------------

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


@app.get("/api/scrap-requests")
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


@app.get("/api/scrap-requests/mine")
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


@app.get("/api/scrap-requests/{request_id}")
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


@app.post("/api/scrap-requests")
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


@app.post("/api/scrap-requests/{request_id}/approve")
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


@app.post("/api/scrap-requests/{request_id}/reject")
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


# ----------------------------- 库存、销售、看板 -----------------------------


@app.get("/api/sales")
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


@app.get("/api/stock-ledger")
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


@app.get("/api/dashboard")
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


# ----------------------------- 导出和打印 -----------------------------


def get_order_for_output(conn, order_id):
    order = fetch_order_detail(conn, order_id)
    order["company_name"] = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司") + "（出库单）"
    return order


@app.get("/api/orders/{order_id}/export")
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


@app.get("/api/export/production")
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


@app.get("/api/export/retention-ledger")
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


@app.get("/api/export/sales")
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


@app.get("/api/export/workbook")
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


@app.post("/api/export/combined")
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


@app.get("/api/raw-grain-inspections")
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


@app.get("/api/export/raw-grain-inspection")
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


@app.get("/api/export/raw-ledger")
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


@app.get("/api/export/inbound")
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


@app.get("/api/export/inspection")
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


@app.get("/api/export/regulatory")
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


@app.get("/api/export/full-data")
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


@app.get("/print/{order_id}", response_class=HTMLResponse)
def print_order(order_id: int, autoprint: int = 0, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员", "出库员"])
    conn = database.connect()
    try:
        order = fetch_order_detail(conn, order_id)
        company = get_settings_dict(conn).get("company_name", "五常市志盈米业有限公司")
    finally:
        conn.close()
    return HTMLResponse(excel_export.render_print_order(order, company, autoprint=bool(autoprint)))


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


@app.get("/print/inbound/{ticket_id}", response_class=HTMLResponse)
def print_inbound_ticket(ticket_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        ticket, company = _load_inbound_print_data(conn, ticket_id)
    finally:
        conn.close()
    return HTMLResponse(excel_export.render_print_ticket(ticket, company, for_web=True))


@app.get("/api/raw/inbound/{ticket_id}/screenshot")
def screenshot_inbound_ticket(ticket_id: int, user: Dict[str, Any] = Depends(get_current_user)):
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


@app.get("/print/inspection/{report_id}", response_class=HTMLResponse)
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


@app.get("/print/inspection-record/{ticket_id}", response_class=HTMLResponse)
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


# ----------------------------- 管理功能 -----------------------------


@app.get("/api/logs")
def list_logs(
    limit: int = 200,
    start_date: str = "",
    end_date: str = "",
    username: str = "",
    action: str = "",
    user: Dict[str, Any] = Depends(get_current_user),
):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        sql = "SELECT * FROM operation_logs WHERE 1=1"
        params: List[Any] = []
        if start_date.strip():
            parse_date_or_400(start_date, "起始日期")
            sql += " AND substr(ts,1,10) >= ?"
            params.append(start_date.strip())
        if end_date.strip():
            parse_date_or_400(end_date, "截止日期")
            sql += " AND substr(ts,1,10) <= ?"
            params.append(end_date.strip())
        if username.strip():
            sql += " AND username LIKE ?"
            params.append("%" + username.strip() + "%")
        if action.strip():
            sql += " AND action LIKE ?"
            params.append("%" + action.strip() + "%")
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/admin/backups")
def list_backups(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return {"db": database.db_info(), "backups": database.list_backups()}


@app.post("/api/admin/backup")
def manual_backup(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    dest = database.backup_database(kind="manual")
    with database.tx() as conn:
        database.log_action(conn, user, "手动备份", dest.name)
    return {"ok": True, "file": dest.name}


@app.post("/api/admin/restore")
def restore_backup(payload: RestoreIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    result = database.restore_backup(payload.file.strip())
    with database.tx() as conn:
        database.log_action(conn, user, "恢复备份", result["restored"])
    return {
        "ok": True,
        "restored": result["restored"],
        "safety_backup": result["safety_backup"],
        "relogin_required": True,
    }


EDITABLE_SETTINGS = (
    "company_name",
    "default_quality_manager",
    "default_buyer",
    "default_handler",
    "default_keeper",
    "inspection_verifier",
    "inspection_inspector",
    "inspection_approver",
    "default_sampling_place",
    "retention_sampler",
    "retention_keeper",
    "stock_warn_raw_tons",
    "stock_warn_finished_tons",
) + tuple(excel_export.report_margin_setting_keys())


def _save_settings(payload: Dict[str, Any], user: Dict[str, Any]):
    updated = []
    with database.tx() as conn:
        for key, value in payload.items():
            if key not in EDITABLE_SETTINGS:
                continue
            text = str(value or "").strip()[:80]
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                (key, text),
            )
            updated.append(key)
        if not updated:
            raise HTTPException(status_code=400, detail="没有可保存的设置项")
        database.log_action(conn, user, "修改系统设置", "、".join(updated))
        settings = get_settings_dict(conn)
    return {"ok": True, "updated": updated, "settings": settings}


@app.put("/api/settings")
def update_settings_put(payload: Dict[str, str], user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return _save_settings(payload, user)


@app.post("/api/admin/settings")
def update_settings(payload: Dict[str, str], user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return _save_settings(payload, user)


@app.get("/api/report-margins")
def get_report_margins_api(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    conn = database.connect()
    try:
        settings = get_settings_dict(conn)
    finally:
        conn.close()
    return {"items": excel_export.report_margin_items(settings)}


@app.put("/api/report-margins")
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


@app.post("/api/admin/clear-data")
def clear_business_data(payload: ConfirmIn, user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="需要确认后才能清空业务数据")
    with database.tx() as conn:
        counts = {}
        for table in (
            "scrap_requests",
            "raw_scrap_records",
            "raw_inspection_results",
            "sales_records",
            "order_items",
            "orders",
            "stock_ledger",
            "production_raw_usage",
            "inspection_report_items",
            "inspection_reports",
            "finished_lots",
            "production_records",
            "weigh_tickets",
            "raw_lots",
        ):
            counts[table] = conn.execute("DELETE FROM %s" % table).rowcount
        conn.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('scrap_requests','raw_scrap_records','raw_inspection_results','sales_records','order_items','orders','stock_ledger',"
            "'production_raw_usage','inspection_report_items','inspection_reports','finished_lots',"
            "'production_records','weigh_tickets','raw_lots')"
        )
        database.log_action(
            conn,
            user,
            "清空业务数据",
            "出库单%d 生产%d 检斤%d 库存流水%d 检验报告%d"
            % (
                counts["orders"],
                counts["production_records"],
                counts["weigh_tickets"],
                counts["stock_ledger"],
                counts["inspection_reports"],
            ),
        )
    return {"ok": True, "deleted": counts}


# ----------------------------- 页面 -----------------------------

PAGES = ["dashboard", "inbound", "production", "outbound", "inspection", "inventory", "records", "admin", "account"]


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
def root(request: Request):
    role = _request_role(request)
    if role:
        return RedirectResponse(role_home_page(role))
    return RedirectResponse("/dashboard")


@app.get("/entry", include_in_schema=False)
def entry_home(request: Request, user: Dict[str, Any] = Depends(get_current_user)):
    if is_mobile_request(request):
        return RedirectResponse(mobile_entry_home(user["role"]))
    return RedirectResponse(role_home_page(user["role"]))


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/{page_name}", include_in_schema=False)
def serve_page(page_name: str, request: Request):
    if page_name in PAGES:
        role = _request_role(request)
        allowed_page = {"生产员": "production", "出库员": "outbound"}.get(role)
        if allowed_page and page_name not in (allowed_page, "account"):
            return RedirectResponse(role_home_page(role))
        target = STATIC_DIR / (page_name + ".html")
        if target.exists():
            return FileResponse(target)
    raise HTTPException(status_code=404, detail="页面不存在")
