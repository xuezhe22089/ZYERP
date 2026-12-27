"""Qt 原生打印预览与 HTML 渲染。"""

from PyQt5.QtGui import QTextDocument, QPixmap, QPainter, QFont
from PyQt5.QtPrintSupport import QPrinter, QPrintPreviewDialog
from PyQt5.QtCore import QSize


def html_to_document(html):
    """把 HTML 字符串转成 QTextDocument。"""
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Microsoft YaHei", 13))
    doc.setHtml(html or "")
    return doc


def preview_html(parent, html, title="打印预览"):
    """弹出打印预览对话框。

    paintRequested 里用 QTextDocument.print_(printer) 输出 A4。
    """
    printer = QPrinter(QPrinter.HighResolution)
    doc = html_to_document(html)

    dialog = QPrintPreviewDialog(printer, parent)
    dialog.setWindowTitle(title)
    dialog.resize(900, 700)

    def _render(printer_obj):
        doc.print_(printer_obj)

    dialog.paintRequested.connect(_render)
    dialog.exec_()


def render_html_pixmap(html, width=760, height=1075):
    """离屏把 HTML 渲染成 QPixmap（自测/缩略图用）。"""
    pix = QPixmap(QSize(width, height))
    pix.fill()
    painter = QPainter(pix)
    doc = html_to_document(html)
    doc.setTextWidth(width)
    doc.drawContents(painter)
    painter.end()
    return pix
