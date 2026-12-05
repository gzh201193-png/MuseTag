"""酷我音乐：搜索、封面、歌词（自带中英对照时直接拆成原文/翻译）。"""

from __future__ import annotations

import ast
import html
import logging
import re
import time

from ..http import HttpError
from ..lyrics import format_timestamp
from ..models import Candidate, SongDetail
from ..parser import split_artists
from .base import MusicSource, SourceError

log = logging.getLogger(__name__)

SEARCH_URL = "http://search.kuwo.cn/r.s"
LYRIC_URL = "https://m.kuwo.cn/newh5/singles/songinfoandlrc"
HEADERS = {
    "Referer": "https://www.kuwo.cn/",
    "Accept": "*/*",
}
MOBILE_HEADERS = {
    "Referer": "https://m.kuwo.cn/newh5app/",
    "Origin": "https://m.kuwo.cn",
    "Accept": "application/json, text/plain, */*",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
    ),
}
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_CREDIT_RE = re.compile(
    r"^\s*(作词|作曲|编曲|制作人|混音|母带|监制|出品|录音|和声|吉他|贝斯|鼓|弦乐|词|曲)\s*[:：]",
    re.IGNORECASE,
)


def _clean(value) -> str:
    text = str(value or "")
    text = text.replace("\\u0026", "&").replace("\\u0027", "'")
    text = html.unescape(text).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def _cover_url(short: str) -> str:
    short = _clean(short)
    if not short:
        return ""
    parts = short.split("/", 1)
    rest = parts[1] if len(parts) == 2 and parts[0].isdigit() else short
    return f"https://img1.kuwo.cn/star/albumcover/500/{rest}"


class KuwoSource(MusicSource):
    key = "kuwo"
    label = "酷我音乐"
    short = "酷我"
    color = "#FF9F43"

    # ------------------------------------------------------------------ 搜索
    def search(self, query: str, limit: int = 20) -> list[Candidate]:
        params = {
            "all": query,
            "ft": "music",
            "itemset": "web_2013",
            "client": "kt",
            "pn": 0,
            "rn": max(1, min(50, limit)),
            "rformat": "json",
            "encoding": "utf8",
        }
        try:
            text = self.http.get_text(SEARCH_URL, params=params, headers=HEADERS, cache_ttl=600)
            data = ast.literal_eval(text)
        except (HttpError, ValueError, SyntaxError) as exc:
            raise SourceError(f"酷我搜索失败：{exc}") from exc
        items = data.get("abslist") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise SourceError("酷我搜索返回格式异常")
        candidates: list[Candidate] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = _clean(item.get("MUSICRID"))
            music_match = re.search(r"(\d+)", rid)
            title = _clean(item.get("SONGNAME"))
            if not rid or not music_match or not title or rid in seen:
                continue
            seen.add(rid)
            artists = split_artists(_clean(item.get("ARTIST")))
            candidates.append(
                Candidate(
                    source=self.key,
                    source_id=rid,
                    title=title,
                    artists=artists,
                    album=_clean(item.get("ALBUM")),
                    duration=float(item.get("DURATION") or 0),
                    cover_url=_cover_url(item.get("web_albumpic_short") or ""),
                    extra={
                        "music_id": music_match.group(1),
                        "album_id": _clean(item.get("ALBUMID")),
                        "formats": item.get("FORMATS"),
                    },
                )
            )
        if not candidates:
            raise SourceError("酷我没有返回结果")
        return candidates

    # ------------------------------------------------------------------ 详情
    def fetch(self, candidate: Candidate) -> SongDetail:
        warnings: list[str] = []
        cover, cover_mime = self.download_cover(candidate.cover_url, "https://www.kuwo.cn/")
        if not cover and candidate.cover_url:
            warnings.append("封面下载失败")
        lyrics, translation = "", ""
        try:
            lyrics, translation = self._fetch_lyrics(candidate)
        except HttpError as exc:
            warnings.append(f"歌词获取失败：{exc}")
            log.debug("酷我歌词失败：%s", exc)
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
            lyrics=lyrics,
            translation=translation,
            lyrics_source=self.label if lyrics else "",
            translation_source=self.label if translation else "",
            extra={"music_id": candidate.extra.get("music_id"), "cover_url": candidate.cover_url},
            warnings=warnings,
        )

    # ------------------------------------------------------------------ 歌词
    def fetch_lyrics(self, candidate: Candidate) -> tuple[str, str]:
        """只取歌词，不下载封面，供歌词/翻译补全使用。"""
        return self._fetch_lyrics(candidate)

    def _fetch_lyrics(self, candidate: Candidate) -> tuple[str, str]:
        music_id = candidate.extra.get("music_id")
        if not music_id:
            match = re.search(r"(\d+)", candidate.source_id)
            music_id = match.group(1) if match else ""
        if not music_id:
            return "", ""
        data = None
        for attempt in range(4):
            try:
                payload = self.http.get_json(
                    LYRIC_URL,
                    params={"musicId": music_id, "httpsStatus": 1},
                    headers=MOBILE_HEADERS,
                    use_cache=False,
                )
            except HttpError as exc:
                log.debug("酷我歌词请求失败：%s", exc)
                break
            data = payload.get("data")
            if data:
                break
            # 酷我接口会随机返回“音乐查询失败”，带 Cookie 重试通常能成功
            time.sleep(0.2 * (attempt + 1))
        if not data:
            return "", ""
        lrclist = data.get("lrclist") or []
        if not isinstance(lrclist, list):
            return "", ""
        return self._split_bilingual(lrclist, candidate)

    def _split_bilingual(self, lrclist: list[dict], candidate: Candidate) -> tuple[str, str]:
        entries: list[tuple[float, str]] = []
        for item in lrclist:
            if not isinstance(item, dict):
                continue
            text = _clean(item.get("lineLyric"))
            if not text or _CREDIT_RE.match(text):
                continue
            if "以下歌词翻译由" in text or "歌词翻译由" in text:
                continue
            if text in (candidate.title, candidate.artist_text):
                continue
            if text in (f"{candidate.title} - {candidate.artist_text}", f"{candidate.artist_text} - {candidate.title}"):
                continue
            try:
                timestamp = float(item.get("time") or 0)
            except (TypeError, ValueError):
                continue
            entries.append((timestamp, text))
        if not entries:
            return "", ""

        first_is_cjk = _has_cjk(entries[0][1])
        originals = [(ts, text) for ts, text in entries if _has_cjk(text) == first_is_cjk]
        translations = [(ts, text) for ts, text in entries if _has_cjk(text) != first_is_cjk]
        if not originals:
            return "", ""
        original_lines = [f"{format_timestamp(ts)}{text}" for ts, text in originals]
        translation_lines: list[str] = []
        # 酷我译文的时间戳常常指向下一句，因此以原文时间为准，按出现顺序配对
        if translations:
            for index, (ts, _text) in enumerate(originals):
                if index >= len(translations):
                    break
                translation_lines.append(f"{format_timestamp(ts)}{translations[index][1]}")
        return "\n".join(original_lines) + "\n", "\n".join(translation_lines) + ("\n" if translation_lines else "")
