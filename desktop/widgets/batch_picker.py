"""成品批次 / 原粮批次选择弹窗。"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QTableWidget, QTableWidgetItem, QDialogButtonBox,
    QLabel, QHeaderView,
)

from ..api_client import ApiError


class FinishedLotPickerDialog(QDialog):
    """成品批次选择器。

    require_qualified=True 时仅检验状态“合格”批次可选中，待检/不合格行禁用并显示原因。
    """

    def __init__(self, parent, lots, require_qualified=True):
        super(FinishedLotPickerDialog, self).__init__(parent)
        self.require_qualified = require_qualified
        self.selected_lot = None
        self._lots = list(lots or [])
        self.setWindowTitle("选择成品批次")
        self.resize(820, 460)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("双击行选择批次，仅列出有剩余库存的批次"))

        self.table = QTableWidget(0, 7, self)
        self.table.setHorizontalHeaderLabels(
            ["产品", "规格(kg)", "批次号", "生产日期", "剩余吨数", "检验状态", "报告编号"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(32)
        layout.addWidget(self.table)

        self._fill()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._ok_button = buttons.button(QDialogButtonBox.Ok)

        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda *_: self._accept())

    def _fill(self):
        for lot in self._lots:
            row = self.table.rowCount()
            self.table.insertRow(row)
            qualified = lot.get("inspection_status") == "合格"
            reason = lot.get("status_reason") or ""
            status_text = lot.get("inspection_status") or "待检"
            if not qualified and reason:
                status_text = "%s（%s）" % (status_text, reason)
            values = [
                lot.get("product_name", ""),
                str(lot.get("spec_kg", "")),
                lot.get("batch_no", ""),
                lot.get("production_date", ""),
                "%.2f" % float(lot.get("qty_remaining") or 0),
                status_text,
                lot.get("latest_report_no") or "",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col in (4,):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if self.require_qualified and not qualified:
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                self.table.setItem(row, col, item)

    def _on_select(self):
        self._ok_button.setEnabled(bool(self.table.selectedItems()))

    def _accept(self):
        row = self.table.currentRow()
        if row < 0:
            return
        lot = self._lots[row]
        if self.require_qualified and lot.get("inspection_status") != "合格":
            return
        self.selected_lot = lot
        self.accept()


def pick_finished_lot(parent, api, product_id=None, require_qualified=True,
                      only_uninspected=False):
    """拉取成品批次并弹窗选择，返回 dict 或 None。

    only_uninspected=True 时只列待检/不合格批次（出厂检验中心默认用，
    已检验合格的批次不再出现，避免重复检验）。
    """
    try:
        lots = api.get("/api/finished-lots")
    except ApiError:
        lots = []
    if product_id is not None:
        lots = [x for x in lots if x.get("product_id") == product_id]
    lots = [x for x in lots if float(x.get("qty_remaining") or 0) > 0]
    if only_uninspected:
        lots = [x for x in lots
                if (x.get("inspection_status") or "待检") != "合格"]
    dialog = FinishedLotPickerDialog(parent, lots, require_qualified=require_qualified)
    if dialog.exec_() == QDialog.Accepted:
        return dialog.selected_lot
    return None


class RawLotPickerDialog(QDialog):
    """原粮批次选择器，只列有剩余库存的批次。"""

    def __init__(self, parent, lots, variety_id=None):
        super(RawLotPickerDialog, self).__init__(parent)
        self.selected_lot = None
        self._lots = [x for x in (lots or []) if float(x.get("qty_remaining") or 0) > 0]
        if variety_id is not None:
            self._lots = [x for x in self._lots if x.get("variety_id") == variety_id]
        self.setWindowTitle("选择原粮批次")
        self.resize(680, 420)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("双击行选择原粮批次"))

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(["品种", "批次日期", "批次号", "剩余吨数", "出米率"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(32)
        layout.addWidget(self.table)

        for lot in self._lots:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [
                lot.get("variety_name", ""),
                lot.get("batch_date", ""),
                lot.get("batch_no", ""),
                "%.2f" % float(lot.get("qty_remaining") or 0),
                str(lot.get("yield_rate", "")),
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 3:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(row, col, item)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.table.cellDoubleClicked.connect(lambda *_: self._accept())

    def _accept(self):
        row = self.table.currentRow()
        if row < 0:
            return
        self.selected_lot = self._lots[row]
        self.accept()
