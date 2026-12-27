import atexit
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PID_FILE = DATA_DIR / "server.pid"
PORT_FILE = DATA_DIR / "server.port"
DEFAULT_PORT = 8000


def port_open(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pid_alive(pid):
    if not pid:
        return False
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
            stderr=subprocess.DEVNULL,
        )
        return str(pid).encode("ascii") in out
    except Exception:
        return False


def read_existing_server():
    try:
        if PID_FILE.exists() and PORT_FILE.exists():
            pid = int(PID_FILE.read_text().strip())
            port = int(PORT_FILE.read_text().strip())
            if pid_alive(pid) and port_open(port):
                return port
    except Exception:
        pass
    return None


def choose_port():
    env_port = os.environ.get("ZYERP_PORT", "").strip()
    if env_port:
        port = int(env_port)
        if port_open(port) or not port_free(port):
            raise RuntimeError("指定端口 %d 已被占用，请关闭占用程序或换一个 ZYERP_PORT" % port)
        return port
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 21):
        if not port_open(port) and port_free(port):
            return port
    raise RuntimeError("8000 到 8020 端口都被占用，无法启动")


def get_lan_ips():
    ips = []

    def add(ip):
        if ip and ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
            ips.append(ip)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return ips


def find_browser():
    env_browser = os.environ.get("ZYERP_BROWSER", "").strip().strip('"')
    candidates = []
    if env_browser:
        candidates.append(env_browser)
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    bases = [pf, pf86]
    if local:
        bases.append(local)
    for base in bases:
        if not base:
            continue
        candidates.append(os.path.join(base, r"Google\Chrome\Application\chrome.exe"))
        candidates.append(os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"))
    for name in ("chrome.exe", "msedge.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def open_browser(url):
    exe = find_browser()
    if exe:
        try:
            subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("已打开浏览器: %s" % exe)
            return True
        except Exception as exc:
            print("调用浏览器失败: %s" % exc)
    try:
        if webbrowser.open(url):
            print("已调用系统默认浏览器打开登录页。")
            return True
    except Exception:
        pass
    print("未能自动打开浏览器，请手动在 Chrome 或 Edge 中访问: %s" % url)
    return False


def open_browser_when_ready(port, url):
    for _ in range(160):
        if port_open(port):
            break
        time.sleep(0.25)
    open_browser(url)


def cleanup_files():
    try:
        if PID_FILE.exists() and PID_FILE.read_text().strip() == str(os.getpid()):
            PID_FILE.unlink()
    except Exception:
        pass
    try:
        if PORT_FILE.exists() and PORT_FILE.read_text().strip() == str(ACTIVE_PORT):
            PORT_FILE.unlink()
    except Exception:
        pass


ACTIVE_PORT = DEFAULT_PORT


def main():
    global ACTIVE_PORT
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    DATA_DIR.mkdir(exist_ok=True)
    no_browser = "--no-browser" in sys.argv

    existing_port = read_existing_server()
    if existing_port:
        url = "http://127.0.0.1:%d/login" % existing_port
        print("=" * 64)
        print("志盈米业进销存 ERP 已在运行，无需重复启动。")
        print("电脑登录:   %s" % url)
        print("=" * 64)
        if not no_browser:
            open_browser(url)
        return

    try:
        ACTIVE_PORT = choose_port()
    except Exception as exc:
        print("=" * 64)
        print("启动失败: %s" % exc)
        print("=" * 64)
        sys.exit(1)

    if ACTIVE_PORT != DEFAULT_PORT:
        print("提示: 端口 %d 已被占用，本次自动改用端口 %d。" % (DEFAULT_PORT, ACTIVE_PORT))

    PID_FILE.write_text(str(os.getpid()))
    PORT_FILE.write_text(str(ACTIVE_PORT))
    atexit.register(cleanup_files)

    ips = get_lan_ips()
    url = "http://127.0.0.1:%d/login" % ACTIVE_PORT
    print("=" * 64)
    print("志盈米业进销存 ERP")
    print("=" * 64)
    print("电脑登录:   %s" % url)
    if ips:
        print("手机/局域网电脑请看下面地址（手机需连同一 Wi-Fi）:")
        for ip in ips:
            print("   http://%s:%d/login" % (ip, ACTIVE_PORT))
    else:
        print("未找到局域网 IP，请用 ipconfig 查看本机 IPv4 地址。")
    print("=" * 64)
    print("服务准备好后会自动打开 Chrome 或 Edge 浏览器。")
    print("按 Ctrl+C 或关闭窗口即可停止服务。")

    if not no_browser:
        threading.Thread(target=open_browser_when_ready, args=(ACTIVE_PORT, url), daemon=True).start()

    try:
        uvicorn.run("main:app", host="0.0.0.0", port=ACTIVE_PORT, log_level="info")
    finally:
        cleanup_files()


if __name__ == "__main__":
    main()