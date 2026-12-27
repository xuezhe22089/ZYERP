# -*- coding: utf-8 -*-
"""统一设计参数：颜色、字号、间距、圆角、高度全部在这里定义，界面代码只引用常量。"""

from string import Template

from PyQt5.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt5.QtWidgets import QApplication

# ----------------------------- 颜色 -----------------------------
COLOR_BG = "#F2F2F7"
COLOR_CARD = "#FFFFFF"
COLOR_PRIMARY = "#007AFF"
COLOR_TEXT = "#1C1C1E"
COLOR_TEXT_SECONDARY = "#8E8E93"
COLOR_SEPARATOR = "#E5E5EA"
COLOR_WHITE = "#FFFFFF"
COLOR_TRANSPARENT = "transparent"

# 阴影不使用；仅保留规范值作为记录，界面不启用
SHADOW_SPEC = "0 1px 3px rgba(0,0,0,0.06)"

# ----------------------------- 圆角 -----------------------------
RADIUS_CARD = 14
RADIUS_BUTTON = 12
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
HEIGHT_TAB_BAR = 49
HEIGHT_SECONDARY_BUTTON = 40
HEIGHT_SEARCH_INPUT = 40
HEIGHT_SEGMENT = 36
HEIGHT_STAT_CARD = 112
HEIGHT_TASK_CARD = 92
HEIGHT_TASK_CARD_LARGE = 124
HEIGHT_AVATAR = 36
HEIGHT_SEPARATOR = 1

# ----------------------------- 宽度 -----------------------------
WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 900
WINDOW_MIN_WIDTH = 1200
WINDOW_MIN_HEIGHT = 760
WIDTH_SIDEBAR = 220
WIDTH_SIDEBAR_COMPACT = 208
WIDTH_RIGHT_COLUMN = 340
WIDTH_SEARCH = 280
WIDTH_SEARCH_SMALL = 240
WIDTH_CONTENT_MAX = 1120
WIDTH_CAPSULE_DOT = 8

# ----------------------------- 字号 -----------------------------
FONT_PAGE_TITLE = 28
FONT_GROUP_TITLE = 13
FONT_BODY = 15
FONT_CAPTION = 13
FONT_BRAND = 20
FONT_METRIC = 28
FONT_NAV = 15

FONT_CANDIDATES = ("PingFang SC", "Source Han Sans SC", "Microsoft YaHei")

# ----------------------------- 动效（原型初始页不启用） -----------------------------
ANIMATION_DURATION_MS = 200
ANIMATION_EASING = "OutCubic"

QSS_TEMPLATE = Template("""
QWidget {
    font-family: "${FONT_FAMILY}";
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT};
    background-color: transparent;
}
QMainWindow, QWidget#PageRoot {
    background-color: ${COLOR_BG};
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
QFrame[innerCard="true"] {
    background-color: ${COLOR_BG};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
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
QFrame#BottomTabBar {
    background-color: ${COLOR_CARD};
    border: none;
    border-top: 1px solid ${COLOR_SEPARATOR};
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}
QLabel {
    background-color: transparent;
    border: none;
    color: ${COLOR_TEXT};
    font-size: ${FONT_BODY}px;
}
QLabel[typ="pageTitle"] {
    font-size: ${FONT_PAGE_TITLE}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="brand"] {
    font-size: ${FONT_BRAND}px;
    font-weight: 600;
    color: ${COLOR_TEXT};
}
QLabel[typ="brandSub"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="groupTitle"] {
    font-size: ${FONT_GROUP_TITLE}px;
    font-weight: 600;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="caption"] {
    font-size: ${FONT_CAPTION}px;
    color: ${COLOR_TEXT_SECONDARY};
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
QLabel[typ="link"] {
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
    color: ${COLOR_PRIMARY};
}
QLabel[typ="chevron"] {
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT_SECONDARY};
}
QLabel[typ="capsule"] {
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
    color: ${COLOR_TEXT_SECONDARY};
    background-color: ${COLOR_BG};
    border-radius: ${RADIUS_CAPSULE}px;
    padding: 4px 10px;
}
QLabel[typ="capsule"][active="true"] {
    color: ${COLOR_WHITE};
    background-color: ${COLOR_PRIMARY};
}
QLabel[typ="avatar"] {
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
    color: ${COLOR_PRIMARY};
    background-color: ${COLOR_SEPARATOR};
    border-radius: ${RADIUS_AVATAR}px;
}
QPushButton {
    border: none;
    background-color: transparent;
    padding: 0;
}
QPushButton[btnRole="primary"] {
    background-color: ${COLOR_PRIMARY};
    color: ${COLOR_WHITE};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_PRIMARY_BUTTON}px;
    max-height: ${HEIGHT_PRIMARY_BUTTON}px;
    padding: 0 20px;
    font-size: ${FONT_BODY}px;
    font-weight: 600;
}
QPushButton[btnRole="secondary"] {
    background-color: ${COLOR_BG};
    color: ${COLOR_PRIMARY};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_SECONDARY_BUTTON}px;
    max-height: ${HEIGHT_SECONDARY_BUTTON}px;
    padding: 0 16px;
    font-size: ${FONT_BODY}px;
    font-weight: 600;
}
QPushButton[btnRole="nav"] {
    background-color: transparent;
    color: ${COLOR_TEXT};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_LIST_ROW}px;
    max-height: ${HEIGHT_LIST_ROW}px;
    padding: 0 12px;
    text-align: left;
    font-size: ${FONT_NAV}px;
}
QPushButton[btnRole="nav"][selected="true"] {
    background-color: ${COLOR_BG};
    color: ${COLOR_PRIMARY};
    font-weight: 600;
}
QPushButton[btnRole="nav"][selected="true"][accent="solid"] {
    background-color: ${COLOR_PRIMARY};
    color: ${COLOR_WHITE};
    font-weight: 600;
}
QPushButton[btnRole="row"] {
    background-color: transparent;
    color: ${COLOR_TEXT};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_LIST_ROW}px;
    max-height: ${HEIGHT_LIST_ROW}px;
    padding: 0 8px;
    text-align: left;
    font-size: ${FONT_BODY}px;
}
QPushButton[btnRole="row"]:hover {
    background-color: ${COLOR_BG};
}
QLineEdit[role="search"] {
    background-color: ${COLOR_CARD};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_SEARCH_INPUT}px;
    max-height: ${HEIGHT_SEARCH_INPUT}px;
    padding: 0 14px;
    font-size: ${FONT_BODY}px;
    color: ${COLOR_TEXT};
    selection-background-color: ${COLOR_PRIMARY};
    selection-color: ${COLOR_WHITE};
}
QFrame[segmentTrack="true"] {
    background-color: ${COLOR_BG};
    border: none;
    border-radius: ${RADIUS_BUTTON}px;
}
QPushButton[btnRole="segment"] {
    background-color: transparent;
    color: ${COLOR_TEXT_SECONDARY};
    border-radius: ${RADIUS_BUTTON}px;
    min-height: ${HEIGHT_SEGMENT}px;
    max-height: ${HEIGHT_SEGMENT}px;
    padding: 0 14px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QPushButton[btnRole="segment"][selected="true"] {
    background-color: ${COLOR_CARD};
    color: ${COLOR_TEXT};
}
QPushButton[btnRole="tab"] {
    background-color: transparent;
    color: ${COLOR_TEXT_SECONDARY};
    border-radius: ${RADIUS_CARD}px;
    min-height: ${HEIGHT_TAB_BAR}px;
    max-height: ${HEIGHT_TAB_BAR}px;
    padding: 0 18px;
    font-size: ${FONT_CAPTION}px;
    font-weight: 600;
}
QPushButton[btnRole="tab"][selected="true"] {
    color: ${COLOR_PRIMARY};
}
""")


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
        COLOR_TEXT=COLOR_TEXT,
        COLOR_TEXT_SECONDARY=COLOR_TEXT_SECONDARY,
        COLOR_SEPARATOR=COLOR_SEPARATOR,
        COLOR_WHITE=COLOR_WHITE,
        RADIUS_CARD=RADIUS_CARD,
        RADIUS_BUTTON=RADIUS_BUTTON,
        RADIUS_CAPSULE=RADIUS_CAPSULE,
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
        HEIGHT_TAB_BAR=HEIGHT_TAB_BAR,
        HEIGHT_SECONDARY_BUTTON=HEIGHT_SECONDARY_BUTTON,
        HEIGHT_SEARCH_INPUT=HEIGHT_SEARCH_INPUT,
        HEIGHT_SEGMENT=HEIGHT_SEGMENT,
        HEIGHT_SEPARATOR=HEIGHT_SEPARATOR,
    )
    return QSS_TEMPLATE.substitute(values)


def apply_theme(app):
    family = resolve_font_family()
    font = QFont(family)
    font.setPixelSize(FONT_BODY)
    app.setFont(font)
    palette = app.palette()
    palette.setColor(QPalette.PlaceholderText, QColor(COLOR_TEXT_SECONDARY))
    app.setPalette(palette)
    app.setStyleSheet(build_qss(family))
    return family