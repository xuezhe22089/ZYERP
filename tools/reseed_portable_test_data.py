# -*- coding: utf-8 -*-
"""全库清空绿色便携版测试数据，并按业务规则随机生成一套可测试数据。

运行前必须先停止 8000 端口的便携版 ERP 服务。
脚本会删除绿色便携版 data/zyerp.db 及 -wal/-shm 文件，重新初始化数据库，
再通过临时端口和真实 HTTP 接口写入随机测试数据。
"""
import datetime
import http.cookiejar
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = r"D:\ALL_project\ZYERP"
PORTABLE = os.path.join(ROOT, "dist", "ZYERP绿色便携版")
DB_PATH = os.path.join(PORTABLE, "data", "zyerp.db")
PORTABLE_PY = os.path.join(PORTABLE, "python", "python.exe")


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def ensure_port_8000_free():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if s.connect_ex(("127.0.0.1", 8000)) == 0:
            raise RuntimeError("8000 端口的便携版 ERP 服务仍在运行，请先停止后再执行全库重建")
    finally:
        s.close()


def wipe_database():
    for suffix in ("", "-wal", "-shm"):
        path = DB_PATH + suffix
        if os.path.exists(path):
            os.remove(path)
    return DB_PATH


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


def pick(rng, rows):
    return rows[rng.randrange(len(rows))]


def random_date_range(today, days=4):
    return [today - datetime.timedelta(days=i) for i in range(days - 1, -1, -1)]


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if not os.path.isfile(PORTABLE_PY):
        raise RuntimeError("找不到便携版 Python: %s" % PORTABLE_PY)
    ensure_port_8000_free()
    rng = random.Random()
    today = datetime.date.today()
    dates = random_date_range(today, 4)

    wiped = wipe_database()
    print("已清空旧数据库文件:", wiped)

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
            raise RuntimeError("便携版临时服务未启动: " + open(log_path, encoding="utf-8", errors="replace").read()[-2000:])

        c = Client(base)
        login = c.post("/api/login", {"username": "admin", "password": "admin123"})
        print("管理员登录成功:", login.get("user", {}).get("username"))

        settings = {
            "company_name": "五常市志盈米业有限公司",
            "default_quality_manager": "许国庆",
            "default_buyer": "李明",
            "default_sampling_place": "成品库",
            "inspection_approver": "许国庆",
            "inspection_inspector": "李顺志",
            "inspection_verifier": "许国庆",
            "default_keeper": "李顺志",
            "default_handler": "许国庆",
            "retention_sampler": "李顺志",
            "retention_keeper": "许国庆",
        }
        c.post("/api/admin/settings", settings)

        for username, display_name, role, password in (
            ("sc", "生产", "生产员", "sc2026"),
            ("ck", "出库", "出库员", "ck2026"),
        ):
            c.post("/api/users", {
                "username": username,
                "display_name": display_name,
                "password": password,
                "role": role,
            })
        print("测试账号: admin/admin123, sc/sc2026, ck/ck2026")

        standards = c.get("/api/standards")
        std_19266 = next((s["name"] for s in standards if "19266" in (s.get("name") or "")), standards[0]["name"])
        std_1354 = next((s["name"] for s in standards if "1354" in (s.get("name") or "")), standards[-1]["name"])

        # 产品资料是执行标准和鹰标的唯一来源：19266 使用鹰标，1354 不使用鹰标。
        catalog_19266 = [
            ("志盈稻花香2号 10kg", 10.0),
            ("志盈稻花香2号 5kg", 5.0),
            ("志盈稻花香2号 2.5kg 礼盒", 2.5),
        ]
        catalog_1354 = [
            ("志盈长粒香 5kg", 5.0),
            ("志盈长粒香 10kg", 10.0),
            ("志盈珍珠米 10kg", 10.0),
        ]
        product_specs = []
        for name, spec_kg in rng.sample(catalog_19266, 2):
            product_specs.append((name, spec_kg, std_19266, True))
        for name, spec_kg in rng.sample(catalog_1354, 2):
            product_specs.append((name, spec_kg, std_1354, False))
        rng.shuffle(product_specs)
        for name, spec_kg, standard, eagle_mark in product_specs:
            c.post("/api/products", {
                "name": name,
                "spec_kg": spec_kg,
                "standard": standard,
                "eagle_mark": eagle_mark,
            })
            print("产品", name, standard, "鹰标" if eagle_mark else "无鹰标")

        products = c.get("/api/products")
        varieties = c.get("/api/raw-varieties")
        farmers = ["王德福", "张建国", "赵成山", "刘长海", "孙立军", "周福生", "李桂兰", "马文才"]
        inbound_count = 0
        for day_index, day in enumerate(dates):
            count = 2 if day_index < len(dates) - 1 else rng.choice([1, 2])
            chosen_vars = rng.sample(varieties, min(count, len(varieties)))
            for variety in chosen_vars:
                gross = round(rng.uniform(12.0, 34.0), 2)
                tare = round(rng.uniform(0.08, 0.24), 2)
                unit_price = float(rng.randrange(4900, 5940, 20))
                res = c.post("/api/raw/inbound", {
                    "inbound_date": day.isoformat(),
                    "variety_id": variety["id"],
                    "farmer_name": pick(rng, farmers),
                    "gross_weight": gross,
                    "tare_weight": tare,
                    "unit_price": unit_price,
                    "handler": "许国庆",
                    "buyer": "李明",
                    "remark": "随机测试入库",
                })
                inbound_count += 1
                print("入库", day.isoformat(), variety["name"], "%.2f 吨" % (gross - tare), res.get("ticket_no"))

        available_raw = c.get("/api/raw/lots?only_available=1")
        explicit_lot = max(available_raw, key=lambda l: float(l.get("qty_remaining") or 0))

        # 5 条生产记录：2 条自动签发报告，1 条草稿，1 条作废重签，1 条待检。
        two_vars = rng.sample(varieties, 2)
        ratio1 = rng.choice([60.0, 65.0, 70.0])
        prod_specs = [
            {
                "product": pick(rng, products), "date": dates[1], "tons": round(rng.uniform(2.0, 3.0), 3),
                "auto": True, "remark": "随机测试自动报告一",
                "usages": [{"raw_variety_id": pick(rng, varieties)["id"], "raw_lot_id": None, "ratio_percent": 100.0}],
            },
            {
                "product": pick(rng, products), "date": dates[2], "tons": round(rng.uniform(1.5, 2.5), 3),
                "auto": True, "remark": "随机测试双品种配比",
                "usages": [
                    {"raw_variety_id": two_vars[0]["id"], "raw_lot_id": None, "ratio_percent": ratio1},
                    {"raw_variety_id": two_vars[1]["id"], "raw_lot_id": None, "ratio_percent": round(100.0 - ratio1, 2)},
                ],
            },
            {
                "product": pick(rng, products), "date": dates[2], "tons": round(rng.uniform(1.0, 1.8), 3),
                "auto": False, "remark": "随机测试报告草稿",
                "usages": [{"raw_variety_id": pick(rng, varieties)["id"], "raw_lot_id": None, "ratio_percent": 100.0}],
            },
            {
                "product": pick(rng, products), "date": dates[3], "tons": round(rng.uniform(1.2, 2.0), 3),
                "auto": False, "remark": "随机测试作废重签",
                "usages": [{
                    "raw_variety_id": explicit_lot["variety_id"],
                    "raw_lot_id": explicit_lot["id"],
                    "ratio_percent": 100.0,
                }],
            },
            {
                "product": pick(rng, products), "date": dates[3], "tons": round(rng.uniform(0.8, 1.5), 3),
                "auto": False, "remark": "随机测试待检批次",
                "usages": [{"raw_variety_id": pick(rng, varieties)["id"], "raw_lot_id": None, "ratio_percent": 100.0}],
            },
        ]
        prod_res = []
        for spec in prod_specs:
            pr = spec["product"]
            res = c.post("/api/production", {
                "product_id": pr["id"],
                "production_date": spec["date"].isoformat(),
                "finished_tons": spec["tons"],
                "quality_manager": "许国庆",
                "remark": spec["remark"],
                "usages": spec["usages"],
                "auto_inspection_report": spec["auto"],
            })
            res["product_name"] = pr["name"]
            res["product_spec_kg"] = float(pr["spec_kg"])
            res["production_date"] = spec["date"].isoformat()
            res["spec_kg"] = float(pr["spec_kg"])
            prod_res.append(res)
            print("生产", res["batch_no"], pr["name"], "%.3f 吨" % spec["tons"],
                  "自动报告" if spec["auto"] else "待后续处理")

        def make_report(batch, action, day, bad=False):
            tpl = c.get("/api/inspection-reports/template?finished_lot_id=%d" % batch["finished_lot_id"])
            report = tpl["report"]
            items = build_items(tpl["items"], batch["spec_kg"], bad=bad)
            payload = {
                "finished_lot_id": batch["finished_lot_id"],
                "report_no": "",
                "inspection_category": report.get("inspection_category") or "出厂检验",
                "sampling_method": report.get("sampling_method") or "随机",
                "sampler": report.get("sampler") or "许国庆",
                "sampling_place": report.get("sampling_place") or "成品库",
                "sampling_date": day.isoformat(),
                "inspector": report.get("inspector") or "李顺志",
                "approver": report.get("approver") or "许国庆",
                "issue_date": day.isoformat(),
                "sampling_base": "",
                "conclusion": "",
                "action": action,
                "items": items,
            }
            return c.post("/api/inspection-reports", payload)

        p1, p2, p3, p4, p5 = prod_res
        draft = make_report(p3, "draft", dates[2])
        bad_report = make_report(p4, "sign", dates[3], bad=True)
        c.post("/api/inspection-reports/%d/void" % bad_report["id"], {"reason": "随机测试：黄粒米复检更正"})
        good_report = make_report(p4, "sign", dates[3])
        print("报告状态:",
              "p1=%s" % p1.get("inspection_report_no"),
              "p2=%s" % p2.get("inspection_report_no"),
              "p3草稿=%s" % draft.get("report_no"),
              "p4作废=%s" % bad_report.get("report_no"),
              "p4重签=%s" % good_report.get("report_no"),
              "p5待检")

        qualified_ids = set([
            p1["finished_lot_id"],
            p2["finished_lot_id"],
            p4["finished_lot_id"],
        ])
        regions = ["哈尔滨道里区", "哈尔滨南岗区", "长春市宽城区", "齐齐哈尔龙沙区", "大庆萨尔图区"]
        customers = ["福满仓粮油店", "吉丰粮油店", "鑫源粮油商行", "黑土优选商贸", "丰谷粮油店"]
        contacts = ["张经理", "刘经理", "王经理", "李经理", "赵经理"]

        def available_finished_lots():
            rows = c.get("/api/finished-lots")
            return [
                lot for lot in rows
                if lot.get("id") in qualified_ids
                and float(lot.get("qty_remaining") or 0) > 0.01
                and (lot.get("inspection_status") or "") == "合格"
                and (lot.get("lot_status") or "正常") == "正常"
            ]

        order_specs = [(dates[2], 1), (dates[3], 2)]
        order_count = 0
        for order_day, line_count in order_specs:
            lots = available_finished_lots()
            if not lots:
                break
            picked = rng.sample(lots, min(line_count, len(lots)))
            items = []
            for lot in picked:
                spec_jin = float(lot.get("spec_jin") or round(float(lot.get("spec_kg") or 0) * 2, 2))
                max_bags = int(float(lot["qty_remaining"]) * 2000.0 / spec_jin)
                if max_bags <= 0:
                    continue
                low = max(1, int(max_bags * 0.10))
                high = max(low, int(max_bags * 0.30))
                bags = rng.randint(low, min(high, max_bags))
                unit_price = round(rng.uniform(3.0, 4.5), 2)
                items.append({
                    "finished_lot_id": lot["id"],
                    "bags": bags,
                    "unit_price": unit_price,
                    "remark": "随机测试出库",
                })
            if not items:
                continue
            res = c.post("/api/orders", {
                "sales_region": pick(rng, regions),
                "customer_name": pick(rng, customers),
                "contact": pick(rng, contacts),
                "phone": "138%08d" % rng.randrange(100000000),
                "order_date": order_day.isoformat(),
                "handler": "许国庆",
                "keeper": "李顺志",
                "remark": "随机测试出库单",
                "items": items,
            })
            order_count += 1
            print("出库单", res.get("order_no"), order_day.isoformat(), "明细数", len(items))

        summary = {
            "users": len(c.get("/api/users")),
            "products": len(c.get("/api/products")),
            "raw_varieties": len(c.get("/api/raw-varieties")),
            "raw_inbound_tickets": inbound_count,
            "raw_lots": len(c.get("/api/raw/lots")),
            "production_records": len(c.get("/api/production")),
            "finished_lots": len(c.get("/api/finished-lots")),
            "inspection_reports": len(c.get("/api/inspection-reports")),
            "orders": len(c.get("/api/orders")),
            "seeded_orders": order_count,
        }
        print("随机测试数据汇总:", json.dumps(summary, ensure_ascii=False))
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