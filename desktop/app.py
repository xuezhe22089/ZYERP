"""桌面入口：QApplication、主题、后台服务、登录、主窗口。

桌面启动绝对不调用 webbrowser，不 import run_server。
"""

import datetime
import faulthandler
import os
import sys
import traceback

# 支持三种启动方式：python desktop\app.py、python -m desktop.app、PyQt 桌面占用
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

_ERROR_HOOK_INSTALLED = False
_FATAL_LOG_HANDLE = None
_IN_ERROR_DIALOG = False


def _log_dir():
    path = os.path.join(_ROOT, "data")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass
    return path


def install_error_hook():
    """安装桌面端异常兜底。

    PyQt5 默认会在槽函数抛出未捕获异常时 qFatal/abort，表现为窗口突然闪退。
    这里把异常写入 data\\desktop_error.log，并弹提示，保证主程序继续运行。
    同时开启 faulthandler，把原生崩溃堆栈写入 data\\desktop_fatal.log。
    """
    global _ERROR_HOOK_INSTALLED, _FATAL_LOG_HANDLE
    if _ERROR_HOOK_INSTALLED:
        return
    _ERROR_HOOK_INSTALLED = True
    log_dir = _log_dir()
    error_log = os.path.join(log_dir, "desktop_error.log")

    def _write_log(text):
        try:
            with open(error_log, "a", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
        except Exception:
            pass

    def _hook(exc_type, exc_value, exc_tb):
        global _IN_ERROR_DIALOG
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _write_log("\n[%s] 未捕获异常（已拦截，程序不退出）\n%s" % (stamp, text))
        try:
            if sys.stderr is not None:
                sys.stderr.write(text)
                sys.stderr.flush()
        except Exception:
            pass
        if os.environ.get("ZYERP_NO_ERROR_DIALOG") or _IN_ERROR_DIALOG:
            return
        try:
            from PyQt5.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is None:
                return
            _IN_ERROR_DIALOG = True
            try:
                QMessageBox.critical(
                    None,
                    "操作未完成",
                    "程序遇到一个错误，已记录到日志，程序仍可继续使用。\n\n%s: %s\n\n日志：%s"
                    % (exc_type.__name__, exc_value, error_log),
                )
            finally:
                _IN_ERROR_DIALOG = False
        except Exception:
            pass

    sys.excepthook = _hook

    try:
        _FATAL_LOG_HANDLE = open(os.path.join(log_dir, "desktop_fatal.log"), "a",
                                 encoding="utf-8", buffering=1)
        faulthandler.enable(file=_FATAL_LOG_HANDLE, all_threads=True)
    except Exception:
        pass


def _ensure_qt_plugin_path():
    """便携包放在含中文的目录（如 ZYERP绿色便携版）时，Qt 默认的插件路径会乱码，
    这里提前用 Python 的 Unicode 路径显式指定 platform 插件目录。"""
    if os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH"):
        return
    try:
        import PyQt5
        cand = os.path.join(os.path.dirname(PyQt5.__file__), "Qt5", "plugins", "platforms")
        if os.path.isdir(cand):
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = cand
    except Exception:
        pass


_ensure_qt_plugin_path()

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QDialog, QSystemTrayIcon

from desktop.api_client import ApiClient
from desktop.app_identity import (
    activate_existing_window,
    activate_window,
    configure_application,
    configure_windows_app_id,
)
from desktop.backend_server import BackendServer
from desktop.single_instance import SingleInstanceGuard
from desktop.theme import apply_theme
from desktop.login_dialog import LoginDialog
from desktop.main_window import MainWindow
from desktop.tray import TrayController
from version import APP_VERSION


class DesktopContext(object):
    """桌面运行上下文。

    属性:
        app: QApplication
        api: ApiClient
        stop_backend: callable 或 None（停止本进程启动的后台服务）
        window: MainWindow | None
        login_dialog: LoginDialog | None
        tray: TrayController | None
        server_owned: bool 本进程是否启动并拥有后台服务
    """

    def __init__(self):
        self.app = None
        self.api = None
        self.stop_backend = None
        self.window = None
        self.login_dialog = None
        self.tray = None
        self.server_owned = False
        self.port = None
        self.background = False
        self.quitting = False


def ensure_application(argv=None):
    install_error_hook()
    app = QApplication.instance()
    if app is None:
        # 高分屏缩放必须在 QApplication 创建之前开启
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
        app = QApplication(argv if argv is not None else [])
    configure_application(app)
    return app


def build_context(argv=None, start_server=True, port=None):
    """构建桌面上下文：创建 QApplication、应用主题、启动后台服务。

    start_server=False 时不启动后端（自测用），也不调用 webbrowser。
    """
    app = ensure_application(argv)
    apply_theme(app)

    api = ApiClient()
    server = None
    if start_server:
        server = BackendServer(preferred_port=port)
        server.start()
        server.wait_ready()
        api.set_base_url("http://127.0.0.1:%d" % server.port)

    ctx = DesktopContext()
    ctx.app = app
    ctx.api = api
    ctx.window = None
    ctx.server_owned = bool(server and server.owned)
    ctx.port = server.port if server is not None else port
    ctx.stop_backend = server.stop if server is not None else None
    return ctx


def open_main_window(ctx):
    """登录后创建主窗口并挂到上下文。"""
    window = MainWindow(ctx.api)
    ctx.window = window
    window.stop_backend = ctx.stop_backend
    if ctx.tray is not None:
        window._hide_to_tray = True
        window.notify_hidden = ctx.tray.notify_hidden
        window.relogin_callback = lambda: _show_login(ctx)
        window.quit_callback = lambda: _request_quit(ctx)
    return window


def _stop_backend_once(ctx):
    stop = getattr(ctx, "stop_backend", None)
    if stop is not None:
        ctx.stop_backend = None
        try:
            stop()
        except Exception:
            pass


def _show_login(ctx):
    """显示登录窗口；托盘模式下非阻塞，关闭登录窗口也不会停止服务。"""
    existing = getattr(ctx, "login_dialog", None)
    if existing is not None:
        try:
            activate_window(existing)
            return
        except Exception:
            ctx.login_dialog = None
    if ctx.window is not None:
        old = ctx.window
        ctx.window = None
        old._allow_close = True
        try:
            old.close()
            old.deleteLater()
        except Exception:
            pass
    login = LoginDialog(ctx.api)
    ctx.login_dialog = login
    login.accepted.connect(lambda d=login: _on_login_accepted(ctx, d))

    def _finished(result, d=login):
        if ctx.login_dialog is d:
            ctx.login_dialog = None
        if result != QDialog.Accepted and ctx.tray is not None and not ctx.quitting:
            ctx.tray.notify_hidden("登录窗口已关闭，服务继续在后台运行。")
        try:
            d.deleteLater()
        except Exception:
            pass

    login.finished.connect(_finished)
    login.setModal(False)
    login.show()
    activate_window(login)


def _on_login_accepted(ctx, login):
    if ctx.login_dialog is login:
        ctx.login_dialog = None
    try:
        login.hide()
    except Exception:
        pass
    win = open_main_window(ctx)
    win.show()
    activate_window(win)


def _open_from_tray(ctx):
    if ctx.window is not None:
        activate_window(ctx.window)
    else:
        _show_login(ctx)


def _activate_existing(ctx):
    """第二次启动时唤起已有登录窗口或主窗口。"""
    if ctx.window is not None:
        activate_window(ctx.window)
        return
    if ctx.login_dialog is not None:
        activate_window(ctx.login_dialog)
        return
    _show_login(ctx)
    if ctx.login_dialog is not None:
        activate_window(ctx.login_dialog)


def _request_quit(ctx):
    """托盘“完全退出”或菜单“完全退出程序”：真正停止服务并退出。"""
    if ctx.quitting:
        return
    ctx.quitting = True
    if ctx.login_dialog is not None:
        try:
            ctx.login_dialog.hide()
            ctx.login_dialog.close()
        except Exception:
            pass
        ctx.login_dialog = None
    if ctx.window is not None:
        win = ctx.window
        ctx.window = None
        win._allow_close = True
        try:
            win.close()
        except Exception:
            pass
    if ctx.tray is not None:
        ctx.tray.hide()
    _stop_backend_once(ctx)
    ctx.app.quit()


def _setup_tray(ctx):
    if os.environ.get("ZYERP_DISABLE_TRAY"):
        return None
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    try:
        tray = TrayController()
        ctx.tray = tray
        ctx.app.setQuitOnLastWindowClosed(False)
        tray.open_requested.connect(lambda: _open_from_tray(ctx))
        tray.quit_requested.connect(lambda: _request_quit(ctx))
        tray.show(port=getattr(ctx, "port", None), version=APP_VERSION)
        return tray
    except Exception:
        try:
            ctx.app.setQuitOnLastWindowClosed(True)
        except Exception:
            pass
        ctx.tray = None
        return None


def run(argv=None):
    raw_argv = list(sys.argv if argv is None else [sys.argv[0]] + list(argv))
    background = "--background" in raw_argv
    qt_argv = [item for item in raw_argv if item != "--background"]
    configure_windows_app_id()
    guard = None
    if os.environ.get("ZYERP_DISABLE_SINGLE_INSTANCE") != "1":
        ensure_application(qt_argv)
        guard = SingleInstanceGuard()
        primary = guard.acquire_mutex()
        if not primary:
            # 已有新版本实例持有互斥体：通知唤醒后立刻退出，绝不创建第二个窗口。
            guard.notify_existing(show=not background, wait_ms=2500)
            if not background:
                try:
                    activate_existing_window(show=True)
                except Exception:
                    pass
            guard.close()
            return 0
        # 兼容 1.3.4 等只监听管道、没有互斥体的实例。
        if guard.notify_existing(show=not background, wait_ms=0):
            if not background:
                try:
                    activate_existing_window(show=True)
                except Exception:
                    pass
            guard.close()
            return 0
        # 兼容更早版本或残留桌面窗口：直接恢复已有窗口并退出。
        try:
            legacy_found = activate_existing_window(show=not background)
        except Exception:
            legacy_found = False
        if legacy_found:
            guard.close()
            return 0
    from security import require_certificate
    if not require_certificate(message_box=True):
        if guard is not None:
            guard.close()
        return 1
    if guard is not None and not guard.listen():
        try:
            sys.stderr.write("单实例监听失败，继续保留互斥体运行\n")
            sys.stderr.flush()
        except Exception:
            pass
    ctx = build_context(qt_argv)
    ctx.background = background
    if guard is not None:
        def _on_activate_request():
            guard.pending_activate = False
            try:
                _activate_existing(ctx)
            except Exception:
                pass
        guard.activate_requested.connect(_on_activate_request)
    tray = _setup_tray(ctx)
    try:
        if tray is None:
            login = LoginDialog(ctx.api)
            ctx.login_dialog = login
            if guard is not None:
                guard.take_pending_activate()
            result = login.exec_()
            if ctx.login_dialog is login:
                ctx.login_dialog = None
            if result != QDialog.Accepted:
                return 0
            window = open_main_window(ctx)
            window.show()
            activate_window(window)
            return ctx.app.exec_()
        if not background:
            _show_login(ctx)
        if guard is not None and guard.take_pending_activate():
            _activate_existing(ctx)
        return ctx.app.exec_()
    finally:
        if guard is not None:
            guard.close()
        if ctx.tray is not None:
            ctx.tray.hide()
        _stop_backend_once(ctx)


if __name__ == "__main__":
    sys.exit(run())
