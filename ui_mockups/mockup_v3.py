# -*- coding: utf-8 -*-
"""方案 C：任务中心风，带 49px 底部 Tab Bar。静态初始界面，不连接数据库。"""

import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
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
    separator,
    segment_button,
    stat_card,
    tab_button,
    task_card,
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
    layout.addWidget(label("功能", "groupTitle"))

    nav_box = QVBoxLayout()
    nav_box.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    nav_box.setSpacing(T.SPACE_XS)
    for idx, item in enumerate(NAV_ITEMS):
        nav_box.addWidget(nav_button(item, selected=(idx == 0), solid=(idx == 0)))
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


def build_recent_card():
    frame = card()
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
        T.SPACE_CARD_PADDING,
    )
    layout.setSpacing(T.SPACE_MD)

    track = QFrame()
    track.setProperty("segmentTrack", "true")
    track_layout = QHBoxLayout(track)
    track_layout.setContentsMargins(T.SPACE_XS, T.SPACE_XS, T.SPACE_XS, T.SPACE_XS)
    track_layout.setSpacing(T.SPACE_XS)
    track_layout.addWidget(segment_button("出库单", selected=True))
    track_layout.addWidget(segment_button("生产记录"))
    track_layout.addWidget(segment_button("检斤单"))
    track_layout.addStretch(1)
    layout.addWidget(track)

    rows = [
        list_row("20261227001", "0.100 吨 · ¥2,500.00", "哈尔滨测试企业"),
        list_row("2026-12-27", "2.000 吨", "五常大米 稻花香2号 10kg"),
        list_row("JJ20261227-001", "9.980 吨", "稻花香2号 · 农户测试"),
        list_row("20261227-ZY01", "合格", "出厂检验报告"),
    ]
    for idx, row in enumerate(rows):
        layout.addWidget(row)
        if idx < len(rows) - 1:
            layout.addWidget(separator())
    return frame


def build_bottom_tab_bar():
    bar = QFrame()
    bar.setObjectName("BottomTabBar")
    bar.setFixedHeight(T.HEIGHT_TAB_BAR)
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(T.SPACE_XL, T.SPACE_ZERO, T.SPACE_XL, T.SPACE_ZERO)
    layout.setSpacing(T.SPACE_ZERO)
    for idx, text in enumerate(("工作台", "单据", "库存", "我的")):
        layout.addWidget(tab_button(text, selected=(idx == 0)), 1)
    return bar


def build_window():
    window = QMainWindow()
    window.setWindowTitle("志盈米业 ERP · 方案 C 任务中心")
    window.resize(T.WINDOW_WIDTH, T.WINDOW_HEIGHT)
    window.setMinimumSize(T.WINDOW_MIN_WIDTH, T.WINDOW_MIN_HEIGHT)

    root = QWidget()
    root.setObjectName("PageRoot")
    window.setCentralWidget(root)
    root_layout = QHBoxLayout(root)
    root_layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    root_layout.setSpacing(T.SPACE_ZERO)
    root_layout.addWidget(build_sidebar())

    main_column = QWidget()
    main_column.setObjectName("PageRoot")
    main_layout = QVBoxLayout(main_column)
    main_layout.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    main_layout.setSpacing(T.SPACE_ZERO)
    root_layout.addWidget(main_column, 1)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    body = scroll_body(scroll)
    main_layout.addWidget(scroll, 1)

    body_layout = QVBoxLayout(body)
    body_layout.setContentsMargins(T.SPACE_PAGE_X, T.SPACE_PAGE_Y, T.SPACE_PAGE_X, T.SPACE_PAGE_Y)
    body_layout.setSpacing(T.SPACE_GROUP_GAP)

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
    header.addWidget(search_edit("搜索", width=T.WIDTH_SEARCH_SMALL), 0, Qt.AlignVCenter)
    header.addWidget(avatar("许"), 0, Qt.AlignVCenter)
    body_layout.addLayout(header)

    # 指标行
    stats_row = QHBoxLayout()
    stats_row.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    stats_row.setSpacing(T.SPACE_CARD_GAP)
    stats_row.addWidget(stat_card("原粮库存", "128.450", "吨"))
    stats_row.addWidget(stat_card("成品库存", "36.200", "吨"))
    stats_row.addWidget(stat_card("今日生产", "8.000", "吨"))
    stats_row.addWidget(stat_card("今日出库", "2,500.00", "元"))
    body_layout.addLayout(stats_row)

    # 开始工作
    tasks_row = QHBoxLayout()
    tasks_row.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    tasks_row.setSpacing(T.SPACE_CARD_GAP)
    tasks_row.addWidget(task_card("新建出库单", "选择成品批次，录入袋数并打印", tag_text="推荐", large=True))
    tasks_row.addWidget(task_card("录入生产记录", "投放原粮，自动生成成品批次", large=True))
    tasks_row.addWidget(task_card("原粮检斤入库", "录入毛重、皮重与单价", large=True))
    tasks_wrap = QWidget()
    tasks_wrap.setLayout(tasks_row)
    body_layout.addWidget(group("开始工作", tasks_wrap))

    # 下方双栏
    columns = QHBoxLayout()
    columns.setContentsMargins(T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO, T.SPACE_ZERO)
    columns.setSpacing(T.SPACE_GROUP_GAP)
    columns.addWidget(group("最近单据", build_recent_card()), 2, Qt.AlignTop)

    stock = build_list_card([
        list_row("稻花香2号", "4.530 吨"),
        list_row("中科发五水稻", "32.100 吨"),
        list_row("香7", "18.200 吨"),
        list_row("绥粳18", "73.620 吨"),
    ])
    columns.addWidget(group("库存概览", stock), 1, Qt.AlignTop)
    body_layout.addLayout(columns)
    body_layout.addStretch(1)

    main_layout.addWidget(separator())
    main_layout.addWidget(build_bottom_tab_bar())
    return window


if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    T.apply_theme(app)
    win = build_window()
    win.show()
    sys.exit(app.exec_())