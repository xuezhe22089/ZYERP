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


def _bring_window_to_front(hwnd):
    """恢复窗口并放到最前面，处理隐藏到托盘后的窗口不自动激活问题。"""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        h = wintypes.HWND(hwnd)
        if not user32.IsWindow(h):
            return
        user32.ShowWindow(h, 9 if user32.IsIconic(h) else 5)
        user32.BringWindowToTop(h)

        current_tid = kernel32.GetCurrentThreadId()
        foreground = user32.GetForegroundWindow()
        foreground_tid = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        target_tid = user32.GetWindowThreadProcessId(h, None)
        attached = []
        for tid in (foreground_tid, target_tid):
            if tid and tid != current_tid and tid not in attached:
                if user32.AttachThreadInput(current_tid, tid, True):
                    attached.append(tid)
        try:
            flags = 0x0001 | 0x0002 | 0x0040
            user32.SetWindowPos(h, wintypes.HWND(-1), 0, 0, 0, 0, flags)
            user32.SetWindowPos(h, wintypes.HWND(-2), 0, 0, 0, 0, flags)
            user32.SetForegroundWindow(h)
            user32.SwitchToThisWindow(h, True)
            user32.SetForegroundWindow(h)
        finally:
            for tid in attached:
                user32.AttachThreadInput(current_tid, tid, False)
    except Exception:
        pass


def activate_window(widget):
    """把已有窗口恢复到前台；隐藏时先显示，最小化时先恢复。"""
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
            _bring_window_to_front(int(widget.winId()))
        except Exception:
            pass