# -*- coding: utf-8 -*-
"""系统托盘控制器：关闭主窗口后保持后台服务运行。"""

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QAction, QMenu, QSystemTrayIcon

from desktop.app_identity import app_icon


def make_tray_icon():
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#2F6B4F"))
        painter.drawRoundedRect(2, 2, 28, 28, 6, 6)
        painter.setPen(QColor("#FFFFFF"))
        font = QFont()
        font.setBold(True)
        font.setPixelSize(18)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignCenter, "盈")
    finally:
        painter.end()
    return QIcon(pixmap)


class TrayController(QObject):
    open_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, parent=None):
        super(TrayController, self).__init__(parent)
        icon = app_icon()
        if icon is None or icon.isNull():
            icon = make_tray_icon()
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        self.status_action = QAction("志盈米业 ERP 后台服务运行中", menu)
        self.status_action.setEnabled(False)
        open_action = QAction("打开主界面", menu)
        open_action.triggered.connect(self.open_requested.emit)
        quit_action = QAction("完全退出", menu)
        quit_action.triggered.connect(self.quit_requested.emit)
        menu.addAction(self.status_action)
        menu.addSeparator()
        menu.addAction(open_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self._menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        self._shown = False

    def show(self, port=None, version=None):
        tip = "志盈米业 ERP"
        if version:
            tip += " " + version
        if port:
            tip += "（后台服务运行中，端口 %s）" % port
            self.status_action.setText("后台服务运行中（端口 %s）" % port)
        self.tray.setToolTip(tip)
        self.tray.show()
        self._shown = True

    def hide(self):
        self.tray.hide()
        self._shown = False

    def notify_hidden(self, message=None):
        if not self._shown:
            return
        text = message or "主窗口已关闭，服务继续在后台运行。右键托盘图标可完全退出。"
        if self.tray.supportsMessages():
            self.tray.showMessage("志盈米业 ERP", text, QSystemTrayIcon.Information, 4000)

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_requested.emit()