"""酷狗音乐：搜索、歌曲信息、封面与 LRC 歌词。"""

from __future__ import annotations

import base64
import json
import logging
import re
import zlib

from ..http import HttpError
from ..models import Candidate, SongDetail
from ..parser import normalize, split_artists, title_similarity
from .base import MusicSource, SourceError

log = logging.getLogger(__name__)

SEARCH_URL = "https://songsearch.kugou.com/song_search_v2"
INFO_URL = "https://m.kugou.com/app/i/getSongInfo.php"
LYRIC_SEARCH_URL = "https://krcs.kugou.com/search"
LYRIC_DOWNLOAD_URL = "https://lyrics.kugou.com/download"

HEADERS = {
    "Referer": "https://www.kugou.com/",
    "Origin": "https://www.kugou.com",
}
KRC_KEY = bytes(
    [64, 71, 97, 119, 94, 50, 116, 71, 81, 54, 49, 45, 206, 210, 110, 105]
)
_KRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_KRC_TAG_RE = re.compile(r"<[^>]*>")
MOBILE_HEADERS = {
    "Referer": "https://m.kugou.com/",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
    ),
}


class KugouSource(MusicSource):
    key = "kugou"
    label = "酷狗音乐"
    short = "酷狗"
    color = "#3B9EFF"

    # ------------------------------------------------------------------ 搜索
    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        params = {
            "keyword": query,
            "page": 1,
            "pagesize": max(1, min(limit, 50)),
            "platform": "WebFilter",
            "userid": 0,
            "clientver": 2000,
            "iscorrection": 1,
        }
        try:
            data = self.http.get_json(SEARCH_URL, params=params, headers=HEADERS)
        except HttpError as exc:
            raise SourceError(f"酷狗搜索失败：{exc}") from exc
        if data.get("status") != 1:
            message = data.get("error_msg") or data.get("errmsg") or "接口返回异常"
            raise SourceError(f"酷狗搜索失败：{message}")
        items = ((data.get("data") or {}).get("lists")) or []
        candidates: list[Candidate] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            file_hash = item.get("FileHash") or item.get("EMixSongID") or ""
            title = self.clean_text(item.get("SongName"))
            if not file_hash or not title or file_hash in seen:
                continue
            seen.add(file_hash)
            artists = split_artists(self.clean_text(item.get("SingerName")))
            if not artists:
                artists = split_artists(self.clean_text(item.get("FileName")).split(" - ")[0])
            cover = item.get("Image") or item.get("AlbumImage") or ""
            year = ""
            publish_date = item.get("PublishDate") or ""
            if publish_date[:4].isdigit():
                year = publish_date[:4]
            candidates.append(
                Candidate(
                    source=self.key,
                    source_id=file_hash,
                    title=title,
                    artists=artists,
                    album=self.clean_text(item.get("AlbumName")),
                    duration=float(item.get("Duration") or 0),
                    cover_url=cover,
                    year=year,
                    extra={
                        "hash": file_hash,
                        "album_id": item.get("AlbumID"),
                        "mixsongid": item.get("MixSongID"),
                        "privilege": item.get("Privilege"),
                        "file_name": item.get("FileName"),
                        "ori_other_name": item.get("OriOtherName"),
                    },
                )
            )
        if not candidates:
            raise SourceError("酷狗没有返回结果")
        return candidates

    # ------------------------------------------------------------------ 详情
    def fetch(self, candidate: Candidate) -> SongDetail:
        info: dict = {}
        warnings: list[str] = []
        song_hash = candidate.extra.get("hash") or candidate.source_id
        try:
            data = self.http.get_json(
                INFO_URL,
                params={"cmd": "playInfo", "hash": song_hash},
                headers=MOBILE_HEADERS,
                cache_ttl=1800,
            )
            if isinstance(data, dict):
                info = data
        except HttpError as exc:
            warnings.append(f"歌曲信息获取失败：{exc}")
            log.debug("酷狗详情失败：%s", exc)

        title = candidate.title or self.clean_text(info.get("songName"))
        artists = split_artists(self.clean_text(info.get("author_name"))) or candidate.artists
        album = candidate.album or self.clean_text(info.get("albumName"))
        duration = float(info.get("timeLength") or 0) or candidate.duration
        cover_url = candidate.cover_url or info.get("album_img") or info.get("imgUrl") or ""
        cover, cover_mime = self.download_cover(cover_url, HEADERS["Referer"])
        if not cover and cover_url:
            warnings.append("封面下载失败")

        lyrics = ""
        translation = ""
        try:
            lyrics, translation = self._fetch_lyrics(song_hash, candidate)
        except HttpError as exc:
            warnings.append(f"歌词获取失败：{exc}")
            log.debug("酷狗歌词失败：%s", exc)

        return SongDetail(
            source=self.key,
            source_id=candidate.source_id,
            title=title,
            artists=artists,
            album=album,
            duration=duration,
            year=candidate.year,
            cover=cover,
            cover_mime=cover_mime,
            lyrics=lyrics,
            translation=translation,
            lyrics_source=self.label if lyrics else "",
            translation_source=self.label if translation else "",
            extra={"hash": song_hash, "cover_url": cover_url, "album_id": candidate.extra.get("album_id")},
            warnings=warnings,
        )

    # ------------------------------------------------------------------ 歌词
    def fetch_lyrics(self, candidate: Candidate) -> tuple[str, str]:
        """只取歌词和翻译，不下载封面，供歌词补全使用。"""
        song_hash = candidate.extra.get("hash") or candidate.source_id
        return self._fetch_lyrics(song_hash, candidate)

    def _fetch_lyrics(self, song_hash: str, candidate: Candidate) -> tuple[str, str]:
        candidates = self._lyric_candidates(song_hash, candidate)
        if not candidates:
            return "", ""
        best = candidates[0]
        for fmt in ("krc", "lrc"):
            try:
                data = self.http.get_json(
                    LYRIC_DOWNLOAD_URL,
                    params={
                        "ver": 1,
                        "client": "pc",
                        "id": best.get("id"),
                        "accesskey": best.get("accesskey"),
                        "fmt": fmt,
                        "charset": "utf8",
                    },
                    headers=HEADERS,
                    cache_ttl=3600,
                )
            except HttpError as exc:
                log.debug("酷狗歌词下载失败：%s", exc)
                continue
            if data.get("status") != 200:
                continue
            content = data.get("content") or ""
            if not content:
                continue
            if fmt == "krc":
                raw = self._decode_krc(content)
                if raw:
                    lyrics, translation = self._parse_krc(raw)
                    if lyrics:
                        return lyrics, translation
            else:
                raw = self._decode_content(content)
                if raw:
                    return raw, ""
        return "", ""

    @staticmethod
    def _decode_krc(content: str) -> str:
        try:
            raw = base64.b64decode(content + "=" * (-len(content) % 4), validate=False)
        except Exception:
            return ""
        if not raw.startswith(b"krc1"):
            return ""
        data = bytearray(raw[4:])
        for index in range(len(data)):
            data[index] ^= KRC_KEY[index % len(KRC_KEY)]
        try:
            return zlib.decompress(bytes(data)).decode("utf-8-sig")
        except (zlib.error, UnicodeDecodeError):
            return ""

    @staticmethod
    def _parse_krc(text: str) -> tuple[str, str]:
        headers: list[str] = []
        timed: list[tuple[int, str]] = []
        translation_candidates: list[list[str]] = []
        for line in text.splitlines():
            if line.startswith("[language:"):
                payload = line[len("[language:") :].rstrip("]")
                try:
                    data = json.loads(
                        base64.b64decode(payload + "=" * (-len(payload) % 4)).decode("utf-8")
                    )
                except (ValueError, UnicodeDecodeError):
                    continue
                for item in data.get("content") or []:
                    parts = item.get("lyricContent")
                    if isinstance(parts, list):
                        translation_candidates.append(
                            ["".join(part).strip() for part in parts if isinstance(part, list)]
                        )
                continue
            match = _KRC_LINE_RE.match(line)
            if match:
                content = _KRC_TAG_RE.sub("", match.group(3)).strip()
                if content:
                    timed.append((int(match.group(1)), content))
            elif line.startswith("[") and not line.startswith("[language:"):
                headers.append(line)
        if not timed:
            return "", ""

        translations: list[str] | None = None
        for candidate in translation_candidates:
            if len(candidate) == len(timed):
                translations = candidate
                break

        def stamp(milliseconds: int) -> str:
            seconds, ms = divmod(max(0, milliseconds), 1000)
            return f"[{seconds // 60:02d}:{seconds % 60:02d}.{ms // 10:02d}]"

        lyric_lines = [*headers, *(f"{stamp(start)}{content}" for start, content in timed)]
        translation_lines = []
        if translations:
            for (start, _content), translated in zip(timed, translations):
                if translated:
                    translation_lines.append(f"{stamp(start)}{translated}")
        return "\n".join(lyric_lines).strip() + "\n", (
            "\n".join(translation_lines).strip() + "\n" if translation_lines else ""
        )

    def _lyric_candidates(self, song_hash: str, candidate: Candidate) -> list[dict]:
        queries: list[dict] = [
            {
                "ver": 1,
                "man": "yes",
                "client": "mobi",
                "keyword": "",
                "duration": int(candidate.duration * 1000),
                "hash": song_hash,
            }
        ]
        if candidate.duration:
            queries.append(
                {
                    "ver": 1,
                    "man": "yes",
                    "client": "mobi",
                    "keyword": f"{candidate.artist_text} {candidate.title}".strip(),
                    "duration": int(candidate.duration * 1000),
                    "hash": "",
                }
            )
        found: list[dict] = []
        for params in queries:
            try:
                data = self.http.get_json(
                    LYRIC_SEARCH_URL,
                    params=params,
                    headers=MOBILE_HEADERS,
                    cache_ttl=3600,
                )
            except HttpError as exc:
                log.debug("酷狗歌词搜索失败：%s", exc)
                continue
            items = data.get("candidates") or []
            if isinstance(items, list) and items:
                found = items
                break
        if not found:
            return []
        scored: list[tuple[float, dict]] = []
        for item in found:
            if not isinstance(item, dict) or not item.get("id") or not item.get("accesskey"):
                continue
            score = title_similarity(candidate.title, item.get("song") or "")
            singer = normalize(item.get("singer") or "")
            for artist in candidate.artists:
                norm_artist = normalize(artist)
                if norm_artist and (norm_artist in singer or singer in norm_artist):
                    score += 0.08
            duration = float(item.get("duration") or 0) / 1000.0
            if duration and candidate.duration:
                diff = abs(duration - candidate.duration)
                if diff <= 2:
                    score += 0.12
                elif diff > 20:
                    score -= 0.1
            scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored]

    @staticmethod
    def _decode_content(content: str) -> str:
        content = content.strip()
        if content.startswith("[") or content.startswith("{"):
            return content
        try:
            padded = content + "=" * (-len(content) % 4)
            raw = base64.b64decode(padded, validate=False)
        except Exception:
            return content
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(encoding)
                if text.lstrip().startswith("["):
                    return text.replace("\ufeff", "")
            except UnicodeDecodeError:
                continue
        return ""
