# -*- coding: utf-8 -*-
"""全局主题：方案 A 克制清爽风（参考 ui_mockups/theme.py 与 mockup_v1.png）。

所有颜色、圆角、间距、高度、字号参数集中在这里，界面代码只引用常量。
不使用渐变、阴影、发光、彩色描边、玻璃拟态。
"""

import os
from string import Template

from PyQt5.QtGui import QColor, QFont, QFontDatabase, QPalette

# ----------------------------- 颜色 -----------------------------
COLOR_BG = "#F2F2F7"            # 页面底
COLOR_CARD = "#FFFFFF"          # 卡片
COLOR_PRIMARY = "#007AFF"       # 主色
COLOR_PRIMARY_HOVER = "#0066D6"
COLOR_PRIMARY_PRESSED = "#0055B3"
COLOR_TEXT = "#1C1C1E"          # 主文字
COLOR_TEXT_SECONDARY = "#8E8E93"  # 次文字
COLOR_SEPARATOR = "#E5E5EA"     # 分隔线
COLOR_ROW_ALT = "#FAFAFC"       # 表格隔行
COLOR_DANGER = "#FF3B30"        # 错误提示文字
COLOR_WHITE = "#FFFFFF"
COLOR_TRANSPARENT = "transparent"

# 兼容旧命名（外部代码可能引用）
PRIMARY = COLOR_PRIMARY
BG = COLOR_BG
BORDER = COLOR_SEPARATOR
FONT_FAMILY = "Microsoft YaHei"
FONT_SIZE = 15

ARROW_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "chevron_down.png")

# ----------------------------- 圆角 -----------------------------
RADIUS_CARD = 14
RADIUS_BUTTON = 12
RADIUS_INPUT = 10
RADIUS_CAPSULE = 999
RADIUS_AVATAR = 18

# ----------------------------- 间距 -----------------------------
SPACE_ZERO = 0
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 24
SPACE_2XL = 32
SPACE_PAGE_X = 16
SPACE_PAGE_Y = 16
SPACE_CARD_PADDING = 16
SPACE_CARD_GAP = 12
SPACE_GROUP_GAP = 24

# ----------------------------- 高度 -----------------------------
HEIGHT_PRIMARY_BUTTON = 50
HEIGHT_LIST_ROW = 44
HEIGHT_SECONDARY_BUTTON = 40
HEIGHT_SEARCH_INPUT = 40
HEIGHT_TAB_BAR = 49
HEIGHT_STAT_CARD = 112
HEIGHT_AVATAR = 36
HEIGHT_SEPARATOR = 1

# ----------------------------- 宽度 -----------------------------
WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 900
WINDOW_MIN_WIDTH = 1280
WINDOW_MIN_HEIGHT = 760
WIDTH_SIDEBAR = 220
WIDTH_RIGHT_COLUMN = 380
WIDTH_RIGHT_COLLAPSED = 40
WIDTH_SEARCH = 280
# 表单区最大宽度：表单控件按内容限宽，表格继续铺满可用宽度
WIDTH_FORM_MAX = 1120
WIDTH_FIELD_DATE = 150
WIDTH_FIELD_NUMBER = 140
WIDTH_FIELD_SHORT = 180
WIDTH_FIELD_TEXT = 260
WIDTH_FIELD_LONG = 360

# ----------------------------- 字号 -----------------------------
FONT_PAGE_TITLE = 28
FONT_GROUP_TITLE = 13
FONT_BODY = 15
FONT_CAPTION = 13
FONT_BRAND = 20
FONT_METRIC = 28
FONT_NAV = 15

FONT_CANDIDATES = ("PingFang SC", "Source Han Sans SC", "Microsoft YaHei")

QSS_TEMPLATE = Template("""
QWidget {
    font-family: "${FONT_FAMILY}";
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT};
    background-color: transparent;
}
QMainWindow, QDialog, QWidget#PageRoot, QWidget#BodyRoot {
    background-color: ${COLOR_BG};
}
QDialog#LoginDialog {
    background-color: ${COLOR_CARD};
}
QFrame#Sidebar {
    background-color: ${COLOR_CARD};
    border: none;
    border-right: 1px solid ${COLOR_SEPARATOR};
}
QFrame[card="true"] {
    background-color: ${COLOR_CARD};
    border: none;
    border-radius: ${RADIUS_CARD}px;
}
QFrame#RightPanel {
    background-color: ${COLOR_CARD};
    border: none;
    border-radius: ${RADIUS_CARD}px;
}
QFrame[separator="true"] {
    background-color: ${COLOR_SEPARATOR};
    border: none;
    min-height: ${HEIGHT_SEPARATOR}px;
    max-height: ${HEIGHT_SEPARATOR}px;
}
QFrame[verticalSeparator="true"] {
    background-color: ${COLOR_SEPARATOR};
    border: none;
    min-width: ${HEIGHT_SEPARATOR}px;
    max-width: ${HEIGHT_SEPARATOR}px;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

/* ----------------------------- 文字 ----------------------------- */
QLabel {
    background-color: transparent;
    border: none;
    color: ${COLOR_TEXT};
    font-size: ${FONT_BODY}px;
}
QLabel[typ="pageTitle"], QLabel[title="true"] {
    font-size: ${FONT_PAGE_TITLE}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="brand"] {
    font-size: ${FONT_BRAND}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="brandSub"], QLabel[subtitle="true"], QLabel[typ="caption"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="groupTitle"] {
    font-size: ${FONT_GROUP_TITLE}px;
    font-weight: 600;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="body"] {
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT};
}
QLabel[typ="bodyStrong"] {
    font-size: ${FONT_BODY}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="metric"] {
    font-size: ${FONT_METRIC}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="metricUnit"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="sectionTitle"] {
    font-size: ${FONT_BODY}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="error"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_DANGER};
}
QLabel[typ="avatar"] {
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
    color: ${COLOR_PRIMARY};
    background-color: ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_AVATAR}px;
}
QLabel[typ="empty"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT_SECONDARY};
}

/* ----------------------------- 按钮 ----------------------------- */
QPushButton {
    background-color: ${COLOR_CARD};
    color: ${COLOR_PRIMARY};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_BUTTON}px;
    padding: 6px 16px;
    min-height: 26px;
    font-size: ${FONT_BODY}px;
    font-weight: 600;
    outline: none;
}
QPushButton:hover {
    background-color: ${COLOR_BG};
}
QPushButton:pressed {
    background-color: ${COLOR_SEPARATOR};
}
QPushButton:disabled {
    background-color: ${COLOR_BG};
    color: ${COLOR_TEXT_SECONDARY};
    border-color: ${COLOR_SEPARATOR};
}
QPushButton:focus {
    border: 1px solid ${COLOR_TEXT_SECONDARY};
}
QPushButton[btnRole="primary"] {
    background-color: ${COLOR_PRIMARY};
    color: ${COLOR_WHITE};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_PRIMARY_BUTTON}px;
    max-height: ${HEIGHT_PRIMARY_BUTTON}px;
    padding: 0 20px;
    font-size: ${FONT_BODY}px;
    font-weight: 600;
}
QPushButton[btnRole="primary"]:hover {
    background-color: ${COLOR_PRIMARY_HOVER};
}
QPushButton[btnRole="primary"]:pressed {
    background-color: ${COLOR_PRIMARY_PRESSED};
}
QPushButton[btnRole="primary"]:disabled {
    background-color: ${COLOR_SEPARATOR};
    color: ${COLOR_TEXT_SECONDARY};
}
QPushButton[btnRole="ghost"], QPushButton[flat="true"] {
    background-color: transparent;
    color: ${COLOR_PRIMARY};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
    padding: 4px 12px;
    min-height: 28px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QPushButton[btnRole="ghost"]:hover, QPushButton[flat="true"]:hover {
    background-color: ${COLOR_BG};
}
QPushButton[btnRole="ghost"]:pressed, QPushButton[flat="true"]:pressed {
    background-color: ${COLOR_SEPARATOR};
}
QPushButton[btnRole="ghost"]:disabled, QPushButton[flat="true"]:disabled {
    color: ${COLOR_TEXT_SECONDARY};
    background-color: transparent;
}
QPushButton[btnRole="nav"] {
    background-color: transparent;
    color: ${COLOR_TEXT};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_LIST_ROW}px;
    max-height: ${HEIGHT_LIST_ROW}px;
    padding: 0 12px;
    text-align: left;
    font-size: ${FONT_NAV}px;
    font-weight: 400;
}
QPushButton[btnRole="nav"]:hover {
    background-color: ${COLOR_BG};
}
QPushButton[btnRole="nav"][selected="true"] {
    background-color: ${COLOR_BG};
    color: ${COLOR_PRIMARY};
    font-weight: 600;
}
QToolButton {
    background-color: transparent;
    color: ${COLOR_TEXT};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
    padding: 6px 12px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QToolButton:hover {
    background-color: ${COLOR_CARD};
}
QToolButton::menu-indicator {
    image: none;
    width: 0px;
}

/* ----------------------------- 输入 ----------------------------- */
QLineEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox,
QPlainTextEdit, QTextEdit {
    background-color: ${COLOR_CARD};
    color: ${COLOR_TEXT};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_INPUT}px;
    padding: 6px 10px;
    min-height: 26px;
    font-size: ${FONT_BODY}px;
    selection-background-color: ${COLOR_PRIMARY};
    selection-color: ${COLOR_WHITE};
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid ${COLOR_TEXT_SECONDARY};
}
QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled {
    background-color: ${COLOR_BG};
    color: ${COLOR_TEXT_SECONDARY};
}
QLineEdit[role="search"] {
    background-color: ${COLOR_CARD};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_SEARCH_INPUT}px;
    max-height: ${HEIGHT_SEARCH_INPUT}px;
    padding: 0 14px;
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT};
}
QLineEdit[role="search"]:focus {
    border: 1px solid ${COLOR_TEXT_SECONDARY};
}
QLineEdit[readOnly="true"] {
    background-color: ${COLOR_BG};
    color: ${COLOR_TEXT};
}
QComboBox::drop-down, QDateEdit::drop-down {
    border: none;
    width: 22px;
}
QComboBox::down-arrow, QDateEdit::down-arrow {
    image: url(${ARROW_ICON});
    width: 12px;
    height: 8px;
}
QComboBox QAbstractItemView {
    background-color: ${COLOR_CARD};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_INPUT}px;
    padding: 4px;
    outline: none;
    selection-background-color: ${COLOR_BG};
    selection-color: ${COLOR_PRIMARY};
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width: 16px;
    border: none;
    background: transparent;
}

/* ----------------------------- 卡片 / 分组 ----------------------------- */
QGroupBox {
    background-color: ${COLOR_CARD};
    border: none;
    border-radius: ${RADIUS_CARD}px;
    margin-top: 22px;
    padding: 14px ${SPACE_CARD_PADDING}px ${SPACE_CARD_PADDING}px ${SPACE_CARD_PADDING}px;
    font-size: ${FONT_BODY}px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 0px;
    top: 2px;
    padding: 0;
    color: ${COLOR_TEXT_SECONDARY};
    font-size: ${FONT_GROUP_TITLE}px;
    font-weight: 600;
}

/* ----------------------------- 表格 ----------------------------- */
QTableView, QTableWidget {
    background-color: ${COLOR_CARD};
    alternate-background-color: ${COLOR_ROW_ALT};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_BUTTON}px;
    gridline-color: ${COLOR_SEPARATOR};
    selection-background-color: ${COLOR_BG};
    selection-color: ${COLOR_TEXT};
    font-size: ${FONT_BODY}px;
    outline: none;
}
QHeaderView {
    background-color: transparent;
    border: none;
}
QHeaderView::section {
    background-color: ${COLOR_CARD};
    color: ${COLOR_TEXT_SECONDARY};
    border: none;
    border-bottom: 1px solid ${COLOR_SEPARATOR};
    padding: 8px 10px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QTableCornerButton::section {
    background-color: ${COLOR_CARD};
    border: none;
}

/* ----------------------------- 标签页 / 列表 ----------------------------- */
QTabWidget::pane {
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_CARD}px;
    background-color: ${COLOR_CARD};
    top: -1px;
}
QTabBar {
    background-color: transparent;
}
QTabBar::tab {
    background-color: transparent;
    color: ${COLOR_TEXT_SECONDARY};
    border: none;
    padding: 8px 18px;
    min-height: 28px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QTabBar::tab:selected {
    color: ${COLOR_PRIMARY};
}
QTabBar::tab:hover {
    color: ${COLOR_TEXT};
}
QListWidget {
    background-color: ${COLOR_CARD};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_BUTTON}px;
    outline: none;
}
QListWidget::item {
    padding: 10px 12px;
    border-radius: 8px;
}
QListWidget::item:selected {
    background-color: ${COLOR_BG};
    color: ${COLOR_PRIMARY};
}

/* ----------------------------- 菜单 / 提示 / 状态栏 ----------------------------- */
QMenu {
    background-color: ${COLOR_CARD};
    border: 1px solid ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_INPUT}px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 20px;
    border-radius: 8px;
    color: ${COLOR_TEXT};
    font-size: ${FONT_CAPTION}px;
}
QMenu::item:selected {
    background-color: ${COLOR_BG};
    color: ${COLOR_PRIMARY};
}
QToolTip {
    background-color: ${COLOR_CARD};
    color: ${COLOR_TEXT};
    border: 1px solid ${COLOR_SEPARATOR};
    padding: 4px 8px;
}
QStatusBar {
    background-color: transparent;
    color: ${COLOR_TEXT_SECONDARY};
    border-top: 1px solid ${COLOR_SEPARATOR};
    font-size: 12px;
}
QStatusBar::item {
    border: none;
}
QStatusBar QLabel {
    color: ${COLOR_TEXT_SECONDARY};
    font-size: 12px;
    padding: 0 6px;
}
QMessageBox {
    background-color: ${COLOR_CARD};
}
QMessageBox QLabel {
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT};
}

/* ----------------------------- 滚动条 ----------------------------- */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: ${COLOR_SEPARATOR};
    border-radius: 4px;
    min-height: 32px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: ${COLOR_SEPARATOR};
    border-radius: 4px;
    min-width: 32px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
""")

# 兼容旧引用：QSS 在运行时由 build_qss 生成
QSS = ""


def resolve_font_family():
    available = set(QFontDatabase().families())
    for name in FONT_CANDIDATES:
        if name in available:
            return name
    return "Microsoft YaHei"


def build_qss(font_family):
    values = dict(
        FONT_FAMILY=font_family,
        COLOR_BG=COLOR_BG,
        COLOR_CARD=COLOR_CARD,
        COLOR_PRIMARY=COLOR_PRIMARY,
        COLOR_PRIMARY_HOVER=COLOR_PRIMARY_HOVER,
        COLOR_PRIMARY_PRESSED=COLOR_PRIMARY_PRESSED,
        COLOR_TEXT=COLOR_TEXT,
        COLOR_TEXT_SECONDARY=COLOR_TEXT_SECONDARY,
        COLOR_SEPARATOR=COLOR_SEPARATOR,
        COLOR_ROW_ALT=COLOR_ROW_ALT,
        COLOR_DANGER=COLOR_DANGER,
        COLOR_WHITE=COLOR_WHITE,
        RADIUS_CARD=RADIUS_CARD,
        RADIUS_BUTTON=RADIUS_BUTTON,
        RADIUS_INPUT=RADIUS_INPUT,
        RADIUS_AVATAR=RADIUS_AVATAR,
        FONT_PAGE_TITLE=FONT_PAGE_TITLE,
        FONT_GROUP_TITLE=FONT_GROUP_TITLE,
        FONT_BODY=FONT_BODY,
        FONT_CAPTION=FONT_CAPTION,
        FONT_BRAND=FONT_BRAND,
        FONT_METRIC=FONT_METRIC,
        FONT_NAV=FONT_NAV,
        HEIGHT_PRIMARY_BUTTON=HEIGHT_PRIMARY_BUTTON,
        HEIGHT_LIST_ROW=HEIGHT_LIST_ROW,
        HEIGHT_SECONDARY_BUTTON=HEIGHT_SECONDARY_BUTTON,
        HEIGHT_SEARCH_INPUT=HEIGHT_SEARCH_INPUT,
        HEIGHT_TAB_BAR=HEIGHT_TAB_BAR,
        HEIGHT_SEPARATOR=HEIGHT_SEPARATOR,
        SPACE_CARD_PADDING=SPACE_CARD_PADDING,
        ARROW_ICON=ARROW_ICON.replace("\\", "/"),
    )
    return QSS_TEMPLATE.substitute(values)


def apply_theme(app):
    family = resolve_font_family()
    font = QFont(family)
    font.setPixelSize(FONT_BODY)
    app.setFont(font)
    palette = app.palette()
    palette.setColor(QPalette.Window, QColor(COLOR_BG))
    palette.setColor(QPalette.Base, QColor(COLOR_CARD))
    palette.setColor(QPalette.WindowText, QColor(COLOR_TEXT))
    palette.setColor(QPalette.Text, QColor(COLOR_TEXT))
    palette.setColor(QPalette.PlaceholderText, QColor(COLOR_TEXT_SECONDARY))
    palette.setColor(QPalette.Highlight, QColor(COLOR_PRIMARY))
    palette.setColor(QPalette.HighlightedText, QColor(COLOR_WHITE))
    app.setPalette(palette)
    app.setStyleSheet(build_qss(family))
    return family
