# -*- coding: utf-8 -*-
"""出厂检验中心 → 导出中心页签。

只聚合现有导出接口和页边距设置，不新增打印版式；已有打印入口仍保留在
「进货查验记录」「出厂检验报告」页签中。
"""

import os
from datetime import datetime

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QGroupBox, QFrame, QScrollArea,
)

from ..api_client import ApiError
from .data_table import DataTable
from . import dialogs
from .export_actions import (
    EXPORT_ROLES, ReportMarginsDialog, RawInspectionExportDialog,
    InspectionReportsExportDialog, InboundFilterDialog,
)


class ExportCenterPanel(QWidget):
    """出厂检验中心内的导出中心页签。"""

    def __init__(self, page):
        super(ExportCenterPanel, self).__init__(page)
        self.page = page
        self._last_result = None
        self.btn_map = {}
        self._build_ui()
        self.apply_permissions()

    # ---------------- 界面 ----------------
    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.result_frame = QFrame()
        result_bar = QHBoxLayout(self.result_frame)
        result_bar.setContentsMargins(0, 0, 0, 0)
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

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        scroll_layout = QVBoxLayout(content)
        scroll_layout.setContentsMargins(0, 0, 4, 0)
        scroll_layout.setSpacing(8)

        # 页面设置
        group_page = QGroupBox("页面设置")
        page_bar = QHBoxLayout(group_page)
        hint = QLabel("按每种报表分别设置导出页面的上、下、左、右页边距（单位：毫米），保存后再次导出时生效。")
        hint.setWordWrap(True)
        self.btn_report_margins = QPushButton("页边距设置")
        self.btn_report_margins.setObjectName("inspectionMarginsBtn")
        self.btn_report_margins.clicked.connect(self._open_margins)
        page_bar.addWidget(hint, 1)
        page_bar.addWidget(self.btn_report_margins)
        scroll_layout.addWidget(group_page)

        # 检验单证
        group_docs = QGroupBox("检验单证")
        docs_grid = QGridLayout(group_docs)
        self._add_button(
            docs_grid, 0, 0, "inspection_reports",
            "出厂检验报告（单份 / 勾选 / 全部）.xlsm", self._open_reports_dialog)
        self._add_button(
            docs_grid, 0, 1, "inspection",
            "进货查验记录 .xlsm", self._export_inspection)
        self._add_button(
            docs_grid, 1, 0, "raw_grain_inspection",
            "稻谷检验报告（勾选 / 全部）.xlsx", self._open_raw_inspection_dialog)
        scroll_layout.addWidget(group_docs)

        # 业务台账
        group_biz = QGroupBox("业务台账")
        biz_grid = QGridLayout(group_biz)
        self._add_button(
            biz_grid, 0, 0, "raw_ledger", "原粮收购记录 .xlsm", self._export_raw_ledger)
        self._add_button(
            biz_grid, 0, 1, "inbound", "入库明细 14 列 .xlsm", self._open_inbound_dialog)
        self._add_button(
            biz_grid, 1, 0, "regulatory", "监管台账合并 .xlsm", self._export_regulatory)
        self._add_button(
            biz_grid, 1, 1, "production", "生产明细 .xlsm", self._export_production)
        self._add_button(
            biz_grid, 2, 0, "sales", "销售记录 .xlsm", self._export_sales)
        self._add_button(
            biz_grid, 2, 1, "full_data", "全量数据完整导出 .xlsm", self._export_full_data)
        trace_bar = QHBoxLayout()
        self.trace_keyword_edit = QLineEdit()
        self.trace_keyword_edit.setPlaceholderText("检斤单号 / 批次号 / 报告编号 / 出库单号 / 客户名称")
        self.btn_trace_export = QPushButton("按关键词导出批次追溯报告 .xlsm")
        self.btn_trace_export.clicked.connect(self._export_trace)
        trace_bar.addWidget(self.trace_keyword_edit, 1)
        trace_bar.addWidget(self.btn_trace_export)
        biz_grid.addLayout(trace_bar, 3, 0, 1, 2)
        self.btn_map["trace"] = self.btn_trace_export
        scroll_layout.addWidget(group_biz)

        # 出库单
        group_order = QGroupBox("出库单")
        order_layout = QVBoxLayout(group_order)
        order_tip = QLabel("勾选一张点“导出单张”；勾选多张点“合并导出所选”；“合并导出全部”导出全部出库单。")
        order_tip.setWordWrap(True)
        order_layout.addWidget(order_tip)
        self.orders_table = DataTable(group_order, checkable=True)
        self.orders_table.set_columns([
            {"key": "order_no", "title": "出库单号", "width": 130},
            {"key": "order_date", "title": "日期", "width": 100},
            {"key": "sales_region", "title": "销售地区", "width": 120},
            {"key": "customer_name", "title": "企业名称", "width": 150},
            {"key": "total_weight", "title": "重量(吨)", "width": 100, "align": "right", "kind": "qty"},
            {"key": "total_amount", "title": "金额(元)", "width": 110, "align": "right", "kind": "money"},
        ])
        self.orders_table.setMinimumHeight(170)
        order_layout.addWidget(self.orders_table, 1)
        order_bar = QHBoxLayout()
        self.btn_order_single = QPushButton("导出单张")
        self.btn_order_single.clicked.connect(self._export_order_single)
        self.btn_combined = QPushButton("合并导出所选")
        self.btn_combined.clicked.connect(self._export_combined)
        self.btn_workbook = QPushButton("合并导出全部")
        self.btn_workbook.clicked.connect(self._export_workbook)
        order_bar.addWidget(self.btn_order_single)
        order_bar.addWidget(self.btn_combined)
        order_bar.addWidget(self.btn_workbook)
        order_bar.addStretch(1)
        order_layout.addLayout(order_bar)
        self.btn_map["order_single"] = self.btn_order_single
        self.btn_map["combined"] = self.btn_combined
        self.btn_map["workbook"] = self.btn_workbook
        scroll_layout.addWidget(group_order)

        scroll_layout.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

    def _add_button(self, grid, row, col, key, text, callback):
        btn = QPushButton(text)
        btn.clicked.connect(callback)
        grid.addWidget(btn, row, col)
        self.btn_map[key] = btn

    # ---------------- 权限与数据 ----------------
    def _role(self):
        fn = getattr(self.page, "_role", None)
        if callable(fn):
            return fn()
        return (self.page.api.user or {}).get("role") or ""

    def apply_permissions(self):
        role = self._role()
        for key, btn in self.btn_map.items():
            btn.setEnabled(role in EXPORT_ROLES.get(key, ["管理员"]))
        self.btn_report_margins.setEnabled(role == "管理员")
        trace_ok = role in EXPORT_ROLES.get("trace", ["管理员"])
        self.trace_keyword_edit.setEnabled(trace_ok)

    def refresh(self):
        try:
            rows = self.page.api.get("/api/orders")
        except ApiError:
            rows = []
        if not isinstance(rows, list):
            rows = []
        self.orders_table.set_rows(rows)
        self.apply_permissions()

    # ---------------- 结果条 ----------------
    def show_result(self, result):
        if not result:
            return
        self._last_result = result
        if hasattr(self.page, "_last_result"):
            self.page._last_result = result
        path = result.get("path") or ""
        size = int(result.get("size") or 0)
        self.result_label.setText("已导出：%s（%d 字节）" % (path, size))
        self.result_frame.show()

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

    # ---------------- 导出动作 ----------------
    def _run_export(self, default_name, method, file_filter=None):
        path = dialogs.choose_save_path(
            self.page, default_name,
            file_filter or "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = method(path)
        except ApiError as exc:
            dialogs.error(self.page, exc.message)
            return
        self.show_result(result)

    def _open_margins(self):
        ReportMarginsDialog(self.page).exec_()

    def _open_reports_dialog(self):
        InspectionReportsExportDialog(self.page).exec_()

    def _open_raw_inspection_dialog(self):
        RawInspectionExportDialog(self.page).exec_()

    def _open_inbound_dialog(self):
        InboundFilterDialog(self.page).exec_()

    def _export_inspection(self):
        self._run_export("进货查验记录.xlsm", self.page.export_inspection_to)

    def _export_raw_ledger(self):
        self._run_export("原粮收购记录.xlsm", self.page.export_raw_ledger_to)

    def _export_regulatory(self):
        self._run_export("监管台账.xlsm", self.page.export_regulatory_to)

    def _export_production(self):
        self._run_export("生产明细.xlsm", self.page.export_production_to)

    def _export_sales(self):
        self._run_export("销售记录.xlsm", self.page.export_sales_to)

    def _export_full_data(self):
        self._run_export(
            "全量数据_%s.xlsm" % datetime.now().strftime("%Y%m%d"),
            self.page.export_full_data_to)

    def _export_trace(self):
        keyword = self.trace_keyword_edit.text().strip()
        self._run_export(
            "批次追溯报告.xlsm",
            lambda path: self.page.export_trace_to(keyword, path))

    def _checked_order_rows(self):
        try:
            return self.orders_table.checked_rows()
        except Exception:
            return []

    def _export_order_single(self):
        rows = self._checked_order_rows()
        if len(rows) != 1:
            dialogs.warn(self.page, "请勾选一张要导出的出库单")
            return
        row = rows[0]
        order_id = row.get("id")
        if not order_id:
            dialogs.warn(self.page, "未找到出库单 ID")
            return
        order_no = row.get("order_no") or order_id
        self._run_export(
            "出库单_%s.xlsm" % order_no,
            lambda path: self.page.export_order_to(order_id, path))

    def _export_combined(self):
        ids = [r.get("id") for r in self._checked_order_rows() if r.get("id")]
        if not ids:
            dialogs.warn(self.page, "请先勾选要合并导出的出库单")
            return
        self._run_export(
            "合并导出_所选.xlsm",
            lambda path: self.page.export_combined_to(ids, path))

    def _export_workbook(self):
        self._run_export("合并导出_全部.xlsm", self.page.export_workbook_to)