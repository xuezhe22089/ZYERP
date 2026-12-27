# -*- coding: utf-8 -*-
"""把 dist/ZYERP绿色便携版 目录打成带顶层目录的 zip。"""
import os
import sys
import zipfile

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from version import APP_VERSION

SRC = os.path.join(BASE_DIR, "dist", "ZYERP绿色便携版")
DST = os.path.join(BASE_DIR, "dist", "ZYERP绿色便携版_%s.zip" % APP_VERSION)
TOP = "ZYERP绿色便携版"


# 打包时排除的缓存/运行痕迹（不进入 zip）
EXCLUDE_DIRS = {"__pycache__", ".spannercg", "downloads"}
EXCLUDE_EXTS = {".pyc"}
EXCLUDE_FILES = {"server.pid", "server.port"}
EXCLUDE_LOG_SUFFIX = ".log"


def _excluded_file(name):
    if name in EXCLUDE_FILES:
        return True
    if os.path.splitext(name)[1].lower() in EXCLUDE_EXTS:
        return True
    if name.lower().endswith(EXCLUDE_LOG_SUFFIX):
        return True
    return False


def main():
    if not os.path.isdir(SRC):
        raise SystemExit("未找到便携目录: " + SRC)
    if os.path.exists(DST):
        os.remove(DST)
    count = 0
    with zipfile.ZipFile(DST, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, dirnames, filenames in os.walk(SRC):
            # 原地裁剪目录，避免下钻被排除的缓存目录
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            rel_dir = os.path.relpath(dirpath, SRC)
            arc_dir = TOP if rel_dir == "." else os.path.join(TOP, rel_dir)
            arc_dir = arc_dir.replace("\\", "/")
            kept = [f for f in filenames if not _excluded_file(f)]
            if not kept and not dirnames:
                zf.writestr(arc_dir.rstrip("/") + "/", "")
                continue
            for name in kept:
                full = os.path.join(dirpath, name)
                arc = (arc_dir + "/" + name).replace("\\", "/")
                zf.write(full, arc)
                count += 1
    size_mb = os.path.getsize(DST) / 1024.0 / 1024.0
    print("ZIP_OK files=%d sizeMB=%.1f path=%s" % (count, size_mb, DST))


if __name__ == "__main__":
    main()