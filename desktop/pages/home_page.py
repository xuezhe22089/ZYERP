# -*- coding: utf-8 -*-
"""工作台经营看板。

桌面端与网页端共用 `/api/dashboard` 数据，按统一顺序展示待办提醒、
核心指标、原粮库存、成品库存、最近业务动态和管理申请。
"""

from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QGroupBox, QFrame, QScrollArea,
)

from .. import theme
from ..api_client import ApiError
from ..formatting import fmt_qty2 as _fmt_qty2
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets import dialogs


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default=0):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _fmt_money(value):
    return "{:,.2f}".format(_as_float(value))


class HomePage(BasePage):
    """经营看板页面。"""

    module_key = "dashboard"

    def __init__(self, api, main_window):
        super(HomePage, self).__init__(api, main_window)
        self.stats = {}
        self._request_detail = None
        self._build_ui()

    # ----------------------------- 页面钩子 -----------------------------

    def header_info(self):
        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or ""
        role = user.get("role") or ""
        today = self.stats.get("today") or QDate.currentDate().toString("yyyy-MM-dd")
        subtitle = "当前用户：%s（%s）｜ 统计日期：%s" % (name, role, today)
        return ("经营看板", subtitle)

    # ----------------------------- 界面搭建 -----------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(theme.SPACE_PAGE_X, theme.SPACE_PAGE_Y,
                                theme.SPACE_PAGE_X, theme.SPACE_PAGE_Y)
        root.setSpacing(theme.SPACE_GROUP_GAP)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        root.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(theme.SPACE_GROUP_GAP)

        body_layout.addWidget(self._build_todo_card())
        body_layout.addLayout(self._build_kpi_grid())
        body_layout.addLayout(self._build_inventory_row())
        body_layout.addWidget(self._build_activity_box())
        body_layout.addWidget(self._build_requests_box())
        body_layout.addStretch(1)

    def _build_todo_card(self):
        card = QFrame()
        card.setProperty("card", "true")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_CARD_PADDING,
                                  theme.SPACE_CARD_PADDING, theme.SPACE_CARD_PADDING)
        layout.setSpacing(theme.SPACE_SM)
        title = QLabel("待办提醒")
        title.setProperty("typ", "groupTitle")
        layout.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_CARD_GAP)
        self.todo_labels = {}
        for key, text in (
            ("pending_requests", "待审批申请：0 条"),
            ("pending_inspection", "待检/待签发批次：0 批"),
            ("stock_alerts", "库存预警：无"),
        ):
            label = QLabel(text)
            label.setWordWrap(True)
            self.todo_labels[key] = label
            row.addWidget(label, 1)
        layout.addLayout(row)
        return card

    def _build_kpi_grid(self):
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACE_CARD_GAP)
        grid.setVerticalSpacing(theme.SPACE_CARD_GAP)
        self.kpi_value_labels = {}
        self.kpi_sub_labels = {}
        cards = [
            ("原粮库存", "raw_stock"),
            ("成品库存", "finished_stock"),
            ("今日生产", "today_production"),
            ("今日出库", "today_outbound"),
            ("今日销售额", "today_sales"),
            ("本月销售额", "month_sales"),
        ]
        for index, (title, key) in enumerate(cards):
            grid.addWidget(self._make_kpi_card(title, key), index // 3, index % 3)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        return grid

    def _make_kpi_card(self, title, key):
        card = QFrame()
        card.setProperty("card", "true")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_MD,
                                  theme.SPACE_CARD_PADDING, theme.SPACE_MD)
        layout.setSpacing(theme.SPACE_XS)
        title_label = QLabel(title)
        title_label.setProperty("typ", "groupTitle")
        value_label = QLabel("0.00 吨" if key not in ("today_sales", "month_sales") else "¥0.00")
        value_label.setProperty("typ", "metric")
        sub_label = QLabel("")
        sub_label.setProperty("typ", "caption")
        sub_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        layout.addWidget(sub_label)
        self.kpi_value_labels[key] = value_label
        self.kpi_sub_labels[key] = sub_label
        return card

    def _build_inventory_row(self):
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_CARD_GAP)

        raw_box = QGroupBox("原粮库存")
        raw_layout = QVBoxLayout(raw_box)
        raw_layout.setSpacing(theme.SPACE_SM)
        raw_hint = QLabel("按原粮品种汇总当前剩余库存，单位：吨")
        raw_hint.setProperty("typ", "caption")
        raw_layout.addWidget(raw_hint)
        self.raw_stock_table = DataTable(self)
        self.raw_stock_table.set_columns([
            {"key": "name", "title": "品种", "width": 140},
            {"key": "remaining", "title": "剩余(吨)", "width": 100, "align": "right"},
            {"key": "batch_count", "title": "批次数", "width": 80, "align": "right"},
            {"key": "today_inbound", "title": "今日入库(吨)", "width": 110, "align": "right"},
        ])
        self.raw_stock_table.verticalHeader().setVisible(False)
        self.raw_stock_table.verticalHeader().setDefaultSectionSize(28)
        self.raw_stock_table.setMinimumHeight(180)
        self.raw_stock_table.setMaximumHeight(240)
        raw_layout.addWidget(self.raw_stock_table)
        row.addWidget(raw_box, 1)

        finished_box = QGroupBox("成品库存")
        finished_layout = QVBoxLayout(finished_box)
        finished_layout.setSpacing(theme.SPACE_SM)
        finished_hint = QLabel("同名产品合并显示，单位：吨")
        finished_hint.setProperty("typ", "caption")
        finished_layout.addWidget(finished_hint)
        self.finished_stock_table = DataTable(self)
        self.finished_stock_table.set_columns([
            {"key": "name", "title": "产品名称", "width": 150},
            {"key": "specs", "title": "规格", "width": 120},
            {"key": "tons", "title": "库存(吨)", "width": 100, "align": "right"},
            {"key": "available_tons", "title": "可售(吨)", "width": 100, "align": "right"},
            {"key": "pending_tons", "title": "待检/冻结(吨)", "width": 120, "align": "right"},
        ])
        self.finished_stock_table.verticalHeader().setVisible(False)
        self.finished_stock_table.verticalHeader().setDefaultSectionSize(28)
        self.finished_stock_table.setMinimumHeight(180)
        self.finished_stock_table.setMaximumHeight(240)
        finished_layout.addWidget(self.finished_stock_table)
        row.addWidget(finished_box, 1)
        return row

    def _build_activity_box(self):
        box = QGroupBox("最近业务动态")
        layout = QVBoxLayout(box)
        layout.setSpacing(theme.SPACE_SM)
        hint = QLabel("按时间倒序显示最近 8 条入库、生产和出库记录，双击可进入对应模块")
        hint.setProperty("typ", "caption")
        layout.addWidget(hint)
        self.activity_table = DataTable(self)
        self.activity_table.set_columns([
            {"key": "time", "title": "时间", "width": 130},
            {"key": "type", "title": "类型", "width": 70, "align": "center"},
            {"key": "target_no", "title": "单号 / 批次", "width": 150},
            {"key": "object", "title": "对象", "width": 180},
            {"key": "quantity", "title": "数量(吨)", "width": 100, "align": "right"},
            {"key": "amount", "title": "金额(元)", "width": 110, "align": "right"},
            {"key": "status", "title": "状态", "width": 80, "align": "center"},
        ])
        self.activity_table.verticalHeader().setVisible(False)
        self.activity_table.verticalHeader().setDefaultSectionSize(28)
        self.activity_table.setMinimumHeight(210)
        self.activity_table.setMaximumHeight(280)
        self.activity_table.row_activated.connect(self._on_activity_activated)
        layout.addWidget(self.activity_table)
        return box

    def _build_requests_box(self):
        box = QGroupBox("管理申请")
        layout = QVBoxLayout(box)
        layout.setSpacing(theme.SPACE_SM)
        self.requests_count_label = QLabel("暂无报废申请")
        self.requests_count_label.setProperty("typ", "caption")
        layout.addWidget(self.requests_count_label)
        self.requests_table = DataTable(self)
        self.requests_table.set_columns([
            {"key": "created_at", "title": "申请时间", "width": 150},
            {"key": "applicant_name", "title": "申请人", "width": 90},
            {"key": "applicant_role", "title": "角色", "width": 70},
            {"key": "request_type_label", "title": "类型", "width": 120},
            {"key": "target_no", "title": "申请对象", "width": 130},
            {"key": "target_summary", "title": "摘要", "width": 210},
            {"key": "reason", "title": "申请原因", "width": 190},
            {"key": "status", "title": "状态", "width": 80, "align": "center"},
        ])
        self.requests_table.verticalHeader().setVisible(False)
        self.requests_table.verticalHeader().setDefaultSectionSize(28)
        self.requests_table.setMaximumHeight(190)
        self.requests_table.selectionModel().selectionChanged.connect(
            lambda *_: self._on_request_selected()
        )
        layout.addWidget(self.requests_table)
        self.request_detail_label = QLabel("选择一条申请查看详情")
        self.request_detail_label.setProperty("typ", "caption")
        self.request_detail_label.setWordWrap(True)
        layout.addWidget(self.request_detail_label)
        request_buttons = QHBoxLayout()
        request_buttons.setSpacing(theme.SPACE_SM)
        self.approve_request_button = QPushButton("同意并执行报废")
        self.approve_request_button.setEnabled(False)
        self.approve_request_button.clicked.connect(self._on_approve_request)
        self.reject_request_button = QPushButton("驳回申请")
        self.reject_request_button.setEnabled(False)
        self.reject_request_button.clicked.connect(self._on_reject_request)
        self.refresh_requests_button = QPushButton("刷新申请")
        self.refresh_requests_button.clicked.connect(self._load_scrap_requests)
        request_buttons.addWidget(self.approve_request_button)
        request_buttons.addWidget(self.reject_request_button)
        request_buttons.addWidget(self.refresh_requests_button)
        request_buttons.addStretch(1)
        layout.addLayout(request_buttons)
        return box

    # ----------------------------- 数据加载 -----------------------------

    def on_show(self):
        self.refresh()

    def refresh(self):
        try:
            self.stats = self.api.get("/api/dashboard") or {}
        except ApiError as exc:
            self.stats = {}
            self.status_message.emit("看板加载失败: %s" % exc.message)
        self._render_todos()
        self._render_kpis()
        self._render_raw_stock()
        self._render_finished_stock()
        self._render_activity()
        self._load_scrap_requests()

    def _render_todos(self):
        todos = self.stats.get("todos") or {}
        pending_requests = _as_int(todos.get("pending_requests"))
        pending_inspection = _as_int(todos.get("pending_inspection"))
        alerts = todos.get("alerts") or []
        self.todo_labels["pending_requests"].setText("待审批申请：%d 条" % pending_requests)
        self.todo_labels["pending_inspection"].setText("待检/待签发批次：%d 批" % pending_inspection)
        if alerts:
            alert_texts = [str(a.get("text") or "") for a in alerts if isinstance(a, dict)]
            self.todo_labels["stock_alerts"].setText("库存预警：" + "；".join(t for t in alert_texts if t))
        else:
            self.todo_labels["stock_alerts"].setText("库存预警：无")
        active_map = {
            "pending_requests": pending_requests > 0,
            "pending_inspection": pending_inspection > 0,
            "stock_alerts": bool(alerts),
        }
        for key, active in active_map.items():
            self.todo_labels[key].setStyleSheet(
                "color: %s; font-weight: 600;" % theme.COLOR_DANGER if active else ""
            )

    def _render_kpis(self):
        kpis = self.stats.get("kpis") or {}
        raw = kpis.get("raw_stock") or {}
        finished = kpis.get("finished_stock") or {}
        production = kpis.get("today_production") or {}
        outbound = kpis.get("today_outbound") or {}
        today_sales = kpis.get("today_sales") or {}
        month_sales = kpis.get("month_sales") or {}

        self.kpi_value_labels["raw_stock"].setText(_fmt_qty2(raw.get("tons")) + " 吨")
        self.kpi_sub_labels["raw_stock"].setText(
            "批次数 %d ｜ 今日入库 %s 吨（%d 笔）" % (
                _as_int(raw.get("batch_count")), _fmt_qty2(raw.get("today_inbound_tons")),
                _as_int(raw.get("today_inbound_count")),
            )
        )
        self.kpi_value_labels["finished_stock"].setText(_fmt_qty2(finished.get("tons")) + " 吨")
        self.kpi_sub_labels["finished_stock"].setText(
            "可售 %s 吨 ｜ 待检/冻结 %s 吨" % (
                _fmt_qty2(finished.get("available_tons")), _fmt_qty2(finished.get("pending_tons")),
            )
        )
        self.kpi_value_labels["today_production"].setText(_fmt_qty2(production.get("tons")) + " 吨")
        self.kpi_sub_labels["today_production"].setText("今日生产 %d 批" % _as_int(production.get("count")))
        self.kpi_value_labels["today_outbound"].setText(_fmt_qty2(outbound.get("tons")) + " 吨")
        self.kpi_sub_labels["today_outbound"].setText("今日出库 %d 单" % _as_int(outbound.get("count")))
        self.kpi_value_labels["today_sales"].setText("¥" + _fmt_money(today_sales.get("amount")))
        self.kpi_sub_labels["today_sales"].setText("今日出库 %d 单" % _as_int(today_sales.get("count")))
        self.kpi_value_labels["month_sales"].setText("¥" + _fmt_money(month_sales.get("amount")))
        self.kpi_sub_labels["month_sales"].setText("本月出库 %d 单" % _as_int(month_sales.get("count")))

    def _render_raw_stock(self):
        rows = []
        for item in self.stats.get("raw_stock_by_variety") or []:
            rows.append({
                "name": item.get("name") or "",
                "remaining": _fmt_qty2(item.get("remaining")),
                "batch_count": str(_as_int(item.get("batch_count"))),
                "today_inbound": _fmt_qty2(item.get("today_inbound")),
            })
        self.raw_stock_table.set_rows(rows)

    def _render_finished_stock(self):
        rows = []
        for item in self.stats.get("finished_stock_by_product") or []:
            rows.append({
                "name": item.get("name") or "",
                "specs": item.get("specs") or "",
                "tons": _fmt_qty2(item.get("tons")),
                "available_tons": _fmt_qty2(item.get("available_tons")),
                "pending_tons": _fmt_qty2(item.get("pending_tons")),
            })
        self.finished_stock_table.set_rows(rows)

    def _render_activity(self):
        rows = []
        for item in self.stats.get("recent_activity") or []:
            amount = item.get("amount")
            rows.append({
                "time": item.get("time") or "",
                "type": item.get("type") or "",
                "type_key": item.get("type_key") or "",
                "target_no": item.get("target_no") or "",
                "object": item.get("object") or "",
                "quantity": _fmt_qty2(item.get("quantity")),
                "amount": "" if amount is None else _fmt_money(amount),
                "status": item.get("status") or "",
            })
        self.activity_table.set_rows(rows)

    def _on_activity_activated(self, row):
        module = (row or {}).get("type_key")
        if module in ("inbound", "production", "outbound"):
            switch = getattr(self.main_window, "switch_module", None)
            if callable(switch):
                switch(module)

    # ----------------------------- 管理申请 -----------------------------

    def _load_scrap_requests(self):
        try:
            rows = self.api.get("/api/scrap-requests") or []
        except ApiError as exc:
            rows = []
            self.status_message.emit("报废申请加载失败: %s" % exc.message)
        if not isinstance(rows, list):
            rows = []
        pending = sum(1 for r in rows if (r.get("status") or "") == "待审批")
        self.requests_count_label.setText(
            "待审批 %d 条，共 %d 条；选中申请查看详情后可直接审批" % (pending, len(rows))
        )
        self.requests_table.set_rows(rows)
        self._request_detail = None
        self.request_detail_label.setText("选择一条申请查看详情" if rows else "暂无报废申请")
        self.approve_request_button.setEnabled(False)
        self.reject_request_button.setEnabled(False)

    def _on_request_selected(self):
        row = self.requests_table.selected_row()
        if not row:
            return
        try:
            detail = self.api.get("/api/scrap-requests/%d" % int(row["id"]))
        except ApiError as exc:
            self.request_detail_label.setText("申请详情加载失败：%s" % exc.message)
            return
        self._request_detail = detail
        self.request_detail_label.setText(self._format_request_detail(detail))
        pending = (detail.get("status") or "") == "待审批"
        self.approve_request_button.setEnabled(pending)
        self.reject_request_button.setEnabled(pending)

    @staticmethod
    def _format_request_detail(detail):
        lines = [
            "申请人：%s（%s）　申请时间：%s" % (
                detail.get("applicant_name") or detail.get("applicant_username") or "",
                detail.get("applicant_role") or "",
                detail.get("created_at") or "",
            ),
            "类型：%s　申请对象：%s　摘要：%s" % (
                detail.get("request_type_label") or "",
                detail.get("target_no") or "",
                detail.get("target_summary") or "",
            ),
            "申请原因：%s　状态：%s" % (detail.get("reason") or "", detail.get("status") or ""),
        ]
        target = detail.get("target") or {}
        if target.get("kind") == "production":
            lines.append(
                "生产记录：%s　产品：%s　生产日期：%s　成品：%.2f 吨　生产状态：%s　成品批次状态：%s　剩余库存：%.2f 吨" % (
                    target.get("batch_no") or "",
                    target.get("product_name") or "",
                    target.get("production_date") or "",
                    _as_float(target.get("finished_tons")),
                    target.get("business_status") or "",
                    target.get("lot_status") or "",
                    _as_float(target.get("qty_remaining")),
                )
            )
            frozen_qty = _as_float(target.get("frozen_qty"))
            if frozen_qty > 0:
                lines.append("已冻结成品库存：%.2f 吨，审批驳回后自动解冻" % frozen_qty)
            report_nos = target.get("unvoided_report_nos") or []
            if report_nos:
                lines.append(
                    "有效检验报告：%s，管理员同意后将自动作废" % "、".join(str(x) for x in report_nos)
                )
            if target.get("action") == "void":
                lines.append("处理结果：执行生产作废，退回原粮并冲回成品库存")
            else:
                lines.append("处理结果：执行生产报废，成品库存扣除，原粮不退回")
        elif target.get("kind") == "order":
            items = target.get("items") or []
            item_text = "；".join(
                "%s（批次 %s，%s 袋，%.2f 吨）" % (
                    it.get("product_name") or "",
                    it.get("batch_no") or "",
                    it.get("bags") or 0,
                    _as_float(it.get("weight_tons")),
                )
                for it in items
            )
            lines.append(
                "出库单：%s　日期：%s　客户：%s　地区：%s　重量：%.2f 吨　金额：%.2f 元　状态：%s" % (
                    target.get("order_no") or "",
                    target.get("order_date") or "",
                    target.get("customer_name") or "",
                    target.get("sales_region") or "",
                    _as_float(target.get("total_weight")),
                    _as_float(target.get("total_amount")),
                    "已作废" if int(target.get("voided") or 0) else "正常",
                )
            )
            if item_text:
                lines.append("明细：" + item_text)
        if detail.get("reviewer_name") or detail.get("reviewed_at"):
            lines.append(
                "审批人：%s　审批时间：%s　审批意见：%s" % (
                    detail.get("reviewer_name") or "",
                    detail.get("reviewed_at") or "",
                    detail.get("review_reason") or "",
                )
            )
        return "\n".join(lines)

    def _on_approve_request(self):
        row = self.requests_table.selected_row()
        if not row:
            dialogs.warn(self, "请先选择一条报废申请")
            return
        if row.get("status") != "待审批":
            dialogs.warn(self, "该申请%s，不能重复审批" % (row.get("status") or ""))
            return
        if not dialogs.confirm(
            self,
            "确认同意 %s 提交的「%s」申请？\n批准后将立即执行报废流程：%s"
            % (
                row.get("applicant_name") or row.get("applicant_username") or "",
                row.get("request_type_label") or "",
                "生产记录报废（成品库存直接扣除，原粮不退回）"
                if row.get("request_type") == "production"
                else "出库单作废（成品退回库存，销售记录同步作废）",
            ),
            "同意报废申请",
        ):
            return
        try:
            self.api.post("/api/scrap-requests/%d/approve" % int(row["id"]), {})
        except ApiError as exc:
            dialogs.error(self, exc.message, "审批失败")
            return
        self.refresh()
        self.data_changed.emit()
        dialogs.info(self, "申请已批准并执行报废流程。", "审批完成")

    def _on_reject_request(self):
        row = self.requests_table.selected_row()
        if not row:
            dialogs.warn(self, "请先选择一条报废申请")
            return
        if row.get("status") != "待审批":
            dialogs.warn(self, "该申请%s，不能重复审批" % (row.get("status") or ""))
            return
        reason = dialogs.prompt_text(self, "请输入驳回原因（必填）：", "驳回报废申请")
        if reason is None:
            return
        reason = reason.strip()
        if not reason:
            dialogs.warn(self, "请填写驳回原因")
            return
        try:
            self.api.post("/api/scrap-requests/%d/reject" % int(row["id"]), {"reason": reason})
        except ApiError as exc:
            dialogs.error(self, exc.message, "驳回失败")
            return
        self.refresh()
        self.status_message.emit("报废申请已驳回")