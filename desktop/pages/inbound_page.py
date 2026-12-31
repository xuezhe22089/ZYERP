# -*- coding: utf-8 -*-
"""原粮入库页（检斤单录入）。"""

import random
import time

from PyQt5.QtCore import Qt, QDate, QEvent, QTimer
from PyQt5 import sip
from PyQt5.QtGui import QDoubleValidator, QColor, QImage
from PyQt5.QtWidgets import (
    QWidget, QApplication, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout, QGroupBox,
    QFrame, QLabel, QLineEdit, QComboBox, QDateEdit, QPushButton,
    QDoubleSpinBox, QCheckBox, QScrollArea, QSizePolicy, QLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
)

from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.form_container import FormContainer
from ..widgets.right_panel import RightPanel
from ..widgets.export_actions import ExportActionsMixin
from ..widgets import dialogs
from .. import printing
from .. import theme
from .. import split_calc
from ..api_client import ApiError
from ..formatting import fmt_qty2 as _fmt_qty, fmt_two as _fmt_money, to_float as _to_float


def _parse_num(text):
    """解析可编辑框内容；空串或非数字返回 None（不抛错）。"""
    if text is None:
        return None
    text = str(text).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _trim_number(value, decimals):
    """按指定小数位四舍五入后去掉多余尾零。"""
    s = "%.*f" % (decimals, value)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


class InboundPage(ExportActionsMixin, BasePage):
    module_key = "inbound"

    def __init__(self, api, main_window):
        super(InboundPage, self).__init__(api, main_window)
        self.settings = {}
        self.varieties = []
        self.raw_lots = []
        self.tickets = []
        self._active_right_panel = None
        # 拆车清单状态
        self._split_cars = []
        self._split_group = None
        self._split_active_index = None
        self._split_filled = []
        self._split_saved = []
        self._split_qty = 0.0
        self._split_ton_price = 0.0
        self._build_ui()
        self.refresh()

    # ----------------------------- 界面搭建 -----------------------------

    def _build_ui(self):
        # 页面外层使用滚动区域：窗口高度较小时保持表单完整高度，
        # 由滚动条纵向滚动，避免 QGridLayout 被压缩后标签与输入框重叠。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self._scroll)

        content = QWidget()
        self._scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.setSizeConstraint(QLayout.SetMinimumSize)

        form_box = QGroupBox("检斤单录入")
        self.form_box = form_box
        self.form_container = FormContainer(form_box)
        root.addWidget(self.form_container)
        form_layout = QVBoxLayout(form_box)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(6)
        self._form_layout = form_layout

        fields_widget = QWidget()
        self._fields_widget = fields_widget
        grid = QGridLayout(fields_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(6)
        grid.setSizeConstraint(QGridLayout.SetMinimumSize)
        self._form_grid = grid
        form_layout.addWidget(fields_widget)

        self.inbound_date = QDateEdit()
        self.inbound_date.setCalendarPopup(True)
        self.inbound_date.setDisplayFormat("yyyy-MM-dd")
        self.inbound_date.setMaximumDate(QDate.currentDate())
        self.inbound_date.setDate(QDate.currentDate())

        self.variety_combo = QComboBox()
        self.variety_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.variety_combo.setMinimumContentsLength(4)
        self.variety_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.farmer_edit = QLineEdit()
        self.idcard_edit = QLineEdit()
        self.phone_edit = QLineEdit()
        self.address_edit = QLineEdit()

        self.gross_edit = QDoubleSpinBox()
        self.gross_edit.setDecimals(3)
        self.gross_edit.setRange(0, 99999)
        self.gross_edit.setSingleStep(0.1)
        self.gross_edit.setMinimumWidth(96)
        self.gross_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self.tare_edit = QDoubleSpinBox()
        self.tare_edit.setDecimals(3)
        self.tare_edit.setRange(0, 99999)
        self.tare_edit.setSingleStep(0.01)
        self.tare_edit.setMinimumWidth(96)
        self.tare_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self.price_edit = QDoubleSpinBox()
        self.price_edit.setDecimals(4)
        self.price_edit.setRange(0, 999999)
        self.price_edit.setSingleStep(10)
        self.price_edit.setMinimumWidth(96)
        self.price_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self.jin_price_edit = QDoubleSpinBox()
        self.jin_price_edit.setDecimals(4)
        self.jin_price_edit.setRange(0, 999999)
        self.jin_price_edit.setSingleStep(0.01)
        self.jin_price_edit.setMinimumWidth(96)
        self.jin_price_edit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        self.net_label = QLabel("0.00")
        self.net_label.setAlignment(Qt.AlignCenter)
        self.amount_label = QLabel("0.00")
        self.amount_label.setAlignment(Qt.AlignCenter)
        self.lot_hint_label = QLabel("")
        self.lot_hint_label.setProperty("typ", "caption")
        self.lot_hint_label.setWordWrap(True)
        self.lot_hint_label.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.manager_edit = QLineEdit()
        self.handler_edit = QLineEdit()
        self.buyer_edit = QLineEdit()
        self.remark_edit = QLineEdit()

        for widget, width in (
            (self.inbound_date, theme.WIDTH_FIELD_DATE),
            (self.variety_combo, 240),
            (self.farmer_edit, 220),
            (self.idcard_edit, 240),
            (self.phone_edit, 180),
            (self.address_edit, 320),
            (self.gross_edit, theme.WIDTH_FIELD_NUMBER),
            (self.tare_edit, theme.WIDTH_FIELD_NUMBER),
            (self.net_label, theme.WIDTH_FIELD_NUMBER),
            (self.price_edit, 160),
            (self.jin_price_edit, 160),
            (self.amount_label, theme.WIDTH_FIELD_NUMBER),
            (self.manager_edit, theme.WIDTH_FIELD_SHORT),
            (self.handler_edit, theme.WIDTH_FIELD_SHORT),
            (self.buyer_edit, theme.WIDTH_FIELD_SHORT),
            (self.remark_edit, 420),
        ):
            widget.setMaximumWidth(width)

        self._field_defs = []
        field_rows = [
            ("入库日期", self.inbound_date), ("原粮品种", self.variety_combo), ("农户姓名", self.farmer_edit),
            ("身份证号", self.idcard_edit), ("联系电话", self.phone_edit), ("地址", self.address_edit),
            ("毛重（吨）", self.gross_edit), ("皮重（吨）", self.tare_edit), ("净重（吨）", self.net_label),
            ("单价（元/吨）", self.price_edit), ("斤价（元/斤）", self.jin_price_edit), ("金额（元）", self.amount_label),
            ("负责人", self.manager_edit), ("经手人", self.handler_edit), ("采购员", self.buyer_edit),
            ("备注", self.remark_edit),
        ]
        for label_text, widget in field_rows:
            label = QLabel(label_text)
            label.setAlignment(Qt.AlignVCenter)
            self._field_defs.append((label, widget))

        btn_widget = QWidget()
        self._btn_widget = btn_widget
        btn_row = QHBoxLayout(btn_widget)
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(theme.SPACE_SM)
        self.save_button = QPushButton("保存检斤单")
        self.save_button.setProperty("btnRole", "primary")
        self.save_button.clicked.connect(self.on_save)
        self.save_continue_button = QPushButton("保存并继续")
        self.save_continue_button.clicked.connect(self.on_save_continue)
        self.clear_button = QPushButton("清空")
        self.clear_button.clicked.connect(self._clear_form)
        self.random_tare_button = QPushButton("随机皮重")
        self.random_tare_button.clicked.connect(self._randomize_tare)
        self.random_tare_button.setToolTip("按检斤计算器里填好的皮重范围随机生成一个皮重，不需要填写总价款和单价")
        btn_row.addWidget(self.save_button)
        btn_row.addWidget(self.save_continue_button)
        btn_row.addWidget(self.clear_button)
        btn_row.addWidget(self.random_tare_button)
        btn_row.addStretch(1)

        form_layout.addWidget(self.lot_hint_label)

        # 信号联动
        self.variety_combo.currentIndexChanged.connect(self._on_variety_changed)
        self.gross_edit.valueChanged.connect(self._recalc)
        self.tare_edit.valueChanged.connect(self._recalc)
        self.price_edit.valueChanged.connect(self._recalc_price)
        self.jin_price_edit.valueChanged.connect(self._recalc_jin_price)
        self.inbound_date.dateChanged.connect(self._refresh_lot_hint)
        self.inbound_date.dateChanged.connect(self._refresh_split_list)

        self._form_columns = 0
        self._build_calc_group()
        self._apply_form_columns(3)
        self._build_bottom_tabs()

    def _apply_form_columns(self, columns):
        """按可用宽度在 3 列（6 格）与 2 列（4 格）表单之间切换，避免横向裁切。"""
        if self._form_columns == columns and self._form_grid.count():
            return
        grid = self._form_grid
        while grid.count():
            grid.takeAt(0)
        for col in range(6):
            grid.setColumnStretch(col, 0)

        if columns == 3:
            # 每行 3 组「标签 + 输入框」；第 5 行放备注与按钮
            for idx, (label, widget) in enumerate(self._field_defs):
                if idx < 15:
                    row, pos = divmod(idx, 3)
                    col = pos * 2
                    grid.addWidget(label, row, col)
                    grid.addWidget(widget, row, col + 1)
                else:
                    grid.addWidget(label, 5, 0)
                    grid.addWidget(widget, 5, 1, 1, 2)
            grid.addWidget(self._btn_widget, 5, 3, 1, 3)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)
            grid.setColumnStretch(5, 1)
        else:
            # 每行 2 组「标签 + 输入框」，输入框更宽，页面由纵向滚动承载
            for idx, (label, widget) in enumerate(self._field_defs):
                row, pos = divmod(idx, 2)
                col = pos * 2
                grid.addWidget(label, row, col)
                grid.addWidget(widget, row, col + 1)
            grid.addWidget(self._btn_widget, 8, 0, 1, 4)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)

        self._form_columns = columns
        self._form_grid.invalidate()
        self._fields_widget.updateGeometry()
        self._form_layout.invalidate()
        self.form_box.updateGeometry()
        content = self._scroll.widget()
        if content is not None:
            content.layout().invalidate()
            content.layout().activate()
            content.updateGeometry()
        self._fit_scroll_width()
        QTimer.singleShot(0, self._fit_scroll_width)

    def _fit_scroll_width(self):
        """列数切换后同步滚动内容宽度，避免残留旧宽度导致横向裁切。"""
        if not hasattr(self, "_scroll") or sip.isdeleted(self._scroll):
            return
        content = self._scroll.widget()
        if content is None or sip.isdeleted(content):
            return
        layout = content.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()
        target = max(self._scroll.viewport().width(), content.minimumSizeHint().width())
        if content.width() != target:
            content.resize(target, content.height())

    def _sync_form_columns(self):
        if not hasattr(self, "_form_grid"):
            return
        available = max(0, self.width() - theme.SPACE_PAGE_X * 2)
        target = 3 if available >= 800 else 2
        if target != self._form_columns:
            self._apply_form_columns(target)
        else:
            QTimer.singleShot(0, self._fit_scroll_width)

    def resizeEvent(self, event):
        super(InboundPage, self).resizeEvent(event)
        self._sync_form_columns()

    def showEvent(self, event):
        super(InboundPage, self).showEvent(event)
        self._sync_form_columns()

    def _build_calc_group(self):
        """检斤单计算器：并入检斤单卡片底部，两行结构，避免挤占纵向空间。"""
        self.calc_group = QWidget()
        self.calc_group.setObjectName("CalcSection")
        self._form_layout.addWidget(self.calc_group)

        calc_layout = QVBoxLayout(self.calc_group)
        calc_layout.setContentsMargins(0, theme.SPACE_SM, 0, 0)
        calc_layout.setSpacing(theme.SPACE_SM)

        sep = QFrame()
        sep.setProperty("separator", "true")
        sep.setFixedHeight(1)
        calc_layout.addWidget(sep)

        calc_title = QLabel("检斤单计算器")
        calc_title.setProperty("typ", "groupTitle")
        calc_layout.addWidget(calc_title)

        calc_grid = QGridLayout()
        calc_grid.setContentsMargins(0, 0, 0, 0)
        calc_grid.setHorizontalSpacing(theme.SPACE_MD)
        calc_grid.setVerticalSpacing(theme.SPACE_XS)

        self.calc_total_edit = QLineEdit()
        self.calc_jin_price_edit = QLineEdit()
        self.calc_ton_price_edit = QLineEdit()
        self.calc_qty_edit = QLineEdit()
        for edit in (self.calc_total_edit, self.calc_jin_price_edit,
                     self.calc_ton_price_edit, self.calc_qty_edit):
            edit.setMaximumWidth(220)

        validator = QDoubleValidator(0.0, 99999999.0, 4, self)
        self.calc_total_edit.setValidator(validator)
        self.calc_jin_price_edit.setValidator(validator)

        self.calc_ton_price_edit.setReadOnly(True)
        self.calc_ton_price_edit.setProperty("readOnly", "true")
        self._calc_qty_manual = False

        calc_defs = [
            ("总价款（元）", self.calc_total_edit),
            ("单价（元/斤）", self.calc_jin_price_edit),
            ("元/每吨", self.calc_ton_price_edit),
            ("数量（吨）", self.calc_qty_edit),
        ]
        for col, (label_text, edit) in enumerate(calc_defs):
            label = QLabel(label_text)
            label.setProperty("typ", "caption")
            calc_grid.addWidget(label, 0, col)
            calc_grid.addWidget(edit, 1, col)
            calc_grid.setColumnStretch(col, 1)
        calc_layout.addLayout(calc_grid)

        self._build_split_section(calc_layout)

        self.calc_total_edit.textChanged.connect(self._calc_update)
        self.calc_jin_price_edit.textChanged.connect(self._calc_update)
        self.calc_qty_edit.textEdited.connect(self._on_calc_qty_edited)

    # ----------------------------- 拆车清单 -----------------------------

    def _build_split_section(self, layout):
        self.split_section = QWidget()
        self.split_section.setObjectName("SplitSection")
        sp_layout = QVBoxLayout(self.split_section)
        sp_layout.setContentsMargins(0, theme.SPACE_SM, 0, 0)
        sp_layout.setSpacing(theme.SPACE_SM)

        self.split_hint = QLabel("在下方填写皮重范围后，可点“随机皮重”为普通检斤单生成皮重；填写总价款和单价后自动生成车辆清单，超过 40 吨拆车，40 吨以内显示 1 车并可直接点“填入数据”。总价款和总数量按实际填写值固定，最后一车用剩余金额反算单价；皮重只用于计算毛重，不计入金额。")
        self.split_hint.setProperty("typ", "caption")
        self.split_hint.setWordWrap(True)
        self._split_hint_default = self.split_hint.text()
        self._split_hint_single = "总净重不超过 40 吨，不拆车，显示 1 车；可点击“填入数据”把皮重、毛重、单价带入检斤单。也可以直接点表单下方的“随机皮重”。"
        self._split_hint_multi = "数量超过 40 吨，已按单车 40 吨上限拆分。总价款和总数量按实际填写值固定，前几车按标准吨价算金额，最后一车用剩余金额反算单价，保证总金额和总重量都不变。皮重只用于计算毛重，不计入金额。"
        sp_layout.addWidget(self.split_hint)

        range_row = QHBoxLayout()
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.setSpacing(theme.SPACE_SM)
        self.split_tare_min_edit = QLineEdit()
        self.split_tare_min_edit.setPlaceholderText("最小皮重（吨）")
        self.split_tare_min_edit.setMaximumWidth(120)
        self.split_tare_max_edit = QLineEdit()
        self.split_tare_max_edit.setPlaceholderText("最大皮重（吨）")
        self.split_tare_max_edit.setMaximumWidth(120)
        self.split_reroll_button = QPushButton("重新随机")
        self.split_reroll_button.setProperty("btnRole", "ghost")
        range_row.addWidget(QLabel("皮重范围"))
        range_row.addWidget(self.split_tare_min_edit)
        range_row.addWidget(self.split_tare_max_edit)
        range_row.addWidget(self.split_reroll_button)
        range_row.addStretch(1)
        sp_layout.addLayout(range_row)

        self.split_table = QTableWidget(0, 6)
        self.split_table.setHorizontalHeaderLabels(["车号", "皮重（吨）", "净重（吨）", "单价（元/吨）", "金额（元）", "操作"])
        self.split_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.split_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.split_table.setFocusPolicy(Qt.NoFocus)
        self.split_table.setAlternatingRowColors(False)
        self.split_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.split_table.verticalHeader().setDefaultSectionSize(34)
        self.split_table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.split_table.horizontalHeader().setFixedHeight(34)
        hdr = self.split_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.Stretch)
        hdr.setSectionResizeMode(5, QHeaderView.Stretch)
        # 鼠标在拆车表格上滚轮时，滚动整个检斤单页面，避免小表格吞掉滚轮
        self.split_table.installEventFilter(self)
        self.split_table.viewport().installEventFilter(self)
        self.split_table.setMinimumHeight(34 + 2 * 34 + 6)
        sp_layout.addWidget(self.split_table)

        self.split_totals_label = QLabel("")
        self.split_totals_label.setProperty("typ", "bodyStrong")
        self.split_totals_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        sp_layout.addWidget(self.split_totals_label)

        self.split_tare_min_edit.textChanged.connect(self._refresh_split_list)
        self.split_tare_max_edit.textChanged.connect(self._refresh_split_list)
        self.split_reroll_button.clicked.connect(self._reroll_split)

        layout.addWidget(self.split_section)
        self.split_section.setVisible(True)

    def _make_split_group(self):
        date_compact = self.inbound_date.date().toString("yyyyMMdd")
        return "SPLIT-%s-%04d" % (date_compact, int(time.time() * 1000) % 10000)

    def _fetch_used_tares(self, date_str):
        try:
            data = self.api.get(
                "/api/raw/inbound/used-tares",
                params={"date": date_str},
            ) or {}
            tares = [round(float(x), 3) for x in (data.get("tares") or [])]
        except ApiError:
            tares = []
        return tares

    def _randomize_tare(self):
        """按检斤计算器里的皮重范围给普通检斤单随机一个皮重。"""
        min_raw = self.split_tare_min_edit.text().strip()
        max_raw = self.split_tare_max_edit.text().strip()
        tare_min = _parse_num(min_raw)
        tare_max = _parse_num(max_raw)
        if tare_min is None or tare_max is None:
            self.status_message.emit("请先在检斤计算器填写最小皮重和最大皮重")
            return
        rng = split_calc.normalize_tare_range(tare_min, tare_max)
        if rng is None or rng[1] <= 0:
            self.status_message.emit("最大皮重必须大于 0")
            return
        used = self._fetch_used_tares(self.inbound_date.date().toString("yyyy-MM-dd"))
        tare = split_calc.gen_split_tares(1, rng[0], rng[1], used_tares=used)[0]
        self.tare_edit.setValue(float(tare))

    def _reroll_split(self):
        if any(getattr(self, "_split_saved", [])):
            return
        self._split_group = None
        self._refresh_split_list()

    def _set_split_inputs_locked(self, locked):
        """拆车部分车辆已保存后冻结输入，避免重算复用同一分组产生重复车号。"""
        for widget in (
            self.calc_total_edit, self.calc_jin_price_edit, self.calc_qty_edit,
            self.split_tare_min_edit, self.split_tare_max_edit, self.split_reroll_button,
            self.random_tare_button, self.inbound_date, self.variety_combo,
        ):
            widget.setEnabled(not locked)

    def _reset_split_state(self):
        self._split_cars = []
        self._split_filled = []
        self._split_saved = []
        self._split_active_index = None
        self._split_group = None
        self._set_split_inputs_locked(False)
        if hasattr(self, "split_hint"):
            self.split_hint.setText(self._split_hint_default)
        if hasattr(self, "split_section"):
            self.split_section.setVisible(True)
        if hasattr(self, "split_table"):
            self._render_split_table()

    def _refresh_split_list(self):
        if not hasattr(self, "split_table"):
            return
        if self._split_saved and any(self._split_saved):
            if not all(self._split_saved):
                # 部分车辆已保存：冻结本组，忽略输入变化，直到完成或清空
                return
            # 上一组已全部保存；再次修改输入视为开始新的一组
            self._split_saved = []
            self._split_filled = []
            self._split_group = None
            self._split_active_index = None
            self._set_split_inputs_locked(False)
            self.split_hint.setText(self._split_hint_default)
        qty = _parse_num(self.calc_qty_edit.text())
        ton_price = _parse_num(self.calc_ton_price_edit.text())
        total_amount = _parse_num(self.calc_total_edit.text())
        self.split_section.setVisible(True)
        if (qty is None or qty <= 0
                or total_amount is None or total_amount <= 0
                or ton_price is None or ton_price <= 0):
            self._split_cars = []
            self._split_filled = []
            self._split_saved = []
            self._split_active_index = None
            self._split_group = None
            self.split_hint.setText(self._split_hint_default)
            self._render_split_table()
            return

        tare_min = _parse_num(self.split_tare_min_edit.text())
        tare_max = _parse_num(self.split_tare_max_edit.text())
        used = self._fetch_used_tares(self.inbound_date.date().toString("yyyy-MM-dd"))
        data = split_calc.build_split(
            qty, ton_price or 0.0, tare_min, tare_max, used,
            rng=random.Random(), total_amount=total_amount,
        )
        self._split_qty = round(qty, 3)
        self._split_ton_price = round(ton_price or 0.0, 2)
        if data.get("error"):
            self._split_cars = []
            self._split_filled = []
            self._split_saved = []
            self._split_active_index = None
            self._split_group = None
            self.split_hint.setText("拆车不可用：%s" % data["error"])
            self._render_split_table()
            return
        cars = data.get("cars") or []
        is_multi = len(cars) > 1
        if is_multi:
            if self._split_group is None:
                self._split_group = self._make_split_group()
            self.split_hint.setText(self._split_hint_multi)
        else:
            # 40 吨以内不拆车，不写拆车分组，只保留单车填入数据能力
            self._split_group = None
            self.split_hint.setText(self._split_hint_single)
        self._split_cars = cars
        self._split_filled = [False] * len(cars)
        self._split_saved = [False] * len(cars)
        self._split_active_index = None
        self._render_split_table()

    def _scroll_split_into_view(self):
        if self.split_section.isVisible():
            # 拆车区在表单底部，新出现时直接滚到底部，保证 2 到 4 车都完整露出
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and obj in (self.split_table, self.split_table.viewport()):
            if self.split_table.rowCount() <= 8:
                bar = self._scroll.verticalScrollBar()
                delta = event.angleDelta().y()
                if delta:
                    bar.setValue(bar.value() - delta)
                    return True
        return super(InboundPage, self).eventFilter(obj, event)

    def _render_split_table(self):
        table = self.split_table
        rows = len(self._split_cars)
        table.setRowCount(rows)
        for i, car in enumerate(self._split_cars):
            item_no = QTableWidgetItem(str(car["car_no"]))
            item_tare = QTableWidgetItem("%.2f" % car["tare"])
            item_weight = QTableWidgetItem("%.2f" % car["weight"])
            # 最后一车单价承担补差，保留 4 位小数；前几车显示标准吨价 2 位
            price_text = "%.4f" % car["unit_price"] if i == rows - 1 else "%.2f" % car["unit_price"]
            item_price = QTableWidgetItem(price_text)
            item_amount = QTableWidgetItem("%.2f" % car["amount"])
            for item in (item_no, item_tare, item_weight, item_price, item_amount):
                item.setTextAlignment(Qt.AlignCenter)
            table.setItem(i, 0, item_no)
            table.setItem(i, 1, item_tare)
            table.setItem(i, 2, item_weight)
            table.setItem(i, 3, item_price)
            table.setItem(i, 4, item_amount)
            btn = QPushButton("填入数据")
            btn.setMinimumHeight(26)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, idx=i: self._fill_split_car(idx))
            table.setCellWidget(i, 5, btn)
            self._apply_split_row_state(i)
        # 展开拆车区高度：常见 2 到 4 车全部露出；超过 8 车再在表格内滚动
        visible_rows = max(2, min(rows, 8)) if rows else 2
        table.setFixedHeight(34 + visible_rows * 34 + 6)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if rows > 8 else Qt.ScrollBarAlwaysOff)
        if rows:
            total_weight = sum(float(car["weight"]) for car in self._split_cars)
            total_amount = sum(float(car["amount"]) for car in self._split_cars)
            self.split_totals_label.setText(
                "合计：%d 车    合计车重：%.2f 吨    合计金额：%.2f 元"
                % (rows, total_weight, total_amount)
            )
        else:
            self.split_totals_label.setText("")
        table.updateGeometry()
        self.split_section.updateGeometry()
        content = self._scroll.widget()
        if content is not None and content.layout() is not None:
            content.layout().invalidate()
            content.updateGeometry()

    def _apply_split_row_state(self, index):
        table = self.split_table
        btn = table.cellWidget(index, 5)
        saved = index < len(self._split_saved) and self._split_saved[index]
        filled = index < len(self._split_filled) and self._split_filled[index]
        if saved:
            btn.setText("已保存")
            btn.setEnabled(False)
            bg = QColor("#E2EFDA")
        elif filled:
            btn.setText("重新填入")
            btn.setEnabled(True)
            bg = QColor("#E2EFDA")
        else:
            btn.setText("填入数据")
            btn.setEnabled(True)
            bg = QColor(theme.COLOR_CARD)
        for col in range(5):
            item = table.item(index, col)
            if item is not None:
                # 不用空 QColor()：无效画刷在 Windows 样式下会把整行涂黑
                item.setBackground(bg)
                item.setForeground(QColor(theme.COLOR_TEXT))

    def _fill_split_car(self, index):
        if index < 0 or index >= len(self._split_cars):
            return
        # 同一时刻只保留一个未保存的活动车辆，避免先点的车变成“已填”后无法重填
        for j in range(len(self._split_filled)):
            if j != index and self._split_filled[j] and not self._split_saved[j]:
                self._split_filled[j] = False
                self._apply_split_row_state(j)
        car = self._split_cars[index]
        tare = float(car["tare"])
        weight = float(car["weight"])
        self.tare_edit.setValue(tare)
        self.gross_edit.setValue(split_calc.car_gross(weight, tare))
        # 前几车单价就是标准吨价，最后一车单价是剩余金额除以本车净重
        self.price_edit.setValue(float(car.get("unit_price", self._split_ton_price)))
        self._split_active_index = index
        self._split_filled[index] = True
        self._apply_split_row_state(index)

    def _match_split_saved_index(self, gross, tare):
        net = round(gross - tare, 3)
        for i, car in enumerate(self._split_cars):
            if abs(car["tare"] - round(tare, 3)) < 1e-6 and abs(car["weight"] - net) < 1e-6:
                return i
        return None

    def _clear_split_current_car(self):
        self.gross_edit.setValue(0)
        self.tare_edit.setValue(0)
        self.price_edit.setValue(0)
        self.jin_price_edit.setValue(0)
        self._recalc()

    def _build_bottom_tabs(self):
        # 入库明细表 + 筛选栏
        self.detail_table = DataTable()
        self.detail_columns = [
            {"key": "print_action", "title": "打印", "width": 70, "align": "center",
             "kind": "action", "action_label": "打印"},
            {"key": "screenshot_action", "title": "截图", "width": 70, "align": "center",
             "kind": "action", "action_label": "截图"},
            {"key": "void_action", "title": "作废", "width": 70, "align": "center",
             "kind": "action", "action_label": "作废"},
            {"key": "ticket_no", "title": "检斤单号", "width": 130},
            {"key": "raw_batch_no", "title": "原粮批次", "width": 130},
            {"key": "void_status_text", "title": "状态", "width": 70, "align": "center"},
            {"key": "inbound_date", "title": "入库日期", "width": 100},
            {"key": "variety_name", "title": "品种", "width": 110},
            {"key": "farmer_name", "title": "姓名", "width": 100},
            {"key": "id_card", "title": "身份证号", "width": 140},
            {"key": "phone", "title": "联系电话", "width": 120},
            {"key": "address", "title": "地址", "width": 160},
            {"key": "gross_weight", "title": "毛重（吨）", "width": 90, "align": "right", "kind": "qty"},
            {"key": "tare_weight", "title": "皮重（吨）", "width": 90, "align": "right", "kind": "qty"},
            {"key": "net_weight", "title": "净重（吨）", "width": 90, "align": "right", "kind": "qty"},
            {"key": "unit_price", "title": "单价（元）", "width": 100, "align": "right", "kind": "money"},
            {"key": "amount", "title": "金额（元）", "width": 110, "align": "right", "kind": "money"},
            {"key": "manager", "title": "负责人", "width": 80},
            {"key": "handler", "title": "经手人", "width": 80},
            {"key": "buyer", "title": "采购员", "width": 80},
            {"key": "remark", "title": "备注", "width": 120},
        ]
        self.detail_table.set_columns(self.detail_columns)
        self.detail_table.action_triggered.connect(self._on_detail_action)
        if not self._is_admin():
            self.detail_table.setColumnHidden(2, True)

        filter_box = QWidget()
        self.filter_box = filter_box
        filter_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        filter_box.setMaximumHeight(40)
        filter_row = QHBoxLayout(filter_box)
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)
        self.filter_start = QDateEdit()
        self.filter_start.setCalendarPopup(True)
        self.filter_start.setDisplayFormat("yyyy-MM-dd")
        self.filter_start.setDate(QDate.currentDate().addDays(-30))
        self.filter_start.setFixedWidth(146)
        self.filter_end = QDateEdit()
        self.filter_end.setCalendarPopup(True)
        self.filter_end.setDisplayFormat("yyyy-MM-dd")
        self.filter_end.setDate(QDate.currentDate())
        self.filter_end.setFixedWidth(146)
        self.filter_variety = QComboBox()
        self.filter_variety.setMinimumWidth(120)
        self.filter_variety.setMaximumWidth(200)
        self.filter_farmer = QLineEdit()
        self.filter_farmer.setPlaceholderText("农户姓名")
        self.filter_farmer.setMinimumWidth(110)
        self.filter_farmer.setMaximumWidth(220)
        self.filter_apply = QPushButton("查询")
        self.filter_apply.clicked.connect(self._load_detail)
        self.filter_export = QPushButton("导出入库明细")
        self.filter_export.clicked.connect(self.on_export)
        for widget in (self.filter_start, self.filter_end, self.filter_variety,
                       self.filter_farmer, self.filter_apply, self.filter_export):
            widget.setFixedHeight(32)
        start_label = QLabel("起始")
        end_label = QLabel("截止")
        variety_label = QLabel("品种")
        for label in (start_label, end_label, variety_label):
            label.setProperty("typ", "caption")
            label.setAlignment(Qt.AlignVCenter)
        filter_row.addWidget(start_label)
        filter_row.addWidget(self.filter_start)
        filter_row.addWidget(end_label)
        filter_row.addWidget(self.filter_end)
        filter_row.addWidget(variety_label)
        filter_row.addWidget(self.filter_variety)
        filter_row.addWidget(self.filter_farmer)
        filter_row.addWidget(self.filter_apply)
        filter_row.addWidget(self.filter_export)
        filter_row.addStretch(1)

        self.detail_tab = QWidget()
        self.detail_tab.setMinimumHeight(260)
        detail_layout = QVBoxLayout(self.detail_tab)
        detail_layout.setContentsMargins(8, 6, 8, 8)
        detail_layout.setSpacing(6)
        detail_layout.addWidget(filter_box)
        detail_layout.addWidget(self.detail_table, 1)

        # 原粮批次库存表
        self.lot_table = DataTable()
        self.lot_columns = [
            {"key": "batch_date", "title": "批次日期", "width": 100},
            {"key": "batch_no", "title": "批次号", "width": 130},
            {"key": "variety_name", "title": "品种", "width": 120},
            {"key": "yield_rate", "title": "出米率", "width": 80, "align": "right"},
            {"key": "qty_in", "title": "累计入库", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_used", "title": "已领用", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_scrapped", "title": "已报废", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_remaining", "title": "剩余", "width": 90, "align": "right", "kind": "qty"},
            {"key": "avg_price", "title": "加权均价", "width": 100, "align": "right", "kind": "money"},
            {"key": "scrap_action", "title": "报废", "width": 70, "align": "center",
             "kind": "action", "action_label": "报废"},
        ]
        self.lot_table.set_columns(self.lot_columns)
        self.lot_table.action_triggered.connect(self._on_lot_action)
        if not self._is_admin():
            self.lot_table.setColumnHidden(len(self.lot_columns) - 1, True)
        self.lot_tab = QWidget()
        lot_layout = QVBoxLayout(self.lot_tab)
        lot_layout.setContentsMargins(0, 0, 0, 0)
        lot_layout.addWidget(self.lot_table)

        self.scrap_table = DataTable()
        self.scrap_columns = [
            {"key": "batch_no", "title": "原粮批次", "width": 130},
            {"key": "variety_name", "title": "品种", "width": 110},
            {"key": "qty", "title": "报废数量(吨)", "width": 100, "align": "right", "kind": "qty"},
            {"key": "reason", "title": "报废原因", "width": 180},
            {"key": "status", "title": "状态", "width": 70, "align": "center"},
            {"key": "created_by_name", "title": "操作人", "width": 90},
            {"key": "created_at", "title": "报废时间", "width": 150},
            {"key": "reverted_at", "title": "回退时间", "width": 150},
            {"key": "revert_action", "title": "回退", "width": 70, "align": "center",
             "kind": "action", "action_label": "回退"},
        ]
        self.scrap_table.set_columns(self.scrap_columns)
        self.scrap_table.action_triggered.connect(self._on_scrap_action)
        if not self._is_admin():
            self.scrap_table.setColumnHidden(len(self.scrap_columns) - 1, True)
        self.scrap_tab = QWidget()
        scrap_layout = QVBoxLayout(self.scrap_tab)
        scrap_layout.setContentsMargins(0, 0, 0, 0)
        scrap_layout.addWidget(self.scrap_table)

    # ----------------------------- 数据加载 -----------------------------

    def refresh(self):
        try:
            self._load_settings()
        except ApiError:
            pass
        self._load_varieties()
        self._load_detail()
        self._load_lots()
        self._load_scraps()
        self._refresh_right_panel()

    def _load_settings(self):
        self.settings = self.api.get("/api/settings") or {}
        if not self.handler_edit.text():
            self.handler_edit.setText(self.settings.get("default_handler", ""))
        if not self.buyer_edit.text():
            self.buyer_edit.setText(self.settings.get("default_buyer", ""))

    def _load_varieties(self):
        try:
            self.varieties = self.api.get("/api/raw-varieties") or []
        except ApiError as e:
            self.varieties = []
            self.status_message.emit("品种加载失败：%s" % e.message)
        keep_variety = self.variety_combo.currentData()
        keep_filter = self.filter_variety.currentData()
        self.variety_combo.blockSignals(True)
        self.filter_variety.blockSignals(True)
        self.variety_combo.clear()
        self.filter_variety.clear()
        self.variety_combo.addItem("请选择", None)
        self.filter_variety.addItem("全部品种", None)
        for v in self.varieties:
            self.variety_combo.addItem(v.get("name", ""), v.get("id"))
            self.filter_variety.addItem(v.get("name", ""), v.get("id"))
        for combo, keep in ((self.variety_combo, keep_variety), (self.filter_variety, keep_filter)):
            if keep is not None:
                for idx in range(combo.count()):
                    if combo.itemData(idx) == keep:
                        combo.setCurrentIndex(idx)
                        break
        self.variety_combo.blockSignals(False)
        self.filter_variety.blockSignals(False)
        self._refresh_lot_hint()

    def _load_detail(self):
        params = {}
        start = self.filter_start.date().toString("yyyy-MM-dd")
        end = self.filter_end.date().toString("yyyy-MM-dd")
        params["start_date"] = start
        params["end_date"] = end
        variety_id = self.filter_variety.currentData()
        if variety_id is not None:
            params["variety_id"] = variety_id
        farmer = self.filter_farmer.text().strip()
        if farmer:
            params["farmer"] = farmer
        try:
            self.tickets = self.api.get("/api/raw/inbound", params=params) or []
        except ApiError as e:
            self.tickets = []
            self.status_message.emit("入库明细加载失败：%s" % e.message)
        rows = []
        for r in self.tickets:
            item = dict(r)
            item["raw_batch_no"] = item.get("batch_no") or ""
            item["voided"] = int(item.get("voided") or 0)
            item["void_status_text"] = "已作废" if item["voided"] else "正常"
            rows.append(item)
        self.detail_table.set_rows(rows)

    def _load_lots(self):
        try:
            self.raw_lots = self.api.get("/api/raw/lots") or []
        except ApiError as e:
            self.raw_lots = []
            self.status_message.emit("原粮批次库存加载失败：%s" % e.message)
        self.lot_table.set_rows(self.raw_lots)
        self._refresh_lot_hint()

    def _load_scraps(self):
        try:
            rows = self.api.get("/api/raw/scraps") or []
        except ApiError as e:
            rows = []
            self.status_message.emit("原粮报废记录加载失败：%s" % e.message)
        self.scraps = rows if isinstance(rows, list) else []
        self.scrap_table.set_rows(self.scraps)

    # ----------------------------- 计算与联动 -----------------------------

    def _current_variety(self):
        vid = self.variety_combo.currentData()
        if vid is None:
            return None
        for v in self.varieties:
            if v.get("id") == vid:
                return v
        return None

    def _recalc(self):
        gross = self.gross_edit.value()
        tare = self.tare_edit.value()
        net = round(gross - tare, 3)
        if net < 0:
            net = 0.0
        self.net_label.setText(_fmt_qty(net))
        amount = round(net * self.price_edit.value(), 2)
        self.amount_label.setText(_fmt_money(amount))
        self._refresh_lot_hint()

    def _recalc_price(self):
        price = self.price_edit.value()
        self.jin_price_edit.blockSignals(True)
        self.jin_price_edit.setValue(round(price / 2000.0, 4) if price else 0.0)
        self.jin_price_edit.blockSignals(False)
        self._recalc()

    def _recalc_jin_price(self):
        jin = self.jin_price_edit.value()
        self.price_edit.blockSignals(True)
        self.price_edit.setValue(round(jin * 2000.0, 4) if jin else 0.0)
        self.price_edit.blockSignals(False)
        self._recalc()

    # ----------------------------- 检斤单计算器 -----------------------------

    def _on_calc_qty_edited(self, _text):
        # 手填数量后改总价款/斤价不覆盖；清空数量框则回到自动计算
        self._calc_qty_manual = bool(_text.strip())
        if self._calc_qty_manual:
            self._refresh_split_list()
        else:
            self._calc_update()

    def _calc_update(self):
        total_val = _parse_num(self.calc_total_edit.text())
        jin_val = _parse_num(self.calc_jin_price_edit.text())

        if jin_val is not None:
            self.calc_ton_price_edit.setText(_trim_number(jin_val * 2000.0, 2))
        else:
            self.calc_ton_price_edit.clear()

        ton_val = _parse_num(self.calc_ton_price_edit.text())
        if not self._calc_qty_manual:
            self.calc_qty_edit.blockSignals(True)
            if total_val is not None and ton_val is not None and ton_val != 0:
                self.calc_qty_edit.setText(_trim_number(total_val / ton_val, 3))
            else:
                self.calc_qty_edit.clear()
            self.calc_qty_edit.blockSignals(False)
        self._refresh_split_list()

    def calc_fields_text(self):
        return (
            self.calc_total_edit.text(),
            self.calc_jin_price_edit.text(),
            self.calc_ton_price_edit.text(),
            self.calc_qty_edit.text(),
        )

    def _on_variety_changed(self):
        self._refresh_lot_hint()
        self._refresh_right_panel()

    def _refresh_lot_hint(self):
        variety = self._current_variety()
        if variety is None:
            self.lot_hint_label.setText("")
            return
        date_str = self.inbound_date.date().toString("yyyy-MM-dd")
        lot = None
        for l in self.raw_lots:
            if l.get("variety_id") == variety.get("id") and l.get("batch_date") == date_str:
                lot = l
                break
        if lot is None:
            self.lot_hint_label.setText("将并入 %s %s 新日批次。" % (date_str, variety.get("name", "")))
        else:
            self.lot_hint_label.setText(
                "将并入 %s %s 日批次（%s），当前剩余 %s 吨，加权均价 %s 元/吨。"
                % (
                    date_str,
                    variety.get("name", ""),
                    lot.get("batch_no", ""),
                    _fmt_qty(lot.get("qty_remaining", 0)),
                    _fmt_money(lot.get("avg_price", 0)),
                )
            )

    # ----------------------------- 表单填充与提交 -----------------------------

    def fill_form(self, variety_id, farmer_name, gross, tare, unit_price,
                  id_card="", phone="", address="", manager="", handler="",
                  buyer="", remark="", inbound_date=""):
        if inbound_date:
            self.inbound_date.setDate(QDate.fromString(inbound_date, "yyyy-MM-dd"))
        else:
            self.inbound_date.setDate(QDate.currentDate())
        if variety_id is not None:
            for i in range(self.variety_combo.count()):
                if self.variety_combo.itemData(i) == variety_id:
                    self.variety_combo.setCurrentIndex(i)
                    break
        self.farmer_edit.setText(str(farmer_name or ""))
        self.idcard_edit.setText(str(id_card or ""))
        self.phone_edit.setText(str(phone or ""))
        self.address_edit.setText(str(address or ""))
        self.gross_edit.setValue(_to_float(gross))
        self.tare_edit.setValue(_to_float(tare))
        self.price_edit.setValue(_to_float(unit_price))
        self.manager_edit.setText(str(manager or ""))
        self.handler_edit.setText(str(handler or ""))
        self.buyer_edit.setText(str(buyer or ""))
        self.remark_edit.setText(str(remark or ""))
        self._recalc()

    def _collect_payload(self, confirm_duplicate, confirm_over_40=False):
        variety_id = self.variety_combo.currentData()
        payload = {
            "inbound_date": self.inbound_date.date().toString("yyyy-MM-dd"),
            "variety_id": variety_id,
            "farmer_name": self.farmer_edit.text().strip(),
            "id_card": self.idcard_edit.text().strip(),
            "phone": self.phone_edit.text().strip(),
            "address": self.address_edit.text().strip(),
            "gross_weight": round(self.gross_edit.value(), 3),
            "tare_weight": round(self.tare_edit.value(), 3),
            "unit_price": round(self.price_edit.value(), 4),
            "manager": self.manager_edit.text().strip(),
            "handler": self.handler_edit.text().strip(),
            "buyer": self.buyer_edit.text().strip(),
            "remark": self.remark_edit.text().strip(),
        }
        if confirm_duplicate:
            payload["confirm_duplicate_tare"] = True
        if confirm_over_40:
            payload["confirm_over_40"] = True
        if self._split_group and self._split_active_index is not None:
            idx = self._split_active_index
            if 0 <= idx < len(self._split_cars):
                car = self._split_cars[idx]
                payload["split_group"] = self._split_group
                payload["split_car_no"] = car["car_no"]
                payload["split_car_total"] = len(self._split_cars)
                payload["split_amount"] = round(float(car["amount"]), 2)
        return payload

    def _validate(self, payload):
        if payload["variety_id"] is None:
            return "请选择原粮品种"
        if not payload["farmer_name"]:
            return "请填写农户姓名"
        if payload["gross_weight"] <= 0:
            return "毛重必须大于 0"
        if round(payload["gross_weight"] - payload["tare_weight"], 3) <= 0:
            return "净重必须大于 0，请检查毛重和皮重"
        if payload["inbound_date"] > QDate.currentDate().toString("yyyy-MM-dd"):
            return "入库日期不能为未来日期"
        if payload["unit_price"] <= 0:
            return "入库单价必须大于 0"
        return None

    def submit(self, confirm_duplicate=False, confirm_over_40=False):
        payload = self._collect_payload(confirm_duplicate, confirm_over_40)
        if (self._split_group and self._split_active_index is not None
                and 0 <= self._split_active_index < len(self._split_cars)):
            car = self._split_cars[self._split_active_index]
            current_tare = round(payload["tare_weight"], 3)
            current_net = round(payload["gross_weight"] - payload["tare_weight"], 3)
            if (abs(current_tare - float(car["tare"])) > 0.0005
                    or abs(current_net - float(car["weight"])) > 0.0005
                    or abs(payload["unit_price"] - float(car["unit_price"])) > 0.0005):
                raise ApiError("表单皮重、净重或单价已改动，请重新点击该车“填入数据”", 400)
        error = self._validate(payload)
        if error:
            raise ApiError(error, 400)
        try:
            result = self.api.post("/api/raw/inbound", data=payload)
            return result or {"ok": True}
        except ApiError as e:
            if e.status == 409:
                detail = e.message or ""
                if "皮重" in detail:
                    if not confirm_duplicate:
                        return {"duplicate": True, "detail": detail}
                elif "40 吨" in detail or "超过单车" in detail:
                    if not confirm_over_40:
                        return {"over_40": True, "detail": detail}
            raise

    def on_save(self):
        return self._do_save(continue_next=False)

    def on_save_continue(self):
        return self._do_save(continue_next=True)

    def _do_save(self, continue_next):
        # 皮重重复与超过 40 吨两种确认可能先后触发，确认过的标记要继续带上，
        # 否则第二次提交会再次被另一项拦截而误判为已保存。
        confirm_duplicate = False
        confirm_over_40 = False
        while True:
            try:
                result = self.submit(confirm_duplicate=confirm_duplicate,
                                     confirm_over_40=confirm_over_40)
            except ApiError as e:
                dialogs.error(self, e.message, "保存失败")
                return None
            if not isinstance(result, dict):
                break
            if result.get("duplicate"):
                if confirm_duplicate:
                    dialogs.error(self, result.get("detail", "保存失败"), "保存失败")
                    return None
                if not dialogs.confirm(self, result.get("detail", "同日同品种已有相同皮重记录，确认要重复录入吗？"), "皮重重复确认"):
                    self.status_message.emit("已取消保存")
                    return None
                confirm_duplicate = True
                continue
            if result.get("over_40"):
                if confirm_over_40:
                    dialogs.error(self, result.get("detail", "保存失败"), "保存失败")
                    return None
                if not dialogs.confirm(self, result.get("detail", "净重超过 40 吨，确认按这一车保存吗？"), "超过 40 吨"):
                    self.status_message.emit("已取消保存")
                    return None
                confirm_over_40 = True
                continue
            break

        saved_variety = self.variety_combo.currentData()
        gross = round(self.gross_edit.value(), 3)
        tare = round(self.tare_edit.value(), 3)
        saved_idx = self._match_split_saved_index(gross, tare) if (self._split_group and self._split_cars) else None
        if saved_idx is not None:
            self._split_saved[saved_idx] = True
            self._split_active_index = None
            self._clear_split_current_car()
            self._apply_split_row_state(saved_idx)
            if all(self._split_saved):
                self._set_split_inputs_locked(False)
                self.split_hint.setText("本组拆车已全部保存；修改总价款/数量可开始新拆分，或点击“清空”。")
            else:
                self._set_split_inputs_locked(True)
                self.split_hint.setText("本组已保存部分车辆，总价款、数量、品种、日期与皮重范围已锁定；请完成剩余车辆或点击“清空”重新开始。")
        else:
            self._clear_form(keep_date_variety=True)
        ticket_no = result.get("ticket_no", "")
        self.refresh()
        if saved_variety is not None:
            self._select_variety(saved_variety)
        self.data_changed.emit()
        self.status_message.emit("已入库：%s" % ticket_no)
        return result

    def _select_variety(self, variety_id):
        for i in range(self.variety_combo.count()):
            if self.variety_combo.itemData(i) == variety_id:
                self.variety_combo.setCurrentIndex(i)
                break

    def _clear_form(self, keep_date_variety=False):
        self._reset_split_state()
        if not keep_date_variety:
            self.inbound_date.setDate(QDate.currentDate())
            self.variety_combo.setCurrentIndex(0)
        self.farmer_edit.clear()
        self.idcard_edit.clear()
        self.phone_edit.clear()
        self.address_edit.clear()
        self.gross_edit.setValue(0)
        self.tare_edit.setValue(0)
        self.price_edit.setValue(0)
        self.jin_price_edit.setValue(0)
        self.manager_edit.clear()
        self.remark_edit.clear()
        self.calc_total_edit.clear()
        self.calc_jin_price_edit.clear()
        self.calc_qty_edit.clear()
        self._calc_qty_manual = False
        self._calc_update()
        self._recalc()

    # ----------------------------- 底部标签与右侧提示 -----------------------------

    def bottom_tabs(self):
        return [
            ("入库明细", self.detail_tab),
            ("原粮批次库存", self.lot_tab),
            ("原粮报废记录", self.scrap_tab),
        ]

    def right_panel_widget(self):
        # 右侧提示栏由 MainWindow 持有，切换页面时旧控件会被销毁；
        # 页面每次切换回来都必须新建，不能复用已删除的旧 RightPanel。
        panel = RightPanel()
        panel.set_title("原粮参考")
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
        variety = self._current_variety()
        if variety is None:
            panel.add_text("请先选择原粮品种", bold=True)
        else:
            panel.add_text("当前品种：%s" % variety.get("name", ""), bold=True)
            panel.add_text("出米率：%s" % variety.get("yield_rate", ""))
            today = QDate.currentDate().toString("yyyy-MM-dd")
            today_lots = [l for l in self.raw_lots
                          if l.get("variety_id") == variety.get("id") and l.get("batch_date") == today]
            if today_lots:
                total_rem = round(sum(_to_float(l.get("qty_remaining")) for l in today_lots), 3)
                panel.add_text("今日同品种批次剩余：%s 吨" % _fmt_qty(total_rem))
                for l in today_lots:
                    panel.add_text("  %s 余 %s 吨 均价 %s" % (
                        l.get("batch_no", ""), _fmt_qty(l.get("qty_remaining")),
                        _fmt_money(l.get("avg_price"))))
            else:
                panel.add_text("今日同品种暂无批次")

        panel.add_text("最近 3 张检斤单", bold=True)
        recent = self.tickets[:3]
        if not recent:
            panel.add_text("暂无记录")
        else:
            panel.add_table(
                "", recent,
                [
                    {"key": "ticket_no", "title": "单号", "width": 110},
                    {"key": "variety_name", "title": "品种", "width": 90},
                    {"key": "farmer_name", "title": "农户", "width": 80},
                    {"key": "net_weight", "title": "净重", "width": 80, "align": "right", "kind": "qty"},
                ],
            )

    # ----------------------------- 打印与导出 -----------------------------

    def _selected_ticket(self):
        row = self.detail_table.selected_row()
        if row:
            return row
        if self.tickets:
            return self.tickets[0]
        return None

    def _open_ticket_print(self, ticket):
        ticket = ticket or self._selected_ticket() or {}
        ticket_id = ticket.get("id")
        if not ticket_id:
            dialogs.warn(self, "请先选择已保存的检斤单")
            return
        try:
            printing.open_web_print(
                self.api, "/print/inbound/%d" % int(ticket_id), "检斤单打印预览"
            )
        except ApiError as exc:
            dialogs.error(self, "打印失败：%s" % exc.message, "打印失败")
        except Exception as exc:
            dialogs.error(self, "打印失败：%s" % exc, "打印失败")

    def on_print_preview(self):
        ticket = self._selected_ticket()
        if not ticket:
            dialogs.warn(self, "请先选择已保存的检斤单")
            return
        self._open_ticket_print(ticket)

    def _is_admin(self):
        return (self.api.user or {}).get("role") == "管理员"

    def _on_detail_action(self, row, key):
        if not row:
            return
        if key in ("print_action", "screenshot_action") and int(row.get("voided") or 0):
            dialogs.warn(self, "该检斤单已作废，不能打印或截图")
            return
        if key == "print_action":
            self._open_ticket_print(row)
            return
        if key == "screenshot_action":
            self._copy_ticket_screenshot(row)
            return
        if key == "void_action":
            self._void_ticket(row)

    def _void_ticket(self, row):
        if not self._is_admin():
            dialogs.warn(self, "仅管理员可以作废检斤单")
            return
        if int(row.get("voided") or 0):
            dialogs.warn(self, "该检斤单已作废，不能重复操作")
            return
        is_split = bool((row.get("split_group") or "").strip())
        tip = "请输入作废原因（必填）："
        if is_split:
            tip = "该单属于拆车批次，作废会整组冲回。请输入作废原因（必填）："
        reason = dialogs.prompt_text(self, tip, "作废检斤单")
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写作废原因")
            return
        text = "确认作废检斤单 %s？" % (row.get("ticket_no") or "")
        if is_split:
            text += "\n将同时作废该拆车批次内全部检斤单，并冲回原粮批次库存。"
        else:
            text += "\n作废后将冲回原粮批次库存。"
        if not dialogs.confirm(self, text, "确认作废"):
            return
        try:
            result = self.api.post(
                "/api/raw/inbound/%d/void" % int(row["id"]), {"reason": reason}
            )
        except ApiError as exc:
            dialogs.error(self, exc.message, "作废失败")
            return
        self.refresh()
        self.data_changed.emit()
        count = int((result or {}).get("voided_count") or 1)
        self.status_message.emit("已作废 %d 张检斤单并冲回库存" % count)
        dialogs.info(self, "已作废 %d 张检斤单并冲回原粮库存" % count, "作废完成")

    def _on_lot_action(self, row, key):
        if key != "scrap_action" or not row:
            return
        if not self._is_admin():
            dialogs.warn(self, "仅管理员可以报废原粮")
            return
        remaining = _to_float(row.get("qty_remaining"))
        if remaining <= 0.0005:
            dialogs.warn(self, "该原粮批次没有可报废库存")
            return
        qty_text = dialogs.prompt_text(
            self,
            "批次 %s 可用库存 %.2f 吨。请输入报废数量（吨）：" % (
                row.get("batch_no") or "", remaining),
            "原粮报废",
            default="%.2f" % remaining,
        )
        if qty_text is None:
            return
        try:
            qty = round(float(qty_text), 3)
        except (TypeError, ValueError):
            dialogs.warn(self, "报废数量格式不正确")
            return
        if qty <= 0:
            dialogs.warn(self, "报废数量必须大于 0")
            return
        if qty > remaining + 1e-6:
            dialogs.warn(self, "报废数量不能超过当前可用库存 %.2f 吨" % remaining)
            return
        reason = dialogs.prompt_text(self, "请输入报废原因（必填）：", "原粮报废")
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写报废原因")
            return
        if not dialogs.confirm(
            self,
            "确认将批次 %s 报废 %.2f 吨？\n报废后直接扣减原粮库存。" % (
                row.get("batch_no") or "", qty),
            "确认报废",
        ):
            return
        try:
            self.api.post("/api/raw/scraps", {
                "raw_lot_id": row.get("id"), "qty": qty, "reason": reason,
            })
        except ApiError as exc:
            dialogs.error(self, exc.message, "报废失败")
            return
        self._load_lots()
        self._load_scraps()
        self.data_changed.emit()
        self.status_message.emit("原粮批次 %s 已报废 %.2f 吨" % (row.get("batch_no") or "", qty))

    def _on_scrap_action(self, row, key):
        if key != "revert_action" or not row:
            return
        if not self._is_admin():
            dialogs.warn(self, "仅管理员可以回退原粮报废")
            return
        if (row.get("status") or "") != "有效":
            dialogs.warn(self, "该报废记录已回退，不能重复操作")
            return
        reason = dialogs.prompt_text(self, "请输入回退原因（必填）：", "回退原粮报废")
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写回退原因")
            return
        if not dialogs.confirm(
            self,
            "确认回退批次 %s 的报废 %.2f 吨？\n将按原报废数量加回原粮库存。" % (
                row.get("batch_no") or "", _to_float(row.get("qty"))),
            "确认回退",
        ):
            return
        try:
            self.api.post("/api/raw/scraps/%d/revert" % int(row["id"]), {"reason": reason})
        except ApiError as exc:
            dialogs.error(self, exc.message, "回退失败")
            return
        self._load_lots()
        self._load_scraps()
        self.data_changed.emit()
        self.status_message.emit("已回退报废 %.2f 吨" % _to_float(row.get("qty")))

    def _copy_ticket_screenshot(self, row):
        try:
            ticket = row or self._selected_ticket() or {}
            ticket_id = ticket.get("id")
            if not ticket_id:
                raise RuntimeError("该检斤单不存在")
            png = self.api.request(
                "GET", "/api/raw/inbound/%d/screenshot" % int(ticket_id), raw=True
            )
            image = QImage()
            if not image.loadFromData(png, "PNG"):
                raise RuntimeError("截图数据无效")
            clipboard = QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError("无法访问系统剪贴板")
            clipboard.setImage(image)
            self.status_message.emit("截图已复制到剪贴板")
        except Exception as exc:
            dialogs.error(self, "截图失败：%s" % exc, "截图失败")
            self.status_message.emit("截图失败")

    def on_export(self):
        path = dialogs.choose_save_path(self, "入库明细_%s.xlsm" % QDate.currentDate().toString("yyyyMMdd"))
        if not path:
            return
        try:
            result = self.export_to(path)
        except ApiError as e:
            dialogs.error(self, e.message, "导出失败")
            return
        except Exception as e:
            dialogs.error(self, "导出失败：%s" % e, "导出失败")
            return
        dialogs.info(self, "已导出：%s" % result.get("path", path), "导出完成")

    def export_to(self, path):
        params = {}
        start = self.filter_start.date().toString("yyyy-MM-dd")
        end = self.filter_end.date().toString("yyyy-MM-dd")
        params["start_date"] = start
        params["end_date"] = end
        variety_id = self.filter_variety.currentData()
        if variety_id is not None:
            params["variety_id"] = variety_id
        farmer = self.filter_farmer.text().strip()
        if farmer:
            params["farmer"] = farmer
        return self.export_inbound_to(path, params)

    def toolbar_buttons(self):
        return []
