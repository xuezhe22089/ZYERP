# -*- coding: utf-8 -*-
"""系统管理页面（契约 5.3）：产品 / 执行标准 / 品种 / 用户 / 配置 / 日志 / 备份恢复 / 当前服务链接。

类: SettingsPage(BasePage)
构造: SettingsPage(api, main_window)
信号: relogin_required
"""

import csv
import math
import os
from urllib.parse import urlparse

from PyQt5.QtCore import Qt, QDate, QTimer, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QTabWidget, QDialog, QDialogButtonBox,
    QGroupBox, QDateEdit, QApplication,
)

import database
from ..api_client import ApiError
from ..net_utils import get_lan_ips
from ..qr_render import build_qr_pixmap
from ..widgets.base_page import BasePage
from ..widgets.data_table import DataTable
from ..widgets import dialogs
from .. import autostart
from .. import theme as T

DEFAULT_QUALITY_GRADE = "优质一等"
SERVICE_QR_SIZE = 200
SERVICE_QR_BOX = 220
SERVICE_REFRESH_MS = 3000
MAX_PRODUCT_WEIGHT_ADDS = 5
MAX_PRODUCT_WEIGHTS = MAX_PRODUCT_WEIGHT_ADDS + 1


def _parse_product_spec_texts(texts):
    """解析新增产品弹窗中的多个重量输入，空值忽略，返回去重且保留两位小数的重量列表。"""
    specs = []
    seen = set()
    for text in texts:
        raw = (text or "").strip()
        if not raw:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError("规格必须是数字")
        if not math.isfinite(value) or value <= 0:
            raise ValueError("规格必须大于 0")
        spec = round(value, 2)
        if spec in seen:
            raise ValueError("规格重量不能重复：%gkg" % spec)
        if len(specs) >= MAX_PRODUCT_WEIGHTS:
            raise ValueError("最多只能录入 %d 个重量" % MAX_PRODUCT_WEIGHTS)
        seen.add(spec)
        specs.append(spec)
    if not specs:
        raise ValueError("请至少填写一个重量")
    return specs


def _grade_for_standard(standards, standard, fallback=""):
    std = (standard or "").strip()
    for row in standards or []:
        if isinstance(row, dict) and row.get("name") == std:
            grade = (row.get("quality_grade") or "").strip()
            if grade:
                return grade
    text = std.upper().replace(" ", "")
    if "19266" in text:
        return "优质一等"
    if "1354" in text:
        return "一级"
    return fallback


def _service_urls(base_url):
    """根据桌面端当前 ApiClient 地址推导本机地址与手机/局域网地址。"""
    local_url = (base_url or "http://127.0.0.1:8000").rstrip("/")
    parsed = urlparse(local_url)
    scheme = parsed.scheme or "http"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if scheme == "https" else 80)
    lan_urls = []
    if host in ("127.0.0.1", "localhost"):
        for ip in get_lan_ips(default_route_first=True):
            lan_urls.append("%s://%s:%d" % (scheme, ip, port))
    else:
        lan_urls.append(local_url)
    return local_url, lan_urls


class SettingsPage(BasePage):
    """系统管理：六个子页。"""

    module_key = "settings"
    relogin_required = pyqtSignal()

    def __init__(self, api, main_window):
        super(SettingsPage, self).__init__(api, main_window)
        self._products = []
        self._customers = []
        self._standards = []
        self._varieties = []
        self._users = []
        self._logs = []
        self._backups = []
        self._db_info = {}
        self._settings = {}
        self._service_lan_url = ""
        self._service_local_url = ""
        self._service_qr_url = None
        self._service_qr_pixmap = None
        self._build_ui()
        self._service_refresh_timer = QTimer(self)
        self._service_refresh_timer.setInterval(SERVICE_REFRESH_MS)
        self._service_refresh_timer.timeout.connect(self._refresh_service_urls)
        self.refresh()

    def on_show(self):
        self._refresh_service_links()
        self._refresh_logs()
        self._service_refresh_timer.start()

    def hideEvent(self, event):
        self._service_refresh_timer.stop()
        super(SettingsPage, self).hideEvent(event)

    # ---------------- 界面 ----------------

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
        layout.setSpacing(T.SPACE_CARD_GAP)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        layout.addWidget(self.tabs, 1)

        self._build_products_tab()
        self._build_customers_tab()
        self._build_standards_tab()
        self._build_varieties_tab()
        self._build_users_tab()
        self._build_settings_tab()
        self._build_logs_tab()
        self._build_backup_tab()
        self._build_service_link_tab()

    # 产品资料
    def _build_products_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.btn_add_product = QPushButton("新增产品")
        self.btn_add_product.clicked.connect(self._add_product_dialog)
        self.btn_edit_product = QPushButton("编辑产品")
        self.btn_edit_product.clicked.connect(self._edit_product_dialog)
        self.btn_toggle_product = QPushButton("启用 / 停用")
        self.btn_toggle_product.clicked.connect(self._toggle_product)
        bar.addWidget(self.btn_add_product)
        bar.addWidget(self.btn_edit_product)
        bar.addWidget(self.btn_toggle_product)
        bar.addStretch(1)
        vbox.addLayout(bar)
        self.products_table = DataTable(page)
        self.products_table.set_columns([
            {"key": "id", "title": "ID", "width": 60, "align": "center"},
            {"key": "name", "title": "产品名称", "width": 180},
            {"key": "spec_kg", "title": "规格(kg)", "width": 90, "align": "center"},
            {"key": "spec_jin", "title": "规格(斤)", "width": 90, "align": "center"},
            {"key": "standard", "title": "执行标准", "width": 110},
            {"key": "eagle_mark", "title": "鹰标", "width": 70, "align": "center", "kind": "bool"},
            {"key": "quality_grade", "title": "质量等级", "width": 90},
            {"key": "active", "title": "启用", "width": 70, "align": "center", "kind": "bool"},
        ])
        vbox.addWidget(self.products_table, 1)
        self.tabs.addTab(page, "产品资料")

    # 客户资料
    def _build_customers_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.btn_add_customer = QPushButton("新增客户")
        self.btn_add_customer.clicked.connect(self._add_customer_dialog)
        self.btn_edit_customer = QPushButton("编辑客户")
        self.btn_edit_customer.clicked.connect(self._edit_customer_dialog)
        self.btn_toggle_customer = QPushButton("启用 / 停用")
        self.btn_toggle_customer.clicked.connect(self._toggle_customer)
        bar.addWidget(self.btn_add_customer)
        bar.addWidget(self.btn_edit_customer)
        bar.addWidget(self.btn_toggle_customer)
        bar.addStretch(1)
        vbox.addLayout(bar)
        hint = QLabel("出库销售选择客户后，自动带出销售地区、企业名称、联系人和电话；字段仍可手动修改。")
        hint.setWordWrap(True)
        vbox.addWidget(hint)
        self.customers_table = DataTable(page)
        self.customers_table.set_columns([
            {"key": "id", "title": "ID", "width": 60, "align": "center"},
            {"key": "name", "title": "客户名称", "width": 180},
            {"key": "sales_region", "title": "销售地区", "width": 140},
            {"key": "contact", "title": "联系人", "width": 110},
            {"key": "phone", "title": "电话", "width": 130},
            {"key": "address", "title": "地址", "width": 260},
            {"key": "remark", "title": "备注", "width": 180},
            {"key": "active", "title": "启用", "width": 70, "align": "center", "kind": "bool"},
        ])
        vbox.addWidget(self.customers_table, 1)
        self.tabs.addTab(page, "客户资料")

    # 执行标准
    def _build_standards_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.btn_add_standard = QPushButton("新增标准")
        self.btn_add_standard.clicked.connect(self._add_standard_dialog)
        self.btn_edit_standard = QPushButton("编辑标准")
        self.btn_edit_standard.clicked.connect(self._edit_standard_dialog)
        bar.addWidget(self.btn_add_standard)
        bar.addWidget(self.btn_edit_standard)
        bar.addStretch(1)
        vbox.addLayout(bar)
        hint = QLabel("执行标准和质量等级统一在这里维护，产品资料、生产管理、出厂检验中心、库存、出库及打印导出全部读取这里；修改执行标准或质量等级会全局同步所有产品和单据。")
        hint.setWordWrap(True)
        vbox.addWidget(hint)
        self.standards_table = DataTable(page)
        self.standards_table.set_columns([
            {"key": "id", "title": "ID", "width": 60, "align": "center"},
            {"key": "name", "title": "执行标准", "width": 210},
            {"key": "quality_grade", "title": "质量等级", "width": 130},
            {"key": "product_count", "title": "引用产品", "width": 90, "align": "center"},
            {"key": "record_count", "title": "引用单据", "width": 90, "align": "center"},
            {"key": "created_at", "title": "创建时间", "width": 160},
        ])
        vbox.addWidget(self.standards_table, 1)
        self.tabs.addTab(page, "执行标准")

    # 原粮品种
    def _build_varieties_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.btn_add_variety = QPushButton("新增品种")
        self.btn_add_variety.clicked.connect(self._add_variety_dialog)
        self.btn_edit_variety = QPushButton("编辑品种")
        self.btn_edit_variety.clicked.connect(self._edit_variety_dialog)
        self.btn_toggle_variety = QPushButton("启用 / 停用")
        self.btn_toggle_variety.clicked.connect(self._toggle_variety)
        bar.addWidget(self.btn_add_variety)
        bar.addWidget(self.btn_edit_variety)
        bar.addWidget(self.btn_toggle_variety)
        bar.addStretch(1)
        vbox.addLayout(bar)
        self.varieties_table = DataTable(page)
        self.varieties_table.set_columns([
            {"key": "id", "title": "ID", "width": 60, "align": "center"},
            {"key": "name", "title": "原粮品种", "width": 200},
            {"key": "yield_rate", "title": "出米率", "width": 100, "align": "center"},
            {"key": "active", "title": "启用", "width": 70, "align": "center", "kind": "bool"},
        ])
        vbox.addWidget(self.varieties_table, 1)
        self.tabs.addTab(page, "原粮品种")

    # 用户账号
    def _build_users_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        bar = QHBoxLayout()
        self.btn_add_user = QPushButton("新增用户")
        self.btn_add_user.clicked.connect(self._add_user_dialog)
        self.btn_edit_user = QPushButton("编辑用户")
        self.btn_edit_user.clicked.connect(self._edit_user_dialog)
        self.btn_reset_pwd = QPushButton("重置密码")
        self.btn_reset_pwd.clicked.connect(self._reset_password)
        self.btn_toggle_user = QPushButton("启用 / 停用")
        self.btn_toggle_user.clicked.connect(self._toggle_user)
        bar.addWidget(self.btn_add_user)
        bar.addWidget(self.btn_edit_user)
        bar.addWidget(self.btn_reset_pwd)
        bar.addWidget(self.btn_toggle_user)
        bar.addStretch(1)
        vbox.addLayout(bar)
        self.users_table = DataTable(page)
        self.users_table.set_columns([
            {"key": "id", "title": "ID", "width": 60, "align": "center"},
            {"key": "username", "title": "账号", "width": 120},
            {"key": "display_name", "title": "姓名", "width": 120},
            {"key": "role", "title": "角色", "width": 90, "align": "center"},
            {"key": "enabled", "title": "状态", "width": 80, "align": "center", "kind": "bool"},
            {"key": "created_at", "title": "创建时间", "width": 160},
        ])
        vbox.addWidget(self.users_table, 1)
        self.tabs.addTab(page, "用户账号")

    # 系统配置
    def _build_settings_tab(self):
        page = QWidget()
        grid = QGridLayout(page)
        grid.setSpacing(8)
        self.setting_edits = {}
        # 字段顺序与标签统一来自 database.SETTINGS_FIELDS，
        # 包含 retention_sampler、retention_keeper 等留样台账字段。
        fields = [(item[0], item[1]) for item in database.SETTINGS_FIELDS]
        for idx, (key, label) in enumerate(fields):
            edit = QLineEdit()
            self.setting_edits[key] = edit
            grid.addWidget(QLabel(label), idx, 0)
            grid.addWidget(edit, idx, 1)
        self.btn_save_settings = QPushButton("保存设置")
        self.btn_save_settings.clicked.connect(self._save_settings)
        grid.addWidget(self.btn_save_settings, len(fields), 1)
        self.tabs.addTab(page, "系统配置")

    # 操作日志
    def _build_logs_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        filter_bar = QHBoxLayout()
        self.log_user_edit = QLineEdit()
        self.log_user_edit.setPlaceholderText("账号")
        self.log_action_edit = QLineEdit()
        self.log_action_edit.setPlaceholderText("操作类型")
        self.log_start = QDateEdit()
        self.log_start.setCalendarPopup(True)
        self.log_start.setDisplayFormat("yyyy-MM-dd")
        self.log_start.setDate(QDate(1752, 1, 1))
        self.log_end = QDateEdit()
        self.log_end.setCalendarPopup(True)
        self.log_end.setDisplayFormat("yyyy-MM-dd")
        self.log_end.setDate(QDate(1752, 1, 1))
        self.btn_log_search = QPushButton("筛选")
        self.btn_log_search.clicked.connect(self._refresh_logs)
        self.btn_log_export = QPushButton("导出日志 CSV")
        self.btn_log_export.clicked.connect(self._export_logs)
        filter_bar.addWidget(QLabel("账号"))
        filter_bar.addWidget(self.log_user_edit)
        filter_bar.addWidget(QLabel("操作"))
        filter_bar.addWidget(self.log_action_edit)
        filter_bar.addWidget(QLabel("开始"))
        filter_bar.addWidget(self.log_start)
        filter_bar.addWidget(QLabel("结束"))
        filter_bar.addWidget(self.log_end)
        filter_bar.addWidget(self.btn_log_search)
        filter_bar.addWidget(self.btn_log_export)
        filter_bar.addStretch(1)
        vbox.addLayout(filter_bar)
        self.logs_table = DataTable(page)
        self.logs_table.set_columns([
            {"key": "ts", "title": "时间", "width": 160},
            {"key": "username", "title": "账号", "width": 110},
            {"key": "role", "title": "角色", "width": 90, "align": "center"},
            {"key": "action", "title": "操作", "width": 140},
            {"key": "detail", "title": "详情", "width": 300},
        ])
        vbox.addWidget(self.logs_table, 1)
        self.tabs.addTab(page, "操作日志")

    # 备份恢复
    def _build_backup_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        self.db_info_label = QLabel("")
        self.db_info_label.setWordWrap(True)
        vbox.addWidget(self.db_info_label)
        bar = QHBoxLayout()
        self.btn_backup_now = QPushButton("立即备份数据库")
        self.btn_backup_now.clicked.connect(self.create_backup)
        self.btn_restore = QPushButton("从选中备份恢复")
        self.btn_restore.clicked.connect(self._restore_selected_dialog)
        bar.addWidget(self.btn_backup_now)
        bar.addWidget(self.btn_restore)
        bar.addStretch(1)
        vbox.addLayout(bar)
        self.backups_table = DataTable(page)
        self.backups_table.set_columns([
            {"key": "name", "title": "备份文件名", "width": 260},
            {"key": "size", "title": "大小(字节)", "width": 110, "align": "right"},
            {"key": "mtime", "title": "备份时间", "width": 160},
        ])
        vbox.addWidget(self.backups_table, 1)
        self.tabs.addTab(page, "备份恢复")

    # 当前服务链接
    def _build_service_link_tab(self):
        page = QWidget()
        vbox = QVBoxLayout(page)
        vbox.setSpacing(10)

        hint = QLabel("手机与本电脑连接同一 Wi-Fi 后，在手机浏览器打开下面的局域网链接即可。")
        hint.setWordWrap(True)
        vbox.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)

        self.service_lan_edit = QLineEdit()
        self.service_lan_edit.setReadOnly(True)
        self.service_lan_edit.setPlaceholderText("正在获取当前服务链接")
        self.btn_copy_lan = QPushButton("复制手机链接")
        self.btn_copy_lan.clicked.connect(
            lambda: self._copy_service_link(self.service_lan_edit, self.btn_copy_lan)
        )
        grid.addWidget(QLabel("手机 / 局域网链接"), 0, 0)
        grid.addWidget(self.service_lan_edit, 0, 1)
        grid.addWidget(self.btn_copy_lan, 0, 2)

        self.service_local_edit = QLineEdit()
        self.service_local_edit.setReadOnly(True)
        self.btn_copy_local = QPushButton("复制本机链接")
        self.btn_copy_local.clicked.connect(
            lambda: self._copy_service_link(self.service_local_edit, self.btn_copy_local)
        )
        grid.addWidget(QLabel("电脑本机链接"), 1, 0)
        grid.addWidget(self.service_local_edit, 1, 1)
        grid.addWidget(self.btn_copy_local, 1, 2)
        grid.setColumnStretch(1, 1)

        vbox.addLayout(grid)
        note = QLabel("当前电脑端启动的服务端口会随程序自动选择；这里显示的是本次实际使用的链接。关闭主窗口后程序会留在系统托盘，服务继续在后台运行。")
        note.setWordWrap(True)
        vbox.addWidget(note)

        self.autostart_check = QCheckBox("开机自动启动（登录 Windows 后自动在后台运行服务）")
        self.autostart_check.setToolTip("写入当前用户启动项，无需管理员权限；登录 Windows 后自动在系统托盘运行，不自动弹出登录窗口。")
        self.autostart_check.toggled.connect(self._on_autostart_toggled)
        vbox.addWidget(self.autostart_check)
        self.autostart_hint = QLabel("")
        self.autostart_hint.setProperty("typ", "caption")
        self.autostart_hint.setWordWrap(True)
        vbox.addWidget(self.autostart_hint)

        vbox.addSpacing(6)
        qr_title = QLabel("手机局域网链接二维码")
        qr_title.setProperty("typ", "sectionTitle")
        vbox.addWidget(qr_title)
        self.service_qr_label = QLabel("正在生成二维码…")
        self.service_qr_label.setAlignment(Qt.AlignCenter)
        self.service_qr_label.setFixedSize(SERVICE_QR_BOX, SERVICE_QR_BOX)
        self.service_qr_label.setStyleSheet(
            "QLabel { background-color: %s; border: 1px solid %s; border-radius: %dpx;"
            " color: %s; font-size: %dpx; }"
            % (T.COLOR_CARD, T.COLOR_SEPARATOR, T.RADIUS_INPUT,
               T.COLOR_TEXT_SECONDARY, T.FONT_CAPTION)
        )
        vbox.addWidget(self.service_qr_label)
        self.service_qr_hint = QLabel("手机连接与本电脑相同的 Wi-Fi 后，用相机或浏览器扫一扫即可直接打开系统。")
        self.service_qr_hint.setProperty("typ", "caption")
        self.service_qr_hint.setWordWrap(True)
        vbox.addWidget(self.service_qr_hint)
        vbox.addStretch(1)
        self.tabs.addTab(page, "当前服务链接")

    # ---------------- 数据加载 ----------------

    def _on_tab_changed(self, index):
        if self.tabs.tabText(index) == "操作日志":
            self._refresh_logs()

    def refresh(self):
        self._refresh_standards()
        self._refresh_products()
        self._refresh_customers()
        self._refresh_varieties()
        self._refresh_users()
        self._refresh_settings()
        self._refresh_logs()
        self._refresh_backups()
        self._refresh_service_links()

    def _refresh_standards(self):
        try:
            rows = self.api.get("/api/standards")
        except ApiError:
            rows = []
        self._standards = rows if isinstance(rows, list) else []
        self.standards_table.set_rows(self._standards)

    def _refresh_products(self):
        try:
            rows = self.api.get("/api/products", params={"include_inactive": 1})
        except ApiError:
            rows = []
        self._products = rows if isinstance(rows, list) else []
        self.products_table.set_rows(self._products)

    def _refresh_customers(self):
        try:
            rows = self.api.get("/api/customers", params={"include_inactive": 1})
        except ApiError:
            rows = []
        self._customers = rows if isinstance(rows, list) else []
        self.customers_table.set_rows(self._customers)

    def _refresh_varieties(self):
        try:
            rows = self.api.get("/api/raw-varieties", params={"include_inactive": 1})
        except ApiError:
            rows = []
        self._varieties = rows if isinstance(rows, list) else []
        self.varieties_table.set_rows(self._varieties)

    def _refresh_users(self):
        try:
            rows = self.api.get("/api/users")
        except ApiError:
            rows = []
        self._users = rows if isinstance(rows, list) else []
        self.users_table.set_rows(self._users)

    def _refresh_settings(self):
        try:
            self._settings = self.api.get("/api/settings") or {}
        except ApiError:
            self._settings = {}
        for key, edit in self.setting_edits.items():
            edit.setText(self._settings.get(key) or "")

    def _refresh_logs(self):
        params = {"limit": 500}
        username = self.log_user_edit.text().strip()
        action = self.log_action_edit.text().strip()
        start = self.log_start.date()
        end = self.log_end.date()
        if username:
            params["username"] = username
        if action:
            params["action"] = action
        if start > QDate(1900, 1, 1):
            params["start_date"] = start.toString("yyyy-MM-dd")
        if end > QDate(1900, 1, 1):
            params["end_date"] = end.toString("yyyy-MM-dd")
        try:
            rows = self.api.get("/api/logs", params=params)
        except ApiError:
            rows = []
        self._logs = rows if isinstance(rows, list) else []
        self.logs_table.set_rows(self._logs)

    def _refresh_backups(self):
        try:
            data = self.api.get("/api/admin/backups")
        except ApiError:
            data = {}
        self._db_info = data.get("db") or {}
        self._backups = data.get("backups") or []
        self.backups_table.set_rows(self._backups)
        db = self._db_info
        self.db_info_label.setText(
            "数据目录：%s　数据库大小：%s 字节　最近备份：%s" % (
                db.get("data_dir") or "-", db.get("db_size") or "-",
                db.get("last_backup") or "-")
        )

    def _refresh_service_links(self):
        self._refresh_service_urls()
        self._refresh_autostart_state()

    def _refresh_service_urls(self):
        local_url, lan_urls = _service_urls(getattr(self.api, "base_url", "") or "")
        self._service_local_url = local_url
        self.service_local_edit.setText(local_url)
        if lan_urls:
            self._service_lan_url = lan_urls[0]
            self.service_lan_edit.setText(self._service_lan_url)
            self.btn_copy_lan.setEnabled(True)
        else:
            self._service_lan_url = ""
            self.service_lan_edit.setText("未检测到局域网地址，请检查本机网络连接")
            self.btn_copy_lan.setEnabled(False)
        self._update_service_qr(self._service_lan_url)

    def _update_service_qr(self, lan_url):
        if lan_url == self._service_qr_url:
            return
        self._service_qr_url = lan_url
        if not lan_url:
            self._service_qr_pixmap = None
            self.service_qr_label.setPixmap(QPixmap())
            self.service_qr_label.setText("未检测到局域网地址\n无法生成二维码")
            return
        try:
            pixmap = build_qr_pixmap(lan_url, SERVICE_QR_SIZE)
        except Exception as exc:
            self._service_qr_pixmap = None
            self.service_qr_label.setPixmap(QPixmap())
            self.service_qr_label.setText("二维码生成失败\n%s" % exc)
            return
        self._service_qr_pixmap = pixmap
        self.service_qr_label.setText("")
        self.service_qr_label.setPixmap(pixmap)

    def _refresh_autostart_state(self):
        try:
            enabled = autostart.is_autostart_enabled(autostart.build_autostart_command())
        except Exception:
            enabled = False
        try:
            manually_off = autostart.is_manually_disabled()
        except Exception:
            manually_off = False
        self.autostart_check.blockSignals(True)
        self.autostart_check.setChecked(bool(enabled))
        self.autostart_check.blockSignals(False)
        if enabled:
            hint = "已开启：登录 Windows 后自动在后台运行。"
        elif manually_off:
            hint = "已手动关闭：登录 Windows 后不会自动运行，勾选可重新开启。"
        else:
            hint = "未开启：需要手动启动程序。"
        self.autostart_hint.setText(hint)

    def _on_autostart_toggled(self, checked):
        ok, message = autostart.set_autostart_enabled(checked)
        if ok:
            self._refresh_autostart_state()
            return
        dialogs.error(self, "设置开机自启动失败：%s" % message)
        self.autostart_check.blockSignals(True)
        self.autostart_check.setChecked(not checked)
        self.autostart_check.blockSignals(False)
        self.autostart_hint.setText("设置失败：%s" % message)

    def _copy_service_link(self, edit, button):
        text = edit.text().strip()
        if not text or text.startswith("未检测到"):
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        original = button.text()
        button.setText("已复制")
        QTimer.singleShot(1200, lambda b=button, t=original: b.setText(t))

    # ---------------- 执行标准 ----------------

    def _standard_dialog(self, row=None):
        dlg = QDialog(self)
        dlg.setWindowTitle("编辑执行标准" if row else "新增执行标准")
        dlg.setMinimumWidth(440)
        form = QGridLayout(dlg)
        name_edit = QLineEdit((row or {}).get("name", ""))
        name_edit.setPlaceholderText("例如 GB/T19266-2024")
        grade_edit = QLineEdit((row or {}).get("quality_grade", ""))
        grade_edit.setPlaceholderText("例如 优质一等")
        form.addWidget(QLabel("执行标准"), 0, 0)
        form.addWidget(name_edit, 0, 1)
        form.addWidget(QLabel("质量等级"), 1, 0)
        form.addWidget(grade_edit, 1, 1)
        if row:
            warn_label = QLabel("修改执行标准或质量等级会同步更新产品资料、生产记录、成品库存、出厂检验报告、出库单和销售记录。")
            warn_label.setWordWrap(True)
            form.addWidget(warn_label, 2, 0, 1, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 3 if row else 2, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return None
        name = name_edit.text().strip()
        if not name:
            dialogs.error(self, "请填写执行标准")
            return None
        return {"name": name, "quality_grade": grade_edit.text().strip()}

    def _add_standard_dialog(self):
        values = self._standard_dialog()
        if values is None:
            return
        try:
            self.api.post("/api/standards", values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._refresh_standards()
        self.data_changed.emit()
        dialogs.info(self, "执行标准已新增")

    def _edit_standard_dialog(self):
        row = self.standards_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择要编辑的执行标准")
            return
        values = self._standard_dialog(row)
        if values is None:
            return
        if values["name"] != (row.get("name") or ""):
            ok = dialogs.confirm(
                self,
                "执行标准和质量等级将从「%s / %s」更新为「%s / %s」，并同步更新所有产品、生产记录、库存、检验报告、出库单和销售记录。确定继续吗？"
                % (
                    row.get("name") or "",
                    row.get("quality_grade") or "",
                    values["name"],
                    values.get("quality_grade") or "",
                ),
                "全局修改执行标准",
            )
            if not ok:
                return
        try:
            result = self.api.put("/api/standards/%d" % row["id"], values) or {}
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._refresh_standards()
        self._refresh_products()
        self.data_changed.emit()
        updated = result.get("updated") if isinstance(result, dict) else None
        total = sum(int(v or 0) for v in (updated or {}).values())
        if total > 0:
            dialogs.info(self, "执行标准已全局更新，共同步 %d 条记录" % total)
        else:
            dialogs.info(self, "执行标准已更新")

    # ---------------- 产品 ----------------

    def add_product(self, values):
        result = self.api.post("/api/products", values)
        self._refresh_products()
        self.data_changed.emit()
        return result

    def add_product_batch(self, values):
        result = self.api.post("/api/products/batch", values)
        self._refresh_products()
        self.data_changed.emit()
        return result

    def update_product(self, pid, values):
        result = self.api.put("/api/products/%d" % pid, values)
        self._refresh_products()
        self.data_changed.emit()
        return result

    def _add_product_dialog(self):
        values = self._product_dialog(None)
        if values is None:
            return
        try:
            self.add_product_batch(values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "产品已新增（共 %d 个重量）" % len(values.get("spec_kg_list") or []))

    def _edit_product_dialog(self):
        row = self.products_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择要编辑的产品")
            return
        values = self._product_dialog(row)
        if values is None:
            return
        try:
            self.update_product(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "产品已更新")

    def _product_dialog(self, row):
        is_add = row is None
        dlg = QDialog(self)
        dlg.setWindowTitle("产品资料")
        form = QGridLayout(dlg)
        name_edit = QLineEdit(row.get("name") if row else "")
        spec_edits = []
        spec_edit = None
        weights_wrap = None
        add_weight_btn = None

        if is_add:
            weights_wrap = QWidget(dlg)
            weights_layout = QVBoxLayout(weights_wrap)
            weights_layout.setContentsMargins(0, 0, 0, 0)
            weights_layout.setSpacing(6)

            def _new_weight_edit():
                edit = QLineEdit()
                edit.setPlaceholderText("填写重量，留空不录入")
                return edit

            spec_edits.append(_new_weight_edit())
            weights_layout.addWidget(spec_edits[0])
            add_weight_btn = QPushButton("添加重量（最多 %d 次）" % MAX_PRODUCT_WEIGHT_ADDS)

            def _add_weight_row():
                if len(spec_edits) >= MAX_PRODUCT_WEIGHTS:
                    return
                edit = _new_weight_edit()
                spec_edits.append(edit)
                weights_layout.insertWidget(weights_layout.count() - 1, edit)
                if len(spec_edits) >= MAX_PRODUCT_WEIGHTS:
                    add_weight_btn.setEnabled(False)
                    add_weight_btn.setText("已达上限（共 %d 个重量）" % MAX_PRODUCT_WEIGHTS)

            add_weight_btn.clicked.connect(_add_weight_row)
            weights_layout.addWidget(add_weight_btn, 0, Qt.AlignLeft)
        else:
            spec_edit = QLineEdit(str(row.get("spec_kg") if row else ""))

        standard_combo = QComboBox()
        standard_names = [
            s.get("name") for s in (self._standards or [])
            if isinstance(s, dict) and s.get("name")
        ]
        if not standard_names:
            standard_names = ["GB/T19266-2024", "GB/T1354-2018"]
        standard_combo.addItems(standard_names)
        current_standard = (row.get("standard") if row else "") or standard_names[0]
        if standard_combo.findText(current_standard) < 0:
            matched = None
            for name in standard_names:
                if _grade_for_standard(self._standards, name) and (
                    ("19266" in current_standard and "19266" in name)
                    or ("1354" in current_standard and "1354" in name)
                ):
                    matched = name
                    break
            if matched:
                current_standard = matched
            else:
                standard_combo.addItem(current_standard)
        standard_combo.setCurrentText(current_standard)
        eagle_check = QCheckBox("使用鹰标")
        eagle_check.setChecked(bool(row.get("eagle_mark")) if row else False)
        grade_edit = QLineEdit()
        grade_edit.setReadOnly(True)
        grade_edit.setToolTip("质量等级跟随执行标准，在系统管理→执行标准统一维护")

        def _sync_grade(*_args):
            grade_edit.setText(
                _grade_for_standard(
                    self._standards,
                    standard_combo.currentText(),
                    (row or {}).get("quality_grade") or DEFAULT_QUALITY_GRADE,
                )
            )

        standard_combo.currentTextChanged.connect(_sync_grade)
        _sync_grade()
        active_check = QCheckBox("启用")
        active_check.setChecked(bool(row.get("active")) if row else True)
        form.addWidget(QLabel("产品名称"), 0, 0)
        form.addWidget(name_edit, 0, 1)
        if is_add:
            form.addWidget(QLabel("规格(kg)"), 1, 0, Qt.AlignTop)
            form.addWidget(weights_wrap, 1, 1)
        else:
            form.addWidget(QLabel("规格(kg)"), 1, 0)
            form.addWidget(spec_edit, 1, 1)
        form.addWidget(QLabel("执行标准"), 2, 0)
        form.addWidget(standard_combo, 2, 1)
        form.addWidget(QLabel("质量等级"), 3, 0)
        form.addWidget(grade_edit, 3, 1)
        form.addWidget(eagle_check, 4, 0)
        form.addWidget(active_check, 4, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 5, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return None
        values = {
            "name": name_edit.text().strip(),
            "standard": standard_combo.currentText(),
            "eagle_mark": eagle_check.isChecked(),
            "quality_grade": grade_edit.text().strip() or DEFAULT_QUALITY_GRADE,
            "active": active_check.isChecked(),
        }
        if not values["name"]:
            dialogs.error(self, "请填写产品名称")
            return None
        if is_add:
            try:
                values["spec_kg_list"] = _parse_product_spec_texts([e.text() for e in spec_edits])
            except ValueError as exc:
                dialogs.error(self, str(exc))
                return None
            return values
        try:
            values["spec_kg"] = float(spec_edit.text().strip())
        except ValueError:
            dialogs.error(self, "规格必须是数字")
            return None
        return values

    def _toggle_product(self):
        row = self.products_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择产品")
            return
        values = dict(row)
        values["active"] = not bool(row.get("active"))
        try:
            self.update_product(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)

    # ---------------- 客户 ----------------

    def add_customer(self, values):
        result = self.api.post("/api/customers", values)
        self._refresh_customers()
        self.data_changed.emit()
        return result

    def update_customer(self, customer_id, values):
        result = self.api.put("/api/customers/%d" % customer_id, values)
        self._refresh_customers()
        self.data_changed.emit()
        return result

    def _add_customer_dialog(self):
        values = self._customer_dialog(None)
        if values is None:
            return
        try:
            self.add_customer(values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "客户已新增")

    def _edit_customer_dialog(self):
        row = self.customers_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择要编辑的客户")
            return
        values = self._customer_dialog(row)
        if values is None:
            return
        try:
            self.update_customer(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "客户资料已更新")

    def _customer_dialog(self, row):
        dlg = QDialog(self)
        dlg.setWindowTitle("编辑客户" if row else "新增客户")
        form = QGridLayout(dlg)
        name_edit = QLineEdit((row or {}).get("name") or "")
        region_edit = QLineEdit((row or {}).get("sales_region") or "")
        contact_edit = QLineEdit((row or {}).get("contact") or "")
        phone_edit = QLineEdit((row or {}).get("phone") or "")
        address_edit = QLineEdit((row or {}).get("address") or "")
        remark_edit = QLineEdit((row or {}).get("remark") or "")
        active_check = QCheckBox("启用")
        active_check.setChecked(bool(row.get("active")) if row else True)
        form.addWidget(QLabel("客户名称 *"), 0, 0)
        form.addWidget(name_edit, 0, 1)
        form.addWidget(QLabel("销售地区 *"), 1, 0)
        form.addWidget(region_edit, 1, 1)
        form.addWidget(QLabel("联系人"), 2, 0)
        form.addWidget(contact_edit, 2, 1)
        form.addWidget(QLabel("电话"), 3, 0)
        form.addWidget(phone_edit, 3, 1)
        form.addWidget(QLabel("地址"), 4, 0)
        form.addWidget(address_edit, 4, 1)
        form.addWidget(QLabel("备注"), 5, 0)
        form.addWidget(remark_edit, 5, 1)
        form.addWidget(QLabel("状态"), 6, 0)
        form.addWidget(active_check, 6, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 7, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return None
        values = {
            "name": name_edit.text().strip(),
            "sales_region": region_edit.text().strip(),
            "contact": contact_edit.text().strip(),
            "phone": phone_edit.text().strip(),
            "address": address_edit.text().strip(),
            "remark": remark_edit.text().strip(),
            "active": active_check.isChecked(),
        }
        if not values["name"]:
            dialogs.error(self, "请填写客户名称")
            return None
        if not values["sales_region"]:
            dialogs.error(self, "请填写销售地区")
            return None
        return values

    def _toggle_customer(self):
        row = self.customers_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择客户")
            return
        values = {
            "name": row.get("name") or "",
            "sales_region": row.get("sales_region") or "",
            "contact": row.get("contact") or "",
            "phone": row.get("phone") or "",
            "address": row.get("address") or "",
            "remark": row.get("remark") or "",
            "active": not bool(row.get("active")),
        }
        try:
            self.update_customer(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)

    # ---------------- 原粮品种 ----------------

    def update_variety(self, vid, values):
        result = self.api.put("/api/raw-varieties/%d" % vid, values)
        self._refresh_varieties()
        self.data_changed.emit()
        return result

    def _add_variety_dialog(self):
        values = self._variety_dialog(None)
        if values is None:
            return
        try:
            self.api.post("/api/raw-varieties", values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._refresh_varieties()
        self.data_changed.emit()
        dialogs.info(self, "品种已新增")

    def _edit_variety_dialog(self):
        row = self.varieties_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择品种")
            return
        values = self._variety_dialog(row)
        if values is None:
            return
        try:
            self.update_variety(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "品种已更新")

    def _variety_dialog(self, row):
        dlg = QDialog(self)
        dlg.setWindowTitle("原粮品种")
        form = QGridLayout(dlg)
        name_edit = QLineEdit(row.get("name") if row else "")
        rate_edit = QLineEdit(str(row.get("yield_rate") if row else ""))
        active_check = QCheckBox("启用")
        active_check.setChecked(bool(row.get("active")) if row else True)
        form.addWidget(QLabel("品种名称"), 0, 0)
        form.addWidget(name_edit, 0, 1)
        form.addWidget(QLabel("出米率（0~1）"), 1, 0)
        form.addWidget(rate_edit, 1, 1)
        form.addWidget(active_check, 2, 0)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 3, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return None
        try:
            yield_rate = float(rate_edit.text().strip())
        except ValueError:
            dialogs.error(self, "出米率必须是数字")
            return None
        if not (0 < yield_rate <= 1):
            dialogs.error(self, "出米率需在 0 到 1 之间")
            return None
        values = {
            "name": name_edit.text().strip(),
            "yield_rate": yield_rate,
            "active": active_check.isChecked(),
        }
        if not values["name"]:
            dialogs.error(self, "请填写品种名称")
            return None
        return values

    def _toggle_variety(self):
        row = self.varieties_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择品种")
            return
        values = dict(row)
        values["active"] = not bool(row.get("active"))
        try:
            self.update_variety(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)

    # ---------------- 用户 ----------------

    def update_user(self, uid, values):
        result = self.api.put("/api/users/%d" % uid, values)
        self._refresh_users()
        return result

    def _add_user_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("新增用户")
        form = QGridLayout(dlg)
        name_edit = QLineEdit()
        display_edit = QLineEdit()
        pwd_edit = QLineEdit()
        pwd_edit.setEchoMode(QLineEdit.Password)
        role_combo = QComboBox()
        role_combo.addItems(["管理员", "生产员", "出库员", "入库员"])
        form.addWidget(QLabel("账号"), 0, 0)
        form.addWidget(name_edit, 0, 1)
        form.addWidget(QLabel("姓名"), 1, 0)
        form.addWidget(display_edit, 1, 1)
        form.addWidget(QLabel("初始密码"), 2, 0)
        form.addWidget(pwd_edit, 2, 1)
        form.addWidget(QLabel("角色"), 3, 0)
        form.addWidget(role_combo, 3, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 4, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return
        username = name_edit.text().strip()
        password = pwd_edit.text()
        if not username:
            dialogs.error(self, "请填写账号")
            return
        if len(password) < 6:
            dialogs.error(self, "密码至少 6 位")
            return
        try:
            self.api.post("/api/users", {
                "username": username,
                "display_name": display_edit.text().strip(),
                "password": password,
                "role": role_combo.currentText(),
            })
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        self._refresh_users()
        dialogs.info(self, "用户已新增")

    def _edit_user_dialog(self):
        row = self.users_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择用户")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("编辑用户")
        form = QGridLayout(dlg)
        display_edit = QLineEdit(row.get("display_name") or "")
        role_combo = QComboBox()
        role_combo.addItems(["管理员", "生产员", "出库员", "入库员"])
        role_combo.setCurrentText(row.get("role") or "出库员")
        enabled_check = QCheckBox("启用")
        enabled_check.setChecked(bool(row.get("enabled")))
        form.addWidget(QLabel("账号"), 0, 0)
        form.addWidget(QLabel(row.get("username") or ""), 0, 1)
        form.addWidget(QLabel("姓名"), 1, 0)
        form.addWidget(display_edit, 1, 1)
        form.addWidget(QLabel("角色"), 2, 0)
        form.addWidget(role_combo, 2, 1)
        form.addWidget(enabled_check, 3, 0)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addWidget(buttons, 4, 0, 1, 2)
        if dlg.exec_() != QDialog.Accepted:
            return
        values = {
            "display_name": display_edit.text().strip(),
            "role": role_combo.currentText(),
            "enabled": enabled_check.isChecked(),
        }
        try:
            self.update_user(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "用户已更新")

    def _toggle_user(self):
        row = self.users_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择用户")
            return
        values = {
            "display_name": row.get("display_name") or "",
            "role": row.get("role") or "出库员",
            "enabled": not bool(row.get("enabled")),
        }
        try:
            self.update_user(row["id"], values)
        except ApiError as exc:
            dialogs.error(self, exc.message)

    def _reset_password(self):
        row = self.users_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择用户")
            return
        password = dialogs.prompt_text(self, "新密码（至少 6 位）", "重置密码")
        if password is None:
            return
        if len(password) < 6:
            dialogs.error(self, "密码至少 6 位")
            return
        try:
            self.api.post("/api/users/%d/reset-password" % row["id"], {"new_password": password})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "密码已重置")

    # ---------------- 系统配置 ----------------

    def save_settings(self, values):
        result = self.api.put("/api/settings", values)
        self._refresh_settings()
        return result

    def _save_settings(self):
        values = {}
        for key, edit in self.setting_edits.items():
            values[key] = edit.text().strip()
        try:
            self.save_settings(values)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "系统设置已保存")

    # ---------------- 日志导出 ----------------

    def export_logs_to(self, path):
        rows = self._logs
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["时间", "账号", "角色", "操作", "详情"])
            for row in rows:
                writer.writerow([
                    row.get("ts") or "", row.get("username") or "",
                    row.get("role") or "", row.get("action") or "",
                    row.get("detail") or "",
                ])
        return {"path": path, "size": os.path.getsize(path)}

    def _export_logs(self):
        path = dialogs.choose_save_path(
            self, "操作日志.csv", "CSV 文件 (*.csv);;所有文件 (*.*)")
        if not path:
            return
        try:
            result = self.export_logs_to(path)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "日志已导出：%s（%d 字节）" % (result["path"], result["size"]))

    # ---------------- 备份恢复 ----------------

    def create_backup(self):
        try:
            result = self.api.post("/api/admin/backup", {})
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return None
        self._refresh_backups()
        dialogs.info(self, "备份完成：%s" % result.get("file", ""))
        return result

    def restore_selected(self, filename):
        result = self.api.post("/api/admin/restore", {"file": filename})
        self._refresh_backups()
        if result and result.get("relogin_required"):
            self.relogin_required.emit()
        return result

    def _restore_selected_dialog(self):
        row = self.backups_table.selected_row()
        if row is None:
            dialogs.warn(self, "请先选择要恢复的备份文件")
            return
        filename = row.get("name")
        if not dialogs.confirm(
            self,
            "恢复备份将覆盖当前数据库，系统会先自动备份当前数据。\n确认恢复 %s？" % filename,
            "恢复备份确认",
        ):
            return
        try:
            result = self.restore_selected(filename)
        except ApiError as exc:
            dialogs.error(self, exc.message)
            return
        dialogs.info(self, "备份已恢复：%s，请重新登录" % (result.get("restored") or filename))
