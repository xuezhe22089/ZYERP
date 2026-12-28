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


def find_app_windows():
    """枚举当前桌面上的志盈米业 ERP 顶层窗口，返回 [(hwnd, 是否可见), ...]。"""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        found = []

        def _callback(hwnd, lparam):
            try:
                if hwnd:
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        title = buf.value or ""
                        if title.startswith(APP_DISPLAY_NAME):
                            class_buf = ctypes.create_unicode_buffer(256)
                            user32.GetClassNameW(hwnd, class_buf, 256)
                            class_name = class_buf.value or ""
                            # 只匹配 Qt 桌面窗口，避免把同名标题的浏览器窗口当作应用实例。
                            if "QWindow" in class_name:
                                found.append((int(hwnd), bool(user32.IsWindowVisible(hwnd))))
            except Exception:
                pass
            return True

        user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.EnumWindows(enum_proc(_callback), 0)
        return found
    except Exception:
        return []


def force_foreground_hwnd(hwnd):
    """把指定窗口显示并尽量放到前台，兼容隐藏到托盘后的旧窗口。"""
    if os.name != "nt" or not hwnd:
        return False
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
        user32.GetForegroundWindow.argtypes = []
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
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        h = wintypes.HWND(hwnd)
        if not user32.IsWindow(h):
            return False
        if user32.IsIconic(h):
            user32.ShowWindow(h, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(h, 5)  # SW_SHOW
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
            flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
            topmost = wintypes.HWND(-1)
            not_topmost = wintypes.HWND(-2)
            user32.SetWindowPos(h, topmost, 0, 0, 0, 0, flags)
            user32.SetWindowPos(h, not_topmost, 0, 0, 0, 0, flags)
            user32.SetForegroundWindow(h)
            user32.SwitchToThisWindow(h, True)
            user32.SetForegroundWindow(h)
        finally:
            for tid in attached:
                try:
                    user32.AttachThreadInput(current_tid, tid, False)
                except Exception:
                    pass
        return bool(user32.IsWindowVisible(h))
    except Exception:
        return False


def activate_existing_window(show=True):
    """查找已运行的志盈米业 ERP 窗口；找到返回 True，必要时恢复并置前。"""
    windows = find_app_windows()
    if not windows:
        return False
    if not show:
        return True
    visible = [hwnd for hwnd, is_visible in windows if is_visible]
    candidates = visible + [hwnd for hwnd, _is_visible in windows if not _is_visible]
    for hwnd in candidates:
        if force_foreground_hwnd(hwnd):
            return True
    return True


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
            force_foreground_hwnd(int(widget.winId()))
        except Exception:
            pass