# -*- coding: utf-8 -*-
"""从源码目录直接构建 Windows 正式版安装程序（Inno Setup 6）。

绿色便携版已停用，本脚本不再依赖 dist\\ZYERP绿色便携版：
- 应用源码按白名单从仓库根目录复制（data、backups、tests、tools 等不进安装包）
- Python 3.8 运行时取 .python38，第三方依赖取 .venv38\\Lib\\site-packages
- 桌面启动器 ZYERP.exe 取 dist\\_exe\\ZYERP.exe
- 安装后的程序目录结构仍为 ZYERP.exe + desktop\\app.py + python\\pythonw.exe

不会打包 data、backups、static\\downloads、日志和缓存目录，因此覆盖安装和卸载
都不会触碰用户业务数据。依赖本机已安装 Inno Setup 6（ISCC.exe）。
"""
import argparse
import base64
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from version import APP_VERSION
import security

sys.path.insert(0, os.path.join(ROOT, "tools", "installer"))
import sign_file as signing

STAGE_ROOT = os.path.join(ROOT, "dist", "installer_build")
STAGE_APP = os.path.join(STAGE_ROOT, "app")
OUT_DIR = os.path.join(ROOT, "dist", "installer")
LANG_FILE = os.path.join(ROOT, "tools", "installer", "ChineseSimplified.isl")
ICON_FILE = os.path.join(ROOT, "tools", "installer", "ZYERP.ico")
ISS_FILE = os.path.join(ROOT, "tools", "installer", "ZYERP.iss")
README_SRC = os.path.join(ROOT, "tools", "installer", "使用说明_正式版.txt")
VALIDATE_CERT_SCRIPT = os.path.join(ROOT, "tools", "installer", "validate_cert.ps1")
SIGN_CER = os.path.join(ROOT, "tools", "installer", "ZYERP-CodeSign.cer")
DOWNLOADS_DIR = os.path.join(ROOT, "static", "downloads")
LAUNCHER_EXE = os.path.join(ROOT, "dist", "_exe", "ZYERP.exe")
PYTHON_RUNTIME = os.path.join(ROOT, ".python38")
VENV_SITE_PACKAGES = os.path.join(ROOT, ".venv38", "Lib", "site-packages")

APP_FILES = (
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
    "start_erp.bat",
    "stop_erp.bat",
)
APP_DIRS = ("static", "desktop", "templates", "api", "services")
SITE_SKIP_PREFIXES = (
    "pyinstaller",
    "_pyinstaller_hooks_contrib",
    "altgraph",
    "pefile",
    "ordlookup",
    "pywin32_ctypes",
    "wheel",
)


def _find_iscc():
    candidates = [
        os.environ.get("INNO_SETUP_ISCC", ""),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for name in ("ISCC.exe", "iscc"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise SystemExit("未找到 Inno Setup 6 的 ISCC.exe，请先安装 Inno Setup 6 或设置 INNO_SETUP_ISCC")


def _ignore_app(dirpath, names):
    rel = os.path.relpath(dirpath, ROOT)
    ignored = []
    for name in names:
        lower = name.lower()
        if name in ("__pycache__", ".spannercg"):
            ignored.append(name)
        elif name in ("server.pid", "server.port"):
            ignored.append(name)
        elif lower.endswith((".pyc", ".pyo", ".log")):
            ignored.append(name)
        elif rel == "static" and name == "downloads":
            ignored.append(name)
    return ignored


def _ignore_runtime(dirpath, names):
    rel = os.path.relpath(dirpath, PYTHON_RUNTIME)
    ignored = []
    for name in names:
        if name == "__pycache__":
            ignored.append(name)
        elif rel == "Lib" and name in ("test", "idlelib"):
            ignored.append(name)
    return ignored


def _ignore_site_packages(dirpath, names):
    top = os.path.relpath(dirpath, VENV_SITE_PACKAGES) == "."
    ignored = []
    for name in names:
        if name == "__pycache__":
            ignored.append(name)
        elif top and name.lower().startswith(SITE_SKIP_PREFIXES):
            ignored.append(name)
    return ignored


def _certificate_der(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if data.startswith(b"-----BEGIN"):
        body = b"".join(
            line.strip()
            for line in data.splitlines()
            if line.strip() and not line.startswith(b"-----")
        )
        data = base64.b64decode(body)
    return data


def _prepare_stage():
    for path, label in (
        (LAUNCHER_EXE, "桌面启动器 ZYERP.exe"),
        (os.path.join(PYTHON_RUNTIME, "python.exe"), "Python 运行时 python.exe"),
        (os.path.join(PYTHON_RUNTIME, "pythonw.exe"), "Python 运行时 pythonw.exe"),
    ):
        if not os.path.isfile(path):
            raise SystemExit("缺少安装包构建文件（%s）：%s" % (label, path))
    if not os.path.isdir(VENV_SITE_PACKAGES):
        raise SystemExit("缺少 Python 依赖目录：" + VENV_SITE_PACKAGES)
    for name in APP_FILES:
        if not os.path.isfile(os.path.join(ROOT, name)):
            raise SystemExit("缺少安装包源码文件：" + name)
    for name in APP_DIRS:
        if not os.path.isdir(os.path.join(ROOT, name)):
            raise SystemExit("缺少安装包源码目录：" + name)

    if os.path.isdir(STAGE_ROOT):
        shutil.rmtree(STAGE_ROOT)
    os.makedirs(STAGE_APP)

    for name in APP_FILES:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(STAGE_APP, name))
    for name in APP_DIRS:
        shutil.copytree(
            os.path.join(ROOT, name),
            os.path.join(STAGE_APP, name),
            ignore=_ignore_app,
        )
    shutil.copy2(LAUNCHER_EXE, os.path.join(STAGE_APP, "ZYERP.exe"))
    shutil.copytree(
        PYTHON_RUNTIME,
        os.path.join(STAGE_APP, "python"),
        ignore=_ignore_runtime,
    )
    shutil.copytree(
        VENV_SITE_PACKAGES,
        os.path.join(STAGE_APP, "python", "Lib", "site-packages"),
        ignore=_ignore_site_packages,
        dirs_exist_ok=True,
    )
    shutil.copy2(README_SRC, os.path.join(STAGE_APP, "使用说明.txt"))
    for forbidden in ("data", "backups"):
        if os.path.exists(os.path.join(STAGE_APP, forbidden)):
            raise SystemExit("安装暂存目录不应包含用户数据目录：" + forbidden)
    count = sum(len(files) for _root, _dirs, files in os.walk(STAGE_APP))
    print("STAGE_OK files=%d path=%s" % (count, STAGE_APP))


def _verify_stage():
    python = os.path.join(STAGE_APP, "python", "python.exe")
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    env["QT_QPA_PLATFORM"] = "offscreen"
    code = (
        "import anyio, click, colorama, et_xmlfile, exceptiongroup, fastapi, h11, idna, "
        "openpyxl, pydantic, sniffio, starlette, typing_extensions, uvicorn, qrcode, png; "
        "from PyQt5 import QtCore, QtGui, QtWidgets; "
        "import security, desktop.autostart, desktop.qr_render, desktop.net_utils; "
        "print('STAGE_IMPORT_OK')"
    )
    proc = subprocess.run(
        [python, "-c", code],
        cwd=STAGE_APP,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0 or "STAGE_IMPORT_OK" not in out:
        raise SystemExit("打包运行时自检失败：\n" + out)
    targets = [os.path.join(STAGE_APP, name) for name in APP_FILES if name.endswith(".py")]
    targets += [os.path.join(STAGE_APP, name) for name in APP_DIRS]
    proc = subprocess.run(
        [python, "-m", "compileall", "-q"] + targets,
        cwd=STAGE_APP,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if proc.returncode != 0:
        raise SystemExit("打包源码语法检查失败：\n" + proc.stdout.decode("utf-8", errors="replace"))
    print("STAGE_CHECK_OK")


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="构建 ZYERP 正式版安装包")
    parser.add_argument("--skip-sync-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--publish", action="store_true", help="复制到 static\\downloads 供局域网下载")
    parser.add_argument("--keep-stage", action="store_true", help="构建后保留 installer_build 暂存目录")
    parser.add_argument("--unsigned", action="store_true", help="跳过代码签名，生成未签名安装包")
    args = parser.parse_args()

    for path in (LANG_FILE, ICON_FILE, ISS_FILE, README_SRC, VALIDATE_CERT_SCRIPT):
        if not os.path.isfile(path):
            raise SystemExit("缺少安装包构建文件：" + path)
    iscc = _find_iscc()
    signtool = None
    thumbprint = ""
    if not args.unsigned:
        signtool = signing.find_signtool()
        signing.read_password()
        if not os.path.isfile(signing.SIGN_PFX):
            raise SystemExit("未找到签名证书私钥：" + signing.SIGN_PFX + "；如确需未签名包请加 --unsigned")
        if not os.path.isfile(SIGN_CER):
            raise SystemExit("未找到公钥证书：" + SIGN_CER)
        thumbprint = hashlib.sha1(_certificate_der(SIGN_CER)).hexdigest().upper()
        if thumbprint != str(security.CERT_THUMBPRINT).strip().upper():
            raise SystemExit(
                "公钥证书指纹 %s 与 security.py 的 CERT_THUMBPRINT 不一致，请先确认证书并同步两处"
                % thumbprint
            )
        print("SIGN_TOOL=%s THUMBPRINT=%s" % (signtool, thumbprint))
    _prepare_stage()
    _verify_stage()
    os.makedirs(OUT_DIR, exist_ok=True)
    if signtool:
        signing.sign_file(os.path.join(STAGE_APP, "ZYERP.exe"), "志盈米业 ERP")
    cmd = [
        iscc,
        "/DMyAppVersion=" + APP_VERSION,
        "/DStageDir=" + STAGE_APP,
        "/DOutputDir=" + OUT_DIR,
        "/DIconFile=" + ICON_FILE,
        "/DLanguageFile=" + LANG_FILE,
    ]
    if signtool:
        sign_script = os.path.join(ROOT, "tools", "installer", "sign_file.py")
        sign_arg = "/Szyerp=$q%s$q $q%s$q $f" % (sys.executable, sign_script)
        cmd.extend(["/DSignedBuild=1", "/DSignThumbprint=" + thumbprint, sign_arg])
    cmd.append(ISS_FILE)
    print("COMPILE_START", "SIGNED" if signtool else "UNSIGNED", "OUTPUT=" + os.path.join(OUT_DIR, "ZYERP_Setup_%s.exe" % APP_VERSION))
    proc = subprocess.run(cmd, cwd=os.path.dirname(ISS_FILE))
    if proc.returncode != 0:
        raise SystemExit("Inno Setup 编译失败，退出码 %d" % proc.returncode)
    output = os.path.join(OUT_DIR, "ZYERP_Setup_%s.exe" % APP_VERSION)
    if not os.path.isfile(output):
        raise SystemExit("编译结束但未找到安装包：" + output)
    size_mb = os.path.getsize(output) / 1024.0 / 1024.0
    digest = _sha256(output)
    print("INSTALLER_OK path=%s sizeMB=%.2f sha256=%s" % (output, size_mb, digest))
    if args.publish:
        os.makedirs(DOWNLOADS_DIR, exist_ok=True)
        dest = os.path.join(DOWNLOADS_DIR, os.path.basename(output))
        shutil.copy2(output, dest)
        print("PUBLISHED %s" % dest)
    if not args.keep_stage:
        shutil.rmtree(STAGE_ROOT, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())