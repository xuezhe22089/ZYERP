"""通用数据表：QTableView + QStandardItemModel。"""

from PyQt5.QtCore import Qt, pyqtSignal, QSize
from PyQt5.QtGui import QStandardItem, QStandardItemModel, QBrush, QColor
from PyQt5.QtWidgets import (
    QTableView, QLabel, QAbstractItemView, QHeaderView, QApplication,
    QStyledItemDelegate, QStyle, QStyleOptionButton,
)

_ALIGN = {"left": Qt.AlignLeft, "right": Qt.AlignRight, "center": Qt.AlignCenter}


class _ActionDelegate(QStyledItemDelegate):
    """把 action 列绘制成可点击的小按钮。"""

    def paint(self, painter, option, index):
        opt = QStyleOptionButton()
        opt.rect = option.rect.adjusted(7, 4, -7, -4)
        opt.text = str(index.data(Qt.DisplayRole) or "打印")
        opt.state = QStyle.State_Enabled | QStyle.State_Raised
        if option.state & QStyle.State_MouseOver:
            opt.state |= QStyle.State_MouseOver
        QApplication.style().drawControl(QStyle.CE_PushButton, opt, painter, self.parent())


def _format_value(kind, value, fmt=None):
    if value is None:
        return ""
    if kind == "bool":
        return "是" if value else "否"
    if kind == "int":
        try:
            return str(int(round(float(value))))
        except (TypeError, ValueError):
            return str(value)
    if kind == "qty":
        try:
            return "%.2f" % float(value)
        except (TypeError, ValueError):
            return str(value)
    if kind == "money":
        try:
            return ("%.2f" % float(value))
        except (TypeError, ValueError):
            return str(value)
    if fmt:
        try:
            return fmt % value
        except Exception:
            return str(value)
    return str(value)


class DataTable(QTableView):
    """通用表格。

    构造: DataTable(parent=None, checkable=False, multi_select=False)
    信号: row_activated = pyqtSignal(dict)
    """

    row_activated = pyqtSignal(dict)
    action_triggered = pyqtSignal(dict, str)

    def __init__(self, parent=None, checkable=False, multi_select=False):
        super(DataTable, self).__init__(parent)
        self.checkable = checkable
        self.multi_select = multi_select
        self._columns = []
        self._rows = []

        self._model = QStandardItemModel(0, 0, self)
        self.setModel(self._model)

        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        if multi_select:
            self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        else:
            self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setSortingEnabled(True)
        self.setWordWrap(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.horizontalHeader().setDefaultSectionSize(120)
        self.verticalHeader().setDefaultSectionSize(32)
        self.verticalHeader().setDefaultSectionSize(32)
        self.horizontalHeader().setFixedHeight(34)
        self.setShowGrid(True)
        self.doubleClicked.connect(self._on_double_clicked)
        self.clicked.connect(self._on_clicked)

        self._empty_label = QLabel("暂无数据", self)
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setProperty("typ", "empty")
        self._empty_label.hide()

    # ---------------- 列与数据 ----------------

    def set_columns(self, columns):
        self._columns = list(columns or [])
        self._model.clear()
        self._model.setColumnCount(len(self._columns))
        for idx, col in enumerate(self._columns):
            self._model.setHorizontalHeaderItem(idx, QStandardItem(col.get("title", "")))
            width = col.get("width")
            if width:
                self.setColumnWidth(idx, int(width))
            if col.get("kind") == "action":
                self.setItemDelegateForColumn(idx, _ActionDelegate(self))
        self._relayout_empty()

    def set_rows(self, rows):
        self._rows = list(rows or [])
        self._model.removeRows(0, self._model.rowCount())
        for row in self._rows:
            items = []
            for col in self._columns:
                key = col.get("key")
                kind = col.get("kind", "text")
                align = col.get("align")
                if align is None:
                    align = "right" if kind in ("qty", "money", "int") else "left"
                if kind == "action":
                    text = col.get("action_label") or col.get("title") or "打印"
                else:
                    text = _format_value(kind, row.get(key), col.get("format"))
                item = QStandardItem(text)
                item.setTextAlignment(_ALIGN.get(align, Qt.AlignLeft) | Qt.AlignVCenter)
                item.setEditable(False)
                item.setData(row, Qt.UserRole)
                if self.checkable and key == self._columns[0].get("key"):
                    item.setCheckState(Qt.Unchecked)
                items.append(item)
            self._model.appendRow(items)
        self._relayout_empty()

    def rows(self):
        return list(self._rows)

    def selected_rows(self):
        indexes = self.selectionModel().selectedRows() if self.selectionModel() else []
        out = []
        for index in indexes:
            item = self._model.item(index.row(), 0)
            if item is not None:
                row = item.data(Qt.UserRole)
                if row is not None:
                    out.append(row)
        return out

    def selected_row(self):
        rows = self.selected_rows()
        return rows[0] if rows else None

    def row_at(self, view_row):
        item = self._model.item(view_row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def checked_rows(self):
        out = []
        for r in range(self._model.rowCount()):
            item = self._model.item(r, 0)
            if item is not None and item.checkState() == Qt.Checked:
                row = item.data(Qt.UserRole)
                if row is not None:
                    out.append(row)
        return out

    # ---------------- 事件 ----------------

    def _on_clicked(self, index):
        if not index.isValid() or index.column() >= len(self._columns):
            return
        col = self._columns[index.column()]
        if col.get("kind") != "action":
            return
        item = self._model.item(index.row(), 0)
        if item is not None:
            row = item.data(Qt.UserRole)
            if row is not None:
                self.action_triggered.emit(row, col.get("key", ""))

    def _on_double_clicked(self, index):
        if index.column() < len(self._columns):
            col = self._columns[index.column()]
            if col.get("kind") == "action":
                return
        item = self._model.item(index.row(), 0)
        if item is not None:
            row = item.data(Qt.UserRole)
            if row is not None:
                self.row_activated.emit(row)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_C and event.modifiers() & Qt.ControlModifier:
            self._copy_selection()
            event.accept()
            return
        super(DataTable, self).keyPressEvent(event)

    def _copy_selection(self):
        rows = self.selected_rows() or self._rows
        if not rows:
            return
        headers = [c.get("title", "") for c in self._columns]
        lines = ["\t".join(headers)]
        for row in rows:
            cells = []
            for col in self._columns:
                cells.append(str(row.get(col.get("key"), "")))
            lines.append("\t".join(cells))
        QApplication.clipboard().setText("\n".join(lines))

    def resizeEvent(self, event):
        super(DataTable, self).resizeEvent(event)
        self._relayout_empty()

    def _relayout_empty(self):
        has = self._model.rowCount() > 0
        self._empty_label.setVisible(not has)
        if not has:
            self._empty_label.setGeometry(0, 0, self.width(), max(40, self.height()))
