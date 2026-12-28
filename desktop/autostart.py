# -*- coding: utf-8 -*-
"""Windows 当前用户开机自启动（HKCU Run，无需管理员权限）。"""

import os
import sys

APP_RUN_NAME = "ZYERP"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def project_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def preferred_pythonw():
    exe = sys.executable
    if os.path.basename(exe).lower() == "pythonw.exe":
        return exe
    candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(candidate):
        return candidate
    return exe


def build_autostart_command(base_dir=None, python_exe=None):
    root = os.path.abspath(base_dir or project_root())
    pythonw = os.path.abspath(python_exe or preferred_pythonw())
    entry = os.path.join(root, "desktop", "app.py")
    return '"%s" "%s" --background' % (pythonw, entry)


def _winreg():
    try:
        import winreg
        return winreg
    except ImportError:
        return None


def is_autostart_enabled(command=None):
    """注册表已有 ZYERP 启动项时返回 True；传入 command 时要求路径完全一致。"""
    winreg = _winreg()
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, APP_RUN_NAME)
    except OSError:
        return False
    if command is None:
        return bool(value)
    return os.path.normcase(value.strip()) == os.path.normcase(command.strip())


def enable_autostart(command=None):
    """写入当前用户启动项，返回 (ok, 写入的命令或错误信息)。"""
    winreg = _winreg()
    if winreg is None:
        return False, "当前系统不支持 Windows 启动项"
    cmd = command or build_autostart_command()
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, APP_RUN_NAME, 0, winreg.REG_SZ, cmd)
    except Exception as exc:
        return False, str(exc)
    return True, cmd


def disable_autostart():
    """删除当前用户启动项，返回 (ok, 说明)。"""
    winreg = _winreg()
    if winreg is None:
        return False, "当前系统不支持 Windows 启动项"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, APP_RUN_NAME)
    except FileNotFoundError:
        return True, "启动项本来就不存在"
    except OSError as exc:
        if getattr(exc, "winerror", None) == 2:
            return True, "启动项本来就不存在"
        return False, str(exc)
    return True, "已关闭"