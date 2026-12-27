# -*- coding: utf-8 -*-
import sys
from openpyxl import load_workbook

path = r"C:\Users\Administrator\DoubaoWork\chats\2026-12-26\new-chat-5\志盈米业入库出库明细 - 2027版-产品搜索重做.xlsm"
wb = load_workbook(path, data_only=False, keep_vba=False)
print("SHEETS:", wb.sheetnames)
for name in ["进货查验模板", "进货查验记录", "原粮记录"]:
    ws = wb[name]
    print("\n===== %s dims=%s max_row=%d max_col=%d =====" % (name, ws.dimensions, ws.max_row, ws.max_column))
    print("MERGES:", [str(r) for r in ws.merged_cells.ranges][:120])
    print("COLS:", [(k, round(v.width, 1) if v.width else None) for k, v in list(ws.column_dimensions.items())[:12]])
    print("ROWS:", [(k, v.height) for k, v in list(ws.row_dimensions.items())[:35]])
    maxr = min(ws.max_row, 60 if name == "进货查验记录" else 8)
    for row in ws.iter_rows(min_row=1, max_row=maxr, min_col=1, max_col=min(ws.max_column, 8)):
        vals = []
        for c in row:
            if c.value is not None:
                vals.append("%s=%r" % (c.coordinate, c.value))
        if vals:
            print("  " + " | ".join(vals))
    if name == "进货查验记录":
        # page setup and row heights first 40
        print("PAGE:", ws.page_setup.orientation, ws.page_setup.paperSize, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight)
        for r in range(1, 36):
            v = [ws.cell(row=r, column=c).value for c in range(1, 7)]
            if any(x is not None for x in v):
                print("  R%d: %r" % (r, v))