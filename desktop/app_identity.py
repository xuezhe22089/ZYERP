# -*- coding: utf-8 -*-
"""桌面端应用身份、窗口图标和前台唤醒辅助。"""
import os

APP_DISPLAY_NAME = "志盈米业 ERP"
APP_PUBLISHER = "光辉龙鑫电脑"
APP_USER_MODEL_ID = "GuangHuiLongXin.ZYERP.Desktop"


def _root_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def icon_path():
    root = _root_dir()
    candidates = [
        os.path.join(root, "desktop", "assets", "ZYERP.ico"),
        os.path.join(root, "ZYERP.ico"),
        os.path.join(root, "tools", "installer", "ZYERP.ico"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return ""


def app_icon():
    try:
        from PyQt5.QtGui import QIcon
        path = icon_path()
        if path:
            icon = QIcon(path)
            if not icon.isNull():
                return icon
    except Exception:
        pass
    try:
        from PyQt5.QtGui import QIcon
        return QIcon()
    except Exception:
        return None


def set_widget_icon(widget):
    try:
        icon = app_icon()
        if icon is not None and not icon.isNull():
            widget.setWindowIcon(icon)
    except Exception:
        pass


def configure_windows_app_id():
    """必须在创建 QApplication 和任何窗口之前调用，避免任务栏显示 Python。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def configure_application(app):
    try:
        app.setApplicationName(APP_DISPLAY_NAME)
        app.setApplicationDisplayName(APP_DISPLAY_NAME)
        app.setOrganizationName(APP_PUBLISHER)
    except Exception:
        pass
    try:
        icon = app_icon()
        if icon is not None and not icon.isNull():
            app.setWindowIcon(icon)
    except Exception:
        pass


def activate_window(widget):
    """把已有窗口恢复到前台；最小化时先恢复，普通隐藏时直接显示。"""
    if widget is None:
        return
    try:
        if widget.isMinimized():
            widget.showNormal()
        else:
            widget.show()
        widget.raise_()
        widget.activateWindow()
        handle = widget.windowHandle()
        if handle is not None:
            handle.requestActivate()
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            hwnd = int(widget.winId())
            if hwnd:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass