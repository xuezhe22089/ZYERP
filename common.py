# -*- coding: utf-8 -*-
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import Response

import database
import excel_export

BASE_DIR = Path(__file__).resolve().parent


STATIC_DIR = BASE_DIR / "static"


def parse_date_or_400(value, field_name):
    text = (value or "").strip()
    if not text:
        return database.today_str()
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="%s 格式应为 YYYY-MM-DD" % field_name)
    # 统一输出补零后的 YYYY-MM-DD，避免 "2026-1-5" 破坏日期筛选与统计口径。
    return parsed.strftime("%Y-%m-%d")


def parse_business_date_or_400(value, field_name, fallback=""):
    """业务单据日期（入库/生产/出库/检验）：格式合法且不允许填未来日期。"""
    raw = (value or "").strip()
    if raw:
        text = parse_date_or_400(raw, field_name)
    elif (fallback or "").strip():
        text = parse_date_or_400(fallback, field_name)
    else:
        text = parse_date_or_400("", field_name)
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


def _require_reason(reason, label="操作"):
    text = (reason or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="请填写%s原因" % label)
    return text
