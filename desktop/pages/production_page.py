# -*- coding: utf-8 -*-
"""生产管理页（生产记录录入与成品批次库存）。"""

from PyQt5.QtCore import Qt, QDate
from PyQt5 import sip
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLineEdit, QComboBox, QDateEdit, QLabel, QPushButton, QDoubleSpinBox,
    QCheckBox,
)

from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.product_combo import ProductCombo
from ..widgets.right_panel import RightPanel
from ..widgets import dialogs
from ..widgets.batch_picker import RawLotPickerDialog
from .. import printing
from .. import theme as T
from ..api_client import ApiError


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _fmt_qty(value):
    return "%.2f" % _to_float(value)


class ProductionPage(BasePage):
    module_key = "production"

    def __init__(self, api, main_window):
        super(ProductionPage, self).__init__(api, main_window)
        self.settings = {}
        self.products = []
        self.standards = []
        self.varieties = []
        self.raw_lots = []
        self.productions = []
        self.finished_lots = []
        self._active_group = 1
        self._active_right_panel = None
        self._build_ui()
        self.refresh()

    # ----------------------------- 界面搭建 -----------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
        root.setSpacing(T.SPACE_CARD_GAP)

        form_box = QGroupBox("生产记录录入")
        root.addWidget(form_box)
        grid = QGridLayout(form_box)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)

        self.production_date = QDateEdit()
        self.production_date.setCalendarPopup(True)
        self.production_date.setDisplayFormat("yyyy-MM-dd")
        self.production_date.setDate(QDate.currentDate())

        self.product_combo = ProductCombo()
        self.product_combo.setMinimumWidth(220)
        self.batch_no_edit = QLineEdit()
        self.batch_no_edit.setPlaceholderText("留空自动用生产日期")

        self.finished_tons_edit = QDoubleSpinBox()
        self.finished_tons_edit.setDecimals(3)
        self.finished_tons_edit.setRange(0, 99999)
        self.finished_tons_edit.setSingleStep(0.1)

        self.standard_combo = QComboBox()
        self.grade_edit = QLineEdit("优质一等")
        self.grade_edit.setReadOnly(True)
        self.grade_edit.setToolTip("质量等级跟随执行标准，在系统管理→执行标准统一维护")
        self.eagle_check = QCheckBox("使用鹰标")
        self.quality_manager_edit = QLineEdit()
        self.remark_edit = QLineEdit()

        # 第一组原粮领用
        self.v1_combo = QComboBox()
        self.lot1_combo = QComboBox()
        self.lot1_pick = QPushButton("选择批次")
        self.input1_edit = QDoubleSpinBox()
        self.input1_edit.setDecimals(2)
        self.input1_edit.setRange(0, 100)
        self.input1_edit.setSingleStep(1)
        self.input1_edit.setSuffix(" %")
        self.input1_edit.setValue(100)
        self.used1_label = QLabel("扣减原粮：0.00 吨")

        # 第二组原粮领用
        self.use_second_check = QCheckBox("启用第二组原粮")
        self.v2_combo = QComboBox()
        self.lot2_combo = QComboBox()
        self.lot2_pick = QPushButton("选择批次")
        self.input2_edit = QDoubleSpinBox()
        self.input2_edit.setDecimals(2)
        self.input2_edit.setRange(0, 100)
        self.input2_edit.setSingleStep(1)
        self.input2_edit.setSuffix(" %")
        self.used2_label = QLabel("扣减原粮：0.00 吨")

        grid.addWidget(QLabel("生产日期"), 0, 0)
        grid.addWidget(self.production_date, 0, 1)
        grid.addWidget(QLabel("产品"), 0, 2)
        grid.addWidget(self.product_combo, 0, 3)

        grid.addWidget(QLabel("生产批次号"), 1, 0)
        grid.addWidget(self.batch_no_edit, 1, 1)
        grid.addWidget(QLabel("成品数量（吨）"), 1, 2)
        grid.addWidget(self.finished_tons_edit, 1, 3)

        grid.addWidget(QLabel("执行标准"), 2, 0)
        grid.addWidget(self.standard_combo, 2, 1)
        grid.addWidget(QLabel("质量等级"), 2, 2)
        grid.addWidget(self.grade_edit, 2, 3)

        grid.addWidget(self.eagle_check, 3, 0)
        grid.addWidget(QLabel("质检员"), 3, 1)
        grid.addWidget(self.quality_manager_edit, 3, 2)

        # 第一组
        grid.addWidget(QLabel("原粮领用 1 投放比例"), 4, 0)
        row1 = QHBoxLayout()
        row1.addWidget(self.v1_combo)
        row1.addWidget(self.lot1_combo)
        row1.addWidget(self.lot1_pick)
        row1.addWidget(self.input1_edit)
        row1.addWidget(self.used1_label)
        grid.addLayout(row1, 4, 1, 1, 3)

        # 第二组
        grid.addWidget(self.use_second_check, 5, 0)
        row2 = QHBoxLayout()
        row2.addWidget(self.v2_combo)
        row2.addWidget(self.lot2_combo)
        row2.addWidget(self.lot2_pick)
        row2.addWidget(self.input2_edit)
        row2.addWidget(self.used2_label)
        grid.addLayout(row2, 5, 1, 1, 3)

        grid.addWidget(QLabel("备注"), 6, 0)
        grid.addWidget(self.remark_edit, 6, 1, 1, 3)

        btn_row = QHBoxLayout()
        self.save_button = QPushButton("保存生产记录")
        self.save_button.clicked.connect(self.on_save)
        self.clear_button = QPushButton("清空")
        self.clear_button.clicked.connect(self._clear_form)
        self.ratio_sum_label = QLabel("投放比例合计：100%")
        btn_row.addWidget(self.save_button)
        btn_row.addWidget(self.clear_button)
        btn_row.addWidget(self.ratio_sum_label)
        btn_row.addStretch(1)
        grid.addLayout(btn_row, 7, 0, 1, 4)

        # 信号
        self.product_combo.product_changed.connect(self._on_product_changed)
        self.standard_combo.currentIndexChanged.connect(self._on_standard_changed)
        self.v1_combo.currentIndexChanged.connect(lambda: self._on_variety_changed(1))
        self.v2_combo.currentIndexChanged.connect(lambda: self._on_variety_changed(2))
        self.lot1_combo.currentIndexChanged.connect(lambda: self._mark_active(1))
        self.lot2_combo.currentIndexChanged.connect(lambda: self._mark_active(2))
        self.finished_tons_edit.valueChanged.connect(lambda: self._recalc_all())
        self.input1_edit.valueChanged.connect(lambda: self._recalc_all())
        self.input2_edit.valueChanged.connect(lambda: self._recalc_all())
        self.use_second_check.toggled.connect(self._toggle_second)
        self.lot1_pick.clicked.connect(lambda: self._pick_lot(1))
        self.lot2_pick.clicked.connect(lambda: self._pick_lot(2))

        self._toggle_second(False)
        self._build_bottom_tabs()

    def _build_bottom_tabs(self):
        self.production_table = DataTable()
        self.production_columns = [
            {"key": "seq", "title": "序号", "width": 60, "align": "center"},
            {"key": "batch_no", "title": "生产批次号", "width": 130},
            {"key": "production_date", "title": "生产日期", "width": 100},
            {"key": "product_name", "title": "产品", "width": 130},
            {"key": "spec_kg", "title": "规格(kg)", "width": 80, "align": "right"},
            {"key": "standard", "title": "执行标准", "width": 130},
            {"key": "eagle_mark", "title": "鹰标", "width": 60, "align": "center", "kind": "bool"},
            {"key": "quality_grade", "title": "等级", "width": 80},
            {"key": "finished_tons", "title": "成品(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "raw_variety1", "title": "原粮品种1", "width": 100},
            {"key": "raw_batch1", "title": "原粮批次1", "width": 120},
            {"key": "raw_used1", "title": "扣减1(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "raw_variety2", "title": "原粮品种2", "width": 100},
            {"key": "raw_batch2", "title": "原粮批次2", "width": 120},
            {"key": "raw_used2", "title": "扣减2(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "quality_manager", "title": "质检员", "width": 80},
            {"key": "remark", "title": "备注", "width": 120},
        ]
        self.production_table.set_columns(self.production_columns)

        self.finished_table = DataTable()
        self.finished_columns = [
            {"key": "production_date", "title": "生产日期", "width": 100},
            {"key": "batch_no", "title": "批次号", "width": 130},
            {"key": "product_name", "title": "产品", "width": 130},
            {"key": "spec_kg", "title": "规格(kg)", "width": 80, "align": "right"},
            {"key": "standard", "title": "执行标准", "width": 130},
            {"key": "eagle_mark", "title": "鹰标", "width": 60, "align": "center", "kind": "bool"},
            {"key": "quality_grade", "title": "等级", "width": 80},
            {"key": "qty_in", "title": "入库(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_remaining", "title": "剩余(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "inspection_status", "title": "检验状态", "width": 80, "align": "center", "kind": "status"},
            {"key": "latest_report_no", "title": "报告编号", "width": 130},
            {"key": "production_seq", "title": "生产序号", "width": 80, "align": "center"},
            {"key": "bags", "title": "约可装袋数", "width": 90, "align": "right"},
        ]
        self.finished_table.set_columns(self.finished_columns)

        self.production_tab = QWidget()
        p_layout = QVBoxLayout(self.production_tab)
        p_layout.setContentsMargins(0, 0, 0, 0)
        p_layout.addWidget(self.production_table)

        self.finished_tab = QWidget()
        f_layout = QVBoxLayout(self.finished_tab)
        f_layout.setContentsMargins(0, 0, 0, 0)
        f_layout.addWidget(self.finished_table)

    # ----------------------------- 数据加载 -----------------------------

    def refresh(self):
        try:
            self.settings = self.api.get("/api/settings") or {}
        except ApiError:
            self.settings = {}
        if not self.quality_manager_edit.text():
            self.quality_manager_edit.setText(self.settings.get("default_quality_manager", ""))
        self._load_standards()
        self._load_products()
        self._load_varieties()
        self._load_raw_lots()
        self._load_productions()
        self._load_finished_lots()
        self._refresh_right_panel()

    def _load_standards(self):
        keep = self.standard_combo.currentData()
        try:
            rows = self.api.get("/api/standards") or []
            self.standards = rows if isinstance(rows, list) else []
        except ApiError as e:
            self.standards = []
            self.status_message.emit("执行标准加载失败：%s" % e.message)
        self.standard_combo.blockSignals(True)
        self.standard_combo.clear()
        for row in self.standards:
            name = row.get("name") if isinstance(row, dict) else str(row)
            if name:
                self.standard_combo.addItem(name, name)
        if keep:
            idx = self.standard_combo.findData(keep)
            if idx >= 0:
                self.standard_combo.setCurrentIndex(idx)
        self.standard_combo.blockSignals(False)
        if self.standard_combo.count() > 0:
            self._on_standard_changed()

    def _load_products(self):
        old_current = self.product_combo.current_product()
        old_id = old_current.get("id") if isinstance(old_current, dict) else None
        old_by_id = {
            p.get("id"): dict(p) for p in (self.products or []) if isinstance(p, dict)
        }
        try:
            rows = self.api.get("/api/products") or []
            self.products = rows if isinstance(rows, list) else []
        except ApiError as e:
            self.products = []
            self.status_message.emit("产品加载失败：%s" % e.message)
        self.product_combo.set_products(self.products)
        current = self.product_combo.current_product()
        if isinstance(current, dict):
            old = old_by_id.get(current.get("id"))
            changed = (
                old is None
                or old_id != current.get("id")
                or any(old.get(k) != current.get(k)
                       for k in ("standard", "quality_grade", "eagle_mark"))
            )
            if changed:
                self._on_product_changed(current)

    def _load_varieties(self):
        try:
            self.varieties = self.api.get("/api/raw-varieties") or []
        except ApiError as e:
            self.varieties = []
            self.status_message.emit("品种加载失败：%s" % e.message)
        for combo in (self.v1_combo, self.v2_combo):
            keep = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("请选择", None)
            for v in self.varieties:
                combo.addItem(v.get("name", ""), v.get("id"))
            if keep is not None:
                for idx in range(combo.count()):
                    if combo.itemData(idx) == keep:
                        combo.setCurrentIndex(idx)
                        break
            combo.blockSignals(False)

    def _load_raw_lots(self):
        try:
            self.raw_lots = self.api.get("/api/raw/lots", params={"only_available": 1}) or []
        except ApiError as e:
            self.raw_lots = []
            self.status_message.emit("原粮批次加载失败：%s" % e.message)
        keep1 = self.lot1_combo.currentData()
        keep2 = self.lot2_combo.currentData()
        self._populate_lot_combo(1, keep1.get("id") if isinstance(keep1, dict) else None)
        self._populate_lot_combo(2, keep2.get("id") if isinstance(keep2, dict) else None)

    def _load_productions(self):
        try:
            self.productions = self.api.get("/api/production") or []
        except ApiError as e:
            self.productions = []
            self.status_message.emit("生产明细加载失败：%s" % e.message)
        self.production_table.set_rows(self.productions)

    def _load_finished_lots(self):
        try:
            self.finished_lots = self.api.get("/api/finished-lots") or []
        except ApiError as e:
            self.finished_lots = []
            self.status_message.emit("成品批次库存加载失败：%s" % e.message)
        rows = []
        for lot in self.finished_lots:
            row = dict(lot)
            spec_jin = _to_float(lot.get("spec_jin")) or _to_float(lot.get("spec_kg")) * 2
            if spec_jin > 0:
                row["bags"] = int(_to_float(lot.get("qty_remaining")) * 2000 / spec_jin + 1e-6)
            else:
                row["bags"] = 0
            rows.append(row)
        self.finished_table.set_rows(rows)

    # ----------------------------- 联动 -----------------------------

    def _variety_by_id(self, vid):
        for v in self.varieties:
            if v.get("id") == vid:
                return v
        return None

    def _populate_lot_combo(self, group, keep_id=None):
        combo = self.lot1_combo if group == 1 else self.lot2_combo
        v_combo = self.v1_combo if group == 1 else self.v2_combo
        vid = v_combo.currentData()
        if keep_id is None:
            current = combo.currentData()
            keep_id = current.get("id") if isinstance(current, dict) else None
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("请选择", None)
        lots = self.raw_lots
        if vid is not None:
            lots = [l for l in lots if l.get("variety_id") == vid]
        for l in lots:
            label = "%s（%s）余 %s 吨" % (
                l.get("batch_date", ""), l.get("batch_no", ""), _fmt_qty(l.get("qty_remaining")))
            combo.addItem(label, l)
            if keep_id is not None and l.get("id") == keep_id:
                combo.setCurrentIndex(combo.count() - 1)
        combo.blockSignals(False)

    def _on_variety_changed(self, group):
        self._populate_lot_combo(group)
        self._recalc_used(group)

    def _toggle_second(self, checked):
        self.v2_combo.setEnabled(checked)
        self.lot2_combo.setEnabled(checked)
        self.lot2_pick.setEnabled(checked)
        self.input2_edit.setEnabled(checked)
        self.input1_edit.setEnabled(True)
        if checked:
            if abs(self.input1_edit.value() - 100.0) < 0.001 and self.input2_edit.value() <= 0.001:
                self.input1_edit.blockSignals(True)
                self.input2_edit.blockSignals(True)
                self.input1_edit.setValue(70)
                self.input2_edit.setValue(30)
                self.input1_edit.blockSignals(False)
                self.input2_edit.blockSignals(False)
            self._active_group = 2
        else:
            self.input1_edit.blockSignals(True)
            self.input2_edit.blockSignals(True)
            self.input1_edit.setValue(100)
            self.input2_edit.setValue(0)
            self.input1_edit.blockSignals(False)
            self.input2_edit.blockSignals(False)
            self._active_group = 1
        self.input1_edit.setEnabled(checked)
        self._recalc_all()

    def _recalc_all(self):
        self._recalc_used(1)
        self._recalc_used(2)
        self._update_ratio_sum()

    def _update_ratio_sum(self):
        if not self.use_second_check.isChecked():
            self.ratio_sum_label.setText("投放比例合计：100%")
            self.ratio_sum_label.setStyleSheet("")
            return
        total = self.input1_edit.value() + self.input2_edit.value()
        if abs(total - 100.0) < 0.001:
            self.ratio_sum_label.setText("投放比例合计：100%")
            self.ratio_sum_label.setStyleSheet("")
        else:
            self.ratio_sum_label.setText("投放比例合计：%.2f%%（需等于 100%%）" % total)
            self.ratio_sum_label.setStyleSheet("color: #C0392B;")

    def _mark_active(self, group):
        self._active_group = group

    def _current_yield_rate(self, group):
        v_combo = self.v1_combo if group == 1 else self.v2_combo
        variety = self._variety_by_id(v_combo.currentData())
        if variety:
            return _to_float(variety.get("yield_rate"))
        return 0.0

    def _recalc_used(self, group):
        input_edit = self.input1_edit if group == 1 else self.input2_edit
        used_label = self.used1_label if group == 1 else self.used2_label
        finished = self.finished_tons_edit.value()
        ratio = 100.0 if (group == 1 and not self.use_second_check.isChecked()) else input_edit.value()
        rate = self._current_yield_rate(group)
        if rate > 0 and finished > 0 and ratio > 0:
            allocated = finished * ratio / 100.0
            used = round(allocated / rate + 1e-9, 2)
            used_label.setText("扣减原粮：%.2f 吨" % used)
        else:
            used_label.setText("扣减原粮：0.00 吨")

    def _grade_for_standard(self, std):
        text = str(std or "").strip()
        for row in self.standards or []:
            if isinstance(row, dict) and row.get("name") == text:
                grade = (row.get("quality_grade") or "").strip()
                if grade:
                    return grade
        norm = text.upper().replace(" ", "")
        if "19266" in norm:
            return "优质一等"
        if "1354" in norm:
            return "一级"
        return ""

    def _on_standard_changed(self, *_args):
        grade = self._grade_for_standard(self.standard_combo.currentData())
        if grade:
            self.grade_edit.setText(grade)
        self._refresh_right_panel()

    def _on_product_changed(self, product):
        if not product:
            return
        std = product.get("standard") or "GB/T1354-2018"
        idx = self.standard_combo.findData(std)
        if idx < 0:
            matched = None
            for name in [self.standard_combo.itemData(i) for i in range(self.standard_combo.count())]:
                if self._grade_for_standard(name) and (
                    ("19266" in std and "19266" in str(name))
                    or ("1354" in std and "1354" in str(name))
                ):
                    matched = name
                    break
            if matched:
                std = matched
                idx = self.standard_combo.findData(std)
            else:
                self.standard_combo.addItem(std, std)
                idx = self.standard_combo.count() - 1
        self.standard_combo.setCurrentIndex(idx)
        grade = self._grade_for_standard(std) or product.get("quality_grade") or "优质一等"
        self.grade_edit.setText(grade)
        self.eagle_check.setChecked(bool(product.get("eagle_mark")))
        self._refresh_right_panel()

    def _pick_lot(self, group):
        lots = self.raw_lots
        v_combo = self.v1_combo if group == 1 else self.v2_combo
        vid = v_combo.currentData()
        dlg = RawLotPickerDialog(self, lots, variety_id=vid)
        if dlg.exec_():
            lot = dlg.selected_lot
            if not lot:
                return
            target_combo = self.v1_combo if group == 1 else self.v2_combo
            for i in range(target_combo.count()):
                if target_combo.itemData(i) == lot.get("variety_id"):
                    target_combo.setCurrentIndex(i)
                    break
            self._populate_lot_combo(group)
            lot_combo = self.lot1_combo if group == 1 else self.lot2_combo
            for i in range(lot_combo.count()):
                item = lot_combo.itemData(i)
                if item and item.get("id") == lot.get("id"):
                    lot_combo.setCurrentIndex(i)
                    break
            self._active_group = group
            self._recalc_used(group)

    # ----------------------------- 表单填充与提交 -----------------------------

    def fill_form(self, product_id, finished_tons, usages, production_date="",
                  batch_no="", quality_manager="", remark=""):
        if production_date:
            self.production_date.setDate(QDate.fromString(production_date, "yyyy-MM-dd"))
        else:
            self.production_date.setDate(QDate.currentDate())
        if product_id is not None:
            self.product_combo.set_product_id(product_id)
        self.finished_tons_edit.setValue(_to_float(finished_tons))
        self.batch_no_edit.setText(str(batch_no or ""))
        self.quality_manager_edit.setText(str(quality_manager or ""))
        self.remark_edit.setText(str(remark or ""))

        usages = usages or []
        self.use_second_check.setChecked(len(usages) >= 2)
        self._toggle_second(len(usages) >= 2)

        def fill_group(group, usage):
            v_combo = self.v1_combo if group == 1 else self.v2_combo
            lot_combo = self.lot1_combo if group == 1 else self.lot2_combo
            input_edit = self.input1_edit if group == 1 else self.input2_edit
            vid = usage.get("raw_variety_id")
            lot_id = usage.get("raw_lot_id")
            ratio = usage.get("ratio_percent")
            if ratio is None:
                finished = self.finished_tons_edit.value()
                legacy_qty = _to_float(usage.get("input_qty", 0))
                ratio = legacy_qty / finished * 100.0 if finished > 0 and legacy_qty > 0 else (100.0 if group == 1 else 0.0)
            for i in range(v_combo.count()):
                if v_combo.itemData(i) == vid:
                    v_combo.setCurrentIndex(i)
                    break
            self._populate_lot_combo(group)
            for i in range(lot_combo.count()):
                item = lot_combo.itemData(i)
                if item and item.get("id") == lot_id:
                    lot_combo.setCurrentIndex(i)
                    break
            input_edit.setValue(_to_float(ratio))
            self._recalc_all()

        if usages:
            fill_group(1, usages[0])
        if len(usages) >= 2:
            fill_group(2, usages[1])

    def _collect_usages(self):
        usages = []
        groups = [(1, self.v1_combo, self.lot1_combo, self.input1_edit)]
        second = self.use_second_check.isChecked()
        if second:
            groups.append((2, self.v2_combo, self.lot2_combo, self.input2_edit))
        ratios = []
        for group, v_combo, lot_combo, input_edit in groups:
            vid = v_combo.currentData()
            lot = lot_combo.currentData()
            ratio = 100.0 if (group == 1 and not second) else round(input_edit.value(), 2)
            if vid is None or not lot or ratio <= 0:
                if group == 1:
                    return None, "请完整填写第一组原粮领用（品种、批次、投放比例）"
                return None, "已启用第二组原粮领用，请把品种、批次、投放比例填写完整"
            ratios.append(ratio)
            usages.append({
                "raw_variety_id": vid,
                "raw_lot_id": lot.get("id"),
                "ratio_percent": ratio,
            })
        if not usages:
            return None, "请至少填写一组原粮领用"
        if second and abs(sum(ratios) - 100.0) > 0.001:
            return None, "两组原粮领用的投放比例合计必须等于 100%"
        return usages, None

    def submit(self):
        product = self.product_combo.current_product()
        if not product:
            raise ApiError("请选择产品", 400)
        finished_tons = round(self.finished_tons_edit.value(), 3)
        if finished_tons <= 0:
            raise ApiError("成品数量必须大于 0", 400)
        usages, err = self._collect_usages()
        if err:
            raise ApiError(err, 400)

        payload = {
            "product_id": product.get("id"),
            "production_date": self.production_date.date().toString("yyyy-MM-dd"),
            "batch_no": self.batch_no_edit.text().strip(),
            "quality_manager": self.quality_manager_edit.text().strip(),
            "eagle_mark": self.eagle_check.isChecked(),
            "standard": self.standard_combo.currentData(),
            "quality_grade": self.grade_edit.text().strip(),
            "finished_tons": finished_tons,
            "remark": self.remark_edit.text().strip(),
            "usages": usages,
        }
        return self.api.post("/api/production", data=payload) or {"ok": True}

    def on_save(self):
        try:
            result = self.submit()
        except ApiError as e:
            dialogs.error(self, e.message, "保存失败")
            return None
        batch_no = result.get("batch_no", "")
        self._clear_form()
        self.refresh()
        self.data_changed.emit()
        self.status_message.emit("已生成成品批次 %s，当前状态为待检，请到检验台账填写出厂检验报告" % batch_no)
        dialogs.info(
            self,
            "已生成成品批次 %s，当前状态为待检，请到检验台账填写出厂检验报告。" % batch_no,
            "保存成功",
        )
        return result

    def _clear_form(self):
        self.batch_no_edit.clear()
        self.finished_tons_edit.setValue(0)
        self.use_second_check.setChecked(False)
        self._toggle_second(False)
        self.remark_edit.clear()

    # ----------------------------- 底部标签与右侧提示 -----------------------------

    def bottom_tabs(self):
        return [("生产明细", self.production_tab), ("成品批次库存", self.finished_tab)]

    def right_panel_widget(self):
        # MainWindow 切换页面时会销毁旧提示栏，切回本页必须新建控件。
        panel = RightPanel()
        panel.set_title("生产参考")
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
        product = self.product_combo.current_product()
        if product:
            panel.add_text("当前产品：%s" % product.get("name", ""), bold=True)
            panel.add_text("规格：%s kg（%s 斤）" % (product.get("spec_kg", ""), product.get("spec_jin", "")))
            panel.add_text("执行标准：%s" % (self.standard_combo.currentData() or product.get("standard", "")))
            panel.add_text("鹰标：%s" % ("是" if self.eagle_check.isChecked() else "否"))
            panel.add_text("等级：%s" % (self.grade_edit.text() or product.get("quality_grade", "")))
        else:
            panel.add_text("请先选择产品", bold=True)

        panel.add_text("原粮可用批次（双击填入当前组）", bold=True)
        available = [l for l in self.raw_lots if _to_float(l.get("qty_remaining")) > 0.0005]
        if not available:
            panel.add_text("暂无可用原粮批次")
        else:
            panel.add_table(
                "可用原粮批次", available,
                [
                    {"key": "batch_date", "title": "日期", "width": 90},
                    {"key": "batch_no", "title": "批次号", "width": 110},
                    {"key": "variety_name", "title": "品种", "width": 90},
                    {"key": "qty_remaining", "title": "剩余", "width": 80, "align": "right", "kind": "qty"},
                ],
                on_activate=self._on_lot_activated,
            )

        panel.add_text("最近生产", bold=True)
        recent = self.productions[:5]
        if not recent:
            panel.add_text("暂无生产记录")
        else:
            panel.add_table(
                "最近生产", recent,
                [
                    {"key": "batch_no", "title": "批次号", "width": 110},
                    {"key": "product_name", "title": "产品", "width": 100},
                    {"key": "finished_tons", "title": "成品(吨)", "width": 80, "align": "right", "kind": "qty"},
                ],
            )

    def _on_lot_activated(self, lot):
        if not lot:
            return
        group = self._active_group if self.use_second_check.isChecked() or self._active_group == 1 else 1
        if not self.use_second_check.isChecked() and self._active_group == 2:
            self.use_second_check.setChecked(True)
        v_combo = self.v1_combo if group == 1 else self.v2_combo
        for i in range(v_combo.count()):
            if v_combo.itemData(i) == lot.get("variety_id"):
                v_combo.setCurrentIndex(i)
                break
        self._populate_lot_combo(group)
        lot_combo = self.lot1_combo if group == 1 else self.lot2_combo
        for i in range(lot_combo.count()):
            item = lot_combo.itemData(i)
            if item and item.get("id") == lot.get("id"):
                lot_combo.setCurrentIndex(i)
                break
        self._recalc_used(group)

    # ----------------------------- 打印与导出 -----------------------------

    def _selected_production(self):
        row = self.production_table.selected_row()
        if row:
            return row
        if self.productions:
            return self.productions[0]
        return None

    def build_print_html(self, record=None):
        record = record or self._selected_production() or {}
        company = self.settings.get("company_name", "五常市志盈米业有限公司")
        usages = record.get("usages") or []
        usage_lines = []
        for u in usages:
            ratio = u.get("ratio_percent")
            ratio_text = "投放比例 %.2f%%，" % _to_float(ratio) if ratio is not None else ""
            usage_lines.append("%s %s %s成品分摊 %s 吨，扣减原粮 %s 吨" % (
                u.get("raw_variety_name", ""), u.get("raw_batch_no", ""), ratio_text,
                _fmt_qty(u.get("input_qty")), "%.2f" % _to_float(u.get("raw_used_tons"))))
        usage_text = "；".join(usage_lines) or "-"
        rows = [
            ("生产批次号", record.get("batch_no", "")),
            ("生产日期", record.get("production_date", "")),
            ("产品", record.get("product_name", "")),
            ("规格(kg)", record.get("spec_kg", "")),
            ("执行标准", record.get("standard", "")),
            ("质量等级", record.get("quality_grade", "")),
            ("鹰标", record.get("eagle_mark", "")),
            ("成品数量（吨）", _fmt_qty(record.get("finished_tons", 0))),
            ("原粮领用", usage_text),
            ("质检员", record.get("quality_manager", "")),
            ("备注", record.get("remark", "")),
        ]
        body = "".join("<tr><td class='k'>%s</td><td class='v'>%s</td></tr>" % (k, v) for k, v in rows)
        return """
<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body{{font-family:"Microsoft YaHei",sans-serif;font-size:13px;color:#222;}}
h1{{text-align:center;font-size:18px;margin:6px 0;}}
.company{{text-align:center;font-size:13px;margin-bottom:12px;}}
table{{width:100%;border-collapse:collapse;}}
td{{border:1px solid #555;padding:6px 10px;}}
.k{{width:30%;background:#F2F2F7;font-weight:bold;}}
</style></head><body>
<div class="company">{company}</div>
<h1>生产记录单</h1>
<table>{body}</table>
</body></html>
""".format(company=company, body=body)

    def on_print_preview(self):
        printing.preview_html(self, self.build_print_html(), "生产记录打印预览")

    def on_export(self):
        path = dialogs.choose_save_path(self, "生产明细_%s.xlsm" % QDate.currentDate().toString("yyyyMMdd"))
        if not path:
            return
        try:
            result = self.export_production_to(path)
        except ApiError as e:
            dialogs.error(self, e.message, "导出失败")
            return
        dialogs.info(self, "已导出：%s" % result.get("path", path), "导出完成")

    def export_production_to(self, path):
        return self.api.download("/api/export/production", save_path=path)

    def toolbar_buttons(self):
        return [("打印预览", self.on_print_preview), ("导出生产明细", self.on_export)]
