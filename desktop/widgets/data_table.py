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
        if isinstance(value, str):
            return "是" if value.strip().lower() in ("是", "true", "1", "yes", "y") else "否"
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
        self._natural_widths = {}
        self._fitting_widths = False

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
        self.horizontalHeader().setStretchLastSection(False)
        self.verticalHeader().setDefaultSectionSize(32)
        self.verticalHeader().setDefaultSectionSize(32)
        self.horizontalHeader().setFixedHeight(34)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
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
        self._natural_widths = self._measure_natural_widths()
        self._apply_auto_widths()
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
        self._natural_widths = self._measure_natural_widths()
        self._apply_auto_widths()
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
        self._apply_auto_widths()
        self._relayout_empty()

    def _measure_natural_widths(self):
        """按表头与单元格实际文字测量列宽，避免文字被截断或表格缩在左侧。"""
        widths = {}
        if not self._columns:
            return widths
        fm = self.fontMetrics()
        hfm = self.horizontalHeader().fontMetrics()
        row_count = self._model.rowCount()
        for idx, col in enumerate(self._columns):
            if self.isColumnHidden(idx):
                continue
            kind = col.get("kind") or "text"
            min_width = 78 if kind == "action" else 54
            header_w = hfm.horizontalAdvance(str(col.get("title") or "")) + 34
            cell_w = 0
            if row_count:
                # 大表抽样测量前/中/后段，控制耗时同时覆盖主要长度
                if row_count <= 300:
                    sample_rows = range(row_count)
                else:
                    sample_rows = sorted(set(
                        list(range(0, 60)) + list(range(0, row_count, max(1, row_count // 120)))
                        + list(range(max(0, row_count - 40), row_count))
                    ))
                for row_idx in sample_rows:
                    item = self._model.item(row_idx, idx)
                    if item is None:
                        continue
                    text = item.text()
                    if text:
                        cell_w = max(cell_w, fm.horizontalAdvance(text))
            natural = max(min_width, header_w, cell_w + 12)
            if self.checkable and idx == 0:
                natural += 22
            widths[idx] = int(natural)
        return widths

    def _apply_auto_widths(self):
        """列宽自适应：内容能放下时铺满表格宽度，放不下时保留横向滚动。"""
        if self._fitting_widths or not self._columns:
            return
        if not self._natural_widths:
            self._natural_widths = self._measure_natural_widths()
        visible = [(idx, self._natural_widths.get(idx, 0))
                   for idx in range(len(self._columns)) if not self.isColumnHidden(idx)]
        if not visible:
            return
        avail = self.viewport().width()
        if avail <= 0:
            avail = max(0, self.width() - 4)
        if avail <= 0:
            return
        widths = dict(visible)
        total = sum(widths.values())
        if total < avail:
            extra = avail - total
            distributed = 0
            for idx, base in visible:
                add = int(extra * base / total) if total else 0
                widths[idx] = base + add
                distributed += add
            remainder = avail - total - distributed
            if remainder > 0:
                # 余数给内容最宽的列，避免最后一列突然过宽
                widest = max(visible, key=lambda x: x[1])[0]
                widths[widest] += remainder
        self._fitting_widths = True
        try:
            self.horizontalHeader().setStretchLastSection(False)
            for idx, width in widths.items():
                if width > 0 and self.columnWidth(idx) != width:
                    self.setColumnWidth(idx, width)
        finally:
            self._fitting_widths = False

    def _relayout_empty(self):
        has = self._model.rowCount() > 0
        self._empty_label.setVisible(not has)
        if not has:
            self._empty_label.setGeometry(0, 0, self.width(), max(40, self.height()))
