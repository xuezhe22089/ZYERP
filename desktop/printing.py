"""桌面端打印预览：直接打开网页端打印页返回的 HTML，不再维护桌面打印模板。"""

import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt5.QtGui import QTextDocument, QPixmap, QPainter, QFont
from PyQt5.QtCore import QSize

_EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def html_to_document(html):
    """把 HTML 字符串转成 QTextDocument（离屏渲染/自测用）。"""
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Microsoft YaHei", 13))
    doc.setHtml(html or "")
    return doc


def find_edge():
    """返回本机 Microsoft Edge 可执行文件路径，找不到时返回 None。"""
    for candidate in _EDGE_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    local = Path.home() / "AppData" / "Local" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    if local.exists():
        return str(local)
    return None


def write_preview_file(html, title="打印预览"):
    """把网页端返回的完整 HTML 写入本地临时文件并返回绝对路径。"""
    preview_dir = Path(tempfile.gettempdir()) / "zyerp_edge_preview"
    preview_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|]+', "_", str(title or "预览")).strip() or "预览"
    filename = "%s_%s_%d.html" % (
        safe_title,
        time.strftime("%Y%m%d_%H%M%S"),
        int(time.time() * 1000) % 1000,
    )
    path = preview_dir / filename
    path.write_text(html or "", encoding="utf-8")
    return str(path)


def open_html_preview(html, title="打印预览"):
    """用 Microsoft Edge 打开服务端返回的网页打印页 HTML，返回本地文件路径。"""
    path = write_preview_file(html, title)
    edge = find_edge()
    try:
        if edge:
            url = Path(path).resolve().as_uri()
            subprocess.Popen(
                [edge, "--new-window", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            return path
        if sys.platform.startswith("win"):
            import os
            os.startfile(path)
            return path
    except Exception as exc:
        raise RuntimeError("无法打开 Microsoft Edge：%s" % exc)
    raise RuntimeError("未找到 Microsoft Edge，无法打开打印预览")


def open_web_print(api, path, title="打印预览", params=None):
    """从网页端打印接口获取完整 HTML，再用 Edge 打开。"""
    html = api.get_html(path, params=params)
    if not html or not html.strip():
        raise RuntimeError("网页打印页面内容为空")
    return open_html_preview(html, title)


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