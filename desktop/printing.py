"""打印：默认用系统浏览器（Edge 等）打开单据 HTML，Qt 预览作备选。

为什么不用后端 /print/{id} 路由：后端打印页需登录 cookie，桌面端的
会话在 ApiClient 的 cookiejar 里，浏览器没有，直接打开会被要求登录；
而且检斤/生产/检验的桌面模板能打印未保存的当前内容，后端按 ID
取数会丢未保存修改。把现成 HTML 写到临时文件再用浏览器打开，
免鉴权、无需一次性 token、版式与原模板一致，Edge 打印体验也好。
"""

import os
import re
import tempfile
import time
import webbrowser

from PyQt5.QtGui import QTextDocument, QPixmap, QPainter, QFont
from PyQt5.QtPrintSupport import QPrinter, QPrintPreviewDialog
from PyQt5.QtCore import QSize

_TOOLBAR = """
<div id="zyerp-print-bar" style="position:sticky;top:0;background:#315b91;color:#fff;
padding:10px 16px;font-family:'Microsoft YaHei',sans-serif;font-size:14px;
display:flex;justify-content:space-between;align-items:center;z-index:9999">
<span>{title}</span>
<button onclick="window.print()" style="background:#fff;color:#315b91;border:0;
border-radius:6px;padding:6px 22px;font-size:14px;cursor:pointer">打印</button>
</div>
<style>@media print{{#zyerp-print-bar{{display:none!important}}}}</style>
<script>window.addEventListener('load',function(){{setTimeout(function(){{window.print()}},350)}})</script>
"""


def _with_toolbar(html, title):
    html = html or ""
    bar = _TOOLBAR.format(title=title or "打印")
    if "</body>" in html:
        return html.replace("</body>", bar + "</body>", 1)
    return html + bar


def open_html_in_browser(html, title="打印"):
    """把 HTML 写临时文件并用系统默认浏览器打开，返回文件路径。"""
    safe = re.sub(r"[\\/:*?\"<>|]+", "_", title or "print").strip() or "print"
    folder = os.path.join(tempfile.gettempdir(), "zyerp-print")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "%s_%s.html" % (safe, time.strftime("%Y%m%d_%H%M%S")))
    with open(path, "w", encoding="utf-8") as f:
        f.write(_with_toolbar(html, title))
    from pathlib import Path
    if not webbrowser.open(Path(path).as_uri()):
        raise RuntimeError("无法打开系统浏览器")
    return path


def html_to_document(html):
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Microsoft YaHei", 13))
    doc.setHtml(html or "")
    return doc


def preview_html_qt(parent, html, title="打印预览"):
    """Qt 原生打印预览（备选）。"""
    printer = QPrinter(QPrinter.HighResolution)
    doc = html_to_document(html)
    dialog = QPrintPreviewDialog(printer, parent)
    dialog.setWindowTitle(title)
    dialog.resize(900, 700)
    dialog.paintRequested.connect(lambda p: doc.print_(p))
    dialog.exec_()


def preview_html(parent, html, title="打印"):
    """点打印：默认浏览器打开；打不开时回退 Qt 预览。"""
    try:
        return open_html_in_browser(html, title)
    except Exception:
        preview_html_qt(parent, html, title)
        return None


def render_html_pixmap(html, width=760, height=1075):
    pix = QPixmap(QSize(width, height))
    pix.fill()
    painter = QPainter(pix)
    doc = html_to_document(html)
    doc.setTextWidth(width)
    doc.drawContents(painter)
    painter.end()
    return pix
