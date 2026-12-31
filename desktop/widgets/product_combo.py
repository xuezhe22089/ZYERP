"""产品搜索下拉控件：支持关键字包含过滤。"""

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QCompleter

from ..formatting import fmt_trim_number


def product_name_kg_text(product):
    """产品简称显示：产品名+规格kg，去掉外层括号和整数 .0。"""
    name = product.get("name", "")
    spec_kg = product.get("spec_kg")
    if spec_kg:
        return "%s%skg" % (name, fmt_trim_number(spec_kg))
    return name


class ProductCombo(QComboBox):
    """产品选择下拉。

    产品 dict 键: id, name, spec_kg, spec_jin, standard, eagle_mark, quality_grade。
    可用 display_formatter 自定义下拉显示文字，默认显示“产品名（规格kg）”。
    信号:
        product_changed(dict): 选中具体产品时发出；
        selection_changed(object): 任意选择变化时发出，未选产品（占位项）时为 None。
    """

    product_changed = pyqtSignal(dict)
    selection_changed = pyqtSignal(object)

    def __init__(self, parent=None, display_formatter=None):
        super(ProductCombo, self).__init__(parent)
        self.setEditable(True)
        self._products = []
        self._loading = False
        self._empty_text = None
        self._last_selection_key = "__unset__"
        self._display_formatter = display_formatter
        self._popup_open = False
        self.setCompleter(QCompleter(self))
        self.lineEdit().installEventFilter(self)
        self.currentIndexChanged.connect(self._on_index_changed)
        self.activated[int].connect(self._on_activated)
        self.editTextChanged.connect(self._on_text_changed)
        self.view().clicked.connect(self._on_view_clicked)

    def set_products(self, products, empty_text=None):
        """重设产品列表；empty_text 不为 None 时第一项为可清空的占位项。"""
        old = self.current_product()
        old_id = old.get("id") if isinstance(old, dict) else None
        self._empty_text = empty_text
        self._products = list(products or [])
        self._loading = True
        try:
            self._last_selection_key = "__unset__"
            self._rebuild(self._products, add_placeholder=self._empty_text is not None)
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

    def current_product(self):
        idx = self.currentIndex()
        if idx < 0 or idx >= self.count():
            return None
        data = self.itemData(idx)
        if isinstance(data, dict):
            return data
        return None

    def set_product_id(self, pid):
        """程序设置当前产品；优先在完整列表中定位，过滤状态下也会恢复完整列表。"""
        self._loading = True
        try:
            self._rebuild(self._products, add_placeholder=self._empty_text is not None)
            target = -1
            for idx in range(self.count()):
                data = self.itemData(idx)
                if isinstance(data, dict) and data.get("id") == pid:
                    target = idx
                    break
            self.setCurrentIndex(target)
            if target >= 0:
                self.setEditText(self.itemText(target))
            else:
                self.setEditText("")
            self._last_selection_key = "__unset__"
        finally:
            self._loading = False

    def clear_selection(self):
        """回到占位项（或空选择），不发出选择信号。"""
        self._loading = True
        try:
            self._rebuild(self._products, add_placeholder=self._empty_text is not None)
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

    def _display_text(self, product):
        if self._display_formatter is not None:
            return self._display_formatter(product)
        return self._default_display_text(product)

    @staticmethod
    def _default_display_text(product):
        name = product.get("name", "")
        spec_kg = product.get("spec_kg")
        if spec_kg:
            return "%s（%skg）" % (name, spec_kg)
        return name

    def _filter(self, keyword):
        kw = (keyword or "").strip().lower()
        if not kw:
            return list(self._products)
        out = []
        for product in self._products:
            hay = " ".join([
                str(product.get("name", "")),
                str(product.get("spec_kg", "")),
                str(product.get("spec_jin", "")),
                str(product.get("standard", "")),
                self._display_text(product),
            ]).lower()
            if kw in hay:
                out.append(product)
        return out

    def _rebuild(self, products, add_placeholder=False):
        self.blockSignals(True)
        try:
            self.clear()
            if add_placeholder and self._empty_text is not None:
                self.addItem(self._empty_text, None)
            for product in products:
                self.addItem(self._display_text(product), product)
            fm = self.fontMetrics()
            max_w = max(
                (fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())),
                default=0,
            )
            self.view().setTextElideMode(Qt.ElideNone)
            self.view().setMinimumWidth(min(640, max(220, max_w + 48)))
        finally:
            self.blockSignals(False)

    def _emit_selection(self, idx):
        if self._loading:
            return
        product = None
        if idx is not None and 0 <= idx < self.count():
            data = self.itemData(idx)
            if isinstance(data, dict):
                product = data
        key = product.get("id") if product is not None else None
        if self._last_selection_key != "__unset__" and key == self._last_selection_key:
            return
        self._last_selection_key = key
        self.selection_changed.emit(product)
        if product is not None:
            self.product_changed.emit(product)

    def _select_index(self, idx):
        if idx < 0 or idx >= self.count():
            return
        self.setCurrentIndex(idx)
        self._emit_selection(idx)
        self.setEditText(self.itemText(idx))
        self.hidePopup()

    def showPopup(self):
        self._popup_open = True
        super(ProductCombo, self).showPopup()

    def hidePopup(self):
        self._popup_open = False
        super(ProductCombo, self).hidePopup()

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
        return super(ProductCombo, self).eventFilter(obj, event)

    def _on_index_changed(self, idx):
        self._emit_selection(idx)

    def _on_activated(self, idx):
        # 用户从下拉列表明确选中一项（即使索引未变化也要按选中处理）
        self._emit_selection(idx)

    def _on_view_clicked(self, index):
        # 鼠标直接点选列表项时同步完成选中并收起弹层，避免只改视图当前行但控件值未更新
        if index is not None and index.isValid():
            self._select_index(index.row())

    def _on_text_changed(self, text):
        if self._loading or self._popup_open:
            return
        keyword = text or ""
        # 选中下拉项/程序设置显示文本时 QComboBox 会回写编辑框，
        # 此时文本等于当前项显示文本，属于选中回显而非关键字输入。
        idx = self.currentIndex()
        if idx >= 0:
            data = self.itemData(idx)
            if isinstance(data, dict) and keyword == self._display_text(data):
                return
            if data is None and self._empty_text is not None and keyword == self._empty_text:
                return
        # 输入关键字：按包含关系过滤，保留输入文本，不预选任何结果，
        # 避免 current_product() 返回不匹配的旧产品或未经确认的首项。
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
