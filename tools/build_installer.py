# -*- coding: utf-8 -*-
"""把已同步的绿色便携目录打包成 Windows 正式版安装程序（Inno Setup 6）。

不会打包 data、backups、static\\downloads、日志和缓存目录，因此覆盖安装和卸载
都不会触碰用户业务数据。依赖本机已安装 Inno Setup 6（ISCC.exe）。
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from version import APP_VERSION

sys.path.insert(0, os.path.join(ROOT, "tools", "installer"))
import sign_file as signing

PORTABLE = os.path.join(ROOT, "dist", "ZYERP绿色便携版")
STAGE_ROOT = os.path.join(ROOT, "dist", "installer_build")
STAGE_APP = os.path.join(STAGE_ROOT, "app")
OUT_DIR = os.path.join(ROOT, "dist", "installer")
LANG_FILE = os.path.join(ROOT, "tools", "installer", "ChineseSimplified.isl")
ICON_FILE = os.path.join(ROOT, "tools", "installer", "ZYERP.ico")
ISS_FILE = os.path.join(ROOT, "tools", "installer", "ZYERP.iss")
README_SRC = os.path.join(ROOT, "tools", "installer", "使用说明_正式版.txt")
VALIDATE_CERT_SCRIPT = os.path.join(ROOT, "tools", "installer", "validate_cert.ps1")
SIGN_CER = os.path.join(ROOT, "tools", "installer", "ZYERP-CodeSign.cer")
DOWNLOADS_DIR = os.path.join(PORTABLE, "static", "downloads")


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


def _ignore_factory():
    skip_root = {"data", "backups", "docs", "AGENTS.md", "CLAUDE.md", "README.md",
                 "ZYERP功能缺口清单.md", "使用说明.txt"}

    def _ignore(dirpath, names):
        rel = os.path.relpath(dirpath, PORTABLE)
        ignored = []
        for name in names:
            lower = name.lower()
            if name in ("__pycache__", ".spannercg"):
                ignored.append(name)
            elif rel == "." and name in skip_root:
                ignored.append(name)
            elif rel == "static" and name == "downloads":
                ignored.append(name)
            elif name in ("server.pid", "server.port"):
                ignored.append(name)
            elif lower.endswith((".pyc", ".pyo", ".log")):
                ignored.append(name)
        return ignored

    return _ignore


def _check_sync():
    script = os.path.join(ROOT, "tools", "sync_portable.py")
    proc = subprocess.run([sys.executable, script, "--check"], cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        out = proc.stdout.decode("utf-8", errors="replace")
        raise SystemExit("便携版与源码不一致，请先运行 tools\\sync_portable.py：\n" + out)
    print("SYNC_CHECK_OK")


def _prepare_stage():
    if not os.path.isdir(PORTABLE):
        raise SystemExit("未找到绿色便携版目录：" + PORTABLE)
    for required in ("ZYERP.exe", os.path.join("python", "pythonw.exe"),
                     os.path.join("desktop", "app.py"), "version.py"):
        if not os.path.isfile(os.path.join(PORTABLE, required)):
            raise SystemExit("便携版缺少文件：" + required)
    if os.path.isdir(STAGE_ROOT):
        shutil.rmtree(STAGE_ROOT)
    os.makedirs(STAGE_ROOT)
    shutil.copytree(PORTABLE, STAGE_APP, ignore=_ignore_factory())
    shutil.copy2(README_SRC, os.path.join(STAGE_APP, "使用说明.txt"))
    for forbidden in ("data", "backups"):
        if os.path.exists(os.path.join(STAGE_APP, forbidden)):
            raise SystemExit("安装暂存目录不应包含用户数据目录：" + forbidden)
    count = sum(len(files) for _root, _dirs, files in os.walk(STAGE_APP))
    print("STAGE_OK files=%d path=%s" % (count, STAGE_APP))


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="构建 ZYERP 正式版安装包")
    parser.add_argument("--skip-sync-check", action="store_true", help="跳过便携版与源码一致性检查")
    parser.add_argument("--publish", action="store_true", help="复制到便携版 static\\downloads 供局域网下载")
    parser.add_argument("--keep-stage", action="store_true", help="构建后保留 installer_build 暂存目录")
    parser.add_argument("--unsigned", action="store_true", help="跳过代码签名，生成未签名安装包")
    args = parser.parse_args()

    if not args.skip_sync_check:
        _check_sync()
    for path in (LANG_FILE, ICON_FILE, ISS_FILE, README_SRC, VALIDATE_CERT_SCRIPT):
        if not os.path.isfile(path):
            raise SystemExit("缺少安装包构建文件：" + path)
    iscc = _find_iscc()
    signtool = None
    if not args.unsigned:
        signtool = signing.find_signtool()
        signing.read_password()
        if not os.path.isfile(signing.SIGN_PFX):
            raise SystemExit("未找到签名证书私钥：" + signing.SIGN_PFX + "；如确需未签名包请加 --unsigned")
        if not os.path.isfile(SIGN_CER):
            raise SystemExit("未找到公钥证书：" + SIGN_CER)
        with open(SIGN_CER, "rb") as fh:
            thumbprint = hashlib.sha1(fh.read()).hexdigest().upper()
        print("SIGN_TOOL=%s THUMBPRINT=%s" % (signtool, thumbprint))
    _prepare_stage()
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