# -*- coding: utf-8 -*-
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from auth import (_request_role, get_current_user, is_mobile_request,
                  mobile_entry_home, role_home_page)
from common import STATIC_DIR
from version import APP_VERSION

router = APIRouter()

PAGES = ["dashboard", "inbound", "production", "outbound", "inspection", "inventory", "records", "admin", "account"]


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@router.get("/", include_in_schema=False)
def root(request: Request):
    role = _request_role(request)
    if role:
        return RedirectResponse(role_home_page(role))
    return RedirectResponse("/dashboard")


@router.get("/entry", include_in_schema=False)
def entry_home(request: Request, user: Dict[str, Any] = Depends(get_current_user)):
    if is_mobile_request(request):
        return RedirectResponse(mobile_entry_home(user["role"]))
    return RedirectResponse(role_home_page(user["role"]))


@router.get("/login", include_in_schema=False)
def login_page():
    html = (STATIC_DIR / "login.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__APP_VERSION__", APP_VERSION))


@router.get("/{page_name}", include_in_schema=False)
def serve_page(page_name: str, request: Request):
    if page_name in PAGES:
        role = _request_role(request)
        allowed_page = {"生产员": "production", "出库员": "outbound", "入库员": "inbound"}.get(role)
        if allowed_page and page_name not in (allowed_page, "account"):
            return RedirectResponse(role_home_page(role))
        target = STATIC_DIR / (page_name + ".html")
        if target.exists():
            return FileResponse(target)
    raise HTTPException(status_code=404, detail="页面不存在")
