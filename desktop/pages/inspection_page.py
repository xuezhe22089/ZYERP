# -*- coding: utf-8 -*-
"""出厂检验中心页面（契约 5.3）：进货查验记录 + 出厂检验报告 + 导出中心。

类: InspectionPage(BasePage)
构造: InspectionPage(api, main_window)
"""

import random
from datetime import datetime

from PyQt5.QtCore import Qt, QDate, QEvent
from PyQt5 import sip
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QDateEdit, QPlainTextEdit, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextBrowser, QHeaderView,
    QSplitter, QCheckBox, QScrollArea, QSizePolicy,
)

from ..api_client import ApiError
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.right_panel import RightPanel
from ..widgets import dialogs
from ..widgets.export_actions import ExportActionsMixin
from ..widgets.export_center import ExportCenterPanel
from .. import printing
from .. import theme as T


def _esc(text):
    return (str(text or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _fmt_qty(value):
    try:
        return ("%.3f" % float(value)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value if value is not None else "")


def _fmt_weight(value):
    try:
        return "%.2f" % float(value)
    except (TypeError, ValueError):
        return str(value if value is not None else "")


def _fmt_spec_kg(value):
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


ITEM_COLUMNS = ["序号", "检验项目", "计量单位", "标准要求", "实测值", "单项结论"]


class InspectionPage(ExportActionsMixin, BasePage):
    """进货查验记录预览 + 出厂检验报告录入签发 + 导出中心。"""

    module_key = "inspection"

    def __init__(self, api, main_window):
        super(InspectionPage, self).__init__(api, main_window)
        self._last_result = None
        self._settings = {}
        self._lots = []
        self._records = []
        self._reports = []
        self._current_report = None
        self._current_lot = None
        self._upstream = {"raw_lots": [], "production": {}}
        self._items = []
        self._active_right_panel = None
        self._build_ui()
        self.refresh()

    # ---------------- 界面 ----------------

    def _build_ui(self):
        # 检验页字段/行数多：本页控件紧凑化（主题默认输入高约 40px，
        # 1280x760 下表头表单+12 行必然溢出滚动）。只改尺寸不改配色。
        self.setStyleSheet(
            "QLineEdit, QComboBox, QDateEdit, QPlainTextEdit {"
            " min-height: 18px; padding: 2px 8px; }"
            "QPushButton { min-height: 18px; padding: 3px 10px; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        # Tab1 进货查验记录
        self.records_tab = QWidget()
        rec_layout = QVBoxLayout(self.records_tab)
        rec_bar = QHBoxLayout()
        self.btn_rec_preview = QPushButton("打印预览")
        self.btn_rec_preview.clicked.connect(self._preview_record)
        self.btn_rec_export = QPushButton("导出入库查验记录")
        self.btn_rec_export.clicked.connect(self._export_record)
        rec_bar.addWidget(self.btn_rec_preview)
        rec_bar.addWidget(self.btn_rec_export)
        rec_bar.addStretch(1)
        rec_layout.addLayout(rec_bar)

        rec_split = QSplitter(Qt.Horizontal)
        self.records_table = DataTable(self.records_tab)
        self.records_table.set_columns([
            {"key": "ticket_no", "title": "检斤单号", "width": 130},
            {"key": "inbound_date", "title": "入库日期", "width": 100},
            {"key": "variety_name", "title": "品种", "width": 130},
            {"key": "farmer_name", "title": "农户", "width": 120},
            {"key": "net_weight", "title": "净重(吨)", "width": 100, "align": "right", "kind": "qty"},
            {"key": "buyer", "title": "采购员", "width": 100},
        ])
        self.records_table.row_activated.connect(self._show_record_preview)

        self.inspection_preview = QTextBrowser()
        rec_split.addWidget(self.records_table)
        rec_split.addWidget(self.inspection_preview)
        rec_split.setStretchFactor(0, 1)
        rec_split.setStretchFactor(1, 1)
        rec_layout.addWidget(rec_split, 1)
        self.tabs.addTab(self.records_tab, "进货查验记录")

        # Tab2 出厂检验报告
        self.report_tab = QWidget()
        rep_layout = QVBoxLayout(self.report_tab)
        rep_layout.setContentsMargins(8, 6, 8, 6)
        rep_layout.setSpacing(6)

        top_bar = QHBoxLayout()
        self.lot_combo = QComboBox()
        self.lot_combo.setMinimumWidth(170)
        self.lot_combo.currentIndexChanged.connect(self._on_lot_combo_changed)
        self.btn_pick_lot = QPushButton("选择成品批次")
        self.btn_pick_lot.clicked.connect(self._pick_lot)
        self.show_inspected_check = QCheckBox("显示已检验合格批次")
        self.show_inspected_check.stateChanged.connect(lambda _s: self._reload_lots())
        self.btn_toggle_reports = QPushButton("报告列表")
        self.btn_toggle_reports.setCheckable(True)
        self.btn_toggle_reports.setToolTip("显示/隐藏右侧出厂检验报告列表")
        self.btn_toggle_reports.toggled.connect(self._toggle_reports)
        top_bar.setSpacing(6)
        top_bar.addWidget(QLabel("成品批次"))
        top_bar.addWidget(self.lot_combo, 1)
        top_bar.addWidget(self.show_inspected_check)
        top_bar.addWidget(self.btn_pick_lot)
        top_bar.addWidget(self.btn_toggle_reports)
        rep_layout.addLayout(top_bar)

        body_split = QSplitter(Qt.Horizontal)
        self.body_split = body_split
        left_box = QWidget()
        left_outer = QVBoxLayout(left_box)
        left_outer.setContentsMargins(0, 0, 0, 0)
        left_outer.setSpacing(6)
        # 表头 11 行字段默认折叠成一行摘要（默认值已带出，偶尔才改），
        # 把高度让给 12 项检验表：1280x760 下 12 行一次看全、免竖滚；
        # 展开时表单在限高滚动区内，不把表格挤出屏幕。
        summary_bar = QHBoxLayout()
        summary_bar.setSpacing(6)
        self.summary_label = QLabel("未选择成品批次")
        self.summary_label.setWordWrap(False)
        self.summary_label.setMinimumWidth(0)
        self.btn_toggle_form = QPushButton("展开表头编辑")
        self.btn_toggle_form.setCheckable(True)
        self.btn_toggle_form.toggled.connect(self._toggle_form)
        self.btn_autofill = QPushButton("一键填合格值")
        self.btn_autofill.setToolTip(
            "按标准要求随机生成合格实测值并全部判定合格；"
            "每点一次重新随机，填完仍可手动修改")
        self.btn_autofill.clicked.connect(self.autofill_qualified_values)
        summary_bar.addWidget(self.summary_label, 1)
        summary_bar.addWidget(self.btn_autofill)
        summary_bar.addWidget(self.btn_toggle_form)
        left_outer.addLayout(summary_bar)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QScrollArea.NoFrame)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.form_scroll.setMaximumHeight(230)
        left_content = QWidget()
        left_layout = QVBoxLayout(left_content)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(6)
        self.form_scroll.setWidget(left_content)
        self.form_scroll.setVisible(False)
        left_outer.addWidget(self.form_scroll)

        # 产品信息只读区
        info_grid = QGridLayout()
        info_grid.setSpacing(4)
        self.product_name_label = QLineEdit()
        self.product_name_label.setReadOnly(True)
        self.spec_label = QLineEdit()
        self.spec_label.setReadOnly(True)
        self.batch_label = QLineEdit()
        self.batch_label.setReadOnly(True)
        self.production_date_label = QLineEdit()
        self.production_date_label.setReadOnly(True)
        self.standard_label = QLineEdit()
        self.standard_label.setReadOnly(True)
        self.grade_label = QLineEdit()
        self.grade_label.setReadOnly(True)
        self.seq_label = QLineEdit()
        self.seq_label.setReadOnly(True)
        info_grid.addWidget(QLabel("产品名称"), 0, 0)
        info_grid.addWidget(self.product_name_label, 0, 1)
        info_grid.addWidget(QLabel("规格"), 0, 2)
        info_grid.addWidget(self.spec_label, 0, 3)
        info_grid.addWidget(QLabel("批次号"), 1, 0)
        info_grid.addWidget(self.batch_label, 1, 1)
        info_grid.addWidget(QLabel("生产日期"), 1, 2)
        info_grid.addWidget(self.production_date_label, 1, 3)
        info_grid.addWidget(QLabel("执行标准"), 2, 0)
        info_grid.addWidget(self.standard_label, 2, 1)
        info_grid.addWidget(QLabel("质量等级"), 2, 2)
        info_grid.addWidget(self.grade_label, 2, 3)
        info_grid.addWidget(QLabel("生产序号"), 3, 0)
        info_grid.addWidget(self.seq_label, 3, 1)
        left_layout.addLayout(info_grid)

        # 报告表头字段
        form_grid = QGridLayout()
        form_grid.setSpacing(4)
        self.report_no_edit = QLineEdit()
        self.category_edit = QLineEdit()
        self.sampling_method_edit = QLineEdit()
        self.sampler_edit = QLineEdit()
        self.sampling_place_edit = QLineEdit()
        self.sampling_date = QDateEdit()
        self.sampling_date.setCalendarPopup(True)
        self.sampling_date.setDisplayFormat("yyyy-MM-dd")
        self.sampling_qty_edit = QLineEdit()
        self.sampling_qty_edit.setReadOnly(True)
        self.sampling_base_edit = QLineEdit()
        self.inspector_edit = QLineEdit()
        self.approver_edit = QLineEdit()
        self.issue_date = QDateEdit()
        self.issue_date.setCalendarPopup(True)
        self.issue_date.setDisplayFormat("yyyy-MM-dd")
        self.conclusion_edit = QPlainTextEdit()
        self.conclusion_edit.setMaximumHeight(34)

        form_grid.addWidget(QLabel("报告编号"), 0, 0)
        form_grid.addWidget(self.report_no_edit, 0, 1)
        form_grid.addWidget(QLabel("检验类别"), 0, 2)
        form_grid.addWidget(self.category_edit, 0, 3)
        form_grid.addWidget(QLabel("抽样方式"), 1, 0)
        form_grid.addWidget(self.sampling_method_edit, 1, 1)
        form_grid.addWidget(QLabel("抽样人"), 1, 2)
        form_grid.addWidget(self.sampler_edit, 1, 3)
        form_grid.addWidget(QLabel("抽样地点"), 2, 0)
        form_grid.addWidget(self.sampling_place_edit, 2, 1)
        form_grid.addWidget(QLabel("抽样日期"), 2, 2)
        form_grid.addWidget(self.sampling_date, 2, 3)
        form_grid.addWidget(QLabel("抽样数量"), 3, 0)
        form_grid.addWidget(self.sampling_qty_edit, 3, 1)
        form_grid.addWidget(QLabel("抽样基数"), 3, 2)
        form_grid.addWidget(self.sampling_base_edit, 3, 3)
        form_grid.addWidget(QLabel("检验员"), 4, 0)
        form_grid.addWidget(self.inspector_edit, 4, 1)
        form_grid.addWidget(QLabel("批准人"), 4, 2)
        form_grid.addWidget(self.approver_edit, 4, 3)
        form_grid.addWidget(QLabel("签发日期"), 5, 0)
        form_grid.addWidget(self.issue_date, 5, 1)
        form_grid.addWidget(QLabel("检验结论"), 6, 0)
        form_grid.addWidget(self.conclusion_edit, 6, 1, 1, 3)
        left_layout.addLayout(form_grid)

        # 12 项检验项目表：占满左侧剩余高度，行高/列宽随窗口自适应
        # （见 _fit_items_table），1280 窗口化与大窗口最大化都不横滚、
        # 尽量不竖滚。序号列已有，隐藏行头再省 40px 宽。
        self.items_table = QTableWidget(0, len(ITEM_COLUMNS))
        self.items_table.setHorizontalHeaderLabels(ITEM_COLUMNS)
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.verticalHeader().setDefaultSectionSize(32)
        header = self.items_table.horizontalHeader()
        header.setFixedHeight(30)
        header.setMinimumSectionSize(30)
        for col, width in enumerate((42, 140, 64, 170, 140, 120)):
            self.items_table.setColumnWidth(col, width)
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        self.items_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items_table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.items_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        left_outer.addWidget(self.items_table, 1)

        # 操作按钮
        btn_bar = QHBoxLayout()
        self.btn_save_draft = QPushButton("保存草稿")
        self.btn_save_draft.clicked.connect(self.save_draft)
        self.btn_save_sign = QPushButton("保存并签发")
        self.btn_save_sign.clicked.connect(self.save_sign)
        self.btn_print_report = QPushButton("打印预览")
        self.btn_print_report.clicked.connect(self.on_print_preview)
        self.btn_export_report = QPushButton("导出 .xlsm")
        self.btn_export_report.clicked.connect(self.on_export)
        self.btn_new_report = QPushButton("新建报告")
        self.btn_new_report.clicked.connect(self.new_report)
        self.btn_void_report = QPushButton("作废报告")
        self.btn_void_report.clicked.connect(self._void_current)
        btn_bar.setSpacing(6)
        for btn in (self.btn_save_draft, self.btn_save_sign, self.btn_print_report,
                    self.btn_export_report, self.btn_new_report, self.btn_void_report):
            # 报告列表展开时左栏变窄：按钮可收缩，文字不裁切
            btn.setMinimumWidth(0)
            btn.setStyleSheet("padding: 3px 4px;")
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            btn_bar.addWidget(btn, 1)
        left_outer.addLayout(btn_bar)

        body_split.addWidget(left_box)

        # 右侧：报告列表 + 上游提示。默认收起（上游在主窗口右栏已有），
        # 否则 1280 下左栏只剩约 430px，实测/结论列被挤出横滚；
        # 点顶部「报告列表」展开选历史报告。
        right_box = QWidget()
        self.right_box = right_box
        right_box.setMinimumWidth(0)
        right_layout = QVBoxLayout(right_box)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.reports_table = DataTable(right_box, checkable=True, multi_select=True)
        self.reports_table.set_columns([
            {"key": "select", "title": "选择", "width": 48, "align": "center"},
            {"key": "report_no", "title": "报告编号", "width": 130},
            {"key": "product_name", "title": "产品", "width": 130},
            {"key": "spec_kg", "title": "规格(kg)", "width": 80, "align": "center"},
            {"key": "batch_no", "title": "批次", "width": 110},
            {"key": "report_status", "title": "状态", "width": 80, "align": "center"},
            {"key": "result", "title": "结果", "width": 80, "align": "center"},
            {"key": "inspector", "title": "检验员", "width": 90},
            {"key": "issue_date", "title": "签发日期", "width": 100},
            {"key": "shipped", "title": "已发货", "width": 70, "align": "center", "kind": "bool"},
            {"key": "locked", "title": "锁定", "width": 70, "align": "center", "kind": "bool"},
        ])
        self.reports_table.clicked.connect(self._on_report_row_clicked)
        self.reports_table._model.itemChanged.connect(self._on_report_check_changed)
        self.report_list_label = QLabel("报告列表")
        report_list_bar = QHBoxLayout()
        report_list_bar.setContentsMargins(0, 0, 0, 0)
        report_list_bar.setSpacing(4)
        report_list_bar.addWidget(self.report_list_label)
        report_list_bar.addStretch(1)
        self.btn_export_checked_reports = QPushButton("导出勾选")
        self.btn_export_checked_reports.setToolTip("导出报告中已勾选的出厂检验报告")
        self.btn_export_checked_reports.clicked.connect(self._export_checked_reports)
        self.btn_export_all_reports = QPushButton("导出全部")
        self.btn_export_all_reports.setToolTip("导出全部有效出厂检验报告，默认不含已作废")
        self.btn_export_all_reports.clicked.connect(self._export_all_reports)
        for btn in (self.btn_export_checked_reports, self.btn_export_all_reports):
            btn.setMinimumWidth(0)
            btn.setStyleSheet("padding: 2px 6px;")
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            report_list_bar.addWidget(btn)
        self.upstream_panel = RightPanel(right_box)
        self.upstream_panel.set_title("上游原粮批次与领用")
        right_layout.addLayout(report_list_bar)
        right_layout.addWidget(self.reports_table, 1)
        right_layout.addWidget(self.upstream_panel, 1)

        body_split.addWidget(right_box)
        right_box.setVisible(False)
        body_split.setStretchFactor(0, 1)
        body_split.setStretchFactor(1, 0)
        rep_layout.addWidget(body_split, 1)
        self.tabs.addTab(self.report_tab, "出厂检验报告")

        # Tab3 导出中心：只聚合现有导出入口，不新增打印版式
        self.export_tab = QWidget()
        export_layout = QVBoxLayout(self.export_tab)
        export_layout.setContentsMargins(0, 0, 0, 0)
        export_layout.setSpacing(0)
        self.export_center_panel = ExportCenterPanel(self)
        export_layout.addWidget(self.export_center_panel)
        self.tabs.addTab(self.export_tab, "导出中心")

    # ---------------- 布局自适应 ----------------

    def _toggle_form(self, checked):
        self.form_scroll.setVisible(bool(checked))
        self.btn_toggle_form.setText("收起表头编辑" if checked else "展开表头编辑")
        self._fit_items_table()

    def _toggle_reports(self, checked):
        self.right_box.setVisible(bool(checked))
        if checked:
            total = max(self.body_split.width(), 720)
            self.body_split.setSizes([total - 360, 360])
        self._fit_items_table()

    def _update_summary(self):
        parts = [self.product_name_label.text(), self.batch_label.text(),
                 self.report_no_edit.text()]
        text = " · ".join(p for p in parts if p)
        if self.inspector_edit.text():
            text += " · 检验员 " + self.inspector_edit.text()
        self.summary_label.setText(text or "未选择成品批次")
        self.summary_label.setToolTip(text)

    def resizeEvent(self, event):
        super(InspectionPage, self).resizeEvent(event)
        self._fit_items_table()

    def showEvent(self, event):
        super(InspectionPage, self).showEvent(event)
        self._fit_items_table()

    def _fit_items_table(self):
        table = getattr(self, "items_table", None)
        if table is None:
            return
        avail = table.viewport().width() - 6  # 边框余量，防差几px出横滚
        if avail <= 100:
            avail = table.width() - 4
        if avail > 100:
            # 固定列按比例收缩，标准要求列吃剩余；总宽恒等于可视宽，
            # 实测/结论列永远在屏内、不横滚。
            fixed = [42, 140, 64, 0, 140, 120]
            minimum = [34, 96, 46, 64, 100, 92]
            total_fixed = sum(fixed)
            if total_fixed + minimum[3] > avail:
                scale = float(avail - minimum[3]) / total_fixed
                widths = [max(minimum[i], int(fixed[i] * scale)) if i != 3 else 0
                          for i in range(6)]
            elif avail > 760:
                # 大窗口最大化：各列适度放宽（上限 1.35 倍），
                # 多余宽度给标准要求列，避免实测列被推到屏幕最右
                scale = min(1.35, float(avail) / 760)
                widths = [int(fixed[i] * scale) if i != 3 else 0 for i in range(6)]
            else:
                widths = list(fixed)
            widths[3] = max(minimum[3], avail - sum(widths))
            # 极窄时再从项目/实测列匀一点给标准列，保证总宽不超
            overflow = sum(widths) - avail
            for col in (1, 4, 5, 2, 0):
                if overflow <= 0:
                    break
                cut = min(overflow, widths[col] - minimum[col])
                if cut > 0:
                    widths[col] -= cut
                    overflow -= cut
            for col, width in enumerate(widths):
                if table.columnWidth(col) != width:
                    table.setColumnWidth(col, width)
        rows = table.rowCount()
        if rows:
            header_h = table.horizontalHeader().height() or 30
            row_h = (table.viewport().height() - header_h) // rows
            row_h = max(28, min(44, row_h))
            for row in range(rows):
                if table.rowHeight(row) != row_h:
                    table.setRowHeight(row, row_h)

    # ---------------- 数据加载 ----------------

    def refresh(self):
        try:
            self._settings = self.api.get("/api/settings") or {}
        except ApiError:
            self._settings = {}
        self._refresh_records()
        self._refresh_reports()
        self._reload_lots()
        self._render_upstream()
        if hasattr(self, "export_center_panel"):
            self.export_center_panel.refresh()

    def _role(self):
        return (self.api.user or {}).get("role") or ""

    def _record_export_result(self, result):
        if hasattr(self, "export_center_panel") and result:
            self.export_center_panel.show_result(result)

    def _refresh_records(self):
        try:
            rows = self.api.get("/api/raw/inbound", params={"limit": 300})
        except ApiError:
            rows = []
        if not isinstance(rows, list):
            rows = []
        self._records = rows
        self.records_table.set_rows(rows)

    def _refresh_reports(self):
        try:
            rows = self.api.get("/api/inspection-reports", params={"limit": 500})
        except ApiError:
            rows = []
        if not isinstance(rows, list):
            rows = []
        self._reports = rows
        self.reports_table.set_rows(rows)
        self._update_report_selection_label()

    def _update_report_selection_label(self):
        if not hasattr(self, "report_list_label"):
            return
        try:
            count = len(self.reports_table.checked_rows())
        except Exception:
            count = 0
        self.report_list_label.setText("报告列表  已选 %d" % count if count else "报告列表")

    def _on_report_check_changed(self, item):
        if item is not None and item.column() == 0:
            self._update_report_selection_label()

    def _on_report_row_clicked(self, index):
        # 勾选列只切换勾选状态；其他列单击即加载为当前报告，
        # 解决原来必须双击后导出按钮仍提示未选择报告的问题。
        if not index.isValid() or index.column() == 0:
            return
        row = self.reports_table.row_at(index.row())
        if row:
            self._open_report(row)

    def _reload_lots(self):
        try:
            self._lots = self.api.get("/api/finished-lots", params={"only_available": 1})
        except ApiError:
            self._lots = []
        if not isinstance(self._lots, list):
            self._lots = []
        # 默认只列待检/不合格（需检验或复检）；已检验合格的默认隐藏，
        # 勾选「显示已检验合格批次」后才出现（复检/更正时用）。
        show_inspected = getattr(self, "show_inspected_check", None) is not None \
            and self.show_inspected_check.isChecked()
        if not show_inspected:
            self._lots = [lot for lot in self._lots
                          if (lot.get("inspection_status") or "待检") != "合格"]
        current = self.lot_combo.currentData()
        self.lot_combo.blockSignals(True)
        self.lot_combo.clear()
        self.lot_combo.addItem("请选择成品批次", None)
        for lot in self._lots:
            self.lot_combo.addItem(
                "%s · %s · 余 %s 吨 · %s" % (
                    lot.get("batch_no") or "", lot.get("product_name") or "",
                    _fmt_weight(lot.get("qty_remaining")),
                    lot.get("inspection_status") or "待检"),
                lot,
            )
            if isinstance(current, dict) and current.get("id") == lot.get("id"):
                self.lot_combo.setCurrentIndex(self.lot_combo.count() - 1)
        self.lot_combo.blockSignals(False)

    # ---------------- 报告选择与填表 ----------------

    def _on_lot_combo_changed(self, index):
        data = self.lot_combo.itemData(index)
        if isinstance(data, dict) and data.get("id"):
            self.select_lot(data.get("id"))

    def _pick_lot(self):
        from ..widgets.batch_picker import pick_finished_lot

        lot = pick_finished_lot(
            self, self.api, require_qualified=False,
            only_uninspected=not self.show_inspected_check.isChecked())
        if lot is None:
            return
        for i in range(self.lot_combo.count()):
            data = self.lot_combo.itemData(i)
            if isinstance(data, dict) and data.get("id") == lot.get("id"):
                if self.lot_combo.currentIndex() == i:
                    self.select_lot(lot.get("id"))
                else:
                    # 触发 currentIndexChanged 联动加载，避免重复请求模板
                    self.lot_combo.setCurrentIndex(i)
                return
        self.select_lot(lot.get("id"))

    def select_lot(self, finished_lot_id):
        """调模板接口填表，返回模板 dict。"""
        if not finished_lot_id:
            return None
        try:
            template = self.api.get(
                "/api/inspection-reports/template",
                params={"finished_lot_id": finished_lot_id},
            )
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return None
        report = template.get("report") or {}
        self._current_lot = template.get("lot") or report
        self._upstream = template.get("upstream") or {"raw_lots": [], "production": {}}
        self._items = list(template.get("items") or [])
        self._fill_report_form(report)
        self._fill_items_table(self._items)
        self._render_upstream()
        self._current_report = None
        self._set_readonly(False)
        return template

    def _fill_report_form(self, report):
        self.report_no_edit.setText(report.get("report_no") or "")
        self.category_edit.setText(report.get("inspection_category") or "出厂检验")
        self.sampling_method_edit.setText(report.get("sampling_method") or "随机")
        self.sampler_edit.setText(report.get("sampler") or "")
        self.sampling_place_edit.setText(report.get("sampling_place") or "")
        self.sampling_qty_edit.setText("2kg")
        self.sampling_base_edit.setText(report.get("sampling_base") or "")
        self.inspector_edit.setText(report.get("inspector") or "")
        self.approver_edit.setText(report.get("approver") or "")
        self.conclusion_edit.setPlainText(report.get("conclusion") or "")
        if report.get("sampling_date"):
            self.sampling_date.setDate(QDate.fromString(report["sampling_date"], "yyyy-MM-dd"))
        if report.get("issue_date"):
            self.issue_date.setDate(QDate.fromString(report["issue_date"], "yyyy-MM-dd"))
        else:
            self.issue_date.setDate(QDate.currentDate())

        lot = self._current_lot or {}
        self.product_name_label.setText(report.get("product_name") or lot.get("product_name") or "")
        self.spec_label.setText(_fmt_qty(report.get("spec_kg") or lot.get("spec_kg")))
        self.batch_label.setText(report.get("batch_no") or lot.get("batch_no") or "")
        self.production_date_label.setText(
            report.get("production_date") or lot.get("production_date") or "")
        self.standard_label.setText(report.get("standard") or lot.get("standard") or "")
        self.grade_label.setText(report.get("quality_grade") or lot.get("quality_grade") or "")
        self.seq_label.setText(str(lot.get("production_seq") or ""))
        self._update_summary()

    def _fill_items_table(self, items):
        self.items_table.setRowCount(0)
        for item in items:
            row = self.items_table.rowCount()
            self.items_table.insertRow(row)
            self.items_table.setItem(row, 0, QTableWidgetItem(str(item.get("line_no") or row + 1)))
            self.items_table.setItem(row, 1, QTableWidgetItem(item.get("item_name") or ""))
            self.items_table.setItem(row, 2, QTableWidgetItem(item.get("unit") or ""))
            req_item = QTableWidgetItem(item.get("requirement") or "")
            req_item.setToolTip(item.get("requirement") or "")
            self.items_table.setItem(row, 3, req_item)
            measured = QLineEdit(item.get("measured_value") or "")
            measured.setPlaceholderText("输入实测值")
            self.items_table.setCellWidget(row, 4, measured)
            combo = QComboBox()
            combo.addItems(["", "合格", "不合格"])
            conclusion = item.get("conclusion") or ""
            combo.setCurrentText(conclusion)
            self.items_table.setCellWidget(row, 5, combo)
            # 回车跳到本行结论，Tab 按 实测->结论->下一行实测 顺序走，
            # 不再跳出表格丢失焦点
            measured.returnPressed.connect(combo.setFocus)
            measured.installEventFilter(self)
            combo.installEventFilter(self)
            measured.setProperty("insp_row", row)
            measured.setProperty("insp_col", 4)
            combo.setProperty("insp_row", row)
            combo.setProperty("insp_col", 5)
            for col in (0, 1, 2, 3):
                self.items_table.item(row, col).setFlags(
                    self.items_table.item(row, col).flags() & ~Qt.ItemIsEditable)
        self._fit_items_table()

    def eventFilter(self, obj, event):
        # 表格内嵌控件的 Tab 会被 QTableWidget 截走丢焦点，手动按
        # 实测 -> 结论 -> 下一行实测 顺序跳转（Shift+Tab 反向）。
        if event.type() == QEvent.KeyPress and obj.property("insp_row") is not None:
            if event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
                row = int(obj.property("insp_row"))
                col = int(obj.property("insp_col"))
                step = -1 if event.key() == Qt.Key_Backtab else 1
                pos = row * 2 + (0 if col == 4 else 1) + step
                if 0 <= pos < self.items_table.rowCount() * 2:
                    target = self.items_table.cellWidget(pos // 2, 4 + pos % 2)
                    if target is not None:
                        target.setFocus()
                        if isinstance(target, QLineEdit):
                            target.selectAll()
                        return True
        return super(InspectionPage, self).eventFilter(obj, event)

    def fill_report_items(self, measured_value="10.0", conclusion="合格"):
        """把全部 12 项实测值与单项结论写入当前表格。"""
        for row in range(self.items_table.rowCount()):
            measured = self.items_table.cellWidget(row, 4)
            combo = self.items_table.cellWidget(row, 5)
            if measured is not None:
                measured.setText(str(measured_value))
            if combo is not None:
                combo.setCurrentText(conclusion)

    def _qualified_measured_values(self):
        """按 12 项标准要求生成一组合格实测值（数值项随机、留安全余量）。

        净含量=规格值（要求 ±0.075kg）；感官=符合；加工精度=精碾
        （GB/T 1354 分精碾/适碾对照标样检验，GB/T 19266 五常大米
        各等级均要求精碾）；上限项在限值内随机，矿物质要求 0 填 0，
        直链淀粉在 15-20 内随机；其他项目无要求填「无」。
        """
        try:
            spec = float(self.spec_label.text())
        except (TypeError, ValueError):
            spec = float((self._current_lot or {}).get("spec_kg") or 0)
        rnd = random
        return {
            "净含量": _fmt_qty(spec) if spec else "",
            "感官要求": "符合",
            "加工精度": "精碾",
            "黄粒米": "%.2f" % (rnd.randint(1, 4) / 100.0),        # ≤0.05
            "不完善粒": "%.1f" % (rnd.randint(3, 8) / 10.0),       # ≤1.0
            "杂质总量": "%.2f" % (rnd.randint(1, 3) / 100.0),       # ≤0.05
            "糠粉": "%.3f" % (rnd.randint(5, 15) / 1000.0),         # ≤0.02
            "矿物质": "0",                                          # 要求 0
            "水份": "%.1f" % (rnd.randint(135, 150) / 10.0),        # ≤15.5
            "碎米总量": "%.1f" % (rnd.randint(30, 65) / 10.0),      # ≤8.0
            "直链淀粉": "%.1f" % (rnd.randint(160, 190) / 10.0),    # 15-20
            "其他项目": "无",
        }

    def autofill_qualified_values(self):
        """一键填合格值：12 项实测填满、结论全合格，每点一次重新随机。

        只填表格不保存，填完仍可手动改；已签发只读时按钮禁用。
        """
        if not self.items_table.rowCount():
            dialogs.warn(self, "请先选择成品批次")
            return
        values = self._qualified_measured_values()
        if not values.get("净含量"):
            dialogs.warn(self, "未取到产品规格，无法填写净含量")
            return
        # 与当前表格数值完全相同时重摇，保证再点一次数值有变化
        current = tuple(
            (self.items_table.cellWidget(row, 4).text()
             if self.items_table.cellWidget(row, 4) else "")
            for row in range(self.items_table.rowCount()))
        for _ in range(20):
            candidate = tuple(
                values.get(self.items_table.item(row, 1).text(), "")
                if self.items_table.item(row, 1) else ""
                for row in range(self.items_table.rowCount()))
            if candidate != current:
                break
            values = self._qualified_measured_values()
        for row in range(self.items_table.rowCount()):
            name_item = self.items_table.item(row, 1)
            name = name_item.text() if name_item else ""
            measured = self.items_table.cellWidget(row, 4)
            combo = self.items_table.cellWidget(row, 5)
            if measured is not None and name in values:
                measured.setText(values[name])
            if combo is not None:
                combo.setCurrentText("合格")
        # 总体结论为空或写着不合格时同步为合格文字，避免签发被拦；
        # 已有合格结论文字不覆盖。
        conclusion = self.conclusion_edit.toPlainText().strip()
        if not conclusion or "不合格" in conclusion:
            self.conclusion_edit.setPlainText(
                "经检验，该批产品所检项目符合标准要求，判定为合格。")

    def _fill_upstream_panel(self, panel):
        panel.clear()
        production = (self._upstream or {}).get("production") or {}
        if production:
            panel.add_text(
                "生产序号 %s · 批次 %s · 质检员 %s" % (
                    production.get("seq") or "", production.get("batch_no") or "",
                    production.get("quality_manager") or ""),
                bold=True,
            )
        raw_lots = (self._upstream or {}).get("raw_lots") or []
        panel.add_clickable_list(
            "上游原粮批次", raw_lots,
            lambda raw: "%s · %s · %s 吨" % (
                raw.get("batch_no") or "", raw.get("variety_name") or "",
                _fmt_weight(raw.get("qty_in"))),
        )
        for raw in raw_lots:
            for ticket in raw.get("tickets") or []:
                panel.add_text(
                    "　检斤单 %s · 农户 %s · 净重 %s 吨" % (
                        ticket.get("ticket_no") or "", ticket.get("farmer_name") or "",
                        _fmt_weight(ticket.get("net_weight"))),
                )

    def _render_upstream(self):
        self._fill_upstream_panel(self.upstream_panel)
        ext = self._active_right_panel
        if ext is not None and not sip.isdeleted(ext) and ext is not self.upstream_panel:
            self._fill_upstream_panel(ext)

    def _set_upstream_message(self, text):
        self.upstream_panel.clear()
        if text:
            self.upstream_panel.add_text(text)
        ext = self._active_right_panel
        if ext is not None and not sip.isdeleted(ext) and ext is not self.upstream_panel:
            ext.clear()
            if text:
                ext.add_text(text)

    # ---------------- 报告加载与保存 ----------------

    def _open_report(self, row):
        report_id = row.get("id")
        if not report_id:
            return
        try:
            detail = self.api.get("/api/inspection-reports/%d" % report_id)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._current_report = detail
        report = detail.get("report") or {}
        self._items = list(detail.get("items") or [])
        self._current_lot = report
        self._fill_report_form(report)
        self._fill_items_table(self._items)
        self._upstream = {"raw_lots": [], "production": {}}
        self._set_upstream_message("已加载报告 %s" % (report.get("report_no") or ""))
        self._set_readonly(
            report.get("report_status") in ("已签发", "已作废") or bool(report.get("locked"))
        )

    def _set_readonly(self, readonly):
        for edit in (self.report_no_edit, self.category_edit, self.sampling_method_edit,
                     self.sampler_edit, self.sampling_place_edit,
                     self.sampling_base_edit, self.inspector_edit,
                     self.approver_edit):
            edit.setReadOnly(readonly)
        self.sampling_qty_edit.setReadOnly(True)
        self.conclusion_edit.setReadOnly(readonly)
        for row in range(self.items_table.rowCount()):
            measured = self.items_table.cellWidget(row, 4)
            combo = self.items_table.cellWidget(row, 5)
            if measured:
                measured.setReadOnly(readonly)
            if combo:
                combo.setEnabled(not readonly)
        self.btn_save_draft.setEnabled(not readonly)
        self.btn_save_sign.setEnabled(not readonly)
        self.btn_autofill.setEnabled(not readonly)
        # 已签发报告只读，但管理员仍应能作废（未发货/未锁定时）；
        # 之前 readonly 把作废按钮一并禁用，签发后无法在界面作废。
        _cur = self._current_report or {}
        report = _cur.get("report") if isinstance(_cur.get("report"), dict) else _cur
        self.btn_void_report.setEnabled(
            bool(report.get("id"))
            and report.get("report_status") != "已作废"
            and not report.get("shipped") and not report.get("locked")
            and (self.api.user or {}).get("role") == "管理员")

    def _collect_items(self):
        items = []
        for row in range(self.items_table.rowCount()):
            measured = self.items_table.cellWidget(row, 4)
            combo = self.items_table.cellWidget(row, 5)
            name_item = self.items_table.item(row, 1)
            unit_item = self.items_table.item(row, 2)
            req_item = self.items_table.item(row, 3)
            items.append({
                "line_no": row + 1,
                "item_name": name_item.text() if name_item else "",
                "unit": unit_item.text() if unit_item else "",
                "requirement": req_item.text() if req_item else "",
                "measured_value": measured.text().strip() if measured else "",
                "conclusion": combo.currentText() if combo else "",
            })
        return items

    def submit_report(self, action="sign"):
        """提交报告，action: draft / sign。返回后端报告 dict。"""
        report = self._current_report or {}
        report_obj = report.get("report") if isinstance(report, dict) else None
        finished_lot_id = (report_obj or {}).get("finished_lot_id")
        if not finished_lot_id and self._current_lot:
            finished_lot_id = self._current_lot.get("id")
        if not finished_lot_id:
            raise ApiError("请先选择成品批次")

        payload = {
            "finished_lot_id": finished_lot_id,
            "report_no": self.report_no_edit.text().strip(),
            "inspection_category": self.category_edit.text().strip(),
            "sampling_method": self.sampling_method_edit.text().strip(),
            "sampler": self.sampler_edit.text().strip(),
            "sampling_place": self.sampling_place_edit.text().strip(),
            "sampling_date": self.sampling_date.date().toString("yyyy-MM-dd"),
            "sampling_qty": "2kg",
            "sampling_base": self.sampling_base_edit.text().strip(),
            "inspector": self.inspector_edit.text().strip(),
            "conclusion": self.conclusion_edit.toPlainText().strip(),
            "approver": self.approver_edit.text().strip(),
            "issue_date": self.issue_date.date().toString("yyyy-MM-dd"),
            "action": action,
            "items": self._collect_items(),
        }

        if self._current_report and report_obj and report_obj.get("report_status") == "草稿":
            result = self.api.put(
                "/api/inspection-reports/%d" % report_obj["id"], payload)
        else:
            result = self.api.post("/api/inspection-reports", payload)
        self._current_report = result if isinstance(result, dict) and "report" in result else {"report": result}
        self._refresh_reports()
        return result

    def save_draft(self):
        try:
            self.submit_report("draft")
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "草稿已保存")

    def save_sign(self):
        try:
            self.submit_report("sign")
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "报告已签发")
        self._refresh_reports()
        # 签发后锁定表单防重复签发，并刷新待检下拉（合格批次默认消失）
        self._set_readonly(True)
        self._reload_lots()

    def sign_current(self, report_id=None):
        rid = report_id
        if rid is None and self._current_report:
            rid = (self._current_report.get("report") or {}).get("id")
        if not rid:
            dialogs.warn(self, "请先选择要签发的草稿报告")
            return
        try:
            result = self.api.post("/api/inspection-reports/%d/sign" % rid, {})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._current_report = result if isinstance(result, dict) and "report" in result else {"report": result}
        self._refresh_reports()
        self._set_readonly(True)
        self._reload_lots()
        dialogs.info(self, "报告已签发")

    def void_report(self, report_id, reason=""):
        try:
            result = self.api.post(
                "/api/inspection-reports/%d/void" % report_id, {"reason": reason or ""})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return None
        self._refresh_reports()
        self._reload_lots()
        self._open_report({"id": report_id})
        return result

    def _void_current(self):
        if not self._current_report:
            dialogs.warn(self, "请先选择要作废的报告")
            return
        report = self._current_report.get("report") or {}
        if report.get("report_status") == "已作废":
            dialogs.warn(self, "该报告已作废，不能重复操作")
            return
        if report.get("shipped") or report.get("locked"):
            dialogs.error(self, "该报告已用于出库，已锁定，不能作废，请先作废对应出库单")
            return
        reason = dialogs.prompt_text(self, "作废原因（必填）", "作废报告")
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写作废原因")
            return
        if not dialogs.confirm(self, "确认作废报告 %s？" % (report.get("report_no") or "")):
            return
        self.void_report(report.get("id"), reason)

    def new_report(self):
        self._current_report = None
        self._current_lot = None
        self._items = []
        self.lot_combo.setCurrentIndex(0)
        self._fill_report_form({})
        self._fill_items_table([])
        self._upstream = {"raw_lots": [], "production": {}}
        self._set_upstream_message(None)
        self._set_readonly(False)

    def on_save(self):
        """新建→保存草稿；草稿→保存；已签发→提示新建复检。"""
        report = self._current_report
        if report and report.get("report") and report["report"].get("report_status") == "已签发":
            dialogs.info(self, "已签发报告不能直接修改，请新建复检或更正报告")
            return
        if report and report.get("report") and report["report"].get("report_status") == "草稿":
            try:
                self.submit_report("draft")
            except ApiError as exc:
                dialogs.error(self, exc.message)
                return
            dialogs.info(self, "草稿已保存")
            return
        self.save_draft()

    # ---------------- 进货查验记录预览与导出 ----------------

    def _show_record_preview(self, row):
        self.inspection_preview.setHtml(self.build_inspection_print_html(row))

    def _preview_record(self):
        row = self.records_table.selected_row()
        if row is None and self._records:
            row = self._records[0]
        if row is None:
            dialogs.warn(self, "暂无进货查验记录")
            return
        self.inspection_preview.setHtml(self.build_inspection_print_html(row))
        printing.preview_html(self, self.build_inspection_print_html(row), "进货查验记录预览")

    def build_inspection_print_html(self, ticket_dict):
        """进货查验记录 A4 一页 HTML，对齐原模板版式。"""
        ticket = ticket_dict or {}
        settings = self._settings
        verifier = settings.get("inspection_verifier") or settings.get("default_quality_manager") or "许国庆"
        inspector = settings.get("inspection_inspector") or settings.get("default_keeper") or "李顺志"
        approver = settings.get("inspection_approver") or settings.get("default_quality_manager") or "许国庆"
        buyer = ticket.get("buyer") or settings.get("default_buyer") or "李明"
        inbound_date = ticket.get("inbound_date") or ""
        cn_date = inbound_date.replace("-", " 年 ", 1) if inbound_date else ""

        return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>进货查验记录</title>
<style>
@page { size: A4 portrait; margin: 18mm 16mm; }
body { margin: 0; font-family: "SimSun", "宋体", serif; font-size: 11pt; }
h1 { text-align: center; font-size: 20pt; margin: 0 0 4pt; }
.sub { text-align: center; font-size: 14pt; margin-bottom: 10pt; }
table.info { width: 100%%; border-collapse: collapse; }
table.info td { border: 1px solid #000; padding: 4px 6px; height: 26px; }
.box { border: 1px solid #000; margin-top: 10pt; padding: 8px; min-height: 60pt; }
.sign { margin-top: 10pt; font-size: 11pt; }
</style></head>
<body>
<h1>进货查验记录</h1>
<div class="sub">（含原粮、食品相关产品）</div>
<table class="info">
  <tr><td style="width:18%%">产品名称</td><td style="width:32%%">%s</td>
    <td style="width:18%%">批次（生产日期）</td><td style="width:32%%">%s</td></tr>
  <tr><td>生产单位</td><td>%s</td><td>供货单位</td><td>%s</td></tr>
  <tr><td>规格型号</td><td>%s</td><td>到货数量（吨）</td><td>%s　采购员：%s</td></tr>
</table>
<div class="box"><b>1、产品合格证明文件验证情况（附合格证明）</b><br><br>附农户信息</div>
<div class="box"><b>2、检验项目及检验结果（附检验报告单）</b><br><br>合格</div>
<div class="box"><b>判定：</b>经检验 合格　同意入库✔</div>
<table class="sign" width="100%%">
  <tr><td>验证人员：%s</td><td style="text-align:right">%s</td></tr>
  <tr><td>检验人员：%s</td><td style="text-align:right">%s</td></tr>
  <tr><td>质量负责（食品安全员/总监）人批准：%s</td><td style="text-align:right">%s</td></tr>
</table>
</body></html>""" % (
            _esc(ticket.get("variety_name") or ""), _esc(inbound_date),
            _esc(ticket.get("farmer_name") or ""), _esc(ticket.get("address") or ""),
            _esc(ticket.get("variety_name") or ""),
            _esc(_fmt_weight(ticket.get("net_weight"))), _esc(buyer),
            _esc(verifier), _esc(cn_date),
            _esc(inspector), _esc(cn_date),
            _esc(approver), _esc(cn_date),
        )

    def export_inspection_to(self, path):
        result = self.api.download("/api/export/inspection", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def _export_record(self):
        path = dialogs.choose_save_path(
            self, "进货查验记录.xlsm", "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_inspection_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "已导出：%s（%d 字节）" % (result["path"], result["size"]))

    # ---------------- 出厂检验报告打印与导出 ----------------

    def build_report_print_html(self, report=None):
        """出厂检验报告 A4 纵向 HTML，字段与 Excel 导出一致。"""
        if report is None:
            report = self._current_report or {}
        report_obj = report.get("report") if isinstance(report, dict) else report
        report_obj = report_obj or {}
        items = report.get("items") if isinstance(report, dict) else self._items
        if not items:
            items = self._items

        company = self._settings.get("company_name") or "五常市志盈米业有限公司"
        rows_html = ""
        for idx, item in enumerate(items, start=1):
            rows_html += (
                "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                % (
                    idx, _esc(item.get("item_name") or ""), _esc(item.get("unit") or ""),
                    _esc(item.get("requirement") or ""), _esc(item.get("measured_value") or ""),
                    _esc(item.get("conclusion") or ""),
                )
            )
        if not rows_html:
            rows_html = "<tr><td></td><td></td><td></td><td></td><td></td><td></td></tr>"

        def _g(key, default=""):
            return report_obj.get(key) or default

        return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>出厂检验报告</title>
<style>
@page { size: A4 portrait; margin: 18mm 16mm; }
body { margin: 0; font-family: "SimSun", "宋体", serif; font-size: 10.5pt; }
h1 { text-align: center; font-size: 16pt; margin: 0 0 3pt; }
.report-title { text-align: center; font-size: 16pt; font-weight: 700; margin: 0 0 4pt; }
.sub { text-align: center; margin-bottom: 8pt; }
table { width: 100%%; border-collapse: collapse; }
table.info td { border: 1px solid #000; padding: 2px 5px; height: 22px; }
table.items th, table.items td { border: 1px solid #000; padding: 2px 5px; text-align: center; }
.conclusion { border: 1px solid #000; margin-top: 6pt; padding: 8px 10px; min-height: 70pt; }
.sign { margin-top: 8pt; }
</style></head>
<body>
<h1>%s</h1>
<div class="report-title">出厂检验报告</div>
<div class="sub">报告编号：%s</div>
<table class="info">
  <tr><td style="width:18%%">产品名称</td><td>%s</td><td style="width:18%%">规格型号</td><td>%s</td></tr>
  <tr><td>生产日期</td><td>%s</td><td>生产批次</td><td>%s</td></tr>
  <tr><td>产品等级</td><td>%s</td><td>执行标准</td><td>%s</td></tr>
  <tr><td>检验类别</td><td>%s</td><td>抽样方式</td><td>%s</td></tr>
  <tr><td>抽样人</td><td>%s</td><td>抽样地点</td><td>%s</td></tr>
  <tr><td>抽样日期</td><td>%s</td><td>抽样数量</td><td>%s</td></tr>
  <tr><td>抽样基数</td><td>%s</td><td>检验员</td><td>%s</td></tr>
</table>
<table class="items">
  <tr><th>序号</th><th>检验项目</th><th>计量单位</th><th>标准要求</th><th>实测值</th><th>单项结论</th></tr>
  %s
</table>
<div class="conclusion"><b>检验结论：</b>%s</div>
<table class="sign" width="100%%">
  <tr><td>负责人（批准人）：%s</td><td style="text-align:right">签发日期：%s</td></tr>
</table>
</body></html>""" % (
            _esc(company), _esc(_g("report_no")),
            _esc(_g("product_name")), _esc(_fmt_spec_kg(_g("spec_kg"))),
            _esc(_g("production_date")), _esc(_g("batch_no")),
            _esc(_g("quality_grade")), _esc(_g("standard")),
            _esc(_g("inspection_category", "出厂检验")), _esc(_g("sampling_method", "随机")),
            _esc(_g("sampler")), _esc(_g("sampling_place")),
            _esc(_g("sampling_date")), _esc(_g("sampling_qty")),
            _esc(_g("sampling_base")), _esc(_g("inspector")),
            rows_html, _esc(_g("conclusion")),
            _esc(_g("approver")), _esc(_g("issue_date")),
        )

    def export_report_to(self, report_id, path):
        result = self.api.download(
            "/api/inspection-reports/%d/export" % report_id, save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_reports_to(self, report_ids, path):
        params = {"ids": ",".join(str(x) for x in report_ids)}
        result = self.api.download(
            "/api/export/inspection-reports", params=params, save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def export_all_reports_to(self, path):
        result = self.api.download("/api/export/inspection-reports", save_path=path)
        return {"path": result.get("path"), "size": result.get("size", 0)}

    def on_print_preview(self):
        printing.preview_html(self, self.build_report_print_html(self._current_report), "出厂检验报告预览")

    def on_export(self):
        checked = self.reports_table.checked_rows()
        if checked:
            self._export_checked_reports()
            return
        report = self._current_report
        if not report or not report.get("report"):
            dialogs.warn(self, "请先打开或勾选一份出厂检验报告")
            return
        report_obj = report["report"]
        path = dialogs.choose_save_path(
            self, "出厂检验报告_%s.xlsm" % report_obj.get("report_no", ""),
            "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_report_to(report_obj["id"], path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "已导出：%s（%d 字节）" % (result["path"], result["size"]))

    def _export_checked_reports(self):
        rows = self.reports_table.checked_rows()
        ids = [r.get("id") for r in rows if r.get("id")]
        if not ids:
            dialogs.warn(self, "请先在报告列表中勾选要导出的报告")
            return
        default_name = "出厂检验报告汇总_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_reports_to(ids, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "已导出 %d 份报告：%s（%d 字节）" % (
            len(ids), result["path"], result["size"]))

    def _export_all_reports(self):
        default_name = "出厂检验报告汇总_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_all_reports_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "已导出全部有效报告：%s（%d 字节）" % (
            result["path"], result["size"]))

    def right_panel_widget(self):
        # 页面内部的上游面板保留在右侧标签区；主窗口右侧栏单独新建一份，
        # 避免同一个 QWidget 被两个布局争抢并在切页时随主窗口销毁。
        panel = RightPanel()
        panel.set_title("上游原粮批次与领用")
        self._active_right_panel = panel
        # 一并刷新内部面板与新外部面板，避免切回后内部面板残留旧内容
        self._render_upstream()
        return panel
