# -*- coding: utf-8 -*-
"""客户搜索下拉控件：支持按客户名称或销售地区过滤。"""

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QCompleter


def customer_display_text(customer):
    region = (customer.get("sales_region") or "").strip()
    name = (customer.get("name") or "").strip()
    if region and name:
        return "%s · %s" % (region, name)
    return name or region


class CustomerCombo(QComboBox):
    """可搜索客户下拉框。"""

    customer_changed = pyqtSignal(dict)
    selection_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super(CustomerCombo, self).__init__(parent)
        self.setEditable(True)
        self._customers = []
        self._loading = False
        self._empty_text = None
        self._last_selection_key = "__unset__"
        self._popup_open = False
        self.setCompleter(QCompleter(self))
        self.lineEdit().installEventFilter(self)
        self.currentIndexChanged.connect(self._on_index_changed)
        self.activated[int].connect(self._on_activated)
        self.editTextChanged.connect(self._on_text_changed)
        self.view().clicked.connect(self._on_view_clicked)

    def set_customers(self, customers, empty_text=None):
        """重设客户列表；保留原选中客户，找不到时回到占位项。"""
        old = self.current_customer()
        old_id = old.get("id") if isinstance(old, dict) else None
        self._empty_text = empty_text
        self._customers = sorted(
            [dict(c) for c in (customers or []) if isinstance(c, dict)],
            key=lambda c: (
                str(c.get("sales_region") or ""),
                str(c.get("name") or ""),
                int(c.get("id") or 0),
            ),
        )
        self._loading = True
        try:
            self._last_selection_key = "__unset__"
            self._rebuild(self._customers, add_placeholder=self._empty_text is not None)
            target = -1
            if old_id is not None:
                for idx in range(self.count()):
                    data = self.itemData(idx)
                    if isinstance(data, dict) and data.get("id") == old_id:
                        target = idx
                        break
            if target < 0:
                if self._empty_text is not None:
                    target = 0 if self.count() > 0 else -1
                elif self.count() > 0:
                    target = 0
            self.setCurrentIndex(target)
            if target >= 0:
                self.setEditText(self.itemText(target))
            else:
                self.setEditText("")
        finally:
            self._loading = False

    def current_customer(self):
        idx = self.currentIndex()
        if idx < 0 or idx >= self.count():
            return None
        data = self.itemData(idx)
        if isinstance(data, dict):
            return data
        return None

    def set_customer_id(self, customer_id):
        """按客户 ID 选中，找不到时清空选择；返回是否找到。"""
        self._loading = True
        try:
            self._rebuild(self._customers, add_placeholder=self._empty_text is not None)
            target = -1
            if customer_id is not None:
                for idx in range(self.count()):
                    data = self.itemData(idx)
                    if isinstance(data, dict) and data.get("id") == customer_id:
                        target = idx
                        break
            if target >= 0:
                self.setCurrentIndex(target)
                self.setEditText(self.itemText(target))
            else:
                self.clear_selection()
            self._last_selection_key = "__unset__"
            return target >= 0
        finally:
            self._loading = False

    def clear_selection(self):
        """回到占位项，不发出选择信号。"""
        self._loading = True
        try:
            self._rebuild(self._customers, add_placeholder=self._empty_text is not None)
            if self._empty_text is not None and self.count() > 0:
                self.setCurrentIndex(0)
                self.setEditText(self.itemText(0))
            else:
                self.setCurrentIndex(-1)
                self.setEditText("")
            self._last_selection_key = "__unset__"
        finally:
            self._loading = False

    # ---------------- 内部 ----------------

    def _filter(self, keyword):
        kw = (keyword or "").strip().lower()
        if not kw:
            return list(self._customers)
        out = []
        for customer in self._customers:
            hay = " ".join([
                str(customer.get("name") or ""),
                str(customer.get("sales_region") or ""),
                customer_display_text(customer),
            ]).lower()
            if kw in hay:
                out.append(customer)
        return out

    def _rebuild(self, customers, add_placeholder=False):
        self.blockSignals(True)
        try:
            self.clear()
            if add_placeholder and self._empty_text is not None:
                self.addItem(self._empty_text, None)
            for customer in customers:
                self.addItem(customer_display_text(customer), customer)
            fm = self.fontMetrics()
            max_w = max(
                (fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())),
                default=0,
            )
            self.view().setTextElideMode(Qt.ElideNone)
            self.view().setMinimumWidth(min(420, max(220, max_w + 48)))
        finally:
            self.blockSignals(False)

    def _emit_selection(self, idx):
        if self._loading:
            return
        customer = None
        if idx is not None and 0 <= idx < self.count():
            data = self.itemData(idx)
            if isinstance(data, dict):
                customer = data
        key = customer.get("id") if customer is not None else None
        if self._last_selection_key != "__unset__" and key == self._last_selection_key:
            return
        self._last_selection_key = key
        self.selection_changed.emit(customer)
        if customer is not None:
            self.customer_changed.emit(customer)

    def _select_index(self, idx):
        if idx < 0 or idx >= self.count():
            return
        self.setCurrentIndex(idx)
        self._emit_selection(idx)
        self.setEditText(self.itemText(idx))
        self.hidePopup()

    def showPopup(self):
        self._popup_open = True
        super(CustomerCombo, self).showPopup()

    def hidePopup(self):
        self._popup_open = False
        super(CustomerCombo, self).hidePopup()

    def eventFilter(self, obj, event):
        if obj is self.lineEdit() and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Return, Qt.Key_Enter) and self.currentIndex() < 0:
                for idx in range(self.count()):
                    if isinstance(self.itemData(idx), dict):
                        self._select_index(idx)
                        return True
            if key == Qt.Key_Down and not self.view().isVisible() and self.count() > 0:
                self.showPopup()
                return True
        return super(CustomerCombo, self).eventFilter(obj, event)

    def _on_index_changed(self, idx):
        self._emit_selection(idx)

    def _on_activated(self, idx):
        self._emit_selection(idx)

    def _on_view_clicked(self, index):
        if index is not None and index.isValid():
            self._select_index(index.row())

    def _on_text_changed(self, text):
        if self._loading or self._popup_open:
            return
        keyword = text or ""
        idx = self.currentIndex()
        if idx >= 0:
            data = self.itemData(idx)
            if isinstance(data, dict) and keyword == customer_display_text(data):
                return
            if data is None and self._empty_text is not None and keyword == self._empty_text:
                return
        filtered = self._filter(keyword)
        self._last_selection_key = "__unset__"
        self._loading = True
        try:
            self._rebuild(
                filtered,
                add_placeholder=self._empty_text is not None and not keyword.strip(),
            )
            self.setCurrentIndex(-1)
            self.setEditText(keyword)
        finally:
            self._loading = False
