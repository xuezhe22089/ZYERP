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
from PyQt5.QtWidgets import QApplication, QDialog

from desktop.api_client import ApiClient
from desktop.backend_server import BackendServer
from desktop.theme import apply_theme
from desktop.login_dialog import LoginDialog
from desktop.main_window import MainWindow


class DesktopContext(object):
    """桌面运行上下文。

    属性:
        app: QApplication
        api: ApiClient
        stop_backend: callable 或 None（停止本进程启动的后台服务）
        window: MainWindow | None
        server_owned: bool 本进程是否启动并拥有后台服务
    """

    def __init__(self):
        self.app = None
        self.api = None
        self.stop_backend = None
        self.window = None
        self.server_owned = False


def build_context(argv=None, start_server=True, port=None):
    """构建桌面上下文：创建 QApplication、应用主题、启动后台服务。

    start_server=False 时不启动后端（自测用），也不调用 webbrowser。
    """
    install_error_hook()
    if QApplication.instance() is None:
        # 高分屏缩放必须在 QApplication 创建之前开启
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(argv if argv is not None else [])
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
    ctx.stop_backend = server.stop if server is not None else None
    return ctx


def open_main_window(ctx):
    """登录后创建主窗口并挂到上下文。"""
    window = MainWindow(ctx.api)
    ctx.window = window
    window.stop_backend = ctx.stop_backend
    return window


def run(argv=None):
    ctx = build_context(argv)
    try:
        login = LoginDialog(ctx.api)
        if login.exec_() != QDialog.Accepted:
            return 0
        open_main_window(ctx)
        ctx.window.show()
        return ctx.app.exec_()
    finally:
        if ctx.stop_backend is not None:
            ctx.stop_backend()


if __name__ == "__main__":
    sys.exit(run())
