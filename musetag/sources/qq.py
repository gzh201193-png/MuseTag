"""QQ 音乐：搜索、封面与歌词（含部分翻译）。"""

from __future__ import annotations

import base64
import html
import logging
from datetime import datetime

from ..http import HttpError
from ..lyrics import parse_lrc
from ..models import Candidate, SongDetail
from .base import MusicSource, SourceError

log = logging.getLogger(__name__)

SEARCH_URL = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
LYRIC_URL = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
LYRIC_FALLBACK = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric.fcg"

HEADERS = {
    "Referer": "https://y.qq.com/portal/player.html",
    "Origin": "https://y.qq.com",
}


class QQSource(MusicSource):
    key = "qq"
    label = "QQ 音乐"
    short = "QQ"
    color = "#31D0AA"

    # ------------------------------------------------------------------ 搜索
    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        params = {
            "p": 1,
            "n": max(1, min(limit, 50)),
            "w": query,
            "format": "json",
            "cr": 1,
            "t": 0,
            "inCharset": "utf8",
            "outCharset": "utf-8",
        }
        try:
            data = self.http.get_json(SEARCH_URL, params=params, headers=HEADERS)
        except HttpError as exc:
            raise SourceError(f"QQ 音乐搜索失败：{exc}") from exc
        if data.get("code") not in (0, None):
            raise SourceError(f"QQ 音乐搜索失败：code={data.get('code')}")
        payload = data.get("data") or {}
        songs = ((payload.get("song") or {}).get("list")) or []
        if not songs and isinstance(payload.get("body"), dict):
            songs = ((payload["body"].get("song") or {}).get("list")) or []
        candidates: list[Candidate] = []
        seen: set[str] = set()
        for song in songs:
            if not isinstance(song, dict):
                continue
            songmid = song.get("songmid") or song.get("mid") or ""
            title = self.clean_text(song.get("songname") or song.get("name") or song.get("title"))
            if not songmid or not title or songmid in seen:
                continue
            seen.add(songmid)
            singers = song.get("singer") or []
            artists: list[str] = []
            if isinstance(singers, list):
                for singer in singers:
                    name = self.clean_text(singer.get("name") if isinstance(singer, dict) else singer)
                    if name and name not in artists:
                        artists.append(name)
            album = song.get("album") or {}
            album_name = self.clean_text(song.get("albumname") or album.get("name"))
            album_mid = song.get("albummid") or album.get("mid") or ""
            duration = song.get("interval") or 0
            year = ""
            pubtime = song.get("pubtime")
            if pubtime:
                try:
                    year = str(datetime.fromtimestamp(int(pubtime)).year)
                except (ValueError, OSError, OverflowError):
                    year = ""
            candidates.append(
                Candidate(
                    source=self.key,
                    source_id=str(songmid),
                    title=title,
                    artists=artists,
                    album=album_name,
                    duration=float(duration or 0),
                    cover_url=(
                        f"https://y.qq.com/music/photo_new/T002R500x500M000{album_mid}.jpg" if album_mid else ""
                    ),
                    year=year,
                    extra={
                        "songmid": songmid,
                        "songid": song.get("songid"),
                        "albummid": album_mid,
                        "media_mid": song.get("media_mid") or song.get("strMediaMid"),
                        "pay": song.get("pay"),
                    },
                )
            )
        if not candidates:
            raise SourceError("QQ 音乐没有返回结果")
        return candidates

    # ------------------------------------------------------------------ 详情
    def fetch(self, candidate: Candidate) -> SongDetail:
        warnings: list[str] = []
        cover, cover_mime = self.download_cover(candidate.cover_url, "https://y.qq.com/")
        if not cover and candidate.cover_url:
            warnings.append("封面下载失败")

        lyric = ""
        trans = ""
        try:
            lyric, trans = self._lyrics(candidate.source_id, candidate)
        except HttpError as exc:
            warnings.append(f"歌词获取失败：{exc}")
            log.debug("QQ 歌词失败：%s", exc)

        return SongDetail(
            source=self.key,
            source_id=candidate.source_id,
            title=candidate.title,
            artists=candidate.artists,
            album=candidate.album,
            duration=candidate.duration,
            year=candidate.year,
            cover=cover,
            cover_mime=cover_mime,
            lyrics=lyric,
            translation=trans,
            lyrics_source=self.label if lyric else "",
            translation_source=self.label if trans else "",
            extra={"songmid": candidate.source_id, "cover_url": candidate.cover_url},
            warnings=warnings,
        )

    def fetch_lyrics(self, candidate: Candidate) -> tuple[str, str]:
        """只取歌词，不下载封面，供歌词补全使用。"""
        return self._lyrics(candidate.source_id, candidate)

    def _lyrics(self, songmid: str, candidate: Candidate) -> tuple[str, str]:
        base_params = {"songmid": songmid, "format": "json", "nobase64": 1, "g_tk": 5381}
        data: dict = {}
        last_error: Exception | None = None
        for url in (LYRIC_URL, LYRIC_FALLBACK):
            try:
                data = self.http.get_json(url, params=base_params, headers=HEADERS, cache_ttl=3600)
                if data:
                    break
            except HttpError as exc:
                last_error = exc
                continue
        if not data:
            if last_error:
                raise last_error
            return "", ""
        lyric = self._decode_lyric(data.get("lyric") or "")
        trans = self._decode_lyric(data.get("trans") or "")
        if lyric and parse_lrc(lyric).is_empty:
            lyric = ""
        if trans and parse_lrc(trans).is_empty:
            trans = ""
        return lyric, trans

    @staticmethod
    def _decode_lyric(value: str) -> str:
        value = html.unescape((value or "").replace("\ufeff", "")).strip()
        if not value:
            return ""
        if value.startswith("["):
            return value
        # 少数情况下接口仍返回 base64
        try:
            padded = value + "=" * (-len(value) % 4)
            decoded = base64.b64decode(padded, validate=False)
            text = decoded.decode("utf-8", "replace")
            if text.lstrip().startswith("["):
                return text
        except Exception:
            pass
        return value
