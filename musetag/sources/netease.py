"""网易云音乐：搜索、详情、封面、原文歌词与翻译歌词。"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from ..http import HttpError
from ..lyrics import parse_lrc
from ..models import Candidate, SongDetail
from .base import MusicSource, SourceError

log = logging.getLogger(__name__)

SEARCH_URL = "https://music.163.com/api/search/get/web"
SEARCH_FALLBACK = "https://music.163.com/api/search/get"
CLOUD_SEARCH = "https://music.163.com/api/cloudsearch/pc"
DETAIL_URL = "https://music.163.com/api/song/detail"
LYRIC_URL = "https://music.163.com/api/song/lyric"

HEADERS = {
    "Referer": "https://music.163.com/",
    "Origin": "https://music.163.com",
    "Cookie": "os=pc; appver=2.0.2; osver=Microsoft-Windows-10-Professional-build-19045-64bit",
}


class NetEaseSource(MusicSource):
    key = "netease"
    label = "网易云音乐"
    short = "网易云"
    color = "#FF4D6D"

    # 网易云接口对突发并发比较敏感；跨线程稍微拉开请求间隔，换取稳定性
    _gate = threading.Lock()
    _last_call = 0.0
    _min_interval = 0.12

    @classmethod
    def _throttle(cls) -> None:
        with cls._gate:
            now = time.monotonic()
            wait = cls._min_interval - (now - cls._last_call)
            if wait > 0:
                time.sleep(wait)
            cls._last_call = time.monotonic()

    # ------------------------------------------------------------------ 搜索
    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        self._throttle()
        songs: list[dict] = []
        errors: list[str] = []
        # 新版 cloudsearch 是 POST，稳定性更好，优先使用
        try:
            data = self.http.get_json(
                CLOUD_SEARCH,
                data={"s": query, "type": 1, "limit": limit, "offset": 0, "total": "true"},
                headers=HEADERS,
            )
            songs = self._song_list(data)
        except HttpError as exc:
            errors.append(str(exc))
            log.debug("网易云 cloudsearch 失败：%s", exc)
        if not songs:
            params = {"s": query, "type": 1, "limit": max(1, min(limit, 50)), "offset": 0, "total": "true"}
            try:
                data = self.http.get_json(SEARCH_URL, params=params, headers=HEADERS)
                songs = self._song_list(data)
            except HttpError as exc:
                errors.append(str(exc))
                log.debug("网易云 web 搜索失败：%s", exc)
        if not songs:
            try:
                data = self.http.get_json(
                    SEARCH_FALLBACK,
                    data={"s": query, "type": 1, "limit": limit, "offset": 0},
                    headers=HEADERS,
                )
                songs = self._song_list(data)
            except HttpError as exc:
                errors.append(str(exc))
        if not songs:
            detail = "；".join(errors[-1:]) if errors else "没有返回结果"
            raise SourceError(f"网易云搜索失败：{detail}")
        return [self._to_candidate(song) for song in songs if song.get("id")]

    @staticmethod
    def _song_list(data: dict) -> list[dict]:
        result = data.get("result") or {}
        songs = result.get("songs") or []
        if not isinstance(songs, list):
            return []
        return [song for song in songs if isinstance(song, dict)]

    def _to_candidate(self, song: dict) -> Candidate:
        album = song.get("album") or song.get("al") or {}
        artists = self._artists(song)
        duration = song.get("duration") or song.get("dt") or 0
        cover = album.get("picUrl") or ""
        year = ""
        publish = album.get("publishTime") or song.get("publishTime")
        if publish:
            try:
                year = str(datetime.fromtimestamp(int(publish) / 1000).year)
            except (ValueError, OSError, OverflowError):
                year = ""
        return Candidate(
            source=self.key,
            source_id=str(song.get("id")),
            title=self.clean_text(song.get("name")),
            artists=artists,
            album=self.clean_text(album.get("name")),
            duration=float(duration) / 1000.0 if duration else 0.0,
            cover_url=cover,
            year=year,
            extra={"album_id": album.get("id"), "popularity": song.get("popularity") or song.get("pop")},
        )

    @staticmethod
    def _artists(song: dict) -> list[str]:
        raw = song.get("artists") or song.get("ar") or []
        result: list[str] = []
        for artist in raw:
            if isinstance(artist, dict):
                name = (artist.get("name") or "").strip()
            else:
                name = str(artist).strip()
            # 网易云偶发把 "Ash" 写成 "A s h"，还原成正常拼写
            parts = name.split()
            if len(parts) > 1 and all(len(part) == 1 for part in parts):
                name = "".join(parts)
            if name and name not in result:
                result.append(name)
        return result

    # ------------------------------------------------------------------ 详情
    def fetch(self, candidate: Candidate) -> SongDetail:
        self._throttle()
        song: dict = {}
        warnings: list[str] = []
        try:
            data = self.http.get_json(
                DETAIL_URL,
                params={"ids": f"[{candidate.source_id}]"},
                headers=HEADERS,
            )
            songs = data.get("songs") or []
            if songs:
                song = songs[0]
        except HttpError as exc:
            warnings.append(f"详情获取失败：{exc}")
            log.debug("网易云详情失败：%s", exc)

        title = self.clean_text(song.get("name")) or candidate.title
        album = song.get("album") or song.get("al") or {}
        artists = self._artists(song) or candidate.artists
        duration = song.get("duration") or song.get("dt") or 0
        if not duration:
            duration = int(candidate.duration * 1000)
        else:
            duration = float(duration)
        album_name = self.clean_text(album.get("name")) or candidate.album
        cover_url = album.get("picUrl") or candidate.cover_url
        year = candidate.year
        publish = album.get("publishTime")
        if publish:
            try:
                year = str(datetime.fromtimestamp(int(publish) / 1000).year)
            except (ValueError, OSError, OverflowError):
                pass
        track = str(song.get("no") or "") if song.get("no") else ""

        cover, cover_mime = self.download_cover(cover_url, HEADERS["Referer"])
        if not cover and cover_url:
            warnings.append("封面下载失败")

        lyrics = ""
        translation = ""
        translation_source = ""
        try:
            lyrics, translation = self._lyrics(candidate.source_id)
            if translation:
                translation_source = self.label
        except HttpError as exc:
            warnings.append(f"歌词获取失败：{exc}")
            log.debug("网易云歌词失败：%s", exc)

        return SongDetail(
            source=self.key,
            source_id=candidate.source_id,
            title=title,
            artists=artists,
            album=album_name,
            duration=duration / 1000.0,
            year=year,
            track=track,
            cover=cover,
            cover_mime=cover_mime,
            lyrics=lyrics,
            translation=translation,
            lyrics_source=self.label if lyrics else "",
            translation_source=translation_source,
            extra={"album_id": album.get("id"), "cover_url": cover_url},
            warnings=warnings,
        )

    def fetch_lyrics(self, candidate: Candidate) -> tuple[str, str]:
        """只取歌词，不下载封面，供歌词补全使用。"""
        return self._lyrics(candidate.source_id)

    def _lyrics(self, song_id: str) -> tuple[str, str]:
        self._throttle()
        data = self.http.get_json(
            LYRIC_URL,
            params={"id": song_id, "lv": -1, "tv": -1, "kv": -1},
            headers=HEADERS,
            cache_ttl=3600,
        )
        if data.get("code") != 200:
            return "", ""
        if data.get("nolyric") or data.get("uncollected"):
            return "", ""
        lrc = (data.get("lrc") or {}).get("lyric") or ""
        tlyric = (data.get("tlyric") or {}).get("lyric") or ""
        lrc = lrc.replace("\ufeff", "").strip()
        tlyric = tlyric.replace("\ufeff", "").strip()
        # 翻译只有标签没有正文时视为空
        if tlyric and parse_lrc(tlyric).is_empty:
            tlyric = ""
        return lrc, tlyric
