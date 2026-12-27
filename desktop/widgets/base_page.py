"""页面基类：所有业务页面继承此类。"""

from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import pyqtSignal


class BasePage(QWidget):
    """页面通用接口。D2/D3 页面按此契约实现同名方法。"""

    data_changed = pyqtSignal()
    status_message = pyqtSignal(str)
    module_key = ""

    def __init__(self, api, main_window):
        super(BasePage, self).__init__()
        self.api = api
        self.main_window = main_window

    # 生命周期
    def on_show(self):
        """切到本模块时调用。"""
        pass

    def refresh(self):
        """F5 刷新。"""
        pass

    # 工具栏动作
    def on_save(self):
        """Ctrl+S。"""
        pass

    def on_save_continue(self):
        """保存并继续下一单（页面私有按钮可选）。"""
        pass

    def on_print_preview(self):
        """Ctrl+P。"""
        pass

    def on_export(self):
        """Ctrl+E。"""
        pass

    def has_unsaved(self):
        """是否有未保存内容，切换模块前用于确认。"""
        return False

    # 布局挂钩
    def bottom_tabs(self):
        """返回 [(title, QWidget), ...]，空列表表示无底部标签。"""
        return []

    def right_panel_widget(self):
        """返回 RightPanel 或 None。"""
        return None

    def toolbar_buttons(self):
        """返回 [(label, callable), ...] 页面私有工具栏按钮。"""
        return []

    def search(self, keyword):
        """全局搜索在当前页内过滤。"""
        pass
