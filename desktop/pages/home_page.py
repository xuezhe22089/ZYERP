# -*- coding: utf-8 -*-
"""工作台：五常市志盈米业 · 入库统计看板。

只展示入库统计相关内容：顶部四项统计、日期筛选、分品种入库重量、口径说明、
按入库明细重新生成《原粮记录》。不包含角色任务卡片、快捷入口、最近单据等内容。
"""

import os

from PyQt5.QtCore import QDate, QSignalBlocker, Qt
from PyQt5.QtWidgets import (
    QFrame, QGroupBox, QHBoxLayout, QLabel, QPushButton, QDateEdit,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import theme
from ..api_client import ApiError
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


class HomePage(BasePage):
    """入库统计看板页面。"""

    module_key = "dashboard"

    def __init__(self, api, main_window):
        super(HomePage, self).__init__(api, main_window)
        self.stats = {}
        self._last_ledger_path = None
        self._build_ui()

    # ----------------------------- 页面钩子 -----------------------------

    def header_info(self):
        """返回 (标题, 副标题) 供主窗口顶部展示。"""
        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or ""
        role = user.get("role") or ""
        today = QDate.currentDate().toString("yyyy-MM-dd")
        subtitle = "数据来源：入库明细（净重 H 列）｜当前用户：%s（%s）｜统计日期：%s" % (
            name, role, today)
        return ("五常市志盈米业 · 入库统计看板", subtitle)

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

        self.metric_labels = {}

        # 顶部四项统计
        stats_row = QHBoxLayout()
        stats_row.setSpacing(theme.SPACE_CARD_GAP)
        stat_defs = [
            ("total_tons", "总计入库重量（吨）", "0.00"),
            ("total_count", "总计入库笔数", "0"),
            ("today_tons", "今日入库重量（吨）", "0.00"),
            ("today_count", "今日入库笔数", "0"),
        ]
        for key, title, placeholder in stat_defs:
            value_label = QLabel(placeholder)
            value_label.setProperty("typ", "metric")
            self.metric_labels[key] = value_label
            stats_row.addWidget(self._make_stat_card(title, value_label), 1)
        body_layout.addLayout(stats_row)

        # 日期筛选
        date_box = QGroupBox("日期筛选")
        date_layout = QVBoxLayout(date_box)
        date_layout.setSpacing(theme.SPACE_CARD_GAP)

        date_row = QHBoxLayout()
        date_row.setSpacing(theme.SPACE_SM)
        date_row.addWidget(QLabel("起始日期"))
        self.start_edit = QDateEdit(QDate(2025, 1, 1))
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        date_row.addWidget(self.start_edit)
        date_row.addSpacing(theme.SPACE_SM)
        date_row.addWidget(QLabel("截止日期"))
        self.end_edit = QDateEdit(QDate.currentDate())
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        date_row.addWidget(self.end_edit)
        date_row.addSpacing(theme.SPACE_MD)
        hint_label = QLabel("修改日期后自动重算")
        hint_label.setProperty("typ", "caption")
        date_row.addWidget(hint_label)
        date_row.addStretch(1)
        date_layout.addLayout(date_row)

        range_row = QHBoxLayout()
        range_row.setSpacing(theme.SPACE_CARD_GAP)
        range_defs = [
            ("range_tons", "区间入库重量（吨）", "0.00"),
            ("range_count", "区间入库笔数", "0"),
            ("range_avg", "区间日均（吨）", "0.00"),
        ]
        for key, title, placeholder in range_defs:
            value_label = QLabel(placeholder)
            value_label.setProperty("typ", "metric")
            self.metric_labels[key] = value_label
            range_row.addWidget(self._make_inline_stat(title, value_label), 1)
        date_layout.addLayout(range_row)
        body_layout.addWidget(date_box)

        # 分品种入库重量
        variety_box = QGroupBox("分品种入库重量")
        variety_layout = QVBoxLayout(variety_box)
        self.variety_table = DataTable(self)
        self.variety_table.set_columns([
            {"key": "name", "title": "品种", "width": 160},
            {"key": "today_tons", "title": "今日入库（吨）", "align": "right", "width": 120},
            {"key": "range_tons", "title": "区间入库（吨）", "align": "right", "width": 120},
            {"key": "total_tons", "title": "累计入库（吨）", "align": "right", "width": 120},
            {"key": "total_count", "title": "累计笔数", "align": "right", "width": 90},
            {"key": "ratio", "title": "占比", "align": "right", "width": 100},
            {"key": "remaining", "title": "库内剩余（吨）", "align": "right", "width": 120},
        ])
        self.variety_table.verticalHeader().setVisible(False)
        self.variety_table.verticalHeader().setDefaultSectionSize(28)
        self.variety_table.horizontalHeader().setStretchLastSection(True)
        variety_layout.addWidget(self.variety_table)
        body_layout.addWidget(variety_box)

        # 管理申请：管理员查看生产员/出库员提交的报废申请并审批
        requests_box = QGroupBox("管理申请")
        requests_layout = QVBoxLayout(requests_box)
        requests_layout.setSpacing(theme.SPACE_SM)
        self.requests_count_label = QLabel("暂无报废申请")
        self.requests_count_label.setProperty("typ", "caption")
        requests_layout.addWidget(self.requests_count_label)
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
        self.requests_table.horizontalHeader().setStretchLastSection(True)
        self.requests_table.setMaximumHeight(190)
        self.requests_table.selectionModel().selectionChanged.connect(
            lambda *_: self._on_request_selected()
        )
        requests_layout.addWidget(self.requests_table)
        self.request_detail_label = QLabel("选择一条申请查看详情")
        self.request_detail_label.setProperty("typ", "caption")
        self.request_detail_label.setWordWrap(True)
        requests_layout.addWidget(self.request_detail_label)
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
        requests_layout.addLayout(request_buttons)
        body_layout.addWidget(requests_box)

        # 口径说明
        note_card = QFrame()
        note_card.setProperty("card", "true")
        note_layout = QVBoxLayout(note_card)
        note_layout.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_CARD_PADDING,
                                       theme.SPACE_CARD_PADDING, theme.SPACE_CARD_PADDING)
        note_layout.setSpacing(theme.SPACE_XS)
        note_one = QLabel("分品种统计口径：按原粮品种汇总入库明细净重（净重 = 毛重 − 皮重），"
                          "占比 = 该品种累计入库 ÷ 总入库。")
        note_one.setProperty("typ", "caption")
        note_one.setWordWrap(True)
        note_two = QLabel("库内剩余 = 累计入库 − 生产原粮领用；原粮用量 = 成品数量 × 投放比例 ÷ 出米率，单品种投放比例固定 100%。")
        note_two.setProperty("typ", "caption")
        note_two.setWordWrap(True)
        note_layout.addWidget(note_one)
        note_layout.addWidget(note_two)
        body_layout.addWidget(note_card)

        # 快捷操作：只保留「按入库明细重新生成《原粮记录》」一个按钮
        action_box = QFrame()
        action_box.setProperty("card", "true")
        action_layout = QVBoxLayout(action_box)
        action_layout.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_MD,
                                       theme.SPACE_CARD_PADDING, theme.SPACE_MD)
        action_layout.setSpacing(theme.SPACE_SM)

        self.regenerate_button = QPushButton("按入库明细重新生成《原粮记录》")
        self.regenerate_button.setCursor(Qt.PointingHandCursor)
        self.regenerate_button.clicked.connect(self._on_regenerate)
        self.regenerate_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        action_layout.addWidget(self.regenerate_button, 0, Qt.AlignLeft)

        result_row = QHBoxLayout()
        result_row.setSpacing(theme.SPACE_SM)
        self.result_label = QLabel("")
        self.result_label.setProperty("typ", "caption")
        self.result_label.setWordWrap(True)
        result_row.addWidget(self.result_label, 1)
        self.open_folder_button = QPushButton("打开所在文件夹")
        self.open_folder_button.setVisible(False)
        self.open_folder_button.setCursor(Qt.PointingHandCursor)
        self.open_folder_button.clicked.connect(self._open_folder)
        self.open_excel_button = QPushButton("用 Excel 打开")
        self.open_excel_button.setVisible(False)
        self.open_excel_button.setCursor(Qt.PointingHandCursor)
        self.open_excel_button.clicked.connect(self._open_excel)
        result_row.addWidget(self.open_folder_button)
        result_row.addWidget(self.open_excel_button)
        action_layout.addLayout(result_row)
        body_layout.addWidget(action_box)

        body_layout.addStretch(1)

        # 日期变化自动重算；初始化阶段屏蔽信号避免重复触发
        with QSignalBlocker(self.start_edit):
            self.start_edit.dateChanged.connect(self.refresh)
        with QSignalBlocker(self.end_edit):
            self.end_edit.dateChanged.connect(self.refresh)

    def _make_stat_card(self, title, value_label):
        card = QFrame()
        card.setProperty("card", "true")
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_MD,
                                theme.SPACE_CARD_PADDING, theme.SPACE_MD)
        vbox.setSpacing(theme.SPACE_XS)
        title_label = QLabel(title)
        title_label.setProperty("typ", "groupTitle")
        vbox.addWidget(title_label)
        vbox.addWidget(value_label)
        return card

    def _make_inline_stat(self, title, value_label):
        """区间三项的紧凑卡片：标题在左、数值在右。"""
        card = QFrame()
        card.setProperty("card", "true")
        hbox = QHBoxLayout(card)
        hbox.setContentsMargins(theme.SPACE_CARD_PADDING, theme.SPACE_SM,
                                theme.SPACE_CARD_PADDING, theme.SPACE_SM)
        hbox.setSpacing(theme.SPACE_SM)
        title_label = QLabel(title)
        title_label.setProperty("typ", "groupTitle")
        hbox.addWidget(title_label, 0, Qt.AlignVCenter)
        hbox.addStretch(1)
        hbox.addWidget(value_label, 0, Qt.AlignVCenter)
        return card

    # ----------------------------- 数据加载 -----------------------------

    def on_show(self):
        self.refresh()

    def refresh(self):
        start = self.start_edit.date().toString("yyyy-MM-dd")
        end = self.end_edit.date().toString("yyyy-MM-dd")
        try:
            self.stats = self.api.get("/api/dashboard", {"start_date": start, "end_date": end}) or {}
        except ApiError as exc:
            self.stats = {}
            self.status_message.emit("看板加载失败: %s" % exc.message)
        self._render_stats()
        self._render_variety()
        self._load_scrap_requests()

    def _render_stats(self):
        stats = self.stats
        total_tons = _as_float(stats.get("total_inbound_tons"))
        total_count = _as_int(stats.get("total_inbound_count"))
        today_tons = _as_float(stats.get("today_inbound"))
        today_count = _as_int(stats.get("today_inbound_count"))
        range_tons = _as_float(stats.get("range_inbound_tons"))
        range_count = _as_int(stats.get("range_inbound_count"))

        days = max(1, (self.end_edit.date().toPyDate() - self.start_edit.date().toPyDate()).days + 1)
        range_avg = range_tons / days if days > 0 else 0.0

        self.metric_labels["total_tons"].setText("%.2f" % total_tons)
        self.metric_labels["total_count"].setText(str(total_count))
        self.metric_labels["today_tons"].setText("%.2f" % today_tons)
        self.metric_labels["today_count"].setText(str(today_count))
        self.metric_labels["range_tons"].setText("%.2f" % range_tons)
        self.metric_labels["range_count"].setText(str(range_count))
        self.metric_labels["range_avg"].setText("%.2f" % range_avg)

    def _render_variety(self):
        stats = self.stats
        varieties = stats.get("raw_by_variety") or []
        total_inbound = _as_float(stats.get("total_inbound_tons"))

        rows = []
        sum_remaining = 0.0
        for item in varieties:
            today_tons = _as_float(item.get("today_tons"))
            range_tons = _as_float(item.get("range_tons"))
            total_tons = _as_float(item.get("total_tons"))
            total_count = _as_int(item.get("total_count"))
            remaining = _as_float(item.get("remaining"))
            ratio = (total_tons / total_inbound * 100.0) if total_inbound > 0 else 0.0
            rows.append({
                "name": item.get("name") or "",
                "today_tons": "%.2f" % today_tons,
                "range_tons": "%.2f" % range_tons,
                "total_tons": "%.2f" % total_tons,
                "total_count": str(total_count),
                "ratio": "%.2f%%" % ratio,
                "remaining": "%.2f" % remaining,
            })
            sum_remaining += remaining

        total_count = _as_int(stats.get("total_inbound_count"))
        rows.append({
            "name": "合计",
            "today_tons": "%.2f" % _as_float(stats.get("today_inbound")),
            "range_tons": "%.2f" % _as_float(stats.get("range_inbound_tons")),
            "total_tons": "%.2f" % total_inbound,
            "total_count": str(total_count),
            "ratio": "100.00%" if total_inbound > 0 else "0.00%",
            "remaining": "%.2f" % sum_remaining,
        })
        self.variety_table.set_rows(rows)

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
            result = self.api.post("/api/scrap-requests/%d/approve" % int(row["id"]), {})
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

    # ----------------------------- 原粮记录生成 -----------------------------

    @staticmethod
    def _out_dir():
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return os.path.join(root, "out")

    def regenerate_raw_ledger_to(self, path):
        """不弹框直接下载到指定路径，返回 {"path", "size"}。"""
        parent = os.path.dirname(os.path.abspath(path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        result = self.api.download("/api/export/raw-ledger", save_path=path)
        return {"path": result.get("path") or path, "size": result.get("size", 0)}

    def _on_regenerate(self):
        out_dir = self._out_dir()
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        file_name = "原粮收购记录_%s.xlsm" % QDate.currentDate().toString("yyyyMMdd")
        path = os.path.join(out_dir, file_name)
        try:
            result = self.regenerate_raw_ledger_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message, "原粮记录")
            self.status_message.emit("原粮记录生成失败: %s" % exc.message)
            return
        except Exception as exc:
            dialogs.error(self, "生成失败：%s" % exc, "原粮记录")
            self.status_message.emit("原粮记录生成失败: %s" % exc)
            return
        self._last_ledger_path = result.get("path") or path
        size = _as_int(result.get("size"))
        self.result_label.setText("已生成：%s（%d 字节）" % (self._last_ledger_path, size))
        self.open_folder_button.setVisible(True)
        self.open_excel_button.setVisible(True)
        dialogs.info(self, "已生成：%s" % self._last_ledger_path, "原粮记录")

    def _open_folder(self):
        if self._last_ledger_path:
            dialogs.open_folder(os.path.dirname(os.path.normpath(self._last_ledger_path)))

    def _open_excel(self):
        if self._last_ledger_path:
            dialogs.open_file(self._last_ledger_path)
