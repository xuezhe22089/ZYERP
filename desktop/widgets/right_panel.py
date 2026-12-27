"""右侧上下文提示栏。"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHeaderView, QListWidget, QListWidgetItem,
)

from .. import theme as T


class RightPanel(QFrame):
    """右侧提示栏：标题、文本、表格、可点击列表。"""

    def __init__(self, parent=None):
        super(RightPanel, self).__init__(parent)
        self.setObjectName("RightPanel")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(
            T.SPACE_CARD_PADDING, T.SPACE_CARD_PADDING,
            T.SPACE_CARD_PADDING, T.SPACE_CARD_PADDING,
        )
        self._layout.setSpacing(T.SPACE_CARD_GAP)
        self._title = QLabel("提示")
        self._title.setProperty("typ", "sectionTitle")
        self._layout.addWidget(self._title)
        self._body = QVBoxLayout()
        self._body.setSpacing(T.SPACE_CARD_GAP)
        self._body.addStretch(1)
        self._layout.addLayout(self._body)

    def _append(self, widget):
        """把控件追加到提示栏顶部（末尾保留 stretch，内容不被纵向拉开）。"""
        if self._body.count() == 0:
            self._body.addStretch(1)
        self._body.insertWidget(self._body.count() - 1, widget)
        return widget

    def set_title(self, text):
        self._title.setText(text or "提示")

    def clear(self):
        while self._body.count():
            item = self._body.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 先脱离父级再延迟销毁，避免旧内容残留叠在新内容上
                widget.setParent(None)
                widget.deleteLater()

    def add_text(self, text, bold=False, color=None):
        label = QLabel(str(text or ""))
        label.setWordWrap(True)
        if bold:
            label.setProperty("typ", "bodyStrong")
        if color:
            label.setStyleSheet("color: %s;" % color)
        self._append(label)
        return label

    def add_table(self, title, rows, columns, on_activate=None):
        """rows: list[dict]; columns: [{"key","title","width"?}, ...]。双击行回调 on_activate(row)。"""
        if title:
            self.add_text(title, bold=True)
        table = QTableWidget(0, len(columns), self)
        table.setHorizontalHeaderLabels([c.get("title", "") for c in columns])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(32)
        for row in rows or []:
            r = table.rowCount()
            table.insertRow(r)
            for col, column in enumerate(columns):
                item = QTableWidgetItem(str(row.get(column.get("key"), "")))
                table.setItem(r, col, item)
        if on_activate is not None:
            def _double(row, column, _rows=rows, _callback=on_activate):
                items = _rows or []
                if 0 <= row < len(items):
                    _callback(items[row])
            table.cellDoubleClicked.connect(_double)
        self._append(table)
        return table

    def add_clickable_list(self, title, rows, text_fn, on_activate=None):
        """rows: list[dict]; text_fn(row)->str。双击/点击条目回调 on_activate(row)。"""
        if title:
            self.add_text(title, bold=True)
        widget = QListWidget(self)
        for row in rows or []:
            item = QListWidgetItem(text_fn(row) if text_fn else str(row))
            item.setData(Qt.UserRole, row)
            widget.addItem(item)
        if on_activate is not None:
            def _pick(current):
                row = current.data(Qt.UserRole)
                if row is not None:
                    on_activate(row)
            widget.itemDoubleClicked.connect(_pick)
        self._append(widget)
        return widget
