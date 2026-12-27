# -*- coding: utf-8 -*-
import importlib
import os
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import theme as T


def capture(module_name, output_name):
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication.instance() or QApplication([])
    T.apply_theme(app)
    module = importlib.import_module(module_name)
    window = module.build_window()
    window.show()
    for _ in range(5):
        app.processEvents()
    pixmap = window.grab()
    out_path = os.path.join(BASE_DIR, output_name)
    pixmap.save(out_path, "PNG")
    print("SAVED", out_path, pixmap.width(), pixmap.height())
    window.close()


if __name__ == "__main__":
    module_name = sys.argv[1] if len(sys.argv) > 1 else "mockup_v1"
    output_name = sys.argv[2] if len(sys.argv) > 2 else "mockup_v1.png"
    capture(module_name, output_name)