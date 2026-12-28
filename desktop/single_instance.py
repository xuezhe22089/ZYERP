# -*- coding: utf-8 -*-
"""桌面端单实例：第一次启动监听本地命名管道，第二次启动唤醒已有窗口。"""
import getpass
import hashlib
import os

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
    """主实例监听“显示”和“静默”两个管道，第二次启动连接对应管道后退出。"""

    activate_requested = pyqtSignal()

    def __init__(self, name=None, parent=None):
        super(SingleInstanceGuard, self).__init__(parent)
        self.name = name or instance_server_name()
        self.ping_name = self.name + "_ping"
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

    @staticmethod
    def _connect_to(name):
        socket = QLocalSocket()
        socket.connectToServer(name)
        if not socket.waitForConnected(400):
            return None
        return socket

    def notify_existing(self, show=True):
        """连接已运行的实例；返回 True 表示已有实例，本次启动应直接退出。"""
        if os.environ.get("ZYERP_DISABLE_SINGLE_INSTANCE") == "1":
            return False
        socket = self._connect_to(self.name if show else self.ping_name)
        if socket is None:
            return False
        if show:
            _allow_foreground()
        try:
            socket.disconnectFromServer()
        except Exception:
            pass
        return True

    @staticmethod
    def _listen_one(server, name):
        if server.isListening():
            return True
        if server.listen(name):
            return True
        QLocalServer.removeServer(name)
        return bool(server.listen(name))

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