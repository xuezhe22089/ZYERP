# -*- coding: utf-8 -*-
"""共用控件：只引用 theme.py 常量，不写死颜色、字号、间距和圆角。"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import theme as T


def label(text, typ=None, align=None):
    widget = QLabel(text)
    if typ:
        widget.setProperty("typ", typ)
    if align is not None:
        widget.setAlignment(align)
    return widget


def card():
    frame = QFrame()
    frame.setProperty("card", "true")
    return frame


def separator(vertical=False):
    frame = QFrame()
    frame.setProperty("verticalSeparator" if vertical else "separator", "true")
    if vertical:
        frame.setFixedWidth(T.HEIGHT_SEPARATOR)
    else:
        frame.setFixedHeight(T.HEIGHT_SEPARATOR)
    return frame


def primary_button(text):
    button = QPushButton(text)
    button.setProperty("btnRole", "primary")
    button.setFixedHeight(T.HEIGHT_PRIMARY_BUTTON)
    button.setCursor(Qt.PointingHandCursor)
    return button


def secondary_button(text):
    button = QPushButton(text)
    button.setProperty("btnRole", "secondary")
    button.setFixedHeight(T.HEIGHT_SECONDARY_BUTTON)
    button.setCursor(Qt.PointingHandCursor)
    return button


def nav_button(text, selected=False, solid=False):
    button = QPushButton(text)
    button.setProperty("btnRole", "nav")
    button.setProperty("selected", "true" if selected else "false")
    if solid:
        button.setProperty("accent", "solid")
    button.setFixedHeight(T.HEIGHT_LIST_ROW)
    button.setCursor(Qt.PointingHandCursor)
    return button


def segment_button(text, selected=False):
    button = QPushButton(text)
    button.setProperty("btnRole", "segment")
    button.setProperty("selected", "true" if selected else "false")
    button.setFixedHeight(T.HEIGHT_SEGMENT)
    button.setCursor(Qt.PointingHandCursor)
    return button


def tab_button(text, selected=False):
    button = QPushButton(text)
    button.setProperty("btnRole", "tab")
    button.setProperty("selected", "true" if selected else "false")
    button.setFixedHeight(T.HEIGHT_TAB_BAR)
    button.setCursor(Qt.PointingHandCursor)
    return button


def search_edit(placeholder, width=T.WIDTH_SEARCH):
    edit = QLineEdit()
    edit.setProperty("role", "search")
    edit.setPlaceholderText(placeholder)
    edit.setFixedWidth(width)
    edit.setFixedHeight(T.HEIGHT_SEARCH_INPUT)
    edit.setClearButtonEnabled(True)
    return edit


def capsule(text, active=False):
    widget = label(text, "capsule")
    widget.setProperty("active", "true" if active else "false")
    widget.setAlignment(Qt.AlignCenter)
    return widget


def avatar(text):
    widget = label(text, "avatar", Qt.AlignCenter)
    widget.setFixedSize(T.HEIGHT_AVATAR, T.HEIGHT_AVATAR)
    return widget


def list_row(title, value="", caption="", chevron=True):
    row = QFrame()
    row.setFixedHeight(T.HEIGHT_LIST_ROW)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    layout.setSpacing(T.SPACE_SM)

    left = QVBoxLayout()
    left.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    left.setSpacing(T.SPACE_ZERO)
    left.addWidget(label(title, "body"))
    if caption:
        left.addWidget(label(caption, "caption"))
    layout.addLayout(left, 1)

    if value:
        layout.addWidget(label(value, "caption"), 0, Qt.AlignVCenter)
    if chevron:
        layout.addWidget(label("›", "chevron"), 0, Qt.AlignVCenter)
    return row


def build_list_card(rows):
    frame = card()
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
    )
    layout.setSpacing(T.SPACE_ZERO)
    for idx, row in enumerate(rows):
        layout.addWidget(row)
        if idx < len(rows) - 1:
            layout.addWidget(separator())
    return frame


def group(title_text, content_widget):
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    layout.setSpacing(T.SPACE_SM)
    layout.addWidget(label(title_text, "groupTitle"))
    layout.addWidget(content_widget)
    return wrapper


def stat_card(label_text, value_text, unit_text=""):
    frame = card()
    frame.setFixedHeight(T.HEIGHT_STAT_CARD)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
    )
    layout.setSpacing(T.SPACE_SM)
    layout.addWidget(label(label_text, "caption"))

    value_row = QHBoxLayout()
    value_row.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    value_row.setSpacing(T.SPACE_SM)
    value_row.addWidget(label(value_text, "metric"), 0, Qt.AlignBottom)
    if unit_text:
        value_row.addWidget(label(unit_text, "caption"), 0, Qt.AlignBottom)
    value_row.addStretch(1)
    layout.addLayout(value_row)
    return frame


def task_card(title_text, caption_text, tag_text=None, large=False):
    frame = card()
    frame.setFixedHeight(T.HEIGHT_TASK_CARD_LARGE if large else T.HEIGHT_TASK_CARD)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
    )
    layout.setSpacing(T.SPACE_XS)

    top = QHBoxLayout()
    top.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    top.setSpacing(T.SPACE_SM)
    top.addWidget(label(title_text, "bodyStrong"))
    top.addStretch(1)
    if tag_text:
        top.addWidget(capsule(tag_text, active=(tag_text == "推荐")))
    layout.addLayout(top)
    layout.addWidget(label(caption_text, "caption"))
    layout.addStretch(1)
    link_row = QHBoxLayout()
    link_row.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    link_row.addStretch(1)
    link_row.addWidget(label("进入 ›", "link"))
    layout.addLayout(link_row)
    return frame


def brand_block(name="志盈米业", subtitle="进销存 ERP"):
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    layout.setSpacing(T.SPACE_XS)
    layout.addWidget(label(name, "brand"))
    layout.addWidget(label(subtitle, "brandSub"))
    return wrapper


def scroll_body(scroll):
    body = QWidget()
    body.setObjectName("PageRoot")
    scroll.setWidget(body)
    return body