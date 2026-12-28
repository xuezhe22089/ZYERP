# -*- coding: utf-8 -*-
"""本机端口探测与局域网 IPv4 收集工具。"""

import socket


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


def get_lan_ips(default_route_first=False):
    """返回去重后的局域网 IPv4，过滤回环与链路本地地址。"""
    ips = []

    def add(ip):
        if ip and ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
            ips.append(ip)

    def add_default_route():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(("10.255.255.255", 1))
                add(sock.getsockname()[0])
            finally:
                sock.close()
        except Exception:
            pass

    def add_hostname():
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add(info[4][0])
        except Exception:
            pass

    if default_route_first:
        add_default_route()
        add_hostname()
    else:
        add_hostname()
        add_default_route()
    return ips