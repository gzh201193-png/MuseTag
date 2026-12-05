"""LRC 歌词解析、原文/翻译合并与双语 LRC 输出。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_META_RE = re.compile(r"^\[(ti|ar|al|by|offset|re|ve|length|au|tt|kana|language|tool):(.*)\]$", re.IGNORECASE)
_OTHER_META_RE = re.compile(r"^\[[A-Za-z][A-Za-z0-9_\-]*:[^\]]*\]$")
_BRACKET_ONLY_RE = re.compile(r"^[\s\[\]]*$")


@dataclass
class LyricLine:
    time: float | None
    text: str
    translation: str = ""


@dataclass
class LyricDoc:
    lines: list[LyricLine] = field(default_factory=list)
    meta: dict[str, str] = field(default_factory=dict)
    raw: str = ""
    translation_raw: str = ""
    synced: bool = False

    @property
    def is_empty(self) -> bool:
        return not any(line.text.strip() for line in self.lines)

    @property
    def has_translation(self) -> bool:
        return any(line.translation.strip() for line in self.lines)

    @property
    def translation_coverage(self) -> float:
        """有原文的行里，有多大比例带翻译。"""
        lines = [line for line in self.lines if line.text.strip()]
        if not lines:
            return 0.0
        translated = sum(1 for line in lines if line.translation.strip())
        return translated / len(lines)

    @property
    def plain_lyrics(self) -> str:
        return "\n".join(line.text for line in self.lines if line.text.strip())

    @property
    def plain_translation(self) -> str:
        return "\n".join(line.translation for line in self.lines if line.translation.strip())

    def bilingual_text(self) -> str:
        out: list[str] = []
        for line in self.lines:
            if not line.text.strip() and not line.translation.strip():
                continue
            if line.text.strip():
                out.append(line.text)
            if line.translation.strip():
                out.append(line.translation)
        return "\n".join(out)

    def display_pairs(self) -> list[tuple[str, str]]:
        return [(line.text, line.translation) for line in self.lines if line.text.strip() or line.translation.strip()]


def _strip_bom(text: str) -> str:
    return (text or "").replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")


def _parse_timestamp(minutes: str, seconds: str, fraction: str | None) -> float:
    value = float(minutes) * 60 + float(seconds)
    if fraction:
        value += float(fraction) / (10 ** len(fraction))
    return value


def parse_lrc(text: str) -> LyricDoc:
    """解析 LRC/纯文本歌词。支持一行多个时间戳与常见元数据标签。"""
    text = _strip_bom(text)
    doc = LyricDoc(raw=text)
    if not text.strip():
        return doc

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        meta_match = _META_RE.match(line)
        if meta_match:
            key = meta_match.group(1).lower()
            value = meta_match.group(2).strip()
            if key != "offset":
                doc.meta[key] = value
            continue
        stamps = _TIME_RE.findall(line)
        content = _TIME_RE.sub("", line).strip()
        if not content or _BRACKET_ONLY_RE.match(content):
            continue
        if not stamps and _OTHER_META_RE.match(line):
            # [id:...] [hash:...] [total:...] 等平台附加信息
            continue
        if stamps:
            for minute, second, fraction in stamps:
                try:
                    timestamp = _parse_timestamp(minute, second, fraction or None)
                except ValueError:
                    continue
                doc.lines.append(LyricLine(timestamp, content))
        else:
            doc.lines.append(LyricLine(None, content))

    if any(line.time is not None for line in doc.lines):
        doc.synced = True
        # 按时间排序，同一时间保持原顺序
        doc.lines.sort(key=lambda item: (item.time if item.time is not None else 1e12))
        # 去掉完全重复的行
        deduped: list[LyricLine] = []
        seen: set[tuple[float | None, str]] = set()
        for item in doc.lines:
            key = (round(item.time, 2) if item.time is not None else None, item.text)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        doc.lines = deduped
    else:
        doc.synced = False
    return doc


def merge_translation(original: LyricDoc, translation: LyricDoc) -> LyricDoc:
    """把翻译按时间戳（或顺序）合并进原文。"""
    if original.is_empty:
        return original
    if translation.is_empty:
        return original

    merged = LyricDoc(
        lines=[LyricLine(line.time, line.text) for line in original.lines],
        meta=dict(original.meta),
        raw=original.raw,
        translation_raw=translation.raw,
        synced=original.synced,
    )
    trans_lines = [line for line in translation.lines if line.text.strip()]
    if not trans_lines:
        return merged

    # 情况一：两边都有时间戳，按时间就近匹配
    if original.synced and translation.synced:
        by_time: dict[float, str] = {}
        for line in trans_lines:
            if line.time is None:
                continue
            by_time.setdefault(round(line.time, 2), line.text)
        used: set[float] = set()
        exact_hits = 0
        for line in merged.lines:
            if line.time is None:
                continue
            key = round(line.time, 2)
            chosen = None
            if key in by_time and key not in used:
                chosen = by_time[key]
                used.add(key)
            else:
                nearest = None
                for t_key in by_time:
                    if t_key in used:
                        continue
                    distance = abs(t_key - line.time)
                    if distance <= 0.45 and (nearest is None or distance < nearest[0]):
                        nearest = (distance, t_key)
                if nearest:
                    chosen = by_time[nearest[1]]
                    used.add(nearest[1])
            if chosen:
                line.translation = chosen
                exact_hits += 1
        if exact_hits >= max(1, len(merged.lines) * 0.35):
            return merged

    # 情况二：按有效行顺序配对
    originals = [line for line in merged.lines if line.text.strip()]
    if not originals:
        return merged
    if len(trans_lines) == len(originals):
        for orig, trans in zip(originals, trans_lines):
            orig.translation = trans.text
    elif len(trans_lines) > len(originals):
        # 翻译多出来的行，附加到最后
        for orig, trans in zip(originals, trans_lines):
            orig.translation = trans.text
        for extra in trans_lines[len(originals):]:
            merged.lines.append(LyricLine(originals[-1].time, "", extra.text))
    else:
        # 翻译行少于原文时，按比例分配，避免整体错位
        for index, trans in enumerate(trans_lines):
            target = originals[round(index * (len(originals) - 1) / max(len(trans_lines) - 1, 1))]
            if not target.translation:
                target.translation = trans.text
    return merged


def build_doc(original_raw: str, translation_raw: str = "") -> LyricDoc:
    original = parse_lrc(original_raw)
    translation = parse_lrc(translation_raw)
    return merge_translation(original, translation)


def format_timestamp(seconds: float) -> str:
    centiseconds = max(0, int(round(seconds * 100)))
    minutes, remainder = divmod(centiseconds, 6000)
    secs, cs = divmod(remainder, 100)
    return f"[{minutes:02d}:{secs:02d}.{cs:02d}]"


def to_crlf(text: str) -> str:
    """安卓播放器/Windows 播放器对 CRLF 的兼容性最好，内嵌和 .lrc 都统一用 CRLF。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def build_lrc(
    doc: LyricDoc,
    title: str = "",
    artist: str = "",
    album: str = "",
    bilingual: bool = True,
    by: str = "MuseTag",
    translation_only: bool = False,
) -> str:
    """输出标准 LRC。双语时每句原文后紧跟同时间戳的译文。

    ``translation_only`` 只输出译文行（用于翻译标签）；没有时间轴的说明行
    （例如平台歌词开头的“作词：…”）在同步歌词里会被丢掉，避免播放器把它当成
    没有时间轴的第一句。
    """
    if doc.is_empty:
        return ""
    lines: list[str] = []
    if not translation_only:
        if title:
            lines.append(f"[ti:{title}]")
        if artist:
            lines.append(f"[ar:{artist}]")
        if album:
            lines.append(f"[al:{album}]")
        if by:
            lines.append(f"[by:{by}]")
    if doc.synced:
        for line in doc.lines:
            if line.time is None:
                continue
            if not line.text.strip() and not line.translation.strip():
                continue
            stamp = format_timestamp(line.time)
            if not translation_only and line.text.strip():
                lines.append(f"{stamp}{line.text}")
            if (bilingual or translation_only) and line.translation.strip():
                lines.append(f"{stamp}{line.translation}")
    else:
        for line in doc.lines:
            if not translation_only and line.text.strip():
                lines.append(line.text)
            if (bilingual or translation_only) and line.translation.strip():
                lines.append(line.translation)
    return "\n".join(lines) + "\n"


def plain_text(doc: LyricDoc, bilingual: bool = True) -> str:
    if doc.is_empty:
        return ""
    if bilingual and doc.has_translation:
        return doc.bilingual_text()
    return doc.plain_lyrics
