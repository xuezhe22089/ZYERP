# -*- coding: utf-8 -*-
"""方案 B：分栏总览风。静态初始界面，不连接数据库。"""

import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMainWindow,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import theme as T
from ui_components import (
    avatar,
    brand_block,
    build_list_card,
    card,
    group,
    label,
    list_row,
    nav_button,
    primary_button,
    scroll_body,
    search_edit,
    secondary_button,
    separator,
    task_card,
)

NAV_ITEMS = ("工作台", "原粮入库", "生产管理", "出库销售", "出厂检验中心", "库存查询", "报表导出", "系统管理")


def build_sidebar():
    sidebar = QFrame()
    sidebar.setObjectName("Sidebar")
    sidebar.setFixedWidth(T.WIDTH_SIDEBAR_COMPACT)
    layout = QVBoxLayout(sidebar)
    layout.setContentsMargins(T.SPACE_LG, T.SPACE_LG, T.SPACE_LG, T.SPACE_LG)
    layout.setSpacing(T.SPACE_XL)

    layout.addWidget(brand_block())
    layout.addWidget(label("导航", "groupTitle"))

    nav_box = QVBoxLayout()
    nav_box.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    nav_box.setSpacing(T.SPACE_XS)
    for idx, item in enumerate(NAV_ITEMS):
        nav_box.addWidget(nav_button(item, selected=(idx == 0)))
    layout.addLayout(nav_box)
    layout.addStretch(1)
    layout.addWidget(separator())
    footer = QHBoxLayout()
    footer.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    footer.setSpacing(T.SPACE_SM)
    footer.addWidget(avatar("许"))
    user_box = QVBoxLayout()
    user_box.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    user_box.setSpacing(T.SPACE_ZERO)
    user_box.addWidget(label("许国庆", "bodyStrong"))
    user_box.addWidget(label("管理员 · 在线", "caption"))
    footer.addLayout(user_box, 1)
    layout.addLayout(footer)
    return sidebar


def metric_block(title_text, value_text, unit_text):
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    layout.setSpacing(T.SPACE_SM)
    layout.addWidget(label(title_text, "caption"))
    value_row = QHBoxLayout()
    value_row.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    value_row.setSpacing(T.SPACE_SM)
    value_row.addWidget(label(value_text, "metric"), 0, Qt.AlignBottom)
    value_row.addWidget(label(unit_text, "caption"), 0, Qt.AlignBottom)
    value_row.addStretch(1)
    layout.addLayout(value_row)
    layout.addStretch(1)
    return wrapper


def build_window():
    window = QMainWindow()
    window.setWindowTitle("志盈米业 ERP · 方案 B 分栏总览")
    window.resize(T.WINDOW_WIDTH, T.WINDOW_HEIGHT)
    window.setMinimumSize(T.WINDOW_MIN_WIDTH, T.WINDOW_MIN_HEIGHT)

    root = QWidget()
    root.setObjectName("PageRoot")
    window.setCentralWidget(root)
    root_layout = QHBoxLayout(root)
    root_layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    root_layout.setSpacing(T.SPACE_ZERO)
    root_layout.addWidget(build_sidebar())

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    body = scroll_body(scroll)
    root_layout.addWidget(scroll, 1)

    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
    body_layout.setSpacing(T.SPACE_GROUP_GAP)

    # 顶部问候和操作
    header = QHBoxLayout()
    header.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    header.setSpacing(T.SPACE_MD)
    title_box = QVBoxLayout()
    title_box.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    title_box.setSpacing(T.SPACE_XS)
    title_box.addWidget(label("上午好，许国庆", "pageTitle"))
    title_box.addWidget(label("2026年12月27日 星期日 · 管理员", "caption"))
    header.addLayout(title_box)
    header.addStretch(1)
    header.addWidget(secondary_button("查看今日单据"), 0, Qt.AlignVCenter)
    header.addWidget(primary_button("新建出库单"), 0, Qt.AlignVCenter)
    body_layout.addLayout(header)

    # 总览条
    overview = card()
    overview.setFixedHeight(T.HEIGHT_STAT_CARD)
    overview_layout = QHBoxLayout(overview)
    overview_layout.setContentsMargins(
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
    )
    overview_layout.setSpacing(T.SPACE_CARD_PADDING)
    metrics = (
        ("原粮库存", "128.450", "吨"),
        ("成品库存", "36.200", "吨"),
        ("今日入库", "9.980", "吨"),
        ("今日生产", "8.000", "吨"),
        ("今日出库", "2,500.00", "元"),
    )
    for idx, (title_text, value_text, unit_text) in enumerate(metrics):
        overview_layout.addWidget(metric_block(title_text, value_text, unit_text), 1)
        if idx < len(metrics) - 1:
            overview_layout.addWidget(separator(vertical=True))
    body_layout.addWidget(overview)

    # 快捷录入
    quick_wrap = QGridLayout()
    quick_wrap.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    quick_wrap.setHorizontalSpacing(T.SPACE_CARD_GAP)
    quick_wrap.setVerticalSpacing(T.SPACE_CARD_GAP)
    quick_items = (
        ("原粮检斤入库", "录入今日检斤单"),
        ("生产记录", "录入生产与成品批次"),
        ("出库单", "录入销售出库"),
        ("出厂检验", "填写出厂检验报告"),
        ("监管台账导出", "原粮记录与进货查验"),
        ("系统管理", "产品、品种、用户与配置"),
    )
    for idx, (title_text, caption_text) in enumerate(quick_items):
        quick_wrap.addWidget(task_card(title_text, caption_text), idx // 3, idx % 3)
    quick_container = QWidget()
    quick_container.setLayout(quick_wrap)
    body_layout.addWidget(group("快捷录入", quick_container))

    # 下方双栏
    bottom_columns = QHBoxLayout()
    bottom_columns.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    bottom_columns.setSpacing(T.SPACE_GROUP_GAP)

    recent = build_list_card([
        list_row("出库单 20261227001", "0.100 吨 · ¥2,500.00", "哈尔滨测试企业"),
        list_row("生产批次 2026-12-27", "2.000 吨", "五常大米 稻花香2号 10kg"),
        list_row("检斤单 JJ20261227-001", "9.980 吨", "稻花香2号 · 农户测试"),
        list_row("出厂检验 20261227-ZY01", "合格", "检验员 李顺志"),
    ])
    bottom_columns.addWidget(group("最近动态", recent), 2, Qt.AlignTop)

    stock = build_list_card([
        list_row("稻花香2号", "4.530 吨"),
        list_row("中科发五水稻", "32.100 吨"),
        list_row("香7", "18.200 吨"),
        list_row("绥粳18", "73.620 吨"),
        list_row("成品 五常大米 10kg", "1.900 吨"),
    ])
    bottom_columns.addWidget(group("库存概览", stock), 1, Qt.AlignTop)
    body_layout.addLayout(bottom_columns)
    body_layout.addStretch(1)
    return window


if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    T.apply_theme(app)
    win = build_window()
    win.show()
    sys.exit(app.exec_())