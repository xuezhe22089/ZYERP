# -*- coding: utf-8 -*-
"""波次 0 基线测试 F：导出 / 打印 / 兼容性。

在未拆分基线上全部通过，作为拆分后的等价性对照。
- 使用 harness.RunningApp（临时副本 + 临时空库 + 随机端口），不触碰源码 data。
- 导出文件只做语义检查（响应头、ZIP 结构、openpyxl sheet 名、关键内容），不比较字节。
- 疑似缺陷只记录 info，不写失败断言。
"""
import ast
import io
import os
import sys
import traceback
import urllib.parse
import zipfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import ROOT, RunningApp

try:
    import openpyxl
except ImportError:  # pragma: no cover - venv38 已有 openpyxl
    openpyxl = None


XLSM_MEDIA = "application/vnd.ms-excel.sheet.macroEnabled.12"
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

FULL_DATA_SHEETS = [
    "数据汇总",
    "入库明细",
    "原粮收购记录",
    "进货查验记录",
    "生产明细",
    "出厂检验报告",
    "销售记录",
    "出库单明细",
    "原粮批次库存",
    "成品批次库存",
    "库存流水",
    "批次追溯明细",
    "产品资料",
    "原粮品种",
]


class Suite(object):
    def __init__(self):
        self.passed = 0
        self.failed = []

    def check(self, cond, label):
        if cond:
            self.passed += 1
            print("  [OK] " + label)
            return True
        self.failed.append(label)
        print("  [FAIL] " + label)
        raise AssertionError(label)

    def info(self, label):
        print("  [INFO] " + label)


def decoded_filename(headers):
    cd = headers.get("content-disposition", "")
    marker = "filename*=UTF-8''"
    if marker not in cd:
        return ""
    tail = cd.split(marker, 1)[1].split(";", 1)[0].strip()
    return urllib.parse.unquote(tail)


def sheet_text(wb, name, max_rows=120):
    ws = wb[name]
    parts = []
    for row in ws.iter_rows(min_row=1, max_row=max_rows, values_only=True):
        for value in row:
            if value is not None:
                parts.append(str(value))
    return "\n".join(parts)


def expect_download(
    suite,
    client,
    path,
    label,
    prefix,
    suffix=".xlsm",
    media=XLSM_MEDIA,
    method="GET",
    data=None,
    exact_sheets=None,
    required_sheets=None,
    content_checks=None,
):
    status, headers, body = client.request(method, path, data=data, raw=True)
    suite.check(status == 200, "%s 返回 200（实际 %s）" % (label, status))
    ct = headers.get("content-type", "")
    suite.check(
        ct.lower().startswith(media.lower()),
        "%s Content-Type 为 %s（实际 %s）" % (label, media, ct),
    )
    cd = headers.get("content-disposition", "")
    suite.check(
        "filename*=UTF-8''" in cd,
        "%s Content-Disposition 含 filename*=UTF-8''" % label,
    )
    fname = decoded_filename(headers)
    suite.check(
        bool(fname) and fname.startswith(prefix) and fname.endswith(suffix),
        "%s 中文文件名以 %s 开头、%s 结尾（实际 %s）" % (label, prefix, suffix, fname),
    )
    suite.check(
        headers.get("cache-control", "") == "no-store",
        "%s 带 Cache-Control: no-store" % label,
    )

    zf = zipfile.ZipFile(io.BytesIO(body))
    try:
        suite.check(zf.testzip() is None, "%s 是有效 ZIP" % label)
        names = zf.namelist()
        has_sheet = any(
            n.startswith("xl/worksheets/sheet") and n.endswith(".xml") for n in names
        )
        suite.check(
            "[Content_Types].xml" in names and "xl/workbook.xml" in names and has_sheet,
            "%s 包含工作簿 ZIP 结构" % label,
        )
    finally:
        zf.close()

    suite.check(openpyxl is not None, "openpyxl 可用")
    wb = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=False)
    try:
        sheetnames = list(wb.sheetnames)
        if exact_sheets is not None:
            suite.check(
                sheetnames == list(exact_sheets),
                "%s sheet 列表为 %s（实际 %s）" % (label, exact_sheets, sheetnames),
            )
        if required_sheets is not None:
            missing = [s for s in required_sheets if s not in sheetnames]
            suite.check(
                not missing,
                "%s 包含必需 sheet %s（实际 %s）" % (label, required_sheets, sheetnames),
            )
        for sheet_name, needles in content_checks or []:
            suite.check(sheet_name in sheetnames, "%s 存在 sheet「%s」" % (label, sheet_name))
            text = sheet_text(wb, sheet_name)
            for needle in needles:
                suite.check(
                    needle in text,
                    "%s「%s」含关键内容 %r" % (label, sheet_name, needle),
                )
    finally:
        wb.close()
    return sheetnames


def expect_error(suite, client, path, expected_status, needle, label):
    status, _, data = client.get(path)
    detail = data.get("detail", "") if isinstance(data, dict) else str(data)
    suite.check(
        status == expected_status and needle in detail,
        "%s 返回 %d 且提示含 %r（实际 %s / %s）"
        % (label, expected_status, needle, status, detail),
    )


def expect_html(suite, client, path, label, needles):
    status, headers, body = client.get(path, raw=True)
    suite.check(status == 200, "%s 返回 200（实际 %s）" % (label, status))
    ct = headers.get("content-type", "")
    suite.check("text/html" in ct.lower(), "%s Content-Type 为 HTML（实际 %s）" % (label, ct))
    text = body.decode("utf-8", "replace")
    for needle in needles:
        suite.check(needle in text, "%s 含关键内容 %r" % (label, needle))
    suite.check(
        headers.get("cache-control", "") == "no-store",
        "%s 带 Cache-Control: no-store" % label,
    )
    return text


def run_empty_exports(suite, client):
    print("\n== 空数据导出行为 ==")
    # 空库下可直接导出的接口：200 + 结构契约
    expect_download(
        suite, client, "/api/export/production", "空库 /api/export/production",
        prefix="生产明细_", exact_sheets=["生产明细"],
        content_checks=[("生产明细", ["大米生产加工企业产品生产记录"])],
    )
    expect_download(
        suite, client, "/api/export/sales", "空库 /api/export/sales",
        prefix="销售记录_", exact_sheets=["销售记录"],
        content_checks=[("销售记录", ["大米生产加工企业产品销售记录"])],
    )
    expect_download(
        suite, client, "/api/export/regulatory", "空库 /api/export/regulatory",
        prefix="监管台账_",
        required_sheets=["原粮记录", "进货查验记录", "生产明细", "销售记录"],
    )
    expect_download(
        suite, client, "/api/export/full-data", "空库 /api/export/full-data",
        prefix="全量数据_", exact_sheets=FULL_DATA_SHEETS,
        content_checks=[("数据汇总", ["数据汇总", "生成时间"])],
    )
    # 依赖业务数据、空库时按既有逻辑返回 400
    empty_400 = [
        ("/api/export/retention-ledger", "暂无可导出的正常生产记录", "空库 /api/export/retention-ledger"),
        ("/api/export/workbook", "还没有出库单", "空库 /api/export/workbook"),
        ("/api/export/raw-ledger", "还没有原粮入库记录", "空库 /api/export/raw-ledger"),
        ("/api/export/inbound", "还没有原粮入库明细", "空库 /api/export/inbound"),
        ("/api/export/inspection", "还没有原粮入库记录", "空库 /api/export/inspection"),
        (
            "/api/export/raw-grain-inspection",
            "还没有可导出的原粮入库明细",
            "空库 /api/export/raw-grain-inspection",
        ),
    ]
    for path, needle, label in empty_400:
        expect_error(suite, client, path, 400, needle, label)


def create_minimal_data(suite, admin):
    print("\n== 准备最小业务数据 ==")
    today = date.today().isoformat()

    status, _, varieties = admin.get("/api/raw-varieties")
    suite.check(
        status == 200 and isinstance(varieties, list) and len(varieties) > 0,
        "读取原粮品种列表",
    )
    variety = varieties[0]
    variety_id = variety["id"]
    variety_name = variety["name"]

    status, _, data = admin.post(
        "/api/products",
        {
            "name": "导出测试大米",
            "spec_kg": 10,
            "standard": "GB/T19266",
            "eagle_mark": True,
            "quality_grade": "一等",
        },
    )
    suite.check(status == 200 and data.get("ok"), "新增导出测试产品")
    status, _, products = admin.get("/api/products")
    product = [p for p in products if p["name"] == "导出测试大米"][0]
    product_id = product["id"]

    inbound_payload = {
        "inbound_date": today,
        "variety_id": variety_id,
        "farmer_name": "导出测试农户",
        "gross_weight": 10.0,
        "tare_weight": 0.02,
        "unit_price": 5000.0,
        "handler": "导出测试经手人",
        "buyer": "导出测试采购员",
    }
    status, _, ticket = admin.post("/api/raw/inbound", inbound_payload)
    suite.check(
        status == 200 and ticket.get("ticket_id") and ticket.get("raw_lot_id"),
        "原粮入库创建检斤单与批次",
    )
    ticket_id = ticket["ticket_id"]
    ticket_no = ticket["ticket_no"]
    lot_id = ticket["raw_lot_id"]

    status, _, production = admin.post(
        "/api/production",
        {
            "product_id": product_id,
            "production_date": today,
            "finished_tons": 2.0,
            "standard": "GB/T19266",
            "eagle_mark": True,
            "quality_grade": "一等",
            "quality_manager": "导出测试质检员",
            "remark": "导出测试生产",
            "usages": [
                {"raw_variety_id": variety_id, "raw_lot_id": lot_id, "input_qty": 1.0}
            ],
        },
    )
    suite.check(status == 200 and production.get("batch_no"), "生产记录创建成功")
    batch_no = production["batch_no"]

    status, _, finished_lots = admin.get("/api/finished-lots")
    matched = [f for f in finished_lots if f.get("batch_no") == batch_no]
    suite.check(len(matched) == 1, "找到生产生成的成品批次")
    finished_lot_id = matched[0]["id"]

    items = [
        {"line_no": i, "measured_value": "0.01", "conclusion": "合格"}
        for i in range(1, 13)
    ]
    status, _, report = admin.post(
        "/api/inspection-reports",
        {"finished_lot_id": finished_lot_id, "action": "sign", "items": items},
    )
    suite.check(
        status == 200 and report.get("id") and report.get("report_no"),
        "出厂检验报告签发成功",
    )
    report_id = report["id"]
    report_no = report["report_no"]

    order_payload = {
        "sales_region": "黑龙江省哈尔滨市",
        "customer_name": "导出测试客户",
        "contact": "导出测试联系人",
        "phone": "13800000000",
        "order_date": today,
        "handler": "导出测试经手人",
        "keeper": "导出测试保管员",
        "remark": "导出测试订单",
        "items": [
            {
                "finished_lot_id": finished_lot_id,
                "bags": 10,
                "unit_price": 12.5,
                "remark": "导出测试行",
            }
        ],
    }
    status, _, order = admin.post("/api/orders", order_payload)
    suite.check(status == 200 and order.get("id") and order.get("order_no"), "出库单创建成功")

    return {
        "today": today,
        "variety_id": variety_id,
        "variety_name": variety_name,
        "product_id": product_id,
        "product_name": "导出测试大米",
        "ticket_id": ticket_id,
        "ticket_no": ticket_no,
        "lot_id": lot_id,
        "batch_no": batch_no,
        "production_id": production["production_id"],
        "finished_lot_id": finished_lot_id,
        "report_id": report_id,
        "report_no": report_no,
        "order_id": order["id"],
        "order_no": order["order_no"],
    }


def run_populated_exports(suite, admin, d):
    print("\n== 有数据导出契约 ==")
    farmer = "导出测试农户"
    customer = "导出测试客户"
    product = d["product_name"]
    variety_name = d["variety_name"]

    expect_download(
        suite, admin, "/api/export/production", "/api/export/production",
        prefix="生产明细_", exact_sheets=["生产明细"],
        content_checks=[
            ("生产明细", ["大米生产加工企业产品生产记录", product, d["batch_no"]])
        ],
    )
    expect_download(
        suite, admin, "/api/export/retention-ledger", "/api/export/retention-ledger",
        prefix="产品留样台账_", exact_sheets=["生产明细", "产品留样台账"],
        content_checks=[
            ("生产明细", [product, d["batch_no"]]),
            ("产品留样台账", ["产品留样台账", product, d["batch_no"]]),
        ],
    )
    expect_download(
        suite, admin, "/api/export/sales", "/api/export/sales",
        prefix="销售记录_", exact_sheets=["销售记录"],
        content_checks=[
            ("销售记录", ["大米生产加工企业产品销售记录", product, customer])
        ],
    )
    expect_download(
        suite, admin, "/api/export/workbook", "/api/export/workbook",
        prefix="合并导出_全部_", exact_sheets=["生产明细", "销售记录", "出库单"],
        content_checks=[
            ("生产明细", [product]),
            ("销售记录", [customer]),
            ("出库单", ["销售地区", customer, product, "经手人：", "=IF("]),
        ],
    )
    expect_download(
        suite, admin, "/api/export/raw-ledger", "/api/export/raw-ledger",
        prefix="原粮收购记录_", exact_sheets=["原粮记录"],
        content_checks=[
            ("原粮记录", ["原粮（原料）收购记录", farmer, variety_name, "导出测试经手人"])
        ],
    )
    expect_download(
        suite, admin, "/api/export/inbound", "/api/export/inbound",
        prefix="入库明细_", exact_sheets=["入库明细"],
        content_checks=[
            (
                "入库明细",
                ["原粮（原料）入库明细", "入库时间", "净重（吨）", farmer, variety_name],
            )
        ],
    )
    expect_download(
        suite, admin, "/api/export/inspection", "/api/export/inspection",
        prefix="进货查验记录_", exact_sheets=["进货查验记录"],
        content_checks=[
            ("进货查验记录", ["进货查验记录", variety_name, farmer, "同意入库"])
        ],
    )
    expect_download(
        suite, admin, "/api/export/regulatory", "/api/export/regulatory",
        prefix="监管台账_",
        required_sheets=[
            "原粮记录",
            "进货查验记录",
            "生产明细",
            "销售记录",
            "出厂检验报告",
        ],
        content_checks=[
            ("原粮记录", [farmer]),
            ("生产明细", [product]),
            ("销售记录", [customer]),
            ("出厂检验报告", [d["report_no"]]),
        ],
    )
    expect_download(
        suite, admin, "/api/export/full-data", "/api/export/full-data",
        prefix="全量数据_", exact_sheets=FULL_DATA_SHEETS,
        content_checks=[
            ("数据汇总", ["数据汇总", "生产记录", "出库单"]),
            ("入库明细", [farmer]),
            ("原粮收购记录", [farmer]),
            ("生产明细", [product]),
            ("销售记录", [customer]),
            ("出库单明细", [d["order_no"], customer]),
            ("产品资料", [product]),
            ("原粮品种", [variety_name]),
        ],
    )
    # 单张出库单导出
    expect_download(
        suite, admin, "/api/orders/%d/export" % d["order_id"],
        "/api/orders/{id}/export",
        prefix="出库单_%s" % d["order_no"], exact_sheets=["出库单"],
        content_checks=[
            ("出库单", ["销售地区", customer, product, "经手人：", "=IF("])
        ],
    )
    # 合并导出（POST）
    expect_download(
        suite, admin, "/api/export/combined", "/api/export/combined",
        prefix="合并导出_", method="POST", data={"order_ids": [d["order_id"]]},
        exact_sheets=["生产明细", "销售记录", "出库单"],
        content_checks=[("出库单", [customer, product])],
    )
    # 出厂检验报告导出（GET）
    expect_download(
        suite, admin, "/api/inspection-reports/%d/export" % d["report_id"],
        "/api/inspection-reports/{id}/export",
        prefix="出厂检验报告_%s" % d["report_no"], exact_sheets=["出厂检验报告"],
        content_checks=[
            (
                "出厂检验报告",
                ["出厂检验报告", d["report_no"], product, d["batch_no"], "检验结论："],
            )
        ],
    )
    # 稻谷检验报告（xlsx 分支）
    expect_download(
        suite, admin,
        "/api/export/raw-grain-inspection?ids=%d" % d["ticket_id"],
        "/api/export/raw-grain-inspection",
        prefix="稻谷检验报告_", suffix=".xlsx", media=XLSX_MEDIA,
        exact_sheets=["检验报告"],
        content_checks=[
            (
                "检验报告",
                [
                    "稻谷检验报告",
                    variety_name,
                    "ZY-%s-%03d" % (d["today"].replace("-", ""), d["ticket_id"]),
                ],
            )
        ],
    )


def run_print_pages(suite, admin, d):
    print("\n== 打印 HTML 页面 ==")
    expect_html(
        suite, admin, "/print/%d" % d["order_id"], "/print/{order_id}",
        [
            "出库单",
            "（出库单）",
            d["order_no"],
            "导出测试客户",
            d["product_name"],
            "销售地区",
            "经手人：",
            "window.print",
        ],
    )
    autoprint_html = expect_html(
        suite, admin, "/print/%d?autoprint=1" % d["order_id"],
        "/print/{order_id}?autoprint=1",
        ["setTimeout", "window.print()"],
    )
    suite.check("出库单" in autoprint_html, "autoprint 页面仍为出库单")

    expect_html(
        suite, admin, "/print/inbound/%d" % d["ticket_id"],
        "/print/inbound/{ticket_id}",
        [
            "入库检斤单",
            d["ticket_no"],
            "导出测试农户",
            d["variety_name"],
            "data:image/png;base64,",
            "window.print",
        ],
    )
    expect_html(
        suite, admin, "/print/inspection/%d" % d["report_id"],
        "/print/inspection/{report_id}",
        [
            "出厂检验报告",
            d["report_no"],
            d["product_name"],
            d["batch_no"],
            "检验结论",
            "window.print",
        ],
    )
    expect_html(
        suite, admin, "/print/inspection-record/%d" % d["ticket_id"],
        "/print/inspection-record/{ticket_id}",
        [
            "进货查验记录",
            d["variety_name"],
            "导出测试农户",
            "同意入库",
            "window.print",
        ],
    )
    expect_html(
        suite, admin, "/print/production/%d" % d["production_id"],
        "/print/production/{record_id}",
        [
            "生产记录单",
            d["batch_no"],
            d["product_name"],
            "原粮领用",
            "扣减原粮",
            "导出测试质检员",
            "window.print",
        ],
    )


def run_screenshot_availability(suite, admin, d):
    print("\n== 检斤单截图可用性（仅记录） ==")
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        str(Path.home() / "AppData" / "Local" / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
    ]
    edge = None
    for candidate in candidates:
        if Path(candidate).exists():
            edge = candidate
            break
    if edge is None:
        suite.info("未找到 Microsoft Edge，跳过 /api/raw/inbound/{id}/screenshot 断言")
        return
    suite.info("检测到 Microsoft Edge：%s" % edge)
    try:
        status, headers, body = admin.get(
            "/api/raw/inbound/%d/screenshot" % d["ticket_id"], raw=True, timeout=60
        )
        is_png = body[:8] == b"\x89PNG\r\n\x1a\n"
        suite.info(
            "截图接口探测（不断言）：status=%s content-type=%s png=%s bytes=%d"
            % (status, headers.get("content-type", ""), is_png, len(body))
        )
        if status != 200 or not is_png:
            suite.info("截图接口未返回 PNG，疑似环境依赖或缺陷，已记录供审核")
    except Exception as exc:  # pragma: no cover - 仅记录
        suite.info("截图接口探测异常（不断言）：%r" % (exc,))


def run_static_compat(suite):
    print("\n== 模板与 Python 3.8 兼容性 ==")
    suite.info("当前解释器：%s" % sys.version.split()[0])
    templates = [
        "product_retention_ledger_template.xlsx",
        "raw_grain_inspection_report.xlsx",
    ]
    for name in templates:
        path = ROOT / "templates" / name
        suite.check(path.is_file(), "模板存在：templates/%s" % name)
        wb = openpyxl.load_workbook(str(path), read_only=True)
        try:
            suite.check(len(wb.sheetnames) >= 1, "模板可被 openpyxl 打开：%s（%s）" % (name, wb.sheetnames))
        finally:
            wb.close()

    export_py = ROOT / "excel_export.py"
    source = export_py.read_text(encoding="utf-8")
    try:
        compile(source, str(export_py), "exec")
        compiled = True
    except SyntaxError:
        compiled = False
    suite.check(compiled, "excel_export.py 在当前 Python 3.8 下可编译")
    try:
        ast.parse(source, filename="excel_export.py", mode="exec", feature_version=(3, 8))
        parsed = True
    except SyntaxError:
        parsed = False
    suite.check(parsed, "excel_export.py AST 按 Python 3.8 语法解析通过")

    banned = [
        ".removeprefix(",
        ".removesuffix(",
        "import zoneinfo",
        "from zoneinfo",
        "import graphlib",
        "from graphlib",
        "import tomllib",
        "from tomllib",
    ]
    for token in banned:
        suite.check(token not in source, "excel_export.py 未使用 Python 3.9+ 特性 %r" % token)


def main():
    suite = Suite()
    exit_code = 0
    try:
        with RunningApp() as app:
            print("临时副本：%s" % app.work)
            admin = app.admin_client()
            run_empty_exports(suite, admin)
            data = create_minimal_data(suite, admin)
            run_populated_exports(suite, admin, data)
            run_print_pages(suite, admin, data)
            run_screenshot_availability(suite, admin, data)
        run_static_compat(suite)
    except AssertionError:
        exit_code = 1
        print("\n失败的断言：" + suite.failed[-1] if suite.failed else "")
    except Exception:
        exit_code = 1
        traceback.print_exc()
    finally:
        print("\n" + "=" * 60)
        print(
            "test_exports_print 汇总：通过 %d 项，失败 %d 项"
            % (suite.passed, len(suite.failed))
        )
        for label in suite.failed:
            print("  FAILED: " + label)
        print("=" * 60)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
