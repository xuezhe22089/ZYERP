# -*- coding: utf-8 -*-
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

import database
import excel_export
import security
from auth import COOKIE_NAME, get_current_user, require_roles
from common import get_settings_dict, parse_date_or_400, user_public
from schemas import (ChangePasswordIn, ConfirmIn, LoginIn, ResetPasswordIn,
                     RestoreIn, UserIn, UserUpdateIn)
from version import APP_VERSION

router = APIRouter()

@router.post("/api/login")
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


@router.post("/api/logout")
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


@router.get("/api/health")
def health():
    return {"ok": True, "app": "zyerp", "version": APP_VERSION, "db": database.db_info()}


@router.get("/api/me")
def me(user: Dict[str, Any] = Depends(get_current_user)):
    return user


@router.post("/api/change-password")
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


@router.get("/api/users")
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


@router.post("/api/users")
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


@router.post("/api/users/{user_id}/reset-password")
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


@router.put("/api/users/{user_id}")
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


@router.get("/api/settings")
def get_settings(user: Dict[str, Any] = Depends(get_current_user)):
    conn = database.connect()
    try:
        return get_settings_dict(conn)
    finally:
        conn.close()


@router.get("/api/logs")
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


@router.get("/api/admin/backups")
def list_backups(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return {"db": database.db_info(), "backups": database.list_backups()}


@router.post("/api/admin/backup")
def manual_backup(user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    dest = database.backup_database(kind="manual")
    with database.tx() as conn:
        database.log_action(conn, user, "手动备份", dest.name)
    return {"ok": True, "file": dest.name}


@router.post("/api/admin/restore")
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


@router.put("/api/settings")
def update_settings_put(payload: Dict[str, str], user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return _save_settings(payload, user)


@router.post("/api/admin/settings")
def update_settings(payload: Dict[str, str], user: Dict[str, Any] = Depends(get_current_user)):
    require_roles(user, ["管理员"])
    return _save_settings(payload, user)


@router.post("/api/admin/clear-data")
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
