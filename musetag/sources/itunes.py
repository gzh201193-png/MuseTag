"""iTunes / Apple Music：搜索、专辑封面与曲目信息（歌词由网易云补全）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from ..http import HttpError
from ..models import Candidate, SongDetail
from ..parser import split_artists
from .base import MusicSource, SourceError

log = logging.getLogger(__name__)

SEARCH_URL = "https://itunes.apple.com/search"
HEADERS = {
    "Referer": "https://music.apple.com/",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


class iTunesSource(MusicSource):
    key = "itunes"
    label = "iTunes"
    short = "iTunes"
    color = "#C084FC"

    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        country = "cn" if _CJK_RE.search(query) else "us"
        data = self._search_country(query, limit, country)
        if not data and country != "us":
            data = self._search_country(query, limit, "us")
        results = (data or {}).get("results") or []
        candidates: list[Candidate] = []
        seen: set[str] = set()
        for item in results:
            if not isinstance(item, dict) or item.get("kind") != "song":
                continue
            track_id = item.get("trackId")
            title = self.clean_text(item.get("trackName"))
            if not track_id or not title or str(track_id) in seen:
                continue
            seen.add(str(track_id))
            artists = split_artists(self.clean_text(item.get("artistName")))
            artwork = self.clean_text(item.get("artworkUrl100"))
            artwork = re.sub(r"/\d+x\d+bb\.", "/600x600bb.", artwork)
            year = ""
            release = self.clean_text(item.get("releaseDate"))
            if len(release) >= 4 and release[:4].isdigit():
                year = release[:4]
            duration = float(item.get("trackTimeMillis") or 0) / 1000.0
            candidates.append(
                Candidate(
                    source=self.key,
                    source_id=str(track_id),
                    title=title,
                    artists=artists,
                    album=self.clean_text(item.get("collectionName")),
                    duration=duration,
                    cover_url=artwork,
                    year=year,
                    extra={
                        "track_number": item.get("trackNumber"),
                        "genre": item.get("primaryGenreName"),
                        "preview_url": item.get("previewUrl"),
                        "track_view_url": item.get("trackViewUrl"),
                    },
                )
            )
        if not candidates:
            raise SourceError("iTunes 没有返回结果")
        return candidates

    def _search_country(self, query: str, limit: int, country: str) -> dict:
        try:
            return self.http.get_json(
                SEARCH_URL,
                params={
                    "term": query,
                    "entity": "song",
                    "media": "music",
                    "limit": max(1, min(50, limit)),
                    "country": country,
                },
                headers=HEADERS,
                cache_ttl=1800,
            )
        except HttpError as exc:
            raise SourceError(f"iTunes 搜索失败：{exc}") from exc

    def fetch(self, candidate: Candidate) -> SongDetail:
        warnings: list[str] = []
        cover, cover_mime = self.download_cover(candidate.cover_url, "https://music.apple.com/")
        if not cover and candidate.cover_url:
            warnings.append("封面下载失败")
        track = candidate.extra.get("track_number") or ""
        genre = candidate.extra.get("genre") or ""
        return SongDetail(
            source=self.key,
            source_id=candidate.source_id,
            title=candidate.title,
            artists=candidate.artists,
            album=candidate.album,
            duration=candidate.duration,
            year=candidate.year,
            track=str(track) if track else "",
            genre=genre,
            cover=cover,
            cover_mime=cover_mime,
            lyrics="",
            translation="",
            lyrics_source="",
            translation_source="",
            extra={
                "cover_url": candidate.cover_url,
                "preview_url": candidate.extra.get("preview_url"),
                "track_view_url": candidate.extra.get("track_view_url"),
            },
            warnings=warnings,
        )
