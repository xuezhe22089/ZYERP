# -*- coding: utf-8 -*-
"""清空绿色便携版旧测试业务数据，并通过真实 HTTP 接口重新写入一套可测试数据。

只操作 dist/zyerp绿色便携版/data/zyerp.db 及其配套备份目录，
保留账号、产品、原粮品种、执行标准和系统配置。
"""
import datetime
import http.cookiejar
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = r"D:\ALL_project\ZYERP"
PORTABLE = os.path.join(ROOT, "dist", "ZYERP绿色便携版")
DB_PATH = os.path.join(PORTABLE, "data", "zyerp.db")
BACKUP_DIR = os.path.join(PORTABLE, "backups")
PORTABLE_PY = os.path.join(PORTABLE, "python", "python.exe")

BUSINESS_TABLES = [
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
    "operation_logs",
    "sessions",
]


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def backup_and_clear():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(BACKUP_DIR, "zyerp_before_reseed_%s.db" % stamp)
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    conn = sqlite3.connect(DB_PATH)
    try:
        for table in BUSINESS_TABLES:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if exists:
                conn.execute("DELETE FROM %s" % table)
        placeholders = ",".join("?" for _ in BUSINESS_TABLES)
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN (%s)" % placeholders, BUSINESS_TABLES)
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()
    return backup_path


class Client(object):
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method, path, data=None):
        body = None
        headers = {"User-Agent": "ZYERP-Reseed"}
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            resp = self.opener.open(req, timeout=30)
            raw = resp.read()
            status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        text = raw.decode("utf-8", "replace")
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = text
        if status >= 400:
            raise RuntimeError("%s %s -> HTTP %s: %s" % (method, path, status, text[:500]))
        return parsed

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, data=None):
        return self.request("POST", path, data if data is not None else {})


def build_items(template_items, net_content, bad=False):
    values = {
        "净含量": ("%.3f" % net_content).rstrip("0").rstrip("."),
        "感官要求": "符合",
        "加工精度": "精碾",
        "黄粒米": "0.02",
        "不完善粒": "0.4",
        "杂质总量": "0.02",
        "糠粉": "0.010",
        "矿物质": "0",
        "水份": "14.3",
        "碎米总量": "5.4",
        "直链淀粉": "17.2",
        "其他项目": "无",
    }
    out = []
    for item in template_items:
        row = dict(item)
        row["measured_value"] = values.get(row["item_name"], "")
        row["conclusion"] = "合格"
        if bad and row["item_name"] == "黄粒米":
            row["measured_value"] = "0.09"
            row["conclusion"] = "不合格"
        out.append(row)
    return out


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if not os.path.isfile(PORTABLE_PY):
        raise RuntimeError("找不到便携版 Python: %s" % PORTABLE_PY)
    backup_path = backup_and_clear()
    print("已备份旧库:", backup_path)

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = PORTABLE
    log_path = os.path.join(PORTABLE, "data", "reseed_server.log")
    log_fh = open(log_path, "w", encoding="utf-8")
    server = subprocess.Popen(
        [PORTABLE_PY, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=PORTABLE, env=env, stdout=log_fh, stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(base + "/login", timeout=1).read()
                break
            except Exception:
                time.sleep(0.25)
        else:
            log_fh.flush()
            raise RuntimeError("便携版服务未启动: " + open(log_path, encoding="utf-8", errors="replace").read()[-2000:])

        c = Client(base)
        login = c.post("/api/login", {"username": "admin", "password": "admin123"})
        print("登录成功:", login.get("user", {}).get("username"))
        c.post("/api/admin/settings", {
            "company_name": "五常市志盈米业有限公司",
            "default_quality_manager": "许国庆",
            "default_sampling_place": "成品库",
            "inspection_approver": "许国庆",
            "inspection_inspector": "李顺志",
            "inspection_verifier": "许国庆",
            "default_keeper": "李顺志",
            "default_handler": "许国庆",
            "retention_sampler": "李顺志",
            "retention_keeper": "许国庆",
        })

        products = {p["name"]: p for p in c.get("/api/products")}
        varieties = {v["name"]: v for v in c.get("/api/raw-varieties")}
        p10 = products["志盈稻花香2号 10kg"]
        p5 = products["志盈长粒香 5kg"]
        p25 = products["志盈稻花香2号 2.5kg 礼盒"]
        v_dh = varieties["稻花香2号"]
        v_zk = varieties["中科发五水稻"]
        v_x7 = varieties["香7"]
        v_sj = varieties["绥粳18"]

        # 原粮入库：3 个日期、4 个品种、6 个农户
        inbound_rows = [
            ("2026-12-25", v_dh, "王德福", 30.0, 0.16, 5600.0, "许国庆", "李顺志"),
            ("2026-12-25", v_zk, "张建国", 20.0, 0.14, 5000.0, "许国庆", "李顺志"),
            ("2026-12-26", v_dh, "赵成山", 18.5, 0.16, 5680.0, "许国庆", "李顺志"),
            ("2026-12-26", v_x7, "刘长海", 12.0, 0.12, 5320.0, "许国庆", "李顺志"),
            ("2026-12-27", v_sj, "孙立军", 16.0, 0.14, 5200.0, "许国庆", "李顺志"),
            ("2026-12-27", v_zk, "周福生", 14.0, 0.12, 5060.0, "许国庆", "李顺志"),
        ]
        lot_map = {}
        for date, variety, farmer, gross, tare, price, handler, buyer in inbound_rows:
            res = c.post("/api/raw/inbound", {
                "inbound_date": date,
                "variety_id": variety["id"],
                "farmer_name": farmer,
                "gross_weight": gross,
                "tare_weight": tare,
                "unit_price": price,
                "handler": handler,
                "buyer": buyer,
            })
            lot_map[(date, variety["name"])] = res["raw_lot_id"]
            print("入库", date, variety["name"], farmer, "%.2f 吨" % (gross - tare), res["ticket_no"])

        # 5 条正常生产记录：2026-12-27 三条（-1/-2/-3），12-26、12-25 各一条
        prod_specs = [
            {
                "product": p10, "date": "2026-12-27", "tons": 3.0, "remark": "元旦备货一车间",
                "usages": [{"raw_variety_id": v_dh["id"], "raw_lot_id": lot_map[("2026-12-25", "稻花香2号")], "ratio_percent": 100.0}],
            },
            {
                "product": p5, "date": "2026-12-27", "tons": 2.0, "remark": "长粒香双品种配比",
                "usages": [
                    {"raw_variety_id": v_dh["id"], "raw_lot_id": lot_map[("2026-12-26", "稻花香2号")], "ratio_percent": 60.0},
                    {"raw_variety_id": v_zk["id"], "raw_lot_id": lot_map[("2026-12-25", "中科发五水稻")], "ratio_percent": 40.0},
                ],
            },
            {
                "product": p25, "date": "2026-12-27", "tons": 1.5, "remark": "礼盒装待检验",
                "usages": [{"raw_variety_id": v_dh["id"], "ratio_percent": 100.0}],
            },
            {
                "product": p10, "date": "2026-12-26", "tons": 2.5, "remark": "哈尔滨客户订单",
                "usages": [{"raw_variety_id": v_dh["id"], "raw_lot_id": lot_map[("2026-12-25", "稻花香2号")], "ratio_percent": 100.0}],
            },
            {
                "product": p5, "date": "2026-12-25", "tons": 1.5, "remark": "首批长粒香",
                "usages": [{"raw_variety_id": v_zk["id"], "raw_lot_id": lot_map[("2026-12-25", "中科发五水稻")], "ratio_percent": 100.0}],
            },
        ]
        prod_res = []
        for spec in prod_specs:
            pr = spec["product"]
            res = c.post("/api/production", {
                "product_id": pr["id"],
                "production_date": spec["date"],
                "finished_tons": spec["tons"],
                "standard": pr["standard"],
                "eagle_mark": bool(pr.get("eagle_mark")),
                "quality_manager": "许国庆",
                "remark": spec["remark"],
                "usages": spec["usages"],
                "auto_inspection_report": False,
            })
            res["product_name"] = pr["name"]
            res["production_date"] = spec["date"]
            res["spec_kg"] = float(pr["spec_kg"])
            prod_res.append(res)
            print("生产", res["batch_no"], pr["name"], "%.2f 吨" % spec["tons"], "成品批次", res["finished_lot_id"])

        # 出厂检验报告：4 份有效合格、1 份草稿、1 份已作废不合格
        by_batch = {x["batch_no"]: x for x in prod_res}

        def make_report(batch_no, report_no, action, sample_date, issue_date, bad=False):
            batch = by_batch[batch_no]
            tpl = c.get("/api/inspection-reports/template?finished_lot_id=%d" % batch["finished_lot_id"])
            report = tpl["report"]
            items = build_items(tpl["items"], batch["spec_kg"], bad=bad)
            payload = {
                "finished_lot_id": batch["finished_lot_id"],
                "report_no": report_no,
                "inspection_category": report.get("inspection_category") or "出厂检验",
                "sampling_method": report.get("sampling_method") or "随机",
                "sampler": report.get("sampler") or "许国庆",
                "sampling_place": report.get("sampling_place") or "成品库",
                "sampling_date": sample_date,
                "inspector": report.get("inspector") or "李顺志",
                "approver": report.get("approver") or "许国庆",
                "issue_date": issue_date,
                "sampling_base": "",
                "conclusion": "",
                "action": action,
                "items": items,
            }
            return c.post("/api/inspection-reports", payload)

        r_p5 = make_report("2026-12-25-1", "20261225-ZY01", "sign", "2026-12-25", "2026-12-25")
        r_p4 = make_report("2026-12-26-1", "20261226-ZY01", "sign", "2026-12-26", "2026-12-26")
        r_p1 = make_report("2026-12-27-1", "20261227-ZY01", "sign", "2026-12-27", "2026-12-27")
        r_p2_bad = make_report("2026-12-27-2", "20261227-ZY02", "sign", "2026-12-27", "2026-12-27", bad=True)
        c.post("/api/inspection-reports/%d/void" % r_p2_bad["id"], {"reason": "黄粒米复检更正，原报告作废"})
        r_p2 = make_report("2026-12-27-2", "20261227-ZY03", "sign", "2026-12-27", "2026-12-27")
        r_p3_draft = make_report("2026-12-27-3", "20261227-ZY04", "draft", "2026-12-27", "2026-12-27")
        print("检验报告:", r_p1["report_no"], r_p2["report_no"], r_p3_draft["report_no"], r_p4["report_no"], r_p5["report_no"])

        # 出库单：1 张单行（12-27），1 张三行（12-26）
        order2 = c.post("/api/orders", {
            "sales_region": "长春市宽城区",
            "customer_name": "吉丰粮油店",
            "contact": "刘经理",
            "phone": "13845100001",
            "order_date": "2026-12-26",
            "handler": "许国庆",
            "keeper": "李顺志",
            "remark": "老客户补货",
            "items": [
                {"finished_lot_id": by_batch["2026-12-27-2"]["finished_lot_id"], "bags": 80, "unit_price": 3.2, "remark": "5kg 长粒香"},
                {"finished_lot_id": by_batch["2026-12-26-1"]["finished_lot_id"], "bags": 100, "unit_price": 3.5, "remark": "10kg 稻花香"},
                {"finished_lot_id": by_batch["2026-12-25-1"]["finished_lot_id"], "bags": 50, "unit_price": 3.15, "remark": "5kg 长粒香"},
            ],
        })
        order1 = c.post("/api/orders", {
            "sales_region": "哈尔滨道里区",
            "customer_name": "福满仓粮油店",
            "contact": "张经理",
            "phone": "13845100002",
            "order_date": "2026-12-27",
            "handler": "许国庆",
            "keeper": "李顺志",
            "remark": "元旦前送货",
            "items": [
                {"finished_lot_id": by_batch["2026-12-27-1"]["finished_lot_id"], "bags": 120, "unit_price": 3.45, "remark": "10kg 稻花香"},
            ],
        })
        print("出库单:", order1.get("order_no"), order2.get("order_no"))

        # 汇总核对
        lots = c.get("/api/raw/lots")
        print("原粮批次:", len(lots))
        print("生产记录:", len(c.get("/api/production")))
        print("成品批次:", len(c.get("/api/finished-lots")))
        print("检验报告:", len(c.get("/api/inspection-reports")))
        print("出库单:", len(c.get("/api/orders")))
        c.post("/api/logout")
        print("SEED OK")
    finally:
        server.terminate()
        try:
            server.wait(timeout=8)
        except Exception:
            server.kill()
        log_fh.close()
        try:
            os.remove(log_path)
        except Exception:
            pass


if __name__ == "__main__":
    main()