# -*- coding: utf-8 -*-
"""桌面端单实例：Windows 命名互斥体保证只允许一个实例，本地命名管道负责唤醒。"""
import getpass
import hashlib
import os
import time

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtNetwork import QLocalServer, QLocalSocket


def instance_server_name():
    """按 Windows 用户和会话生成名称，不同用户或远程会话互不干扰。"""
    user = ""
    try:
        user = getpass.getuser() or ""
    except Exception:
        pass
    session = ""
    if os.name == "nt":
        try:
            import ctypes
            sid = ctypes.c_ulong()
            if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
                session = str(sid.value)
        except Exception:
            pass
    raw = "zyerp-desktop|%s|%s" % (user, session)
    digest = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:16]
    return "ZYERP_Desktop_" + digest


def _allow_foreground():
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    except Exception:
        pass


class SingleInstanceGuard(QObject):
    """主实例持有命名互斥体和本地管道，第二次启动连接后退出并唤醒已有窗口。"""

    activate_requested = pyqtSignal()

    def __init__(self, name=None, parent=None):
        super(SingleInstanceGuard, self).__init__(parent)
        self.name = name or instance_server_name()
        self.ping_name = self.name + "_ping"
        self.mutex_name = "Local\\" + self.name + "_Mutex"
        self._mutex_handle = None
        self.mutex_primary = False
        self.pending_activate = False
        self.show_server = QLocalServer(self)
        self.ping_server = QLocalServer(self)
        for server in (self.show_server, self.ping_server):
            try:
                if hasattr(QLocalServer, "UserAccessOption"):
                    server.setSocketOptions(QLocalServer.UserAccessOption)
            except Exception:
                pass
        self.show_server.newConnection.connect(self._on_show_connection)
        self.ping_server.newConnection.connect(self._drain_ping_connections)

    # ---------------- 跨进程互斥 ----------------

    def acquire_mutex(self):
        """尝试成为唯一主实例。

        Windows 下以命名互斥体兜底：即使命名管道连接失败、旧版本残留或
        启动竞态，也绝不允许第二个界面进程继续启动。
        """
        if os.name != "nt":
            self.mutex_primary = True
            return True
        try:
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.CreateMutexW(None, False, self.mutex_name)
            error = ctypes.get_last_error()
            if not handle:
                # ERROR_ACCESS_DENIED：已有更高权限实例持有同名互斥体，视为已存在实例。
                self.mutex_primary = False
                return error != 5
            if error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                self.mutex_primary = False
                return False
            self._mutex_handle = handle
            self.mutex_primary = True
            return True
        except Exception:
            # 系统接口异常时退回命名管道判断，不直接阻断启动。
            self.mutex_primary = False
            return True

    # ---------------- 本地管道唤醒 ----------------

    @staticmethod
    def _connect_to(name):
        socket = QLocalSocket()
        socket.connectToServer(name)
        if not socket.waitForConnected(250):
            try:
                socket.abort()
            except Exception:
                pass
            return None
        return socket

    def notify_existing(self, show=True, wait_ms=0):
        """连接已运行的实例；返回 True 表示已有实例，本次启动应直接退出。"""
        if os.environ.get("ZYERP_DISABLE_SINGLE_INSTANCE") == "1":
            return False
        target = self.name if show else self.ping_name
        deadline = time.time() + max(0, int(wait_ms)) / 1000.0
        while True:
            socket = self._connect_to(target)
            if socket is not None:
                if show:
                    _allow_foreground()
                try:
                    socket.disconnectFromServer()
                except Exception:
                    pass
                try:
                    socket.deleteLater()
                except Exception:
                    pass
                return True
            if time.time() >= deadline:
                return False
            time.sleep(0.08)

    @staticmethod
    def _listen_one(server, name):
        if server.isListening():
            return True
        if server.listen(name):
            return True
        if os.name != "nt":
            QLocalServer.removeServer(name)
            return bool(server.listen(name))
        # Windows 命名管道随进程退出自动释放；不要在失败时删除其他实例的管道。
        return False

    def listen(self):
        if not self._listen_one(self.show_server, self.name):
            return False
        self._listen_one(self.ping_server, self.ping_name)
        return True

    def take_pending_activate(self):
        pending = self.pending_activate
        self.pending_activate = False
        return pending

    def _on_show_connection(self):
        while self.show_server.hasPendingConnections():
            socket = self.show_server.nextPendingConnection()
            if socket is None:
                continue
            try:
                socket.disconnectFromServer()
            except Exception:
                pass
            socket.deleteLater()
        self.pending_activate = True
        self.activate_requested.emit()

    def _drain_ping_connections(self):
        while self.ping_server.hasPendingConnections():
            socket = self.ping_server.nextPendingConnection()
            if socket is None:
                continue
            try:
                socket.disconnectFromServer()
            except Exception:
                pass
            socket.deleteLater()

    def close(self):
        try:
            self.show_server.close()
            self.ping_server.close()
            QLocalServer.removeServer(self.name)
            QLocalServer.removeServer(self.ping_name)
        except Exception:
            pass
        if self._mutex_handle:
            try:
                import ctypes
                from ctypes import wintypes
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None
        self.mutex_primary = False
