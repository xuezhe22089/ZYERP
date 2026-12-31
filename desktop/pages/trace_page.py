# -*- coding: utf-8 -*-
"""批次追溯组件：TraceWidget（嵌入库存查询页面使用）。

接口（契约 5.3）：
- TraceWidget(api, parent=None)
- search(keyword) -> dict
- export_to(path)
- export_dialog()
- has_unsaved() -> False
- self.last_result: 最近一次 /api/trace 响应 dict
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton,
    QTreeWidget, QTreeWidgetItem, QSplitter, QLabel,
)

from ..api_client import ApiError
from ..widgets.data_table import DataTable
from ..widgets.export_actions import ExportActionsMixin
from .. import theme as T


def _num(value, digits=3):
    if value is None or value == "":
        return ""
    try:
        return ("%.*f" % (digits, float(value))).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


class TraceWidget(ExportActionsMixin, QWidget):
    """批次全链路追溯：搜索框 + 链路树 + 明细表。"""

    def __init__(self, api, parent=None):
        super(TraceWidget, self).__init__(parent)
        self.api = api
        self.last_result = {"query": "", "chains": []}
        self._last_keyword = ""
        self._build_ui()

    # ---------------- 界面 ----------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(T.SPACE_CARD_GAP)

        bar = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            "输入检斤单号 / 原粮批次号 / 生产批次号 / 成品批次号 / 报告编号 / 出库单号 / 客户名称 / 销售地区"
        )
        self.query_edit.returnPressed.connect(self._on_search)
        self.search_button = QPushButton("查询")
        self.search_button.clicked.connect(self._on_search)
        self.export_button = QPushButton("导出追溯报告")
        self.export_button.clicked.connect(self.export_dialog)
        bar.addWidget(self.query_edit, 1)
        bar.addWidget(self.search_button)
        bar.addWidget(self.export_button)
        layout.addLayout(bar)

        splitter = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["全链路追溯"])
        self.tree.setColumnCount(1)
        self.tree.setWordWrap(True)
        self.tree.setTextElideMode(Qt.ElideNone)

        self.detail_table = DataTable(self)
        self.detail_table.set_columns([
            {"key": "stage", "title": "环节", "width": 110},
            {"key": "doc_no", "title": "单号 / 批次", "width": 170},
            {"key": "product", "title": "产品 / 品种", "width": 160},
            {"key": "spec", "title": "规格", "width": 90, "align": "center"},
            {"key": "qty", "title": "数量", "width": 100, "align": "right"},
            {"key": "amount", "title": "金额（元）", "width": 110, "align": "right"},
            {"key": "report_no", "title": "检验报告", "width": 140},
            {"key": "remark", "title": "备注", "width": 160},
        ])

        self.empty_label = QLabel("未找到匹配的追溯记录", self)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("typ", "empty")
        self.empty_label.hide()

        splitter.addWidget(self.tree)
        splitter.addWidget(self.detail_table)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

    def resizeEvent(self, event):
        super(TraceWidget, self).resizeEvent(event)
        self._relayout_empty()

    def _relayout_empty(self):
        if self.empty_label.isVisible():
            self.empty_label.setGeometry(0, 0, self.width(), max(40, self.height()))

    # ---------------- 数据 ----------------

    def _on_search(self):
        self.search(self.query_edit.text().strip())

    def search(self, keyword):
        """同步请求 /api/trace?q=，渲染链路树与明细表，返回响应 dict。"""
        keyword = (keyword or "").strip()
        self._last_keyword = keyword
        try:
            result = self.api.get("/api/trace", params={"q": keyword})
        except ApiError as exc:
            self.last_result = {"query": keyword, "chains": []}
            self._render([], exc.message)
            return self.last_result
        if not isinstance(result, dict):
            result = {"query": keyword, "chains": []}
        result.setdefault("chains", [])
        self.last_result = result
        self._render(result.get("chains", []), "")
        return self.last_result

    def refresh(self):
        """F5：按最近关键字重新查询。"""
        self.search(self._last_keyword)

    def has_unsaved(self):
        return False

    # ---------------- 渲染 ----------------

    def _render(self, chains, error_message):
        self.tree.clear()
        self.detail_table.set_rows([])
        if error_message:
            self.empty_label.setText(error_message)
            self.empty_label.show()
            self._relayout_empty()
            return
        if not chains:
            self.empty_label.setText("未找到匹配的追溯记录")
            self.empty_label.show()
            self._relayout_empty()
            return
        self.empty_label.hide()

        flat_rows = []
        for chain in chains:
            root = self._build_chain_root(chain)
            self.tree.addTopLevelItem(root)
            flat_rows.extend(self._chain_flat_rows(chain))
        self.tree.expandAll()
        self.detail_table.set_rows(flat_rows)

    def _build_chain_root(self, chain):
        lot = chain.get("finished_lot") or {}
        title = "成品批次 %s · %s" % (
            lot.get("batch_no") or "", lot.get("product_name") or ""
        )
        root = QTreeWidgetItem([title])

        # 原粮批次与检斤单
        for raw in chain.get("raw_lots") or []:
            raw_text = "%s · %s · 入库 %s 吨" % (
                raw.get("batch_no") or "",
                raw.get("variety_name") or "",
                _num(raw.get("qty_in")),
            )
            raw_item = QTreeWidgetItem([raw_text])
            for ticket in raw.get("tickets") or []:
                ticket_text = "检斤单 %s · 农户 %s · 净重 %s 吨" % (
                    ticket.get("ticket_no") or "",
                    ticket.get("farmer_name") or "",
                    _num(ticket.get("net_weight")),
                )
                raw_item.addChild(QTreeWidgetItem([ticket_text]))
            root.addChild(raw_item)

        # 生产领用
        for prod in chain.get("productions") or []:
            prod_text = "生产序号 %s · 批次 %s · 成品 %s 吨 · 质检员 %s" % (
                prod.get("seq") or "",
                prod.get("batch_no") or "",
                _num(prod.get("finished_tons")),
                prod.get("quality_manager") or "",
            )
            prod_item = QTreeWidgetItem([prod_text])
            for usage in prod.get("usages") or []:
                ratio = usage.get("ratio_percent")
                ratio_text = (" · 比例 %.2f%%" % float(ratio)) if ratio is not None else ""
                usage_text = "领用 %s · %s%s · 成品分摊 %s 吨 · 扣减原粮 %s 吨" % (
                    usage.get("raw_batch_no") or usage.get("raw_variety_name") or "",
                    usage.get("raw_variety_name") or "",
                    ratio_text,
                    _num(usage.get("input_qty")),
                    _num(usage.get("raw_used_tons")),
                )
                prod_item.addChild(QTreeWidgetItem([usage_text]))
            root.addChild(prod_item)

        # 检验报告
        for report in chain.get("reports") or []:
            report_text = "报告 %s · %s · 检验员 %s · 签发 %s" % (
                report.get("report_no") or "",
                report.get("result") or "",
                report.get("inspector") or "",
                report.get("issue_date") or "",
            )
            root.addChild(QTreeWidgetItem([report_text]))

        # 出库单与销售记录
        for order in chain.get("orders") or []:
            order_text = "出库单 %s · %s · %s 吨 · %s 元" % (
                order.get("order_no") or "",
                order.get("customer_name") or "",
                _num(order.get("total_weight")),
                _num(order.get("total_amount"), 2),
            )
            order_item = QTreeWidgetItem([order_text])
            for item in order.get("items") or []:
                item_text = "%s · 批次 %s · %s 袋 · 报告 %s" % (
                    item.get("product_name") or "",
                    item.get("batch_no") or "",
                    _num(item.get("bags")),
                    item.get("report_no") or "",
                )
                order_item.addChild(QTreeWidgetItem([item_text]))
            root.addChild(order_item)

        for sale in chain.get("sales") or []:
            sale_text = "销售记录 %s · %s · %s · %s 袋 · 报告 %s" % (
                sale.get("order_no") or "",
                sale.get("customer_name") or "",
                sale.get("product_name") or "",
                _num(sale.get("bags")),
                sale.get("report_no") or "",
            )
            root.addChild(QTreeWidgetItem([sale_text]))
        return root

    def _chain_flat_rows(self, chain):
        rows = []
        lot = chain.get("finished_lot") or {}
        rows.append({
            "stage": "成品批次",
            "doc_no": lot.get("batch_no") or "",
            "product": lot.get("product_name") or "",
            "spec": _num(lot.get("spec_jin")),
            "qty": _num(lot.get("qty_remaining")),
            "amount": "",
            "report_no": lot.get("latest_report_no") or "",
            "remark": lot.get("inspection_status") or "",
        })
        for raw in chain.get("raw_lots") or []:
            rows.append({
                "stage": "原粮批次",
                "doc_no": raw.get("batch_no") or "",
                "product": raw.get("variety_name") or "",
                "spec": "",
                "qty": _num(raw.get("qty_in")),
                "amount": "",
                "report_no": "",
                "remark": "农户：%s" % "、".join(
                    [t.get("farmer_name") or "" for t in raw.get("tickets") or []]
                ).strip("、"),
            })
        for prod in chain.get("productions") or []:
            rows.append({
                "stage": "生产领用",
                "doc_no": prod.get("batch_no") or "",
                "product": prod.get("product_name") or "",
                "spec": _num(prod.get("spec_kg")),
                "qty": _num(prod.get("finished_tons")),
                "amount": "",
                "report_no": "",
                "remark": "质检员 %s" % (prod.get("quality_manager") or ""),
            })
        for report in chain.get("reports") or []:
            rows.append({
                "stage": "检验报告",
                "doc_no": report.get("report_no") or "",
                "product": lot.get("product_name") or "",
                "spec": "",
                "qty": "",
                "amount": "",
                "report_no": report.get("report_no") or "",
                "remark": "%s · %s" % (report.get("result") or "", report.get("inspector") or ""),
            })
        for order in chain.get("orders") or []:
            for item in order.get("items") or []:
                rows.append({
                    "stage": "出库单",
                    "doc_no": order.get("order_no") or "",
                    "product": item.get("product_name") or "",
                    "spec": _num(item.get("spec_jin")),
                    "qty": _num(item.get("bags")),
                    "amount": _num(item.get("amount"), 2),
                    "report_no": item.get("report_no") or "",
                    "remark": order.get("customer_name") or "",
                })
        for sale in chain.get("sales") or []:
            rows.append({
                "stage": "销售记录",
                "doc_no": sale.get("order_no") or "",
                "product": sale.get("product_name") or "",
                "spec": _num(sale.get("spec_jin")),
                "qty": _num(sale.get("bags")),
                "amount": "",
                "report_no": sale.get("report_no") or "",
                "remark": sale.get("customer_name") or "",
            })
        return rows

    # ---------------- 导出 ----------------

    def export_to(self, path):
        """导出追溯报告到指定路径，返回 {"path", "size"}。"""
        return self.export_trace_to(self._last_keyword, path)

    def export_dialog(self):
        """弹保存框后导出。"""
        from ..widgets import dialogs

        path = dialogs.choose_save_path(
            self, "批次追溯报告.xlsm",
            "Excel 工作簿 (*.xlsm);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            result = self.export_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "追溯报告已导出：%s（%d 字节）" % (result["path"], result["size"]))
