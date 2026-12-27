# -*- coding: utf-8 -*-
"""报表导出页面（契约 5.3）：分组导出按钮 + 权限控制 + 结果条。

类: ReportsPage(BasePage)
构造: ReportsPage(api, main_window)
"""

import os
from datetime import datetime

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QGroupBox, QFrame, QScrollArea, QDialog, QDoubleSpinBox,
)

from ..api_client import ApiError
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets import dialogs
from .. import theme as T


class ReportMarginsDialog(QDialog):
    """报表导出页边距设置：按每种报表分别设置上、下、左、右，单位毫米。"""

    def __init__(self, page):
        super(ReportMarginsDialog, self).__init__(page)
        self.page = page
        self.spins = {}
        self.items = []
        self.setWindowTitle("报表导出页边距设置")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        tip = QLabel("单位：毫米（mm）。按每种报表分别设置上、下、左、右页边距，保存后再次导出时生效。")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        grid = QGridLayout(content)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        headers = ["报表 / 记录", "上", "下", "左", "右"]
        for col, text in enumerate(headers):
            label = QLabel(text)
            label.setAlignment(Qt.AlignCenter)
            grid.addWidget(label, 0, col)
        items = self._load_items()
        self.items = list(items or [])
        for row, item in enumerate(self.items, start=1):
            name_label = QLabel(str(item.get("label") or item.get("key") or ""))
            grid.addWidget(name_label, row, 0)
            for col, side in enumerate(("top", "bottom", "left", "right"), start=1):
                spin = QDoubleSpinBox()
                spin.setRange(0.0, 50.0)
                spin.setDecimals(2)
                spin.setSingleStep(0.5)
                spin.setSuffix(" mm")
                spin.setValue(float(item.get(side, 0.0)))
                grid.addWidget(spin, row, col)
                self.spins[(item["key"], side)] = spin
        grid.setColumnStretch(0, 1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        actions = QHBoxLayout()
        self.btn_reset = QPushButton("恢复默认值")
        self.btn_reset.clicked.connect(self._reset_defaults)
        self.btn_save = QPushButton("保存")
        self.btn_save.clicked.connect(self._save)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        actions.addWidget(self.btn_reset)
        actions.addStretch(1)
        actions.addWidget(self.btn_save)
        actions.addWidget(self.btn_cancel)
        layout.addLayout(actions)

    def _load_items(self):
        try:
            data = self.page.api.get("/api/report-margins")
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return []
        items = data.get("items") if isinstance(data, dict) else []
        return list(items or [])

    def _reset_defaults(self):
        for item in self.items:
            key = item.get("key")
            defaults = item.get("defaults") or {}
            for side in ("top", "bottom", "left", "right"):
                spin = self.spins.get((key, side))
                if spin is not None and side in defaults:
                    spin.setValue(float(defaults[side]))

    def _save(self):
        items = {}
        for (key, side), spin in self.spins.items():
            items.setdefault(key, {})[side] = round(float(spin.value()), 2)
        if not items:
            dialogs.warn(self, "没有可保存的页边距设置")
            return
        try:
            self.page.api.put("/api/report-margins", {"items": items})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "页边距设置已保存，重新导出对应报表后生效")
        self.accept()


class RawInspectionExportDialog(QDialog):
    """稻谷检验报告导出选择框：每条入库明细生成一份报告。"""

    def __init__(self, page):
        super(RawInspectionExportDialog, self).__init__(page)
        self.page = page
        self.setWindowTitle("导出稻谷检验报告")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        tip = QLabel("每条入库明细生成一份报告，版式与模板一致。勾选后导出所选，或导出全部未作废入库明细。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.table = DataTable(self, checkable=True)
        self.table.set_columns([
            {"key": "report_no", "title": "检验编号", "width": 150},
            {"key": "inbound_date", "title": "入库日期", "width": 100},
            {"key": "ticket_no", "title": "检斤单号", "width": 135},
            {"key": "variety_name", "title": "品种", "width": 120},
            {"key": "net_weight", "title": "净重(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "farmer_name", "title": "农户", "width": 100},
            {"key": "handler", "title": "经手人", "width": 90},
        ])
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.btn_check_all = QPushButton("全选")
        self.btn_check_all.clicked.connect(self._check_all)
        self.btn_export_selected = QPushButton("导出所选")
        self.btn_export_selected.clicked.connect(self._export_selected)
        self.btn_export_all = QPushButton("导出全部")
        self.btn_export_all.clicked.connect(self._export_all)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.reject)
        actions.addWidget(self.btn_check_all)
        actions.addStretch(1)
        actions.addWidget(self.btn_export_selected)
        actions.addWidget(self.btn_export_all)
        actions.addWidget(self.btn_close)
        layout.addLayout(actions)
        self._load_rows()

    def _load_rows(self):
        try:
            rows = self.page.api.get("/api/raw-grain-inspections")
        except ApiError as exc:
            dialogs.error(self, exc.message)
            rows = []
        if not isinstance(rows, list):
            rows = []
        self.table.set_rows(list(reversed(rows)))
        has_rows = bool(rows)
        self.btn_export_selected.setEnabled(has_rows)
        self.btn_export_all.setEnabled(has_rows)

    def _check_all(self):
        for row in range(self.table._model.rowCount()):
            item = self.table._model.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.Checked)

    def _save_selected(self, ticket_ids, default_name):
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsx);;所有文件 (*.*)")
        if not path:
            return
        try:
            self.page.export_raw_grain_inspection_to(ticket_ids, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self.accept()

    def _export_selected(self):
        rows = self.table.checked_rows()
        ids = [int(r.get("id")) for r in rows if r.get("id")]
        if not ids:
            dialogs.warn(self, "请先勾选要导出的入库明细")
            return
        if len(ids) == 1:
            name = "稻谷检验报告_%s.xlsx" % (rows[0].get("ticket_no") or rows[0].get("report_no") or ids[0])
        else:
            name = "稻谷检验报告_%s.xlsx" % datetime.now().strftime("%Y%m%d")
        self._save_selected(ids, name)

    def _export_all(self):
        self._save_selected(None, "稻谷检验报告_全部_%s.xlsx" % datetime.now().strftime("%Y%m%d"))


class ReportsPage(BasePage):
    """报表与台账导出中心。"""

    module_key = "reports"

    def __init__(self, api, main_window):
        super(ReportsPage, self).__init__(api, main_window)
        self._last_result = None
        self._order_rows = []
        self._build_ui()
        self.refresh()

    # ---------------- 界面 ----------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
        layout.setSpacing(T.SPACE_CARD_GAP)

        # 结果条
        self.result_frame = QFrame()
        result_bar = QHBoxLayout(self.result_frame)
        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.btn_open_folder = QPushButton("打开所在文件夹")
        self.btn_open_folder.clicked.connect(self._open_folder)
        self.btn_open_excel = QPushButton("用 Excel 打开")
        self.btn_open_excel.clicked.connect(self._open_excel)
        result_bar.addWidget(self.result_label, 1)
        result_bar.addWidget(self.btn_open_folder)
        result_bar.addWidget(self.btn_open_excel)
        self.result_frame.hide()
        layout.addWidget(self.result_frame)

        body = QHBoxLayout()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(12)

        self.btn_map = {}

        # 页面设置
        group_layout = QGroupBox("页面设置")
        margins_bar = QHBoxLayout(group_layout)
        margins_hint = QLabel("按每种报表分别设置导出页面的上、下、左、右页边距（单位：毫米）。")
        margins_hint.setWordWrap(True)
        self.btn_report_margins = QPushButton("页边距设置")
        self.btn_report_margins.setObjectName("reportMarginsBtn")
        self.btn_report_margins.clicked.connect(self._edit_report_margins)
        margins_bar.addWidget(margins_hint, 1)
        margins_bar.addWidget(self.btn_report_margins)
        scroll_layout.addWidget(group_layout)

        # 全量数据
        group_full = QGroupBox("全量数据")
        full_grid = QGridLayout(group_full)
        self._add_button(full_grid, 0, "full_data", "全量数据完整导出 .xlsm", self._export_full_data)
        scroll_layout.addWidget(group_full)

        # 监管台账
        group_raw = QGroupBox("监管台账")
        raw_grid = QGridLayout(group_raw)
        self._add_button(raw_grid, 0, "raw_ledger", "原粮收购记录 .xlsm", self._export_raw_ledger)
        self._add_button(raw_grid, 1, "inspection", "进货查验记录 .xlsm", self._export_inspection)
        self._add_button(raw_grid, 2, "regulatory", "监管台账合并 .xlsm", self._export_regulatory)
        self._add_button(raw_grid, 3, "inbound", "入库明细 14 列 .xlsm", self._export_inbound)
        scroll_layout.addWidget(group_raw)

        # 原粮检验
        group_raw_inspection = QGroupBox("原粮检验")
        raw_inspection_grid = QGridLayout(group_raw_inspection)
        self._add_button(
            raw_inspection_grid, 0, "raw_grain_inspection",
            "稻谷检验报告 .xlsx", self._export_raw_grain_inspection,
        )
        scroll_layout.addWidget(group_raw_inspection)

        # 生产销售
        group_prod = QGroupBox("生产销售")
        prod_grid = QGridLayout(group_prod)
        self._add_button(prod_grid, 0, "production", "生产明细 .xlsm", self._export_production)
        self._add_button(prod_grid, 1, "sales", "销售记录 .xlsm", self._export_sales)
        scroll_layout.addWidget(group_prod)

        # 出库单
        group_order = QGroupBox("出库单")
        order_grid = QGridLayout(group_order)
        self._add_button(order_grid, 0, "workbook", "合并导出全部", self._export_workbook)
        self._add_button(order_grid, 1, "combined", "合并导出所选", self._export_combined)
        scroll_layout.addWidget(group_order)

        # 批次追溯
        group_trace = QGroupBox("批次追溯")
        trace_bar = QHBoxLayout()
        self.trace_keyword_edit = QLineEdit()
        self.trace_keyword_edit.setPlaceholderText("检斤单号 / 批次号 / 报告编号 / 出库单号 / 客户名称")
        self.btn_trace_export = QPushButton("按关键词导出追溯报告")
        self.btn_trace_export.clicked.connect(self._export_trace)
        trace_bar.addWidget(self.trace_keyword_edit, 1)
        trace_bar.addWidget(self.btn_trace_export)
        group_trace.setLayout(trace_bar)
        scroll_layout.addWidget(group_trace)

        scroll_layout.addStretch(1)
        scroll.setWidget(scroll_content)
        body.addWidget(scroll, 1)

        # 右侧：可勾选出库单
        right_box = QWidget()
        right_layout = QVBoxLayout(right_box)
        right_layout.addWidget(QLabel("出库单（勾选后合并导出所选）"))
        self.orders_table = DataTable(right_box, checkable=True)
        self.orders_table.set_columns([
            {"key": "order_no", "title": "出库单号", "width": 130},
            {"key": "order_date", "title": "日期", "width": 100},
            {"key": "sales_region", "title": "销售地区", "width": 120},
            {"key": "customer_name", "title": "企业名称", "width": 150},
            {"key": "total_weight", "title": "重量(吨)", "width": 100, "align": "right", "kind": "qty"},
            {"key": "total_amount", "title": "金额(元)", "width": 110, "align": "right", "kind": "money"},
        ])
        right_layout.addWidget(self.orders_table, 1)
        body.addWidget(right_box, 1)

        layout.addLayout(body, 1)

        self._apply_permissions()

    def _add_button(self, grid, row, key, label, callback):
        btn = QPushButton(label)
        btn.clicked.connect(callback)
        grid.addWidget(btn, row, 0)
        self.btn_map[key] = btn

    # ---------------- 权限 ----------------

    def _role(self):
        return (self.api.user or {}).get("role") or ""

    def _apply_permissions(self):
        role = self._role()
        # 各按钮可见角色；管理员全量
        visible = {
            "raw_ledger": ["管理员"],
            "inspection": ["管理员"],
            "regulatory": ["管理员"],
            "inbound": ["管理员"],
            "raw_grain_inspection": ["管理员"],
            "full_data": ["管理员"],
            "production": ["管理员", "生产员"],
            "sales": ["管理员", "生产员", "出库员"],
            "workbook": ["管理员", "出库员"],
            "combined": ["管理员", "出库员"],
            "trace": ["管理员", "生产员", "出库员"],
        }
        for key, btn in self.btn_map.items():
            btn.setEnabled(role in visible.get(key, ["管理员"]))
        self.btn_report_margins.setEnabled(role == "管理员")
        self.btn_trace_export.setEnabled(role in visible["trace"])
        self.trace_keyword_edit.setEnabled(role in visible["trace"])

    # ---------------- 数据 ----------------

    def refresh(self):
        try:
            self._order_rows = self.api.get("/api/orders")
        except ApiError:
            self._order_rows = []
        if not isinstance(self._order_rows, list):
            self._order_rows = []
        self.orders_table.set_rows(self._order_rows)
        self._apply_permissions()

    # ---------------- 导出核心方法（不弹框，直接落盘） ----------------

    def export_raw_ledger_to(self, path):
        result = self.api.download("/api/export/raw-ledger", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_inspection_to(self, path):
        result = self.api.download("/api/export/inspection", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_regulatory_to(self, path):
        result = self.api.download("/api/export/regulatory", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_inbound_to(self, path):
        result = self.api.download("/api/export/inbound", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_raw_grain_inspection_to(self, ticket_ids, path):
        params = {}
        if ticket_ids:
            params["ids"] = ",".join(str(int(i)) for i in ticket_ids)
        result = self.api.download(
            "/api/export/raw-grain-inspection", params=params, save_path=path)
        out = {"path": result.get("path") or path, "size": result.get("size", 0)}
        self._last_result = out
        self.result_label.setText("已导出：%s（%d 字节）" % (out["path"], out["size"]))
        self.result_frame.show()
        return out

    def export_full_data_to(self, path):
        result = self.api.download("/api/export/full-data", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_production_to(self, path):
        result = self.api.download("/api/export/production", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_sales_to(self, path):
        result = self.api.download("/api/export/sales", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_workbook_to(self, path):
        result = self.api.download("/api/export/workbook", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_combined_to(self, order_ids, path):
        ids = list(order_ids or [])
        if not ids:
            raise ApiError("请先勾选要合并导出的出库单")
        raw_body, _ = self.api._request_raw(
            "POST", "/api/export/combined", data={"order_ids": ids})
        with open(path, "wb") as fh:
            fh.write(raw_body)
        return {"path": path, "size": len(raw_body)}

    def export_trace_to(self, keyword, path):
        result = self.api.download(
            "/api/trace/export", params={"q": keyword or ""}, save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    # ---------------- 交互入口 ----------------

    def _run_export(self, default_name, method):
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = method(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._last_result = result
        self.result_label.setText("已导出：%s（%d 字节）" % (result["path"], result["size"]))
        self.result_frame.show()

    def _export_raw_ledger(self):
        self._run_export("原粮收购记录.xlsm", self.export_raw_ledger_to)

    def _export_inspection(self):
        self._run_export("进货查验记录.xlsm", self.export_inspection_to)

    def _edit_report_margins(self):
        ReportMarginsDialog(self).exec_()

    def _export_regulatory(self):
        self._run_export("监管台账.xlsm", self.export_regulatory_to)

    def _export_inbound(self):
        self._run_export("入库明细.xlsm", self.export_inbound_to)

    def _export_raw_grain_inspection(self):
        RawInspectionExportDialog(self).exec_()

    def _export_full_data(self):
        self._run_export("全量数据_%s.xlsm" % datetime.now().strftime("%Y%m%d"),
                         self.export_full_data_to)

    def _export_production(self):
        self._run_export("生产明细.xlsm", self.export_production_to)

    def _export_sales(self):
        self._run_export("销售记录.xlsm", self.export_sales_to)

    def _export_workbook(self):
        self._run_export("合并导出_全部.xlsm", self.export_workbook_to)

    def _export_combined(self):
        ids = [r.get("id") for r in self.orders_table.checked_rows() if r.get("id")]
        if not ids:
            dialogs.warn(self, "请先勾选要合并导出的出库单")
            return
        path = dialogs.choose_save_path(
            self, "合并导出_所选.xlsm", "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_combined_to(ids, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._last_result = result
        self.result_label.setText("已导出：%s（%d 字节）" % (result["path"], result["size"]))
        self.result_frame.show()

    def _export_trace(self):
        keyword = self.trace_keyword_edit.text().strip()
        path = dialogs.choose_save_path(
            self, "批次追溯报告.xlsm", "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_trace_to(keyword, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._last_result = result
        self.result_label.setText("已导出：%s（%d 字节）" % (result["path"], result["size"]))
        self.result_frame.show()

    def on_export(self):
        """Ctrl+E：按角色默认导出生产明细或销售记录。"""
        role = self._role()
        if role in ("管理员", "生产员"):
            self._export_production()
        else:
            self._export_sales()

    def _open_folder(self):
        if not self._last_result:
            return
        path = self._last_result.get("path")
        if path:
            dialogs.open_folder(os.path.dirname(os.path.normpath(path)))

    def _open_excel(self):
        if not self._last_result:
            return
        dialogs.open_file(self._last_result.get("path"))
