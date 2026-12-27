"""通用弹窗与文件对话框。"""

import os
import subprocess

from PyQt5.QtWidgets import (
    QMessageBox, QInputDialog, QFileDialog, QApplication,
)


def info(parent, text, title="提示"):
    QMessageBox.information(parent, title, str(text))


def warn(parent, text, title="提醒"):
    QMessageBox.warning(parent, title, str(text))


def error(parent, text, title="错误"):
    QMessageBox.critical(parent, title, str(text))


def confirm(parent, text, title="确认"):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle(title)
    box.setText(str(text))
    box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    box.button(QMessageBox.Yes).setText("确定")
    box.button(QMessageBox.No).setText("取消")
    return box.exec_() == QMessageBox.Yes


def prompt_text(parent, label, title="输入", default=""):
    text, ok = QInputDialog.getText(parent, title, str(label), text=str(default or ""))
    return text if ok else None


def choose_item(parent, title, label, items, default=None):
    items = list(items or [])
    if not items:
        return None
    index = items.index(default) if default in items else 0
    value, ok = QInputDialog.getItem(parent, str(title), str(label), items, index, False)
    return value if ok else None


def choose_save_path(parent, default_name, file_filter="Excel 工作簿 (*.xlsm);;所有文件 (*.*)"):
    path, _ = QFileDialog.getSaveFileName(parent, "保存文件", default_name, file_filter)
    return path or None


def choose_open_file(parent, caption, file_filter="所有文件 (*.*)"):
    path, _ = QFileDialog.getOpenFileName(parent, caption, "", file_filter)
    return path or None


def open_folder(path):
    """在资源管理器中打开目录。"""
    if not path or not os.path.isdir(path):
        return
    try:
        subprocess.Popen(["explorer", os.path.normpath(path)])
    except Exception:
        pass


def open_file(path):
    """用系统默认程序打开文件。"""
    if not path or not os.path.isfile(path):
        return
    try:
        os.startfile(path)  # Windows 专属
    except Exception:
        pass
