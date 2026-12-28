# -*- coding: utf-8 -*-
"""入库员角色权限隔离测试。

在临时副本 + 临时空库 + 随机端口上验证：
- 管理员可创建、修改入库员账号；
- 入库员电脑端页面只进入原粮入库（其他业务页重定向 /inbound）；
- 入库员可读原粮入库页所需接口、可录入原粮入库、打印和截图检斤单；
- 入库员不能访问生产、出库、成品库存、用户、日志、导出、看板及作废/报废接口；
- 入库员手机端只进入原粮入库录入页。
运行：
    .\\.venv38\\Scripts\\python.exe tests\\audit\\test_inbound_role.py
"""
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from harness import RunningApp  # noqa: E402

USERNAME = "in_audit"
PASSWORD = "audit-pass-123"
ROLE = "入库员"
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
)

_passed = [0]


def check(cond, label):
    if not cond:
        raise AssertionError("FAILED: " + label)
    _passed[0] += 1
    print("  [OK] " + label)


def check_status(resp, expected, label):
    status, _headers, body = resp
    if status != expected:
        raise AssertionError("FAILED: %s（期望 %d，实际 %d，body=%r）" % (label, expected, status, body))
    _passed[0] += 1
    print("  [OK] %s（%d）" % (label, status))


def check_redirect(resp, location, label):
    status, headers, _body = resp
    check(
        status in (302, 303, 307) and headers.get("location") == location,
        "%s（期望跳转 %s，实际 %d %s）" % (label, location, status, headers.get("location")),
    )


def main():
    with RunningApp() as app:
        admin = app.admin_client()

        st, _, body = admin.post(
            "/api/users",
            {
                "username": USERNAME,
                "display_name": "入库审计",
                "password": PASSWORD,
                "role": ROLE,
            },
        )
        check(st == 200 and body.get("ok"), "管理员新增入库员账号成功")

        st, _, users = admin.get("/api/users")
        check(st == 200 and isinstance(users, list), "管理员读取用户列表成功")
        target = [u for u in users if u.get("username") == USERNAME]
        check(len(target) == 1 and target[0].get("role") == ROLE, "用户列表包含入库员角色")
        user_id = target[0]["id"]

        st, _, body = admin.put("/api/users/%d" % user_id, {"role": ROLE})
        check(st == 200 and body.get("ok"), "管理员修改用户角色为入库员成功")

        user = app.client(follow_redirects=False)
        st, _, body = user.login(USERNAME, PASSWORD)
        check(st == 200 and body.get("user", {}).get("role") == ROLE, "入库员登录成功且角色正确")

        # 电脑端页面访问范围
        check_status(user.get("/inbound"), 200, "入库员可访问原粮入库页面")
        check_status(user.get("/account"), 200, "入库员可访问修改密码页面")
        for path in ("/dashboard", "/production", "/outbound", "/admin", "/inventory", "/records", "/inspection"):
            check_redirect(user.get(path), "/inbound", "入库员访问 %s 重定向到原粮入库" % path)
        check_redirect(user.get("/"), "/inbound", "入库员访问根路径跳转原粮入库")
        check_redirect(user.get("/entry"), "/inbound", "入库员访问 /entry 跳转原粮入库")

        # 原粮入库页面依赖接口
        for path in (
            "/api/me",
            "/api/settings",
            "/api/raw-varieties",
            "/api/raw/lots",
            "/api/raw/inbound",
            "/api/raw/scraps",
            "/api/raw/inbound/used-tares?date=%s" % date.today().isoformat(),
        ):
            check_status(user.get(path), 200, "入库员可读取 %s" % path)

        st, _, varieties = user.get("/api/raw-varieties")
        active = [v for v in varieties if v.get("active", 1)] if isinstance(varieties, list) else []
        check(len(active) >= 1, "入库员可读取启用的原粮品种")
        payload = {
            "inbound_date": date.today().isoformat(),
            "variety_id": active[0]["id"],
            "farmer_name": "入库测试农户",
            "id_card": "230101199001010011",
            "phone": "13800000001",
            "address": "五常市",
            "gross_weight": 30.0,
            "tare_weight": 10.0,
            "unit_price": 5000.0,
            "handler": "入库测试经手人",
            "buyer": "入库测试买受人",
        }
        st, _, created = user.post("/api/raw/inbound", payload)
        check(st == 200 and created.get("ok") and created.get("ticket_id"), "入库员可录入原粮入库检斤单")
        ticket_id = created["ticket_id"]

        check_status(user.get("/print/inbound/%d" % ticket_id), 200, "入库员可打开检斤单网页打印页")
        st, headers, png = user.get("/api/raw/inbound/%d/screenshot" % ticket_id, raw=True)
        check(
            st == 200 and headers.get("content-type", "").startswith("image/png") and png.startswith(b"\x89PNG"),
            "入库员可获取检斤单截图",
        )

        # 入库员不能访问其他业务和管理接口
        forbidden_gets = [
            ("/api/production", "生产记录列表"),
            ("/api/orders", "出库单列表"),
            ("/api/finished-lots", "成品批次列表"),
            ("/api/standards", "执行标准列表"),
            ("/api/products", "产品列表"),
            ("/api/users", "用户列表"),
            ("/api/logs", "操作日志"),
            ("/api/dashboard", "工作台看板"),
            ("/api/export/production", "生产明细导出"),
            ("/api/export/inbound", "入库明细导出"),
        ]
        for path, label in forbidden_gets:
            check_status(user.get(path), 403, "入库员不能访问%s" % label)

        forbidden_posts = [
            ("/api/raw/inbound/%d/void" % ticket_id, {"reason": "越权测试"}, "作废检斤单"),
            ("/api/raw/scraps", {"raw_lot_id": created.get("raw_lot_id"), "qty": 1, "reason": "越权测试"}, "原粮报废"),
            ("/api/raw-varieties", {"name": "越权品种", "yield_rate": 0.5}, "新增原粮品种"),
        ]
        for path, data, label in forbidden_posts:
            check_status(user.post(path, data), 403, "入库员不能%s" % label)
        check_status(user.put("/api/settings", {"company_name": "越权测试"}), 403, "入库员不能修改系统设置")

        # 手机端只进入原粮入库录入页
        mobile = app.client(user_agent=MOBILE_UA, follow_redirects=False)
        st, _, body = mobile.login(USERNAME, PASSWORD)
        check(st == 200 and body.get("user", {}).get("role") == ROLE, "入库员手机端登录成功")
        check_redirect(mobile.get("/entry"), "/inbound", "入库员手机端登录后进入原粮入库")
        check_redirect(mobile.get("/dashboard"), "/inbound", "入库员手机端不能打开看板")
        check_redirect(mobile.get("/print/%d" % ticket_id), "/inbound", "入库员手机端打印页跳回原粮入库")
        check_status(mobile.get("/inbound"), 200, "入库员手机端可打开原粮入库录入页")
        check_status(mobile.get("/api/raw/inbound"), 403, "入库员手机端不能读取完整入库列表")
        check_status(mobile.get("/api/raw/lots"), 200, "入库员手机端可读取原粮批次")
        check_status(mobile.get("/api/raw/inbound/used-tares?date=%s" % date.today().isoformat()), 200, "入库员手机端可读取已用皮重")
        check_status(mobile.get("/api/production"), 403, "入库员手机端不能查看生产记录")
        check_status(mobile.post("/api/production", {}), 403, "入库员手机端不能保存生产记录")

    print("SUMMARY test_inbound_role: %d checks passed" % _passed[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())