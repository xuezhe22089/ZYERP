# -*- coding: utf-8 -*-
"""将源码目录同步到绿色便携版，不触碰便携版 data/backups 和启动器。"""
import argparse
import hashlib
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DST = os.path.join(ROOT, "dist", "ZYERP绿色便携版")
FILES = [
    "version.py",
    "main.py",
    "common.py",
    "auth.py",
    "schemas.py",
    "database.py",
    "inspection_api.py",
    "excel_export.py",
    "security.py",
    "run_server.py",
    "print_screenshot.py",
    "README.md",
    "ZYERP功能缺口清单.md",
    "AGENTS.md",
    "CLAUDE.md",
]
DIRS = ["static", "desktop", "templates", "docs", "api", "services"]
EXCLUDE_DIRS = {"__pycache__"}
EXCLUDE_EXTS = {".pyc", ".pyo"}


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _targets():
    for name in FILES:
        src = os.path.join(ROOT, name)
        if os.path.isfile(src):
            yield name, src, os.path.join(DST, name)
    for dirname in DIRS:
        base = os.path.join(ROOT, dirname)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
            for filename in sorted(filenames):
                if os.path.splitext(filename)[1].lower() in EXCLUDE_EXTS:
                    continue
                src = os.path.join(dirpath, filename)
                rel = os.path.relpath(src, ROOT)
                yield rel, src, os.path.join(DST, rel)


def main():
    parser = argparse.ArgumentParser(description="同步源码到 ZYERP 绿色便携版")
    parser.add_argument("--check", action="store_true", help="只检查差异，不写入文件")
    args = parser.parse_args()
    if not os.path.isdir(DST):
        print("MISSING_DEST %s" % DST)
        return 2
    changed = []
    missing = []
    same = 0
    for rel, src, dst in _targets():
        if not os.path.isfile(dst):
            missing.append(rel)
            if not args.check:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                changed.append(rel)
            continue
        if _sha256(src) != _sha256(dst):
            changed.append(rel)
            if not args.check:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
        else:
            same += 1
    if args.check:
        for rel in missing:
            print("MISSING %s" % rel)
        for rel in changed:
            print("DIFF %s" % rel)
        print("CHECK changed=%d missing=%d same=%d" % (len(changed), len(missing), same))
        return 1 if missing or changed else 0
    for rel in changed:
        print("SYNC %s" % rel)
    print("SYNC_OK changed=%d missing_copied=%d same=%d" % (len(changed) - len(missing), len(missing), same))
    return 0


if __name__ == "__main__":
    sys.exit(main())
