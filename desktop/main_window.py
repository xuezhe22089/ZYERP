# -*- coding: utf-8 -*-
"""主窗口：左侧导航 + 页面头部 + 工具条 + 中间页面 + 可选右侧提示栏 + 底部标签 + 状态栏。

界面风格：方案 A 清爽风（参数全部来自 desktop/theme.py）。
权限：管理员查看全部模块；生产员仅生产记录；出库员仅出库单；入库员仅原粮入库。
"""

import datetime
import importlib

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QLabel,
    QLineEdit, QStackedWidget, QTabWidget, QStatusBar, QMenu, QAction,
    QMessageBox, QInputDialog, QToolButton, QFrame, QSizePolicy,
)

from . import theme as T
from .api_client import ApiError
from .widgets import dialogs
from .widgets.base_page import BasePage

# 模块键 -> (页面模块文件, 页面类名)
PAGE_CLASSES = {
    "dashboard": ("home_page", "HomePage"),
    "inbound": ("inbound_page", "InboundPage"),
    "production": ("production_page", "ProductionPage"),
    "outbound": ("outbound_page", "OutboundPage"),
    "inspection": ("inspection_page", "InspectionPage"),
    "inventory": ("inventory_page", "InventoryPage"),
    "reports": ("reports_page", "ReportsPage"),
    "settings": ("settings_page", "SettingsPage"),
}

_WEEKDAYS = "一二三四五六日"


class MainWindow(QMainWindow):
    MODULES = [
        ("dashboard", "工作台"),
        ("inbound", "原粮入库"),
        ("production", "生产管理"),
        ("outbound", "出库销售"),
        ("inspection", "出厂检验中心"),
        ("inventory", "库存查询"),
        ("reports", "报表导出"),
        ("settings", "系统管理"),
    ]
    # 工作台仅管理员可见；非管理员按角色只显示对应业务模块
    ROLE_MODULES = {
        "管理员": ["dashboard", "inbound", "production", "outbound", "inspection",
                   "inventory", "reports", "settings"],
        "生产员": ["production"],
        "出库员": ["outbound"],
        "入库员": ["inbound"],
    }
    # 登录后默认进入的模块
    DEFAULT_MODULES = {
        "管理员": "dashboard",
        "生产员": "production",
        "出库员": "outbound",
        "入库员": "inbound",
    }
    DATA_DEPENDENTS = {
        "settings": ("production", "inbound", "outbound", "inspection", "inventory"),
        "inbound": ("production", "inventory", "inspection"),
        "production": ("outbound", "inventory", "inspection"),
        "outbound": ("inventory", "reports"),
    }

    def __init__(self, api, parent=None):
        super(MainWindow, self).__init__(parent)
        self.api = api
        self.pages = {}
        self.current_key = None
        self._last_tab = {}
        self._nav_buttons = {}
        self.stop_backend = None
        self._panel_collapsed = True
        self._dirty_pages = set()
        self._hide_to_tray = False
        self._allow_close = False
        self.notify_hidden = None
        self.relogin_callback = None
        self.quit_callback = None

        user = self.api.user or {}
        self.role = user.get("role", "管理员")
        if self.role not in self.ROLE_MODULES:
            self.role = "管理员"
        self._visible_keys = list(self.ROLE_MODULES[self.role])

        self.setWindowTitle("志盈米业 ERP")
        from desktop.app_identity import set_widget_icon
        set_widget_icon(self)
        self.resize(T.WINDOW_WIDTH, T.WINDOW_HEIGHT)
        self.setMinimumSize(T.WINDOW_MIN_WIDTH, T.WINDOW_MIN_HEIGHT)

        self._build_ui()
        self._build_shortcuts()
        self._build_status_timer()

        start_key = self.DEFAULT_MODULES.get(self.role) or (self._visible_keys[0] if self._visible_keys else None)
        if start_key and start_key in self._visible_keys:
            self.switch_module(start_key, force=True)
        elif self._visible_keys:
            self.switch_module(self._visible_keys[0], force=True)

    # ---------------- UI 构建 ----------------

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("PageRoot")
        self.setCentralWidget(root)
        main_h = QHBoxLayout(root)
        main_h.setContentsMargins(0, 0, 0, 0)
        main_h.setSpacing(0)

        main_h.addWidget(self._build_sidebar())
        main_h.addWidget(self._build_body(), 1)

        # 状态栏
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_user = QLabel("")
        self.status_service = QLabel("服务: 未知")
        self.status_data = QLabel("数据目录: -")
        self.status_backup = QLabel("最近备份: -")
        self.status_bar.addWidget(self.status_user)
        self.status_bar.addPermanentWidget(self.status_service)
        self.status_bar.addPermanentWidget(self.status_data)
        self.status_bar.addPermanentWidget(self.status_backup)
        self._refresh_status_user()

    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(T.WIDTH_SIDEBAR)
        self.nav_container = sidebar
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(T.SPACE_LG, T.SPACE_LG, T.SPACE_LG, T.SPACE_LG)
        layout.setSpacing(T.SPACE_XL)

        # 品牌
        brand_box = QVBoxLayout()
        brand_box.setContentsMargins(0, 0, 0, 0)
        brand_box.setSpacing(T.SPACE_XS)
        brand_name = QLabel("志盈米业")
        brand_name.setProperty("typ", "brand")
        brand_sub = QLabel("进销存 ERP")
        brand_sub.setProperty("typ", "brandSub")
        brand_box.addWidget(brand_name)
        brand_box.addWidget(brand_sub)
        layout.addLayout(brand_box)

        # 导航
        nav_title = QLabel("工作区")
        nav_title.setProperty("typ", "groupTitle")
        layout.addWidget(nav_title)

        nav_box = QVBoxLayout()
        nav_box.setContentsMargins(0, 0, 0, 0)
        nav_box.setSpacing(T.SPACE_XS)
        self._nav_buttons = {}
        for key, title in self.MODULES:
            if key not in self._visible_keys:
                continue
            btn = QPushButton(title)
            btn.setProperty("btnRole", "nav")
            btn.setProperty("selected", "false")
            btn.setFixedHeight(T.HEIGHT_LIST_ROW)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _=False, k=key: self._on_nav_clicked(k))
            nav_box.addWidget(btn)
            self._nav_buttons[key] = btn
        layout.addLayout(nav_box)
        layout.addStretch(1)

        sep = QFrame()
        sep.setProperty("separator", "true")
        sep.setFixedHeight(T.HEIGHT_SEPARATOR)
        layout.addWidget(sep)

        # 底部用户信息
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(T.SPACE_SM)
        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or "未登录"
        avatar = QLabel(name[:1] if name else "?")
        avatar.setProperty("typ", "avatar")
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setFixedSize(T.HEIGHT_AVATAR, T.HEIGHT_AVATAR)
        footer.addWidget(avatar)

        user_box = QVBoxLayout()
        user_box.setContentsMargins(0, 0, 0, 0)
        user_box.setSpacing(0)
        name_label = QLabel(name)
        name_label.setProperty("typ", "bodyStrong")
        role_label = QLabel(self.role)
        role_label.setProperty("typ", "caption")
        user_box.addWidget(name_label)
        user_box.addWidget(role_label)
        footer.addLayout(user_box, 1)

        logout_btn = QPushButton("退出")
        logout_btn.setProperty("btnRole", "ghost")
        logout_btn.setCursor(Qt.PointingHandCursor)
        logout_btn.clicked.connect(self._logout)
        footer.addWidget(logout_btn, 0, Qt.AlignVCenter)
        layout.addLayout(footer)
        return sidebar

    def _build_body(self):
        body = QWidget()
        body.setObjectName("BodyRoot")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.body_root = body

        # 页面头部：大标题 + 副标题 + 搜索 + 用户菜单
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_SM)
        header_layout.setSpacing(T.SPACE_MD)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(T.SPACE_XS)
        self.page_title_label = QLabel("工作台")
        self.page_title_label.setProperty("typ", "pageTitle")
        self.page_subtitle_label = QLabel("")
        self.page_subtitle_label.setProperty("typ", "caption")
        self.module_title = self.page_title_label  # 兼容旧属性名
        title_box.addWidget(self.page_title_label)
        title_box.addWidget(self.page_subtitle_label)
        header_layout.addLayout(title_box)
        header_layout.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setProperty("role", "search")
        self.search_edit.setPlaceholderText("搜索单号 / 批次 / 客户 / 产品")
        self.search_edit.setFixedWidth(T.WIDTH_SEARCH)
        self.search_edit.setFixedHeight(T.HEIGHT_SEARCH_INPUT)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self.on_global_search)
        header_layout.addWidget(self.search_edit, 0, Qt.AlignVCenter)

        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or "用户"
        self.user_button = QToolButton()
        self.user_button.setText("%s ▾" % name)
        self.user_button.setPopupMode(QToolButton.InstantPopup)
        self.user_button.setCursor(Qt.PointingHandCursor)
        menu = QMenu(self.user_button)
        act_password = QAction("修改密码", menu)
        act_password.triggered.connect(self._change_password)
        act_switch = QAction("切换账号", menu)
        act_switch.triggered.connect(self._switch_account)
        act_logout = QAction("退出登录", menu)
        act_logout.triggered.connect(self._logout)
        act_quit = QAction("完全退出程序", menu)
        act_quit.triggered.connect(self._quit_application)
        menu.addAction(act_password)
        menu.addAction(act_switch)
        menu.addAction(act_logout)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.user_button.setMenu(menu)
        header_layout.addWidget(self.user_button, 0, Qt.AlignVCenter)
        body_layout.addWidget(header)

        # 工具条：保存 / 打印预览 / 导出 / 刷新 + 页面私有按钮
        self.toolbar_widget = QWidget()
        toolbar_layout = QHBoxLayout(self.toolbar_widget)
        toolbar_layout.setContentsMargins(T.SPACE_PAGE_X, 0, T.SPACE_PAGE_X, T.SPACE_SM)
        toolbar_layout.setSpacing(T.SPACE_SM)

        def _ghost(text, slot, shortcut):
            btn = QPushButton(text)
            btn.setProperty("btnRole", "ghost")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setShortcut(shortcut)
            btn.clicked.connect(slot)
            return btn

        self.save_button = _ghost("保存", self.on_save, "Ctrl+S")
        self.print_button = _ghost("打印预览", self.on_print_preview, "Ctrl+P")
        self.export_button = _ghost("导出", self.on_export, "Ctrl+E")
        self.refresh_button = _ghost("刷新", self.on_refresh, "F5")
        toolbar_layout.addWidget(self.save_button)
        toolbar_layout.addWidget(self.print_button)
        toolbar_layout.addWidget(self.export_button)
        toolbar_layout.addWidget(self.refresh_button)

        self.page_buttons_layout = QHBoxLayout()
        self.page_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.page_buttons_layout.setSpacing(T.SPACE_SM)
        toolbar_layout.addLayout(self.page_buttons_layout)
        toolbar_layout.addStretch(1)
        body_layout.addWidget(self.toolbar_widget)

        # 内容区 + 右侧提示栏
        content_h = QHBoxLayout()
        content_h.setContentsMargins(0, 0, 0, 0)
        content_h.setSpacing(T.SPACE_MD)

        self.stack = QStackedWidget()
        content_h.addWidget(self.stack, 1)

        self.panel_container = QWidget()
        self.panel_container.setFixedWidth(T.WIDTH_RIGHT_COLLAPSED)
        panel_layout = QVBoxLayout(self.panel_container)
        panel_layout.setContentsMargins(5, 0, 5, T.SPACE_MD)
        panel_layout.setSpacing(T.SPACE_SM)
        self.panel_toggle = QPushButton("◂")
        self.panel_toggle.setProperty("btnRole", "ghost")
        self.panel_toggle.setFixedSize(30, 30)
        self.panel_toggle.setStyleSheet("padding: 0px;")
        self.panel_toggle.setToolTip("展开参考栏")
        self.panel_toggle.setCursor(Qt.PointingHandCursor)
        self.panel_toggle.clicked.connect(self._toggle_panel)
        panel_layout.addWidget(self.panel_toggle, 0, Qt.AlignRight)
        self.panel_body = QWidget()
        self.panel_body_layout = QVBoxLayout(self.panel_body)
        self.panel_body_layout.setContentsMargins(0, 0, 0, 0)
        self.panel_body_layout.setSpacing(0)
        panel_layout.addWidget(self.panel_body, 1)
        self.panel_body.setVisible(False)
        self.panel_container.setVisible(False)
        content_h.addWidget(self.panel_container)

        body_layout.addLayout(content_h, 4)

        # 底部标签栏（有底部标签的页面才显示）
        self.bottom_tabs_wrap = QWidget()
        tabs_wrap_layout = QHBoxLayout(self.bottom_tabs_wrap)
        tabs_wrap_layout.setContentsMargins(T.SPACE_PAGE_X, 0, T.SPACE_PAGE_X, T.SPACE_SM)
        tabs_wrap_layout.setSpacing(0)
        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.tabBar().setFixedHeight(34)
        tabs_wrap_layout.addWidget(self.bottom_tabs)
        self.bottom_tabs_wrap.setVisible(False)
        self.bottom_tabs_wrap.setMinimumHeight(220)
        body_layout.addWidget(self.bottom_tabs_wrap, 3)
        self._body_layout = body_layout
        self._bottom_stretch_idx = body_layout.indexOf(self.bottom_tabs_wrap)
        self._content_stretch_idx = self._bottom_stretch_idx - 1
        self._bottom_tab_conn = None
        return body

    # ---------------- 导航 ----------------

    def _on_nav_clicked(self, key):
        if key != self.current_key:
            self.switch_module(key)
        else:
            self._set_nav_selected(key)

    def _set_nav_selected(self, key):
        for k, btn in self._nav_buttons.items():
            btn.setProperty("selected", "true" if k == key else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _toggle_panel(self):
        self._panel_collapsed = not self._panel_collapsed
        self.panel_body.setVisible(not self._panel_collapsed)
        self.panel_toggle.setText("◂" if self._panel_collapsed else "▸")
        self.panel_toggle.setToolTip("展开参考栏" if self._panel_collapsed else "收起参考栏")
        self.panel_container.setFixedWidth(
            T.WIDTH_RIGHT_COLLAPSED if self._panel_collapsed else T.WIDTH_RIGHT_COLUMN
        )

    # ---------------- 模块切换 ----------------

    def _default_subtitle(self):
        now = datetime.datetime.now()
        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or ""
        role = user.get("role") or ""
        return "%d年%d月%d日 星期%s · %s %s" % (
            now.year, now.month, now.day, _WEEKDAYS[now.weekday()], role, name)

    def resizeEvent(self, event):
        super(MainWindow, self).resizeEvent(event)
        if (getattr(self, "current_key", None) == "production"
                and hasattr(self, "_body_layout")):
            self._apply_production_stretch()

    def _apply_production_stretch(self):
        """按生产表单自然高度分配上下区域，表单不截断、下方不留大片空白。"""
        body = self._body_layout.parentWidget()
        body_h = body.height() if body is not None else 0
        page = self.pages.get("production")
        form = getattr(page, "form_box", None) if page is not None else None
        form_h = form.sizeHint().height() if form is not None else 340
        if body_h > 0:
            top = min(max(form_h + 100, 350), max(body_h - 240, 300))
            bottom = max(body_h - top, 1)
        else:
            top, bottom = 360, 480
        self._body_layout.setStretch(self._content_stretch_idx, top)
        self._body_layout.setStretch(self._bottom_stretch_idx, bottom)

    def switch_module(self, key, force=False):
        if key not in PAGE_CLASSES:
            return False
        if key not in self._visible_keys:
            return False
        if key == self.current_key:
            return True

        # 未保存确认
        current = self.current_page()
        if current is not None and not force:
            try:
                if not self._is_placeholder(current) and self._call_page(current, "has_unsaved", False):
                    choice = self._ask_unsaved()
                    if choice == "cancel":
                        return False
                    if choice == "save":
                        current.on_save()
            except ApiError as exc:
                dialogs.error(self, exc.message)
                return False

        already_loaded = key in self.pages
        page = self._load_page(key)
        if not already_loaded:
            self._dirty_pages.discard(key)
        self.current_key = key
        self.stack.setCurrentWidget(page)
        if key == "production":
            self._apply_production_stretch()
        else:
            self._body_layout.setStretch(self._content_stretch_idx, 4)
            self._body_layout.setStretch(self._bottom_stretch_idx, 3)
        self._set_nav_selected(key)
        self._refresh_header(key, page)

        # 页面挂钩
        try:
            self._call_page(page, "on_show")
        except ApiError as exc:
            dialogs.error(self, exc.message)

        # 仅当依赖的数据发生变化（例如产品资料修改）时，切回缓存页面才刷新
        if already_loaded and key in self._dirty_pages and not self._is_placeholder(page):
            self._dirty_pages.discard(key)
            try:
                self._call_page(page, "refresh")
            except ApiError as exc:
                dialogs.error(self, exc.message)
            except Exception:
                pass

        self._rebuild_bottom_tabs(key)
        self._rebuild_right_panel(page)
        self._refresh_page_buttons(page)
        return True

    def _refresh_header(self, key, page):
        title = dict(self.MODULES).get(key, key)
        subtitle = self._default_subtitle()
        info = None
        if not self._is_placeholder(page):
            try:
                info = self._call_page(page, "header_info", None)
            except ApiError as exc:
                dialogs.error(self, exc.message)
        if isinstance(info, (tuple, list)) and len(info) == 2:
            title = str(info[0])
            subtitle = str(info[1])
        self.page_title_label.setText(title)
        self.page_subtitle_label.setText(subtitle)

    def _load_page(self, key):
        if key in self.pages:
            return self.pages[key]
        module_name, class_name = PAGE_CLASSES[key]
        placeholder = QLabel("页面加载中…")
        placeholder.setAlignment(Qt.AlignCenter)
        try:
            module = importlib.import_module("desktop.pages.%s" % module_name)
            page_cls = getattr(module, class_name)
            page = page_cls(self.api, self)
        except Exception as exc:  # 页面尚未实现或导入失败，占位不崩溃
            placeholder.setText("模块「%s」页面暂未就绪\n%s" % (dict(self.MODULES).get(key, key), exc))
            page = placeholder
        if page is not placeholder:
            layout = page.layout()
            if layout is not None:
                layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
            signal = getattr(page, "status_message", None)
            if signal is not None:
                signal.connect(self.set_status)
            data_signal = getattr(page, "data_changed", None)
            if data_signal is not None:
                try:
                    data_signal.connect(lambda k=key: self._on_page_data_changed(k))
                except Exception:
                    pass
            try:
                page.refresh()
            except ApiError as exc:
                self.set_status("页面刷新失败: %s" % exc.message)
            except Exception:
                pass
        self.pages[key] = page
        self.stack.addWidget(page)
        return page

    def _on_page_data_changed(self, source_key):
        """标记受影响的已加载页面，下次切回时刷新；不打断当前页面表单。"""
        for target in self.DATA_DEPENDENTS.get(source_key, ()):
            if target != source_key and target in self.pages and target != self.current_key:
                self._dirty_pages.add(target)

    def current_page(self):
        return self.pages.get(self.current_key)

    @staticmethod
    def _is_placeholder(page):
        return page is None or isinstance(page, QLabel)

    @staticmethod
    def _call_page(page, method_name, default=None):
        """安全调用页面方法，占位或缺方法返回 default。"""
        if page is None or isinstance(page, QLabel):
            return default
        method = getattr(page, method_name, None)
        if not callable(method):
            return default
        return method()

    @staticmethod
    def _page_supports(page, method_name):
        """页面是否真正重写了某个工具栏动作（BasePage 默认空实现不算）。"""
        if page is None or isinstance(page, QLabel):
            return False
        fn = getattr(type(page), method_name, None)
        base = getattr(BasePage, method_name, None)
        return fn is not None and fn is not base

    # ---------------- 页面挂钩刷新 ----------------

    def _rebuild_bottom_tabs(self, key):
        if self._bottom_tab_conn is not None:
            try:
                self.bottom_tabs.currentChanged.disconnect(self._bottom_tab_conn)
            except Exception:
                pass
            self._bottom_tab_conn = None
        self.bottom_tabs.blockSignals(True)
        self.bottom_tabs.clear()
        page = self.pages.get(key)
        tabs = []
        if not self._is_placeholder(page):
            try:
                tabs = self._call_page(page, "bottom_tabs", []) or []
            except ApiError as exc:
                dialogs.error(self, exc.message)
                tabs = []
        for title, widget in tabs:
            self.bottom_tabs.addTab(widget, title)
        if tabs:
            last = self._last_tab.get(key, 0)
            self.bottom_tabs.setCurrentIndex(min(last, len(tabs) - 1))
        self.bottom_tabs_wrap.setVisible(bool(tabs))
        self.bottom_tabs.blockSignals(False)
        if tabs:
            def _remember_tab(idx, tab_key=key):
                self._last_tab[tab_key] = idx

            self._bottom_tab_conn = _remember_tab
            self.bottom_tabs.currentChanged.connect(_remember_tab)

    def _rebuild_right_panel(self, page):
        while self.panel_body_layout.count():
            item = self.panel_body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        panel = None
        if not self._is_placeholder(page):
            try:
                panel = self._call_page(page, "right_panel_widget", None)
            except ApiError as exc:
                dialogs.error(self, exc.message)
                panel = None
        if panel is not None:
            self.panel_body_layout.addWidget(panel)
            # 右侧参考栏默认收起为窄条，需要时由用户点击箭头展开
            self._panel_collapsed = True
            self.panel_body.setVisible(False)
            self.panel_toggle.setText("◂")
            self.panel_toggle.setToolTip("展开参考栏")
            self.panel_container.setFixedWidth(T.WIDTH_RIGHT_COLLAPSED)
            self.panel_container.setVisible(True)
        else:
            self._panel_collapsed = True
            self.panel_body.setVisible(False)
            self.panel_toggle.setText("◂")
            self.panel_toggle.setToolTip("展开参考栏")
            self.panel_container.setFixedWidth(T.WIDTH_RIGHT_COLLAPSED)
            self.panel_container.setVisible(False)

    def _refresh_page_buttons(self, page):
        while self.page_buttons_layout.count():
            item = self.page_buttons_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        buttons = []
        if not self._is_placeholder(page):
            try:
                buttons = self._call_page(page, "toolbar_buttons", []) or []
            except ApiError as exc:
                dialogs.error(self, exc.message)
                buttons = []

        # 保存/打印预览/导出 仅页面实现时才显示；工作台（只读看板）不显示工具条按钮
        is_dashboard = (self.current_key == "dashboard")
        page_labels = set(label for label, _cb in buttons)
        show_save = self._page_supports(page, "on_save") and "保存" not in page_labels
        show_print = self._page_supports(page, "on_print_preview") and "打印预览" not in page_labels
        show_export = self._page_supports(page, "on_export") and "导出" not in page_labels
        show_refresh = (not self._is_placeholder(page)) and not is_dashboard
        self.save_button.setVisible(show_save)
        self.print_button.setVisible(show_print)
        self.export_button.setVisible(show_export)
        self.refresh_button.setVisible(show_refresh)
        for label, callback in buttons:
            btn = QPushButton(label)
            btn.setProperty("btnRole", "ghost")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(callback)
            self.page_buttons_layout.addWidget(btn)
        self.toolbar_widget.setVisible(
            show_save or show_print or show_export or show_refresh or bool(buttons)
        )

    # ---------------- 工具栏动作 ----------------

    def _page_call(self, method_name, action_name):
        page = self.current_page()
        if page is None or isinstance(page, QLabel):
            return
        method = getattr(page, method_name, None)
        if method is None:
            return
        try:
            method()
        except ApiError as exc:
            dialogs.error(self, "%s失败: %s" % (action_name, exc.message))
        except Exception as exc:
            dialogs.error(self, "%s失败: %s" % (action_name, exc))

    def on_save(self):
        self._page_call("on_save", "保存")

    def on_print_preview(self):
        self._page_call("on_print_preview", "打印预览")

    def on_export(self):
        self._page_call("on_export", "导出")

    def on_refresh(self):
        self._page_call("refresh", "刷新")
        page = self.current_page()
        if page is not None and not self._is_placeholder(page):
            self._refresh_header(self.current_key, page)

    def on_global_search(self):
        keyword = self.search_edit.text().strip()
        if not keyword:
            return
        page = self.current_page()
        if page is not None and not isinstance(page, QLabel):
            try:
                page.search(keyword)
            except ApiError as exc:
                dialogs.error(self, exc.message)
        self.open_trace(keyword)

    def open_trace(self, keyword):
        """切到库存查询并触发批次追溯搜索。"""
        if "inventory" not in self._visible_keys:
            return
        self.switch_module("inventory")
        page = self.pages.get("inventory")
        if page is not None and not isinstance(page, QLabel):
            search_global = getattr(page, "search_global", None)
            if callable(search_global):
                try:
                    search_global(keyword)
                except ApiError as exc:
                    dialogs.error(self, exc.message)

    # ---------------- 状态栏 ----------------

    def _refresh_status_user(self):
        user = self.api.user or {}
        name = user.get("display_name") or user.get("username") or "未登录"
        role = user.get("role", "")
        self.status_user.setText("当前用户: %s（%s）" % (name, role))

    def _build_status_timer(self):
        self._health_timer = QTimer(self)
        self._health_timer.timeout.connect(self.refresh_status)
        self._health_timer.start(60000)
        self.refresh_status()

    def refresh_status(self):
        try:
            health = self.api.get("/api/health") or {}
            db = health.get("db") or {}
            self.status_service.setText("服务: 运行中 :%s" % (self.api.base_url.split(":")[-1]))
            self.status_data.setText("数据目录: %s" % (db.get("data_dir") or "-"))
            self.status_backup.setText("最近备份: %s" % (db.get("last_backup") or "无"))
        except ApiError:
            self.status_service.setText("服务: 未连接")
        except Exception:
            self.status_service.setText("服务: 状态未知")

    def set_status(self, text):
        self.status_bar.showMessage(str(text))

    # ---------------- 用户菜单 ----------------

    def _change_password(self):
        old = QInputDialog.getText(self, "修改密码", "原密码:")
        if not old[1]:
            return
        new = QInputDialog.getText(self, "修改密码", "新密码（至少 6 位）:")
        if not new[1]:
            return
        try:
            self.api.post("/api/change-password", {"old_password": old[0], "new_password": new[0]})
            dialogs.info(self, "密码已修改")
        except ApiError as exc:
            dialogs.error(self, exc.message)

    def _switch_account(self):
        self._logout()

    def _logout(self):
        try:
            self.api.logout()
        except ApiError:
            pass
        if self.relogin_callback is not None:
            self.relogin_callback()
        else:
            self.close()

    def _quit_application(self):
        if self.quit_callback is not None:
            self.quit_callback()
        else:
            self._allow_close = True
            self.close()

    def _ask_unsaved(self):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("未保存内容")
        box.setText("当前页面有未保存的内容，是否先保存？")
        save_btn = box.addButton("保存", QMessageBox.AcceptRole)
        discard_btn = box.addButton("放弃", QMessageBox.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.RejectRole)
        box.exec_()
        clicked = box.clickedButton()
        if clicked == save_btn:
            return "save"
        if clicked == discard_btn:
            return "discard"
        return "cancel"

    # ---------------- 快捷键 ----------------

    def _build_shortcuts(self):
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence

        mappings = [
            ("Ctrl+S", self.on_save),
            ("Ctrl+P", self.on_print_preview),
            ("Ctrl+E", self.on_export),
            ("F5", self.on_refresh),
            ("Ctrl+F", lambda: self.search_edit.setFocus()),
            ("F1", lambda: self.search_edit.setFocus()),
        ]
        for seq, callback in mappings:
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(callback)

        visible_order = [k for k, _t in self.MODULES if k in self._visible_keys]
        for idx, key in enumerate(visible_order, start=1):
            sc = QShortcut(QKeySequence("Alt+%d" % idx), self)
            sc.activated.connect(lambda k=key: self.switch_module(k))

    # ---------------- 关闭 ----------------

    def closeEvent(self, event):
        if self._hide_to_tray and not self._allow_close:
            event.ignore()
            self.hide()
            if callable(self.notify_hidden):
                try:
                    self.notify_hidden()
                except Exception:
                    pass
            return
        super(MainWindow, self).closeEvent(event)
