# -*- coding: utf-8 -*-
"""桌面端单实例：Windows 命名互斥体锁单实例，本地命名管道通知已有实例显示窗口。"""
import os
import time

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtNetwork import QLocalServer, QLocalSocket

INSTANCE_NAME = "ZYERP_Desktop_SingleInstance"


class SingleInstanceGuard(QObject):
    """主实例持有命名互斥体和本地管道，第二次启动连接后退出并唤醒已有窗口。"""

    activate_requested = pyqtSignal()

    def __init__(self, name=None, parent=None):
        super(SingleInstanceGuard, self).__init__(parent)
        self.name = name or INSTANCE_NAME
        self.mutex_name = "Local\\" + self.name + "_Mutex"
        self._mutex_handle = None
        self.pending_activate = False
        self.server = QLocalServer(self)
        try:
            if hasattr(QLocalServer, "UserAccessOption"):
                self.server.setSocketOptions(QLocalServer.UserAccessOption)
        except Exception:
            pass
        self.server.newConnection.connect(self._on_connection)

    def acquire_mutex(self):
        """尝试成为唯一主实例，返回 False 表示已有实例在运行。"""
        if os.name != "nt":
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
                # 错误码 5 为拒绝访问，按已有高权限实例处理。
                return error != 5
            if error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                return False
            self._mutex_handle = handle
            return True
        except Exception:
            return True

    def notify_existing(self, wait_ms=2500):
        """连接已有实例的显示管道；返回 True 表示已通知成功，应直接退出。"""
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
                user32.AllowSetForegroundWindow.restype = wintypes.BOOL
                # 第二次双击由用户发起，把前台激活权限交给已有窗口。
                user32.AllowSetForegroundWindow(0xFFFFFFFF)
            except Exception:
                pass
        deadline = time.time() + wait_ms / 1000.0
        while True:
            socket = QLocalSocket()
            socket.connectToServer(self.name)
            if socket.waitForConnected(250):
                try:
                    socket.disconnectFromServer()
                except Exception:
                    pass
                # 稍等已有实例处理通知并置前，避免本进程退出时激活权限被收回。
                time.sleep(0.25)
                return True
            try:
                socket.abort()
            except Exception:
                pass
            if time.time() >= deadline:
                return False
            time.sleep(0.08)

    def listen(self):
        if self.server.isListening():
            return True
        return bool(self.server.listen(self.name))

    def take_pending_activate(self):
        pending = self.pending_activate
        self.pending_activate = False
        return pending

    def _on_connection(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is None:
                continue
            try:
                socket.disconnectFromServer()
            except Exception:
                pass
            socket.deleteLater()
        self.pending_activate = True
        self.activate_requested.emit()

    def close(self):
        if self.server.isListening():
            self.server.close()
            QLocalServer.removeServer(self.name)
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