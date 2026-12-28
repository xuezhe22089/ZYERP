# -*- coding: utf-8 -*-
"""桌面单实例与应用身份回归测试（离屏运行，不碰正式库）。"""
import os
import sys
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["ZYERP_DISABLE_SINGLE_INSTANCE"] = "0"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PyQt5.QtWidgets import QApplication

from desktop.app_identity import (
    APP_DISPLAY_NAME,
    app_icon,
    configure_application,
)
from desktop.single_instance import SingleInstanceGuard


def pump(app, seconds=0.3):
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)


def main():
    app = QApplication.instance() or QApplication([])
    configure_application(app)
    assert app.applicationName() == APP_DISPLAY_NAME, app.applicationName()
    assert app.applicationDisplayName() == APP_DISPLAY_NAME, app.applicationDisplayName()
    icon = app_icon()
    assert icon is not None and not icon.isNull(), "应用图标未加载"
    assert not app.windowIcon().isNull(), "QApplication 未设置窗口图标"

    name = "ZYERP_Test_Single_%d_%d" % (os.getpid(), int(time.time() * 1000))
    first = SingleInstanceGuard(name)
    second = SingleInstanceGuard(name)
    try:
        assert first.acquire_mutex() is True, "第一次实例应取得互斥体"
        if os.name == "nt":
            assert second.acquire_mutex() is False, "第二次实例不应再次取得互斥体"
        assert first.listen() is True, "第一次实例监听失败"
        assert second.notify_existing(show=False) is True, "第二次后台启动应识别已有实例"
        pump(app, 0.2)
        assert first.take_pending_activate() is False, "后台重复启动不应弹窗"
        assert second.notify_existing(show=True) is True, "第二次双击应识别已有实例"
        pump(app, 0.3)
        assert first.take_pending_activate() is True, "第二次双击没有触发唤醒"
        first.close()
        assert second.notify_existing(show=True) is False, "关闭监听后不应再识别到实例"
        if os.name == "nt":
            assert second.acquire_mutex() is True, "主实例关闭后应能取得互斥体"
        assert first.listen() is True, "关闭后应能重新监听"
    finally:
        first.close()
        second.close()
    print("SINGLE_INSTANCE_OK")


if __name__ == "__main__":
    main()