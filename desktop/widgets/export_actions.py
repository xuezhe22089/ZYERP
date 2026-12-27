# -*- coding: utf-8 -*-
"""报表导出共用动作与弹窗。

集中维护导出接口调用、权限表和页边距/勾选弹窗，统一由「报表导出」页使用。
"""

from datetime import datetime

from PyQt5.QtCore import Qt, QDate
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QScrollArea, QWidget, QDoubleSpinBox, QCheckBox, QComboBox,
    QDateEdit,
)

from ..api_client import ApiError
from .data_table import DataTable
from . import dialogs


# 各导出入口可见角色：报表导出页仅管理员可用，生产员/出库员只保留各自业务页内的导出
EXPORT_ROLES = {
    "inspection_reports": ["管理员"],
    "inspection": ["管理员"],
    "raw_grain_inspection": ["管理员"],
    "raw_ledger": ["管理员"],
    "inbound": ["管理员"],
    "regulatory": ["管理员"],
    "production": ["管理员"],
    "retention_ledger": ["管理员"],
    "sales": ["管理员"],
    "full_data": ["管理员"],
    "trace": ["管理员"],
    "order_single": ["管理员"],
    "combined": ["管理员"],
    "workbook": ["管理员"],
}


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
            result = self.page.export_raw_grain_inspection_to(ticket_ids, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        record = getattr(self.page, "_record_export_result", None)
        if callable(record):
            record(result)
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


class InspectionReportsExportDialog(QDialog):
    """出厂检验报告导出选择框：复用既有单份/勾选/全部导出接口。"""

    def __init__(self, page):
        super(InspectionReportsExportDialog, self).__init__(page)
        self.page = page
        self.setWindowTitle("导出出厂检验报告")
        self.resize(920, 560)
        layout = QVBoxLayout(self)
        tip = QLabel("列出有效出厂检验报告（不含已作废）。勾选后导出所选，或导出全部有效报告；每份报告一个工作表。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.table = DataTable(self, checkable=True)
        self.table.set_columns([
            {"key": "report_no", "title": "报告编号", "width": 170},
            {"key": "product_name", "title": "产品", "width": 150},
            {"key": "batch_no", "title": "批次号", "width": 140},
            {"key": "report_status", "title": "状态", "width": 90},
            {"key": "result", "title": "结果", "width": 90},
            {"key": "issue_date", "title": "签发日期", "width": 110},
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
            rows = self.page.api.get("/api/inspection-reports", params={"limit": 500})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            rows = []
        if not isinstance(rows, list):
            rows = []
        rows = [r for r in rows if (r.get("report_status") or "") != "已作废"]
        self.table.set_rows(rows)
        has_rows = bool(rows)
        self.btn_export_selected.setEnabled(has_rows)
        self.btn_export_all.setEnabled(has_rows)

    def _check_all(self):
        for row in range(self.table._model.rowCount()):
            item = self.table._model.item(row, 0)
            if item is not None:
                item.setCheckState(Qt.Checked)

    def _finish(self, result):
        record = getattr(self.page, "_record_export_result", None)
        if callable(record):
            record(result)
        self.accept()

    def _export_selected(self):
        rows = self.table.checked_rows()
        ids = [int(r.get("id")) for r in rows if r.get("id")]
        if not ids:
            dialogs.warn(self, "请先勾选要导出的报告")
            return
        default_name = "出厂检验报告汇总_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.page.export_reports_to(ids, path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._finish(result)

    def _export_all(self):
        default_name = "出厂检验报告汇总_全部_%s.xlsm" % datetime.now().strftime("%Y%m%d_%H%M%S")
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.page.export_all_reports_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._finish(result)


class InboundFilterDialog(QDialog):
    """入库明细 14 列导出筛选：日期、品种、农户均可留空。"""

    def __init__(self, page):
        super(InboundFilterDialog, self).__init__(page)
        self.page = page
        self.setWindowTitle("导出入库明细 14 列")
        self.resize(520, 300)
        layout = QVBoxLayout(self)
        tip = QLabel("可按日期、品种、农户筛选入库明细；条件留空表示不过滤。导出列固定为 14 列。")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        grid = QGridLayout()
        self.date_check = QCheckBox("按日期筛选")
        self.start_edit = QDateEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_edit.setDate(QDate.currentDate().addDays(-30))
        self.end_edit = QDateEdit()
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_edit.setDate(QDate.currentDate())
        self.start_edit.setEnabled(False)
        self.end_edit.setEnabled(False)
        self.date_check.toggled.connect(self.start_edit.setEnabled)
        self.date_check.toggled.connect(self.end_edit.setEnabled)

        self.variety_combo = QComboBox()
        self.variety_combo.addItem("全部品种", None)
        try:
            varieties = self.page.api.get("/api/raw-varieties")
        except ApiError:
            varieties = []
        if isinstance(varieties, list):
            for v in varieties:
                self.variety_combo.addItem(v.get("name") or "", v.get("id"))
        self.farmer_edit = QLineEdit()
        self.farmer_edit.setPlaceholderText("农户姓名（模糊匹配，可留空）")

        grid.addWidget(self.date_check, 0, 0)
        grid.addWidget(self.start_edit, 0, 1)
        grid.addWidget(self.end_edit, 0, 2)
        grid.addWidget(QLabel("品种"), 1, 0)
        grid.addWidget(self.variety_combo, 1, 1, 1, 2)
        grid.addWidget(QLabel("农户"), 2, 0)
        grid.addWidget(self.farmer_edit, 2, 1, 1, 2)
        layout.addLayout(grid)
        layout.addStretch(1)

        actions = QHBoxLayout()
        self.btn_export = QPushButton("导出")
        self.btn_export.clicked.connect(self._export)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        actions.addStretch(1)
        actions.addWidget(self.btn_export)
        actions.addWidget(self.btn_cancel)
        layout.addLayout(actions)

    def params(self):
        out = {}
        if self.date_check.isChecked():
            out["start_date"] = self.start_edit.date().toString("yyyy-MM-dd")
            out["end_date"] = self.end_edit.date().toString("yyyy-MM-dd")
        variety_id = self.variety_combo.currentData()
        if variety_id:
            out["variety_id"] = int(variety_id)
        farmer = self.farmer_edit.text().strip()
        if farmer:
            out["farmer"] = farmer
        return out

    def _export(self):
        default_name = "入库明细_%s.xlsm" % datetime.now().strftime("%Y%m%d")
        path = dialogs.choose_save_path(
            self, default_name, "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.page.export_inbound_to(path, self.params())
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        record = getattr(self.page, "_record_export_result", None)
        if callable(record):
            record(result)
        self.accept()


class ExportActionsMixin(object):
    """导出核心方法（不弹框，直接落盘），供各页面复用。"""

    def _record_export_result(self, result):
        """页面可覆盖：导出完成后更新结果条。"""
        return None

    def export_raw_ledger_to(self, path):
        result = self.api.download("/api/export/raw-ledger", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_inspection_to(self, path):
        result = self.api.download("/api/export/inspection", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_regulatory_to(self, path):
        result = self.api.download("/api/export/regulatory", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_inbound_to(self, path, params=None):
        result = self.api.download(
            "/api/export/inbound", params=params or {}, save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_raw_grain_inspection_to(self, ticket_ids, path):
        params = {}
        if ticket_ids:
            params["ids"] = ",".join(str(int(i)) for i in ticket_ids)
        result = self.api.download(
            "/api/export/raw-grain-inspection", params=params, save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_full_data_to(self, path):
        result = self.api.download("/api/export/full-data", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_production_to(self, path):
        result = self.api.download("/api/export/production", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_retention_ledger_to(self, path):
        result = self.api.download("/api/export/retention-ledger", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_sales_to(self, path):
        result = self.api.download("/api/export/sales", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_workbook_to(self, path):
        result = self.api.download("/api/export/workbook", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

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
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_order_to(self, order_id, path):
        result = self.api.download(
            "/api/orders/%d/export" % int(order_id), save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_report_to(self, report_id, path):
        result = self.api.download(
            "/api/inspection-reports/%d/export" % int(report_id), save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_reports_to(self, report_ids, path):
        params = {"ids": ",".join(str(int(x)) for x in report_ids)}
        result = self.api.download(
            "/api/export/inspection-reports", params=params, save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def export_all_reports_to(self, path):
        result = self.api.download("/api/export/inspection-reports", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}