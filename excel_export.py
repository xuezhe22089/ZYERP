import base64
import io
import re
import zipfile
from copy import copy
from datetime import datetime
from html import escape
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break

import database

RAW_INSPECTION_TEMPLATE = Path(__file__).resolve().parent / "templates" / "raw_grain_inspection_report.xlsx"
RETENTION_LEDGER_TEMPLATE = (
    Path(__file__).resolve().parent / "templates" / "product_retention_ledger_template.xlsx"
)
RAW_INSPECTION_STANDARD = "GB 1350-2025《稻谷》"
RAW_INSPECTION_CONCLUSION = (
    "检验结论：所检 8 项指标均符合 GB 1350-2025《稻谷》中粳稻谷的质量要求。"
    "符合商品稻谷收购、储存、运输、加工和销售的质量要求。"
)

# 报表导出页边距统一配置，单位毫米，按“上、下、左、右”对应 four 个边距。
REPORT_MARGIN_SPECS = (
    {"key": "full_data", "label": "全量数据完整导出", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "raw_ledger", "label": "原粮收购记录", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "inspection", "label": "进货查验记录", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "regulatory", "label": "监管台账合并", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "inbound", "label": "入库明细 14 列", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "raw_grain_inspection", "label": "稻谷检验报告", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "production", "label": "生产明细", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "retention_ledger", "label": "产品留样台账", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "sales", "label": "销售记录", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "workbook", "label": "出库单（单张 / 合并导出）", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "trace", "label": "批次追溯报告", "top": 19.05, "bottom": 19.05, "left": 17.78, "right": 17.78},
    {"key": "inspection_report", "label": "出厂检验报告", "top": 12.7, "bottom": 12.7, "left": 11.43, "right": 11.43},
)
REPORT_MARGIN_SIDES = ("top", "bottom", "left", "right")


def report_margin_setting_key(key, side):
    return "report_margin_%s_%s" % (key, side)


def report_margin_setting_keys():
    return [report_margin_setting_key(spec["key"], side)
            for spec in REPORT_MARGIN_SPECS for side in REPORT_MARGIN_SIDES]


def _report_margin_spec(key):
    for spec in REPORT_MARGIN_SPECS:
        if spec["key"] == key:
            return spec
    raise KeyError("未知报表页边距类型：%s" % key)


def _valid_margin_mm(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    if number < 0 or number > 50:
        return float(default)
    return round(number, 2)


def report_margin_items(settings=None):
    """返回报表导出页边距清单（毫米），供报表导出界面展示与修改。"""
    settings = settings or {}
    items = []
    for spec in REPORT_MARGIN_SPECS:
        item = {
            "key": spec["key"],
            "label": spec["label"],
            "defaults": dict((side, float(spec[side])) for side in REPORT_MARGIN_SIDES),
        }
        for side in REPORT_MARGIN_SIDES:
            default = spec[side]
            raw = settings.get(report_margin_setting_key(spec["key"], side), default)
            item[side] = _valid_margin_mm(raw, default)
        items.append(item)
    return items


def get_report_margins(settings, key):
    """读取指定报表的页边距并转换为 openpyxl 使用的英寸值。"""
    spec = _report_margin_spec(key)
    settings = settings or {}
    margins = {}
    for side in REPORT_MARGIN_SIDES:
        default = spec[side]
        raw = settings.get(report_margin_setting_key(key, side), default)
        margins[side] = _valid_margin_mm(raw, default) / 25.4
    return margins


def apply_workbook_margins(wb, margins):
    """按报表页边距设置统一覆盖工作簿内所有工作表的页边距（英寸）。"""
    if not margins:
        return
    for ws in wb.worksheets:
        for side in REPORT_MARGIN_SIDES:
            if side in margins and margins[side] is not None:
                setattr(ws.page_margins, side, float(margins[side]))

THIN = Side(style="thin", color="000000")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
CENTER_NW = Alignment(horizontal="center", vertical="center")
LEFT_CENTER = Alignment(horizontal="left", vertical="center")
FONT_SONG = "宋体"

OUTBOUND_WIDTHS = {
    "A": 15.109375,
    "B": 9.77734375,
    "C": 10.109375,
    "D": 13.0,
    "E": 13.109375,
    "F": 13.0,
    "G": 10.77734375,
}
OUTBOUND_BLOCK_ROWS = 15

XLSX_MAIN_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
XLSM_MAIN_CT = "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
XLSM_MEDIA_TYPE = "application/vnd.ms-excel.sheet.macroEnabled.12"

ALIGN_VCENTER = Alignment(vertical="center")
ALIGN_VCENTER_WRAP = Alignment(vertical="center", wrap_text=True)
_SONG_FONT_CACHE = {}


def _song_font(size, bold=False):
    key = (size, bool(bold))
    font = _SONG_FONT_CACHE.get(key)
    if font is None:
        font = Font(name=FONT_SONG, size=size, bold=bold)
        _SONG_FONT_CACHE[key] = font
    return font


def _style_array(ws, font=None, alignment=None, border=None, number_format=None):
    """生成可复用的单元格样式数组。

    openpyxl 逐格设置 font/alignment/border 会反复做样式注册与哈希，
    这里用脱离工作表的原型单元格生成一次 StyleArray，之后每格浅拷贝复用，
    输出样式与原写法一致。
    """
    proto = Cell(ws)
    if font is not None:
        proto.font = font
    if alignment is not None:
        proto.alignment = alignment
    if border is not None:
        proto.border = border
    if number_format is not None:
        proto.number_format = number_format
    return copy(proto._style)


def parse_excel_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d")
    except (ValueError, TypeError):
        return value or ""


def general_num(v):
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        f = float(v)
        if abs(f - round(f)) < 1e-9:
            return str(int(round(f)))
        return ("%.3f" % f).rstrip("0").rstrip(".")
    return str(v)


def weight_num(v):
    """重量展示统一两位小数；数据库与计算仍保留三位。"""
    if v is None or v == "":
        return ""
    try:
        return "%.2f" % float(v)
    except (TypeError, ValueError):
        return str(v)


def write_outbound_block(ws, order, start_row):
    base = start_row - 1
    f11 = Font(name=FONT_SONG, size=11)
    f11b = Font(name=FONT_SONG, size=11, bold=True)

    title_row = base + 1
    ws.merge_cells(start_row=title_row, start_column=1, end_row=title_row, end_column=7)
    ws.cell(row=title_row, column=1, value=order.get("company_name") or "五常市志盈米业有限公司（出库单）")
    ws.cell(row=title_row, column=1).font = Font(name=FONT_SONG, size=16, bold=True)
    ws.cell(row=title_row, column=1).alignment = CENTER_NW
    ws.row_dimensions[title_row].height = 20.4

    meta_row = base + 2
    meta = [
        (1, "销售地区", f11b, CENTER_NW),
        (2, order["sales_region"], f11, Alignment(vertical="center")),
        (3, "企业名称", f11b, Alignment(vertical="center")),
        (4, order["customer_name"], f11, Alignment(vertical="center")),
        (6, "日期", f11b, CENTER_NW),
    ]
    for col, value, font, align in meta:
        cell = ws.cell(row=meta_row, column=col, value=value)
        cell.font = font
        cell.alignment = align
    g2 = ws.cell(row=meta_row, column=7, value=parse_excel_date(order.get("order_date") or ""))
    g2.font = f11
    g2.alignment = CENTER_NW
    g2.number_format = "mm-dd-yy"
    ws.row_dimensions[meta_row].height = 18.0

    head_row = base + 3
    headers = ["产品名称", "单位（斤）", "数量（袋）", "重量（吨）", "单价（元/斤）", "金额（元）", "备注"]
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=head_row, column=idx, value=h)
        cell.font = f11b
        cell.alignment = CENTER_NW
        cell.border = BORDER
    ws.row_dimensions[head_row].height = 18.0

    items = order["items"]
    first_item_row = base + 4
    last_item_row = base + 11
    for i in range(8):
        r = base + 4 + i
        if i < len(items):
            it = items[i]
            ws.cell(row=r, column=1, value=it["product_name"])
            ws.cell(row=r, column=2, value=it["spec_jin"])
            ws.cell(row=r, column=3, value=it["bags"])
            ws.cell(row=r, column=5, value=it["unit_price"])
            ws.cell(row=r, column=7, value=it.get("remark") or None)
        ws.cell(row=r, column=4, value='=IF(OR($B%d="",$C%d=""),"",$B%d*$C%d/2000)' % (r, r, r, r))
        ws.cell(row=r, column=6, value='=IF(OR($B%d="",$C%d="",$E%d=""),"",$B%d*$C%d*$E%d)' % (r, r, r, r, r, r))
        for c in range(1, 8):
            cell = ws.cell(row=r, column=c)
            cell.font = f11
            cell.alignment = CENTER_NW
            cell.border = BORDER
            cell.number_format = "General"
        ws.row_dimensions[r].height = 18.0

    total_row = base + 12
    ws.cell(row=total_row, column=1, value="共计：")
    ws.cell(
        row=total_row,
        column=4,
        value='=IF(COUNT($D$%d:$D$%d)=0,"",SUM($D$%d:$D$%d))'
        % (first_item_row, last_item_row, first_item_row, last_item_row),
    )
    ws.cell(
        row=total_row,
        column=6,
        value='=IF(COUNT($F$%d:$F$%d)=0,"",SUM($F$%d:$F$%d))'
        % (first_item_row, last_item_row, first_item_row, last_item_row),
    )
    for c in range(1, 8):
        cell = ws.cell(row=total_row, column=c)
        cell.font = f11
        cell.alignment = CENTER_NW
        cell.border = BORDER
    ws.row_dimensions[total_row].height = 18.0

    sign_row = base + 13
    ws.cell(row=sign_row, column=1, value="经手人：").alignment = LEFT_CENTER
    ws.cell(row=sign_row, column=2, value=order.get("handler") or None).alignment = CENTER_NW
    ws.cell(row=sign_row, column=5, value="保管员：").alignment = CENTER_NW
    ws.cell(row=sign_row, column=6, value=order.get("keeper") or None).alignment = CENTER_NW
    for c in (1, 2, 5, 6):
        ws.cell(row=sign_row, column=c).font = f11
    ws.row_dimensions[sign_row].height = 18.0


def configure_outbound_sheet(ws, last_row, single=True):
    for col, w in OUTBOUND_WIDTHS.items():
        ws.column_dimensions[col].width = w
    ws.print_area = "A1:G%d" % last_row
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1 if single else 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def write_production_sheet(ws, rows):
    ws.title = "生产明细"
    widths = {
        "A": 8.0, "B": 20.0, "C": 16.0, "D": 16.0,
        "E": 14.0, "F": 11.0, "G": 16.0, "H": 14.0, "I": 11.0,
        "J": 13.0, "K": 16.0, "L": 10.0, "M": 11.0, "N": 12.0,
        "O": 14.0, "P": 18.0,
    }
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:P1")
    ws["A1"] = "大米生产加工企业产品生产记录"
    ws["A1"].font = Font(name=FONT_SONG, size=20, bold=True)
    ws["A1"].alignment = CENTER_NW
    ws.row_dimensions[1].height = 25.8

    headers = [
        "序号", "产品名称", "生产日期/批号", "原粮品种（1）", "批次（购进日期）\n", "数量（吨）",
        "原粮品种（2）", "批次（购进日期）\n", "数量（吨）", "是否印刷\n地标/鹰标", "执行标准",
        "质量\n等级", "规格（kg）", "成品\n总量\n（吨）", "质量负责人", "备注",
    ]
    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 57.6

    font_sizes = [11, 12, 12, 12, 12, 11, 12, 12, 11, 12, 11, 12, 11, 11, 12, 12]
    data_styles = {}
    r = 3
    for rec in rows:
        values = [
            rec.get("seq"),
            rec.get("product_name") or "",
            rec.get("batch_no") or "",
            rec.get("raw_variety1") or "",
            rec.get("raw_batch1") or "",
            rec.get("raw_used1"),
            rec.get("raw_variety2") or "",
            rec.get("raw_batch2") or "",
            rec.get("raw_used2"),
            rec.get("eagle_mark") or "否",
            rec.get("standard") or "",
            rec.get("quality_grade") or "",
            rec.get("spec_kg"),
            rec.get("finished_tons"),
            rec.get("quality_manager") or "",
            rec.get("remark") or "",
        ]
        for c, v in enumerate(values, start=1):
            fmt = "0.00" if c in (6, 9, 14) else "General"
            key = (c, fmt)
            style = data_styles.get(key)
            if style is None:
                style = _style_array(ws, font=_song_font(font_sizes[c - 1]), alignment=CENTER_NW,
                                     border=BORDER, number_format=fmt)
                data_styles[key] = style
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 15.6
        r += 1

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def write_sales_sheet(ws, rows):
    ws.title = "销售记录"
    # 列宽按内容定：序号收窄，产品/企业/地址/电话/备注等长文本列放宽，避免截断
    widths = {
        "A": 8.0, "B": 20.0, "C": 16.0, "D": 13.0,
        "E": 16.0, "F": 11.0, "G": 13.0, "H": 16.0,
        "I": 24.0, "J": 28.0, "K": 12.0, "L": 16.0, "M": 18.0,
    }
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:M1")
    ws["A1"] = "大米生产加工企业产品销售记录"
    ws["A1"].font = Font(name="方正小标宋简体", size=22, bold=False)
    ws["A1"].alignment = CENTER_NW
    ws.row_dimensions[1].height = 28.2

    ws.merge_cells("A2:A3")
    ws.merge_cells("B2:B3")
    ws.merge_cells("C2:C3")
    ws.merge_cells("D2:D3")
    ws.merge_cells("E2:E3")
    ws.merge_cells("F2:F3")
    ws.merge_cells("G2:G3")
    ws.merge_cells("H2:L2")
    ws.merge_cells("M2:M3")

    ws["A2"] = "序号"
    ws["B2"] = "产品名称"
    ws["C2"] = "生产日期/生产批次"
    ws["D2"] = "是否印刷\n地标/鹰标"
    ws["E2"] = "执行标准"
    ws["F2"] = "规格（斤）"
    ws["G2"] = "销售数量(件）"
    ws["H2"] = "销售去向"
    ws["H3"] = "销售地区\n（省）"
    ws["I3"] = "企业名称"
    ws["J3"] = "地  址"
    ws["K3"] = "联系人"
    ws["L3"] = "联系电话"
    ws["M2"] = "备注"
    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for r in (2, 3):
        for c in range(1, 14):
            cell = ws.cell(row=r, column=c)
            cell._style = copy(head_style)
    ws.row_dimensions[2].height = 28.8
    ws.row_dimensions[3].height = 28.8

    font_sizes = [11, 12, 12, 12, 11, 11, 11, 12, 11, 11, 11, 11, 11]
    last_order_no = None
    data_styles = {}
    r = 4
    for rec in rows:
        seq_val = rec["seq"] if rec["order_no"] != last_order_no else None
        last_order_no = rec["order_no"]
        values = [
            seq_val,
            rec["product_name"],
            rec.get("batch_no") or "",
            rec["eagle_mark"],
            rec["standard"],
            rec["spec_jin"],
            rec["bags"],
            rec["sales_region"],
            rec["customer_name"],
            rec.get("address") or None,
            rec.get("contact") or None,
            rec.get("phone") or None,
            rec.get("remark") or None,
        ]
        for c, v in enumerate(values, start=1):
            style = data_styles.get(c)
            if style is None:
                style = _style_array(ws, font=_song_font(font_sizes[c - 1]), alignment=CENTER_NW,
                                     border=BORDER, number_format="General")
                data_styles[c] = style
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 15.6
        r += 1

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def _iso_to_datetime(value):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d")
    except (ValueError, TypeError):
        return value or ""


def _cn_date(value):
    dt = _iso_to_datetime(value)
    if isinstance(dt, datetime):
        return "%d年%02d月%02d日" % (dt.year, dt.month, dt.day)
    return value or ""


def _compact_date(value):
    dt = _iso_to_datetime(value)
    if isinstance(dt, datetime):
        return dt.strftime("%Y%m%d")
    return "日期错误"


_BOX_BORDERS = {}


def _box_border(top, bottom, left, right):
    key = (bool(top), bool(bottom), bool(left), bool(right))
    border = _BOX_BORDERS.get(key)
    if border is None:
        border = Border(
            left=THIN if left else None,
            right=THIN if right else None,
            top=THIN if top else None,
            bottom=THIN if bottom else None,
        )
        _BOX_BORDERS[key] = border
    return border


def _box_borders(ws, top, bottom, left=1, right=6):
    for r in range(top, bottom + 1):
        for c in range(left, right + 1):
            # 内部无边框格保持默认空边框，无需逐格做样式注册
            is_edge = (r == top or r == bottom or c == left or c == right)
            if is_edge:
                ws.cell(row=r, column=c).border = _box_border(
                    r == top, r == bottom, c == left, c == right)
    return


def write_raw_ledger_sheet(ws, rows):
    ws.title = "原粮记录"
    widths = {"A": 4.0, "B": 10.8867, "C": 11.4414, "D": 22.7773, "E": 27.6641,
              "F": 19.4414, "G": 12.7773, "H": 7.7773, "I": 7.2188, "J": 6.1094}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    ws.merge_cells("A1:I1")
    ws["A1"] = "大米生产加工企业原粮（原料）收购记录"
    ws["A1"].font = Font(name=FONT_SONG, size=20, bold=True)
    ws["A1"].alignment = CENTER_NW
    ws.row_dimensions[1].height = 25.8

    headers = [
        "序号", "水稻（大米）品种", "收购日期\n（生产日期）\n", "农户姓名\n（厂址）\n",
        "住址", "身份证号", "农户联系电话", "数量\n（吨）", "经办人", "备注",
    ]
    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.cell(row=2, column=6).number_format = "@"
    ws.row_dimensions[2].height = 57.6

    col_formats = {1: "0", 3: "yyyy-mm-dd", 6: "@", 7: "@", 8: "0.00"}
    data_styles = {}
    r = 3
    for item in rows:
        values = [
            item.get("seq"),
            item.get("variety_name") or "",
            _iso_to_datetime(item.get("inbound_date")),
            item.get("farmer_name") or "",
            item.get("address") or "",
            item.get("id_card") or "",
            item.get("phone") or "",
            item.get("net_weight"),
            item.get("handler") or "",
            item.get("remark") or "",
        ]
        for c, v in enumerate(values, start=1):
            style = data_styles.get(c)
            if style is None:
                style = _style_array(ws, font=_song_font(11), alignment=ALIGN_VCENTER,
                                     border=BORDER, number_format=col_formats.get(c, "General"))
                data_styles[c] = style
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 13.5
        r += 1

    last_row = max(r - 1, 2)
    ws.freeze_panes = "A3"
    ws.print_area = "A1:J%d" % last_row
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def build_raw_ledger_xlsx(rows, margins=None):
    wb = Workbook()
    ws = wb.active
    write_raw_ledger_sheet(ws, rows)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def write_inspection_block(ws, start_row, rec, settings, style_cache=None):
    base = start_row - 1
    style_cache = {} if style_cache is None else style_cache
    merges = [
        (base + 1, 1, base + 1, 6),
        (base +2, 1, base + 2, 6),
        (base + 6, 1, base + 6, 6),
        (base + 13, 1, base + 13, 6),
        (base + 25, 1, base + 25, 2),
    ]
    for r1, c1, r2, c2 in merges:
        ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)

    f_base = _song_font(11)
    f_small = _song_font(10)
    f_label = _song_font(10)
    f12 = _song_font(12)
    f12b = _song_font(12, True)
    f11b = _song_font(11, True)
    f10b = _song_font(10, True)
    ALIGN_CENTER_TOP = Alignment(horizontal="center", vertical="top")
    RIGHT_CENTER = Alignment(horizontal="right", vertical="center")
    CENTER_PLAIN = Alignment(horizontal="center", vertical="center")

    def _style(font, align):
        key = (id(font), id(align))
        style = style_cache.get(key)
        if style is None:
            style = _style_array(ws, font=font, alignment=align)
            style_cache[key] = style
        return style

    values = [
        (1, 1, "进货查验记录", _song_font(20, True), CENTER_PLAIN),
        (2, 1, "（含原粮、食品相关产品）", _song_font(16), ALIGN_CENTER_TOP),
        (3, 1, "产品名称", f_label, CENTER_NW),
        (3, 2, rec.get("variety_name") or "", f_base, CENTER_NW),
        (3, 4, "批次（生产日期）", f_label, CENTER_NW),
        (3, 5, _compact_date(rec.get("inbound_date")), f_base, CENTER_NW),
        (4, 1, "生产单位", f_label, CENTER_NW),
        (4, 2, rec.get("farmer_name") or "", f_base, CENTER_NW),
        (4, 4, "供货单位", f_label, CENTER_NW),
        (4, 5, rec.get("address") or "", f_small, ALIGN_VCENTER_WRAP),
        (5, 1, "规格型号", f_label, CENTER_NW),
        (5, 2, rec.get("variety_name") or "", f_base, CENTER_NW),
        (5, 3, "到货数量（吨）", _song_font(11), CENTER_NW),
        (5, 4, rec.get("net_weight"), f_base, CENTER_NW),
        (5, 5, "采购员", f12, CENTER_NW),
        (5, 6, rec.get("buyer") or settings.get("inspection_buyer") or settings.get("default_buyer") or "李明", f_base, CENTER_NW),
        (6, 1, "1、产品合格证明文件验证情况（附合格证明）", f_label, LEFT_CENTER),
        (7, 2, "附农户信息", f12b, LEFT_CENTER),
        (10, 1, "验证人员：  ", f12, LEFT_CENTER),
        (10, 2, settings.get("inspection_verifier") or settings.get("default_quality_manager") or "许国庆", f12, CENTER_NW),
        (11, 4, _cn_date(rec.get("inbound_date")), f_base, RIGHT_CENTER),
        (13, 1, "2、检验项目及检验结果（附检验报告单）", f_label, LEFT_CENTER),
        (15, 2, "合格", f11b, CENTER_NW),
        (17, 1, "检验人员 ：  ", f12, LEFT_CENTER),
        (17, 2, settings.get("inspection_inspector") or settings.get("default_keeper") or "李顺志", f12, CENTER_NW),
        (18, 4, _cn_date(rec.get("inbound_date")), f_base, RIGHT_CENTER),
        (20, 1, "判定：", f_base, CENTER_NW),
        (20, 2, "经检验", f10b, LEFT_CENTER),
        (22, 1, "合格", f12b, CENTER_NW),
        (22, 2, "同意入库✔", f12, CENTER_NW),
        (22, 3, "不合格  □", f12, CENTER_NW),
        (24, 1, "质量负责（食品安全员/总监）人批准：   ", f_small, LEFT_CENTER),
        (24, 4, settings.get("inspection_approver") or settings.get("default_quality_manager") or "许国庆", f_base, CENTER_NW),
        (25, 4, _cn_date(rec.get("inbound_date")), f_base, RIGHT_CENTER),
    ]
    for r_off, c, value, font, align in values:
        cell = ws.cell(row=base + r_off, column=c, value=value)
        cell._style = copy(_style(font, align))
    ws.cell(row=base + 5, column=4).number_format = "0.00"

    # 数据区 A3:F5 全网格边框
    for r in range(base + 3, base + 6):
        for c in range(1, 7):
            ws.cell(row=r, column=c).border = BORDER
    # 三个大框只画外框，与原模板一致
    _box_borders(ws, base + 6, base + 12)
    _box_borders(ws, base + 13, base + 19)
    _box_borders(ws, base + 20, base + 26)

    for i in range(1, 27):
        ws.row_dimensions[base + i].height = 27.9


def write_inspection_sheet(ws, records, settings=None):
    settings = settings or {}
    ws.title = "进货查验记录"
    widths = {"A": 13.78, "B": 9.0, "C": 15.0, "D": 17.78, "E": 14.78, "F": 10.22}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    block_height = 26
    gap = 2
    start_row = 1
    last_row = block_height
    style_cache = {}
    for idx, rec in enumerate(records):
        write_inspection_block(ws, start_row, rec, settings, style_cache=style_cache)
        end_row = start_row + block_height - 1
        last_row = end_row
        if idx < len(records) - 1:
            ws.row_breaks.append(Break(id=end_row))
        start_row = end_row + gap + 1

    ws.print_area = "A1:F%d" % last_row
    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    # 多条记录时手动分页符才能按“每张一页”生效：fitToHeight 必须为 0（高度自动）
    ws.page_setup.fitToHeight = 1 if len(records) <= 1 else 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def build_inspection_xlsx(records, settings=None, margins=None):
    wb = Workbook()
    ws = wb.active
    write_inspection_sheet(ws, records, settings or {})
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_regulatory_xlsx(raw_rows, inspection_records, production_rows, sales_rows, settings=None,
                          reports=None, trace_rows=None, margins=None):
    wb = Workbook()
    ws_raw = wb.active
    write_raw_ledger_sheet(ws_raw, raw_rows)
    ws_insp = wb.create_sheet()
    write_inspection_sheet(ws_insp, inspection_records, settings or {})
    ws_prod = wb.create_sheet()
    write_production_sheet(ws_prod, production_rows)
    ws_sales = wb.create_sheet()
    write_sales_sheet(ws_sales, sales_rows)
    if reports:
        ws_rep = wb.create_sheet()
        write_regulatory_report_sheet(ws_rep, reports)
    if trace_rows:
        ws_trace = wb.create_sheet()
        write_regulatory_trace_sheet(ws_trace, trace_rows)
    apply_workbook_margins(wb, margins)
    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_outbound_xlsx(order, margins=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "出库单"
    write_outbound_block(ws, order, 1)
    configure_outbound_sheet(ws, 13, single=True)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_production_xlsx(rows, margins=None):
    wb = Workbook()
    ws = wb.active
    write_production_sheet(ws, rows)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _copy_retention_row_style(ws, src_row, dst_row):
    for col in range(1, 9):
        src = ws.cell(row=src_row, column=col)
        dst = ws.cell(row=dst_row, column=col)
        if src.has_style:
            dst._style = copy(src._style)
    height = ws.row_dimensions[src_row].height
    if height is not None:
        ws.row_dimensions[dst_row].height = height


def build_retention_ledger_xlsx(
    rows, settings=None, production_margins=None, retention_margins=None
):
    """产品留样台账：生产明细 + 产品留样台账两张表，按正常生产记录 1:1 生成。"""
    settings = settings or {}
    wb = load_workbook(RETENTION_LEDGER_TEMPLATE)
    ws_ret = wb["产品留样台账"]
    ws_prod = wb.create_sheet("生产明细", 0)
    write_production_sheet(ws_prod, rows)

    data_rows = list(rows or [])
    last_row = 2 + len(data_rows)
    current_max = max(ws_ret.max_row, 33)
    if last_row > current_max:
        for row_idx in range(current_max + 1, last_row + 1):
            _copy_retention_row_style(ws_ret, 3, row_idx)

    sampler = settings.get("retention_sampler") or ""
    keeper = settings.get("retention_keeper") or ""
    for idx, rec in enumerate(data_rows):
        row_idx = 3 + idx
        values = [
            rec.get("production_date") or "",
            rec.get("product_name") or "",
            rec.get("batch_no") or "",
            "1公斤",
            "留样室",
            rec.get("inspection_cert_no") or "",
            sampler,
            keeper,
        ]
        for col, value in enumerate(values, start=1):
            ws_ret.cell(row=row_idx, column=col, value=value)

    if production_margins:
        for side in REPORT_MARGIN_SIDES:
            if side in production_margins and production_margins[side] is not None:
                setattr(ws_prod.page_margins, side, float(production_margins[side]))
    if retention_margins:
        for side in REPORT_MARGIN_SIDES:
            if side in retention_margins and retention_margins[side] is not None:
                setattr(ws_ret.page_margins, side, float(retention_margins[side]))
    wb.active = 0
    ws_prod.sheet_view.tabSelected = True
    ws_ret.sheet_view.tabSelected = False

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_sales_xlsx(rows, margins=None):
    wb = Workbook()
    ws = wb.active
    write_sales_sheet(ws, rows)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_combined_xlsx(orders, production_rows, sales_rows, margins=None):
    wb = Workbook()
    ws_prod = wb.active
    write_production_sheet(ws_prod, production_rows)
    ws_sales = wb.create_sheet()
    write_sales_sheet(ws_sales, sales_rows)
    ws_out = wb.create_sheet()
    ws_out.title = "出库单"

    start_row = 1
    for idx, order in enumerate(orders):
        if idx > 0:
            ws_out.row_breaks.append(Break(id=start_row - 1))
        write_outbound_block(ws_out, order, start_row)
        start_row += OUTBOUND_BLOCK_ROWS
    last_row = start_row - 3
    configure_outbound_sheet(ws_out, last_row, single=(len(orders) == 1))
    apply_workbook_margins(wb, margins)
    wb.active = 1

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ----------------------------- 入库明细 14 列 -----------------------------


def write_inbound_detail_sheet(ws, rows):
    ws.title = "入库明细"
    headers = [
        "入库时间", "品种", "姓名", "身份证号", "联系电话", "毛重（吨）", "皮重（吨）",
        "净重（吨）", "单价（元）", "金额（元）", "负责人", "经手人", "地址", "采购员",
    ]
    widths = [13.0, 16.0, 12.0, 21.0, 16.0, 11.0, 11.0, 11.0, 12.0, 14.0, 12.0, 12.0, 28.0, 12.0]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = w

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=14)
    ws["A1"] = "原粮（原料）入库明细"
    ws["A1"].font = Font(name=FONT_SONG, size=16, bold=True)
    ws["A1"].alignment = CENTER_NW
    ws.row_dimensions[1].height = 25.8

    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 28.8

    col_formats = {1: "yyyy-mm-dd", 4: "@", 5: "@", 6: "0.00", 7: "0.00", 8: "0.00", 9: "0.00", 10: "0.00"}
    data_styles = {}
    r = 3
    for item in rows:
        values = [
            item.get("inbound_date") or "",
            item.get("variety_name") or "",
            item.get("farmer_name") or "",
            item.get("id_card") or "",
            item.get("phone") or "",
            item.get("gross_weight"),
            item.get("tare_weight"),
            item.get("net_weight"),
            item.get("unit_price"),
            item.get("amount"),
            item.get("manager") or "",
            item.get("handler") or "",
            item.get("address") or "",
            item.get("buyer") or "",
        ]
        for c, v in enumerate(values, start=1):
            style = data_styles.get(c)
            if style is None:
                style = _style_array(ws, font=_song_font(11), alignment=CENTER_NW,
                                     border=BORDER, number_format=col_formats.get(c, "General"))
                data_styles[c] = style
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 15.6
        r += 1

    ws.freeze_panes = "A3"
    ws.print_area = "A1:N%d" % max(r - 1, 2)
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def build_inbound_detail_xlsx(rows, margins=None):
    wb = Workbook()
    ws = wb.active
    write_inbound_detail_sheet(ws, rows)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ----------------------------- 出厂检验报告 -----------------------------


def _fmt_spec_kg(value):
    """规格型号输出：整数不带小数，并统一带 kg 单位。"""
    if value is None or value == "":
        return ""
    try:
        num = float(value)
        if abs(num - round(num)) < 1e-9:
            return "%dkg" % int(round(num))
        return ("%g" % num) + "kg"
    except (TypeError, ValueError):
        text = str(value).strip()
        return text if text.lower().endswith("kg") else text + "kg"


def _report_standard_grade(report):
    base_standard = (report.get("standard") or "").strip()
    full_standard = database.standard_full_name(base_standard, report.get("inspection_basis") or "")
    grade = (report.get("quality_grade") or "").strip() or database.default_quality_grade_for_standard(full_standard)
    return full_standard, grade


def _write_inspection_report_sheet(ws, report, items, settings=None):
    """把一份出厂检验报告写入指定工作表，供单份和汇总导出共用。"""
    settings = settings or {}
    report = dict(report or {})
    company = settings.get("company_name") or "五常市志盈米业有限公司"
    full_standard, quality_grade = _report_standard_grade(report)

    widths = [8.0, 22.0, 10.0, 20.0, 14.0, 14.0]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = w

    f_base = _song_font(10)
    f_label = _song_font(10, True)
    f_head = _song_font(16, True)
    title_style = _style_array(ws, font=f_head, alignment=CENTER_NW)
    label_style = _style_array(ws, font=f_label, alignment=CENTER_NW, border=BORDER)
    value_style = _style_array(ws, font=f_base, alignment=CENTER_NW, border=BORDER)
    head_style = _style_array(ws, font=f_label, alignment=CENTER, border=BORDER)
    body_style = _style_array(ws, font=f_base, alignment=CENTER_NW, border=BORDER)

    ws.merge_cells("A1:F1")
    ws["A1"] = company
    ws["A1"]._style = copy(title_style)
    ws.row_dimensions[1].height = 24.0

    ws.merge_cells("A2:F2")
    ws["A2"] = "出厂检验报告"
    ws["A2"]._style = copy(title_style)
    ws.row_dimensions[2].height = 24.0

    meta = [
        (3, 1, "报告编号", 2, report.get("report_no") or ""),
        (3, 3, "检验类别", 4, report.get("inspection_category") or "出厂检验"),
        (3, 5, "抽样方式", 6, report.get("sampling_method") or "随机"),
        (4, 1, "产品名称", 2, report.get("product_name") or ""),
        (4, 3, "规格型号", 4, _fmt_spec_kg(report.get("spec_kg"))),
        (4, 5, "生产批次", 6, report.get("batch_no") or ""),
        (5, 1, "生产日期", 2, report.get("production_date") or ""),
        (5, 3, "产品等级", 4, quality_grade),
        (5, 5, "执行标准", 6, full_standard),
        (6, 1, "抽样人", 2, report.get("sampler") or ""),
        (6, 3, "抽样地点", 4, report.get("sampling_place") or ""),
        (6, 5, "抽样日期", 6, report.get("sampling_date") or ""),
        (7, 1, "抽样数量", 2, database.FIXED_SAMPLING_QTY),
        (7, 3, "抽样基数", 4, report.get("sampling_base") or ""),
        (7, 5, "检验员", 6, report.get("inspector") or ""),
    ]
    for row, c1, label, c2, value in meta:
        lc = ws.cell(row=row, column=c1, value=label)
        lc._style = copy(label_style)
        vc = ws.cell(row=row, column=c2, value=value)
        vc._style = copy(value_style)

    headers = ["序号", "检验项目", "计量单位", "标准要求", "实测值", "单项结论"]
    head_row = 8
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=head_row, column=idx, value=h)
        cell._style = copy(head_style)

    # 模板固定 12 项检验项目，占用第 9 至 20 行；少于 12 项时补空行，
    # 保证结论行从第 21 行开始，表头与明细区行高一致。
    items = list(items or [])
    r = head_row + 1
    for idx in range(max(12, len(items))):
        if idx < len(items):
            it = items[idx]
            values = [
                it.get("line_no"),
                it.get("item_name") or "",
                it.get("unit") or "",
                it.get("requirement") or "",
                it.get("measured_value") or "",
                it.get("conclusion") or "",
            ]
        else:
            values = ["", "", "", "", "", ""]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(body_style)
        r += 1

    for row in range(3, 21):
        ws.row_dimensions[row].height = 30.0

    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=6)
    cc = ws.cell(row=r, column=1, value="检验结论：" + (report.get("conclusion") or ""))
    cc._style = copy(_style_array(ws, font=f_base, alignment=Alignment(horizontal="left", vertical="center", wrap_text=True)))
    for c in range(1, 7):
        ws.cell(row=r, column=c).border = BORDER
    ws.row_dimensions[r].height = 68.0
    r += 1

    ws.cell(row=r, column=1, value="负责人：")._style = copy(_style_array(ws, font=f_base))
    ws.cell(row=r, column=2, value=report.get("approver") or "")._style = copy(_style_array(ws, font=f_base))
    ws.cell(row=r, column=4, value="签发日期：")._style = copy(_style_array(ws, font=f_base))
    ws.cell(row=r, column=5, value=report.get("issue_date") or "")._style = copy(_style_array(ws, font=f_base))
    ws.row_dimensions[r].height = 22.0

    ws.print_area = "A1:F%d" % r
    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = 0.45
    ws.page_margins.right = 0.45
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    return r


def build_inspection_report_xlsx(report, items, settings=None, margins=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "出厂检验报告"
    _write_inspection_report_sheet(ws, report, items, settings)
    apply_workbook_margins(wb, margins)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _safe_sheet_title(raw, used):
    title = re.sub(r"[\\/*?:\[\]]", "_", str(raw or "").strip()).strip("'")
    title = title or "检验报告"
    title = title[:31]
    base = title
    seq = 2
    while title in used:
        suffix = "_%d" % seq
        title = base[:31 - len(suffix)] + suffix
        seq += 1
    used.add(title)
    return title


def build_inspection_reports_xlsx(report_items, settings=None, margins=None):
    """多份出厂检验报告合并为一个工作簿，每份报告一个工作表。"""
    wb = Workbook()
    default_ws = wb.active
    used_titles = set()
    pairs = list(report_items or [])
    for idx, pair in enumerate(pairs):
        if isinstance(pair, dict) and "report" in pair:
            report = pair.get("report") or {}
            items = pair.get("items") or []
        else:
            report, items = pair
        ws = default_ws if idx == 0 else wb.create_sheet()
        ws.title = _safe_sheet_title((report or {}).get("report_no") or ("报告%d" % (idx + 1)), used_titles)
        _write_inspection_report_sheet(ws, report, items, settings)
    apply_workbook_margins(wb, margins)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ----------------------------- 批次追溯报告 -----------------------------


def _write_trace_sheet(ws, title, sheet_name, headers, rows, widths, formats=None):
    ws.title = sheet_name
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = w
    last_col = len(headers)

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    ws["A1"] = title
    ws["A1"]._style = copy(_style_array(ws, font=_song_font(16, True), alignment=CENTER_NW))
    ws.row_dimensions[1].height = 25.8

    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 28.8

    data_styles = {}
    r = 3
    for row in rows:
        for c, v in enumerate(row, start=1):
            fmt = formats.get(c) if formats else None
            style = data_styles.get(fmt)
            if style is None:
                style = _style_array(ws, font=_song_font(11), alignment=CENTER_NW,
                                     border=BORDER, number_format=fmt or "General")
                data_styles[fmt] = style
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 15.6
        r += 1

    ws.print_area = "A1:%s%d" % (chr(64 + last_col), max(r - 1, 2))
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def build_trace_xlsx(chains, margins=None):
    chains = chains or []
    raw_rows, prod_rows, report_rows, order_rows = [], [], [], []
    for chain in chains:
        fl = chain.get("finished_lot") or {}
        lot_no = fl.get("batch_no") or ""
        for rl in chain.get("raw_lots") or []:
            for t in rl.get("tickets") or []:
                raw_rows.append([
                    lot_no, rl.get("batch_no") or "", rl.get("variety_name") or "",
                    rl.get("batch_date") or "", t.get("ticket_no") or "",
                    t.get("inbound_date") or "", t.get("farmer_name") or "",
                    t.get("net_weight"), rl.get("qty_remaining"),
                ])
        for prod in chain.get("productions") or []:
            for u in prod.get("usages") or []:
                prod_rows.append([
                    lot_no, prod.get("seq"), prod.get("batch_no") or "",
                    prod.get("production_date") or "", prod.get("product_name") or "",
                    prod.get("spec_kg"), prod.get("finished_tons"), prod.get("quality_manager") or "",
                    u.get("raw_variety_name") or "", u.get("raw_batch_no") or "",
                    u.get("input_qty"), u.get("raw_used_tons"),
                ])
        for rep in chain.get("reports") or []:
            report_rows.append([
                lot_no, rep.get("report_no") or "", rep.get("report_status") or "",
                rep.get("result") or "", "是" if rep.get("is_latest") else "否",
                rep.get("inspector") or "", rep.get("approver") or "", rep.get("issue_date") or "",
            ])
        for o in chain.get("orders") or []:
            for it in o.get("items") or []:
                order_rows.append([
                    lot_no, o.get("order_no") or "", o.get("order_date") or "",
                    o.get("customer_name") or "", o.get("sales_region") or "",
                    it.get("product_name") or "", it.get("batch_no") or "",
                    it.get("bags"), it.get("weight_tons"), it.get("amount"),
                    it.get("report_no") or "",
                ])

    wb = Workbook()
    ws_raw = wb.active
    _write_trace_sheet(
        ws_raw, "原粮信息", "原粮信息",
        ["成品批次号", "原粮批次号", "品种", "批次日期", "检斤单号", "入库日期", "农户姓名", "净重（吨）", "原粮剩余（吨）"],
        raw_rows, [14.0, 14.0, 12.0, 12.0, 16.0, 12.0, 12.0, 11.0, 12.0],
        formats={8: "0.00", 9: "0.00"},
    )
    ws_prod = wb.create_sheet()
    _write_trace_sheet(
        ws_prod, "生产信息", "生产信息",
        ["成品批次号", "生产序号", "生产批次号", "生产日期", "产品名称", "规格（kg）", "成品数量（吨）",
         "质检员", "原粮品种", "原粮批次", "成品分摊量（吨）", "扣减原粮（吨）"],
        prod_rows, [14.0, 8.0, 14.0, 12.0, 14.0, 10.0, 12.0, 10.0, 12.0, 14.0, 10.0, 12.0],
        formats={7: "0.00", 11: "0.00", 12: "0.00"},
    )
    ws_rep = wb.create_sheet()
    _write_trace_sheet(
        ws_rep, "检验信息", "检验信息",
        ["成品批次号", "报告编号", "报告状态", "检验结果", "是否最新", "检验员", "批准人", "签发日期"],
        report_rows, [14.0, 16.0, 10.0, 10.0, 10.0, 10.0, 10.0, 12.0],
    )
    ws_order = wb.create_sheet()
    _write_trace_sheet(
        ws_order, "出库信息", "出库信息",
        ["成品批次号", "出库单号", "出库日期", "企业名称", "销售地区", "产品名称", "批次号",
         "袋数", "重量（吨）", "金额（元）", "检验报告编号"],
        order_rows, [14.0, 14.0, 12.0, 16.0, 10.0, 14.0, 14.0, 8.0, 11.0, 11.0, 16.0],
        formats={9: "0.00", 10: "0.00"},
    )
    apply_workbook_margins(wb, margins)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ----------------------------- 监管台账附加表 -----------------------------


def write_regulatory_report_sheet(ws, reports):
    ws.title = "出厂检验报告"
    headers = [
        "报告编号", "产品名称", "规格（kg）", "成品批次号", "生产日期", "执行标准", "质量等级",
        "检验类别", "抽样方式", "抽样人", "抽样地点", "抽样日期", "抽样数量", "抽样基数",
        "检验员", "报告状态", "检验结果", "检验结论", "批准人", "签发日期", "检验项目明细",
    ]
    widths = [16.0, 14.0, 10.0, 14.0, 12.0, 16.0, 10.0, 10.0, 10.0, 10.0, 10.0, 12.0, 10.0, 10.0,
              10.0, 10.0, 10.0, 30.0, 10.0, 12.0, 40.0]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = w

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws["A1"] = "出厂检验报告台账"
    ws["A1"]._style = copy(_style_array(ws, font=_song_font(16, True), alignment=CENTER_NW))
    ws.row_dimensions[1].height = 25.8

    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 28.8

    data_style = _style_array(ws, font=_song_font(11), alignment=ALIGN_VCENTER_WRAP, border=BORDER)
    r = 3
    for rep in reports:
        full_standard, quality_grade = _report_standard_grade(rep)
        values = [
            rep.get("report_no") or "", rep.get("product_name") or "", rep.get("spec_kg"),
            rep.get("batch_no") or "", rep.get("production_date") or "", full_standard,
            quality_grade, rep.get("inspection_category") or "", rep.get("sampling_method") or "",
            rep.get("sampler") or "", rep.get("sampling_place") or "", rep.get("sampling_date") or "",
            database.FIXED_SAMPLING_QTY, rep.get("sampling_base") or "", rep.get("inspector") or "",
            rep.get("report_status") or "", rep.get("result") or "",
            rep.get("conclusion") or "", rep.get("approver") or "", rep.get("issue_date") or "",
            rep.get("items_summary") or "",
        ]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(data_style)
        ws.row_dimensions[r].height = 30.0
        r += 1

    ws.freeze_panes = "A3"
    ws.print_area = "A1:U%d" % max(r - 1, 2)
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def write_regulatory_trace_sheet(ws, trace_rows):
    ws.title = "批次追溯明细"
    headers = [
        "成品批次号", "产品名称", "生产序号", "生产日期", "成品数量（吨）", "原粮批次", "检斤单号",
        "农户姓名", "检验状态", "报告编号", "检验结果", "签发日期", "检验员", "出库单号", "客户名称",
        "出库数量（吨）", "出库金额（元）",
    ]
    widths = [14.0, 14.0, 8.0, 12.0, 12.0, 16.0, 18.0, 12.0, 10.0, 16.0, 10.0, 12.0, 10.0, 14.0, 16.0, 12.0, 12.0]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + idx)].width = w

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws["A1"] = "批次追溯明细"
    ws["A1"]._style = copy(_style_array(ws, font=_song_font(16, True), alignment=CENTER_NW))
    ws.row_dimensions[1].height = 25.8

    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=h)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 28.8

    data_style = _style_array(ws, font=_song_font(11), alignment=ALIGN_VCENTER_WRAP, border=BORDER)
    r = 3
    for row in trace_rows:
        values = [
            row.get("finished_batch_no") or "", row.get("product_name") or "", row.get("production_seq"),
            row.get("production_date") or "", row.get("finished_tons"), row.get("raw_batches") or "",
            row.get("raw_tickets") or "", row.get("farmers") or "", row.get("inspection_status") or "",
            row.get("latest_report_no") or "", row.get("result") or "", row.get("issue_date") or "",
            row.get("inspector") or "", row.get("orders") or "", row.get("customers") or "",
            row.get("sales_tons"), row.get("sales_amount"),
        ]
        for c, v in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell._style = copy(data_style)
        ws.row_dimensions[r].height = 24.0
        r += 1

    ws.freeze_panes = "A3"
    ws.print_area = "A1:Q%d" % max(r - 1, 2)
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def _write_simple_table_sheet(ws, title, headers, widths, rows, formats=None):
    """通用数据表 sheet：标题 + 表头 + 数据行，冻结表头，横向 A4 打印。"""
    ws.title = title
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ncols = max(1, len(headers))
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    title_style = _style_array(ws, font=_song_font(16, True), alignment=CENTER_NW)
    head = ws.cell(row=1, column=1, value=title)
    head._style = copy(title_style)
    ws.row_dimensions[1].height = 25.8

    head_style = _style_array(ws, font=_song_font(11, True), alignment=CENTER, border=BORDER)
    for idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=idx, value=text)
        cell._style = copy(head_style)
    ws.row_dimensions[2].height = 30.0

    data_styles = {}
    r = 3
    for row in rows or []:
        for c, value in enumerate(row, start=1):
            fmt = formats.get(c) if formats else None
            style = data_styles.get(fmt)
            if style is None:
                style = _style_array(ws, font=_song_font(11), alignment=ALIGN_VCENTER_WRAP,
                                     border=BORDER, number_format=fmt or "General")
                data_styles[fmt] = style
            cell = ws.cell(row=r, column=c, value=value)
            cell._style = copy(style)
        ws.row_dimensions[r].height = 20.0
        r += 1

    ws.freeze_panes = "A3"
    ws.print_area = "A1:%s%d" % (get_column_letter(ncols), max(r - 1, 2))
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.7
    ws.page_margins.right = 0.7
    ws.page_margins.top = 0.75
    ws.page_margins.bottom = 0.75


def write_full_summary_sheet(ws, data):
    settings = data.get("settings") or {}
    inbound = data.get("inbound_rows") or []
    raw_ledger = data.get("raw_ledger_rows") or []
    inspection_records = data.get("inspection_records") or []
    production = data.get("production_rows") or []
    reports = data.get("reports") or []
    sales = data.get("sales_rows") or []
    orders = data.get("orders") or []
    raw_lots = data.get("raw_lots") or []
    finished_lots = data.get("finished_lots") or []
    ledger = data.get("ledger_rows") or []
    trace_rows = data.get("trace_rows") or []
    products = data.get("products") or []
    varieties = data.get("varieties") or []

    inbound_tons = round(sum(float(r.get("net_weight") or 0) for r in inbound), 3)
    inbound_amount = round(sum(float(r.get("amount") or 0) for r in inbound), 2)
    finished_tons = round(sum(float(r.get("finished_tons") or 0) for r in production), 3)
    sales_weight = round(
        sum(float(r.get("spec_jin") or 0) * float(r.get("bags") or 0) / 2000.0 for r in sales), 3
    )
    order_amount = round(sum(float(o.get("total_amount") or 0) for o in orders), 2)
    order_item_count = sum(len(o.get("items") or []) for o in orders)
    raw_remaining = round(sum(float(r.get("qty_remaining") or 0) for r in raw_lots), 3)
    finished_remaining = round(sum(float(r.get("qty_remaining") or 0) for r in finished_lots), 3)
    signed = sum(1 for r in reports if r.get("report_status") == "已签发")
    draft = sum(1 for r in reports if r.get("report_status") == "草稿")
    voided = sum(1 for r in reports if r.get("report_status") == "已作废")

    rows = [
        [1, "公司名称", settings.get("company_name") or "", "", "全量数据导出"],
        [2, "生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "", ""],
        [3, "原粮品种", len(varieties), "个", ""],
        [4, "产品资料", len(products), "个", ""],
        [5, "入库明细", len(inbound), "笔", "净重 %.2f 吨；金额 %.2f 元" % (inbound_tons, inbound_amount)],
        [6, "原粮收购记录", len(raw_ledger), "条", ""],
        [7, "进货查验记录", len(inspection_records), "条", ""],
        [8, "生产记录", len(production), "条", "成品总量 %.2f 吨" % finished_tons],
        [9, "出厂检验报告", len(reports), "份",
         "已签发 %d；草稿 %d；已作废 %d" % (signed, draft, voided)],
        [10, "销售记录", len(sales), "行",
         "销售重量 %.2f 吨；销售金额 %.2f 元" % (sales_weight, order_amount)],
        [11, "出库单", len(orders), "单", "出库明细 %d 行" % order_item_count],
        [12, "原粮批次库存", len(raw_lots), "个", "当前剩余 %.2f 吨" % raw_remaining],
        [13, "成品批次库存", len(finished_lots), "个", "当前剩余 %.2f 吨" % finished_remaining],
        [14, "库存流水", len(ledger), "条", ""],
        [15, "批次追溯明细", len(trace_rows), "行", ""],
    ]
    _write_simple_table_sheet(
        ws, "数据汇总",
        ["序号", "数据项", "数值", "单位", "说明"],
        [6.0, 20.0, 16.0, 10.0, 46.0],
        rows,
    )


def write_order_items_detail_sheet(ws, orders):
    headers = [
        "出库单号", "出库日期", "销售地区", "企业名称", "联系人", "联系电话",
        "经手人", "保管员", "产品名称", "成品批次", "规格(斤)", "袋数",
        "单价(元/斤)", "重量(吨)", "金额(元)", "执行标准", "鹰标", "检验报告号",
        "行备注", "整单备注",
    ]
    widths = [16, 13, 16, 24, 12, 16, 12, 12, 20, 16, 11, 10, 13, 12, 14,
              16, 8, 18, 20, 20]
    rows = []
    for order in orders or []:
        for item in order.get("items") or []:
            rows.append([
                order.get("order_no") or "", order.get("order_date") or "",
                order.get("sales_region") or "", order.get("customer_name") or "",
                order.get("contact") or "", order.get("phone") or "",
                order.get("handler") or "", order.get("keeper") or "",
                item.get("product_name") or "", item.get("batch_no") or "",
                item.get("spec_jin"), item.get("bags"), item.get("unit_price"),
                item.get("weight_tons"), item.get("amount"), item.get("standard") or "",
                "是" if item.get("eagle_mark") else "否",
                item.get("report_no") or "", item.get("remark") or "",
                order.get("remark") or "",
            ])
    _write_simple_table_sheet(
        ws, "出库单明细", headers, widths, rows,
        formats={11: "0.00", 12: "0.00", 13: "0.0000", 14: "0.00", 15: "0.00"},
    )


def write_raw_lot_inventory_sheet(ws, raw_lots):
    headers = [
        "原粮批次号", "品种", "批次日期", "入库数量(吨)", "已领用(吨)",
        "剩余数量(吨)", "入库金额(元)", "加权均价(元/吨)", "创建时间",
    ]
    widths = [16, 14, 12, 12, 12, 12, 14, 14, 18]
    rows = []
    for lot in raw_lots or []:
        rows.append([
            lot.get("batch_no") or "", lot.get("variety_name") or "",
            lot.get("batch_date") or "", lot.get("qty_in"), lot.get("qty_used"),
            lot.get("qty_remaining"), lot.get("total_cost"), lot.get("avg_price"),
            lot.get("created_at") or "",
        ])
    _write_simple_table_sheet(
        ws, "原粮批次库存", headers, widths, rows,
        formats={4: "0.00", 5: "0.00", 6: "0.00", 7: "0.00", 8: "0.00"},
    )


def write_finished_lot_inventory_sheet(ws, finished_lots):
    headers = [
        "成品批次号", "产品名称", "规格(kg)", "生产日期", "生产序号",
        "入库数量(吨)", "剩余数量(吨)", "检验状态", "最新报告号",
        "执行标准", "鹰标", "质量等级", "创建时间",
    ]
    widths = [16, 16, 10, 12, 10, 12, 12, 10, 16, 14, 7, 10, 18]
    rows = []
    for lot in finished_lots or []:
        rows.append([
            lot.get("batch_no") or "", lot.get("product_name") or "", lot.get("spec_kg"),
            lot.get("production_date") or "", lot.get("production_seq"),
            lot.get("qty_in"), lot.get("qty_remaining"), lot.get("inspection_status") or "",
            lot.get("latest_report_no") or "", lot.get("standard") or "",
            "是" if lot.get("eagle_mark") else "否", lot.get("quality_grade") or "",
            lot.get("created_at") or "",
        ])
    _write_simple_table_sheet(
        ws, "成品批次库存", headers, widths, rows,
        formats={3: "0.00", 4: "0", 6: "0.00", 7: "0.00"},
    )


def write_stock_ledger_sheet(ws, ledger_rows):
    headers = [
        "时间", "物料类型", "物料名称", "批次号", "变动类型", "方向",
        "数量", "来源单据类型", "来源单号", "操作人", "备注",
    ]
    widths = [18, 10, 16, 16, 12, 8, 12, 14, 16, 12, 24]
    rows = []
    for row in ledger_rows or []:
        rows.append([
            row.get("ts") or "", "原粮" if row.get("item_type") == "raw" else "成品",
            row.get("item_name") or "", row.get("batch_no") or "",
            row.get("change_type") or "", "入" if row.get("direction") == "in" else "出",
            row.get("qty"), row.get("source_type") or "", row.get("source_no") or "",
            row.get("operator") or "", row.get("remark") or "",
        ])
    _write_simple_table_sheet(
        ws, "库存流水", headers, widths, rows, formats={7: "0.00"},
    )


def write_product_master_sheet(ws, products):
    headers = ["ID", "产品名称", "规格(kg)", "规格(斤)", "执行标准", "鹰标", "质量等级", "状态", "创建时间"]
    widths = [8, 18, 12, 12, 14, 8, 10, 10, 18]
    rows = []
    for product in products or []:
        rows.append([
            product.get("id"), product.get("name") or "", product.get("spec_kg"),
            round(float(product.get("spec_kg") or 0) * 2, 2), product.get("standard") or "",
            "是" if product.get("eagle_mark") else "否", product.get("quality_grade") or "",
            "启用" if product.get("active") else "停用", product.get("created_at") or "",
        ])
    _write_simple_table_sheet(
        ws, "产品资料", headers, widths, rows, formats={3: "0.00", 4: "0.00"},
    )


def write_variety_master_sheet(ws, varieties):
    headers = ["ID", "品种名称", "出米率", "状态"]
    widths = [8, 18, 12, 10]
    rows = []
    for variety in varieties or []:
        rows.append([
            variety.get("id"), variety.get("name") or "", variety.get("yield_rate"),
            "启用" if variety.get("active") else "停用",
        ])
    _write_simple_table_sheet(
        ws, "原粮品种", headers, widths, rows, formats={3: "0.00"},
    )


def build_full_data_xlsx(data, margins=None):
    """全量数据工作簿：数据汇总 + 全部业务/台账/库存/基础资料分表。"""
    wb = Workbook()
    ws_summary = wb.active
    write_full_summary_sheet(ws_summary, data)

    ws = wb.create_sheet()
    write_inbound_detail_sheet(ws, data.get("inbound_rows") or [])
    ws = wb.create_sheet()
    write_raw_ledger_sheet(ws, data.get("raw_ledger_rows") or [])
    ws.title = "原粮收购记录"
    ws = wb.create_sheet()
    write_inspection_sheet(ws, data.get("inspection_records") or [], data.get("settings") or {})
    ws = wb.create_sheet()
    write_production_sheet(ws, data.get("production_rows") or [])
    ws = wb.create_sheet()
    write_regulatory_report_sheet(ws, data.get("reports") or [])
    ws = wb.create_sheet()
    write_sales_sheet(ws, data.get("sales_rows") or [])
    ws = wb.create_sheet()
    write_order_items_detail_sheet(ws, data.get("orders") or [])
    ws = wb.create_sheet()
    write_raw_lot_inventory_sheet(ws, data.get("raw_lots") or [])
    ws = wb.create_sheet()
    write_finished_lot_inventory_sheet(ws, data.get("finished_lots") or [])
    ws = wb.create_sheet()
    write_stock_ledger_sheet(ws, data.get("ledger_rows") or [])
    ws = wb.create_sheet()
    write_regulatory_trace_sheet(ws, data.get("trace_rows") or [])
    ws = wb.create_sheet()
    write_product_master_sheet(ws, data.get("products") or [])
    ws = wb.create_sheet()
    write_variety_master_sheet(ws, data.get("varieties") or [])
    apply_workbook_margins(wb, margins)
    wb.active = 0

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _fmt_raw_inspection_ton(value):
    if value is None or value == "":
        return ""
    try:
        text = ("%.2f" % float(value)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        text = str(value)
    return text + " t"


def _fmt_raw_inspection_date(value):
    text = (value or "").strip()
    try:
        dt = datetime.strptime(text[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return text
    return "%d 年 %d 月 %d 日" % (dt.year, dt.month, dt.day)


def _fill_raw_grain_inspection_sheet(ws, report):
    """在模板工作表上只替换报告数值，保留模板原有版式和打印设置。"""
    report = report or {}
    ws["C2"] = report.get("variety_name") or ""
    ws["F2"] = report.get("report_no") or ""
    ws["C3"] = "粳稻谷"
    ws["F3"] = _fmt_raw_inspection_date(report.get("inbound_date"))
    ws["C4"] = "按 GB/T 5491 扦样、分样"
    ws["F4"] = "进厂检验"
    ws["C5"] = "运粮车卸车前扦样"
    ws["F5"] = report.get("sampler") or ""
    ws["C6"] = "2.0 kg"
    ws["F6"] = _fmt_raw_inspection_ton(report.get("net_weight"))
    ws["C7"] = RAW_INSPECTION_STANDARD
    ws["F7"] = "色泽、气味等 8 项"

    ws["E9"] = report.get("appearance") or "正常"
    ws["F9"] = "符合"
    item_keys = [
        "impurity",
        "moisture",
        "brown_rice_rate",
        "head_rice_rate",
        "yellow_kernel",
        "mixed_rate",
        "outer_brown",
    ]
    for row, key in enumerate(item_keys, start=10):
        value = report.get(key)
        cell = ws.cell(row=row, column=5, value=value)
        cell.number_format = "0.0"
        ws.cell(row=row, column=6, value="符合")
    ws["A17"] = report.get("conclusion") or RAW_INSPECTION_CONCLUSION

    # 模板第 19 至 20 行为空白样式行，若不限定打印区域会单独溢出成一张空白页。
    ws.print_area = "A1:F18"
    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def build_raw_grain_inspections_xlsx(reports, margins=None):
    """按模板生成稻谷检验报告，一条入库明细一个工作表。"""
    items = list(reports or [])
    if not items:
        raise ValueError("没有可导出的稻谷检验报告")
    wb = load_workbook(RAW_INSPECTION_TEMPLATE)
    base_ws = wb.active
    used_titles = set()
    if len(items) == 1:
        sheets = [base_ws]
    else:
        sheets = [base_ws] + [wb.copy_worksheet(base_ws) for _ in items[1:]]
    for idx, (ws, report) in enumerate(zip(sheets, items), start=1):
        title = "检验报告" if len(items) == 1 else "检验报告_%03d" % idx
        ws.title = _safe_sheet_title(title, used_titles)
        _fill_raw_grain_inspection_sheet(ws, report)
    apply_workbook_margins(wb, margins)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def to_xlsm(buf):
    buf.seek(0)
    out = io.BytesIO()
    with zipfile.ZipFile(buf, "r") as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                text = data.decode("utf-8")
                if XLSX_MAIN_CT not in text:
                    raise RuntimeError("未找到 workbook 主内容类型，无法生成 xlsm")
                data = text.replace(XLSX_MAIN_CT, XLSM_MAIN_CT).encode("utf-8")
            zout.writestr(item, data)
    out.seek(0)
    return out


def render_print_order(order, company_name="五常市志盈米业有限公司", autoprint=False):
    rows_html = ""
    for i in range(8):
        if i < len(order["items"]):
            it = order["items"][i]
            rows_html += (
                '<tr class="item-row">'
                "<td>" + escape(str(it["product_name"])) + "</td>"
                "<td>" + escape(general_num(it["spec_jin"])) + "</td>"
                "<td>" + escape(general_num(it["bags"])) + "</td>"
                "<td>" + escape(weight_num(it["weight_tons"])) + "</td>"
                "<td>" + escape(general_num(it["unit_price"])) + "</td>"
                "<td>" + escape(general_num(it["amount"])) + "</td>"
                "<td>" + escape(str(it.get("remark") or "")) + "</td>"
                "</tr>"
            )
        else:
            rows_html += '<tr class="item-row"><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>'

    colgroup = (
        '<colgroup><col style="width:17.5%"><col style="width:11.0%"><col style="width:11.5%">'
        '<col style="width:13.0%"><col style="width:15.0%"><col style="width:12.5%">'
        '<col style="width:19.5%"></colgroup>'
    )
    title = escape(company_name) + "（出库单）"

    html = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>出库单 %(order_no)s</title>
<style>
  @page { size: A4 portrait; margin: 0; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px 0; background: #eef2ef; color: #000; font-family: "SimSun", "宋体", "Songti SC", serif; }
  .toolbar { width: 210mm; max-width: 96vw; margin: 0 auto 10px; display: flex; justify-content: space-between; align-items: center; font-family: "Microsoft YaHei", sans-serif; font-size: 13px; color: #34513f; }
  .toolbar button { padding: 8px 18px; font-size: 14px; border: 0; border-radius: 8px; background: #1f7a4d; color: #fff; cursor: pointer; }
  .sheet { width: 210mm; max-width: 96vw; margin: 0 auto; background: #fff; padding: 4mm 10mm 12mm; box-shadow: 0 2px 12px rgba(0,0,0,.08); }
  h1 { text-align: center; font-size: 16pt; font-weight: 700; margin: 0 0 6pt; line-height: 20.4pt; }
  table.meta { width: 100%%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; }
  table.meta td { height: 24px; padding: 0 2px; text-align: left; vertical-align: middle; white-space: nowrap; overflow: hidden; }
  table.meta td.lbl { text-align: center; font-weight: 700; }
  table.form { width: 100%%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; }
  table.form td, table.form th { padding: 0 2px; text-align: center; vertical-align: middle; white-space: nowrap; overflow: hidden; }
  table.form tr.meta-row td { height: 24px; border: 0; }
  table.form tr.meta-row td.lbl { font-weight: 700; }
  table.form tr.meta-row td.left { text-align: left; }
  table.form tr.head-row th { height: 24px; border: 1px solid #000; font-weight: 700; font-size: 10pt; }
  table.form tr.item-row td { height: 24px; border: 1px solid #000; }
  table.form tr.total-row td { height: 24px; border: 1px solid #000; }
  table.sign { width: 100%%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; }
  table.sign td { height: 24px; padding: 0 2px; vertical-align: middle; }
  @media print {
    body { background: #fff; padding: 0; }
    .toolbar { display: none; }
    .sheet { width: auto; max-width: none; padding: 4mm 10mm 12mm; box-shadow: none; }
  }
</style>
</head>
<body>
  <div class="toolbar">
    <span>出库单预览 · %(order_no)s</span>
    <button onclick="window.print()">打印</button>
  </div>
  <div class="sheet">
    <h1>%(title)s</h1>
    <table class="meta">
      <colgroup>
        <col style="width:10%%"><col style="width:19%%"><col style="width:10%%">
        <col style="width:23%%"><col style="width:10%%"><col style="width:28%%">
      </colgroup>
      <tr>
        <td class="lbl">销售地区</td>
        <td>%(region)s</td>
        <td class="lbl">企业名称</td>
        <td>%(customer)s</td>
        <td class="lbl">出库单号</td>
        <td>%(order_no)s</td>
      </tr>
    </table>
    <table class="form">
      %(colgroup)s
      <tr class="head-row">
        <th>产品名称</th><th>单位（斤）</th><th>数量（袋）</th><th>重量（吨）</th>
        <th>单价（元/斤）</th><th>金额（元）</th><th>备注</th>
      </tr>
      %(rows_html)s
      <tr class="total-row">
        <td>共计：</td><td></td><td></td>
        <td>%(total_weight)s</td>
        <td></td>
        <td>%(total_amount)s</td>
        <td></td>
      </tr>
    </table>
    <table class="sign">
      %(colgroup)s
      <tr>
        <td style="text-align:left">经手人：</td>
        <td>%(handler)s</td>
        <td></td><td></td>
        <td>保管员：</td>
        <td>%(keeper)s</td>
        <td></td>
      </tr>
    </table>
  </div>
  %(autoprint_script)s
</body>
</html>""" % {
        "order_no": escape(order["order_no"]),
        "title": title,
        "colgroup": colgroup,
        "region": escape(order["sales_region"]),
        "customer": escape(order["customer_name"]),
        "rows_html": rows_html,
        "total_weight": escape(weight_num(order["total_weight"])),
        "total_amount": escape(general_num(order["total_amount"])),
        "handler": escape(order.get("handler") or ""),
        "keeper": escape(order.get("keeper") or ""),
        "autoprint_script": (
            '<script>window.addEventListener("load", function () {'
            ' setTimeout(function () { window.print(); }, 300); });</script>'
            if autoprint else ""
        ),
    }
    return html


PRINT_SEAL_PATH = Path(__file__).resolve().parent / "static" / "seal.png"


def _print_seal_data_uri():
    try:
        raw = PRINT_SEAL_PATH.read_bytes()
        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    except OSError:
        return ""


def _print_num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _fmt_print_number(value, digits=2, thousands=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return escape(str(value or ""))
    pattern = (",.%df" if thousands else ".%df") % digits
    return format(number, pattern)


def render_print_ticket(ticket, company_name="五常市志盈米业有限公司", for_web=True):
    """原粮入库检斤单打印页，按原 Excel「检斤单」版式（含公司印章）生成。"""
    ticket = ticket or {}
    date_value = ticket.get("inbound_date") or ""
    if isinstance(date_value, datetime):
        date_text = date_value.strftime("%Y-%m-%d")
    else:
        date_text = str(date_value)

    net_value = _print_num(ticket.get("net_weight"))
    amount_value = _print_num(ticket.get("amount"))
    if net_value > 0 and amount_value > 0:
        unit_value = amount_value / net_value
    else:
        unit_value = _print_num(ticket.get("unit_price"))

    title_text = "志盈米业入库检斤单"
    ticket_no = str(ticket.get("ticket_no") or "")
    seal_src = _print_seal_data_uri()

    if for_web:
        page_css = """
@page { size: A4 portrait; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; padding: 16px 0; background: #eef2ef; color: #000; font-family: "SimSun", "宋体", "Songti SC", serif; }
.toolbar { width: 210mm; max-width: 96vw; margin: 0 auto 10px; display: flex; justify-content: space-between; align-items: center; font-family: "Microsoft YaHei", sans-serif; font-size: 13px; color: #34513f; }
.toolbar button { padding: 8px 18px; font-size: 14px; border: 0; border-radius: 8px; background: #1f7a4d; color: #fff; cursor: pointer; }
.sheet { width: 210mm; max-width: 96vw; margin: 0 auto; background: #fff; padding: 15mm 18mm; box-shadow: 0 2px 12px rgba(0, 0, 0, .08); }
@media print {
  body { background: #fff; padding: 0; }
  .toolbar { display: none; }
  .sheet { width: auto; max-width: none; padding: 15mm 18mm; box-shadow: none; }
}
"""
        toolbar_html = (
            '<div class="toolbar"><span>检斤单预览' + ((" · " + escape(ticket_no)) if ticket_no else "") +
            '</span><button type="button" onclick="window.print()">打印</button></div>'
        )
    else:
        page_css = """
body { margin: 0; padding: 0; background: #fff; color: #000; font-family: "SimSun", "宋体", serif; }
.sheet { width: 100%; margin: 0; padding: 0; }
"""
        toolbar_html = ""

    shared_css = """
h1 { text-align: center; font-size: 20pt; font-weight: 700; margin: 0 0 8px; line-height: 1.35; letter-spacing: 1px; font-family: "SimSun", "宋体", serif; }
table.form { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; }
table.form td { border: 1px solid #000; height: 33px; padding: 2px 6px; text-align: center; vertical-align: middle; white-space: nowrap; overflow: hidden; }
table.form td.lbl { font-weight: 700; }
table.form td.left { text-align: left; padding-left: 14px; }
table.form td.idcard { font-size: 10.5pt; }
table.form td.amount { padding-right: 26px; }
table.lower { width: 100%; border-collapse: collapse; table-layout: fixed; }
table.lower td { border: 0; padding: 0; vertical-align: top; }
table.sign { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; margin-top: 10px; }
table.sign td { border: 0; height: 26px; padding: 0 2px; vertical-align: middle; }
table.sign td.sig-lbl { font-weight: 700; }
.gap { height: 54px; line-height: 54px; font-size: 1px; }
.seal-cell { text-align: center; }
.seal-cell img { width: 152px; height: 156px; display: block; margin: -32px auto 0; }
"""

    body_html = """
<div class="sheet">
  <h1>%s</h1>
  <table class="form" width="100%%" cellspacing="0" cellpadding="0">
    <colgroup>
      <col style="width:12.16%%"><col style="width:17.12%%"><col style="width:13.77%%">
      <col style="width:23.33%%"><col style="width:13.03%%"><col style="width:20.59%%">
    </colgroup>
    <tr>
      <td class="lbl">品种</td>
      <td colspan="3" class="left">%s</td>
      <td class="lbl">日期</td>
      <td>%s</td>
    </tr>
    <tr>
      <td class="lbl">姓　名</td><td>%s</td>
      <td class="lbl">身份证号</td><td class="idcard">%s</td>
      <td class="lbl">电话号</td><td>%s</td>
    </tr>
    <tr>
      <td class="lbl">毛重（吨）</td><td>%s</td>
      <td class="lbl">皮重（吨）</td><td>%s</td>
      <td class="lbl">净重（吨）</td><td>%s</td>
    </tr>
    <tr>
      <td class="lbl">单价（元）</td><td>%s</td>
      <td class="lbl">金额（元）</td><td colspan="3" class="amount">%s</td>
    </tr>
  </table>
  <table class="lower" width="100%%" cellspacing="0" cellpadding="0">
    <tr>
      <td width="76%%" valign="top">
        <table class="sign" width="100%%" cellspacing="0" cellpadding="0">
          <tr>
            <td class="sig-lbl" style="text-align:left">负责人：</td>
            <td style="text-align:left">%s</td>
            <td class="sig-lbl" style="text-align:right">经手人：</td>
            <td style="text-align:left">%s</td>
          </tr>
        </table>
        <div class="gap">&nbsp;</div>
      </td>
      <td width="24%%" class="seal-cell" valign="top">
        <img src="%s" width="152" height="156" alt="公司印章">
      </td>
    </tr>
  </table>
</div>
""" % (
        escape(title_text),
        escape(str(ticket.get("variety_name") or "")),
        escape(date_text),
        escape(str(ticket.get("farmer_name") or "")),
        escape(str(ticket.get("id_card") or "")),
        escape(str(ticket.get("phone") or "")),
        _fmt_print_number(ticket.get("gross_weight"), 2),
        _fmt_print_number(ticket.get("tare_weight"), 2),
        _fmt_print_number(ticket.get("net_weight"), 2),
        _fmt_print_number(unit_value, 2),
        _fmt_print_number(ticket.get("amount"), 2, thousands=True),
        escape(str(ticket.get("manager") or "")),
        escape(str(ticket.get("handler") or "")),
        seal_src,
    )

    return (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<title>入库检斤单' + ((" " + escape(ticket_no)) if ticket_no else "") + '</title>\n'
        '<style>' + page_css + shared_css + '</style>\n</head>\n<body>\n' +
        toolbar_html + body_html + '</body>\n</html>'
    )


# ----------------------------- 出厂检验中心 / 生产记录网页打印 -----------------------------

_PRINT_WEB_COMMON_CSS = """
@page { size: A4 portrait; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; padding: 16px 0; background: #eef2ef; color: #000; font-family: "SimSun", "宋体", "Songti SC", serif; }
.toolbar { width: 210mm; max-width: 96vw; margin: 0 auto 10px; display: flex; justify-content: space-between; align-items: center; font-family: "Microsoft YaHei", sans-serif; font-size: 13px; color: #34513f; }
.toolbar button { padding: 8px 18px; font-size: 14px; border: 0; border-radius: 8px; background: #1f7a4d; color: #fff; cursor: pointer; }
.sheet { width: 210mm; max-width: 96vw; margin: 0 auto; background: #fff; padding: 18mm 16mm; box-shadow: 0 2px 12px rgba(0, 0, 0, .08); }
@media print {
  body { background: #fff; padding: 0; }
  .toolbar { display: none; }
  .sheet { width: auto; max-width: none; padding: 18mm 16mm; box-shadow: none; }
}
"""


def _production_usage_text(record):
    """按 usage_group 汇总原粮领用说明，供生产记录单打印。"""
    groups = {}
    for idx, usage in enumerate(record.get("usages") or []):
        try:
            group_no = int(usage.get("usage_group") or idx + 1)
        except (TypeError, ValueError):
            group_no = idx + 1
        groups.setdefault(group_no, []).append(usage)
    usage_lines = []
    for group_no in sorted(groups.keys()):
        group_rows = groups[group_no]
        first = group_rows[0]
        ratio = first.get("ratio_percent")
        ratio_text = ""
        if ratio not in (None, ""):
            try:
                ratio_text = "投放比例 %.2f%%，" % float(ratio)
            except (TypeError, ValueError):
                ratio_text = ""
        batch_nos = []
        for row in group_rows:
            batch_no = str(row.get("raw_batch_no") or "").strip()
            if batch_no and batch_no not in batch_nos:
                batch_nos.append(batch_no)
        allocated = sum(_print_num(row.get("input_qty")) for row in group_rows)
        used = sum(_print_num(row.get("raw_used_tons")) for row in group_rows)
        usage_lines.append("%s %s %s成品分摊 %.2f 吨，扣减原粮 %.2f 吨" % (
            str(first.get("raw_variety_name") or ""),
            "、".join(batch_nos),
            ratio_text,
            allocated,
            used,
        ))
    return "；".join(usage_lines) or "-"


def render_print_production(record, company_name="五常市志盈米业有限公司", autoprint=False):
    """生产记录网页打印页，桌面端和网页端共用。"""
    record = record or {}
    batch_no = str(record.get("batch_no") or "")
    usage_text = _production_usage_text(record)
    finished_tons = record.get("finished_tons")
    finished_text = "" if finished_tons in (None, "") else "%.2f" % _print_num(finished_tons)
    rows = [
        ("生产批次号", batch_no),
        ("生产日期", record.get("production_date") or ""),
        ("产品", record.get("product_name") or ""),
        ("规格(kg)", record.get("spec_kg") if record.get("spec_kg") is not None else ""),
        ("执行标准", record.get("standard") or ""),
        ("质量等级", record.get("quality_grade") or ""),
        ("鹰标", record.get("eagle_mark") or ""),
        ("成品数量（吨）", finished_text),
        ("原粮领用", usage_text),
        ("质检员", record.get("quality_manager") or ""),
        ("备注", record.get("remark") or ""),
    ]
    body = "".join(
        '<tr><th>%s</th><td>%s</td></tr>' % (escape(str(key)), escape(str(value)))
        for key, value in rows
    )
    page_css = _PRINT_WEB_COMMON_CSS + """
.production-sheet { font-family: "SimSun", "宋体", "Songti SC", serif; }
.production-head { text-align: center; font-size: 13pt; margin: 0 0 6px; }
.production-title { text-align: center; font-size: 18pt; font-weight: 700; margin: 0 0 12px; letter-spacing: 1px; }
table.production-table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; line-height: 1.6; }
table.production-table th, table.production-table td { border: 1px solid #000; padding: 7px 10px; text-align: left; vertical-align: top; word-break: break-word; }
table.production-table th { width: 26%; background: #F2F2F7; font-weight: 700; font-family: "Microsoft YaHei", sans-serif; white-space: nowrap; }
"""
    autoprint_script = ""
    if autoprint:
        autoprint_script = (
            '<script>window.addEventListener("load", function () {'
            ' window.setTimeout(function () { window.print(); }, 300); });</script>'
        )
    return (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<title>生产记录单' + ((" " + escape(batch_no)) if batch_no else "") + '</title>\n'
        '<style>' + page_css + '</style>\n</head>\n<body>\n'
        '<div class="toolbar"><span>生产记录预览' + ((" · " + escape(batch_no)) if batch_no else "") +
        '</span><button type="button" onclick="window.print()">打印</button></div>\n'
        '<div class="sheet production-sheet">\n'
        '<div class="production-head">' + escape(str(company_name or "")) + '</div>\n'
        '<div class="production-title">生产记录单</div>\n'
        '<table class="production-table">' + body + '</table>\n'
        '</div>\n' + autoprint_script + '\n</body>\n</html>'
    )


def _fmt_print_weight2(value):
    """打印页重量固定两位小数；非数字原样返回。"""
    try:
        return "%.2f" % round(float(value), 2)
    except (TypeError, ValueError):
        return str(value if value is not None else "")


def _cn_print_date(value):
    """中文日期：YYYY 年 MM 月 DD 日。"""
    dt = _iso_to_datetime(value)
    if isinstance(dt, datetime):
        return "%d 年 %02d 月 %02d 日" % (dt.year, dt.month, dt.day)
    return value or ""


def render_print_inspection_report(report, items, company_name="五常市志盈米业有限公司"):
    """出厂检验报告 A4 网页打印页，字段与桌面端预览一致。"""
    report = dict(report or {})
    items = items or []
    full_standard, quality_grade = _report_standard_grade(report)
    report["standard"] = full_standard
    report["quality_grade"] = quality_grade
    report["sampling_qty"] = database.FIXED_SAMPLING_QTY
    report.pop("inspection_basis", None)

    def _g(key, default=""):
        return report.get(key) or default

    rows_html = ""
    for idx, item in enumerate(items, start=1):
        rows_html += (
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
            % (
                idx,
                escape(str(item.get("item_name") or "")),
                escape(str(item.get("unit") or "")),
                escape(str(item.get("requirement") or "")),
                escape(str(item.get("measured_value") or "")),
                escape(str(item.get("conclusion") or "")),
            )
        )
    if not rows_html:
        rows_html = "<tr><td></td><td></td><td></td><td></td><td></td><td></td></tr>"

    body = """
  <div class="sheet">
    <h1>%(company)s</h1>
    <div class="report-title">出厂检验报告</div>
    <div class="sub">报告编号：%(report_no)s</div>
    <table class="info">
      <tr><td class="lbl">产品名称</td><td>%(product_name)s</td><td class="lbl">规格型号</td><td>%(spec_kg)s</td></tr>
      <tr><td class="lbl">生产日期</td><td>%(production_date)s</td><td class="lbl">生产批次</td><td>%(batch_no)s</td></tr>
      <tr><td class="lbl">产品等级</td><td>%(quality_grade)s</td><td class="lbl">执行标准</td><td>%(standard)s</td></tr>
      <tr><td class="lbl">检验类别</td><td>%(inspection_category)s</td><td class="lbl">抽样方式</td><td>%(sampling_method)s</td></tr>
      <tr><td class="lbl">抽样人</td><td>%(sampler)s</td><td class="lbl">抽样地点</td><td>%(sampling_place)s</td></tr>
      <tr><td class="lbl">抽样日期</td><td>%(sampling_date)s</td><td class="lbl">抽样数量</td><td>%(sampling_qty)s</td></tr>
      <tr><td class="lbl">抽样基数</td><td>%(sampling_base)s</td><td class="lbl">检验员</td><td>%(inspector)s</td></tr>
    </table>
    <table class="items">
      <tr><th>序号</th><th>检验项目</th><th>计量单位</th><th>标准要求</th><th>实测值</th><th>单项结论</th></tr>
      %(rows_html)s
    </table>
    <div class="conclusion"><b>检验结论：</b>%(conclusion)s</div>
    <table class="sign" width="100%%">
      <tr><td>负责人（批准人）：%(approver)s</td><td class="right">签发日期：%(issue_date)s</td></tr>
    </table>
  </div>
""" % {
        "company": escape(company_name),
        "report_no": escape(_g("report_no")),
        "product_name": escape(_g("product_name")),
        "spec_kg": escape(_fmt_spec_kg(_g("spec_kg"))),
        "production_date": escape(_g("production_date")),
        "batch_no": escape(_g("batch_no")),
        "quality_grade": escape(_g("quality_grade")),
        "standard": escape(_g("standard")),
        "inspection_category": escape(_g("inspection_category", "出厂检验")),
        "sampling_method": escape(_g("sampling_method", "随机")),
        "sampler": escape(_g("sampler")),
        "sampling_place": escape(_g("sampling_place")),
        "sampling_date": escape(_g("sampling_date")),
        "sampling_qty": escape(_g("sampling_qty")),
        "sampling_base": escape(_g("sampling_base")),
        "inspector": escape(_g("inspector")),
        "approver": escape(_g("approver")),
        "rows_html": rows_html,
        "conclusion": escape(_g("conclusion")),
        "issue_date": escape(_g("issue_date")),
    }

    page_css = _PRINT_WEB_COMMON_CSS + """
h1 { text-align: center; font-size: 16pt; font-weight: 700; margin: 0 0 3pt; }
.report-title { text-align: center; font-size: 16pt; font-weight: 700; margin: 0 0 4pt; }
.sub { text-align: center; margin-bottom: 8pt; }
table.info { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 10pt; }
table.info td { border: 1px solid #000; padding: 2px 5px; height: 22px; }
table.info td.lbl { font-weight: 700; }
table.items { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 10pt; margin-top: 6pt; }
table.items th, table.items td { border: 1px solid #000; padding: 2px 5px; text-align: center; }
.conclusion { border: 1px solid #000; margin-top: 6pt; padding: 8px 10px; min-height: 70pt; }
table.sign { width: 100%; border-collapse: collapse; margin-top: 10pt; font-size: 11pt; }
table.sign td { height: 26px; padding: 0 2px; }
table.sign td.right { text-align: right; }
"""

    toolbar = (
        '<div class="toolbar"><span>出厂检验报告预览'
        + ((" · " + escape(_g("report_no"))) if _g("report_no") else "")
        + '</span><button type="button" onclick="window.print()">打印</button></div>'
    )

    return (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<title>出厂检验报告</title>\n'
        '<style>' + page_css + '</style>\n</head>\n<body>\n' +
        toolbar + body + '</body>\n</html>'
    )


def render_print_inspection_record(ticket, settings=None, company_name="五常市志盈米业有限公司"):
    """进货查验记录 A4 网页打印页（含原粮、食品相关产品）。"""
    ticket = ticket or {}
    settings = settings or {}
    verifier = settings.get("inspection_verifier") or settings.get("default_quality_manager") or "许国庆"
    inspector = settings.get("inspection_inspector") or settings.get("default_keeper") or "李顺志"
    approver = settings.get("inspection_approver") or settings.get("default_quality_manager") or "许国庆"
    buyer = ticket.get("buyer") or settings.get("default_buyer") or "李明"
    cn_date = _cn_print_date(ticket.get("inbound_date"))

    body = """
  <div class="sheet">
    <h1>进货查验记录</h1>
    <div class="sub">（含原粮、食品相关产品）</div>
    <table class="info">
      <tr><td class="lbl" style="width:18%%">产品名称</td><td style="width:32%%">%(variety_name)s</td>
        <td class="lbl" style="width:18%%">批次（生产日期）</td><td style="width:32%%">%(inbound_date)s</td></tr>
      <tr><td class="lbl">生产单位</td><td>%(farmer_name)s</td><td class="lbl">供货单位</td><td>%(address)s</td></tr>
      <tr><td class="lbl">规格型号</td><td>%(variety_name)s</td><td class="lbl">到货数量（吨）</td><td>%(net_weight)s　采购员：%(buyer)s</td></tr>
    </table>
    <div class="box"><b>1、产品合格证明文件验证情况（附合格证明）</b><br><br>附农户信息</div>
    <div class="box"><b>2、检验项目及检验结果（附检验报告单）</b><br><br>合格</div>
    <div class="box"><b>判定：</b>经检验 合格　同意入库✔</div>
    <table class="sign" width="100%%">
      <tr><td>验证人员：%(verifier)s</td><td class="right">%(cn_date)s</td></tr>
      <tr><td>检验人员：%(inspector)s</td><td class="right">%(cn_date)s</td></tr>
      <tr><td>质量负责（食品安全员/总监）人批准：%(approver)s</td><td class="right">%(cn_date)s</td></tr>
    </table>
  </div>
""" % {
        "variety_name": escape(str(ticket.get("variety_name") or "")),
        "inbound_date": escape(str(ticket.get("inbound_date") or "")),
        "farmer_name": escape(str(ticket.get("farmer_name") or "")),
        "address": escape(str(ticket.get("address") or "")),
        "net_weight": escape(_fmt_print_weight2(ticket.get("net_weight"))),
        "buyer": escape(str(buyer)),
        "verifier": escape(str(verifier)),
        "inspector": escape(str(inspector)),
        "approver": escape(str(approver)),
        "cn_date": escape(cn_date),
    }

    page_css = _PRINT_WEB_COMMON_CSS + """
h1 { text-align: center; font-size: 20pt; font-weight: 700; margin: 0 0 4pt; }
.sub { text-align: center; font-size: 14pt; margin-bottom: 10pt; }
table.info { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 11pt; }
table.info td { border: 1px solid #000; padding: 4px 6px; height: 26px; }
table.info td.lbl { font-weight: 700; }
.box { border: 1px solid #000; margin-top: 10pt; padding: 8px; min-height: 60pt; }
table.sign { width: 100%; border-collapse: collapse; margin-top: 10pt; font-size: 11pt; }
table.sign td { height: 26px; padding: 0 2px; }
table.sign td.right { text-align: right; }
"""

    toolbar = '<div class="toolbar"><span>进货查验记录预览</span><button type="button" onclick="window.print()">打印</button></div>'

    return (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<title>进货查验记录</title>\n'
        '<style>' + page_css + '</style>\n</head>\n<body>\n' +
        toolbar + body + '</body>\n</html>'
    )
