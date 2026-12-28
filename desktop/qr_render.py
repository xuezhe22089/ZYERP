# -*- coding: utf-8 -*-
"""将手机局域网链接绘制成可直接显示的二维码图片。"""

from PyQt5.QtGui import QColor, QImage, QPainter, QPixmap


def build_qr_pixmap(text, size=200):
    """按整数像素绘制二维码，保证屏幕显示时边缘清晰可扫描。"""
    import qrcode

    value = (text or "").strip()
    if not value:
        raise ValueError("二维码内容为空")
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=1,
        border=4,
    )
    qr.add_data(value)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    modules = len(matrix)
    if modules <= 0:
        raise ValueError("二维码矩阵为空")
    size = max(int(size), modules)
    box = max(1, size // modules)
    offset = (size - modules * box) // 2
    image = QImage(size, size, QImage.Format_RGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        black = QColor(0, 0, 0)
        for y, row in enumerate(matrix):
            for x, cell in enumerate(row):
                if cell:
                    painter.fillRect(offset + x * box, offset + y * box, box, box, black)
    finally:
        painter.end()
    return QPixmap.fromImage(image)