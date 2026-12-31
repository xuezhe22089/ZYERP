# -*- coding: utf-8 -*-
"""报表导出页面：统一聚合成品检验、监管台账、生产销售和出库单导出。

导出核心方法与弹窗位于 `desktop/widgets/export_actions.py`。原「出厂检验中心
→ 导出中心」的全部导出功能已迁入本页，出厂检验中心仅保留记录和报告页签。

类: ReportsPage(BasePage)
构造: ReportsPage(api, main_window)
"""

import os
from datetime import datetime

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QGroupBox, QFrame, QScrollArea,
)

from ..api_client import ApiError
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets import dialogs
from ..widgets.export_actions import (
    EXPORT_ROLES, ExportActionsMixin, ReportMarginsDialog,
    RawInspectionExportDialog, InspectionReportsExportDialog,
    InboundFilterDialog,
)
from .. import theme as T


class ReportsPage(ExportActionsMixin, BasePage):
    """报表与台账导出页面。"""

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

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(12)

        self.btn_map = {}

        # 页面设置
        group_page = QGroupBox("页面设置")
        page_bar = QHBoxLayout(group_page)
        hint = QLabel("按每种报表分别设置导出页面的上、下、左、右页边距（单位：毫米），保存后再次导出时生效。")
        hint.setWordWrap(True)
        self.btn_report_margins = QPushButton("页边距设置")
        self.btn_report_margins.setObjectName("reportMarginsBtn")
        self.btn_report_margins.clicked.connect(self._edit_report_margins)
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
            "稻谷检验报告（勾选 / 全部）.xlsx", self._export_raw_grain_inspection)
        scroll_layout.addWidget(group_docs)

        # 监管台账
        group_raw = QGroupBox("监管台账")
        raw_grid = QGridLayout(group_raw)
        self._add_button(raw_grid, 0, 0, "raw_ledger", "原粮收购记录 .xlsm", self._export_raw_ledger)
        self._add_button(raw_grid, 0, 1, "inbound", "入库明细 14 列 .xlsm", self._export_inbound)
        self._add_button(raw_grid, 1, 0, "regulatory", "监管台账合并 .xlsm", self._export_regulatory)
        scroll_layout.addWidget(group_raw)

        # 生产销售
        group_prod = QGroupBox("生产销售")
        prod_grid = QGridLayout(group_prod)
        self._add_button(prod_grid, 0, 0, "production", "生产明细 .xlsm", self._export_production)
        self._add_button(prod_grid, 0, 1, "retention_ledger", "产品留样台账 .xlsm", self._export_retention_ledger)
        self._add_button(prod_grid, 1, 0, "sales", "销售记录 .xlsm", self._export_sales)
        self._add_button(prod_grid, 1, 1, "full_data", "全量数据完整导出 .xlsm", self._export_full_data)
        trace_bar = QHBoxLayout()
        self.trace_keyword_edit = QLineEdit()
        self.trace_keyword_edit.setPlaceholderText("检斤单号 / 批次号 / 报告编号 / 出库单号 / 客户名称")
        self.trace_keyword_edit.setMinimumWidth(320)
        self.trace_keyword_edit.setMaximumWidth(420)
        self.btn_trace_export = QPushButton("按关键词导出批次追溯报告 .xlsm")
        self.btn_trace_export.clicked.connect(self._export_trace)
        trace_bar.addWidget(self.trace_keyword_edit)
        trace_bar.addWidget(self.btn_trace_export)
        trace_bar.addStretch(1)
        prod_grid.addLayout(trace_bar, 2, 0, 1, 2)
        self.btn_map["trace"] = self.btn_trace_export
        scroll_layout.addWidget(group_prod)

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
        self.orders_table.setMinimumHeight(230)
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
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

        self._apply_permissions()

    def _add_button(self, grid, row, col, key, label, callback):
        btn = QPushButton(label)
        btn.clicked.connect(callback)
        grid.addWidget(btn, row, col)
        self.btn_map[key] = btn

    # ---------------- 权限 ----------------

    def _role(self):
        return (self.api.user or {}).get("role") or ""

    def _apply_permissions(self):
        role = self._role()
        for key, btn in self.btn_map.items():
            btn.setEnabled(role in EXPORT_ROLES.get(key, ["管理员"]))
        self.btn_report_margins.setEnabled(role == "管理员")
        trace_ok = role in EXPORT_ROLES.get("trace", ["管理员"])
        self.btn_trace_export.setEnabled(trace_ok)
        self.trace_keyword_edit.setEnabled(trace_ok)

    def apply_permissions(self):
        self._apply_permissions()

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

    # ---------------- 结果条 ----------------

    def _record_export_result(self, result):
        if not result:
            return
        self._last_result = result
        path = result.get("path") or ""
        size = int(result.get("size") or 0)
        self.result_label.setText("已导出：%s（%d 字节）" % (path, size))
        self.result_frame.show()

    def show_result(self, result):
        self._record_export_result(result)

    # ---------------- 交互入口 ----------------

    def _run_export(self, default_name, method, file_filter=None):
        path = dialogs.choose_save_path(
            self, default_name,
            file_filter or "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = method(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._record_export_result(result)

    def _open_margins(self):
        ReportMarginsDialog(self).exec_()

    def _edit_report_margins(self):
        self._open_margins()

    def _open_reports_dialog(self):
        InspectionReportsExportDialog(self).exec_()

    def _open_raw_inspection_dialog(self):
        RawInspectionExportDialog(self).exec_()

    def _open_inbound_dialog(self):
        InboundFilterDialog(self).exec_()

    def _export_raw_ledger(self):
        self._run_export("原粮收购记录.xlsm", self.export_raw_ledger_to)

    def _export_inspection(self):
        self._run_export("进货查验记录.xlsm", self.export_inspection_to)

    def _export_regulatory(self):
        self._run_export("监管台账.xlsm", self.export_regulatory_to)

    def _export_inbound(self):
        self._open_inbound_dialog()

    def _export_raw_grain_inspection(self):
        self._open_raw_inspection_dialog()

    def _export_full_data(self):
        self._run_export(
            "全量数据_%s.xlsm" % datetime.now().strftime("%Y%m%d"),
            self.export_full_data_to)

    def _export_production(self):
        self._run_export("生产明细.xlsm", self.export_production_to)

    def _export_retention_ledger(self):
        self._run_export("产品留样台账.xlsm", self.export_retention_ledger_to)

    def _export_sales(self):
        self._run_export("销售记录.xlsm", self.export_sales_to)

    def _export_workbook(self):
        self._run_export("合并导出_全部.xlsm", self.export_workbook_to)

    def _checked_order_rows(self):
        try:
            return self.orders_table.checked_rows()
        except Exception:
            return []

    def _export_order_single(self):
        rows = self._checked_order_rows()
        if len(rows) != 1:
            dialogs.warn(self, "请勾选一张要导出的出库单")
            return
        row = rows[0]
        order_id = row.get("id")
        if not order_id:
            dialogs.warn(self, "未找到出库单 ID")
            return
        order_no = row.get("order_no") or order_id
        self._run_export(
            "出库单_%s.xlsm" % order_no,
            lambda path: self.export_order_to(order_id, path))

    def _export_combined(self):
        ids = [r.get("id") for r in self._checked_order_rows() if r.get("id")]
        if not ids:
            dialogs.warn(self, "请先勾选要合并导出的出库单")
            return
        self._run_export(
            "合并导出_所选.xlsm",
            lambda path: self.export_combined_to(ids, path))

    def _export_trace(self):
        keyword = self.trace_keyword_edit.text().strip()
        self._run_export(
            "批次追溯报告.xlsm",
            lambda path: self.export_trace_to(keyword, path))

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