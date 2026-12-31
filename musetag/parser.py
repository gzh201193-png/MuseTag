"""文件名解析、文本归一化与匹配打分。

文件名约定：``作者1、作者2 - 歌曲名``。
解析只依赖文件名本身，绝不读取歌曲已有标签作为搜索依据。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .models import Candidate, ParsedName

# 支持的音频扩展名（标签写入能力见 tagging.py）
AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".m4a", ".mp4", ".ogg", ".opus", ".oga",
    ".wav", ".aiff", ".aif", ".aac", ".wma", ".ape", ".wv",
}
WRITABLE_EXTENSIONS = {".mp3", ".flac", ".m4a", ".mp4", ".ogg", ".opus", ".wav", ".aiff", ".aif"}

# 作者与曲名之间的分隔符：两侧带空格的横线，或全角破折号
_SPLIT_RE = re.compile(r"\s+[-–—－]\s*|\s*[-–—－]\s+|\s*－\s*")
_UNSPACED_HYPHEN_RE = re.compile(r"(?<=\S)-(?=\S)")
_HYPHEN_PREFIX_BLOCKLIST = {
    "lo", "hi", "t", "jay", "ac", "dc", "re", "u", "x", "a", "b", "y", "z",
}
_TRACK_PREFIX_RE = re.compile(
    r"^\s*(?:\[\s*\d{1,3}\s*\]|\(\s*\d{1,3}\s*\)|\d{1,3}\s*[.\-_、]\s*|\d{1,3}\s*[-–—]\s+)\s*"
)
_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:、|，|,|;|；|\||\s+/\s+|\s+&\s+|\s+feat\.?\s+|\s+ft\.?\s+|\s+vs\.?\s+|\s+x\s+)\s*",
    re.IGNORECASE,
)
_BRACKET_RE = re.compile(r"[\(\[（【]([^\)\]）】]*)[\)\]）】]")
_VERSION_WORDS = {
    "remix", "mix", "edit", "version", "live", "instrumental", "acoustic",
    "cover", "bootleg", "flip", "vip", "extended", "radio", "sped", "spedup",
    "slowed", "nightcore", "rework", "remake", "mashup", "medley", "demo",
    "original", "flip", "dub", "club", "festival", "bootleg",
}
_FEAT_WORDS = {"feat", "ft", "featuring"}
_STOP_WORDS = {
    "the", "and", "with", "of", "a", "an", "by", "for", "in", "on", "to",
    "remix", "mix", "edit", "version", "original", "radio", "extended",
    "feat", "ft", "featuring", "prod", "official", "audio", "video", "lyrics",
}
_SNIPPET_WORDS = (
    "片段", "试听", "慢速版", "加速版", "snippet", "preview", "8秒", "15秒",
    "30秒", "32秒", "一分钟", "cut版", "short version",
)
_COVER_WORDS = ("伴奏", "翻唱", "cover", "karaoke", "instrumental", "off vocal", "纯音乐")
_INSTRUMENTAL_RE = re.compile(
    # inst 必须独立成词，否则 "Against the Current" 会因为包含 inst 被误判成伴奏。
    r"(instrumental|(?<![a-z])inst\.?(?![a-z])|off[\s-]?vocal|karaoke|伴奏|纯音乐|无人声|backing\s+track|纯音)",
    re.IGNORECASE,
)
_LRC_STAMP_RE = re.compile(r"^(?:\s*\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+")
_LRC_META_RE = re.compile(r"^\[[A-Za-z][A-Za-z0-9_\-]*:.*\]$")
_MEDIA_SUFFIX_RE = re.compile(
    r"\s*\.(mp3|flac|m4a|mp4|aac|wav|ape|ogg|oga|opus|wma|wv|dsf|dff|aiff?|tak|mpc)\s*$",
    re.IGNORECASE,
)
_CREDIT_LINE_RE = re.compile(
    r"(作词|作曲|编曲|混音|制作人|监制|录音|母带|出品|发行|策划|统筹|和声|吉他|贝斯|弦乐|"
    r"\blyrics?\s+by\b|\bcomposed\s+by\b|\bproduced\s+by\b|\barranged\s+by\b|\bmixed\s+by\b|\bmastered\s+by\b)",
    re.IGNORECASE,
)
_FORBIDDEN_LINE_RE = re.compile(r"(未经.{0,12}许可|不得翻唱|翻录|版权归)", re.IGNORECASE)
_AI_LYRIC_RE = re.compile(r"(AI\s*歌词|TME\s*AI|由\s*AI\s*生成|AI\s*生成|人工智能|AI\s*lyrics)", re.IGNORECASE)
_FILLER_WORDS = {
    "the", "yeah", "yeh", "ya", "oh", "ooh", "hey", "ah", "ha", "la", "na", "uh", "mm", "hmm",
    "woo", "woah", "baby", "yep", "yay", "uhhuh", "Ү", "嗯", "啊", "啦", "哦", "耶", "哈", "呀",
    "嘿", "嗯哼", "啦啦", "啊啊", "哦哦", "耶耶",
}


def is_instrumental(text: str) -> bool:
    return bool(_INSTRUMENTAL_RE.search(text or ""))


def is_placeholder_lyrics(text: str) -> bool:
    """平台给纯音乐/无歌词歌曲返回的占位歌词。"""
    if not text:
        return False
    lowered = text.casefold()
    markers = ("纯音乐", "没有填词", "此歌曲为", "请欣赏", "暂无歌词", "instrumental", "无歌词")
    return len(text) < 400 and any(marker in lowered for marker in markers)


def is_sparse_lyrics(text: str) -> bool:
    """很短、没有翻译的歌词多半是制作人员名单/占位，不适合写进标签。

    注意：平台歌词基本都是 LRC，每行以 ``[mm:ss.xx]`` 开头。旧实现把带时间轴
    的行全部忽略，导致正常中文歌词（往往没有官方翻译）被误判成“稀疏”而清空。
    """
    if not text:
        return True
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _LRC_META_RE.match(line):
            continue
        line = _LRC_STAMP_RE.sub("", line).strip()
        if line:
            lines.append(line)
    plain = " ".join(lines)
    return len(plain) < 40 and len(lines) <= 2


def core_title(text: str) -> str:
    """去掉所有括号内容和文件后缀后的核心曲名，用于跨音源比对。

    ``A Little Story (小故事)`` 和 ``A Little Story`` 应视为同一首；
    ``(Live)``/``(Remix)`` 这类版本差异交给 version_info 判断。
    """
    return normalize(_BRACKET_RE.sub(" ", strip_media_suffix(text)))


def strip_media_suffix(text: str) -> str:
    """去掉平台返回标题里带的 .flac/.mp3 这类文件后缀。"""
    return _MEDIA_SUFFIX_RE.sub("", text or "").strip()


def is_ai_lyrics(text: str) -> bool:
    """平台用 AI 生成的歌词（纯音乐常被塞这种，内容基本是语气词）。"""
    return bool(text) and bool(_AI_LYRIC_RE.search(text))


def is_filler_lyrics(text: str, duration: float = 0.0) -> bool:
    """只有几句 yeah/the/嗯哼 这类语气词，多半是纯音乐被平台硬凑的歌词。"""
    if not text:
        return False
    lines: list[str] = []
    for raw in text.splitlines():
        line = _LRC_STAMP_RE.sub("", raw.strip()).strip()
        if not line or _LRC_META_RE.match(line):
            continue
        lines.append(line)
    if not 2 <= len(lines) <= 8:
        return False
    words: list[str] = []
    for line in lines:
        parts = re.split(r"[\s,，.。!！?？~～\-—]+", line)
        words.extend(part for part in parts if part)
    if not words:
        return False
    filler = [w for w in words if normalize(w) in _FILLER_WORDS or w.casefold() in _FILLER_WORDS]
    if len(filler) < len(words) * 0.8:
        return False
    # 歌词只覆盖前一小段、又有明显空档时更可疑
    return duration <= 0 or duration >= 90


def is_credit_lyrics(text: str) -> bool:
    """歌词正文只有作词/作曲/编曲/混音等制作人员名单。"""
    if not text:
        return False
    lines: list[str] = []
    for raw in text.splitlines():
        line = _LRC_STAMP_RE.sub("", raw.strip()).strip()
        if not line or _LRC_META_RE.match(line):
            continue
        lines.append(line)
    if not lines:
        return False
    if any(_FORBIDDEN_LINE_RE.search(line) for line in lines):
        return True
    hits = sum(1 for line in lines if _CREDIT_LINE_RE.search(line))
    return hits >= 2 and hits >= len(lines) * 0.6


# ------------------------------------------------------------------ 文本工具

def normalize(text: str) -> str:
    """紧凑归一化：NFKC + 小写 + 去掉标点空白。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text)).casefold()
    text = re.sub(r"[\(\)\[\]【】{}（）<>\"]", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "", text, flags=re.UNICODE)
    return text


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFC", str(text)).replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text).strip(" \t\r\n-–—－_")
    return text


def split_artists(artist_text: str) -> list[str]:
    if not artist_text:
        return []
    parts = _ARTIST_SPLIT_RE.split(artist_text)
    result: list[str] = []
    for part in parts:
        part = clean_text(part)
        if part and part.casefold() not in {p.casefold() for p in result}:
            result.append(part)
    return result[:12]


def strip_track_prefix(stem: str) -> str:
    current = stem
    for _ in range(2):
        new = _TRACK_PREFIX_RE.sub("", current, count=1).strip()
        if new == current or not new:
            break
        current = new
    return current


@dataclass
class VersionInfo:
    types: set[str]
    distinctive: list[str]
    featured: set[str]


def version_info(title: str) -> VersionInfo:
    """提取标题中的版本类型、版本特征词（如 remix 作者）与 feat 歌手。"""
    types: set[str] = set()
    distinctive: list[str] = []
    featured: set[str] = set()
    lowered = unicodedata.normalize("NFKC", title or "").casefold()
    for group in _BRACKET_RE.findall(lowered):
        tokens = [t for t in re.split(r"[\s:：,，/&+.\-–—_]+", group) if t]
        for token in tokens:
            if token in _FEAT_WORDS:
                types.add("feat")
                continue
            if token in _VERSION_WORDS:
                types.add(token)
                continue
            normalized = normalize(token)
            if len(normalized) >= 2 and token not in _STOP_WORDS and normalized not in distinctive:
                distinctive.append(normalized)
        # feat. 之后的名字
        match = re.search(r"\b(?:feat|ft)\.?\s+(.+)", group)
        if match:
            raw_names = re.split(r"\s+(?:and|&|with)\s+|、|,", match.group(1), flags=re.IGNORECASE)
            names: list[str] = []
            for raw_name in raw_names:
                names.extend(split_artists(raw_name))
            featured.update(names)
            # feat 歌手不是版本特征词，否则会把同一首歌的 feat 写法判成不同版本
            remove_tokens: set[str] = set()
            for name in names:
                normalized_name = normalize(name)
                if normalized_name:
                    remove_tokens.add(normalized_name)
                for part in re.split(r"\s+", name):
                    normalized_part = normalize(part)
                    if normalized_part:
                        remove_tokens.add(normalized_part)
            distinctive = [token for token in distinctive if token not in remove_tokens]
    # 括号外的版本词，如 "Song - Extended Mix"
    for token in re.split(r"[\s:：,，/&+.\-–—_]+", lowered):
        if token in _VERSION_WORDS:
            types.add(token)
    distinctive = [token for token in distinctive if token not in {normalize(t) for t in _VERSION_WORDS}]
    return VersionInfo(types, distinctive, featured)


def base_title(title: str) -> str:
    """去掉带版本/feat 提示的尾部括号，得到基础曲名。"""
    current = clean_text(title)
    for _ in range(3):
        match = re.search(r"\s*[\(\[（【]([^\)\]）】]*)[\)\]）】]\s*$", current)
        if not match:
            break
        inner = match.group(1).casefold()
        if any(word in inner for word in _VERSION_WORDS) or re.search(r"\b(?:feat|ft)\.?\b", inner):
            current = current[: match.start()].strip()
        else:
            break
    return current or clean_text(title)


# -------------------------------------------------------------------- 文件名

def parse_filename(filename_or_path: str | Path) -> ParsedName:
    """解析 ``作者 - 曲名``；没有分隔符时整个文件名作为曲名。"""
    raw = Path(str(filename_or_path)).name
    stem = Path(raw).stem if Path(raw).suffix else raw
    source_name = raw
    work = unicodedata.normalize("NFC", stem).replace("\u3000", " ")
    work = work.replace("_", " ")
    work = re.sub(r"\s+", " ", work).strip()
    work = strip_track_prefix(work)
    work = work.strip(" \t-–—－")
    # 去掉成对引号
    if len(work) >= 2 and work[0] in "\"'“”‘’" and work[-1] in "\"'“”‘’":
        work = work[1:-1].strip()

    artist_text = ""
    title = work
    had_separator = False
    matches = list(_SPLIT_RE.finditer(work))
    for match in matches:
        left = work[: match.start()].strip(" \t-–—－")
        right = work[match.end():].strip(" \t-–—－")
        if not left or not right:
            continue
        if len(left) > 80:
            continue
        artist_text = left
        title = right
        had_separator = True
        break

    # 兼容 "Ash-Melody (Original Mix)" 这种作者与曲名之间没有空格的写法。
    # 只在右侧像“曲名（版本信息）”时启用，避免把 Lo-fi / Jay-Z 等词拆坏。
    if not had_separator:
        for match in _UNSPACED_HYPHEN_RE.finditer(work):
            left = work[: match.start()].strip()
            right = work[match.end():].strip()
            if not left or not right or len(left) > 40 or len(right) > 120:
                continue
            if left.casefold() in _HYPHEN_PREFIX_BLOCKLIST:
                continue
            if not re.search(r"[A-Za-z\u4e00-\u9fff]", left):
                continue
            if not re.search(r"[A-Za-z\u4e00-\u9fff]", right):
                continue
            if not (re.search(r"[\(\[（【]", right) or " " in right):
                continue
            artist_text = left
            title = right
            had_separator = True
            break

    title = clean_text(title)
    artist_text = clean_text(artist_text)
    artists = split_artists(artist_text)
    if artists:
        artist_text = "、".join(artists)
    return ParsedName(
        source_name=source_name,
        stem=stem,
        artist_text=artist_text,
        artists=artists,
        title=title,
        had_separator=had_separator,
    )


def search_queries(parsed: ParsedName, max_queries: int = 5) -> list[str]:
    """生成由精确到宽泛的搜索词。

    对 Remix 之类标题，优先拼上版本特征词（如 "All We Know Virtual Riot"），
    这比把三四个作者全塞进查询更有效。
    """
    title = clean_text(parsed.title)
    base = base_title(title)
    info = version_info(title)
    artists = [a for a in parsed.artists if a]
    artist_main = artists[0] if artists else ""
    artist_text = " ".join(artists[:2]) if artists else parsed.artist_text
    candidates: list[str] = []
    if base and info.distinctive:
        candidates.append(f"{base} {' '.join(info.distinctive)}")
    if artist_main and base:
        candidates.append(f"{artist_main} {base}")
    if artist_text and title:
        candidates.append(f"{artist_text} {title}")
    if title:
        candidates.append(title)
    if base and base.casefold() != title.casefold():
        candidates.append(base)
    result: list[str] = []
    seen: set[str] = set()
    for query in candidates:
        query = re.sub(r"\s+", " ", query).strip()
        key = query.casefold()
        if query and key not in seen:
            seen.add(key)
            result.append(query)
    return result[:max_queries]


# -------------------------------------------------------------------- 相似度

def _artist_similarity(expected: list[str], actual: list[str]) -> float:
    if not expected:
        return 0.0
    if not actual:
        return 0.0
    actual_norm = [normalize(a) for a in actual if a]
    actual_joined = normalize(" ".join(actual))
    if not actual_norm:
        return 0.0
    scores: list[float] = []
    for artist in expected:
        exp = normalize(artist)
        if not exp:
            continue
        best = 0.0
        for act in actual_norm:
            if exp == act:
                best = max(best, 1.0)
            elif exp in act or act in exp:
                best = max(best, 0.92)
            else:
                best = max(best, SequenceMatcher(None, exp, act).ratio())
        if exp and exp in actual_joined:
            best = max(best, 0.95)
        scores.append(best)
    if not scores:
        return 0.0
    return 0.6 * (sum(scores) / len(scores)) + 0.4 * max(scores)


def _duration_similarity(expected: float, actual: float) -> float:
    if not expected or not actual:
        return 0.6
    diff = abs(expected - actual)
    if diff <= 2:
        return 1.0
    if diff <= 5:
        return 0.85
    if diff <= 10:
        return 0.62
    if diff <= 20:
        return 0.3
    return 0.0


def title_similarity(expected: str, actual: str) -> float:
    exp = normalize(expected)
    act = normalize(actual)
    if not exp or not act:
        return 0.0
    ratio = SequenceMatcher(None, exp, act).ratio()

    base = normalize(base_title(expected))
    if base and base in act and base != exp:
        coverage = len(base) / max(len(exp), 1)
        ratio = max(ratio, 0.55 + 0.25 * min(1.0, coverage))

    info = version_info(expected)
    if info.distinctive:
        hits = sum(1 for token in info.distinctive if token in act)
        fraction = hits / len(info.distinctive)
        if fraction >= 0.999:
            ratio += 0.08
        elif fraction <= 0:
            ratio -= 0.14
        else:
            ratio += 0.08 * fraction - 0.05
    elif info.types:
        present = any(normalize(token) and normalize(token) in act for token in info.types)
        ratio += 0.05 if present else -0.10
    if info.featured:
        missing = [name for name in info.featured if normalize(name) not in act]
        if missing:
            ratio -= 0.04
    if is_instrumental(expected) != is_instrumental(actual):
        ratio -= 0.22
    # 明显是片段/试听/伴奏/翻唱，而文件名没有这些词时，重罚
    expected_lower = unicodedata.normalize("NFKC", expected or "").casefold()
    actual_lower = unicodedata.normalize("NFKC", actual or "").casefold()
    if any(word in actual_lower and word not in expected_lower for word in _SNIPPET_WORDS):
        ratio -= 0.22
    if any(word in actual_lower and word not in expected_lower for word in _COVER_WORDS):
        ratio -= 0.18
    return max(0.0, min(1.0, ratio))



_ALBUM_EDITION_RE = re.compile(
    r"(deluxe|remaster(?:ed)?|expanded|special|limited|edition|version|explicit|clean|bonus|anniversary|super|single|ep)",
    re.I,
)


def album_similarity(expected: str, actual: str) -> float:
    """专辑名相似度，容忍 Deluxe/Remastered/精选集后缀。"""
    exp = normalize(expected)
    act = normalize(actual)
    if not exp or not act:
        return 0.0
    if exp == act:
        return 1.0
    if exp in act or act in exp:
        shorter = min(len(exp), len(act))
        longer = max(len(exp), len(act))
        return 0.82 + 0.16 * (shorter / max(longer, 1))
    # 去掉常见版本词后再比较，例如 "CALM (Deluxe)" vs "CALM"
    exp2 = normalize(_ALBUM_EDITION_RE.sub("", expected))
    act2 = normalize(_ALBUM_EDITION_RE.sub("", actual))
    if exp2 and act2:
        if exp2 == act2:
            return 0.9
        if exp2 in act2 or act2 in exp2:
            return 0.72
    return 0.0


def score_candidate(
    parsed: ParsedName,
    candidate: Candidate,
    file_duration: float = 0.0,
    album_hint: str = "",
    existing_album: str = "",
) -> float:
    """综合标题、作者、时长给候选打分，0..1。"""
    if not candidate.title:
        return 0.0
    title_score = title_similarity(parsed.title, candidate.title)
    artist_score = _artist_similarity(parsed.artists, candidate.artists)
    duration_score = _duration_similarity(file_duration, candidate.duration)

    if parsed.artists:
        if file_duration:
            score = 0.56 * title_score + 0.30 * artist_score + 0.14 * duration_score
        else:
            score = 0.64 * title_score + 0.36 * artist_score
        if artist_score >= 0.99 and title_score >= 0.92:
            score += 0.02
    else:
        if file_duration:
            score = 0.88 * title_score + 0.12 * duration_score
        else:
            score = 0.96 * title_score

    # 时长硬门槛：完整歌曲选到明显过短/过长的版本时直接重罚
    if file_duration >= 60 and candidate.duration:
        diff = abs(file_duration - candidate.duration)
        if diff > max(30.0, file_duration * 0.25):
            score *= 0.42
        elif diff > max(15.0, file_duration * 0.12):
            score *= 0.80
    # 本地是完整歌曲，却选到几十秒的片段/试听，直接降权
    if file_duration >= 90 and candidate.duration and candidate.duration < 60:
        score *= 0.60
    if is_instrumental(parsed.title) != is_instrumental(candidate.title):
        score *= 0.72
    # 文件夹名/已有专辑标签作为专辑线索：匹配时加分，明显冲突时轻微降权。
    if candidate.album:
        # 只在专辑匹配时给正向加分，不做负向降权。
        # 负向降权会把高分结果压到 0.93 以下，导致 auto_match 无法提前结束、
        # 每首歌都跑完全部搜索词，表现为“识别速度突然变慢”。
        if album_hint:
            sim = album_similarity(album_hint, candidate.album)
            if sim >= 0.82:
                score = min(1.0, score + 0.075)
            elif sim > 0.0:
                score = min(1.0, score + 0.035)
        if existing_album:
            sim = album_similarity(existing_album, candidate.album)
            if sim >= 0.82:
                score = min(1.0, score + 0.085)
            elif sim > 0.0:
                score = min(1.0, score + 0.04)
    return max(0.0, min(1.0, score))


def rank_candidates(
    parsed: ParsedName,
    candidates: list[Candidate],
    file_duration: float = 0.0,
    album_hint: str = "",
    existing_album: str = "",
) -> list[Candidate]:
    seen: dict[str, Candidate] = {}
    for candidate in candidates:
        if not candidate or not candidate.title:
            continue
        key = candidate.uid
        if key not in seen:
            candidate.score = score_candidate(parsed, candidate, file_duration, album_hint, existing_album)
            seen[key] = candidate

    # 跨音源一致性：多个平台都给出同一标题/作者/时长时，小幅加分。
    # 这能压住“只有一个平台出现、封面歌词却是另一首歌”的孤立结果。
    values = list(seen.values())
    for candidate in values:
        if candidate.score < 0.60:
            continue
        base = normalize(base_title(candidate.title))
        votes = 0
        for other in values:
            if other is candidate or other.source == candidate.source:
                continue
            if normalize(base_title(other.title)) != base:
                continue
            if _artist_similarity(candidate.artists, other.artists) < 0.80:
                continue
            if candidate.duration and other.duration:
                if abs(candidate.duration - other.duration) > 6:
                    continue
            votes += 1
        if votes:
            candidate.score = min(0.99, candidate.score + 0.018 * min(votes, 3))

    def album_strength(candidate: Candidate) -> float:
        strength = 0.0
        if album_hint and candidate.album:
            strength = max(strength, album_similarity(album_hint, candidate.album))
        if existing_album and candidate.album:
            strength = max(strength, album_similarity(existing_album, candidate.album))
        return strength

    # 专辑匹配只作为同分时的优先项，不改变基础分，避免拖慢提前结束。
    ranked = sorted(values, key=lambda item: (item.score, album_strength(item)), reverse=True)
    return ranked


def best_candidate(
    parsed: ParsedName,
    candidates: list[Candidate],
    file_duration: float = 0.0,
) -> tuple[Candidate | None, list[Candidate]]:
    ranked = rank_candidates(parsed, candidates, file_duration)
    return (ranked[0] if ranked else None), ranked
