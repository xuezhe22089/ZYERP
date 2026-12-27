# -*- coding: utf-8 -*-
import sys
from openpyxl import load_workbook

path = r"C:\Users\Administrator\DoubaoWork\chats\2026-12-26\new-chat-5\志盈米业入库出库明细 - 2027版-产品搜索重做.xlsm"
wb = load_workbook(path, data_only=False, keep_vba=False)
ws = wb["进货查验模板"]
for r in range(1, 27):
    vals = []
    for c in range(1, 8):
        cell = ws.cell(row=r, column=c)
        if cell.value is not None:
            vals.append("%s=%r" % (cell.coordinate, cell.value))
    if vals:
        print("R%d: %s" % (r, " | ".join(vals)))
print("PAGE:", ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, ws.page_setup.fitToPage if hasattr(ws.page_setup, 'fitToPage') else None)
print("sheetPr:", ws.sheet_properties.pageSetUpPr.fitToPage if ws.sheet_properties.pageSetUpPr else None)
for r in [1,2,3,4,5,6,7,10,11,13,15,17,18,20,22,24,25]:
    info = []
    for c in range(1, 7):
        cell = ws.cell(row=r, column=c)
        b = cell.border
        bs = "".join([x[0] for x in [("T" if b.top.style else ""), ("B" if b.bottom.style else ""), ("L" if b.left.style else ""), ("R" if b.right.style else "")]])
        info.append("%s[font=%s,%s; align=%s,%s; border=%s]" % (cell.coordinate, cell.font.name, cell.font.size, cell.alignment.horizontal, cell.alignment.vertical, bs or "-"))
    print("STYLE R%d: %s" % (r, " ".join(info)))
print("MERGES:", [str(x) for x in ws.merged_cells.ranges])
print("WIDTHS:", {k: ws.column_dimensions[k].width for k in "ABCDEFGH"})