# -*- coding: utf-8 -*-
"""登录对话框（清爽风白色卡片）。"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLineEdit, QPushButton, QLabel,
)

from . import theme as T
from .api_client import ApiError
from .app_identity import set_widget_icon
from version import APP_VERSION


class LoginDialog(QDialog):
    def __init__(self, api, parent=None):
        super(LoginDialog, self).__init__(parent)
        self.api = api
        self.setObjectName("LoginDialog")
        self.setWindowTitle("志盈米业 ERP 登录")
        set_widget_icon(self)
        self.setFixedWidth(400)

        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACE_2XL, T.SPACE_2XL, T.SPACE_2XL, T.SPACE_2XL)
        root.setSpacing(T.SPACE_LG)

        title = QLabel("志盈米业 ERP")
        title.setProperty("typ", "brand")
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)

        sub = QLabel("进销存管理系统")
        sub.setProperty("typ", "caption")
        sub.setAlignment(Qt.AlignCenter)
        root.addWidget(sub)

        form = QFormLayout()
        form.setSpacing(T.SPACE_MD)
        form.setLabelAlignment(Qt.AlignLeft)
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("账号")
        self.username_edit.setFixedHeight(T.HEIGHT_SECONDARY_BUTTON)
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("密码")
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.password_edit.setFixedHeight(T.HEIGHT_SECONDARY_BUTTON)
        user_label = QLabel("账号")
        user_label.setProperty("typ", "caption")
        pwd_label = QLabel("密码")
        pwd_label.setProperty("typ", "caption")
        form.addRow(user_label, self.username_edit)
        form.addRow(pwd_label, self.password_edit)
        root.addLayout(form)

        self.message_label = QLabel("")
        self.message_label.setProperty("typ", "error")
        self.message_label.setWordWrap(True)
        root.addWidget(self.message_label)

        self.login_button = QPushButton("登录")
        self.login_button.setProperty("btnRole", "primary")
        self.login_button.setCursor(Qt.PointingHandCursor)
        self.login_button.setFixedHeight(T.HEIGHT_PRIMARY_BUTTON)
        self.login_button.clicked.connect(self._on_login)
        root.addWidget(self.login_button)

        self.version_label = QLabel("版本号：%s" % APP_VERSION)
        self.version_label.setObjectName("loginVersionLabel")
        self.version_label.setProperty("typ", "caption")
        self.version_label.setAlignment(Qt.AlignCenter)
        root.addWidget(self.version_label)

        self.username_edit.returnPressed.connect(self._on_login)
        self.password_edit.returnPressed.connect(self._on_login)

    def login_with(self, username, password):
        """调 api.login，成功 accept 返回 True；失败在 message_label 提示，返回 False。"""
        try:
            self.api.login(username, password)
        except ApiError as exc:
            self.message_label.setText(exc.message)
            return False
        self.accept()
        return True

    def _on_login(self):
        self.login_with(self.username_edit.text(), self.password_edit.text())