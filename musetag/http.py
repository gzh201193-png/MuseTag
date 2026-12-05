"""HTTP 客户端：连接池复用、并发闸门、代理、缓存与 Cookie。

优先使用 urllib3 的 PoolManager：同一音源的多次请求会复用 TLS 连接，
比每次 urllib 重新握手快很多；缺少 urllib3 时退回标准库实现。
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

try:  # 打包版和源码版都内置了 urllib3
    import urllib3
    from urllib3.util import Timeout as PoolTimeout

    try:
        import certifi
    except Exception:  # pragma: no cover
        certifi = None
    HAS_POOL = True
except Exception:  # pragma: no cover
    urllib3 = None
    PoolTimeout = None
    certifi = None
    HAS_POOL = False


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, url: str = ""):
        super().__init__(message)
        self.status = status
        self.url = url


def _throttled(func):
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        with self._semaphore:
            return func(self, *args, **kwargs)

    return wrapper


class HttpClient:
    def __init__(
        self,
        proxy: str = "",
        timeout: int = 12,
        retries: int = 2,
        max_concurrent: int = 12,
    ):
        self.proxy = (proxy or "").strip()
        if self.proxy and "://" not in self.proxy:
            self.proxy = "http://" + self.proxy
        self.timeout = timeout
        self.retries = max(0, retries)
        self._insecure = False
        self._pool_lock = threading.Lock()
        self._pool = None
        self._cache: dict[str, tuple[float, bytes]] = {}
        self._cache_lock = threading.Lock()
        self._cookies: dict[str, dict[str, str]] = {}
        self._cookie_lock = threading.Lock()
        # 全局请求闸门：即使上层并发任务很多，也不会瞬间打出几十个请求
        self._semaphore = threading.BoundedSemaphore(max(1, int(max_concurrent)))
        if HAS_POOL:
            self._ensure_pool()

    # ------------------------------------------------------------------ 连接池
    def _ensure_pool(self):
        if not HAS_POOL:
            return
        with self._pool_lock:
            if self._pool is not None:
                return
            cert_reqs = "CERT_NONE" if self._insecure else "CERT_REQUIRED"
            ca_certs = certifi.where() if (certifi is not None and not self._insecure) else None
            kwargs = {
                "num_pools": 32,
                "maxsize": 64,
                "block": False,
                "retries": False,
                "cert_reqs": cert_reqs,
                "timeout": PoolTimeout(connect=self.timeout, read=self.timeout),
            }
            if ca_certs:
                kwargs["ca_certs"] = ca_certs
            try:
                if self.proxy:
                    self._pool = urllib3.ProxyManager(self.proxy, **kwargs)
                else:
                    self._pool = urllib3.PoolManager(**kwargs)
            except Exception as exc:
                log.warning("连接池初始化失败，改用标准库：%s", exc)
                self._pool = None
                self._insecure = True

    def _reset_pool(self, insecure: bool):
        with self._pool_lock:
            self._pool = None
            self._insecure = insecure

    @staticmethod
    def _host(url: str) -> str:
        return urllib.parse.urlsplit(url).netloc

    def _cookie_header(self, host: str) -> str:
        with self._cookie_lock:
            cookies = dict(self._cookies.get(host) or {})
        return "; ".join(f"{key}={value}" for key, value in cookies.items())

    def _store_cookies(self, host: str, response) -> None:
        try:
            values = response.headers.getlist("Set-Cookie")
        except Exception:
            value = response.headers.get("Set-Cookie")
            values = [value] if value else []
        if not values:
            return
        with self._cookie_lock:
            jar = self._cookies.setdefault(host, {})
            for value in values:
                first = (value or "").split(";", 1)[0]
                if "=" not in first:
                    continue
                name, cookie_value = first.split("=", 1)
                name = name.strip()
                if name:
                    jar[name] = cookie_value.strip()

    # ------------------------------------------------------------------ 请求
    @_throttled
    def request(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: dict[str, Any] | bytes | None = None,
        method: str | None = None,
        timeout: int | None = None,
        retries: int | None = None,
        use_cache: bool = False,
        cache_ttl: int = 600,
    ) -> bytes:
        if params:
            query = urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None},
                doseq=True,
                quote_via=urllib.parse.quote,
            )
            url = f"{url}{'&' if '?' in url else '?'}{query}"

        body: bytes | None
        if isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode("utf-8")
        elif isinstance(data, bytes):
            body = data
        else:
            body = None
        if method is None:
            method = "POST" if body is not None else "GET"

        # POST 的搜索词在 body 里，缓存键必须包含 body，否则不同查询会命中同一份结果
        cache_key = f"{method} {url}"
        if body:
            cache_key += " " + hashlib.sha1(body).hexdigest()
        if use_cache:
            with self._cache_lock:
                cached = self._cache.get(cache_key)
                if cached and time.time() - cached[0] < cache_ttl:
                    return cached[1]

        request_headers = {
            "User-Agent": DEFAULT_UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        }
        if headers:
            request_headers.update({k: v for k, v in headers.items() if v is not None})
        host = self._host(url)
        if "Cookie" not in request_headers:
            stored = self._cookie_header(host)
            if stored:
                request_headers["Cookie"] = stored

        if isinstance(data, dict):
            request_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        if not HAS_POOL:
            return self._request_urllib(
                url, method, request_headers, body, timeout, retries, use_cache, cache_ttl, cache_key
            )

        attempts = self.retries if retries is None else max(0, retries)
        last_error: Exception | None = None
        self._ensure_pool()
        for attempt in range(attempts + 1):
            try:
                response = self._pool.request(
                    method,
                    url,
                    headers=request_headers,
                    body=body,
                    timeout=PoolTimeout(connect=timeout or self.timeout, read=timeout or self.timeout),
                    redirect=True,
                    retries=False,
                    preload_content=True,
                    decode_content=True,
                )
                self._store_cookies(host, response)
                if response.status >= 400:
                    detail = (response.data or b"")[:300].decode("utf-8", "replace")
                    last_error = HttpError(
                        f"HTTP {response.status} {detail}".strip(), status=response.status, url=url
                    )
                    if response.status in (408, 429) or 500 <= response.status < 600:
                        if attempt < attempts:
                            time.sleep(0.5 * (attempt + 1))
                            continue
                    raise last_error
                raw = response.data or b""
                if use_cache:
                    with self._cache_lock:
                        self._cache[cache_key] = (time.time(), raw)
                return raw
            except HttpError:
                raise
            except Exception as exc:
                message = str(exc)
                if "CERTIFICATE_VERIFY_FAILED" in message or "certificate verify failed" in message:
                    if not self._insecure:
                        log.warning("SSL 证书校验失败，改用不校验模式重试：%s", message)
                        self._reset_pool(insecure=True)
                        self._ensure_pool()
                        continue
                last_error = HttpError(f"网络错误：{exc}", url=url)
                if attempt < attempts:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                break
        if isinstance(last_error, HttpError):
            raise last_error
        raise HttpError(f"请求失败：{last_error}", url=url)

    def _request_urllib(
        self,
        url: str,
        method: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: int | None,
        retries: int | None,
        use_cache: bool,
        cache_ttl: int,
        cache_key: str,
    ) -> bytes:
        """没有 urllib3 时的标准库降级实现。"""
        attempts = self.retries if retries is None else max(0, retries)
        last_error: Exception | None = None
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        for attempt in range(attempts + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as response:
                    raw = response.read()
                    encoding = response.headers.get("Content-Encoding", "")
                    if "gzip" in encoding:
                        import gzip

                        raw = gzip.decompress(raw)
                    elif "deflate" in encoding:
                        import zlib

                        raw = zlib.decompress(raw)
                    if use_cache:
                        with self._cache_lock:
                            self._cache[cache_key] = (time.time(), raw)
                    return raw
            except urllib.error.HTTPError as exc:
                last_error = HttpError(f"HTTP {exc.code}", status=exc.code, url=url)
                if exc.code in (408, 429) or 500 <= exc.code < 600:
                    if attempt < attempts:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                raise last_error
            except Exception as exc:
                last_error = HttpError(f"网络错误：{exc}", url=url)
                if attempt < attempts:
                    time.sleep(0.6 * (attempt + 1))
                    continue
                break
        raise last_error if isinstance(last_error, HttpError) else HttpError(str(last_error))

    # ------------------------------------------------------------------ 便捷
    def get_bytes(self, url: str, **kwargs) -> bytes:
        return self.request(url, **kwargs)

    def get_text(self, url: str, encoding: str | None = None, use_cache: bool = True, **kwargs) -> str:
        raw = self.request(url, use_cache=use_cache, **kwargs)
        if encoding:
            return raw.decode(encoding, "replace")
        for candidate in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(candidate)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "replace")

    def get_json(self, url: str, use_cache: bool = True, **kwargs) -> dict:
        raw = self.request(url, use_cache=use_cache, **kwargs)
        text = raw.decode("utf-8-sig", "replace").strip()
        if not text:
            raise HttpError("接口返回空内容", url=url)
        if text[0] not in "[{":
            start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
            if start >= 0:
                text = text[start:]
            text = text.strip().rstrip(");")
        try:
            return json.loads(text)
        except ValueError as exc:
            snippet = text[:200].replace("\n", " ")
            raise HttpError(f"接口返回无法解析：{snippet}", url=url) from exc

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()
