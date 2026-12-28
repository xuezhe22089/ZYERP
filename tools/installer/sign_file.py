# -*- coding: utf-8 -*-
"""调用 signtool 为 ZYERP 文件做自签名，供 build_installer.py 和 Inno Setup 复用。"""
import argparse
import os
import shutil
import subprocess
import sys

INSTALLER_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(INSTALLER_DIR))
SIGN_DIR = os.path.join(ROOT, ".signing")
SIGN_PFX = os.path.join(SIGN_DIR, "ZYERP-CodeSign.pfx")
SIGN_README = os.path.join(SIGN_DIR, "README.txt")
DEFAULT_DESCRIPTION = "志盈米业 ERP 安装程序"
DEFAULT_TIMESTAMP = "http://timestamp.digicert.com"


def find_signtool():
    env_path = os.environ.get("ZYERP_SIGNTOOL", "")
    if env_path and os.path.isfile(env_path):
        return env_path
    found = shutil.which("signtool.exe") or shutil.which("signtool")
    if found:
        return found
    bases = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Windows Kits", "10", "bin"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Windows Kits", "10", "bin"),
    ]
    for base in bases:
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base), reverse=True):
            path = os.path.join(base, name, "x64", "signtool.exe")
            if os.path.isfile(path):
                return path
    raise SystemExit("未找到 signtool.exe；请安装 Windows SDK 或设置 ZYERP_SIGNTOOL")


def read_password():
    password = os.environ.get("ZYERP_SIGN_PFX_PASSWORD", "")
    if password:
        return password
    if os.path.isfile(SIGN_README):
        with open(SIGN_README, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("PFX 密码："):
                    return line.split("：", 1)[1].strip()
    raise SystemExit("未找到签名证书密码：请设置 ZYERP_SIGN_PFX_PASSWORD 或恢复 .signing\\README.txt")


def sign_file(path, description=DEFAULT_DESCRIPTION):
    if not os.path.isfile(SIGN_PFX):
        raise SystemExit("未找到签名证书私钥：" + SIGN_PFX)
    if not os.path.isfile(path):
        raise SystemExit("未找到待签名文件：" + path)
    signtool = find_signtool()
    password = read_password()
    timestamp = os.environ.get("ZYERP_SIGN_TIMESTAMP", DEFAULT_TIMESTAMP)
    cmd = [
        signtool, "sign", "/f", SIGN_PFX, "/p", password,
        "/fd", "sha256", "/tr", timestamp, "/td", "sha256",
        "/d", description, path,
    ]
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        raise SystemExit("签名失败，退出码 %d：%s" % (proc.returncode, path))
    print("SIGNED_OK file=%s" % os.path.basename(path))


def main():
    parser = argparse.ArgumentParser(description="为 ZYERP 文件做自签名")
    parser.add_argument("file_path", help="待签名的 exe 文件")
    parser.add_argument("--description", default=DEFAULT_DESCRIPTION, help="签名描述")
    args = parser.parse_args()
    sign_file(args.file_path, args.description)
    return 0


if __name__ == "__main__":
    sys.exit(main())