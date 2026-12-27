# -*- coding: utf-8 -*-
"""权限矩阵基线测试（波次 0，代理 B）。

在未拆分的基线上固化服务端权限行为：
- 匿名访问全部 /api/* 路由（从 out/refactor/baseline/openapi.json 枚举）；
- 管理员 / 生产员 / 出库员 × 业务域代表性接口；
- 手机 UA 页面重定向、允许的录入 API、禁止的查看/导出/管理 API；
- 低权限越权与路径/方法绕过检查。

默认运行：读取 tests/audit/fixtures/ 下基线并断言；任何差异以非零退出码失败。
刷新基准：python tests/audit/test_permission_matrix.py --refresh
所有服务请求通过 harness.RunningApp 临时副本 + 临时空库完成。
"""
import json
import re
import sys
from pathlib import Path

from harness import RunningApp

ROOT = Path(__file__).resolve().parents[2]
BASE_OPENAPI = ROOT / "out" / "refactor" / "baseline" / "openapi.json"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
ANON_FIXTURE = FIXTURE_DIR / "permission_anonymous.json"
ROLE_FIXTURE = FIXTURE_DIR / "permission_role_matrix.json"

PROD_USER = "prod_audit"
OUT_USER = "out_audit"
TEST_PASSWORD = "audit-pass-123"
PROD_DISPLAY = "生产审计"
OUT_DISPLAY = "出库审计"

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
)

HTTP_METHODS = ("get", "post", "put", "delete", "patch")


def load_api_operations():
    data = json.loads(BASE_OPENAPI.read_text(encoding="utf-8"))
    ops = []
    for path, item in data.get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in HTTP_METHODS:
            if method in item:
                concrete = re.sub(r"\{[^}]+\}", "1", path)
                ops.append((path, concrete, method.upper()))
    ops.sort(key=lambda x: (x[0], x[2]))
    return ops


def format_path(template, ctx):
    return re.sub(r"\{(\w+)\}", lambda m: str(ctx[m.group(1)]), template)


def call(client, method, path, body=None):
    if method == "GET":
        return client.request("GET", path)
    if method == "DELETE":
        return client.request("DELETE", path)
    data = body if body is not None else {}
    return client.request(method, path, data=data)


def body_value(body, ctx):
    return body(ctx) if callable(body) else body


def collect_anonymous(app, results):
    ops = load_api_operations()
    client = app.client()
    actual = {}
    for path_tpl, concrete, method in ops:
        body = None if method == "GET" else {}
        status, _, _ = call(client, method, concrete, body)
        actual["%s %s" % (method, concrete)] = status

    pub = app.client()
    public = {}
    public["health"] = pub.get("/api/health")[0]
    public["logout_anonymous"] = pub.post("/api/logout", {})[0]
    public["login_empty"] = pub.post("/api/login", {})[0]
    public["login_wrong"] = pub.post(
        "/api/login", {"username": "no_such_user_audit", "password": "wrong-pass"}
    )[0]
    results["anonymous"] = {"ops": actual, "public": public}


def execute_setup(app, results):
    ctx = {"clients": {}}
    setup = {}

    admin = app.admin_client()
    ctx["clients"]["admin"] = admin
    ctx["clients"]["anonymous"] = app.client()

    def rec(key, status):
        setup[key] = status
        return status

    st, _, _ = admin.post(
        "/api/users",
        {
            "username": PROD_USER,
            "display_name": PROD_DISPLAY,
            "password": TEST_PASSWORD,
            "role": "生产员",
        },
    )
    rec("create_prod_user", st)
    st, _, _ = admin.post(
        "/api/users",
        {
            "username": OUT_USER,
            "display_name": OUT_DISPLAY,
            "password": TEST_PASSWORD,
            "role": "出库员",
        },
    )
    rec("create_out_user", st)

    prod = app.client()
    st, _, body = prod.login(PROD_USER, TEST_PASSWORD)
    rec("login_prod", st)
    if st != 200:
        raise RuntimeError("prod login failed: %s %s" % (st, body))
    ctx["clients"]["prod"] = prod

    out = app.client()
    st, _, body = out.login(OUT_USER, TEST_PASSWORD)
    rec("login_out", st)
    if st != 200:
        raise RuntimeError("out login failed: %s %s" % (st, body))
    ctx["clients"]["out"] = out

    st, _, users = admin.get("/api/users")
    rec("list_users_setup", st)
    user_ids = {}
    if isinstance(users, list):
        for u in users:
            if isinstance(u, dict) and "username" in u:
                user_ids[u["username"]] = u["id"]
    if PROD_USER not in user_ids or OUT_USER not in user_ids:
        raise RuntimeError("setup users not found: %s" % users)
    ctx["prod_user_id"] = user_ids[PROD_USER]
    ctx["out_user_id"] = user_ids[OUT_USER]
    ctx["admin_user_id"] = user_ids.get("admin")

    st, _, varieties = admin.get("/api/raw-varieties")
    rec("list_varieties_setup", st)
    if not isinstance(varieties, list) or not varieties:
        raise RuntimeError("setup varieties missing: %s" % varieties)
    vid = varieties[0]["id"]
    ctx["variety_id"] = vid
    # 作废入库单使用独立品种/批次，避免受原粮批次已有生产领用的业务约束影响
    vid2 = varieties[1]["id"] if len(varieties) > 1 else vid
    ctx["void_variety_id"] = vid2

    product_name = "审计测试米"
    st, _, _ = admin.post(
        "/api/products",
        {
            "name": product_name,
            "spec_kg": 25,
            "standard": "GB/T1354-2018",
            "eagle_mark": False,
            "quality_grade": "优质一等",
        },
    )
    rec("create_product", st)
    st, _, products = admin.get("/api/products")
    rec("list_products_setup", st)
    pid = None
    if isinstance(products, list):
        for p in products:
            if isinstance(p, dict) and p.get("name") == product_name:
                pid = p["id"]
                break
    if pid is None:
        raise RuntimeError("setup product not found: %s" % products)
    ctx["product_id"] = pid

    def make_inbound(tare, farmer, key):
        st, _, body = admin.post(
            "/api/raw/inbound",
            {
                "variety_id": vid,
                "farmer_name": farmer,
                "gross_weight": 30,
                "tare_weight": tare,
                "unit_price": 2.5,
            },
        )
        rec(key, st)
        if st != 200:
            raise RuntimeError("setup inbound failed: %s %s" % (st, body))
        return body

    t1 = make_inbound(1.0, "审计农户甲", "inbound_ticket1")
    t2 = make_inbound(1.5, "审计农户乙", "inbound_ticket2")
    t3 = make_inbound(2.0, "审计农户丙", "inbound_ticket3")
    ctx["ticket1_id"] = t1["ticket_id"]
    ctx["ticket2_id"] = t2["ticket_id"]
    ctx["ticket3_id"] = t3["ticket_id"]
    ctx["raw_lot_id"] = t1["raw_lot_id"]

    def make_production(client, finished_tons, input_qty, auto_report, key):
        payload = {
            "product_id": pid,
            "finished_tons": finished_tons,
            "usages": [
                {
                    "raw_variety_id": vid,
                    "raw_lot_id": ctx["raw_lot_id"],
                    "input_qty": input_qty,
                }
            ],
        }
        if auto_report:
            payload["auto_inspection_report"] = True
        st, _, body = client.post("/api/production", payload)
        rec(key, st)
        if st != 200:
            raise RuntimeError("setup production failed: %s %s" % (st, body))
        return body

    p1 = make_production(admin, 2.0, 5.0, True, "production_admin_auto_report")
    ctx["production1_id"] = p1["production_id"]
    ctx["lot1_id"] = p1["finished_lot_id"]
    ctx["report1_id"] = p1.get("inspection_report_id")

    p2 = make_production(prod, 1.0, 5.0, False, "production_prod_1")
    ctx["production2_id"] = p2["production_id"]
    ctx["lot2_id"] = p2["finished_lot_id"]

    p3 = make_production(prod, 0.5, 3.0, False, "production_prod_2")
    ctx["production3_id"] = p3["production_id"]
    ctx["lot3_id"] = p3["finished_lot_id"]

    def make_order(customer, region, key):
        st, _, body = out.post(
            "/api/orders",
            {
                "sales_region": region,
                "customer_name": customer,
                "items": [
                    {
                        "finished_lot_id": ctx["lot1_id"],
                        "bags": 10,
                        "unit_price": 5.0,
                    }
                ],
            },
        )
        rec(key, st)
        if st != 200:
            raise RuntimeError("setup order failed: %s %s" % (st, body))
        return body

    oa = make_order("审计客户A", "审计地区A", "order_a")
    ob = make_order("审计客户B", "审计地区B", "order_b")
    ctx["orderA_id"] = oa["id"]
    ctx["orderB_id"] = ob["id"]

    results["setup"] = setup
    return ctx


def build_role_cases():
    missing = "missing_audit_backup.db"
    cases = []

    def add(case_id, domain, method, path, order=None, body=None, captures=None, after=None):
        cases.append(
            {
                "id": case_id,
                "domain": domain,
                "method": method,
                "path": path,
                "order": order or ["anonymous", "admin", "prod", "out"],
                "body": body,
                "captures": captures or {},
                "after": after,
            }
        )

    # 用户管理
    add("users.list", "用户管理", "GET", "/api/users",
        order=["anonymous", "prod", "out", "admin"])
    add("users.create", "用户管理", "POST", "/api/users",
        order=["anonymous", "prod", "out", "admin"],
        body={
            "username": "matrix_extra",
            "display_name": "矩阵用户",
            "password": TEST_PASSWORD,
            "role": "生产员",
        })
    add("users.update", "用户管理", "PUT", "/api/users/{prod_user_id}",
        order=["anonymous", "prod", "out", "admin"],
        body={"display_name": PROD_DISPLAY})

    # 系统设置 / 备份恢复 / 清空 / 日志 / 看板 / 库存
    add("settings.get", "系统设置", "GET", "/api/settings",
        order=["anonymous", "prod", "out", "admin"])
    add("settings.put", "系统设置", "PUT", "/api/settings",
        order=["anonymous", "prod", "out", "admin"],
        body={"company_name": "五常市志盈米业有限公司"})
    add("settings.admin_post", "系统设置", "POST", "/api/admin/settings",
        order=["anonymous", "prod", "out", "admin"],
        body={"company_name": "五常市志盈米业有限公司"})
    add("backups.list", "备份恢复", "GET", "/api/admin/backups",
        order=["anonymous", "prod", "out", "admin"])
    add("backups.create", "备份恢复", "POST", "/api/admin/backup",
        order=["anonymous", "prod", "out", "admin"])
    add("backups.restore", "备份恢复", "POST", "/api/admin/restore",
        order=["anonymous", "prod", "out", "admin"],
        body={"file": missing})
    add("clear_data.confirm_false", "清空业务数据", "POST", "/api/admin/clear-data",
        order=["anonymous", "prod", "out", "admin"],
        body={"confirm": False})
    add("logs.list", "日志", "GET", "/api/logs",
        order=["anonymous", "prod", "out", "admin"])
    add("report_margins.get", "系统设置", "GET", "/api/report-margins",
        order=["anonymous", "prod", "out", "admin"])
    add("dashboard.get", "看板", "GET", "/api/dashboard",
        order=["anonymous", "prod", "out", "admin"])
    add("stock_ledger.list", "库存", "GET", "/api/stock-ledger",
        order=["anonymous", "prod", "out", "admin"])

    # 原粮入库 / 作废 / 报废 / 回退 / 批次
    add("raw.inbound.list", "原粮", "GET", "/api/raw/inbound",
        order=["anonymous", "prod", "out", "admin"])
    add("raw.inbound.create", "原粮", "POST", "/api/raw/inbound",
        order=["anonymous", "prod", "out", "admin"],
        body=lambda ctx: {
            "variety_id": ctx["void_variety_id"],
            "farmer_name": "矩阵农户甲",
            "gross_weight": 30,
            "tare_weight": 3.0,
            "unit_price": 2.5,
        },
        captures={"admin": ("matrix_ticket_id", "ticket_id")})
    add("raw.inbound.void", "原粮", "POST", "/api/raw/inbound/{matrix_ticket_id}/void",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计作废"})
    add("raw.inbound.used_tares", "原粮", "GET", "/api/raw/inbound/used-tares",
        order=["anonymous", "prod", "out", "admin"])
    add("raw.lots.list", "原粮", "GET", "/api/raw/lots",
        order=["anonymous", "admin", "prod", "out"])
    add("raw.scraps.create", "原粮", "POST", "/api/raw/scraps",
        order=["anonymous", "prod", "out", "admin"],
        body=lambda ctx: {
            "raw_lot_id": ctx["raw_lot_id"],
            "qty": 1.0,
            "reason": "审计报废",
        },
        captures={"admin": ("scrap_id", "scrap_id")})
    add("raw.scraps.revert", "原粮", "POST", "/api/raw/scraps/{scrap_id}/revert",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计回退"})
    add("raw.scraps.list", "原粮", "GET", "/api/raw/scraps",
        order=["anonymous", "prod", "out", "admin"])
    add("raw_grain_inspections.list", "原粮", "GET", "/api/raw-grain-inspections",
        order=["anonymous", "prod", "out", "admin"])
    add("raw.varieties.list", "基础资料", "GET", "/api/raw-varieties",
        order=["anonymous", "admin", "prod", "out"])
    add("standards.list", "基础资料", "GET", "/api/standards",
        order=["anonymous", "admin", "prod", "out"])
    add("products.list", "基础资料", "GET", "/api/products",
        order=["anonymous", "admin", "prod", "out"])

    # 生产记录 / 作废 / 报废 / 成品批次
    add("production.list", "生产", "GET", "/api/production",
        order=["anonymous", "admin", "prod", "out"])
    add("production.create", "生产", "POST", "/api/production",
        order=["anonymous", "out", "admin", "prod"],
        body=lambda ctx: {
            "product_id": ctx["product_id"],
            "finished_tons": 0.5,
            "usages": [
                {
                    "raw_variety_id": ctx["variety_id"],
                    "raw_lot_id": ctx["raw_lot_id"],
                    "input_qty": 0.5,
                }
            ],
        },
        captures={
            "admin": ("matrix_prod_admin_id", "production_id"),
            "prod": ("matrix_prod_prod_id", "production_id"),
        })
    add("production.void", "生产", "POST", "/api/production/{matrix_prod_admin_id}/void",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计作废"})
    add("production.scrap", "生产", "POST", "/api/production/{matrix_prod_prod_id}/scrap",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计报废"})
    add("finished_lots.list", "生产", "GET", "/api/finished-lots",
        order=["anonymous", "admin", "prod", "out"])

    # 出库单创建 / 作废 / 查询 / 导出 / 销售
    add("order.list", "出库", "GET", "/api/orders",
        order=["anonymous", "admin", "out", "prod"])
    add("order.create", "出库", "POST", "/api/orders",
        order=["anonymous", "prod", "admin", "out"],
        body=lambda ctx: {
            "sales_region": "矩阵地区",
            "customer_name": "矩阵客户",
            "items": [
                {
                    "finished_lot_id": ctx["lot1_id"],
                    "bags": 10,
                    "unit_price": 5.0,
                }
            ],
        })
    add("order.get", "出库", "GET", "/api/orders/{orderA_id}",
        order=["anonymous", "admin", "out", "prod"])
    add("order.export", "出库", "GET", "/api/orders/{orderA_id}/export",
        order=["anonymous", "admin", "out", "prod"])
    add("order.void", "出库", "POST", "/api/orders/{orderB_id}/void",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计作废"})
    add("sales.list", "销售", "GET", "/api/sales",
        order=["anonymous", "admin", "out", "prod"])

    # 报废申请提交 / 我的 / 详情 / 审批 / 驳回
    add("scrap_request.list", "报废申请", "GET", "/api/scrap-requests",
        order=["anonymous", "admin", "prod", "out"])
    add("scrap_request.mine", "报废申请", "GET", "/api/scrap-requests/mine",
        order=["anonymous", "admin", "prod", "out"])
    add("scrap_request.create_production_reject", "报废申请", "POST", "/api/scrap-requests",
        order=["anonymous", "admin", "out", "prod"],
        body=lambda ctx: {
            "request_type": "production",
            "action": "scrap",
            "target_id": ctx["production2_id"],
            "reason": "审计申请驳回",
        },
        captures={"prod": ("scrap_req_reject_id", "id")})
    add("scrap_request.get", "报废申请", "GET", "/api/scrap-requests/{scrap_req_reject_id}",
        order=["anonymous", "admin", "prod", "out"])
    add("scrap_request.reject", "报废申请", "POST", "/api/scrap-requests/{scrap_req_reject_id}/reject",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计驳回"})
    add("scrap_request.create_production_approve", "报废申请", "POST", "/api/scrap-requests",
        order=["anonymous", "admin", "out", "prod"],
        body=lambda ctx: {
            "request_type": "production",
            "action": "scrap",
            "target_id": ctx["production3_id"],
            "reason": "审计申请批准",
        },
        captures={"prod": ("scrap_req_approve_id", "id")})
    add("scrap_request.approve", "报废申请", "POST", "/api/scrap-requests/{scrap_req_approve_id}/approve",
        order=["anonymous", "prod", "out", "admin"])
    add("scrap_request.create_order", "报废申请", "POST", "/api/scrap-requests",
        order=["anonymous", "admin", "prod", "out"],
        body=lambda ctx: {
            "request_type": "order",
            "action": "scrap",
            "target_id": ctx["orderA_id"],
            "reason": "审计出库申请",
        },
        captures={"out": ("scrap_req_order_id", "id")})
    add("scrap_request.reject_order", "报废申请", "POST", "/api/scrap-requests/{scrap_req_order_id}/reject",
        order=["anonymous", "prod", "out", "admin"],
        body={"reason": "审计驳回出库申请"})

    # 检验报告 / 追溯
    add("trace.search", "追溯", "GET", "/api/trace",
        order=["anonymous", "prod", "out", "admin"])
    add("inspection.list", "检验报告", "GET", "/api/inspection-reports",
        order=["anonymous", "prod", "out", "admin"])
    add("inspection.get", "检验报告", "GET", "/api/inspection-reports/{report1_id}",
        order=["anonymous", "prod", "out", "admin"])

    # 导出
    add("export.production", "导出", "GET", "/api/export/production",
        order=["anonymous", "admin", "prod", "out"])
    add("export.combined", "导出", "POST", "/api/export/combined",
        order=["anonymous", "prod", "admin", "out"],
        body=lambda ctx: {"order_ids": [ctx["orderA_id"]]})
    add("export.sales", "导出", "GET", "/api/export/sales",
        order=["anonymous", "admin", "out", "prod"])
    add("export.workbook", "导出", "GET", "/api/export/workbook",
        order=["anonymous", "admin", "out", "prod"])
    add("export.full_data", "导出", "GET", "/api/export/full-data",
        order=["anonymous", "prod", "out", "admin"])
    add("export.inbound", "导出", "GET", "/api/export/inbound",
        order=["anonymous", "prod", "out", "admin"])
    add("export.inspection", "导出", "GET", "/api/export/inspection",
        order=["anonymous", "prod", "out", "admin"])
    add("export.inspection_reports", "导出", "GET", "/api/export/inspection-reports",
        order=["anonymous", "prod", "out", "admin"])
    add("export.retention_ledger", "导出", "GET", "/api/export/retention-ledger",
        order=["anonymous", "prod", "out", "admin"])
    add("export.raw_ledger", "导出", "GET", "/api/export/raw-ledger",
        order=["anonymous", "prod", "out", "admin"])
    add("export.regulatory", "导出", "GET", "/api/export/regulatory",
        order=["anonymous", "prod", "out", "admin"])

    return cases


def execute_role_cases(ctx, cases):
    results = []
    for case in cases:
        statuses = {}
        batch = {}
        for role in case["order"]:
            client = ctx["clients"][role]
            path = format_path(case["path"], ctx)
            body = body_value(case["body"], ctx)
            st, _, data = call(client, case["method"], path, body)
            statuses[role] = st
            batch[role] = data
            if role in case["captures"] and st == 200 and isinstance(data, dict):
                key, field = case["captures"][role]
                value = data.get(field)
                if value is None:
                    raise RuntimeError(
                        "case %s role %s capture %s missing: %s"
                        % (case["id"], role, field, data)
                    )
                ctx[key] = value
        if case.get("after"):
            case["after"](ctx, batch)
        results.append(
            {
                "id": case["id"],
                "domain": case["domain"],
                "method": case["method"],
                "path": case["path"],
                "expect": statuses,
            }
        )
    return results


def execute_bypass_cases(ctx):
    cases = [
        ("prod_users_query", "prod", "GET", "/api/users?limit=1", None),
        ("prod_users_trailing_slash", "prod", "GET", "/api/users/", None),
        ("out_users_query", "out", "GET", "/api/users?limit=1", None),
        ("prod_admin_backup", "prod", "POST", "/api/admin/backup", {}),
        ("out_admin_settings", "out", "POST", "/api/admin/settings", {"company_name": "x"}),
        ("prod_void_production", "prod", "POST", "/api/production/999999/void", {"reason": "x"}),
        ("out_void_order", "out", "POST", "/api/orders/999999/void", {"reason": "x"}),
        ("prod_delete_production", "prod", "DELETE", "/api/production", None),
        ("out_delete_orders", "out", "DELETE", "/api/orders", None),
        ("prod_orders_create", "prod", "POST", "/api/orders",
         {
             "sales_region": "越权地区",
             "customer_name": "越权客户",
             "items": [{"finished_lot_id": 1, "bags": 1, "unit_price": 1}],
         }),
        ("out_raw_inbound_create", "out", "POST", "/api/raw/inbound", {}),
        ("prod_raw_inbound_create", "prod", "POST", "/api/raw/inbound", {}),
        ("prod_scrap_wrong_type", "prod", "POST", "/api/scrap-requests",
         lambda c: {
             "request_type": "order",
             "action": "scrap",
             "target_id": c["orderA_id"],
             "reason": "越权类型",
         }),
        ("out_scrap_wrong_type", "out", "POST", "/api/scrap-requests",
         lambda c: {
             "request_type": "production",
             "action": "scrap",
             "target_id": c["production2_id"],
             "reason": "越权类型",
         }),
        ("admin_scrap_wrong_type", "admin", "POST", "/api/scrap-requests",
         lambda c: {
             "request_type": "production",
             "action": "scrap",
             "target_id": c["production2_id"],
             "reason": "越权类型",
         }),
        ("prod_export_sales", "prod", "GET", "/api/export/sales", None),
        ("out_export_production", "out", "GET", "/api/export/production", None),
        ("out_settings_put", "out", "PUT", "/api/settings", {"company_name": "x"}),
        ("prod_settings_put", "prod", "PUT", "/api/settings", {"company_name": "x"}),
        ("prod_dashboard", "prod", "GET", "/api/dashboard", None),
        ("out_logs", "out", "GET", "/api/logs", None),
    ]
    results = []
    for case_id, role, method, path, body in cases:
        client = ctx["clients"][role]
        payload = body_value(body, ctx)
        st, _, _ = call(client, method, path, payload)
        results.append(
            {
                "id": case_id,
                "role": role,
                "method": method,
                "path": path,
                "expect": st,
            }
        )
    return results


def build_mobile_cases():
    cases = []

    def add(case_id, role, method, path, body=None):
        cases.append(
            {
                "id": case_id,
                "role": role,
                "method": method,
                "path": path,
                "body": body,
            }
        )

    # 匿名手机 UA
    add("anon_root", "anonymous", "GET", "/")
    add("anon_entry", "anonymous", "GET", "/entry")
    add("anon_dashboard", "anonymous", "GET", "/dashboard")
    add("anon_login_page", "anonymous", "GET", "/login")
    add("anon_account_page", "anonymous", "GET", "/account")
    add("anon_print", "anonymous", "GET", "/print/1")
    add("anon_api_health", "anonymous", "GET", "/api/health")
    add("anon_api_me", "anonymous", "GET", "/api/me")
    add("anon_api_settings", "anonymous", "GET", "/api/settings")
    add("anon_api_users", "anonymous", "GET", "/api/users")
    add("anon_api_dashboard", "anonymous", "GET", "/api/dashboard")
    add("anon_api_raw_lots", "anonymous", "GET", "/api/raw/lots")
    add("anon_api_used_tares", "anonymous", "GET", "/api/raw/inbound/used-tares")
    add("anon_api_finished_lots", "anonymous", "GET", "/api/finished-lots")

    # 管理员手机 UA
    add("admin_root", "admin", "GET", "/")
    add("admin_entry", "admin", "GET", "/entry")
    add("admin_dashboard_page", "admin", "GET", "/dashboard")
    add("admin_admin_page", "admin", "GET", "/admin")
    add("admin_inbound_page", "admin", "GET", "/inbound")
    add("admin_production_page", "admin", "GET", "/production")
    add("admin_account_page", "admin", "GET", "/account")
    add("admin_print", "admin", "GET", "/print/1")
    add("admin_login_page", "admin", "GET", "/login")
    add("admin_api_me", "admin", "GET", "/api/me")
    add("admin_api_settings", "admin", "GET", "/api/settings")
    add("admin_api_standards", "admin", "GET", "/api/standards")
    add("admin_api_raw_varieties", "admin", "GET", "/api/raw-varieties")
    add("admin_api_products", "admin", "GET", "/api/products")
    add("admin_api_raw_lots", "admin", "GET", "/api/raw/lots")
    add("admin_api_finished_lots", "admin", "GET", "/api/finished-lots")
    add("admin_api_used_tares", "admin", "GET", "/api/raw/inbound/used-tares")
    add("admin_api_raw_inbound_create", "admin", "POST", "/api/raw/inbound",
        lambda ctx: {
            "variety_id": ctx["variety_id"],
            "farmer_name": "手机管理员农户",
            "gross_weight": 30,
            "tare_weight": 6.0,
            "unit_price": 2.5,
        })
    add("admin_api_raw_inbound_list", "admin", "GET", "/api/raw/inbound")
    add("admin_api_users", "admin", "GET", "/api/users")
    add("admin_api_dashboard", "admin", "GET", "/api/dashboard")
    add("admin_api_export_sales", "admin", "GET", "/api/export/sales")
    add("admin_api_logs", "admin", "GET", "/api/logs")
    add("admin_api_orders", "admin", "GET", "/api/orders")
    add("admin_api_production_list", "admin", "GET", "/api/production")
    add("admin_api_scrap_requests", "admin", "GET", "/api/scrap-requests")

    # 生产员手机 UA
    add("prod_root", "prod", "GET", "/")
    add("prod_entry", "prod", "GET", "/entry")
    add("prod_production_page", "prod", "GET", "/production")
    add("prod_dashboard_page", "prod", "GET", "/dashboard")
    add("prod_inbound_page", "prod", "GET", "/inbound")
    add("prod_account_page", "prod", "GET", "/account")
    add("prod_api_me", "prod", "GET", "/api/me")
    add("prod_api_settings", "prod", "GET", "/api/settings")
    add("prod_api_raw_lots", "prod", "GET", "/api/raw/lots")
    add("prod_api_products", "prod", "GET", "/api/products")
    add("prod_api_finished_lots", "prod", "GET", "/api/finished-lots")
    add("prod_api_production_create", "prod", "POST", "/api/production",
        lambda ctx: {
            "product_id": ctx["product_id"],
            "finished_tons": 0.3,
            "usages": [
                {
                    "raw_variety_id": ctx["variety_id"],
                    "raw_lot_id": ctx["raw_lot_id"],
                    "input_qty": 0.3,
                }
            ],
        })
    add("prod_api_production_list", "prod", "GET", "/api/production")
    add("prod_api_orders", "prod", "GET", "/api/orders")
    add("prod_api_dashboard", "prod", "GET", "/api/dashboard")
    add("prod_api_export_production", "prod", "GET", "/api/export/production")
    add("prod_api_scrap_requests_mine", "prod", "GET", "/api/scrap-requests/mine")
    add("prod_api_users", "prod", "GET", "/api/users")
    add("prod_api_used_tares", "prod", "GET", "/api/raw/inbound/used-tares")

    # 出库员手机 UA
    add("out_root", "out", "GET", "/")
    add("out_entry", "out", "GET", "/entry")
    add("out_outbound_page", "out", "GET", "/outbound")
    add("out_dashboard_page", "out", "GET", "/dashboard")
    add("out_production_page", "out", "GET", "/production")
    add("out_account_page", "out", "GET", "/account")
    add("out_api_me", "out", "GET", "/api/me")
    add("out_api_settings", "out", "GET", "/api/settings")
    add("out_api_finished_lots", "out", "GET", "/api/finished-lots")
    add("out_api_order_create", "out", "POST", "/api/orders",
        lambda ctx: {
            "sales_region": "手机地区",
            "customer_name": "手机客户",
            "items": [
                {
                    "finished_lot_id": ctx["lot1_id"],
                    "bags": 10,
                    "unit_price": 5.0,
                }
            ],
        })
    add("out_api_orders_list", "out", "GET", "/api/orders")
    add("out_api_order_export", "out", "GET", "/api/orders/{orderA_id}/export")
    add("out_api_raw_lots", "out", "GET", "/api/raw/lots")
    add("out_api_sales", "out", "GET", "/api/sales")
    add("out_api_users", "out", "GET", "/api/users")
    add("out_api_dashboard", "out", "GET", "/api/dashboard")
    add("out_api_used_tares", "out", "GET", "/api/raw/inbound/used-tares")
    add("out_api_production", "out", "GET", "/api/production")
    add("out_api_export_combined", "out", "POST", "/api/export/combined",
        lambda ctx: {"order_ids": [ctx["orderA_id"]]})

    return cases


def execute_mobile(app, ctx, cases):
    clients = {
        "anonymous": app.client(user_agent=MOBILE_UA, follow_redirects=False),
        "admin": app.client(user_agent=MOBILE_UA, follow_redirects=False),
        "prod": app.client(user_agent=MOBILE_UA, follow_redirects=False),
        "out": app.client(user_agent=MOBILE_UA, follow_redirects=False),
    }
    st, _, body = clients["admin"].login()
    if st != 200:
        raise RuntimeError("mobile admin login failed: %s %s" % (st, body))
    st, _, body = clients["prod"].login(PROD_USER, TEST_PASSWORD)
    if st != 200:
        raise RuntimeError("mobile prod login failed: %s %s" % (st, body))
    st, _, body = clients["out"].login(OUT_USER, TEST_PASSWORD)
    if st != 200:
        raise RuntimeError("mobile out login failed: %s %s" % (st, body))

    results = []
    for case in cases:
        client = clients[case["role"]]
        path = format_path(case["path"], ctx)
        payload = body_value(case.get("body"), ctx)
        st, headers, _ = call(client, case["method"], path, payload)
        results.append(
            {
                "id": case["id"],
                "role": case["role"],
                "method": case["method"],
                "path": case["path"],
                "expect_status": st,
                "expect_location": headers.get("location", ""),
            }
        )
    return results


def collect_all(app):
    ctx = {}
    results = {}
    collect_anonymous(app, results)
    ctx = execute_setup(app, results)
    role_cases = build_role_cases()
    results["cases"] = execute_role_cases(ctx, role_cases)
    results["bypass"] = execute_bypass_cases(ctx)
    mobile_cases = build_mobile_cases()
    results["mobile"] = execute_mobile(app, ctx, mobile_cases)
    return results


def write_fixture(path, payload):
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def compare_maps(section, expected, actual, failures):
    expected_keys = set(expected.keys())
    actual_keys = set(actual.keys())
    for key in sorted(expected_keys - actual_keys):
        failures.append("%s: 缺少基线项 %s" % (section, key))
    for key in sorted(actual_keys - expected_keys):
        failures.append("%s: 出现基线外新项 %s" % (section, key))
    for key in sorted(expected_keys & actual_keys):
        if expected[key] != actual[key]:
            failures.append(
                "%s %s: 期望=%s 实际=%s" % (section, key, expected[key], actual[key])
            )


def compare_lists(section, expected, actual, failures):
    exp_map = {item["id"]: item for item in expected}
    act_map = {item["id"]: item for item in actual}
    for case_id in sorted(set(exp_map.keys()) - set(act_map.keys())):
        failures.append("%s: 缺少基线用例 %s" % (section, case_id))
    for case_id in sorted(set(act_map.keys()) - set(exp_map.keys())):
        failures.append("%s: 出现基线外用 %s" % (section, case_id))
    for case_id in sorted(set(exp_map.keys()) & set(act_map.keys())):
        exp = exp_map[case_id]
        act = act_map[case_id]
        for key in sorted(exp.keys()):
            if key == "expect_location" and key not in act:
                continue
            if exp.get(key) != act.get(key):
                failures.append(
                    "%s %s.%s: 期望=%r 实际=%r"
                    % (section, case_id, key, exp.get(key), act.get(key))
                )


def verify_anonymous_rule(results, failures):
    ops = results["anonymous"]["ops"]
    public = results["anonymous"]["public"]
    if public.get("health") != 200:
        failures.append("公开白名单 /api/health 期望 200 实际=%s" % public.get("health"))
    if public.get("logout_anonymous") != 200:
        failures.append("公开白名单 /api/logout 期望 200 实际=%s" % public.get("logout_anonymous"))
    if public.get("login_empty") != 422:
        failures.append("公开白名单 /api/login 空体期望 422 实际=%s" % public.get("login_empty"))
    if public.get("login_wrong") != 400:
        failures.append("公开白名单 /api/login 错误密码期望 400 实际=%s" % public.get("login_wrong"))
    whitelist = {
        "GET /api/health": 200,
        "POST /api/logout": 200,
        "POST /api/login": 422,
    }
    for key, status in sorted(ops.items()):
        expected = whitelist.get(key, 401)
        if status != expected:
            failures.append(
                "匿名路由 %s: 期望=%s 实际=%s" % (key, expected, status)
            )


def main(argv):
    refresh = "--refresh" in argv
    failures = []
    with RunningApp() as app:
        results = collect_all(app)

    verify_anonymous_rule(results, failures)

    if refresh:
        write_fixture(ANON_FIXTURE, results["anonymous"])
        role_payload = {
            "roles": {
                "anonymous": "未登录",
                "admin": "admin",
                "prod": PROD_USER,
                "out": OUT_USER,
            },
            "setup": results["setup"],
            "cases": results["cases"],
            "bypass": results["bypass"],
            "mobile": results["mobile"],
        }
        write_fixture(ROLE_FIXTURE, role_payload)
        print("已刷新基线文件：")
        print("  %s" % ANON_FIXTURE)
        print("  %s" % ROLE_FIXTURE)
        if failures:
            print("刷新时规则检查发现差异（%d）：" % len(failures))
            for line in failures:
                print("  - %s" % line)
            return 1
        print("匿名单路由: %d" % len(results["anonymous"]["ops"]))
        print("角色用例: %d" % len(results["cases"]))
        print("绕过用例: %d" % len(results["bypass"]))
        print("手机用例: %d" % len(results["mobile"]))
        return 0

    if not ANON_FIXTURE.exists() or not ROLE_FIXTURE.exists():
        print("缺少基线文件，请先运行：python tests/audit/test_permission_matrix.py --refresh")
        return 1

    anon_expected = json.loads(ANON_FIXTURE.read_text(encoding="utf-8"))
    role_expected = json.loads(ROLE_FIXTURE.read_text(encoding="utf-8"))

    compare_maps("匿名路由", anon_expected.get("ops", {}), results["anonymous"]["ops"], failures)
    compare_maps("公开白名单", anon_expected.get("public", {}), results["anonymous"]["public"], failures)
    compare_maps("初始化", role_expected.get("setup", {}), results["setup"], failures)
    compare_lists("角色矩阵", role_expected.get("cases", []), results["cases"], failures)
    compare_lists("越权绕过", role_expected.get("bypass", []), results["bypass"], failures)
    compare_lists("手机端", role_expected.get("mobile", []), results["mobile"], failures)

    total = (
        len(results["anonymous"]["ops"])
        + len(results["anonymous"]["public"])
        + len(results["setup"])
        + len(results["cases"])
        + len(results["bypass"])
        + len(results["mobile"])
    )
    print("权限矩阵基线测试汇总：")
    print("  匿名单路由: %d" % len(results["anonymous"]["ops"]))
    print("  公开白名单: %d" % len(results["anonymous"]["public"]))
    print("  初始化项: %d" % len(results["setup"]))
    print("  角色矩阵: %d" % len(results["cases"]))
    print("  越权绕过: %d" % len(results["bypass"]))
    print("  手机端: %d" % len(results["mobile"]))
    print("  检查总数: %d" % total)
    if failures:
        print("失败 %d 项：" % len(failures))
        for line in failures:
            print("  - %s" % line)
        return 1
    print("结果：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
