"""搜索编排：并发查询多个音源、打分排序、详情补全与翻译回退。"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .config import Settings
from .http import HttpClient
from .lyrics import build_doc
from .models import Candidate, Meta, ParsedName, SongDetail, Track
from .playlists import PlaylistEntry, PlaylistInfo, entry_to_candidate, fetch_playlist
from .parser import (
    base_title,
    clean_text,
    core_title,
    is_ai_lyrics,
    is_credit_lyrics,
    is_filler_lyrics,
    is_instrumental,
    is_placeholder_lyrics,
    is_sparse_lyrics,
    normalize,
    rank_candidates,
    search_queries,
    split_artists,
    strip_media_suffix,
    title_similarity,
    version_info,
)
from .translator import MachineTranslator, detect_language
from .sources import SOURCE_LABELS, SOURCE_SHORT, create_sources
from .sources.base import MusicSource, SourceError

log = logging.getLogger(__name__)


def _has_latin(token: str) -> bool:
    return any("a" <= ch <= "z" for ch in token)


_ARTIST_SPLIT_RE = re.compile(r"[;；、,，/&]|\bfeat\.?\b|\bft\.?\b", re.IGNORECASE)


def _artist_parts(artists) -> list[str]:
    """把 ``D**e Arcade;MitiS``、``Dope Arcade、MitiS`` 这类写法拆成单个作者。"""
    parts: list[str] = []
    for item in artists or []:
        for piece in _ARTIST_SPLIT_RE.split(str(item)):
            token = normalize(piece)
            if token:
                parts.append(token)
    return parts

_GENERIC_ALBUM_FOLDERS = {
    "music", "musics", "music library", "download", "downloads", "audio",
    "songs", "song", "albums", "album", "tracks", "track", "media",
    "音乐", "歌曲", "音频", "我的音乐", "下载", "新建文件夹", "unknown",
    "unknown album", "未知专辑", "various artists", "variousartist", "va",
    "compilation", "compilations", "合辑", "精选集", "cd", "disc", "disk",
}

_COMPILATION_WORDS = {
    "hits", "pop hits", "playlist", "compilation", "best of", "greatest",
    "tour", "summer", "spring", "winter", "autumn", "snowboard", "throwback",
    "top 40", "chart", "now that", "essential", "anthology", "collection",
    "various artists", "soundtrack", "ost", "new year", "nye", "decade",
    "party", "festival", "music from", "motion picture", "grammy",
    "brit awards", "rolling stone", "christmas", "halloween", "workout",
    "running", "wedding", "lounge", "chill", "sleep", "study",
}
_SOURCE_PRIORITY = {"kugou": 0, "netease": 1, "itunes": 2, "qq": 3, "kuwo": 4}
_DERIVATIVE_ALBUM_WORDS = {
    "drumless", "instrumental", "acoustic", "live", "sped up", "spedup",
    "slowed", "nightcore", "karaoke", "commentary", "a cappella", "acapella",
}


@dataclass
class SearchOutcome:
    candidates: list[Candidate] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def error_text(self) -> str:
        return "；".join(f"{SOURCE_SHORT.get(key, key)}：{msg}" for key, msg in self.errors)


@dataclass
class MatchResult:
    track_id: str
    candidates: list[Candidate] = field(default_factory=list)
    selected: Candidate | None = None
    detail: SongDetail | None = None
    meta: Meta | None = None
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    not_found: bool = False


class MusicService:
    def __init__(self, settings: Settings):
        self.settings = settings
        concurrency = max(1, min(32, int(settings.search_concurrency or 4)))
        self.http = HttpClient(
            proxy=settings.proxy,
            timeout=settings.timeout,
            max_concurrent=max(12, min(64, concurrency * 2)),
        )
        self.sources: dict[str, MusicSource] = create_sources(self.http)
        self._lyrics_cache: dict[str, tuple[str, str]] = {}
        self._lyrics_lock = threading.Lock()
        # 歌词/翻译补全与元数据详情会打同一批接口；限制到 2 路并发避免平台限流
        self._lyrics_network_lock = threading.BoundedSemaphore(2)
        self._metadata_lock = threading.BoundedSemaphore(2)
        self.translator = MachineTranslator(
            self.http, budget_chars=settings.machine_translation_budget
        )
        self._source_cooldown_until: dict[str, float] = {}
        self._source_cooldown_lock = threading.Lock()

    def source(self, key: str) -> MusicSource | None:
        return self.sources.get(key)

    def enabled_keys(self, override: list[str] | None = None) -> list[str]:
        keys = override if override is not None else self.settings.source_list()
        return [key for key in keys if key in self.sources]

    def search(
        self,
        query: str,
        sources: list[str] | None = None,
        limit: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SearchOutcome:
        keys = self.enabled_keys(sources)
        outcome = SearchOutcome()
        if not keys or not query.strip():
            return outcome
        now = time.monotonic()
        skipped: list[str] = []
        active_keys: list[str] = []
        for key in keys:
            with self._source_cooldown_lock:
                until = self._source_cooldown_until.get(key, 0.0)
            if until > now:
                skipped.append(key)
            else:
                active_keys.append(key)
        keys = active_keys
        if skipped:
            log.info("音源限流冷却中，本次跳过：%s", "、".join(skipped))
        if not keys:
            return outcome
        limit = limit or self.settings.max_results

        def run(key: str):
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    return key, self.sources[key].search(query, limit=limit)
                except SourceError as exc:
                    last_error = exc
                except Exception as exc:
                    last_error = exc
                if attempt == 0:
                    time.sleep(0.25)
            if last_error is not None:
                raise last_error
            raise SourceError("搜索失败")

        with ThreadPoolExecutor(max_workers=len(keys), thread_name_prefix="search") as pool:
            futures = {pool.submit(run, key): key for key in keys}
            for future in as_completed(futures):
                key = futures[future]
                if cancel_event is not None and cancel_event.is_set():
                    continue
                try:
                    _, candidates = future.result()
                    outcome.candidates.extend(candidates)
                except SourceError as exc:
                    message = str(exc)
                    if key == "itunes" and ("429" in message or "403" in message or "too many" in message.casefold()):
                        with self._source_cooldown_lock:
                            self._source_cooldown_until[key] = time.monotonic() + 180
                        log.info("iTunes 触发限流，后续 3 分钟暂时跳过该源")
                    outcome.errors.append((key, message))
                    log.info("%s 搜索失败：%s", SOURCE_LABELS.get(key, key), exc)
                except Exception as exc:  # 网络/解析异常都不应中断其它音源
                    outcome.errors.append((key, f"搜索异常：{exc}"))
                    log.warning("%s 搜索异常", SOURCE_LABELS.get(key, key), exc_info=True)
        return outcome

    def search_ranked(
        self,
        parsed: ParsedName,
        query: str,
        sources: list[str] | None = None,
        duration: float = 0.0,
        cancel_event: threading.Event | None = None,
    ) -> SearchOutcome:
        outcome = self.search(query, sources=sources, cancel_event=cancel_event)
        outcome.candidates = rank_candidates(parsed, outcome.candidates, duration)
        return outcome

    @staticmethod
    def _album_hint(track: Track) -> str:
        """从父目录推断专辑名；跳过 Music/Download/CD1 这类通用目录。"""
        try:
            parent = track.path.parent
            artist_keys = {normalize(a) for a in (track.parsed.artists or []) if normalize(a)}
            for _ in range(2):
                name = clean_text(parent.name)
                key = normalize(name)
                # 父目录就是歌手名时通常是 Artist/Song 结构，不能当专辑
                if key in artist_keys:
                    parent = parent.parent
                    continue
                if name and key not in _GENERIC_ALBUM_FOLDERS:
                    if not re.fullmatch(r"(cd|disc|disk)\s*\d+", key):
                        # 去掉常见的抓轨/音质后缀，保留专辑主体
                        name = re.sub(r"\s*[\[【(（](?:flac|mp3|wav|16bit|24bit|cd|disc)\s*\d*[\]】)）]\s*$", "", name, flags=re.I)
                        return clean_text(name)
                parent = parent.parent
        except Exception:
            pass
        return ""

    # ------------------------------------------------------------------ 自动匹配
    def auto_match(self, track: Track, cancel_event: threading.Event | None = None) -> MatchResult:
        result = MatchResult(track_id=track.id)
        if not track.parsed.title:
            result.error = "文件名中没有可用的歌曲名"
            result.not_found = True
            return result

        pooled: list[Candidate] = []
        errors: list[tuple[str, str]] = []
        album_hint = self._album_hint(track)
        deadline = time.monotonic() + 25
        for query in search_queries(track.parsed):
            if cancel_event is not None and cancel_event.is_set():
                break
            if time.monotonic() > deadline:
                break
            outcome = self.search(query, cancel_event=cancel_event)
            pooled.extend(outcome.candidates)
            errors.extend(outcome.errors)
            ranked = rank_candidates(
                track.parsed, pooled, track.duration,
                album_hint=album_hint,
                existing_album=track.existing_album,
            )
            # 高分结果才提前结束；0.85~0.93 的结果继续用后续查询交叉验证，
            # 避免把片段版/翻唱版当成最终结果。
            if ranked and ranked[0].score >= 0.93:
                break

        ranked = rank_candidates(
            track.parsed, pooled, track.duration,
            album_hint=album_hint,
            existing_album=track.existing_album,
        )
        result.candidates = ranked
        if errors:
            result.warnings.append("；".join(f"{SOURCE_SHORT.get(k, k)}：{m}" for k, m in errors))
        if not ranked:
            result.not_found = True
            result.error = "没有找到匹配结果"
            return result

        selected = ranked[0]
        if selected.score < self.settings.threshold:
            result.not_found = True
            result.selected = selected
            result.error = f"最佳结果匹配度仅 {selected.score * 100:.0f}%，低于阈值 {self.settings.threshold * 100:.0f}%"
            return result

        result.selected = selected
        try:
            detail = self.sources[selected.source].fetch(selected)
        except Exception as exc:
            log.warning("获取详情失败 %s", selected.uid, exc_info=True)
            result.error = f"已找到歌曲，但获取详情失败：{exc}"
            result.meta = self._candidate_meta(selected)
            return result

        selected, detail = self._prefer_rich_detail(selected, detail, ranked, cancel_event)
        result.selected = selected
        ranked = self._augment_metadata_candidates(detail, selected, ranked, cancel_event)
        detail = self._reconcile_metadata(detail, selected, ranked, cancel_event)
        self._ensure_cover(detail, selected, ranked, cancel_event)
        self._enrich_lyrics(detail, selected, ranked, cancel_event)
        self.sanitize_detail(detail, track)
        result.detail = detail
        result.candidates = ranked
        result.meta = self.meta_from_detail(detail, selected)
        result.warnings.extend(detail.warnings)
        return result

    def iter_auto_match(
        self,
        tracks: Iterable[Track],
        max_workers: int = 4,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[MatchResult]:
        """并发匹配多首歌，谁先完成就先 yield 谁。

        每首歌内部仍会并发查询多个音源；这里再让多首歌同时匹配。
        ``HttpClient`` 有全局请求闸门，避免并发数过高时把平台打出限流。
        """
        track_list = [track for track in tracks if track is not None]
        if not track_list:
            return
        workers = max(1, min(int(max_workers or 1), len(track_list), 32))
        if workers == 1:
            for track in track_list:
                if cancel_event is not None and cancel_event.is_set():
                    break
                yield self.auto_match(track, cancel_event)
            return

        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="auto-match")
        futures = {}
        try:
            for track in track_list:
                if cancel_event is not None and cancel_event.is_set():
                    break
                futures[pool.submit(self.auto_match, track, cancel_event)] = track
            for future in as_completed(futures):
                track = futures[future]
                try:
                    result = future.result()
                except Exception as exc:
                    log.warning("并发匹配失败 %s", track.filename, exc_info=True)
                    result = MatchResult(track_id=track.id, error=f"匹配异常：{exc}", not_found=True)
                yield result
                if cancel_event is not None and cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()
                    break
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    def repair_result(self, result: MatchResult) -> bool:
        """批量匹配结束后，串行补做一次封面/歌词校正。

        并发较高时单曲的详情/歌词请求可能偶发失败，这里在低并发下重试，
        避免最终结果出现“只有英文歌词”或封面来自合辑。
        """
        if result.detail is None or result.selected is None:
            return False
        detail = result.detail
        before_cover = detail.cover
        before_translation = detail.translation
        before_lyrics = detail.lyrics
        ranked = result.candidates
        # 先补歌词/翻译，再补封面；歌词接口优先级更高，先做成功率更大
        self._enrich_lyrics(detail, result.selected, ranked)
        if (
            not detail.cover
            or not detail.album
            or self._album_is_compilation(detail.album)
            or self._album_is_derivative(detail.album)
            or (
                result.selected.source not in ("netease", "itunes")
                and not detail.extra.get("metadata_source")
            )
        ):
            ranked = self._augment_metadata_candidates(detail, result.selected, ranked)
            detail = self._reconcile_metadata(detail, result.selected, ranked)
        result.detail = detail
        result.candidates = ranked
        result.meta = self.meta_from_detail(detail, result.selected)
        return (
            detail.cover != before_cover
            or detail.translation != before_translation
            or detail.lyrics != before_lyrics
        )

    # ------------------------------------------------------------------ 详情
    def fetch_detail(self, candidate: Candidate) -> SongDetail:
        return self.sources[candidate.source].fetch(candidate)

    # ------------------------------------------------------------------ 歌单
    def fetch_playlist(self, source: str, raw: str, cookie: str = "") -> PlaylistInfo:
        return fetch_playlist(self.http, source, raw, cookie)

    def match_playlist(
        self,
        tracks: Iterable[Track],
        playlist: PlaylistInfo,
        progress=None,
    ) -> list[tuple[Track, PlaylistEntry, float]]:
        """把本地歌曲和歌单条目按标题/作者/时长做一对一匹配。

        ``progress(done, total)`` 可选，用于界面显示匹配进度。
        """
        track_list = [track for track in tracks]
        entries = {(entry.source, entry.source_id): entry for entry in playlist.entries}
        candidates = [entry_to_candidate(entry) for entry in playlist.entries]
        used: set[tuple[str, str]] = set()
        pairs: list[tuple[Track, PlaylistEntry, float]] = []
        total = len(track_list)
        for index, track in enumerate(track_list, start=1):
            ranked = rank_candidates(
                track.parsed, candidates, track.duration,
                album_hint=self._album_hint(track),
                existing_album=track.existing_album,
            )
            for candidate in ranked:
                key = (candidate.source, candidate.source_id)
                if key in used:
                    continue
                if candidate.score < 0.78:
                    break
                entry = entries.get(key)
                if entry is not None:
                    pairs.append((track, entry, candidate.score))
                    used.add(key)
                break
            if progress is not None and (index % 5 == 0 or index == total):
                try:
                    progress(index, total)
                except Exception:
                    pass
        if progress is not None and total == 0:
            try:
                progress(0, 0)
            except Exception:
                pass
        return pairs

    def apply_playlist_entry(
        self,
        track: Track,
        entry: PlaylistEntry,
    ) -> tuple[Meta, SongDetail, Candidate]:
        """用歌单里的精确 ID 取详情，生成可以直接写入的 Meta。"""
        candidate = entry_to_candidate(entry)
        source = self.sources.get(entry.source)
        if source is None:
            raise RuntimeError(f"音源不可用：{entry.source}")
        detail: SongDetail | None = None
        try:
            detail = source.fetch(candidate)
        except Exception as exc:
            log.info("歌单详情获取失败 %s：%s，使用歌单元数据兜底", entry.title, exc)
        if detail is None:
            detail = SongDetail(
                source=entry.source,
                source_id=entry.source_id,
                title=entry.title,
                artists=list(entry.artists),
                album=entry.album,
                duration=entry.duration,
                year=entry.year,
            )
            if entry.cover_url:
                try:
                    detail.cover = self.http.get_bytes(entry.cover_url)
                except Exception:
                    detail.cover = b""
        self.sanitize_detail(detail, track)
        meta = self.meta_from_detail(detail, candidate)
        return meta, detail, candidate

    def _augment_metadata_candidates(
        self,
        detail: SongDetail,
        selected: Candidate,
        ranked: list[Candidate],
        cancel_event: threading.Event | None = None,
    ) -> list[Candidate]:
        """选中非网易云/iTunes 时，若结果里没有可靠的元数据候选，补一次定向查询。

        并发较高时某个音源可能偶发失败，导致候选池里缺少网易云/iTunes；
        这一步能避免因此选到合辑封面或只有英文的歌词。
        """
        if selected.source == "kugou":
            return ranked
        if cancel_event is not None and cancel_event.is_set():
            return ranked
        if any(
            c.source in ("kugou", "netease", "itunes")
            and c.score >= 0.90
            and self._same_recording(detail, c)
            and c.album
            and not self._album_is_compilation(c.album)
            and not self._album_is_derivative(c.album)
            for c in ranked
        ):
            return ranked
        base_query = detail.title
        if not base_query:
            return ranked
        queries = [base_query]
        if detail.artists:
            artist_query = f"{base_query} {detail.artists[0]}".strip()
            if artist_query != base_query:
                queries.append(artist_query)
        extra: list[Candidate] = []
        for key in ("kugou", "netease", "itunes"):
            source = self.sources.get(key)
            if source is None:
                continue
            if not self.settings.is_enabled(key) and not getattr(self.settings, "enrich_any_source", True):
                continue
            candidates: list[Candidate] = []
            for query in queries:
                for attempt in range(2):
                    try:
                        candidates = source.search(query, limit=15)
                    except Exception as exc:
                        log.debug("定向元数据查询失败 %s：%s", key, exc)
                        candidates = []
                    if candidates:
                        break
                    time.sleep(0.3 * (attempt + 1))
                if candidates:
                    break
            if candidates:
                extra.extend(candidates)
                has_good_album = any(
                    c.album
                    and not self._album_is_compilation(c.album)
                    and not self._album_is_derivative(c.album)
                    for c in candidates
                )
                if has_good_album:
                    break
        if not extra:
            return ranked
        fake = ParsedName(
            source_name="",
            stem="",
            artist_text="、".join(detail.artists),
            artists=list(detail.artists),
            title=detail.title,
            had_separator=True,
        )
        merged = rank_candidates(fake, [*ranked, *extra], detail.duration)
        log.debug("定向元数据补充 %s：新增 %d 条候选", detail.title, len(extra))
        return merged

    def _reconcile_metadata(
        self,
        detail: SongDetail,
        selected: Candidate,
        ranked: list[Candidate],
        cancel_event: threading.Event | None = None,
    ) -> SongDetail:
        """用跨音源一致的原专辑校正封面/专辑，避免封面来自精选集或另一首同名歌。"""
        if cancel_event is not None and cancel_event.is_set():
            return detail
        if not self._needs_metadata_reconciliation(detail, selected):
            return detail
        metadata_candidate = self._pick_canonical_metadata(detail, selected, ranked)
        if metadata_candidate is None or metadata_candidate.uid == selected.uid:
            return detail
        try:
            with self._metadata_lock:
                metadata = self.sources[metadata_candidate.source].fetch(metadata_candidate)
        except Exception as exc:
            log.debug("元数据校正失败 %s：%s", metadata_candidate.uid, exc)
            return detail

        # 酷狗优先；其余源只作为没有酷狗候选时的兜底
        if metadata.cover:
            detail.cover = metadata.cover
            detail.cover_mime = metadata.cover_mime
        if metadata.artists and self._artists_need_fix(detail.artists):
            # QQ 会把作者打码/分号连接（D**e Arcade;MitiS），用酷狗/网易云的规范作者名替换
            detail.artists = list(metadata.artists)
        if metadata.album:
            detail.album = metadata.album
        if metadata.year:
            detail.year = metadata.year
        if metadata.track and not detail.track:
            detail.track = metadata.track
        if metadata.genre and not detail.genre:
            detail.genre = metadata.genre
        if metadata.lyrics and (metadata.source == "kugou" or not detail.lyrics):
            # 酷狗优先：即使选中源已有歌词，也换成酷狗的原文/翻译
            detail.lyrics = metadata.lyrics
            detail.lyrics_source = f"{SOURCE_LABELS.get(metadata.source, metadata.source)}（歌词校正）"
            if metadata.translation:
                detail.translation = metadata.translation
                detail.translation_source = f"{SOURCE_LABELS.get(metadata.source, metadata.source)}（翻译校正）"
        elif metadata.translation and not detail.translation:
            detail.translation = metadata.translation
            detail.translation_source = f"{SOURCE_LABELS.get(metadata.source, metadata.source)}（翻译补全）"
        detail.extra["metadata_source"] = metadata.source
        log.debug("封面/元数据已用 %s 校正：%s", metadata_candidate.uid, detail.title)
        return detail

    @staticmethod
    def _needs_metadata_reconciliation(detail: SongDetail, selected: Candidate) -> bool:
        if not detail.cover or not detail.album:
            return True
        if MusicService._album_is_compilation(detail.album):
            return True
        if MusicService._album_is_derivative(detail.album):
            return True
        if selected.source == "kuwo":
            return True
        # 酷狗优先作为封面/歌词来源；即使当前选中的是网易云/iTunes，也检查一遍
        return True
        # 酷狗/QQ：有原文但没翻译时，顺便从元数据源补翻译；完全没歌词时也补
        if not detail.translation:
            return True
        return False

    @staticmethod
    def _album_key(album: str) -> str:
        key = normalize(album)
        for word in (
            "explicit", "deluxe", "bonus", "levels", "clean", "expanded",
            "edition", "remastered", "remaster", "version", "single",
            "drumless", "instrumental", "acoustic", "live", "spedup",
            "slowed", "nightcore", "karaoke", "commentary",
        ):
            key = key.replace(word, "")
        if not key:
            # 专辑名可能只有符号（例如 Ed Sheeran 的 “÷”），normalize 后为空
            fallback = re.sub(r"[\(\（].*?[\)\）]", "", album).strip().casefold()
            key = normalize(fallback) or fallback
        return key

    @classmethod
    def _album_is_compilation(cls, album: str) -> bool:
        lowered = (album or "").casefold()
        return any(word in lowered for word in _COMPILATION_WORDS)

    @classmethod
    def _album_is_derivative(cls, album: str) -> bool:
        lowered = (album or "").casefold()
        return any(word in lowered for word in _DERIVATIVE_ALBUM_WORDS)

    @staticmethod
    def _same_recording(detail: SongDetail, cand: Candidate) -> bool:
        # 允许 “feat.” 写法或作者列表不完整导致分数偏低，但硬性条件仍要满足
        if cand.score < 0.60:
            return False
        detail_title = strip_media_suffix(detail.title)
        cand_title = strip_media_suffix(cand.title)
        if core_title(detail_title) != core_title(cand_title):
            return False
        if detail.duration and cand.duration and abs(detail.duration - cand.duration) > 5:
            return False
        if not detail.duration and cand.score < 0.90:
            return False
        if title_similarity(detail_title, cand_title) < 0.25:
            return False
        if is_instrumental(detail_title) != is_instrumental(cand_title):
            return False
        detail_version = version_info(detail_title)
        cand_version = version_info(cand_title)
        cand_norm = normalize(cand_title)
        detail_norm = normalize(detail_title)
        # 中文括号内容多是译名/副标题，不当成版本特征；只校验拉丁版本词
        detail_tokens = [t for t in detail_version.distinctive if _has_latin(t)]
        cand_tokens = [t for t in cand_version.distinctive if _has_latin(t)]
        if detail_tokens and not all(token in cand_norm for token in detail_tokens):
            return False
        if cand_tokens and not all(token in detail_norm for token in cand_tokens):
            return False
        if detail.artists and cand.artists:
            detail_parts = _artist_parts(detail.artists)
            cand_text = " ".join(_artist_parts(cand.artists))
            if detail_parts and cand_text and not any(part in cand_text for part in detail_parts):
                return False
        return True

    @staticmethod
    def _artists_need_fix(artists) -> bool:
        return any(any(mark in str(a) for mark in ("*", ";", "；")) for a in artists or [])

    @staticmethod
    def _cover_candidate_ok(detail: SongDetail, cand: Candidate) -> bool:
        detail_core = core_title(detail.title)
        cand_core = core_title(cand.title)
        if detail_core and cand_core and detail_core != cand_core:
            return False
        if detail.duration and cand.duration and abs(detail.duration - cand.duration) > 8:
            return False
        detail_types = version_info(detail.title).types
        cand_types = version_info(cand.title).types
        if detail_types and cand_types and detail_types != cand_types:
            return False
        return True

    def _ensure_cover(
        self,
        detail: SongDetail,
        selected: Candidate,
        ranked: list[Candidate],
        cancel_event: threading.Event | None = None,
    ) -> None:
        """选中结果没有封面时，再按标题去各音源定向找一次封面。

        网易云/QQ 的部分上传没有专辑和封面，靠候选池校正不一定能补上；这里直接
        用标题（必要时加作者）搜索，找到同曲候选就借封面/专辑，最多尝试 3 次。
        """
        if detail.cover:
            return
        if cancel_event is not None and cancel_event.is_set():
            return
        enrich_any = bool(getattr(self.settings, "enrich_any_source", True))

        def allowed(key: str) -> bool:
            return key in self.sources and (self.settings.is_enabled(key) or enrich_any)

        title = strip_media_suffix(detail.title)
        queries: list[str] = []
        for value in (title, base_title(title)):
            if value and value not in queries:
                queries.append(value)
        if detail.artists:
            with_artist = f"{title} {detail.artists[0]}".strip()
            if with_artist and with_artist not in queries:
                queries.append(with_artist)

        fake = ParsedName(
            source_name="",
            stem="",
            artist_text="、".join(detail.artists),
            artists=list(detail.artists),
            title=detail.title,
            had_separator=True,
        )
        attempted = 0
        for key in ("kugou", "netease", "itunes"):
            if not allowed(key):
                continue
            source = self.sources[key]
            candidates: list[Candidate] = []
            for query in queries:
                try:
                    candidates = source.search(query, limit=10)
                except Exception as exc:
                    log.debug("封面补全搜索失败 %s %r：%s", key, query, exc)
                    candidates = []
                if candidates:
                    break
            if not candidates:
                continue
            ranked_candidates = rank_candidates(fake, candidates, detail.duration)
            for cand in ranked_candidates[:4]:
                if not cand.cover_url or not self._cover_candidate_ok(detail, cand):
                    continue
                if attempted >= 2:
                    return
                attempted += 1
                try:
                    with self._metadata_lock:
                        metadata = source.fetch(cand)
                except Exception as exc:
                    log.debug("封面补全详情失败 %s：%s", cand.uid, exc)
                    continue
                if metadata.cover:
                    detail.cover = metadata.cover
                    detail.cover_mime = metadata.cover_mime
                    if metadata.artists and self._artists_need_fix(detail.artists):
                        detail.artists = list(metadata.artists)
                    if not detail.album and metadata.album:
                        detail.album = metadata.album
                    if not detail.year and metadata.year:
                        detail.year = metadata.year
                    detail.extra["metadata_source"] = key
                    log.info("封面补全：%s -> %s", detail.title, key)
                    return

    @staticmethod
    def _cover_fingerprint(data: bytes):
        if not data:
            return None
        try:
            import io

            from PIL import Image

            with Image.open(io.BytesIO(data)) as image:
                gray = image.convert("L").resize((8, 8))
                pixels = list(gray.tobytes())
                rgb = image.convert("RGB").resize((1, 1)).getpixel((0, 0))
            if not pixels:
                return None
            average = sum(pixels) / len(pixels)
            bits = tuple(1 if value >= average else 0 for value in pixels)
            return bits, rgb
        except Exception:
            return None

    @classmethod
    def _covers_look_same(cls, left: SongDetail, right: SongDetail) -> bool:
        """同一张封面在不同音源可能是不同尺寸/压缩，按感知哈希比较。"""
        if not left.cover or not right.cover:
            return False
        if left.cover == right.cover:
            return True
        left_fp = cls._cover_fingerprint(left.cover)
        right_fp = cls._cover_fingerprint(right.cover)
        if not left_fp or not right_fp:
            return False
        left_hash, left_color = left_fp
        right_hash, right_color = right_fp
        if len(left_hash) != len(right_hash):
            return False
        color_distance = sum(abs(a - b) for a, b in zip(left_color, right_color))
        if color_distance > 60:
            return False
        distance = sum(a != b for a, b in zip(left_hash, right_hash))
        return distance <= 8

    @staticmethod
    def _detail_quality(detail: SongDetail) -> int:
        score = 0
        if detail.lyrics:
            score += 1
        if detail.album:
            score += 1
        if detail.cover:
            score += 2
        if detail.translation:
            score += 4
        return score

    def _prefer_rich_detail(
        self,
        selected: Candidate,
        detail: SongDetail,
        ranked: list[Candidate],
        cancel_event: threading.Event | None = None,
    ) -> tuple[Candidate, SongDetail]:
        """同分候选里优先选有中文翻译和封面的音源。

        只比较分数差距 6% 以内的同曲候选，最多多取 2 个详情，避免为了翻译
        选到明显不同的版本。
        """
        current = self._detail_quality(detail)
        current_instrumental = detail.instrumental or is_placeholder_lyrics(detail.lyrics)
        if current_instrumental:
            detail.instrumental = True
        if not detail.lyrics and detail.cover and detail.album:
            # 没有歌词的歌曲最后会写纯音乐占位，不需要再为“找纯音乐源”多取详情
            return selected, detail
        tried = 0
        seen_sources = {selected.source}
        for cand in ranked[:10]:
            if cancel_event is not None and cancel_event.is_set():
                break
            if cand.uid == selected.uid or cand.source in seen_sources:
                continue
            if cand.score < selected.score - 0.06:
                continue
            if not self._same_recording(detail, cand):
                continue
            tried += 1
            seen_sources.add(cand.source)
            try:
                alt = self.sources[cand.source].fetch(cand)
            except Exception as exc:
                log.debug("候选详情失败 %s：%s", cand.uid, exc)
                continue
            alt_instrumental = alt.instrumental or is_placeholder_lyrics(alt.lyrics)
            # 两个源的封面其实是同一张时，只要另一个源明确是纯音乐/占位歌词，
            # 就优先纯音乐，避免给纯音乐写进别的源硬凑的歌词。
            if (
                alt_instrumental
                and not current_instrumental
                and self._covers_look_same(detail, alt)
            ):
                alt.instrumental = True
                log.info(
                    "封面相同且来源标记为纯音乐，改用：%s -> %s",
                    selected.source,
                    cand.source,
                )
                selected, detail, current = cand, alt, self._detail_quality(alt)
                current_instrumental = True
                break
            if current_instrumental and not alt_instrumental:
                # 已经是纯音乐，不要退回到有歌词的源
                if tried >= 2:
                    break
                continue
            quality = self._detail_quality(alt)
            if quality > current:
                log.info("改用信息更完整的来源：%s -> %s（翻译 %d，封面 %d）",
                         selected.source, cand.source, int(bool(alt.translation)), int(bool(alt.cover)))
                if alt_instrumental:
                    alt.instrumental = True
                selected, detail, current = cand, alt, quality
                current_instrumental = alt_instrumental
            if tried >= 2:
                break
        return selected, detail

    def _pick_canonical_metadata(
        self,
        detail: SongDetail,
        selected: Candidate,
        ranked: list[Candidate],
    ) -> Candidate | None:
        """找出跨音源最一致的原专辑，返回该专辑的一个候选。

        例如 Heat Waves 会同时出现 Dreamland、ADULTHOOD、各种合辑；
        Dreamland 在网易云和酷狗都出现，票数最高，优先使用它。
        """
        groups: dict[str, list[Candidate]] = {}
        for cand in ranked:
            if not cand.album or not self._same_recording(detail, cand):
                continue
            key = self._album_key(cand.album)
            if key:
                groups.setdefault(key, []).append(cand)

        if not groups:
            # 没有专辑信息时，退而使用网易云/iTunes 的高置信度封面
            for cand in sorted(
                (c for c in ranked if self._same_recording(detail, c) and c.cover_url),
                key=lambda c: (_SOURCE_PRIORITY.get(c.source, 9), -c.score),
            ):
                if cand.source in ("kugou", "netease", "itunes"):
                    return cand
            return None

        def group_rank(group: list[Candidate]):
            sources = len({c.source for c in group})
            compilation = any(self._album_is_compilation(c.album) for c in group)
            covers = any(c.cover_url for c in group)
            years = [int(c.year) for c in group if c.year.isdigit()]
            earliest = min(years) if years else 9999
            shortest = min((len(self._album_key(c.album)) for c in group), default=999)
            # 先排除精选集，再优先最早发行、名字最短的原专辑，最后看跨音源票数
            return (0 if compilation else 1, -earliest, -shortest, sources, 1 if covers else 0)

        best_group = max(groups.values(), key=group_rank)

        def candidate_rank(cand: Candidate):
            return (
                1 if not self._album_is_derivative(cand.album) else 0,
                1 if cand.cover_url else 0,
                -_SOURCE_PRIORITY.get(cand.source, 9),
                cand.score,
            )

        best = max(best_group, key=candidate_rank)
        # 选中候选已经属于这个专辑时，仍然用更高优先级的源刷新一次封面；
        # 网易云/iTunes 的专辑封面通常比酷狗/QQ/酷我的合辑图更可靠。
        if selected.album and self._album_key(selected.album) == self._album_key(best.album):
            if selected.uid == best.uid or not best.cover_url:
                return None
            return best
        return best

    def sanitize_detail(self, detail: SongDetail, track: Track | None = None) -> SongDetail:
        """清掉不该写进标签的歌词：纯音乐占位、制作人员名单、过短的说明。

        自动匹配和手动搜索结果都要走这里：接口会返回“纯音乐，请欣赏”或
        “作词/作曲/编曲：…”这类内容，不清理就会被当成歌词写进文件。
        """
        if self.settings.skip_instrumental_lyrics and (
            detail.instrumental
            or is_instrumental(detail.title)
            or is_instrumental(detail.album)
            or (
                track is not None
                and (is_instrumental(track.parsed.title) or is_instrumental(track.path.stem))
            )
        ):
            detail.instrumental = True
            detail.lyrics = "[00:00.00]纯音乐，请欣赏"
            detail.translation = ""
            detail.lyrics_source = "纯音乐"
            detail.translation_source = ""
            return detail
        duration = detail.duration or (track.duration if track is not None else 0.0)
        if (
            is_placeholder_lyrics(detail.lyrics)
            or is_credit_lyrics(detail.lyrics)
            or is_ai_lyrics(detail.lyrics)
            or is_filler_lyrics(detail.lyrics, duration)
            or (not detail.translation and is_sparse_lyrics(detail.lyrics))
        ):
            detail.lyrics = ""
            detail.translation = ""
            detail.lyrics_source = ""
            detail.translation_source = ""
        if self.settings.skip_instrumental_lyrics and not detail.lyrics and not detail.translation:
            # 平台没有提供歌词时，也统一写成纯音乐占位，避免播放器显示“无歌词”。
            # 纯音乐/伴奏通常就是这种情况；用户可以在设置里关闭此保护。
            detail.instrumental = True
            detail.lyrics = "[00:00.00]纯音乐，请欣赏"
            detail.lyrics_source = "纯音乐"
            detail.translation_source = ""
        return detail

    def enrich_lyrics(
        self,
        detail: SongDetail,
        candidate: Candidate,
        candidates: Iterable[Candidate] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """公开的歌词补全入口（手动搜索结果也可以使用）。"""
        if detail is None or candidate is None:
            return
        self._enrich_lyrics(detail, candidate, candidates, cancel_event)

    # ------------------------------------------------------------------ 歌词补全
    def _enrich_lyrics(
        self,
        detail: SongDetail,
        candidate: Candidate,
        candidates: Iterable[Candidate] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        # 同一时刻只让一首歌做歌词/翻译补全，避免多首并发时被网易云/酷我限流
        with self._lyrics_network_lock:
            self._enrich_lyrics_impl(detail, candidate, candidates, cancel_event)

    def _enrich_lyrics_impl(
        self,
        detail: SongDetail,
        candidate: Candidate,
        candidates: Iterable[Candidate] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """从网易云补齐缺失的原文歌词或翻译。

        iTunes 本身不提供歌词；酷狗/QQ/酷我经常只有原文。这里统一处理，
        避免某个音源有封面和准确元数据、却没有歌词。
        """
        if not self.settings.translation_fallback:
            return
        if self.settings.skip_instrumental_lyrics and (
            detail.instrumental or is_instrumental(detail.title) or is_instrumental(detail.album)
        ):
            return
        # 补歌词/翻译不要求音源在“搜索源”里启用；用户只开酷狗/QQ 时也能用网易云补翻译
        enrich_any = bool(getattr(self.settings, "enrich_any_source", True))

        def enrich_allowed(key: str) -> bool:
            return key in self.sources and (self.settings.is_enabled(key) or enrich_any)

        can_netease = enrich_allowed("netease")
        can_kuwo = enrich_allowed("kuwo")
        if not (can_netease or can_kuwo):
            return
        if detail.lyrics and detail.translation and self._translation_coverage(detail) >= 0.15:
            return
        if cancel_event is not None and cancel_event.is_set():
            return
        cache_key = f"{detail.title}\x00{'、'.join(detail.artists)}\x00{int(detail.duration)}"
        with self._lyrics_lock:
            cached = self._lyrics_cache.get(cache_key)
        if cached is not None:
            lyrics, translation = cached
            if not detail.lyrics and lyrics:
                detail.lyrics = lyrics
                detail.lyrics_source = "网易云音乐（补全）"
            if not detail.translation and translation:
                detail.translation = translation
                detail.translation_source = "网易云音乐（翻译补全）"
            # 只有原文、没有翻译的缓存不算完成，继续尝试酷我/重新请求
            if detail.translation or not detail.lyrics:
                return

        fake = ParsedName(
            source_name="",
            stem="",
            artist_text="、".join(detail.artists),
            artists=list(detail.artists),
            title=detail.title,
            had_separator=True,
        )
        found_lyrics = ""
        found_translation = ""
        lyrics_key = ""
        translation_key = ""
        best_translation_coverage = 0.0
        queries = [detail.title]
        if detail.artists:
            queries.append(f"{detail.title} {detail.artists[0]}")

        source_order: list[str] = []
        if "kugou" in self.sources and self.settings.is_enabled("kugou"):
            source_order.append("kugou")
        if can_netease:
            source_order.append("netease")
        if can_kuwo:
            source_order.append("kuwo")
        if "qq" in self.sources and self.settings.is_enabled("qq"):
            source_order.append("qq")

        for key in source_order:
            if found_lyrics and found_translation and best_translation_coverage >= 0.15:
                break
            candidates_for_source = [c for c in (candidates or []) if c.source == key]
            if not candidates_for_source:
                for query in queries:
                    try:
                        outcome = self.search(
                            query, sources=[key], limit=10, cancel_event=cancel_event
                        )
                    except Exception:
                        outcome = None
                    if outcome is not None and outcome.candidates:
                        candidates_for_source = outcome.candidates
                        break
                    time.sleep(0.25)
            if not candidates_for_source:
                continue
            ranked = rank_candidates(fake, candidates_for_source, detail.duration)
            min_score = 0.86 if key in ("kuwo", "kugou") else 0.78
            lyrics, translation = self._read_source_lyrics(key, ranked, min_score=min_score)
            if lyrics and not found_lyrics:
                found_lyrics = lyrics
                lyrics_key = key
            if translation:
                coverage = self._translation_coverage_text(
                    found_lyrics or detail.lyrics, translation
                )
                if coverage > best_translation_coverage + 0.02 or not found_translation:
                    found_translation = translation
                    translation_key = key
                    best_translation_coverage = coverage

        if not detail.lyrics and found_lyrics:
            detail.lyrics = found_lyrics
            detail.lyrics_source = f"{SOURCE_LABELS.get(lyrics_key, '多音源')}（补全）"
        if found_translation:
            old_coverage = self._translation_coverage(detail)
            new_coverage = self._translation_coverage_text(
                found_lyrics or detail.lyrics, found_translation
            )
            if not detail.translation or new_coverage > old_coverage + 0.10:
                detail.translation = found_translation
                detail.translation_source = f"{SOURCE_LABELS.get(translation_key, '多音源')}（翻译补全）"
        # 官方翻译缺失时，小语种/英文歌词用 MyMemory 做兜底机器翻译
        if (
            not detail.translation
            and detail.lyrics
            and self.settings.machine_translation
            and not detail.instrumental
            and not is_placeholder_lyrics(detail.lyrics)
            and detect_language(build_doc(detail.lyrics, "").plain_lyrics) not in ("", "zh", "en")
        ):
            try:
                machine_lrc = self.translator.translate_doc(build_doc(detail.lyrics, ""))
            except Exception:
                machine_lrc = ""
            if machine_lrc:
                detail.translation = machine_lrc
                detail.translation_source = "机器翻译（MyMemory）"
        if found_translation:
            with self._lyrics_lock:
                self._lyrics_cache[cache_key] = (found_lyrics, found_translation)

    @staticmethod
    def _translation_coverage_text(lyrics: str, translation: str) -> float:
        if not translation:
            return 0.0
        return build_doc(lyrics, translation).translation_coverage

    def _translation_coverage(self, detail: SongDetail) -> float:
        return self._translation_coverage_text(detail.lyrics, detail.translation)

    def _read_source_lyrics(
        self, source_key: str, ranked: list[Candidate], min_score: float = 0.78
    ) -> tuple[str, str]:
        found_lyrics = ""
        found_translation = ""
        source = self.sources[source_key]
        for cand in ranked[:8]:
            if cand.score < min_score:
                break
            try:
                if hasattr(source, "fetch_lyrics"):
                    lyrics, translation = source.fetch_lyrics(cand)  # type: ignore[attr-defined]
                else:
                    extra = source.fetch(cand)
                    lyrics, translation = extra.lyrics, extra.translation
            except Exception:
                continue
            if lyrics:
                found_lyrics = found_lyrics or lyrics
            if translation:
                found_translation = found_translation or translation
            if found_lyrics and found_translation:
                break
        return found_lyrics, found_translation

    # ------------------------------------------------------------------ Meta
    @staticmethod
    def _candidate_meta(candidate: Candidate) -> Meta:
        label = SOURCE_LABELS.get(candidate.source, candidate.source)
        return Meta(
            title=candidate.title,
            artists=list(candidate.artists),
            album=candidate.album,
            year=candidate.year,
            cover=b"",
            cover_mime="",
            source=candidate.source,
            source_id=candidate.source_id,
            source_label=label,
        )

    @staticmethod
    def meta_from_detail(detail: SongDetail, candidate: Candidate) -> Meta:
        label = SOURCE_LABELS.get(detail.source, detail.source)
        instrumental = detail.instrumental or is_instrumental(detail.title)
        artists = split_artists("、".join(detail.artists or candidate.artists))
        return Meta(
            title=strip_media_suffix(detail.title or candidate.title),
            artists=artists,
            album=detail.album or candidate.album,
            year=detail.year or candidate.year,
            track=detail.track,
            genre=detail.genre,
            cover=detail.cover,
            cover_mime=detail.cover_mime,
            lyrics=detail.lyrics,
            translation=detail.translation,
            source=detail.source,
            source_id=detail.source_id,
            source_label=label,
            instrumental=instrumental,
        )
