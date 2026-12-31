# -*- coding: utf-8 -*-
import re

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

import database

COOKIE_NAME = "zyerp_session"


MOBILE_UA_PATTERN = re.compile(
    r"(Android|iPhone|iPod|iPad|Mobile|Windows Phone|HarmonyOS|OpenHarmony|BlackBerry|Opera Mini|IEMobile)",
    re.I,
)


MOBILE_ENTRY_PAGES = {
    "管理员": ["inbound", "production", "outbound"],
    "生产员": ["production"],
    "出库员": ["outbound"],
    "入库员": ["inbound"],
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
    ("GET", "/api/customers"),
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
        re.compile(r"^/api/customers$"),
        re.compile(r"^/api/orders(/\d+(/export)?)?$"),
        re.compile(r"^/api/scrap-requests(/mine)?$"),
    ],
    "入库员": [
        re.compile(r"^/api/(login|logout|me|health|change-password|settings|raw-varieties|raw/inbound|raw/lots|raw/scraps)$"),
        re.compile(r"^/api/raw/inbound/used-tares$"),
        re.compile(r"^/api/raw/inbound/\d+/screenshot$"),
    ],
}


def role_home_page(role) -> str:
    return {
        "管理员": "/dashboard",
        "生产员": "/production",
        "出库员": "/outbound",
        "入库员": "/inbound",
    }.get(role or "", "/dashboard")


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


def _auth_state(request: Request):
    """请求级认证缓存：返回 (是否带会话 Cookie, 有效用户字典或 None)。

    中间件、页面处理器和路由依赖共享同一次会话查询，避免同一请求重复查库。
    缓存只挂在当前请求的 request.state 上，不跨请求复用。
    """
    try:
        return request.state.zyerp_auth
    except AttributeError:
        pass

    token = request.cookies.get(COOKIE_NAME)
    if not token:
        state = (False, None)
    else:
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
            state = (True, None)
        else:
            state = (True, {
                "id": row["id"],
                "username": row["username"],
                "display_name": row["display_name"],
                "role": row["role"],
            })
    request.state.zyerp_auth = state
    return state


def _request_role(request: Request):
    _has_token, user = _auth_state(request)
    if user is None:
        return None
    return user["role"]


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


def get_current_user(request: Request):
    has_token, user = _auth_state(request)
    if not has_token:
        raise HTTPException(status_code=401, detail="请先登录")
    if user is None:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    return dict(user)


def require_roles(user, roles):
    if user["role"] not in roles:
        raise HTTPException(status_code=403, detail="当前角色没有此操作权限")
