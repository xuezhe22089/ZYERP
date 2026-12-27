# -*- coding: utf-8 -*-
"""ZYERP.exe 原生启动器（PyInstaller --onefile --noconsole 打包）。

双击后定位便携目录里的 pythonw.exe，后台拉起 desktop\\app.py（PyQt5 桌面端，
内部再拉起 FastAPI/SQLite 服务），不打开浏览器、不弹黑框。
"""
import ctypes
import os
import subprocess
import sys


def _msg(title, text):
    try:
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:
        pass


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pick_python(base):
    candidates = [
        os.path.join(base, "python", "pythonw.exe"),
        os.path.join(base, ".venv38", "Scripts", "pythonw.exe"),
        os.path.join(base, "python", "python.exe"),
        os.path.join(base, ".venv38", "Scripts", "python.exe"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def main():
    base = _base_dir()
    entry = os.path.join(base, "desktop", "app.py")
    if not os.path.isfile(entry):
        _msg("志盈米业 ERP", "未找到桌面程序入口：\n%s\n\n请确认 ZYERP.exe 放在便携包根目录。" % entry)
        return 1
    py = _pick_python(base)
    if not py:
        _msg("志盈米业 ERP", "未找到 Python 运行环境（python\\pythonw.exe）。\n请确认便携包完整后重试。")
        return 1
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 允许用户在外部用 ZYERP_PORT 指定端口（测试/多实例用）
    try:
        subprocess.Popen(
            [py, entry],
            cwd=base,
            env=env,
            close_fds=True,
            creationflags=0x00000008 if os.name == "nt" else 0,  # DETACHED_PROCESS
        )
    except Exception as exc:
        _msg("志盈米业 ERP", "启动桌面程序失败：\n%s" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())