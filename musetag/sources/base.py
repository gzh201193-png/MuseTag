"""音乐源公共接口。"""

from __future__ import annotations

import html
import logging

from ..http import HttpClient, HttpError
from ..images import image_mime
from ..models import Candidate, SongDetail

log = logging.getLogger(__name__)


class SourceError(RuntimeError):
    pass


class MusicSource:
    key = ""
    label = ""
    short = ""
    color = "#888888"

    def __init__(self, http: HttpClient):
        self.http = http

    # 子类实现 -----------------------------------------------------------
    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        raise NotImplementedError

    def fetch(self, candidate: Candidate) -> SongDetail:
        raise NotImplementedError

    # 工具 ---------------------------------------------------------------
    def download_cover(self, url: str, referer: str = "") -> tuple[bytes, str]:
        if not url:
            return b"", ""
        url = url.replace("{size}", "480")
        if url.startswith("//"):
            url = "https:" + url
        try:
            headers = {"Referer": referer} if referer else {}
            raw = self.http.get_bytes(url, headers=headers, use_cache=True, cache_ttl=3600)
        except HttpError as exc:
            log.debug("%s 封面下载失败：%s", self.label, exc)
            return b"", ""
        if not raw or len(raw) < 512 or len(raw) > 15 * 1024 * 1024:
            return b"", ""
        mime = image_mime(raw)
        if not mime:
            return b"", ""
        return raw, mime

    @staticmethod
    def clean_text(value: str | None) -> str:
        if not value:
            return ""
        return html.unescape(str(value)).strip()
