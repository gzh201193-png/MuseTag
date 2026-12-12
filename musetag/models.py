"""应用内使用的数据模型。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------- 文件名解析

@dataclass
class ParsedName:
    """从文件名解析出的作者 / 曲名。"""

    source_name: str
    stem: str
    artist_text: str
    artists: list[str]
    title: str
    had_separator: bool

    @property
    def artist_display(self) -> str:
        return "、".join(self.artists) if self.artists else self.artist_text

    @property
    def is_empty(self) -> bool:
        return not self.title.strip() and not self.artist_text.strip()


# ------------------------------------------------------------------- 搜索结果

@dataclass
class Candidate:
    """音乐平台返回的一条搜索结果。"""

    source: str
    source_id: str
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration: float = 0.0          # 秒
    cover_url: str = ""
    year: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0             # 0..1，匹配后填充

    @property
    def uid(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def artist_text(self) -> str:
        return "、".join(self.artists)

    @property
    def duration_text(self) -> str:
        if not self.duration:
            return "--:--"
        seconds = int(round(self.duration))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    @property
    def score_text(self) -> str:
        return f"{self.score * 100:.0f}%"


@dataclass
class SongDetail:
    """某个候选歌曲的完整信息（含封面与歌词）。"""

    source: str
    source_id: str
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration: float = 0.0
    year: str = ""
    track: str = ""
    genre: str = ""
    cover: bytes = b""
    cover_mime: str = ""
    lyrics: str = ""               # 原文 LRC / 纯文本
    translation: str = ""          # 翻译 LRC / 纯文本
    lyrics_source: str = ""
    translation_source: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    instrumental: bool = False

    @property
    def artist_text(self) -> str:
        return "、".join(self.artists)

    @property
    def duration_text(self) -> str:
        if not self.duration:
            return "--:--"
        seconds = int(round(self.duration))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"


# ------------------------------------------------------------------- 标签信息

@dataclass
class Meta:
    """准备写入文件的标签。"""

    title: str = ""
    artists: list[str] = field(default_factory=list)
    album: str = ""
    album_artist: str = ""
    year: str = ""
    track: str = ""
    genre: str = ""
    cover: bytes = b""
    cover_mime: str = ""
    lyrics: str = ""
    translation: str = ""
    source: str = ""
    source_id: str = ""
    source_label: str = ""
    instrumental: bool = False

    @property
    def artist_text(self) -> str:
        return "、".join(a for a in self.artists if a)

    @property
    def has_cover(self) -> bool:
        return bool(self.cover)

    def copy(self) -> "Meta":
        return Meta(
            title=self.title,
            artists=list(self.artists),
            album=self.album,
            album_artist=self.album_artist,
            year=self.year,
            track=self.track,
            genre=self.genre,
            cover=self.cover,
            cover_mime=self.cover_mime,
            lyrics=self.lyrics,
            translation=self.translation,
            source=self.source,
            source_id=self.source_id,
            source_label=self.source_label,
            instrumental=self.instrumental,
        )


# --------------------------------------------------------------------- 曲目

STATUS_PENDING = "pending"
STATUS_SCANNING = "scanning"
STATUS_SEARCHING = "searching"
STATUS_MATCHED = "matched"
STATUS_WRITING = "writing"
STATUS_DONE = "done"
STATUS_ERROR = "error"
STATUS_NOT_FOUND = "not_found"
STATUS_SKIPPED = "skipped"

STATUS_LABELS = {
    STATUS_PENDING: "待匹配",
    STATUS_SCANNING: "读取中",
    STATUS_SEARCHING: "搜索中",
    STATUS_MATCHED: "已匹配",
    STATUS_WRITING: "写入中",
    STATUS_DONE: "已写入",
    STATUS_ERROR: "出错",
    STATUS_NOT_FOUND: "未找到",
    STATUS_SKIPPED: "已跳过",
}

STATUS_DOTS = {
    STATUS_PENDING: "○",
    STATUS_SCANNING: "◌",
    STATUS_SEARCHING: "◌",
    STATUS_MATCHED: "◉",
    STATUS_WRITING: "◌",
    STATUS_DONE: "●",
    STATUS_ERROR: "!",
    STATUS_NOT_FOUND: "–",
    STATUS_SKIPPED: "–",
}


@dataclass
class Track:
    """列表中的一首本地歌曲。"""

    id: str
    path: Path
    parsed: ParsedName
    duration: float = 0.0
    status: str = STATUS_PENDING
    score: float = 0.0
    source_key: str = ""
    source_label: str = ""
    error: str = ""
    meta: Meta = field(default_factory=Meta)
    candidates: list[Candidate] = field(default_factory=list)
    selected: Candidate | None = None
    detail: SongDetail | None = None
    existing_summary: str = ""
    existing_album: str = ""
    album_hint: str = ""

    @property
    def filename(self) -> str:
        return self.path.name

    @property
    def stem(self) -> str:
        return self.path.stem

    @property
    def extension(self) -> str:
        return self.path.suffix.lower()

    @property
    def size_text(self) -> str:
        try:
            size = self.path.stat().st_size
        except OSError:
            return "-"
        if size >= 1024 * 1024:
            return f"{size / 1024 / 1024:.1f} MB"
        return f"{size / 1024:.0f} KB"

    @property
    def duration_text(self) -> str:
        if not self.duration:
            return "--:--"
        seconds = int(round(self.duration))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)

    @property
    def status_dot(self) -> str:
        return STATUS_DOTS.get(self.status, "○")

    def reset_match(self) -> None:
        self.score = 0.0
        self.candidates.clear()
        self.selected = None
        self.detail = None
        self.error = ""
        self.meta = Meta(
            title=self.parsed.title,
            artists=list(self.parsed.artists),
            album=self.existing_album or self.album_hint,
            source="",
            source_id="",
            source_label="",
        )


def make_track(track_id: str, path: Path, parsed: ParsedName) -> Track:
    track = Track(id=track_id, path=path, parsed=parsed)
    track.meta = Meta(title=parsed.title, artists=list(parsed.artists))
    return track


def human_size(num: int) -> str:
    if num >= 1024 ** 3:
        return f"{num / 1024 ** 3:.1f} GB"
    if num >= 1024 ** 2:
        return f"{num / 1024 ** 2:.1f} MB"
    if num >= 1024:
        return f"{num / 1024:.0f} KB"
    return f"{num} B"


def path_for_display(path: Path) -> str:
    try:
        return str(path)
    except Exception:
        return os.fspath(path)
