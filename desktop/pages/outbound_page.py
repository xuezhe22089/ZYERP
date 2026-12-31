# -*- coding: utf-8 -*-
"""出库销售页面（契约 5.3）。

类: OutboundPage(BasePage)
构造: OutboundPage(api, main_window)
"""

from datetime import datetime

from PyQt5.QtCore import Qt, QDate
from PyQt5 import sip
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QComboBox, QDoubleSpinBox,
    QDateEdit, QFrame, QHeaderView, QAbstractItemView,
)

from .. import theme as T
from ..api_client import ApiError
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.form_container import FormContainer
from ..widgets.right_panel import RightPanel
from ..widgets.product_combo import ProductCombo, product_name_kg_text
from ..widgets.customer_combo import CustomerCombo
from ..widgets.export_actions import ExportActionsMixin
from ..widgets import dialogs
from .. import printing
from ..formatting import fmt_three_trim as _fmt_qty, fmt_two as _fmt_money, fmt_two as _fmt_weight


DETAIL_COLUMNS = [
    "产品名称", "成品批次", "规格(斤)", "袋数", "单价(元/斤)", "重量(吨)",
    "金额(元)", "执行标准", "鹰标", "检验报告号", "备注",
]
ROW_COUNT = 8


class OutboundPage(ExportActionsMixin, BasePage):
    """出库单录入、列表、销售记录与打印导出。"""

    module_key = "outbound"

    def __init__(self, api, main_window):
        super(OutboundPage, self).__init__(api, main_window)
        self._lots = []
        self._customers = []
        self._active_row = 0
        self._last_order = None
        self._saved_form_state = None
        self._settings = {}
        self._active_right_panel = None
        self._build_ui()
        self.refresh()

    # ---------------- 界面 ----------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
        layout.setSpacing(T.SPACE_CARD_GAP)

        # 结果条：保存成功后显示
        self.result_frame = QFrame()
        self.result_frame.setFrameShape(QFrame.StyledPanel)
        result_bar = QHBoxLayout(self.result_frame)
        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.btn_print_result = QPushButton("打印出库单")
        self.btn_print_result.clicked.connect(self.on_print_preview)
        self.btn_export_result = QPushButton("导出 .xlsm")
        self.btn_export_result.clicked.connect(self.on_export)
        self.btn_continue = QPushButton("继续下一单")
        self.btn_continue.clicked.connect(self._continue_next)
        result_bar.addWidget(self.result_label, 1)
        result_bar.addWidget(self.btn_print_result)
        result_bar.addWidget(self.btn_export_result)
        result_bar.addWidget(self.btn_continue)
        self.result_frame.hide()
        layout.addWidget(self.result_frame)

        # 表头表单
        form_widget = QWidget()
        form = QGridLayout(form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        form.setColumnStretch(5, 1)

        self.order_date = QDateEdit()
        self.order_date.setCalendarPopup(True)
        self.order_date.setDisplayFormat("yyyy-MM-dd")
        self.order_date.setMaximumDate(QDate.currentDate())
        self.order_date.setDate(datetime.now().date())
        self.order_date.setMaximumWidth(T.WIDTH_FIELD_DATE)

        self.sales_region_edit = QLineEdit()
        self.sales_region_edit.setMaximumWidth(220)
        self.customer_edit = QLineEdit()
        self.customer_edit.setMaximumWidth(300)
        self.contact_edit = QLineEdit()
        self.contact_edit.setMaximumWidth(T.WIDTH_FIELD_SHORT)
        self.phone_edit = QLineEdit()
        self.phone_edit.setMaximumWidth(T.WIDTH_FIELD_SHORT)
        self.handler_edit = QLineEdit()
        self.handler_edit.setMaximumWidth(T.WIDTH_FIELD_SHORT)
        self.keeper_edit = QLineEdit()
        self.keeper_edit.setMaximumWidth(T.WIDTH_FIELD_SHORT)
        self.remark_edit = QLineEdit()
        self.remark_edit.setMaximumWidth(520)

        self.customer_combo = CustomerCombo()
        self.customer_combo.setMaximumWidth(420)
        self.customer_combo.set_customers([], empty_text="选择客户（可搜索名称或地区）")
        self.customer_combo.customer_changed.connect(self._on_customer_selected)
        self.sales_region_edit.textEdited.connect(self._on_customer_fields_edited)
        self.customer_edit.textEdited.connect(self._on_customer_fields_edited)

        form.addWidget(QLabel("选择客户"), 0, 0)
        form.addWidget(self.customer_combo, 0, 1, 1, 5)
        form.addWidget(QLabel("出库日期"), 1, 0)
        form.addWidget(self.order_date, 1, 1)
        form.addWidget(QLabel("销售地区 *"), 1, 2)
        form.addWidget(self.sales_region_edit, 1, 3)
        form.addWidget(QLabel("企业名称 *"), 1, 4)
        form.addWidget(self.customer_edit, 1, 5)
        form.addWidget(QLabel("联系人"), 2, 0)
        form.addWidget(self.contact_edit, 2, 1)
        form.addWidget(QLabel("电话"), 2, 2)
        form.addWidget(self.phone_edit, 2, 3)
        form.addWidget(QLabel("经手人"), 2, 4)
        form.addWidget(self.handler_edit, 2, 5)
        form.addWidget(QLabel("保管员"), 3, 0)
        form.addWidget(self.keeper_edit, 3, 1)
        form.addWidget(QLabel("备注"), 3, 2)
        form.addWidget(self.remark_edit, 3, 3, 1, 3)
        self.form_container = FormContainer(form_widget)
        layout.addWidget(self.form_container)

        # 明细表格
        self.detail_table = QTableWidget(ROW_COUNT, len(DETAIL_COLUMNS))
        self.detail_table.setHorizontalHeaderLabels(DETAIL_COLUMNS)
        self.detail_table.verticalHeader().setVisible(False)
        self.detail_table.verticalHeader().setDefaultSectionSize(30)
        header = self.detail_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(60)
        for col, width in (
            (0, 220), (1, 360), (2, 80), (3, 80), (4, 105), (5, 90),
            (6, 100), (7, 110), (8, 60), (9, 150), (10, 150),
        ):
            self.detail_table.setColumnWidth(col, width)
        self.detail_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.detail_table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.detail_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.detail_table.setMinimumHeight(180)
        for row in range(ROW_COUNT):
            self._build_row(row)
        layout.addWidget(self.detail_table, 1)

        self.summary_label = QLabel("共 0 行　总袋数 0　总重量 0.00 吨　总金额 ¥0.00")
        layout.addWidget(self.summary_label)

        # 底部标签表格在 bottom_tabs() 中创建
        self.orders_table = DataTable(self, checkable=True)
        order_columns = [
            {"key": "order_no", "title": "出库单号", "width": 130},
            {"key": "order_date", "title": "日期", "width": 100},
            {"key": "sales_region", "title": "销售地区", "width": 130},
            {"key": "customer_name", "title": "企业名称", "width": 160},
            {"key": "item_count", "title": "行数", "width": 60, "align": "center", "kind": "int"},
            {"key": "total_bags", "title": "总袋数", "width": 80, "align": "right", "kind": "qty"},
            {"key": "total_weight", "title": "重量(吨)", "width": 100, "align": "right", "kind": "qty"},
            {"key": "total_amount", "title": "金额(元)", "width": 110, "align": "right", "kind": "money"},
            {"key": "void_status_text", "title": "状态", "width": 90, "align": "center"},
            {"key": "print_action", "title": "打印", "width": 70, "align": "center",
             "kind": "action", "action_label": "打印"},
        ]
        if (self.api.user or {}).get("role") == "管理员":
            order_columns.append({
                "key": "void_action", "title": "作废", "width": 70, "align": "center",
                "kind": "action", "action_label": "作废",
            })
        else:
            order_columns.append({
                "key": "scrap_apply_action", "title": "报废", "width": 90, "align": "center",
                "kind": "action", "action_label": "申请报废",
            })
        self.orders_table.set_columns(order_columns)
        self.orders_table.row_activated.connect(self._open_order)
        self.orders_table.action_triggered.connect(self._on_orders_action)

        self.sales_table = DataTable(self)
        self.sales_table.set_columns([
            {"key": "seq", "title": "序号", "width": 60, "align": "center", "kind": "int"},
            {"key": "print_action", "title": "打印", "width": 70, "align": "center",
             "kind": "action", "action_label": "打印"},
            {"key": "order_no", "title": "出库单号", "width": 130},
            {"key": "product_name", "title": "产品名称", "width": 150},
            {"key": "batch_no", "title": "批次", "width": 120},
            {"key": "spec_jin", "title": "规格(斤)", "width": 80, "align": "center", "format": "%g"},
            {"key": "bags", "title": "袋数", "width": 80, "align": "right", "kind": "qty"},
            {"key": "sales_region", "title": "销售地区", "width": 120},
            {"key": "customer_name", "title": "企业名称", "width": 150},
            {"key": "contact", "title": "联系人", "width": 90},
            {"key": "phone", "title": "电话", "width": 110},
            {"key": "report_no", "title": "检验报告号", "width": 130},
            {"key": "remark", "title": "备注", "width": 140},
        ])
        self.sales_table.action_triggered.connect(self._on_sales_action)

    def _build_row(self, row):
        # 第一级：可搜索产品下拉（只列有合格可出库库存的产品）
        product_combo = ProductCombo(display_formatter=product_name_kg_text)
        product_combo.set_products([], empty_text="请选择产品")
        self.detail_table.setCellWidget(row, 0, product_combo)
        product_combo.selection_changed.connect(
            lambda product, r=row: self._on_product_changed(r, product)
        )
        # 第二级：按所选产品过滤的成品批次下拉
        lot_combo = QComboBox()
        lot_combo.setEditable(False)
        lot_combo.addItem("请先选择产品", None)
        self.detail_table.setCellWidget(row, 1, lot_combo)
        lot_combo.currentIndexChanged.connect(lambda idx, r=row: self._on_lot_changed(r))

        bags_spin = QDoubleSpinBox()
        bags_spin.setDecimals(0)
        bags_spin.setMinimum(0)
        bags_spin.setMaximum(999999)
        bags_spin.valueChanged.connect(lambda *_: self._recalc_row(row))
        self.detail_table.setCellWidget(row, 3, bags_spin)

        price_spin = QDoubleSpinBox()
        price_spin.setDecimals(4)
        price_spin.setMinimum(0)
        price_spin.setMaximum(999999)
        price_spin.valueChanged.connect(lambda *_: self._recalc_row(row))
        self.detail_table.setCellWidget(row, 4, price_spin)

        remark_edit = QLineEdit()
        self.detail_table.setCellWidget(row, 10, remark_edit)
        remark_edit.textChanged.connect(lambda *_: self._recalc_summary())

        for col in (2, 5, 6, 7, 8, 9):
            item = QTableWidgetItem("")
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.detail_table.setItem(row, col, item)

    # ---------------- 批次加载与行计算 ----------------

    @staticmethod
    def _lot_shippable(lot):
        return lot.get("inspection_status") == "合格" and lot.get("shippable") is not False

    def _product_options(self):
        """从有合格可出库库存的成品批次聚合产品候选。"""
        seen = {}
        for lot in self._lots:
            if not self._lot_shippable(lot):
                continue
            pid = lot.get("product_id")
            if pid is None or pid in seen:
                continue
            seen[pid] = {
                "id": pid,
                "name": lot.get("product_name") or "",
                "spec_kg": lot.get("spec_kg"),
                "spec_jin": lot.get("spec_jin"),
                "standard": lot.get("standard") or "",
                "eagle_mark": bool(lot.get("eagle_mark")),
                "quality_grade": lot.get("quality_grade") or "",
            }
        return sorted(seen.values(), key=lambda p: (str(p.get("name") or ""), p.get("id")))

    def _reload_lots(self):
        try:
            self._lots = self.api.get("/api/finished-lots", params={"only_available": 1})
        except ApiError:
            self._lots = []
        if not isinstance(self._lots, list):
            self._lots = []
        product_options = self._product_options()
        active = self._active_row
        for row in range(ROW_COUNT):
            product_combo = self.detail_table.cellWidget(row, 0)
            if product_combo is None:
                continue
            product_combo.set_products(product_options, empty_text="请选择产品")
            self._fill_lot_combo(row)
            self._on_lot_changed(row)
        self._active_row = active

    def _fill_lot_combo(self, row, keep_lot_id=None):
        combo = self.detail_table.cellWidget(row, 1)
        if combo is None:
            return
        product_combo = self.detail_table.cellWidget(row, 0)
        product = product_combo.current_product() if product_combo is not None else None
        if keep_lot_id is None:
            current = combo.currentData()
            keep_lot_id = current.get("id") if isinstance(current, dict) else None
        combo.blockSignals(True)
        combo.clear()
        if product is None:
            combo.addItem("请先选择产品", None)
        else:
            combo.addItem("请选择成品批次", None)
            lots = [
                l for l in self._lots
                if l.get("product_id") == product.get("id") and self._lot_shippable(l)
            ]
            for lot in lots:
                label = "%s · 余 %s 吨 · 报告 %s" % (
                    lot.get("batch_no") or "", _fmt_weight(lot.get("qty_remaining")),
                    lot.get("latest_report_no") or "-",
                )
                combo.addItem(label, lot)
                if keep_lot_id is not None and lot.get("id") == keep_lot_id:
                    combo.setCurrentIndex(combo.count() - 1)
        combo.blockSignals(False)
        fm = combo.fontMetrics()
        max_w = max(
            (fm.horizontalAdvance(combo.itemText(i)) for i in range(combo.count())),
            default=0,
        )
        combo.view().setTextElideMode(Qt.ElideNone)
        combo.view().setMinimumWidth(min(640, max(260, max_w + 48)))

    def _on_product_changed(self, row, product):
        self._active_row = row
        product_combo = self.detail_table.cellWidget(row, 0)
        if product_combo is not None:
            product_combo.setToolTip(product_combo.currentText())
        combo = self.detail_table.cellWidget(row, 1)
        self._fill_lot_combo(row, keep_lot_id=-1)
        if product is not None and combo is not None and combo.count() == 2:
            # 该产品只有一个合格可出库批次时自动带出，减少一次点击
            combo.blockSignals(True)
            combo.setCurrentIndex(1)
            combo.blockSignals(False)
        self._on_lot_changed(row)

    def _current_lot(self, row):
        combo = self.detail_table.cellWidget(row, 1)
        if combo is None:
            return None
        return combo.currentData()

    def _on_lot_changed(self, row):
        self._active_row = row
        combo = self.detail_table.cellWidget(row, 1)
        if combo is not None:
            combo.setToolTip(combo.currentText() if combo.currentIndex() > 0 else "")
        lot = self._current_lot(row)
        if lot is None:
            self._set_row_text(row, 2, "")
            self._set_row_text(row, 7, "")
            self._set_row_text(row, 8, "")
            self._set_row_text(row, 9, "")
            self._recalc_row(row)
            return
        self._set_row_text(row, 2, _fmt_qty(lot.get("spec_jin")))
        self._set_row_text(row, 7, lot.get("standard") or "")
        self._set_row_text(row, 8, "是" if lot.get("eagle_mark") else "否")
        self._set_row_text(row, 9, lot.get("latest_report_no") or "")
        self._recalc_row(row)

    def _set_row_text(self, row, col, text):
        item = self.detail_table.item(row, col)
        if item is not None:
            item.setText(str(text or ""))

    def _row_values(self, row):
        lot = self._current_lot(row)
        bags_spin = self.detail_table.cellWidget(row, 3)
        price_spin = self.detail_table.cellWidget(row, 4)
        remark_edit = self.detail_table.cellWidget(row, 10)
        bags = float(bags_spin.value()) if bags_spin else 0.0
        price = float(price_spin.value()) if price_spin else 0.0
        remark = remark_edit.text().strip() if remark_edit else ""
        spec_jin = float(lot.get("spec_jin")) if lot and lot.get("spec_jin") else 0.0
        weight = round(spec_jin * bags / 2000.0, 3) if lot else 0.0
        amount = round(spec_jin * bags * price, 2) if lot else 0.0
        return {
            "lot": lot, "bags": bags, "price": price, "remark": remark,
            "spec_jin": spec_jin, "weight": weight, "amount": amount,
        }

    def _recalc_row(self, row):
        values = self._row_values(row)
        self._set_row_text(row, 5, _fmt_weight(values["weight"]))
        self._set_row_text(row, 6, _fmt_money(values["amount"]))
        # 库存不足标红
        lot = values["lot"]
        bad = False
        if lot and values["bags"] > 0:
            remaining = float(lot.get("qty_remaining") or 0)
            max_bags = remaining * 2000.0 / values["spec_jin"] if values["spec_jin"] else 0.0
            if values["bags"] > max_bags + 1e-6:
                bad = True
                bags_spin = self.detail_table.cellWidget(row, 3)
                if bags_spin:
                    bags_spin.setToolTip("库存不足，最多可出 %s 袋（剩余 %s 吨）" % (
                        _fmt_qty(max_bags), _fmt_weight(remaining)))
        else:
            bags_spin = self.detail_table.cellWidget(row, 3)
            if bags_spin:
                bags_spin.setToolTip("")
        for col in (3, 5, 6):
            item = self.detail_table.item(row, col)
            if item is not None:
                item.setForeground(QBrush(QColor(T.COLOR_DANGER if bad else T.COLOR_TEXT)))
        self._recalc_summary()

    def _recalc_summary(self):
        total_bags = 0.0
        total_weight = 0.0
        total_amount = 0.0
        valid = 0
        for row in range(ROW_COUNT):
            values = self._row_values(row)
            if values["lot"] and values["bags"] > 0:
                valid += 1
                total_bags += values["bags"]
                total_weight += values["weight"]
                total_amount += values["amount"]
        self.summary_label.setText(
            "共 %d 行　总袋数 %s　总重量 %.2f 吨　总金额 ¥%.2f" % (
                valid, _fmt_qty(total_bags), total_weight, total_amount)
        )

    # ---------------- 对外方法 ----------------

    def refresh(self):
        try:
            self._settings = self.api.get("/api/settings") or {}
        except ApiError:
            self._settings = {}
        if not self.handler_edit.text():
            self.handler_edit.setText(self._settings.get("default_handler") or "")
        if not self.keeper_edit.text():
            self.keeper_edit.setText(self._settings.get("default_keeper") or "")
        self._reload_customers()
        self._reload_lots()
        self._refresh_orders()
        self._refresh_sales()
        self._refresh_right_panel()

    def _reload_customers(self):
        try:
            rows = self.api.get("/api/customers")
        except ApiError:
            rows = []
        self._customers = rows if isinstance(rows, list) else []
        self.customer_combo.set_customers(
            self._customers, empty_text="选择客户（可搜索名称或地区）"
        )

    def _on_customer_selected(self, customer):
        if not isinstance(customer, dict):
            return
        self.sales_region_edit.setText(customer.get("sales_region") or "")
        self.customer_edit.setText(customer.get("name") or "")
        self.contact_edit.setText(customer.get("contact") or "")
        self.phone_edit.setText(customer.get("phone") or "")

    def _on_customer_fields_edited(self, *_args):
        selected = self.customer_combo.current_customer()
        if not isinstance(selected, dict):
            return
        if (
            self.sales_region_edit.text().strip() != (selected.get("sales_region") or "")
            or self.customer_edit.text().strip() != (selected.get("name") or "")
        ):
            self.customer_combo.clear_selection()

    def fill_order(self, sales_region, customer_name, items, contact="", phone="",
                   order_date="", handler="", keeper="", remark=""):
        """按既有单据回填表头与明细，items: [{finished_lot_id, bags, unit_price, remark}]。"""
        self._saved_form_state = None
        self.sales_region_edit.setText(sales_region or "")
        self.customer_edit.setText(customer_name or "")
        self.contact_edit.setText(contact or "")
        self.phone_edit.setText(phone or "")
        self.handler_edit.setText(handler or self._settings.get("default_handler") or "")
        self.keeper_edit.setText(keeper or self._settings.get("default_keeper") or "")
        self.remark_edit.setText(remark or "")
        matched = next(
            (
                c for c in self._customers
                if isinstance(c, dict)
                and (c.get("sales_region") or "") == (sales_region or "")
                and (c.get("name") or "") == (customer_name or "")
            ),
            None,
        )
        if matched is not None:
            self.customer_combo.set_customer_id(matched.get("id"))
        else:
            self.customer_combo.clear_selection()
        if order_date:
            self.order_date.setDate(datetime.strptime(order_date, "%Y-%m-%d").date())
        for row in range(ROW_COUNT):
            self._clear_row(row)
        for idx, item in enumerate(items or []):
            if idx >= ROW_COUNT:
                break
            lot_id = item.get("finished_lot_id")
            lot = next((x for x in self._lots if x.get("id") == lot_id), None)
            product_combo = self.detail_table.cellWidget(idx, 0)
            if product_combo is not None and lot is not None:
                product_combo.set_product_id(lot.get("product_id"))
            self._fill_lot_combo(idx, keep_lot_id=lot_id)
            combo = self.detail_table.cellWidget(idx, 1)
            if combo is not None and lot is not None:
                for i in range(combo.count()):
                    data = combo.itemData(i)
                    if isinstance(data, dict) and data.get("id") == lot_id:
                        combo.blockSignals(True)
                        combo.setCurrentIndex(i)
                        combo.blockSignals(False)
                        break
                self._on_lot_changed(idx)
            bags_spin = self.detail_table.cellWidget(idx, 3)
            price_spin = self.detail_table.cellWidget(idx, 4)
            remark_edit = self.detail_table.cellWidget(idx, 10)
            if bags_spin:
                bags_spin.setValue(float(item.get("bags") or 0))
            if price_spin:
                price_spin.setValue(float(item.get("unit_price") or 0))
            if remark_edit:
                remark_edit.setText(item.get("remark") or "")
        self._recalc_summary()

    def _clear_row(self, row):
        product_combo = self.detail_table.cellWidget(row, 0)
        if product_combo is not None:
            product_combo.blockSignals(True)
            product_combo.clear_selection()
            product_combo.blockSignals(False)
        combo = self.detail_table.cellWidget(row, 1)
        if combo:
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("请先选择产品", None)
            combo.blockSignals(False)
        bags_spin = self.detail_table.cellWidget(row, 3)
        if bags_spin:
            bags_spin.blockSignals(True)
            bags_spin.setValue(0)
            bags_spin.blockSignals(False)
        price_spin = self.detail_table.cellWidget(row, 4)
        if price_spin:
            price_spin.blockSignals(True)
            price_spin.setValue(0)
            price_spin.blockSignals(False)
        remark_edit = self.detail_table.cellWidget(row, 10)
        if remark_edit:
            remark_edit.setText("")
        for col in (2, 5, 6, 7, 8, 9):
            self._set_row_text(row, col, "")

    def submit(self):
        """校验并提交出库单，返回后端订单 dict；失败 raise ApiError。"""
        region = self.sales_region_edit.text().strip()
        customer = self.customer_edit.text().strip()
        if not region:
            raise ApiError("请填写销售地区")
        if not customer:
            raise ApiError("请填写企业名称")

        items = []
        for row in range(ROW_COUNT):
            values = self._row_values(row)
            lot = values["lot"]
            if lot is None:
                continue
            if values["bags"] <= 0 or not float(values["bags"]).is_integer():
                raise ApiError("第 %d 行袋数必须为正整数，不能填小数" % (row + 1))
            if values["price"] <= 0:
                raise ApiError("第 %d 行单价必须大于 0" % (row + 1))
            items.append({
                "finished_lot_id": lot.get("id"),
                "bags": values["bags"],
                "unit_price": values["price"],
                "remark": values["remark"],
            })
        if not items:
            raise ApiError("请至少添加一行出库产品")

        payload = {
            "order_date": self.order_date.date().toString("yyyy-MM-dd"),
            "sales_region": region,
            "customer_name": customer,
            "contact": self.contact_edit.text().strip(),
            "phone": self.phone_edit.text().strip(),
            "handler": self.handler_edit.text().strip(),
            "keeper": self.keeper_edit.text().strip(),
            "remark": self.remark_edit.text().strip(),
            "items": items,
        }
        order = self.api.post("/api/orders", payload)
        self._last_order = order
        return order

    def on_save(self):
        try:
            order = self.submit()
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self.result_label.setText(
            "出库单 %s　企业：%s　总重量 %.2f 吨　总金额 ¥%.2f" % (
                order.get("order_no"), order.get("customer_name"),
                float(order.get("total_weight") or 0),
                float(order.get("total_amount") or 0))
        )
        self.result_frame.show()
        self.data_changed.emit()
        self._refresh_orders()
        self._refresh_sales()
        self._reload_lots()
        self._saved_form_state = self._form_state_snapshot()

    def on_save_continue(self):
        self.on_save()
        self._continue_next()

    def _continue_next(self):
        keep_date = self.order_date.date().toString("yyyy-MM-dd")
        self.fill_order("", "", [], order_date=keep_date)
        self.handler_edit.setText(self._settings.get("default_handler") or "")
        self.keeper_edit.setText(self._settings.get("default_keeper") or "")
        self.result_frame.hide()
        self._last_order = None

    # ---------------- 底部标签与右侧面板 ----------------

    def bottom_tabs(self):
        return [
            ("出库单列表", self.orders_table),
            ("销售记录", self.sales_table),
        ]

    def right_panel_widget(self):
        # MainWindow 持有并在切页时销毁旧提示栏，每次切回都新建控件并保存引用。
        panel = RightPanel(self)
        panel.set_title("成品可用批次")
        self._active_right_panel = panel
        self._fill_right_panel(panel)
        return panel

    def _refresh_right_panel(self):
        panel = self._active_right_panel
        if panel is None or sip.isdeleted(panel):
            return
        self._fill_right_panel(panel)

    def _fill_right_panel(self, panel):
        panel.clear()
        rows = [l for l in self._lots if self._lot_shippable(l)]
        panel.add_clickable_list(
            "双击填入当前行", rows,
            lambda lot: "%s · %s · 余 %s 吨" % (
                lot.get("batch_no") or "", lot.get("product_name") or "",
                _fmt_weight(lot.get("qty_remaining"))),
            on_activate=lambda lot: self._fill_lot_into_active_row(lot),
        )

    def _fill_lot_into_active_row(self, lot):
        row = self._active_row
        product_combo = self.detail_table.cellWidget(row, 0)
        combo = self.detail_table.cellWidget(row, 1)
        if product_combo is None or combo is None:
            return
        product_combo.set_product_id(lot.get("product_id"))
        self._fill_lot_combo(row, keep_lot_id=lot.get("id"))
        for i in range(combo.count()):
            data = combo.itemData(i)
            if isinstance(data, dict) and data.get("id") == lot.get("id"):
                combo.blockSignals(True)
                combo.setCurrentIndex(i)
                combo.blockSignals(False)
                break
        self._on_lot_changed(row)

    def _refresh_orders(self):
        try:
            rows = self.api.get("/api/orders")
        except ApiError:
            rows = []
        if not isinstance(rows, list):
            rows = []
        pending_ids = set()
        if (self.api.user or {}).get("role") == "出库员":
            try:
                for req in self.api.get("/api/scrap-requests/mine") or []:
                    if req.get("request_type") == "order" and req.get("status") == "待审批":
                        pending_ids.add(req.get("target_id"))
            except ApiError:
                pass
        out = []
        for r in rows:
            item = dict(r)
            item["voided"] = int(item.get("voided") or 0)
            if item["voided"]:
                item["void_status_text"] = "已作废"
            elif item.get("id") in pending_ids:
                item["void_status_text"] = "报废待审批"
            else:
                item["void_status_text"] = "正常"
            out.append(item)
        self.orders_table.set_rows(out)

    def _refresh_sales(self):
        try:
            rows = self.api.get("/api/sales")
        except ApiError:
            rows = []
        if not isinstance(rows, list):
            rows = []
        self.sales_table.set_rows(rows)

    def _on_orders_action(self, row, key):
        if not row:
            return
        if key == "print_action":
            if int(row.get("voided") or 0):
                dialogs.warn(self, "该出库单已作废，不能打印")
                return
            self._print_order_by_id(row.get("id"), autoprint=True)
            return
        if key == "scrap_apply_action":
            role = (self.api.user or {}).get("role")
            if role != "出库员":
                dialogs.warn(self, "当前角色没有此操作权限")
                return
            if int(row.get("voided") or 0):
                dialogs.warn(self, "该出库单已作废，不能重复操作")
                return
            if (row.get("void_status_text") or "") == "报废待审批":
                dialogs.warn(self, "该出库单已有待审批的报废申请")
                return
            reason = dialogs.prompt_text(
                self, "请输入出库单报废申请原因（必填）：", "申请出库单报废"
            )
            if reason is None:
                return
            reason = reason.strip()
            if not reason:
                dialogs.warn(self, "请填写申请报废原因")
                return
            if not dialogs.confirm(
                self,
                "确认提交出库单 %s 的报废申请？\n管理员批准后按出库单作废流程处理：成品退回原批次库存，销售记录同步作废。"
                % (row.get("order_no") or ""),
                "提交报废申请",
            ):
                return
            try:
                self.api.post("/api/scrap-requests", {
                    "request_type": "order",
                    "target_id": int(row["id"]),
                    "reason": reason,
                })
            except ApiError as exc:
                dialogs.error(self, exc.message, "提交失败")
                return
            self._refresh_orders()
            self._refresh_right_panel()
            self.data_changed.emit()
            self.status_message.emit("出库单 %s 的报废申请已提交" % (row.get("order_no") or ""))
            dialogs.info(self, "出库单报废申请已提交，等待管理员审批。", "提交成功")
            return
        if key != "void_action":
            return
        if (self.api.user or {}).get("role") != "管理员":
            dialogs.warn(self, "仅管理员可以作废出库单")
            return
        if int(row.get("voided") or 0):
            dialogs.warn(self, "该出库单已作废，不能重复操作")
            return
        reason = dialogs.prompt_text(
            self, "请输入出库单作废原因（必填）：", "作废出库单"
        )
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写作废原因")
            return
        if not dialogs.confirm(
            self,
            "确认作废出库单 %s？\n作废后同步作废销售记录，成品退回原批次库存；检验报告将解锁。"
            % (row.get("order_no") or ""),
            "确认作废",
        ):
            return
        try:
            self.api.post("/api/orders/%d/void" % int(row["id"]), {"reason": reason})
        except ApiError as exc:
            dialogs.error(self, exc.message, "作废失败")
            return
        self._reload_lots()
        self._refresh_orders()
        self._refresh_sales()
        self._refresh_right_panel()
        self.data_changed.emit()
        self.status_message.emit("出库单 %s 已作废，成品库存已退回" % (row.get("order_no") or ""))
        dialogs.info(
            self,
            "出库单 %s 已作废，成品库存已退回，销售记录已同步作废。"
            % (row.get("order_no") or ""),
            "作废完成",
        )

    def _open_order(self, row):
        if int((row or {}).get("voided") or 0):
            dialogs.warn(self, "该出库单已作废，仅保留作废记录，不能打开编辑")
            return
        order_id = row.get("id")
        if not order_id:
            return
        try:
            order = self.api.get("/api/orders/%d" % order_id)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._last_order = order
        self.fill_order(
            order.get("sales_region") or "", order.get("customer_name") or "",
            order.get("items") or [],
            contact=order.get("contact") or "", phone=order.get("phone") or "",
            order_date=order.get("order_date") or "",
            handler=order.get("handler") or "", keeper=order.get("keeper") or "",
            remark=order.get("remark") or "",
        )

    # ---------------- 打印与导出 ----------------

    def _print_order_by_id(self, order_id, autoprint=False):
        if not order_id:
            dialogs.warn(self, "该出库单不存在")
            return
        try:
            params = {"autoprint": 1} if autoprint else None
            printing.open_web_print(
                self.api, "/print/%d" % int(order_id), "出库单打印预览", params=params
            )
        except (ApiError, TypeError, ValueError) as exc:
            dialogs.error(self, getattr(exc, "message", str(exc)), "打印失败")
        except Exception as exc:
            dialogs.error(self, "打印失败：%s" % exc, "打印失败")

    def on_print_preview(self):
        order = self._last_order or {}
        order_id = order.get("id")
        if not order_id:
            dialogs.warn(self, "请先保存出库单后再打印预览")
            return
        self._print_order_by_id(order_id)

    def _on_sales_action(self, row, key):
        if key != "print_action" or not row:
            return
        order_id = row.get("order_id")
        if not order_id:
            dialogs.warn(self, "该销售记录没有关联出库单")
            return
        self._print_order_by_id(order_id)

    def export_selected_combined(self, path):
        ids = [r.get("id") for r in self.orders_table.checked_rows() if r.get("id")]
        return self.export_combined_to(ids, path)

    def on_export(self):
        from ..widgets import dialogs as _dlg

        checked = self.orders_table.checked_rows()
        if checked:
            path = _dlg.choose_save_path(
                self, "合并导出_所选.xlsm", "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
            if not path:
                return
            try:
                result = self.export_selected_combined(path)
            except ApiError as exc:
                _dlg.error(self, exc.message)
                return
        elif self._last_order:
            path = _dlg.choose_save_path(
                self, "出库单_%s.xlsm" % self._last_order.get("order_no", ""),
                "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
            if not path:
                return
            try:
                result = self.export_order_to(self._last_order["id"], path)
            except ApiError as exc:
                _dlg.error(self, exc.message)
                return
        else:
            _dlg.warn(self, "请先选择或保存一张出库单")
            return
        _dlg.info(self, "已导出：%s（%d 字节）" % (result["path"], result["size"]))

    def toolbar_buttons(self):
        return [
            ("合并导出所选", self._toolbar_export_selected),
        ]

    def _toolbar_export_selected(self):
        from ..widgets import dialogs as _dlg

        path = _dlg.choose_save_path(
            self, "合并导出_所选.xlsm", "Excel 工作簿 (*.xlsm);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_selected_combined(path)
        except ApiError as exc:
            _dlg.error(self, exc.message)
            return
        _dlg.info(self, "已导出：%s（%d 字节）" % (result["path"], result["size"]))

    def _form_state_snapshot(self):
        rows = []
        for row in range(ROW_COUNT):
            values = self._row_values(row)
            lot = values["lot"]
            rows.append((
                lot.get("id") if lot else None,
                values["bags"], values["price"], values["remark"],
            ))
        return (
            self.order_date.date().toString("yyyy-MM-dd"),
            self.sales_region_edit.text().strip(),
            self.customer_edit.text().strip(),
            self.contact_edit.text().strip(),
            self.phone_edit.text().strip(),
            self.handler_edit.text().strip(),
            self.keeper_edit.text().strip(),
            self.remark_edit.text().strip(),
            tuple(rows),
        )

    def has_unsaved(self):
        has_content = False
        for row in range(ROW_COUNT):
            values = self._row_values(row)
            if values["lot"] and values["bags"] > 0:
                has_content = True
                break
        if not has_content:
            return False
        if self._saved_form_state is not None and self._form_state_snapshot() == self._saved_form_state:
            return False
        return True
