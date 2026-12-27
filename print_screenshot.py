# -*- coding: utf-8 -*-
"""把打印预览 HTML 渲染成 PNG，供网页和电脑端复制到剪贴板。"""

import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import excel_export

_EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_edge():
    for candidate in _EDGE_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    local = Path.home() / "AppData" / "Local" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    if local.exists():
        return str(local)
    return None


def ticket_preview_html(ticket, company_name="五常市志盈米业有限公司"):
    """生成不带工具栏、适合截图的检斤单预览 HTML。"""
    html = excel_export.render_print_ticket(ticket, company_name or "", for_web=False)
    old_css = ".sheet { width: 100%; margin: 0; padding: 0; }"
    new_css = ".sheet { width: 760px; box-sizing: border-box; margin: 0; padding: 28px 40px; }"
    if old_css in html:
        html = html.replace(old_css, new_css)
    else:
        html = html.replace("</head>", "<style>%s</style></head>" % new_css, 1)
    return html


def html_to_png(html, width=760, height=385):
    """用 Edge 无头模式把 HTML 渲染成 2 倍清晰度 PNG 字节。"""
    edge = find_edge()
    if not edge:
        raise RuntimeError("未找到 Microsoft Edge，无法生成打印预览截图")
    temp_root = Path(tempfile.gettempdir()) / "zyerp_print_screenshots"
    work_dir = temp_root / uuid.uuid4().hex
    work_dir.mkdir(parents=True, exist_ok=True)
    html_path = work_dir / "preview.html"
    png_path = work_dir / "preview.png"
    profile_dir = work_dir / "edge_profile"
    html_path.write_text(html or "", encoding="utf-8")
    url = html_path.resolve().as_uri()
    cmd = [
        edge,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=2",
        "--window-size=%d,%d" % (int(width), int(height)),
        "--user-data-dir=%s" % str(profile_dir),
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--screenshot=%s" % str(png_path),
        url,
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception as exc:
            raise RuntimeError("启动截图失败：%s" % exc)
        deadline = time.time() + 15.0
        last_size = -1
        stable_ticks = 0
        while time.time() < deadline:
            if png_path.exists():
                try:
                    size = png_path.stat().st_size
                except OSError:
                    size = 0
                if size > 1000 and size == last_size:
                    stable_ticks += 1
                    if stable_ticks >= 2:
                        break
                else:
                    stable_ticks = 0
                last_size = size
            time.sleep(0.1)
        if not png_path.exists() or png_path.stat().st_size <= 1000:
            raise RuntimeError("生成打印预览截图失败，请稍后重试")
        return png_path.read_bytes()
    finally:
        time.sleep(0.15)
        shutil.rmtree(str(work_dir), ignore_errors=True)


def ticket_preview_png(ticket, company_name="五常市志盈米业有限公司"):
    """生成检斤单打印预览截图 PNG 字节。"""
    return html_to_png(ticket_preview_html(ticket, company_name))