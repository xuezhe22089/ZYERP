"""桌面端打印预览：生成 HTML 文件并用 Microsoft Edge 打开打印预览。"""

import html as html_lib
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


def _inject_edge_preview_chrome(html, title):
    """给打印 HTML 注入顶部操作条和自动打开 Edge 打印预览的脚本。"""
    title_text = html_lib.escape(str(title or "打印预览"))
    style = (
        "<style>"
        ".zyerp-edge-toolbar { position: sticky; top: 0; z-index: 99999; display: flex; "
        "align-items: center; justify-content: center; gap: 10px; padding: 10px 14px; "
        "background: #f3f4f6; border-bottom: 1px solid #d1d5db; color: #111827; "
        "font-family: 'Microsoft YaHei', sans-serif; font-size: 13px; }"
        ".zyerp-edge-toolbar button { padding: 6px 16px; border: 1px solid #007aff; "
        "border-radius: 6px; background: #007aff; color: #fff; cursor: pointer; font-size: 13px; }"
        ".zyerp-edge-toolbar .hint { color: #4b5563; }"
        "@media print { .zyerp-edge-toolbar { display: none !important; } }"
        "</style>"
    )
    toolbar = (
        '<div class="zyerp-edge-toolbar">'
        '<span class="hint">%s</span>'
        '<button type="button" onclick="window.print()">打印 / 另存为 PDF</button>'
        "</div>"
    ) % title_text
    script = (
        "<script>"
        "window.addEventListener('load', function () {"
        "  setTimeout(function () { try { window.print(); } catch (e) {} }, 400);"
        "});"
        "</script>"
    )
    result = html or ""
    if re.search(r"</head>", result, re.I):
        result = re.sub(r"</head>", style + "</head>", result, count=1, flags=re.I)
    else:
        result = style + result
    body_match = re.search(r"<body[^>]*>", result, re.I)
    if body_match:
        result = result[:body_match.end()] + toolbar + result[body_match.end():]
    else:
        result = toolbar + result
    if re.search(r"</body>", result, re.I):
        result = re.sub(r"</body>", script + "</body>", result, count=1, flags=re.I)
    else:
        result += script
    return result


def write_edge_preview_file(html, title="打印预览"):
    """写入供 Edge 打开的本地 HTML 文件并返回绝对路径。"""
    preview_dir = Path(tempfile.gettempdir()) / "zyerp_edge_preview"
    preview_dir.mkdir(parents=True, exist_ok=True)
    safe_title = re.sub(r'[\\/:*?"<>|]+', "_", str(title or "预览")).strip() or "预览"
    filename = "%s_%s_%d.html" % (
        safe_title,
        time.strftime("%Y%m%d_%H%M%S"),
        int(time.time() * 1000) % 1000,
    )
    path = preview_dir / filename
    path.write_text(_inject_edge_preview_chrome(html, title), encoding="utf-8")
    return str(path)


def preview_html(parent=None, html="", title="打印预览"):
    """用 Microsoft Edge 打开本地打印预览页。

    返回打开的文件路径；找不到 Edge 或启动失败时返回 None。
    为兼容现有调用方，parent 参数保留但不再弹出 Qt 原生预览窗口。
    """
    path = write_edge_preview_file(html, title)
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
    except Exception:
        return None
    return None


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