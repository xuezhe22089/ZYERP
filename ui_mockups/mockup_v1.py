# -*- coding: utf-8 -*-
"""方案 A：克制设置页风。静态初始界面，不连接数据库。"""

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
    capsule,
    card,
    group,
    label,
    list_row,
    nav_button,
    primary_button,
    scroll_body,
    search_edit,
    separator,
    stat_card,
)

NAV_ITEMS = ("工作台", "原粮入库", "生产管理", "出库销售", "出厂检验中心", "库存查询", "报表导出", "系统管理")


def build_sidebar():
    sidebar = QFrame()
    sidebar.setObjectName("Sidebar")
    sidebar.setFixedWidth(T.WIDTH_SIDEBAR)
    layout = QVBoxLayout(sidebar)
    layout.setContentsMargins(T.SPACE_LG, T.SPACE_LG, T.SPACE_LG, T.SPACE_LG)
    layout.setSpacing(T.SPACE_XL)

    layout.addWidget(brand_block())
    layout.addWidget(label("工作区", "groupTitle"))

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
    user_box.addWidget(label("管理员", "caption"))
    footer.addLayout(user_box, 1)
    footer.addWidget(label("退出", "caption"), 0, Qt.AlignVCenter)
    layout.addLayout(footer)
    return sidebar


def build_window():
    window = QMainWindow()
    window.setWindowTitle("志盈米业 ERP · 方案 A 克制设置页")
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

    # 页面头部
    header = QHBoxLayout()
    header.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    header.setSpacing(T.SPACE_MD)
    title_box = QVBoxLayout()
    title_box.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    title_box.setSpacing(T.SPACE_XS)
    title_box.addWidget(label("工作台", "pageTitle"))
    title_box.addWidget(label("2026年12月27日 星期日 · 管理员 许国庆", "caption"))
    header.addLayout(title_box)
    header.addStretch(1)
    header.addWidget(search_edit("搜索单号、批次、客户"), 0, Qt.AlignVCenter)
    header.addWidget(primary_button("新建出库单"), 0, Qt.AlignVCenter)
    body_layout.addLayout(header)

    columns = QHBoxLayout()
    columns.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    columns.setSpacing(T.SPACE_GROUP_GAP)

    # 左侧主列
    left_col = QVBoxLayout()
    left_col.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    left_col.setSpacing(T.SPACE_GROUP_GAP)

    stats_wrap = QWidget()
    stats_grid = QGridLayout(stats_wrap)
    stats_grid.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    stats_grid.setHorizontalSpacing(T.SPACE_CARD_GAP)
    stats_grid.setVerticalSpacing(T.SPACE_CARD_GAP)
    stats_grid.addWidget(stat_card("原粮库存", "128.450", "吨"), 0, 0)
    stats_grid.addWidget(stat_card("成品库存", "36.200", "吨"), 0, 1)
    stats_grid.addWidget(stat_card("今日入库", "9.980", "吨"), 1, 0)
    stats_grid.addWidget(stat_card("今日出库", "2,500.00", "元"), 1, 1)
    left_col.addWidget(group("今日概览", stats_wrap))

    recent = build_list_card([
        list_row("出库单 20261227001", "0.100 吨 · ¥2,500.00", "哈尔滨测试企业"),
        list_row("生产批次 2026-12-27", "2.000 吨", "五常大米 稻花香2号 10kg"),
        list_row("检斤单 JJ20261227-001", "9.980 吨", "稻花香2号 · 农户测试"),
        list_row("出厂检验 20261227-ZY01", "合格", "检验员 李顺志"),
    ])
    left_col.addWidget(group("最近单据", recent))
    left_col.addStretch(1)

    # 右侧栏
    right_col = QVBoxLayout()
    right_col.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    right_col.setSpacing(T.SPACE_GROUP_GAP)

    quick_rows = [
        list_row("原粮检斤入库", caption="录入今日检斤单"),
        list_row("生产记录", caption="录入生产与成品批次"),
        list_row("出库单", caption="录入销售出库"),
        list_row("出厂检验", caption="填写出厂检验报告"),
        list_row("监管台账导出", caption="导出原粮记录与查验记录"),
        list_row("系统管理", caption="产品、品种、用户与配置"),
    ]
    right_col.addWidget(group("快捷入口", build_list_card(quick_rows)))

    stock_rows = [
        list_row("稻花香2号", "4.530 吨"),
        list_row("中科发五水稻", "32.100 吨"),
        list_row("香7", "18.200 吨"),
        list_row("绥粳18", "73.620 吨"),
    ]
    right_col.addWidget(group("原粮库存", build_list_card(stock_rows)))
    right_col.addStretch(1)

    columns.addLayout(left_col, 1)
    right_wrap = QWidget()
    right_wrap.setFixedWidth(T.WIDTH_RIGHT_COLUMN)
    right_wrap.setLayout(right_col)
    columns.addWidget(right_wrap)
    body_layout.addLayout(columns)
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