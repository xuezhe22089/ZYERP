"""进程内后台服务管理。

在桌面进程内用守护线程运行 uvicorn，加载 main:app。
不调用 webbrowser，不 import run_server。
"""

import json
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PID_FILE = DATA_DIR / "server.pid"
PORT_FILE = DATA_DIR / "server.port"

# 保证 main:app 可导入（PyInstaller 冻结时资源目录另行处理）
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
os.chdir(str(BASE_DIR))
from version import APP_VERSION

# pythonw / 无控制台启动时 sys.stdout、sys.stderr 为 None，uvicorn 的默认日志写 stdout 会崩溃，
# 这里重定向到 data 目录下的日志文件。
try:
    DATA_DIR.mkdir(exist_ok=True)
    if sys.stdout is None:
        sys.stdout = open(str(DATA_DIR / "desktop.out.log"), "a", encoding="utf-8",
                          errors="replace", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(str(DATA_DIR / "desktop.err.log"), "a", encoding="utf-8",
                          errors="replace", buffering=1)
except Exception:
    pass


def _port_open(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.4)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def _port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _probe_health(port, timeout=2.0):
    """探测已有服务是否为本项目 zyerp 服务，返回 (is_zyerp, health_dict)。"""
    url = "http://127.0.0.1:%d/api/health" % port
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ZYERP-Desktop/" + APP_VERSION})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if isinstance(payload, dict) and (payload.get("app") == "zyerp" or payload.get("ok") is True):
            return True, payload
        return False, payload
    except Exception:
        return False, None


class BackendServer(object):
    """后台服务句柄。

    属性:
        port: 实际端口
        owned: True 表示本进程启动并负责停止；False 表示复用已有服务
        health: 最近一次健康检查 dict
    """

    def __init__(self, preferred_port=None):
        self.preferred_port = preferred_port
        self.port = None
        self.owned = False
        self.health = None
        self._server = None
        self._thread = None

    # ---------------- 端口选择 ----------------

    def _choose_port(self):
        if self.preferred_port:
            return int(self.preferred_port), True

        # 8000 被占用时先探测是否为已有 zyerp 服务
        if _port_open(8000):
            is_zyerp, health = _probe_health(8000)
            if is_zyerp:
                self.health = health
                return 8000, False

        for port in range(8000, 8021):
            if not _port_open(port) and _port_free(port):
                return port, True
        raise RuntimeError("8000 到 8020 端口均被占用，无法启动本地服务")

    # ---------------- 生命周期 ----------------

    def start(self):
        import uvicorn

        self.port, self.owned = self._choose_port()

        if not self.owned:
            # 复用已有服务，不需要再起 uvicorn 线程
            return self.port

        config = uvicorn.Config(
            "main:app",
            host="0.0.0.0",
            port=self.port,
            log_level="warning",
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

        DATA_DIR.mkdir(exist_ok=True)
        try:
            PID_FILE.write_text(str(os.getpid()))
            PORT_FILE.write_text(str(self.port))
        except Exception:
            pass
        return self.port

    def wait_ready(self, timeout=20.0):
        """阻塞等待 /api/health 就绪。超时 raise RuntimeError。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.owned:
                self.health = self._probe(self.port)
                if self.health is not None:
                    return True
            else:
                is_zyerp, health = _probe_health(self.port, timeout=1.0)
                if is_zyerp:
                    self.health = health
                    return True
            time.sleep(0.3)
        raise RuntimeError("本地服务启动超时，请检查后端是否正常")

    @staticmethod
    def _probe(port):
        _, health = _probe_health(port)
        return health

    def stop(self):
        """停止本进程启动的服务；复用的服务不动。"""
        if not self.owned:
            return
        try:
            if self._server is not None:
                self._server.should_exit = True
        except Exception:
            pass
        try:
            if PID_FILE.exists() and PID_FILE.read_text().strip() == str(os.getpid()):
                PID_FILE.unlink()
            if PORT_FILE.exists() and PORT_FILE.read_text().strip() == str(self.port):
                PORT_FILE.unlink()
        except Exception:
            pass
        self._server = None
        self._thread = None
