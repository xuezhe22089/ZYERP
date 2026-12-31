"""右侧上下文提示栏。"""

from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem,
    QHeaderView, QListWidget, QListWidgetItem, QScrollArea, QSizePolicy,
)

from .. import theme as T


class _PanelTable(QTableWidget):
    """右栏窄表格：列宽跟随面板并自动换行，避免文字被截断。"""

    def __init__(self, parent=None):
        super(_PanelTable, self).__init__(0, 0, parent)
        self._fitting = False
        self.setWordWrap(True)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.horizontalHeader().setFixedHeight(34)

    def fit_height(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            self.resizeRowsToContents()
            header_h = self.horizontalHeader().height() or 34
            rows_h = self.verticalHeader().length()
            total = header_h + rows_h + self.frameWidth() * 2 + 6
            target = max(68, min(320, total))
            if abs(self.height() - target) > 2 or self.minimumHeight() != target:
                self.setFixedHeight(target)
        finally:
            self._fitting = False

    def resizeEvent(self, event):
        super(_PanelTable, self).resizeEvent(event)
        if not self._fitting:
            QTimer.singleShot(0, self.fit_height)


class _PanelList(QListWidget):
    """右栏窄列表：按面板宽度自动换行并调整条目高度。"""

    def __init__(self, parent=None):
        super(_PanelList, self).__init__(parent)
        self._fitting = False
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideNone)
        self.setSpacing(2)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def fit_height(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            width = max(120, self.viewport().width() - 28)
            fm = self.fontMetrics()
            total = 8
            for idx in range(self.count()):
                item = self.item(idx)
                rect = fm.boundingRect(0, 0, width, 10000, Qt.TextWordWrap, item.text())
                height = max(32, rect.height() + 24)
                item.setSizeHint(QSize(0, height))
                total += height
                if idx:
                    total += self.spacing()
            target = max(56, min(280, total))
            if abs(self.height() - target) > 2 or self.minimumHeight() != target:
                self.setFixedHeight(target)
        finally:
            self._fitting = False

    def resizeEvent(self, event):
        super(_PanelList, self).resizeEvent(event)
        if not self._fitting:
            QTimer.singleShot(0, self.fit_height)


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
        self._title.setWordWrap(True)
        self._layout.addWidget(self._title)

        # 面板内容较长时整体纵向滚动，内部表格/列表保持自然高度，不互相挤压
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._body_widget = QFrame()
        self._body_widget.setObjectName("RightPanelBody")
        self._body = QVBoxLayout(self._body_widget)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(T.SPACE_CARD_GAP)
        self._body.addStretch(1)
        self._scroll.setWidget(self._body_widget)
        self._layout.addWidget(self._scroll, 1)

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
        table = _PanelTable(self)
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels([c.get("title", "") for c in columns])
        for row in rows or []:
            r = table.rowCount()
            table.insertRow(r)
            for col, column in enumerate(columns):
                text = str(row.get(column.get("key"), ""))
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                table.setItem(r, col, item)
        if on_activate is not None:
            def _double(row, column, _rows=rows, _callback=on_activate):
                items = _rows or []
                if 0 <= row < len(items):
                    _callback(items[row])
            table.cellDoubleClicked.connect(_double)
        self._append(table)
        table.fit_height()
        QTimer.singleShot(0, table.fit_height)
        return table

    def add_clickable_list(self, title, rows, text_fn, on_activate=None):
        """rows: list[dict]; text_fn(row)->str。双击/点击条目回调 on_activate(row)。"""
        if title:
            self.add_text(title, bold=True)
        widget = _PanelList(self)
        for row in rows or []:
            text = text_fn(row) if text_fn else str(row)
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, row)
            item.setToolTip(text)
            widget.addItem(item)
        if on_activate is not None:
            def _pick(current):
                row = current.data(Qt.UserRole)
                if row is not None:
                    on_activate(row)
            widget.itemDoubleClicked.connect(_pick)
        self._append(widget)
        widget.fit_height()
        QTimer.singleShot(0, widget.fit_height)
        return widget
