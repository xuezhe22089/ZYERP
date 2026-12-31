# -*- coding: utf-8 -*-
"""ZYERP 端到端接口测试（仅依赖标准库，运行前先启动服务）。

用法：
    .venv38\\Scripts\\python.exe tests\\test_e2e.py http://127.0.0.1:8123
"""
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.cookiejar import CookieJar

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8123"
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/109.0.0.0 Mobile Safari/537.36"
)


class Client(object):
    def __init__(self, user_agent=None):
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.user_agent = user_agent or "ZYERP-Test-Desktop-Client"

    def request(self, method, path, data=None, raw=False):
        if "?" in path:
            p, q = path.split("?", 1)
            encoded = []
            for kv in q.split("&"):
                k, _, v = kv.partition("=")
                encoded.append(k + "=" + urllib.parse.quote(v))
            path = p + "?" + "&".join(encoded)
        url = BASE + path
        body = None
        headers = {"User-Agent": self.user_agent}
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            resp = self.opener.open(req, timeout=20)
            content = resp.read()
            status = resp.status
            resp_headers = dict(resp.headers.items())
        except urllib.error.HTTPError as e:
            content = e.read()
            status = e.code
            resp_headers = dict(e.headers.items())
        if raw:
            return status, resp_headers, content
        try:
            parsed = json.loads(content.decode("utf-8"))
        except Exception:
            parsed = content.decode("utf-8", "replace")
        return status, resp_headers, parsed

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, data=None):
        return self.request("POST", path, data if data is not None else {})

    def put(self, path, data=None):
        return self.request("PUT", path, data if data is not None else {})


def check(cond, label):
    if not cond:
        raise AssertionError("FAILED: " + label)
    print("  [OK] " + label)


def full_items(conclusion="合格"):
    """12 项实测值齐全的合格/不合格单项结论。"""
    return [
        {"line_no": i, "measured_value": "0.01", "conclusion": conclusion}
        for i in range(1, 13)
    ]


def read_xlsx_parts(content):
    zf = zipfile.ZipFile(io.BytesIO(content))
    wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
    sheet_names = re.findall(r'<sheet name="([^"]+)"', wb_xml)
    sheet_files = sorted(
        n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
    )
    sheet_xml = dict((n, zf.read(n).decode("utf-8")) for n in sheet_files)
    strings = []
    for xml in sheet_xml.values():
        strings.extend(m.group(1) for m in re.finditer(r"<t[^>]*>([^<]*)</t>", xml))
    return sheet_names, strings, sheet_xml.get("xl/worksheets/sheet1.xml", "")


def xlsx_row_heights(sheet_xml):
    """返回 {行号: 行高}，用于校验导出模板行高。"""
    heights = {}
    for tag in re.findall(r"<row\b[^>]*>", sheet_xml or ""):
        rm = re.search(r'\br="(\d+)"', tag)
        hm = re.search(r'\bht="([0-9.]+)"', tag)
        if rm and hm:
            heights[int(rm.group(1))] = float(hm.group(1))
    return heights


def xlsx_cell_values(content, sheet_name="xl/worksheets/sheet1.xml"):
    """返回工作表单元格显示值，支持 inlineStr、数字文本和自闭合空单元格。"""
    zf = zipfile.ZipFile(io.BytesIO(content))
    xml = zf.read(sheet_name).decode("utf-8")
    xml = re.sub(r"<c\b[^>]*/>", "", xml)
    values = {}
    for match in re.finditer(r"<c\b([^>]*)>(.*?)</c>", xml, re.S):
        attrs, inner = match.group(1), match.group(2)
        rm = re.search(r'\br="([A-Z]+\d+)"', attrs)
        if not rm:
            continue
        ref = rm.group(1)
        tm = re.search(r"<t[^>]*>([^<]*)</t>", inner)
        vm = re.search(r"<v>([^<]*)</v>", inner)
        if tm:
            values[ref] = tm.group(1)
        elif vm:
            values[ref] = vm.group(1)
    return values


def main():
    from datetime import date, timedelta
    today = date.today().isoformat()
    other_day = (date.today() - timedelta(days=1)).isoformat()
    admin = Client()

    status, _, data = admin.get("/api/me")
    check(status == 401, "未登录访问 /api/me 返回 401")

    status, _, body = admin.request("GET", "/login", raw=True)
    check(status == 200 and "登录" in body.decode("utf-8"), "登录页可访问")

    status, _, data = admin.post("/api/login", {"username": "admin", "password": "wrong"})
    check(status == 400, "错误密码登录被拒绝")

    status, _, data = admin.post("/api/login", {"username": "admin", "password": "admin123"})
    check(status == 200 and data.get("user", {}).get("role") == "管理员", "默认管理员登录成功")

    # ---------------- 基础资料：原粮品种 ----------------
    status, _, data = admin.get("/api/raw-varieties")
    check(status == 200 and len(data) == 4, "默认 4 个原粮品种")
    check(all("active" in v for v in data), "品种列表含 active 字段")
    variety_id = data[0]["id"]
    variety_name = data[0]["name"]
    yield_rate = float(data[0]["yield_rate"])

    status, _, data = admin.put("/api/raw-varieties/%d" % variety_id, {"yield_rate": 0.60})
    check(status == 200 and data["variety"]["yield_rate"] == 0.60, "PUT 修改品种出米率成功")
    status, _, varieties = admin.get("/api/raw-varieties")
    v0 = [v for v in varieties if v["id"] == variety_id][0]
    check(v0["yield_rate"] == 0.60, "出米率修改后持久化（不被初始化重置）")
    status, _, data = admin.put("/api/raw-varieties/%d" % variety_id, {"yield_rate": 1.5})
    check(status == 400, "出米率大于 1 被拒绝")
    status, _, data = admin.put("/api/raw-varieties/%d" % variety_id, {"yield_rate": 0})
    check(status == 400, "出米率为 0 被拒绝")
    status, _, data = admin.put("/api/raw-varieties/%d" % variety_id, {"yield_rate": 0.55})
    check(status == 200, "恢复原出米率 0.55")

    # ---------------- 基础资料：产品 ----------------
    status, _, data = admin.post("/api/products", {
        "name": "测试五常大米", "spec_kg": 10, "standard": "GB/T19266",
        "eagle_mark": True, "quality_grade": "一等"
    })
    check(status == 200 and data.get("ok"), "新增产品成功")
    status, _, products = admin.get("/api/products")
    check(any(p["name"] == "测试五常大米" for p in products), "产品列表出现新产品")
    product_id = [p["id"] for p in products if p["name"] == "测试五常大米"][0]
    created_product = [p for p in products if p["name"] == "测试五常大米"][0]
    check(
        created_product["standard"] == "GB/T19266-2024"
        and created_product["quality_grade"] == "优质一等",
        "新增产品统一归一为完整执行标准并按标准关联质量等级",
    )
    check(all("active" in p and "spec_jin" in p for p in products), "产品列表含 active/spec_jin 字段")

    status, _, data = admin.put("/api/products/%d" % product_id, {"quality_grade": "二等", "eagle_mark": False})
    check(
        status == 200 and data["product"]["quality_grade"] == "优质一等"
        and data["product"]["eagle_mark"] is False,
        "产品等级由执行标准统一维护，编辑鹰标成功",
    )
    status, _, data = admin.put("/api/products/%d" % product_id, {"standard": "GB/XXX"})
    check(status == 400, "非法执行标准被拒绝")

    # ---------------- 原粮入库：同日同品种两单合并批次 ----------------
    inbound_base = {
        "inbound_date": today, "variety_id": variety_id, "farmer_name": "测试农户",
        "gross_weight": 10.0, "tare_weight": 0.02, "unit_price": 5000.0,
        "handler": "测试经手人", "buyer": "测试买受人",
    }
    status, _, data = admin.post("/api/raw/inbound", inbound_base)
    check(status == 200 and data["ticket_no"].startswith("JJ" + today.replace("-", "")), "第一张检斤单入库成功")
    inbound_ticket_id = data.get("ticket_id")
    check(isinstance(inbound_ticket_id, int), "入库接口返回检斤单 ID 用于打印")
    status, _, content = admin.request("GET", "/print/inbound/%d" % inbound_ticket_id, raw=True)
    ticket_html = content.decode("utf-8")
    check(
        status == 200 and "入库检斤单" in ticket_html and "测试农户" in ticket_html
        and "data:image/png;base64," in ticket_html and "window.print" in ticket_html
        and "地址：" not in ticket_html,
        "原粮入库检斤单网页打印页含原表版式和印章且不显示地址",
    )
    status, shot_headers, shot_content = admin.request(
        "GET", "/api/raw/inbound/%d/screenshot" % inbound_ticket_id, raw=True
    )
    check(
        status == 200
        and shot_content[:8] == b"\x89PNG\r\n\x1a\n"
        and len(shot_content) > 10000
        and "image/png" in str(shot_headers.get("content-type", "")),
        "检斤单截图接口返回打印预览 PNG 图片",
    )
    status, _, content = admin.request("GET", "/print/inspection-record/%d" % inbound_ticket_id, raw=True)
    record_html = content.decode("utf-8")
    check(
        status == 200 and "进货查验记录" in record_html and "测试农户" in record_html
        and "同意入库✔" in record_html and "window.print" in record_html,
        "进货查验记录网页打印页含标题、农户与入库判定",
    )
    inbound2 = dict(inbound_base)
    inbound2["gross_weight"] = 2.0
    inbound2["tare_weight"] = 0.0
    status, _, data = admin.post("/api/raw/inbound", inbound2)
    check(status == 200 and data["ticket_no"].endswith("002"), "第二张检斤单入库成功")
    lot_id = data["raw_lot_id"]

    status, _, lots = admin.get("/api/raw/lots")
    lot = [l for l in lots if l["id"] == lot_id][0]
    check(abs(lot["qty_in"] - 11.98) < 1e-6, "同日同品种入库合并为 11.98 吨")
    check(abs(lot["qty_remaining"] - 11.98) < 1e-6, "原粮批次剩余 11.98 吨")
    check(abs(lot["avg_price"] - round((9.98 * 5000 + 2.0 * 5000) / 11.98, 2)) < 0.02, "加权均价正确")

    # 入库列表筛选：日期区间 / 品种 / 农户
    status, _, rows = admin.get("/api/raw/inbound?start_date=%s&end_date=%s&variety_id=%d&farmer=测试农户"
                               % (today, today, variety_id))
    check(status == 200 and len(rows) == 2, "入库列表按日期/品种/农户筛选返回两单")
    status, _, rows = admin.get("/api/raw/inbound?start_date=2000-01-01&end_date=2000-01-02")
    check(status == 200 and len(rows) == 0, "日期区间之外无入库记录")
    status, _, _ = admin.get("/api/raw/inbound?start_date=bad-date")
    check(status == 400, "非法入库日期返回 400")

    # 皮重重复 409：用昨日新批次，避免影响上面的吨数断言
    dup_base = {
        "inbound_date": other_day, "variety_id": variety_id, "farmer_name": "重复皮重农户",
        "gross_weight": 8.0, "tare_weight": 0.02, "unit_price": 5000.0,
    }
    status, _, data = admin.post("/api/raw/inbound", dup_base)
    check(status == 200 and data.get("duplicate_tare") is False, "昨日同皮重首张入库成功")
    status, _, data = admin.post("/api/raw/inbound", dict(dup_base, gross_weight=7.0))
    check(status == 409 and "皮重" in data.get("detail", ""), "同日同品种同皮重未确认返回 409")
    status, _, data = admin.post("/api/raw/inbound", dict(dup_base, gross_weight=7.0, confirm_duplicate_tare=True))
    check(status == 200 and data.get("duplicate_tare") is True, "确认后重复皮重入库成功")

    # ---------------- 生产记录 ----------------
    status, _, prod1 = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 2.0,
        "standard": "GB/T19266", "eagle_mark": True, "quality_grade": "一等",
        "quality_manager": "测试质检员", "remark": "第一锅",
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 3.0}],
    })
    check(status == 200 and prod1["batch_no"] == today + "-1", "生产记录1自动生成批次（生产日期-1）")
    expected_used = round(3.0 / yield_rate + 1e-9, 2)
    check(expected_used == 5.45, "3 吨稻花香2号扣减原粮 5.45 吨")

    status, _, prod2 = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.5,
        "standard": "GB/T19266", "eagle_mark": True, "quality_grade": "一等",
        "quality_manager": "测试质检员",
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 1.1}],
    })
    check(status == 200 and prod2["batch_no"] == today + "-2", "同日第二条生产记录批次自动加 -2")
    check(abs(round(1.1 / yield_rate + 1e-9, 2) - 2.0) < 1e-6, "1.1 吨稻花香2号扣减原粮 2.00 吨")

    status, _, data = admin.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 5.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 10.0}],
    })
    check(status == 400 and "不够扣减" in data["detail"], "原粮库存不足时禁止生产并提示")

    status, _, lots = admin.get("/api/raw/lots")
    lot = [l for l in lots if l["id"] == lot_id][0]
    check(abs(lot["qty_used"] - 7.45) < 1e-6 and abs(lot["qty_remaining"] - 4.53) < 1e-6, "原粮批次已正确扣减并剩 4.53 吨")

    status, _, finished = admin.get("/api/finished-lots?only_available=1")
    check(len(finished) == 2, "生产后生成 2 个成品批次")
    fl1 = [f for f in finished if f["batch_no"] == today + "-1"][0]
    fl2 = [f for f in finished if f["batch_no"] == today + "-2"][0]
    check(abs(fl1["qty_remaining"] - 2.0) < 1e-6 and abs(fl2["qty_remaining"] - 1.5) < 1e-6, "成品批次库存正确")
    check(
        fl1["standard"] == "GB/T19266-2024" and fl1["quality_grade"] == "优质一等",
        "生产及成品批次统一保存完整执行标准和标准关联的质量等级",
    )
    for f in finished:
        for key in ("inspection_status", "latest_report_id", "latest_report_no", "production_seq",
                    "shippable", "status_reason"):
            check(key in f, "成品批次含字段 %s" % key)
    check(fl1["inspection_status"] == "待检" and fl1["shippable"] is False, "待检批次 shippable=False")
    check("待检" in fl1["status_reason"], "待检原因提示正确")

    # ---------------- 出厂检验报告 ----------------
    # 模板：默认 12 项与默认人员
    status, _, tpl = admin.get("/api/inspection-reports/template?finished_lot_id=%d" % fl1["id"])
    check(status == 200, "检验报告模板可获取")
    check(len(tpl["items"]) == 12, "模板默认 12 个检验项目")
    check(tpl["report"]["sampler"] == "许国庆", "模板默认抽样人为许国庆")
    check(tpl["report"]["inspector"] == "李顺志", "模板默认检验员为李顺志")
    check(tpl["report"]["approver"] == "许国庆", "模板默认批准人为许国庆")
    check(
        tpl["report"]["standard"] == "GB/T19266-2024"
        and tpl["report"]["quality_grade"] == "优质一等"
        and tpl["report"]["sampling_qty"] == "2kg"
        and "inspection_basis" not in tpl["report"],
        "检验报告模板带出完整执行标准、优质一等与固定抽样数量 2kg，且不再包含检验依据",
    )
    tpl_report_no = tpl["report"]["report_no"]

    # 待检批次直接出库被拦截（写库前）
    order_payload = {
        "sales_region": "黑龙江省哈尔滨市", "customer_name": "测试购货企业",
        "contact": "张三", "phone": "13800000000", "order_date": today,
        "handler": "测试经手人", "keeper": "测试保管员", "remark": "测试订单",
        "items": [
            {"finished_lot_id": fl1["id"], "bags": 10, "unit_price": 12.5, "remark": "第一行"},
            {"finished_lot_id": fl2["id"], "bags": 5, "unit_price": 12.5, "remark": "第二行"},
        ],
    }
    status, _, order = admin.post("/api/orders", order_payload)
    check(status == 400 and "待检" in order.get("detail", ""), "待检批次禁止直接出库")

    # R1：先存草稿，草稿不改批次状态；缺实测值签发 400；PUT 草稿改签合格
    status, _, r1draft = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl1["id"], "action": "draft", "items": [],
    })
    check(status == 200 and r1draft["report_status"] == "草稿", "R1 草稿保存成功")
    r1_id = r1draft["id"]
    status, _, lots = admin.get("/api/finished-lots")
    f1 = [f for f in lots if f["id"] == fl1["id"]][0]
    check(f1["inspection_status"] == "待检" and f1["latest_report_id"] is None, "草稿不改变批次检验状态")

    status, _, dup = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl1["id"], "report_no": tpl_report_no, "action": "draft",
    })
    check(status == 400, "重复报告编号被拒绝")

    status, _, data = admin.put("/api/inspection-reports/%d" % r1_id, {"action": "sign", "items": []})
    check(status == 400, "缺实测值签发报告被拒绝")
    status, _, r1 = admin.put("/api/inspection-reports/%d" % r1_id, {"action": "sign", "items": full_items()})
    check(status == 200 and r1["report_status"] == "已签发" and r1["result"] == "合格", "R1 草稿改签合格成功")
    r1_no = r1["report_no"]

    status, _, lots = admin.get("/api/finished-lots")
    f1 = [f for f in lots if f["id"] == fl1["id"]][0]
    check(f1["inspection_status"] == "合格" and f1["latest_report_id"] == r1_id and f1["shippable"] is True,
          "R1 签发后批次联动为合格可出库")

    # R2：fl2 不合格报告，批次禁止出库
    bad_items = full_items()
    bad_items[3]["conclusion"] = "不合格"
    status, _, r2 = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl2["id"], "action": "sign", "items": bad_items,
    })
    check(status == 200 and r2["result"] == "不合格", "R2 不合格报告签发成功")
    r2_id = r2["id"]
    status, _, lots = admin.get("/api/finished-lots")
    f2 = [f for f in lots if f["id"] == fl2["id"]][0]
    check(f2["inspection_status"] == "不合格" and f2["shippable"] is False, "不合格批次禁止出库")
    status, _, order = admin.post("/api/orders", dict(order_payload, items=[
        {"finished_lot_id": fl2["id"], "bags": 1, "unit_price": 12.5}
    ]))
    check(status == 400 and "不合格" in order.get("detail", ""), "不合格批次出库被拦截")

    # R3：fl2 复检合格，最新报告决定批次状态
    status, _, r3 = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl2["id"], "action": "sign", "items": full_items(),
    })
    check(status == 200 and r3["result"] == "合格", "R3 复检合格签发成功")
    r3_id = r3["id"]
    status, _, lots = admin.get("/api/finished-lots")
    f2 = [f for f in lots if f["id"] == fl2["id"]][0]
    check(f2["inspection_status"] == "合格" and f2["latest_report_id"] == r3_id, "复检合格后批次恢复合格")

    # 出库 O1：两行分别关联 R1、R3
    status, _, order = admin.post("/api/orders", order_payload)
    check(status == 200 and order["order_no"] == today.replace("-", "") + "001", "出库单保存成功并生成单号")
    check(abs(order["total_weight"] - 0.15) < 1e-6, "出库单总重量 0.15 吨")
    check(abs(order["total_amount"] - 3750.0) < 1e-6, "出库单总金额 3750 元")
    order_id = order["id"]
    item1 = [i for i in order["items"] if i["finished_lot_id"] == fl1["id"]][0]
    item2 = [i for i in order["items"] if i["finished_lot_id"] == fl2["id"]][0]
    check(item1["inspection_report_id"] == r1_id and item1["report_no"] == r1_no, "出库行关联 R1 报告")
    check(item2["inspection_report_id"] == r3_id and item2["report_no"] == r3["report_no"], "出库行关联 R3 报告")
    check(order["report_nos"] == [r1_no, r3["report_no"]], "出库单 report_nos 去重正确")

    status, _, data = admin.post("/api/orders", dict(order_payload, items=[
        {"finished_lot_id": fl1["id"], "bags": 1000, "unit_price": 12.5, "remark": ""}
    ]))
    check(status == 400 and "不够出库" in data["detail"], "成品库存不足时禁止出库")

    status, _, finished = admin.get("/api/finished-lots?only_available=1")
    fl1 = [f for f in finished if f["id"] == fl1["id"]][0]
    fl2 = [f for f in finished if f["id"] == fl2["id"]][0]
    check(abs(fl1["qty_remaining"] - 1.9) < 1e-6 and abs(fl2["qty_remaining"] - 1.45) < 1e-6, "出库后成品批次库存正确扣减")

    status, _, orders = admin.get("/api/orders")
    check(len(orders) == 1 and orders[0]["id"] == order_id and orders[0]["item_count"] == 2, "出库单列表返回订单")
    status, _, sales = admin.get("/api/sales")
    check(len(sales) == 2 and sales[0]["order_no"] == order["order_no"], "销售记录生成 2 行")
    s1 = [s for s in sales if s["finished_lot_id"] == fl1["id"]][0]
    s2 = [s for s in sales if s["finished_lot_id"] == fl2["id"]][0]
    check(s1["inspection_report_id"] == r1_id and s1["report_no"] == r1_no, "销售行关联 R1 报告")
    check(s2["inspection_report_id"] == r3_id and s2["report_no"] == r3["report_no"], "销售行关联 R3 报告")

    # R4：fl1 复检后，历史出库单快照报告关联不改变
    status, _, r4 = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl1["id"], "action": "sign", "items": full_items(),
    })
    check(status == 200 and r4["result"] == "合格", "R4 复检合格签发成功")
    status, _, detail = admin.get("/api/orders/%d" % order_id)
    item1 = [i for i in detail["items"] if i["finished_lot_id"] == fl1["id"]][0]
    check(item1["inspection_report_id"] == r1_id and item1["report_no"] == r1_no, "复检后历史订单快照报告仍为 R1")

    # 产品改名不影响历史订单快照品名
    status, _, data = admin.put("/api/products/%d" % product_id, {"name": "测试五常大米（改名）"})
    check(status == 200, "产品改名成功")
    status, _, detail = admin.get("/api/orders/%d" % order_id)
    check(all(i["product_name"] == "测试五常大米" for i in detail["items"]), "历史订单快照品名不随改名改变")

    # 报告作废：已出库锁定；R2 未出库可由管理员作废
    status, _, data = admin.post("/api/inspection-reports/%d/void" % r1_id, {"reason": "测试锁定"})
    check(status == 400 and "锁定" in data.get("detail", ""), "已出库报告作废被锁定拒绝")
    status, _, data = admin.post("/api/inspection-reports/%d/void" % r2_id, {"reason": "更正后作废"})
    check(status == 200 and data["report_status"] == "已作废", "未出库不合格报告管理员作废成功")

    status, _, ledger = admin.get("/api/stock-ledger?limit=100")
    check(len(ledger) == 10, "库存流水共 10 条（4 原粮入 + 2 生产领料 + 2 成品入 + 2 销售出库）")

    # ---------------- 批次追溯 ----------------
    status, _, tr = admin.get("/api/trace?q=%s" % fl1["batch_no"])
    check(status == 200 and len(tr["chains"]) >= 1, "按成品批次号检索追溯链")
    status, _, tr = admin.get("/api/trace?q=%s" % order["order_no"])
    check(status == 200 and len(tr["chains"]) >= 1, "按出库单号检索追溯链")
    status, _, tr = admin.get("/api/trace?q=%s" % r1_no)
    check(status == 200 and len(tr["chains"]) >= 1, "按报告编号检索追溯链")
    status, _, tr = admin.get("/api/trace?q=测试购货企业")
    check(status == 200 and len(tr["chains"]) >= 1, "按客户名称检索追溯链")

    status, _, chain = admin.get("/api/trace/finished-lot/%d" % fl1["id"])
    check(status == 200 and chain["finished_lot"]["id"] == fl1["id"], "成品批次追溯详情")
    check(len(chain["raw_lots"]) >= 1 and len(chain["productions"]) >= 1 and len(chain["orders"]) >= 1,
          "追溯链含原粮/生产/出库信息")
    status, _, chain = admin.get("/api/trace/raw-lot/%d" % lot_id)
    check(status == 200 and len(chain["chains"]) >= 1, "原粮批次追溯详情")
    status, _, chain = admin.get("/api/trace/order/%d" % order_id)
    check(status == 200 and len(chain["chains"]) >= 1, "出库单追溯详情")

    # ---------------- 经营看板 ----------------
    status, _, dash = admin.get("/api/dashboard")
    check(status == 200, "看板查询成功")
    for key in ("today", "month", "generated_at", "todos", "kpis",
                "raw_stock_by_variety", "finished_stock_by_product", "recent_activity"):
        check(key in dash, "看板含字段 %s" % key)
    check(dash["today"] == today and dash["month"] == today[:7], "看板统计日期和月份正确")
    check(all(k in dash["kpis"] for k in (
        "raw_stock", "finished_stock", "today_production", "today_outbound",
        "today_sales", "month_sales")), "看板含全部核心指标")
    raw_lot_rows = admin.get("/api/raw/lots")[2]
    expected_raw = round(sum(float(l["qty_remaining"] or 0) for l in raw_lot_rows), 3)
    ticket_rows = admin.get("/api/raw/inbound?include_voided=0")[2]
    expected_today_in = round(sum(
        float(t["net_weight"] or 0) for t in ticket_rows if t["inbound_date"] == today), 3)
    check(abs(dash["kpis"]["raw_stock"]["tons"] - expected_raw) < 1e-6
          and abs(dash["kpis"]["raw_stock"]["today_inbound_tons"] - expected_today_in) < 1e-6,
          "看板原粮库存和今日入库与批次一致")
    variety_rows = dash["raw_stock_by_variety"]
    for key in ("variety_id", "name", "remaining", "batch_count", "today_inbound"):
        check(all(key in row for row in variety_rows), "原粮库存行含字段 %s" % key)
    check(abs(sum(float(row["remaining"]) for row in variety_rows) - expected_raw) < 1e-6
          and abs(sum(float(row["today_inbound"]) for row in variety_rows) - expected_today_in) < 1e-6,
          "原粮库存按品种汇总与总库存一致")
    check(isinstance(dash["finished_stock_by_product"], list)
          and isinstance(dash["recent_activity"], list)
          and len(dash["recent_activity"]) >= 1
          and all(a.get("type_key") in ("inbound", "production", "outbound")
                  for a in dash["recent_activity"]),
          "看板返回成品库存分组和最近业务动态")

    # ---------------- 系统配置 ----------------
    status, _, data = admin.put("/api/settings", {
        "default_sampling_place": "成品库一号门",
        "stock_warn_raw_tons": "5",
        "stock_warn_finished_tons": "2",
        "unknown_key": "x",
    })
    check(status == 200 and len(data.get("updated", [])) == 3, "PUT 系统设置保存已知项并忽略未知键")
    status, _, data = admin.put("/api/settings", {"unknown_key": "y"})
    check(status == 400, "系统设置拒绝全部未知项")
    status, _, data = admin.get("/api/settings")
    check(data.get("default_sampling_place") == "成品库一号门", "抽样地点设置写回")
    check("stock_warn_raw_tons" in data and "stock_warn_finished_tons" in data, "设置含库存预警阈值键")

    # ---------------- 角色权限：用户管理 ----------------
    status, _, data = admin.post("/api/users", {"username": "prod1", "display_name": "测试生产员", "password": "123456", "role": "生产员"})
    check(status == 200, "新增生产员账号")
    status, _, data = admin.post("/api/users", {"username": "out1", "display_name": "测试出库员", "password": "123456", "role": "出库员"})
    check(status == 200, "新增出库员账号")
    status, _, users = admin.get("/api/users")
    prod_uid = [u["id"] for u in users if u["username"] == "prod1"][0]
    out_uid = [u["id"] for u in users if u["username"] == "out1"][0]
    check(len(users) >= 3, "用户列表返回全部账号")

    status, _, me = admin.get("/api/me")
    status, _, data = admin.put("/api/users/%d" % me["id"], {"enabled": False})
    check(status == 400 and "不能停用当前登录" in data.get("detail", ""), "不能停用当前登录账号")
    status, _, data = admin.put("/api/users/%d" % me["id"], {"role": "生产员"})
    check(status == 400 and "至少保留一个启用的管理员" in data.get("detail", ""), "不能降级最后一个启用管理员")

    status, _, data = admin.post("/api/users", {"username": "temp_u1", "display_name": "临时账号", "password": "123456", "role": "出库员"})
    check(status == 200, "新增临时账号")
    temp_uid = [u["id"] for u in admin.get("/api/users")[2] if u["username"] == "temp_u1"][0]
    status, _, data = admin.put("/api/users/%d" % temp_uid, {"enabled": False})
    check(status == 200, "停用临时账号成功")
    temp = Client()
    status, _, data = temp.post("/api/login", {"username": "temp_u1", "password": "123456"})
    check(status == 400, "停用后账号登录失败")
    status, _, data = temp.get("/api/me")
    check(status == 401, "停用后旧会话访问 /api/me 返回 401")
    status, _, data = admin.put("/api/users/%d" % temp_uid, {"enabled": True})
    check(status == 200, "重新启用临时账号")
    status, _, data = temp.post("/api/login", {"username": "temp_u1", "password": "123456"})
    check(status == 200, "重新启用后可登录")

    # ---------------- 角色权限：生产员 / 出库员 ----------------
    prod = Client()
    status, _, data = prod.post("/api/login", {"username": "prod1", "password": "123456"})
    check(status == 200 and data["user"]["role"] == "生产员", "生产员登录成功")
    status, _, data = prod.get("/api/production")
    check(status == 200 and len(data) == 2, "生产员可查看生产记录")
    status, _, data = prod.get("/api/orders")
    check(status == 403, "生产员不能查看出库单列表")
    status, _, data = prod.get("/api/sales")
    check(status == 403, "生产员不能查看销售记录")
    status, _, data = prod.get("/api/products")
    check(status == 200, "生产员可读取生产录入所需的产品列表")
    status, _, data = prod.get("/api/standards")
    check(status == 200, "生产员可读取生产录入所需的执行标准")
    status, _, data = prod.get("/api/raw-varieties")
    check(status == 200, "生产员可读取生产录入所需的原粮品种")
    status, _, data = prod.get("/api/raw/lots")
    check(status == 200, "生产员可读取生产录入所需的原粮批次")
    status, _, data = prod.request("GET", "/api/export/production", raw=True)
    check(status == 200 and data[:2] == b"PK", "生产员可导出生产明细")
    status, _, data = prod.post("/api/orders", order_payload)
    check(status == 403, "生产员不能保存出库单")
    status, _, data = prod.post("/api/raw/inbound", inbound_base)
    check(status == 403, "生产员不能录原粮入库")
    status, _, data = prod.post("/api/products", {"name": "越权产品", "spec_kg": 5})
    check(status == 403, "生产员不能新增产品")
    status, _, data = prod.get("/api/users")
    check(status == 403, "生产员不能查看用户列表")
    status, _, data = prod.get("/api/export/raw-ledger")
    check(status == 403, "生产员不能导出原粮收购记录")
    status, _, data = prod.get("/api/export/raw-grain-inspection")
    check(status == 403, "生产员不能导出稻谷检验报告")
    status, _, data = prod.get("/api/raw-grain-inspections")
    check(status == 403, "生产员不能查看稻谷检验报告候选列表")
    status, _, data = prod.get("/api/export/inspection")
    check(status == 403, "生产员不能导出进货查验记录")
    status, _, data = prod.get("/api/export/regulatory")
    check(status == 403, "生产员不能导出监管台账")
    status, _, data = prod.post("/api/admin/settings", {"inspection_verifier": "越权"})
    check(status == 403, "生产员不能修改系统设置")

    # 生产员仅生产记录：检验报告全部不可见、不可操作
    status, _, data = prod.get("/api/inspection-reports")
    check(status == 403, "生产员不能查看检验报告列表")
    status, _, data = prod.post("/api/inspection-reports", {
        "finished_lot_id": fl2["id"], "action": "draft", "items": [],
    })
    check(status == 403, "生产员不能新建检验报告草稿")
    status, _, r5draft = admin.post("/api/inspection-reports", {
        "finished_lot_id": fl2["id"], "action": "draft", "items": [],
    })
    check(status == 200, "管理员可新建检验报告草稿")
    r5_id = r5draft["id"]
    status, _, r5 = admin.put("/api/inspection-reports/%d" % r5_id, {"action": "sign", "items": full_items()})
    check(status == 200 and r5["result"] == "合格", "管理员可签发检验报告")
    status, _, data = prod.post("/api/inspection-reports/%d/void" % r1_id, {})
    check(status == 403, "生产员不能作废报告")

    out = Client()
    status, _, data = out.post("/api/login", {"username": "out1", "password": "123456"})
    check(status == 200 and data["user"]["role"] == "出库员", "出库员登录成功")
    status, _, reports = out.get("/api/inspection-reports")
    check(status == 403, "出库员不能查看检验报告")
    status, _, data = out.post("/api/inspection-reports", {"finished_lot_id": fl2["id"], "action": "draft"})
    check(status == 403, "出库员不能新建检验报告")
    status, _, data = out.put("/api/inspection-reports/%d" % r5_id, {"action": "sign", "items": full_items()})
    check(status == 403, "出库员不能编辑检验报告")
    status, _, data = out.post("/api/inspection-reports/%d/void" % r1_id, {})
    check(status == 403, "出库员不能作废报告")

    status, _, data = out.get("/api/orders")
    check(status == 200 and len(data) == 1, "出库员可查看出库单")
    status, _, data = out.get("/api/sales")
    check(status == 200, "出库员可查看出库单对应的销售记录")
    status, _, data = out.get("/api/production")
    check(status == 403, "出库员不能查看生产记录")
    status, _, data = out.get("/api/products")
    check(status == 403, "出库员不能查看产品资料")
    status, _, data = out.get("/api/raw/lots")
    check(status == 403, "出库员不能查看原粮批次")
    status, _, data = out.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 0.55}],
    })
    check(status == 403, "出库员不能保存生产记录")
    status, _, data = out.get("/api/users")
    check(status == 403, "出库员不能查看用户列表")
    status, _, data = out.post("/api/admin/clear-data", {"confirm": True})
    check(status == 403, "出库员不能清空业务数据")
    status, _, data = out.get("/api/export/inspection")
    check(status == 403, "出库员不能导出进货查验记录")
    status, _, data = out.get("/api/export/raw-grain-inspection")
    check(status == 403, "出库员不能导出稻谷检验报告")
    status, _, data = out.get("/api/raw-grain-inspections")
    check(status == 403, "出库员不能查看稻谷检验报告候选列表")
    status, _, data = out.get("/api/export/retention-ledger")
    check(status == 403, "出库员不能导出产品留样台账")
    status, _, data = out.post("/api/admin/settings", {"inspection_verifier": "越权"})
    check(status == 403, "出库员不能修改系统设置")
    # 出库员可保存出库单
    status, _, finished = out.get("/api/finished-lots?only_available=1")
    status, _, o2 = out.post("/api/orders", {
        "sales_region": "吉林省长春市", "customer_name": "出库员测试企业", "order_date": today,
        "items": [{"finished_lot_id": finished[0]["id"], "bags": 1, "unit_price": 10, "remark": ""}],
    })
    check(status == 200 and o2["order_no"].endswith("002"), "出库员可以保存出库单并生成单号 002")

    status, _, data = prod.post("/api/change-password", {"old_password": "123456", "new_password": "654321"})
    check(status == 200, "生产员修改本人密码成功")
    prod2 = Client()
    status, _, data = prod2.post("/api/login", {"username": "prod1", "password": "654321"})
    check(status == 200, "新密码可登录")
    status, _, data = prod2.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 0.55}],
    })
    check(status == 200 and data["batch_no"] == today + "-3", "生产员可保存生产记录并自动生成 -3 批次")
    p3_id = data["production_id"]
    p3_id_lot = data["finished_lot_id"]

    # ---------------- 导出 ----------------
    for path, label in [
        ("/api/orders/%d/export" % order_id, "单张出库单导出"),
        ("/api/export/production", "生产明细导出"),
        ("/api/export/sales", "销售记录导出"),
        ("/api/export/workbook", "合并导出全部"),
    ]:
        status, headers, content = admin.request("GET", path, raw=True)
        check(status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", ""), label + " 返回 xlsm")
        zf = zipfile.ZipFile(io.BytesIO(content))
        ct = zf.read("[Content_Types].xml").decode("utf-8")
        check("macroEnabled.main+xml" in ct, label + " 内容类型为无宏 xlsm")
    status, _, content = admin.request("GET", "/api/export/production", raw=True)
    prod_values = xlsx_cell_values(content)
    check(
        prod_values.get("A1") == "大米生产加工企业产品生产记录",
        "生产明细导出首行标题为大米生产加工企业产品生产记录",
    )
    status, _, content = admin.request("POST", "/api/export/combined", {"order_ids": [order_id]}, raw=True)
    check(status == 200 and content[:2] == b"PK", "勾选合并导出成功")

    # 产品留样台账：正常生产记录 1:1，留样人与保管人取系统全局配置
    status, _, saved_settings = admin.post("/api/admin/settings", {
        "retention_sampler": "李顺志", "retention_keeper": "许国庆",
    })
    check(status == 200 and saved_settings.get("ok"), "系统配置可保存留样人与保管人")
    status, headers, content = admin.request("GET", "/api/export/retention-ledger", raw=True)
    check(
        status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", "")
        and "产品留样台账" in urllib.parse.unquote(headers.get("content-disposition", "")),
        "产品留样台账导出返回无宏 xlsm 且文件名正确",
    )
    ret_names, ret_strings, _ = read_xlsx_parts(content)
    check(ret_names == ["生产明细", "产品留样台账"], "产品留样台账工作簿含生产明细与产品留样台账两张表")
    ret_values = xlsx_cell_values(content, "xl/worksheets/sheet2.xml")
    check(
        ret_values.get("A3") == today
        and ret_values.get("B3") == "测试五常大米（改名）"
        and ret_values.get("C3") == today + "-1"
        and ret_values.get("D3") == "1公斤"
        and ret_values.get("E3") == "留样室"
        and ret_values.get("F3") == r4["report_no"]
        and ret_values.get("G3") == "李顺志"
        and ret_values.get("H3") == "许国庆",
        "留样台账首行日期、产品、批次、固定数量地点、最新合格证号与人员匹配正确",
    )
    check(
        ret_values.get("C4") == today + "-2"
        and ret_values.get("F4") == r5["report_no"]
        and ret_values.get("C5") == today + "-3"
        and not ret_values.get("F5"),
        "留样台账按生产顺序取最新有效合格报告号，无有效报告留空",
    )
    check(
        "五常志盈米业产品留样台账" in "".join(ret_strings)
        and "留样日期" in "".join(ret_strings) and "保管人" in "".join(ret_strings),
        "留样台账保留模板标题与表头",
    )
    status, _, content = prod2.request("GET", "/api/export/retention-ledger", raw=True)
    check(status == 403, "生产员不能访问报表导出中的产品留样台账")

    # ---------------- 角色页面范围与报废申请审批 ----------------
    status, _, body = prod2.request("GET", "/dashboard", raw=True)
    check(status == 200 and "生产记录录入" in body.decode("utf-8"), "生产员访问看板被重定向到生产记录页")
    status, _, body = prod2.request("GET", "/records", raw=True)
    check(status == 200 and "生产记录录入" in body.decode("utf-8"), "生产员访问报表导出被重定向到生产记录页")
    status, _, body = out.request("GET", "/dashboard", raw=True)
    check(status == 200 and "新建出库单" in body.decode("utf-8"), "出库员访问看板被重定向到出库单页")
    status, _, body = out.request("GET", "/inspection", raw=True)
    check(status == 200 and "新建出库单" in body.decode("utf-8"), "出库员访问出厂检验中心被重定向到出库单页")

    # 已出库的生产记录直接拦截，不允许提交产品报废或录入错误申请
    status, _, shipped_order = admin.get("/api/orders/%d" % order_id)
    shipped_lot_id = (shipped_order.get("items") or [])[0]["finished_lot_id"]
    status, _, all_prods_before = admin.get("/api/production")
    shipped_prod = [x for x in all_prods_before if x.get("finished_lot_id") == shipped_lot_id][0]
    status, _, data = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": shipped_prod["id"], "reason": "已出库测试",
    })
    check(status == 400 and "有效出库单" in data.get("detail", "") and "已出库" in data.get("detail", ""),
          "已出库生产记录不能提交产品报废申请")
    status, _, data = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "void", "target_id": shipped_prod["id"], "reason": "已出库录错测试",
    })
    check(status == 400 and "有效出库单" in data.get("detail", "") and "已出库" in data.get("detail", ""),
          "已出库生产记录不能提交录入错误作废申请")

    status, _, req_p = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": p3_id, "reason": "生产报废审批测试",
    })
    check(status == 200 and req_p.get("status") == "待审批" and req_p.get("request_type") == "production"
          and req_p.get("request_type_label") == "生产记录报废"
          and abs(float(req_p.get("frozen_qty") or 0) - 1.0) < 1e-6,
          "生产员可提交生产记录报废申请并冻结库存")
    status, _, lots_after_req = admin.get("/api/finished-lots")
    p3_lot_after_req = [x for x in lots_after_req if x.get("id") == p3_id_lot][0]
    check(abs(float(p3_lot_after_req["qty_remaining"])) < 1e-6, "申请提交后成品库存立即扣冻为 0")
    status, _, data = admin.post("/api/orders", {
        "sales_region": "测试地区", "customer_name": "冻结拦截客户", "order_date": today,
        "items": [{"finished_lot_id": p3_id_lot, "bags": 1, "unit_price": 12.5}],
    })
    check(status == 400 and ("冻结" in data.get("detail", "") or "待检" in data.get("detail", "")),
          "冻结批次不能新建出库单")
    status, _, data = admin.post("/api/production/%d/scrap" % p3_id, {"reason": "绕过申请"})
    check(status == 400 and "待审批申请" in data.get("detail", ""), "有待审批申请时管理员直接报废被拦截")
    status, _, data = prod2.post("/api/scrap-requests", {
        "request_type": "production", "target_id": p3_id, "reason": "重复申请",
    })
    check(status == 400, "同一生产记录不能重复提交待审批报废申请")
    status, _, data = prod2.get("/api/scrap-requests")
    check(status == 403, "生产员不能查看全部报废申请")
    status, _, mine = prod2.get("/api/scrap-requests/mine")
    check(status == 200 and any(x.get("id") == req_p.get("id") for x in mine), "生产员可查看本人报废申请")
    status, _, data = out.post("/api/scrap-requests", {
        "request_type": "production", "target_id": p3_id, "reason": "越权申请",
    })
    check(status == 403, "出库员不能提交生产记录报废申请")
    status, _, detail = admin.get("/api/scrap-requests/%d" % req_p["id"])
    check(status == 200 and detail.get("target", {}).get("batch_no") == today + "-3"
          and detail.get("applicant_name") == "测试生产员"
          and detail.get("request_type_label") == "生产记录报废"
          and abs(float(detail.get("target", {}).get("frozen_qty") or 0) - 1.0) < 1e-6,
          "管理员可查看生产报废申请详情、冻结数量与申请记录")
    status, _, data = prod2.post("/api/scrap-requests/%d/approve" % req_p["id"], {})
    check(status == 403, "生产员不能审批报废申请")
    status, _, approved = admin.post("/api/scrap-requests/%d/approve" % req_p["id"], {})
    check(status == 200 and approved.get("request", {}).get("status") == "已批准"
          and approved.get("result", {}).get("business_status") == "已报废"
          and abs(float(approved.get("result", {}).get("scrapped_qty") or 0) - 1.0) < 1e-6
          and approved.get("result", {}).get("auto_voided_reports") == [],
          "管理员批准生产报废申请后按冻结库存执行生产报废")
    status, _, prods_after = prod2.get("/api/production")
    p3_row = [x for x in prods_after if x.get("id") == p3_id][0]
    check(p3_row.get("business_status") == "已报废", "批准后生产记录状态变为已报废")
    status, _, data = admin.post("/api/scrap-requests/%d/approve" % req_p["id"], {})
    check(status == 400, "已批准申请不能重复审批")

    # 有检验报告的产品报废：驳回解冻，再批准自动作废报告并扣除冻结库存
    status, _, p4 = prod2.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 0.55}],
        "auto_inspection_report": True,
    })
    check(status == 200 and p4.get("inspection_status") == "合格", "生产员可保存带自动合格报告的生产记录 p4")
    p4_id = p4["production_id"]
    p4_lot_id = p4["finished_lot_id"]
    status, _, prods_p4 = admin.get("/api/production")
    p4_row = [x for x in prods_p4 if x.get("id") == p4_id][0]
    p4_report_id = p4_row.get("latest_report_id")
    p4_report_no = p4_row.get("latest_report_no")
    status, _, raw_lots_before_p4 = admin.get("/api/raw/lots")
    raw_before_p4 = [x for x in raw_lots_before_p4 if x["id"] == lot_id][0]["qty_remaining"]
    status, _, req_p4 = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": p4_id, "reason": "有报告产品报废测试",
    })
    check(status == 200 and req_p4.get("request_type_label") == "生产记录报废"
          and abs(float(req_p4.get("frozen_qty") or 0) - 1.0) < 1e-6
          and len((req_p4.get("target") or {}).get("unvoided_report_nos") or []) >= 1,
          "有检验报告的产品报废申请提交成功并冻结库存")
    status, _, detail_p4 = admin.get("/api/scrap-requests/%d" % req_p4["id"])
    check(status == 200 and len(detail_p4.get("target", {}).get("unvoided_report_nos") or []) >= 1
          and abs(float(detail_p4.get("target", {}).get("frozen_qty") or 0) - 1.0) < 1e-6,
          "管理员详情显示冻结数量与待自动作废检验报告")
    status, _, avail_frozen_p4 = admin.get("/api/finished-lots?only_available=1")
    check(all(x["id"] != p4_lot_id for x in avail_frozen_p4), "冻结后的合格批次不出现在可出库候选")
    status, _, rejected_p4 = admin.post("/api/scrap-requests/%d/reject" % req_p4["id"], {"reason": "暂不报废"})
    check(status == 200 and rejected_p4.get("request", {}).get("status") == "已驳回"
          and abs(float(rejected_p4.get("restored_qty") or 0) - 1.0) < 1e-6,
          "管理员驳回生产申请并记录解冻数量")
    status, _, lots_restored_p4 = admin.get("/api/finished-lots")
    p4_lot_restored = [x for x in lots_restored_p4 if x["id"] == p4_lot_id][0]
    check(abs(float(p4_lot_restored["qty_remaining"]) - 1.0) < 1e-6, "驳回后冻结库存加回成品批次")
    status, _, rep_after_reject = admin.get("/api/inspection-reports/%d" % p4_report_id)
    rep_obj_reject = rep_after_reject.get("report") if isinstance(rep_after_reject, dict) and rep_after_reject.get("report") else rep_after_reject
    check(rep_obj_reject.get("report_status") == "已签发", "驳回后检验报告保持有效")
    status, _, req_p4b = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "scrap", "target_id": p4_id, "reason": "重新提交产品报废",
    })
    check(status == 200, "驳回后可重新提交产品报废申请")
    status, _, approved_p4 = admin.post("/api/scrap-requests/%d/approve" % req_p4b["id"], {})
    check(status == 200 and approved_p4.get("request", {}).get("status") == "已批准"
          and approved_p4.get("result", {}).get("business_status") == "已报废"
          and p4_report_no in (approved_p4.get("result", {}).get("auto_voided_reports") or [])
          and abs(float(approved_p4.get("result", {}).get("scrapped_qty") or 0) - 1.0) < 1e-6,
          "批准有报告的产品报废申请时自动作废检验报告并扣除冻结库存")
    status, _, rep_voided_p4 = admin.get("/api/inspection-reports/%d" % p4_report_id)
    rep_obj_void = rep_voided_p4.get("report") if isinstance(rep_voided_p4, dict) and rep_voided_p4.get("report") else rep_voided_p4
    check(rep_obj_void.get("report_status") == "已作废" and "自动作废" in (rep_obj_void.get("void_reason") or ""),
          "自动作废检验报告保留作废原因与状态")
    status, _, lots_done_p4 = admin.get("/api/finished-lots")
    p4_lot_done = [x for x in lots_done_p4 if x["id"] == p4_lot_id][0]
    check(p4_lot_done["lot_status"] == "已报废" and abs(float(p4_lot_done["qty_remaining"])) < 1e-6,
          "产品报废批准后成品批次已报废且库存为 0")
    status, _, raw_lots_after_p4 = admin.get("/api/raw/lots")
    check(abs([x for x in raw_lots_after_p4 if x["id"] == lot_id][0]["qty_remaining"] - raw_before_p4) < 1e-6,
          "产品报废批准后原粮不退回")

    # 录入错误申请：批准后自动作废报告并执行生产作废，退回原粮
    status, _, p5 = prod2.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 0.55}],
        "auto_inspection_report": True,
    })
    check(status == 200 and p5.get("inspection_status") == "合格", "生产员可保存带自动合格报告的生产记录 p5")
    p5_id = p5["production_id"]
    p5_lot_id = p5["finished_lot_id"]
    status, _, prods_p5 = admin.get("/api/production")
    p5_row = [x for x in prods_p5 if x.get("id") == p5_id][0]
    p5_report_id = p5_row.get("latest_report_id")
    p5_report_no = p5_row.get("latest_report_no")
    status, _, raw_lots_before_p5 = admin.get("/api/raw/lots")
    raw_before_p5 = [x for x in raw_lots_before_p5 if x["id"] == lot_id][0]["qty_remaining"]
    status, _, req_p5 = prod2.post("/api/scrap-requests", {
        "request_type": "production", "action": "void", "target_id": p5_id, "reason": "生产记录手误录错",
    })
    check(status == 200 and req_p5.get("request_type_label") == "录入错误作废"
          and abs(float(req_p5.get("frozen_qty") or 0) - 1.0) < 1e-6,
          "生产员可提交录入错误作废申请并冻结库存")
    status, _, lots_frozen_p5 = admin.get("/api/finished-lots")
    p5_lot_frozen = [x for x in lots_frozen_p5 if x["id"] == p5_lot_id][0]
    check(abs(float(p5_lot_frozen["qty_remaining"])) < 1e-6, "录入错误申请提交后成品库存扣冻为 0")
    status, _, approved_p5 = admin.post("/api/scrap-requests/%d/approve" % req_p5["id"], {})
    check(status == 200 and approved_p5.get("request", {}).get("status") == "已批准"
          and approved_p5.get("result", {}).get("business_status") == "已作废"
          and p5_report_no in (approved_p5.get("result", {}).get("auto_voided_reports") or []),
          "批准录入错误申请时自动作废检验报告并执行生产作废")
    status, _, raw_lots_after_p5 = admin.get("/api/raw/lots")
    raw_after_p5 = [x for x in raw_lots_after_p5 if x["id"] == lot_id][0]["qty_remaining"]
    check(raw_after_p5 > raw_before_p5 + 0.5, "录入错误作废批准后退回原粮")
    status, _, lots_done_p5 = admin.get("/api/finished-lots")
    p5_lot_done = [x for x in lots_done_p5 if x["id"] == p5_lot_id][0]
    check(p5_lot_done["lot_status"] == "已作废" and abs(float(p5_lot_done["qty_remaining"])) < 1e-6,
          "录入错误作废批准后成品批次已作废且库存为 0")
    status, _, rep_voided_p5 = admin.get("/api/inspection-reports/%d" % p5_report_id)
    rep_obj_p5 = rep_voided_p5.get("report") if isinstance(rep_voided_p5, dict) and rep_voided_p5.get("report") else rep_voided_p5
    check(rep_obj_p5.get("report_status") == "已作废", "录入错误作废批准后关联检验报告同步作废")

    status, _, req_rej = out.post("/api/scrap-requests", {
        "request_type": "order", "target_id": order_id, "reason": "出库单驳回测试",
    })
    check(status == 200 and req_rej.get("status") == "待审批", "出库员可提交出库单报废申请")
    status, _, rejected = admin.post("/api/scrap-requests/%d/reject" % req_rej["id"], {"reason": "资料不足"})
    check(status == 200 and rejected.get("request", {}).get("status") == "已驳回", "管理员可驳回报废申请")
    status, _, data = admin.post("/api/scrap-requests/%d/approve" % req_rej["id"], {})
    check(status == 400, "已驳回申请不能再次批准")

    status, _, req_o = out.post("/api/scrap-requests", {
        "request_type": "order", "target_id": o2["id"], "reason": "出库单报废审批测试",
    })
    check(status == 200 and req_o.get("status") == "待审批", "出库员可提交出库单报废申请")
    status, _, detail = admin.get("/api/scrap-requests/%d" % req_o["id"])
    check(status == 200 and detail.get("target", {}).get("order_no") == o2["order_no"]
          and len(detail.get("target", {}).get("items") or []) == 1,
          "管理员可查看出库单报废申请详情")
    status, _, data = prod2.post("/api/scrap-requests/%d/approve" % req_o["id"], {})
    check(status == 403, "生产员不能审批出库单报废申请")
    status, _, approved2 = admin.post("/api/scrap-requests/%d/approve" % req_o["id"], {})
    check(status == 200 and approved2.get("request", {}).get("status") == "已批准"
          and approved2.get("result", {}).get("voided") == 1,
          "管理员批准出库单报废申请后执行出库单作废流程")
    status, _, all_orders = admin.get("/api/orders")
    o2_row = [x for x in all_orders if x.get("id") == o2["id"]][0]
    check(int(o2_row.get("voided") or 0) == 1, "批准后出库单状态变为已作废")
    status, _, sales_after = admin.get("/api/sales")
    check(all(int(s.get("order_id") or 0) != o2["id"] for s in sales_after), "批准后出库单对应销售记录同步作废")
    status, _, reqs = admin.get("/api/scrap-requests")
    check(isinstance(reqs, list) and len(reqs) >= 6, "管理员可查看报废申请列表")

    status, _, html = admin.request("GET", "/print/%d" % order_id, raw=True)
    check(status == 200 and order["order_no"] in html.decode("utf-8") and "测试购货企业" in html.decode("utf-8"), "出库单网页打印页正常")

    status, _, html = admin.request("GET", "/print/inspection/%d" % r1_id, raw=True)
    report_html = html.decode("utf-8")
    check(
        status == 200 and "出厂检验报告" in report_html and r1_no in report_html
        and r1["product_name"] in report_html and "黄粒米" in report_html
        and "10kg" in report_html,
        "出厂检验报告网页打印页含标题、报告编号、规格与检验项目",
    )
    check(
        "负责人（批准人）" in report_html and "签发日期：" in report_html,
        "出厂检验报告打印页保留负责人与签发日期落款行",
    )
    check(
        "GB/T19266-2024" in report_html and "优质一等" in report_html
        and "2kg" in report_html and "检验依据" not in report_html,
        "出厂检验报告打印页使用完整执行标准、优质一等与固定抽样数量且无检验依据",
    )
    status, _, html = admin.request("GET", "/print/inspection/999999", raw=True)
    check(status == 404, "不存在的检验报告打印返回 404")

    status, headers, content = admin.request("GET", "/api/export/raw-ledger", raw=True)
    check(status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", ""), "原粮收购记录导出返回 xlsm")
    names, strings, _ = read_xlsx_parts(content)
    check(names == ["原粮记录"], "原粮收购记录工作簿包含工作表「原粮记录」")
    check(
        "大米生产加工企业原粮（原料）收购记录" in strings and "测试农户" in strings
        and "测试经手人" in strings and "稻花香2号" in strings,
        "原粮收购记录包含标题、品种、农户、经办人",
    )

    status, headers, content = admin.request("GET", "/api/export/inspection", raw=True)
    check(status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", ""), "进货查验记录导出返回 xlsm")
    names, strings, sheet1 = read_xlsx_parts(content)
    check(names == ["进货查验记录"], "进货查验记录工作簿包含工作表「进货查验记录」")
    check(
        "进货查验记录" in strings and "测试农户" in strings and "测试买受人" in strings
        and "许国庆" in strings and "李顺志" in strings and "同意入库✔" in strings,
        "进货查验记录包含标题、生产单位、采购员与固定签名",
    )

    # 报表导出页边距契约：清单可读，修改后导出生效，随后恢复默认值
    status, _, margin_data = admin.get("/api/report-margins")
    margin_items = margin_data.get("items") if isinstance(margin_data, dict) else []
    check(
        status == 200 and len(margin_items) >= 10
        and any(it.get("key") == "inspection" and abs(float(it.get("top", 0)) - 19.05) < 0.01
                and abs(float(it.get("left", 0)) - 17.78) < 0.01 for it in margin_items)
        and any(it.get("key") == "retention_ledger"
                and abs(float(it.get("top", 0)) - 19.05) < 0.01
                and abs(float(it.get("left", 0)) - 17.78) < 0.01 for it in margin_items),
        "报表导出页边距接口返回每个记录对应的默认页边距清单",
    )
    custom_margins = {"items": {"inspection": {"top": 12.7, "bottom": 12.7, "left": 25.4, "right": 25.4}}}
    status, _, saved_margins = admin.put("/api/report-margins", custom_margins)
    check(status == 200 and saved_margins.get("ok"), "管理员可保存报表导出页边距")
    status, _, custom_content = admin.request("GET", "/api/export/inspection", raw=True)
    _, _, custom_sheet_xml = read_xlsx_parts(custom_content)
    margin_tag = re.search(r"<pageMargins[^>]*/>", custom_sheet_xml)
    margin_attrs = dict(re.findall(r'(\w+)="([^"]+)"', margin_tag.group(0))) if margin_tag else {}
    check(
        status == 200
        and abs(float(margin_attrs.get("top", 0)) - 0.5) < 0.001
        and abs(float(margin_attrs.get("bottom", 0)) - 0.5) < 0.001
        and abs(float(margin_attrs.get("left", 0)) - 1.0) < 0.001
        and abs(float(margin_attrs.get("right", 0)) - 1.0) < 0.001,
        "进货查验记录导出使用报表导出页设置的页边距",
    )
    default_payload = {"items": {"inspection": {"top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78}}}
    status, _, _ = admin.put("/api/report-margins", default_payload)
    check(status == 200, "测试后恢复进货查验记录默认页边距")

    # 入库明细导出：14 列表头
    status, headers, content = admin.request("GET", "/api/export/inbound", raw=True)
    check(status == 200 and content[:2] == b"PK", "入库明细导出返回 xlsm")
    names, strings, _ = read_xlsx_parts(content)
    check("入库明细" in names, "入库明细工作簿含「入库明细」表")
    inbound_headers = ["入库时间", "品种", "姓名", "身份证号", "联系电话", "毛重（吨）", "皮重（吨）",
                       "净重（吨）", "单价（元）", "金额（元）", "负责人", "经手人", "地址", "采购员"]
    check(all(h in strings for h in inbound_headers), "入库明细 14 列表头齐全")

    # 稻谷检验报告：数据来源入库明细，一条入库明细一份
    status, _, raw_candidates = admin.get("/api/raw-grain-inspections")
    check(status == 200 and any(r.get("id") == inbound_ticket_id for r in raw_candidates),
          "稻谷检验报告候选列表包含未作废入库明细")
    raw_candidate = [r for r in raw_candidates if r.get("id") == inbound_ticket_id][0]
    check(raw_candidate.get("report_no", "").startswith("ZY-%s-" % today.replace("-", ""))
          and raw_candidate.get("report_no", "").endswith("-%03d" % inbound_ticket_id),
          "稻谷检验报告编号使用 ZY-入库日期-入库明细ID")
    status, headers, content = admin.request(
        "GET", "/api/export/raw-grain-inspection?ids=%d" % inbound_ticket_id, raw=True)
    check(status == 200 and content[:2] == b"PK"
          and "spreadsheetml.sheet" in headers.get("content-type", "")
          and "macroEnabled" not in headers.get("content-type", ""),
          "单条入库明细导出稻谷检验报告返回 xlsx")
    names, strings, raw_sheet_xml = read_xlsx_parts(content)
    cell_values = xlsx_cell_values(content)
    check(names == ["检验报告"], "单份稻谷检验报告工作表名为「检验报告」")
    check(
        cell_values.get("C2") == raw_candidate.get("variety_name")
        and cell_values.get("F2") == raw_candidate.get("report_no")
        and cell_values.get("C3") == "粳稻谷"
        and cell_values.get("F6", "").endswith(" t")
        and "检斤重量" not in "".join(strings)
        and "GB 1350-2025《稻谷》" in "".join(strings)
        and "2.0 kg" in "".join(strings)
        and cell_values.get("E9") == "正常"
        and cell_values.get("F9") == "符合"
        and "检验结论" in cell_values.get("A17", ""),
        "稻谷检验报告按入库明细替换数值且不显示检斤重量提示",
    )
    raw_ranges = {
        "E10": (0.1, 0.9), "E11": (13.0, 14.5), "E12": (77.0, 81.0),
        "E13": (55.0, 60.0), "E14": (0.0, 0.8), "E15": (0.0, 4.0), "E16": (0.0, 3.0),
    }
    check(all(lo <= float(cell_values.get(ref, "nan")) <= hi for ref, (lo, hi) in raw_ranges.items()),
          "稻谷检验报告序号 2 至 8 检验结果均在技术要求范围内")
    with zipfile.ZipFile(io.BytesIO(content)) as raw_zf:
        raw_wb_xml = raw_zf.read("xl/workbook.xml").decode("utf-8")
    check(
        "$A$1:$F$18" in raw_wb_xml
        and 'fitToWidth="1"' in raw_sheet_xml
        and 'fitToHeight="1"' in raw_sheet_xml
        and 'fitToPage="1"' in raw_sheet_xml,
        "稻谷检验报告打印区域到第 18 行并缩放为单页，避免导出空白页",
    )
    status, _, content_again = admin.request(
        "GET", "/api/export/raw-grain-inspection?ids=%d" % inbound_ticket_id, raw=True)
    values_again = xlsx_cell_values(content_again)
    check(status == 200 and all(values_again.get(ref) == cell_values.get(ref) for ref in raw_ranges),
          "同一入库明细重复导出稻谷检验报告检验结果保持一致")
    status, headers, content = admin.request("GET", "/api/export/raw-grain-inspection", raw=True)
    check(status == 200 and content[:2] == b"PK", "导出全部稻谷检验报告返回 xlsx")
    all_names, _, _ = read_xlsx_parts(content)
    check(len(all_names) >= 2 and all_names[0] == "检验报告_001" and all_names[1] == "检验报告_002",
          "导出全部稻谷检验报告按入库明细每条一个工作表")
    status, _, _ = admin.request("GET", "/api/export/raw-grain-inspection?ids=999999", raw=True)
    check(status == 404, "导出不存在的入库明细稻谷检验报告返回 404")
    status, _, _ = admin.request(
        "GET", "/api/export/raw-grain-inspection?start_date=2000-01-01&end_date=2000-01-02", raw=True)
    check(status == 400, "无符合条件入库明细时稻谷检验报告导出返回明确错误")

    # 单份出厂检验报告导出
    status, headers, content = admin.request("GET", "/api/inspection-reports/%d/export" % r1_id, raw=True)
    check(status == 200 and content[:2] == b"PK", "出厂检验报告导出返回 xlsm")
    names, strings, single_sheet_xml = read_xlsx_parts(content)
    check(
        "出厂检验报告" in names and "批准人" not in strings and "签发日期" not in strings
        and "检验依据" not in strings and "负责人：" in strings and "签发日期：" in strings
        and "10kg" in strings and "GB/T19266-2024" in strings
        and "优质一等" in strings and "2kg" in strings,
        "出厂检验报告导出删除中间批准人/签发日期/检验依据行，使用完整执行标准、优质一等、固定抽样数量并保留落款行",
    )
    heights = xlsx_row_heights(single_sheet_xml)
    check(
        all(abs(heights.get(r, 0) - 30.0) < 0.01 for r in range(3, 21)),
        "单份出厂检验报告第 3 至 20 行行高均为 30",
    )

    # 全部/勾选出厂检验报告汇总导出
    status, headers, content = admin.request("GET", "/api/export/inspection-reports", raw=True)
    check(status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", ""),
          "导出全部出厂检验报告返回 xlsm 汇总工作簿")
    names, strings, _ = read_xlsx_parts(content)
    check(
        r1_no in names and r5["report_no"] in names and r2["report_no"] not in names,
        "导出全部按报告编号分工作表且默认排除已作废报告",
    )
    zf_all = zipfile.ZipFile(io.BytesIO(content))
    all_sheet_xml = [zf_all.read(n).decode("utf-8") for n in zf_all.namelist()
                     if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
    check(
        all(all(abs(xlsx_row_heights(xml).get(r, 0) - 30.0) < 0.01 for r in range(3, 21))
            for xml in all_sheet_xml),
        "汇总工作簿每份报告第 3 至 20 行行高均为 30",
    )
    status, headers, content = admin.request(
        "GET", "/api/export/inspection-reports?ids=%d" % r1_id, raw=True)
    check(status == 200 and content[:2] == b"PK", "勾选单份报告汇总导出返回 xlsm")
    names, strings, _ = read_xlsx_parts(content)
    check(names == [r1_no] and r1_no in strings, "按 ids 导出只包含勾选报告")
    status, headers, content = admin.request(
        "GET", "/api/export/inspection-reports?q=NO_SUCH_REPORT_XYZ", raw=True)
    check(status == 400 and "没有符合条件" in content.decode("utf-8"),
          "没有符合条件的检验报告时返回明确提示")
    status, headers, content = admin.request(
        "GET", "/api/export/inspection-reports?status=已作废", raw=True)
    check(status == 200, "按已作废状态筛选导出正常")
    names, _, _ = read_xlsx_parts(content)
    check(set(names) == {r2["report_no"], p4_report_no, p5_report_no},
          "按状态筛选已作废时只导出作废报告，含随生产申请自动作废的报告")

    # 追溯导出：四表
    status, headers, content = admin.request("GET", "/api/trace/export?q=%s" % fl1["batch_no"], raw=True)
    check(status == 200 and content[:2] == b"PK", "批次追溯导出返回 xlsm")
    names, _, _ = read_xlsx_parts(content)
    check(names == ["原粮信息", "生产信息", "检验信息", "出库信息"], "追溯导出含四个工作表")

    # 监管台账：六表
    status, headers, content = admin.request("GET", "/api/export/regulatory", raw=True)
    check(status == 200 and content[:2] == b"PK" and "macroEnabled" in headers.get("content-type", ""), "合并监管台账导出返回 xlsm")
    names, strings, _ = read_xlsx_parts(content)
    check(names == ["原粮记录", "进货查验记录", "生产明细", "销售记录", "出厂检验报告", "批次追溯明细"],
          "合并监管台账包含六个工作表")

    # ---------------- 日志筛选与权限 ----------------
    status, _, logs = admin.get("/api/logs?action=出库单保存")
    check(status == 200 and all("出库单保存" in l["action"] for l in logs), "日志按操作类型筛选")
    status, _, logs = admin.get("/api/logs?username=admin")
    check(status == 200 and all(l["username"] == "admin" for l in logs), "日志按账号筛选")
    status, _, logs = admin.get("/api/logs?start_date=%s&end_date=%s" % (today, today))
    check(status == 200, "日志按日期区间筛选")
    status, _, data = prod.get("/api/logs")
    check(status == 403, "生产员不能查看操作日志")

    # ---------------- 备份与恢复 ----------------
    status, _, data = admin.post("/api/admin/backup")
    check(status == 200 and data["file"].startswith("zyerp_"), "管理员手动备份成功")
    status, _, data = admin.get("/api/admin/backups")
    check(status == 200 and "db" in data and isinstance(data["backups"], list), "备份列表返回 db 与 backups")
    backup_file = data["backups"][0]["name"]
    status, _, data = admin.post("/api/admin/restore", {"file": "不存在的备份.db"})
    check(status in (400, 404), "恢复不存在备份被拒绝")
    status, _, data = admin.post("/api/admin/restore", {"file": "../evil.db"})
    check(status == 400, "非法备份文件名被拒绝")
    status, _, data = admin.post("/api/admin/restore", {"file": backup_file})
    check(status == 200 and data["relogin_required"] is True, "真实备份恢复成功并要求重新登录")

    # 恢复后会话失效，用新客户端重新登录
    admin2 = Client()
    status, _, data = admin2.post("/api/login", {"username": "admin", "password": "admin123"})
    check(status == 200, "恢复备份后重新登录成功")

    status, _, data = admin2.post("/api/users/%d/reset-password" % prod_uid, {"new_password": "abc12345"})
    check(status == 200, "管理员重置生产员密码成功")
    prod3 = Client()
    status, _, data = prod3.post("/api/login", {"username": "prod1", "password": "abc12345"})
    check(status == 200, "重置后的密码可登录")

    # ---------------- 生产记录：按成品数量与投放比例分摊原粮 ----------------
    status, _, data = admin2.post("/api/raw/inbound", {
        "inbound_date": today, "variety_id": variety_id, "farmer_name": "比例测试一户",
        "gross_weight": 25.0, "tare_weight": 0.03, "unit_price": 5000.0,
    })
    check(status == 200, "比例测试原粮一入库成功")
    ratio_lot1 = data["raw_lot_id"]
    varieties = admin2.get("/api/raw-varieties")[2]
    v2 = [v for v in varieties if v["id"] != variety_id][0]
    status, _, data = admin2.post("/api/raw/inbound", {
        "inbound_date": today, "variety_id": v2["id"], "farmer_name": "比例测试二户",
        "gross_weight": 25.0, "tare_weight": 0.04, "unit_price": 5000.0,
    })
    check(status == 200, "比例测试原粮二入库成功")
    ratio_lot2 = data["raw_lot_id"]

    status, _, data = admin2.post("/api/production", {
        "product_id": product_id, "production_date": today, "batch_no": "比例测试-单",
        "finished_tons": 2.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": ratio_lot1, "ratio_percent": 90}],
    })
    check(status == 400 and "100%" in data.get("detail", ""), "单品种投放比例不是100%被拒绝")
    status, _, data = admin2.post("/api/production", {
        "product_id": product_id, "production_date": today, "batch_no": "比例测试-错",
        "finished_tons": 2.0,
        "usages": [
            {"raw_variety_id": variety_id, "raw_lot_id": ratio_lot1, "ratio_percent": 70},
            {"raw_variety_id": v2["id"], "raw_lot_id": ratio_lot2, "ratio_percent": 20},
        ],
    })
    check(status == 400 and "100%" in data.get("detail", ""), "双品种投放比例合计不等于100%被拒绝")

    status, _, p_single = admin2.post("/api/production", {
        "product_id": product_id, "production_date": today, "batch_no": "比例测试-单",
        "finished_tons": 2.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": ratio_lot1, "ratio_percent": 100}],
    })
    check(status == 200, "单品种按100%投放比例保存成功")
    exp_single = round(2.0 / yield_rate + 1e-9, 2)
    rows = admin2.get("/api/production")[2]
    r_single = [r for r in rows if r.get("batch_no") == "比例测试-单"][0]
    check(r_single["raw_ratio1"] == 100 and abs(r_single["raw_used1"] - exp_single) < 1e-6,
          "单品种扣减原粮 = 成品数量 ÷ 出米率")
    check(abs(r_single["usages"][0]["input_qty"] - 2.0) < 1e-6,
          "单品种成品分摊量为 2.00 吨")

    status, _, p_dual = admin2.post("/api/production", {
        "product_id": product_id, "production_date": today, "batch_no": "比例测试-双",
        "finished_tons": 2.0,
        "usages": [
            {"raw_variety_id": variety_id, "raw_lot_id": ratio_lot1, "ratio_percent": 70},
            {"raw_variety_id": v2["id"], "raw_lot_id": ratio_lot2, "ratio_percent": 30},
        ],
    })
    check(status == 200, "双品种按70%与30%投放比例保存成功")
    exp1 = round(2.0 * 0.7 / yield_rate + 1e-9, 2)
    exp2 = round(2.0 * 0.3 / float(v2["yield_rate"]) + 1e-9, 2)
    rows = admin2.get("/api/production")[2]
    r_dual = [r for r in rows if r.get("batch_no") == "比例测试-双"][0]
    check(r_dual["raw_ratio1"] == 70 and r_dual["raw_ratio2"] == 30,
          "双品种投放比例保存为 70% 与 30%")
    check(abs(r_dual["raw_used1"] - exp1) < 1e-6 and abs(r_dual["raw_used2"] - exp2) < 1e-6,
          "双品种原粮扣减分别按成品数量×比例÷出米率计算")
    check(abs(r_dual["usages"][0]["input_qty"] - 1.4) < 1e-6 and abs(r_dual["usages"][1]["input_qty"] - 0.6) < 1e-6,
          "双品种成品分摊量分别为 1.40 吨与 0.60 吨")

    # ---------------- 手机端仅录入 ----------------
    anon_mob = Client(user_agent=MOBILE_UA)
    status, _, body = anon_mob.request("GET", "/", raw=True)
    check(status == 200 and "loginForm" in body.decode("utf-8"), "未登录手机访问根地址进入登录页")
    status, _, body = anon_mob.request("GET", "/entry", raw=True)
    check(status == 200 and "loginForm" in body.decode("utf-8"), "未登录手机访问 /entry 进入登录页")

    mob = Client(user_agent=MOBILE_UA)
    status, _, data = mob.post("/api/login", {"username": "admin", "password": "admin123"})
    check(status == 200 and data["user"]["role"] == "管理员", "手机 UA 管理员登录成功")
    status, _, body = mob.request("GET", "/dashboard", raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问看板被重定向到原粮入库录入页")
    status, _, body = mob.request("GET", "/records", raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问报表导出被重定向到录入页")
    status, _, body = mob.request("GET", "/admin", raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问系统管理被重定向到录入页")
    status, _, body = mob.request("GET", "/print/%d" % order_id, raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问出库单打印页被重定向到录入页")
    status, _, body = mob.request("GET", "/print/inbound/%d" % inbound_ticket_id, raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问检斤单打印页被重定向到录入页")
    status, _, body = mob.request("GET", "/print/inspection/%d" % r1_id, raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问检验报告打印页被重定向到录入页")
    status, _, body = mob.request("GET", "/inspection", raw=True)
    check(status == 200 and "原粮检斤入库" in body.decode("utf-8"), "手机访问检验页被重定向到录入页")
    for path, label in [
        ("/api/dashboard", "看板接口"),
        ("/api/orders", "出库单列表接口"),
        ("/api/production", "生产记录列表接口"),
        ("/api/raw/inbound", "检斤入库列表接口"),
        ("/api/sales", "销售记录接口"),
        ("/api/export/sales", "销售记录导出接口"),
        ("/api/export/raw-ledger", "原粮收购记录导出接口"),
        ("/api/users", "用户列表接口"),
        ("/api/inspection-reports", "检验报告列表接口"),
        ("/api/inspection-reports/template", "检验报告模板接口"),
        ("/api/trace", "追溯检索接口"),
    ]:
        status, _, data = mob.get(path)
        check(status == 403 and "手机端仅支持录入" in str(data.get("detail", "")), "手机端禁止访问" + label)
    status, _, data = mob.get("/api/products")
    check(status == 200, "手机端录入所需的产品列表可读取")
    status, _, data = mob.get("/api/raw/lots?only_available=1")
    check(status == 200, "手机端录入所需的原粮批次可读取")
    status, _, finished = mob.get("/api/finished-lots?only_available=1")
    check(status == 200, "手机端出库录入所需的成品批次可读取")
    check(all(f["shippable"] in (True, False) for f in finished), "手机端批次含 shippable 标志")
    status, _, data = mob.post("/api/raw/inbound", dict(inbound_base, farmer_name="手机录入农户", gross_weight=3.0, tare_weight=0.05))
    check(status == 200 and data.get("ok"), "手机端管理员可保存原粮检斤入库")
    status, _, data = mob.get("/api/raw/inbound/used-tares?date=" + today)
    check(status == 200 and any(abs(float(x) - 0.05) < 1e-6 for x in data.get("tares", [])),
          "手机端可读取某日已用皮重（供拆车避重）")
    status, _, data = mob.get("/api/raw/inbound/used-tares?date=bad-date")
    check(status == 400, "手机端已用皮重接口拒绝非法日期")

    out_mob = Client(user_agent=MOBILE_UA)
    status, _, data = out_mob.post("/api/login", {"username": "out1", "password": "123456"})
    check(status == 200 and data["user"]["role"] == "出库员", "手机 UA 出库员登录成功")
    status, _, body = out_mob.request("GET", "/dashboard", raw=True)
    check(status == 200 and "新建出库单" in body.decode("utf-8"), "手机出库员访问看板被重定向到出库单录入页")
    status, _, body = out_mob.request("GET", "/production", raw=True)
    check(status == 200 and "新建出库单" in body.decode("utf-8"), "手机出库员访问生产记录被重定向到出库单录入页")
    status, _, data = out_mob.get("/api/orders")
    check(status == 403, "手机端禁止查看出库单列表")
    status, _, data = out_mob.get("/api/finished-lots?only_available=1")
    check(status == 200, "手机端出库录入所需的成品批次可读取")
    status, _, data = out_mob.post("/api/production", {
        "product_id": product_id, "production_date": today, "finished_tons": 1.0,
        "usages": [{"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 0.55}],
    })
    check(status == 403, "手机端出库员仍不能保存生产记录")

    # ---------------- 清空业务数据 ----------------
    status, _, data = admin2.post("/api/admin/clear-data", {"confirm": False})
    check(status == 400, "未确认时拒绝清空业务数据")
    status, _, data = admin2.post("/api/admin/clear-data", {"confirm": True})
    check(status == 200 and data["deleted"]["orders"] == 2, "管理员清空业务数据成功")
    check("inspection_reports" in data["deleted"] and "inspection_report_items" in data["deleted"], "清空计数含检验报告两张表")
    check(data["deleted"].get("scrap_requests") == 6, "清空计数含报废申请记录")
    for path, label in [
        ("/api/orders", "出库单"), ("/api/production", "生产记录"), ("/api/sales", "销售记录"),
        ("/api/raw/lots", "原粮批次"), ("/api/finished-lots", "成品批次"), ("/api/stock-ledger", "库存流水"),
        ("/api/raw/inbound", "检斤入库"),
    ]:
        status, _, rows = admin2.get(path)
        check(status == 200 and len(rows) == 0, "清空后 %s 为空" % label)
    status, _, reports = admin2.get("/api/inspection-reports")
    check(status == 200 and len(reports) == 0, "清空后检验报告为空")
    status, _, tr = admin2.get("/api/trace?q=")
    check(status == 200 and len(tr["chains"]) == 0, "清空后追溯结果为空")
    status, _, products = admin2.get("/api/products")
    check(any(p["name"] == "测试五常大米（改名）" for p in products), "清空业务数据后产品资料保留")

    # 页面路由
    for page in ["dashboard", "inbound", "production", "outbound", "inspection", "inventory", "records", "admin", "account"]:
        status, _, html = admin2.request("GET", "/" + page, raw=True)
        check(status == 200 and "app-header" in html.decode("utf-8"), "页面 /%s 可访问" % page)
    status, _, data = admin2.get("/api/dashboard")
    check(status == 200 and data["kpis"]["raw_stock"]["tons"] == 0
          and data["kpis"]["today_outbound"]["count"] == 0
          and data["recent_activity"] == [], "看板清空后数据归零")

    status, _, data = admin2.post("/api/logout")
    check(status == 200, "退出登录成功")
    status, _, data = admin2.get("/api/me")
    check(status == 401, "退出后 /api/me 返回 401")

    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
