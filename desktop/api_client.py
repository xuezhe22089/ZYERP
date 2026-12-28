"""HTTP 客户端：调用本地 FastAPI 后端，管理会话 cookie。

只用标准库（urllib + cookiejar），不引入 requests。
"""

import http.client
import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request

from version import APP_VERSION


class ApiError(Exception):
    """接口错误。message 为后端 detail 中文提示。"""

    def __init__(self, message, status=None):
        super(ApiError, self).__init__(message)
        self.message = message
        self.status = status

    def __str__(self):
        return self.message


class ApiClient(object):
    """同步 API 客户端。

    属性:
        base_url: str
        user: dict | None  # 登录后用户信息 {id, username, display_name, role}
    """

    def __init__(self, base_url="http://127.0.0.1:8000", timeout=90):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.user = None
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar)
        )

    def set_base_url(self, base_url):
        self.base_url = base_url.rstrip("/")

    # ---------------- 内部 ----------------

    def _build_url(self, path, params=None):
        url = self.base_url + path
        if params:
            clean = {}
            for key, value in params.items():
                if value is None:
                    continue
                clean[key] = value
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        return url

    def _request_raw(self, method, path, data=None, params=None, timeout=None):
        url = self._build_url(path, params)
        body = None
        headers = {
            "User-Agent": "ZYERP-Desktop/" + APP_VERSION,
            "Accept": "application/json",
        }
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            resp = self._opener.open(req, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            detail = self._extract_detail(exc)
            raise ApiError(detail, status=exc.code)
        except urllib.error.URLError as exc:
            raise ApiError("无法连接本地服务: %s" % exc.reason, status=None)
        except (http.client.HTTPException, OSError, TimeoutError) as exc:
            raise ApiError("本地服务连接中断: %s" % exc, status=None)
        try:
            raw = resp.read()
        except (http.client.HTTPException, OSError, TimeoutError) as exc:
            raise ApiError("读取本地服务响应失败: %s" % exc, status=None)
        return raw, resp

    @staticmethod
    def _extract_detail(exc):
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = payload.get("detail")
            if isinstance(detail, list):
                return "; ".join(str(x) for x in detail)
            if detail:
                return str(detail)
        except Exception:
            pass
        return "请求失败（HTTP %s）" % exc.code

    # ---------------- 公开方法 ----------------

    def request(self, method, path, data=None, params=None, raw=False, timeout=None):
        """发起请求，返回 dict/list/bytes。"""
        raw_body, resp = self._request_raw(method, path, data=data, params=params, timeout=timeout)
        if raw:
            return raw_body
        if not raw_body:
            return {}
        try:
            return json.loads(raw_body.decode("utf-8"))
        except ValueError:
            return {"_raw": raw_body.decode("utf-8", errors="replace")}

    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def get_html(self, path, params=None):
        """请求网页端打印页面，返回完整 HTML 文本。"""
        raw_body, _resp = self._request_raw("GET", path, params=params)
        return raw_body.decode("utf-8", errors="replace")

    def post(self, path, data=None):
        return self.request("POST", path, data=data)

    def put(self, path, data=None):
        return self.request("PUT", path, data=data)

    def download(self, path, params=None, save_path=None):
        """下载文件。

        返回 {"path": 路径或 None, "name": 建议文件名, "size": 字节数}。
        save_path 为 None 时由调用方先弹保存框，本方法只解析建议文件名。
        """
        raw_body, resp = self._request_raw("GET", path, params=params)
        name = self._filename_from_headers(resp.headers)
        size = len(raw_body)
        if save_path:
            with open(save_path, "wb") as fh:
                fh.write(raw_body)
            return {"path": save_path, "name": name, "size": size}
        return {"path": None, "name": name, "size": size}

    @staticmethod
    def _filename_from_headers(headers):
        disposition = headers.get("Content-Disposition", "")
        if "filename=" in disposition:
            part = disposition.split("filename=", 1)[1].strip(' ";')
            if part:
                try:
                    return urllib.parse.unquote(part)
                except Exception:
                    return part
        return "导出文件"

    def login(self, username, password):
        """登录，成功后写入 self.user，返回 user dict。失败 raise ApiError。"""
        result = self.post("/api/login", {"username": username.strip(), "password": password})
        user = result.get("user") if isinstance(result, dict) else None
        if not user:
            raise ApiError("登录响应异常", status=200)
        self.user = user
        return user

    def logout(self):
        try:
            self.post("/api/logout")
        except ApiError:
            pass
        self.user = None
        for cookie in list(self._cookie_jar):
            self._cookie_jar.clear(cookie.domain, cookie.path, cookie.name)

    def me(self):
        """获取当前登录用户；未登录 raise ApiError(status=401)。"""
        user = self.get("/api/me")
        self.user = user
        return user
