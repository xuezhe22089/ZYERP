# -*- coding: utf-8 -*-
"""库存查询页：原粮批次库存、成品批次库存、库存流水、批次追溯。"""

from PyQt5.QtCore import Qt
from PyQt5 import sip
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QCheckBox, QLabel,
)

from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets.right_panel import RightPanel
from .. import theme as T
from ..api_client import ApiError

try:
    from .trace_page import TraceWidget
except ImportError:  # D3 控件未到位时占位，避免本页构造崩溃
    TraceWidget = None


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _fmt_qty(value):
    return "%.2f" % _to_float(value)


class InventoryPage(BasePage):
    module_key = "inventory"

    def __init__(self, api, main_window):
        super(InventoryPage, self).__init__(api, main_window)
        self.raw_lots = []
        self.finished_lots = []
        self.ledger = []
        self._active_right_panel = None
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
        root.setSpacing(T.SPACE_CARD_GAP)

        self.tab_widget = QTabWidget()
        root.addWidget(self.tab_widget)

        # 原粮批次库存
        self.raw_table = DataTable()
        self.raw_columns = [
            {"key": "batch_date", "title": "批次日期", "width": 100},
            {"key": "batch_no", "title": "批次号", "width": 130},
            {"key": "variety_name", "title": "品种", "width": 120},
            {"key": "yield_rate", "title": "出米率", "width": 80, "align": "right"},
            {"key": "qty_in", "title": "累计入库", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_used", "title": "已领用", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_scrapped", "title": "已报废", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_remaining", "title": "剩余", "width": 90, "align": "right", "kind": "qty"},
            {"key": "avg_price", "title": "加权均价", "width": 100, "align": "right", "kind": "money"},
            {"key": "stock_amount", "title": "库存金额", "width": 110, "align": "right", "kind": "money"},
        ]
        self.raw_table.set_columns(self.raw_columns)
        self.raw_tab = QWidget()
        raw_layout = QVBoxLayout(self.raw_tab)
        raw_layout.setContentsMargins(0, 0, 0, 0)
        raw_layout.addWidget(self.raw_table)
        self.tab_widget.addTab(self.raw_tab, "原粮批次库存")

        # 成品批次库存
        finished_header = QHBoxLayout()
        self.show_zero_check = QCheckBox("显示剩余为 0 的批次")
        self.show_zero_check.stateChanged.connect(self._load_finished_lots)
        finished_header.addWidget(self.show_zero_check)
        finished_header.addStretch(1)

        self.finished_table = DataTable()
        self.finished_columns = [
            {"key": "production_date", "title": "生产日期", "width": 100},
            {"key": "batch_no", "title": "批次号", "width": 130},
            {"key": "product_name", "title": "产品", "width": 130},
            {"key": "spec_kg", "title": "规格(kg)", "width": 80, "align": "right"},
            {"key": "standard", "title": "执行标准", "width": 100},
            {"key": "eagle_mark", "title": "鹰标", "width": 60, "align": "center", "kind": "bool"},
            {"key": "quality_grade", "title": "等级", "width": 70},
            {"key": "qty_in", "title": "入库(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "qty_remaining", "title": "剩余(吨)", "width": 90, "align": "right", "kind": "qty"},
            {"key": "inspection_status", "title": "检验状态", "width": 80, "align": "center", "kind": "status"},
            {"key": "lot_status", "title": "批次状态", "width": 80, "align": "center"},
            {"key": "latest_report_no", "title": "报告编号", "width": 130},
            {"key": "production_seq", "title": "生产序号", "width": 80, "align": "center"},
            {"key": "bags", "title": "约可装袋数", "width": 90, "align": "right"},
        ]
        self.finished_table.set_columns(self.finished_columns)
        self.finished_tab = QWidget()
        fin_layout = QVBoxLayout(self.finished_tab)
        fin_layout.setContentsMargins(0, 0, 0, 0)
        fin_layout.addLayout(finished_header)
        fin_layout.addWidget(self.finished_table)
        self.tab_widget.addTab(self.finished_tab, "成品批次库存")

        # 库存流水
        self.ledger_table = DataTable()
        self.ledger_columns = [
            {"key": "ts", "title": "时间", "width": 150},
            {"key": "item_type_label", "title": "类别", "width": 70, "align": "center"},
            {"key": "item_name", "title": "名称", "width": 130},
            {"key": "batch_no", "title": "批次", "width": 120},
            {"key": "change_type", "title": "变更类型", "width": 90},
            {"key": "direction_label", "title": "方向", "width": 60, "align": "center"},
            {"key": "qty", "title": "数量", "width": 90, "align": "right", "kind": "qty"},
            {"key": "source_no", "title": "来源单号", "width": 130},
            {"key": "operator", "title": "操作人", "width": 90},
            {"key": "remark", "title": "备注", "width": 160},
        ]
        self.ledger_table.set_columns(self.ledger_columns)
        self.ledger_tab = QWidget()
        ledger_layout = QVBoxLayout(self.ledger_tab)
        ledger_layout.setContentsMargins(0, 0, 0, 0)
        ledger_layout.addWidget(self.ledger_table)
        self.tab_widget.addTab(self.ledger_tab, "库存流水")

        # 批次追溯（D3 的 TraceWidget）
        if TraceWidget is not None:
            self.trace_widget = TraceWidget(self.api)
        else:
            self.trace_widget = QLabel("批次追溯组件尚未就绪")
        self.tab_widget.addTab(self.trace_widget, "批次追溯")

    # ----------------------------- 数据加载 -----------------------------

    def refresh(self):
        self._load_raw_lots()
        self._load_finished_lots()
        self._load_ledger()
        self._refresh_right_panel()
        refresh = getattr(self.trace_widget, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except ApiError:
                pass

    def _load_raw_lots(self):
        try:
            self.raw_lots = self.api.get("/api/raw/lots") or []
        except ApiError as e:
            self.raw_lots = []
            self.status_message.emit("原粮批次库存加载失败：%s" % e.message)
        rows = []
        for lot in self.raw_lots:
            row = dict(lot)
            remaining = _to_float(lot.get("qty_remaining"))
            row["stock_amount"] = round(remaining * _to_float(lot.get("avg_price")), 2)
            rows.append(row)
        self.raw_table.set_rows(rows)

    def _load_finished_lots(self):
        try:
            self.finished_lots = self.api.get("/api/finished-lots") or []
        except ApiError as e:
            self.finished_lots = []
            self.status_message.emit("成品批次库存加载失败：%s" % e.message)
        show_zero = self.show_zero_check.isChecked()
        rows = []
        for lot in self.finished_lots:
            remaining = _to_float(lot.get("qty_remaining"))
            if not show_zero and remaining <= 0.0005:
                continue
            row = dict(lot)
            spec_jin = _to_float(lot.get("spec_jin")) or _to_float(lot.get("spec_kg")) * 2
            if spec_jin > 0:
                row["bags"] = int(remaining * 2000 / spec_jin + 1e-6)
            else:
                row["bags"] = 0
            rows.append(row)
        self.finished_table.set_rows(rows)

    def _load_ledger(self):
        try:
            self.ledger = self.api.get("/api/stock-ledger", params={"limit": 300}) or []
        except ApiError as e:
            self.ledger = []
            self.status_message.emit("库存流水加载失败：%s" % e.message)
        rows = []
        for item in self.ledger:
            row = dict(item)
            row["item_type_label"] = "原粮" if item.get("item_type") == "raw" else "成品"
            row["direction_label"] = "入库" if item.get("direction") == "in" else "出库"
            rows.append(row)
        self.ledger_table.set_rows(rows)

    # ----------------------------- 对外接口 -----------------------------

    def search_global(self, keyword):
        keyword = (keyword or "").strip()
        if not keyword:
            return
        trace_index = self.tab_widget.indexOf(self.trace_widget)
        if trace_index >= 0:
            self.tab_widget.setCurrentIndex(trace_index)
        search = getattr(self.trace_widget, "search", None)
        if callable(search):
            try:
                search(keyword)
            except ApiError as e:
                self.status_message.emit("追溯查询失败：%s" % e.message)

    def bottom_tabs(self):
        return []

    def right_panel_widget(self):
        # MainWindow 持有并会在切页时销毁旧提示栏，每次切回都新建。
        panel = RightPanel()
        panel.set_title("库存提示")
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
        zero_raw = [l for l in self.raw_lots if _to_float(l.get("qty_remaining")) <= 0.0005]
        zero_fin = [l for l in self.finished_lots if _to_float(l.get("qty_remaining")) <= 0.0005]
        panel.add_text("库存汇总", bold=True)
        panel.add_text("原粮批次：%d 个，成品批次：%d 个" % (len(self.raw_lots), len(self.finished_lots)))
        if zero_raw:
            panel.add_text("已用完原粮批次：%d 个" % len(zero_raw))
        if zero_fin:
            panel.add_text("已用完成品批次：%d 个" % len(zero_fin))
        pending = [l for l in self.finished_lots
                   if _to_float(l.get("qty_remaining")) > 0.0005
                   and (l.get("lot_status") or "正常") == "正常"
                   and l.get("inspection_status") not in ("合格",)]
        if pending:
            panel.add_text("待检/不合格成品批次：%d 个" % len(pending), bold=True)
            for lot in pending[:10]:
                panel.add_text("  %s %s（%s）" % (
                    lot.get("batch_no", ""), lot.get("product_name", ""),
                    lot.get("inspection_status", "待检")))
