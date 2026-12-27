# -*- coding: utf-8 -*-
"""生产管理页（生产记录录入与成品批次库存）。"""

from PyQt5.QtCore import Qt, QDate
from PyQt5 import sip
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLineEdit, QComboBox, QDateEdit, QLabel, QPushButton, QDoubleSpinBox,
    QCheckBox, QMessageBox,
)

from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.product_combo import ProductCombo
from ..widgets.right_panel import RightPanel
from ..widgets import dialogs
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
        self.batch_no_edit.setPlaceholderText("留空自动生成生产日期-1（同日期依次递增）")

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
        self.input1_edit = QDoubleSpinBox()
        self.input1_edit.setDecimals(2)
        self.input1_edit.setRange(100, 100)
        self.input1_edit.setSingleStep(1)
        self.input1_edit.setSuffix(" %")
        self.input1_edit.setValue(100)
        self.used1_label = QLabel("扣减原粮：0.00 吨")

        # 第二组原粮领用
        self.use_second_check = QCheckBox("启用第二组原粮")
        self.v2_combo = QComboBox()
        self.lot2_combo = QComboBox()
        self.input2_edit = QDoubleSpinBox()
        self.input2_edit.setDecimals(2)
        self.input2_edit.setRange(0, 100)
        self.input2_edit.setSingleStep(1)
        self.input2_edit.setSuffix(" %")
        self.input2_edit.setReadOnly(True)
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
        row1.addWidget(self.input1_edit)
        row1.addWidget(self.used1_label)
        grid.addLayout(row1, 4, 1, 1, 3)

        # 第二组
        grid.addWidget(self.use_second_check, 5, 0)
        row2 = QHBoxLayout()
        row2.addWidget(self.v2_combo)
        row2.addWidget(self.lot2_combo)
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
        self.input1_edit.valueChanged.connect(self._on_ratio1_changed)
        self.input2_edit.valueChanged.connect(lambda: self._recalc_all())
        self.use_second_check.toggled.connect(self._toggle_second)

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
            {"key": "business_status", "title": "状态", "width": 90, "align": "center"},
            {"key": "void_action", "title": "作废", "width": 70, "align": "center",
             "kind": "action", "action_label": "作废"},
            {"key": "scrap_action",
             "title": "报废" if self._is_admin() else "申请处理",
             "width": 90 if not self._is_admin() else 70,
             "align": "center", "kind": "action",
             "action_label": "报废" if self._is_admin() else "申请处理"},
        ]
        self.production_table.set_columns(self.production_columns)
        self.production_table.action_triggered.connect(self._on_production_action)
        if not self._is_admin():
            self.production_table.setColumnHidden(len(self.production_columns) - 2, True)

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
            {"key": "lot_status", "title": "批次状态", "width": 80, "align": "center"},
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
            rows = self.api.get("/api/production") or []
        except ApiError as e:
            rows = []
            self.status_message.emit("生产明细加载失败：%s" % e.message)
        pending_ids = set()
        if (self.api.user or {}).get("role") == "生产员":
            try:
                for req in self.api.get("/api/scrap-requests/mine") or []:
                    if req.get("request_type") == "production" and req.get("status") == "待审批":
                        pending_ids.add(req.get("target_id"))
            except ApiError:
                pass
        self.productions = []
        for r in rows:
            item = dict(r)
            item["business_status"] = item.get("business_status") or "正常"
            if item.get("id") in pending_ids:
                item["business_status"] = "待审批冻结"
            self.productions.append(item)
        self.production_table.set_rows(self.productions)

    def _is_admin(self):
        return (self.api.user or {}).get("role") == "管理员"

    def _on_production_action(self, row, key):
        if not row:
            return
        if key not in ("void_action", "scrap_action"):
            return
        role = (self.api.user or {}).get("role")
        status = (row.get("business_status") or "正常").strip()
        if status != "正常":
            dialogs.warn(self, "该生产记录%s，不能重复操作" % status)
            return
        if key == "scrap_action" and role != "管理员":
            if role != "生产员":
                dialogs.warn(self, "当前角色没有此操作权限")
                return
            choice = dialogs.choose_item(
                self,
                "申请处理",
                "请选择处理方式：",
                ["产品报废", "录入错误"],
                "产品报废",
            )
            if not choice:
                return
            action = "scrap" if choice == "产品报废" else "void"
            reason = dialogs.prompt_text(
                self,
                "请输入%s原因（必填）：" % choice,
                "申请%s" % choice,
            )
            if reason is None:
                return
            reason = reason.strip()
            if not reason:
                dialogs.warn(self, "请填写%s原因" % choice)
                return
            if action == "scrap":
                confirm_text = (
                    "确认提交生产批次 %s 的产品报废申请？\n"
                    "管理员同意后将自动作废该批次全部有效检验报告，并执行生产报废："
                    "成品库存扣除，原粮不退回。\n提交后该批次库存立即冻结，审批前不能出售。"
                    % (row.get("batch_no") or "")
                )
            else:
                confirm_text = (
                    "确认提交生产批次 %s 的录入错误作废申请？\n"
                    "管理员同意后将自动作废该批次全部有效检验报告，并执行生产作废："
                    "退回原粮并冲回成品库存。\n提交后该批次库存立即冻结，审批前不能出售。"
                    % (row.get("batch_no") or "")
                )
            if not dialogs.confirm(self, confirm_text, "提交处理申请"):
                return
            try:
                self.api.post("/api/scrap-requests", {
                    "request_type": "production",
                    "action": action,
                    "target_id": int(row["id"]),
                    "reason": reason,
                })
            except ApiError as exc:
                dialogs.error(self, exc.message, "提交失败")
                return
            self.refresh()
            self.data_changed.emit()
            self.status_message.emit("生产批次 %s 的%s申请已提交，库存已冻结" % (row.get("batch_no") or "", choice))
            dialogs.info(self, "%s申请已提交，库存已冻结，等待管理员审批。" % choice, "提交成功")
            return
        if key == "void_action" and role != "管理员":
            dialogs.warn(self, "仅管理员可以作废生产记录")
            return
        is_void = key == "void_action"
        action_label = "作废" if is_void else "报废"
        reason = dialogs.prompt_text(
            self,
            "请输入生产%s原因（必填）：" % action_label,
            "生产记录%s" % action_label,
        )
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写%s原因" % action_label)
            return
        if is_void:
            tip = (
                "确认作废生产批次 %s？\n"
                "作废会退回已领用原粮，并冲回成品批次库存；该操作仅适用于录入错误。"
                % (row.get("batch_no") or "")
            )
        else:
            tip = (
                "确认报废生产批次 %s？\n"
                "按过期垃圾处理：成品库存直接扣除，原粮不退回，报废后不可回退。"
                % (row.get("batch_no") or "")
            )
        if not dialogs.confirm(self, tip, "确认%s" % action_label):
            return
        url = "/api/production/%d/%s" % (
            int(row["id"]), "void" if is_void else "scrap"
        )
        try:
            self.api.post(url, {"reason": reason})
        except ApiError as exc:
            dialogs.error(self, exc.message, "%s失败" % action_label)
            return
        self.refresh()
        self.data_changed.emit()
        self.status_message.emit("生产批次 %s 已%s" % (row.get("batch_no") or "", action_label))
        dialogs.info(
            self,
            "生产批次 %s 已%s。" % (row.get("batch_no") or "", action_label),
            "%s完成" % action_label,
        )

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
        combo.addItem("自动匹配（先进先出）" if vid is not None else "先选品种（自动匹配）", None)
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

    def _set_ratio2_from_ratio1(self):
        self.input2_edit.blockSignals(True)
        self.input2_edit.setValue(round(100.0 - self.input1_edit.value(), 2))
        self.input2_edit.blockSignals(False)

    def _on_ratio1_changed(self, value):
        if self.use_second_check.isChecked():
            self._set_ratio2_from_ratio1()
        self._recalc_all()

    def _toggle_second(self, checked):
        self.v2_combo.setEnabled(checked)
        self.lot2_combo.setEnabled(checked)
        self.input2_edit.setEnabled(checked)
        self.input1_edit.blockSignals(True)
        self.input2_edit.blockSignals(True)
        if checked:
            self.input1_edit.setRange(0.01, 99.99)
            self.input1_edit.setValue(70)
            self.input1_edit.setEnabled(True)
            self.input2_edit.setValue(30)
            self._active_group = 2
        else:
            self.input1_edit.setRange(100, 100)
            self.input1_edit.setValue(100)
            self.input1_edit.setEnabled(False)
            self.input2_edit.setValue(0)
            self._active_group = 1
        self.input1_edit.blockSignals(False)
        self.input2_edit.blockSignals(False)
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

    # ----------------------------- 表单填充与提交 -----------------------------

    @staticmethod
    def _group_usages(usages):
        """按 usage_group 汇总实际批次分摊行，每组只保留组合信息。"""
        grouped = {}
        for idx, u in enumerate(usages or []):
            g = int(u.get("usage_group") or idx + 1)
            grouped.setdefault(g, []).append(u)
        return [grouped[g] for g in sorted(grouped.keys())]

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

        groups = self._group_usages(usages)
        self.use_second_check.setChecked(len(groups) >= 2)
        self._toggle_second(len(groups) >= 2)

        def fill_group(group, rows):
            v_combo = self.v1_combo if group == 1 else self.v2_combo
            lot_combo = self.lot1_combo if group == 1 else self.lot2_combo
            input_edit = self.input1_edit if group == 1 else self.input2_edit
            usage = rows[0]
            vid = usage.get("raw_variety_id")
            lot_ids = {r.get("raw_lot_id") for r in rows}
            lot_id = usage.get("raw_lot_id") if len(lot_ids) == 1 else None
            ratio = usage.get("ratio_percent")
            if ratio is None:
                finished = self.finished_tons_edit.value()
                group_qty = sum(_to_float(r.get("input_qty", 0)) for r in rows)
                ratio = group_qty / finished * 100.0 if finished > 0 and group_qty > 0 else (100.0 if group == 1 else 0.0)
            for i in range(v_combo.count()):
                if v_combo.itemData(i) == vid:
                    v_combo.setCurrentIndex(i)
                    break
            self._populate_lot_combo(group)
            if lot_id is not None:
                for i in range(lot_combo.count()):
                    item = lot_combo.itemData(i)
                    if item and item.get("id") == lot_id:
                        lot_combo.setCurrentIndex(i)
                        break
            input_edit.blockSignals(True)
            if group == 1:
                if len(groups) >= 2:
                    input_edit.setRange(0.01, 99.99)
                else:
                    input_edit.setRange(100, 100)
                input_edit.setValue(_to_float(ratio))
            else:
                input_edit.setValue(round(100.0 - self.input1_edit.value(), 2))
            input_edit.blockSignals(False)
            self._recalc_all()

        if groups:
            fill_group(1, groups[0])
        if len(groups) >= 2:
            fill_group(2, groups[1])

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
            if vid is None or ratio <= 0:
                if group == 1:
                    return None, "请完整填写第一组原粮领用（品种、投放比例）"
                return None, "已启用第二组原粮领用，请把品种、投放比例填写完整"
            ratios.append(ratio)
            usages.append({
                "raw_variety_id": vid,
                "raw_lot_id": lot.get("id") if isinstance(lot, dict) else None,
                "ratio_percent": ratio,
            })
        if not usages:
            return None, "请至少填写一组原粮领用"
        if second and abs(sum(ratios) - 100.0) > 0.001:
            return None, "两组原粮领用的投放比例合计必须等于 100%"
        return usages, None

    def _build_payload(self):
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
        return payload, product

    def submit(self, auto_inspection_report=False):
        payload, _product = self._build_payload()
        payload["auto_inspection_report"] = bool(auto_inspection_report)
        return self.api.post("/api/production", data=payload) or {"ok": True}

    def _ask_save_dialog(self, payload, product):
        box = QMessageBox(self)
        box.setWindowTitle("保存生产记录")
        box.setIcon(QMessageBox.Question)
        box.setText("确认保存生产记录？")
        lines = [
            "产品：%s" % product.get("name", ""),
            "生产日期：%s" % payload.get("production_date", ""),
            "成品数量：%.3f 吨" % float(payload.get("finished_tons", 0)),
            "执行标准：%s（%s）" % (payload.get("standard", ""), payload.get("quality_grade", "")),
        ]
        for idx, u in enumerate(payload.get("usages", []), start=1):
            v = self._variety_by_id(u.get("raw_variety_id"))
            lot_text = "自动匹配（先进先出）"
            if u.get("raw_lot_id"):
                for l in self.raw_lots:
                    if l.get("id") == u.get("raw_lot_id"):
                        lot_text = "%s %s" % (l.get("batch_date", ""), l.get("batch_no", ""))
                        break
            lines.append("第 %d 组：%s，比例 %.2f%%，批次 %s" % (
                idx, (v or {}).get("name", ""), float(u.get("ratio_percent", 0)), lot_text))
        box.setInformativeText("\n".join(lines))
        checkbox = QCheckBox("同时生成出厂检验报告（自动填合格值并直接签发合格）")
        checked = str(self.settings.get("production_auto_inspection_report", "0")) == "1"
        checkbox.setChecked(checked)
        box.setCheckBox(checkbox)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Ok)
        if box.exec_() != QMessageBox.Ok:
            return None
        return checkbox.isChecked()

    def on_save(self):
        try:
            payload, product = self._build_payload()
        except ApiError as e:
            dialogs.error(self, e.message, "保存失败")
            return None
        checked = self._ask_save_dialog(payload, product)
        if checked is None:
            return None
        payload["auto_inspection_report"] = bool(checked)
        try:
            result = self.api.post("/api/production", data=payload) or {"ok": True}
        except ApiError as e:
            dialogs.error(self, e.message, "保存失败")
            return None
        self.settings["production_auto_inspection_report"] = "1" if checked else "0"
        batch_no = result.get("batch_no", "")
        self._clear_form()
        self.refresh()
        self.data_changed.emit()
        if result.get("auto_inspection_report"):
            report_no = result.get("inspection_report_no", "")
            tip = "已生成成品批次 %s，出厂检验报告 %s 已签发合格。" % (batch_no, report_no)
        else:
            tip = "已生成成品批次 %s，当前状态为待检，请到出厂检验中心填写出厂检验报告。" % batch_no
        self.status_message.emit(tip)
        dialogs.info(self, tip, "保存成功")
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
        for group_rows in self._group_usages(usages):
            first = group_rows[0]
            ratio = first.get("ratio_percent")
            ratio_text = "投放比例 %.2f%%，" % _to_float(ratio) if ratio is not None else ""
            batch_nos = []
            for r in group_rows:
                bn = r.get("raw_batch_no", "")
                if bn and bn not in batch_nos:
                    batch_nos.append(bn)
            allocated = sum(_to_float(r.get("input_qty")) for r in group_rows)
            used = sum(_to_float(r.get("raw_used_tons")) for r in group_rows)
            usage_lines.append("%s %s %s成品分摊 %s 吨，扣减原粮 %.2f 吨" % (
                first.get("raw_variety_name", ""), "、".join(batch_nos), ratio_text,
                _fmt_qty(allocated), used))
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
        record = self._selected_production()
        if record and (record.get("business_status") or "正常") != "正常":
            dialogs.warn(self, "该生产记录%s，不能打印生产记录单" % record.get("business_status"))
            return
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
