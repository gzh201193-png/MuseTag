"""多格式标签写入：MP3 / FLAC / M4A / OGG / Opus / WAV / AIFF。

优先使用安全写入：先复制到同目录临时文件，写入并回读校验成功后再原子替换原文件。
"""

from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import mutagen
from mutagen.aiff import AIFF
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, TXXX, TYER, USLT
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.wave import WAVE

from .images import image_mime, prepare_cover
from .lyrics import build_doc, build_lrc, to_crlf
from .models import Meta
from .parser import WRITABLE_EXTENSIONS

log = logging.getLogger(__name__)

SUPPORTED_WRITE_EXTENSIONS = WRITABLE_EXTENSIONS


def is_network_path(path: Path) -> bool:
    """判断文件是否位于 SMB/UNC 或映射的网络驱动器。

    SMB 上“复制到同目录临时文件再 os.replace”会额外传输整首歌，
    大文件看起来像卡住；网络路径改为原地写入。
    """
    text = str(path)
    if text.startswith("\\\\"):
        return True
    if os.name != "nt":
        return text.startswith("//")
    try:
        drive, _ = os.path.splitdrive(os.path.abspath(text))
        if not drive:
            return False
        import ctypes

        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4
    except Exception:
        return False


_COVER_KEYS = {"APIC", "covr", "METADATA_BLOCK_PICTURE", "metadata_block_picture"}
_LYRIC_KEYS = {"USLT", "LYRICS", "UNSYNCEDLYRICS", "LYRICS_TRANSLATION", "©lyr", "\xa9lyr"}
_FIELD_KEYS_ID3 = {"TIT2", "TPE1", "TALB", "TPE2", "TDRC", "TYER", "TRCK", "TCON"}


class TagError(RuntimeError):
    pass


@dataclass
class WriteResult:
    ok: bool
    message: str
    path: Path | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExistingTags:
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0
    format_name: str = ""

    @property
    def summary(self) -> str:
        parts = [p for p in (self.artist, self.title, self.album) if p]
        return " / ".join(parts)


def _first(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value)


def _safe_get(tags, key):
    """mutagen 的部分标签字典在键不存在时会抛 ValueError。"""
    if tags is None:
        return None
    try:
        return tags.get(key) if hasattr(tags, "get") else None
    except Exception:
        return None


def read_existing(path: Path) -> ExistingTags:
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            return ExistingTags()
        tags = audio.tags or {}
        title = _first(_safe_get(tags, "title"))
        artist = _first(_safe_get(tags, "artist"))
        album = _first(_safe_get(tags, "album"))
        duration = float(getattr(audio.info, "length", 0) or 0)
        if not (title or artist or album):
            # WAV/AIFF 等格式的 Easy 接口不会映射 ID3 帧，退回原始标签读取
            raw = mutagen.File(path)
            raw_tags = raw.tags if raw is not None else None
            if raw_tags:
                if hasattr(raw_tags, "getall"):
                    title = title or str(_safe_get(raw_tags, "TIT2") or "")
                    artist = artist or str(_safe_get(raw_tags, "TPE1") or "")
                    album = album or str(_safe_get(raw_tags, "TALB") or "")
                else:
                    title = title or _first(_safe_get(raw_tags, "\xa9nam") or _safe_get(raw_tags, "title"))
                    artist = artist or _first(_safe_get(raw_tags, "\xa9ART") or _safe_get(raw_tags, "artist"))
                    album = album or _first(_safe_get(raw_tags, "\xa9alb") or _safe_get(raw_tags, "album"))
        return ExistingTags(title=title, artist=artist, album=album, duration=duration, format_name=type(audio).__name__)
    except Exception as exc:
        log.debug("读取已有标签失败 %s：%s", path, exc)
        return ExistingTags()


def probe_duration(path: Path) -> float:
    try:
        audio = mutagen.File(path)
        if audio is None:
            return 0.0
        return float(getattr(audio.info, "length", 0) or 0)
    except Exception as exc:
        log.debug("读取时长失败 %s：%s", path, exc)
        return 0.0


def _lyrics_payload(meta: Meta, settings) -> tuple[str, str]:
    """返回 (写进音频标签的歌词, 单独的译文)。

    两段都是带时间轴的 LRC：椒盐音乐等播放器读内嵌歌词时按 LRC 解析，
    写纯文本会显示成没有时间轴的一整块，甚至只挑到中文译文那一份。
    """
    if not settings.write_lyrics:
        return "", ""
    if meta.instrumental and settings.skip_instrumental_lyrics:
        # 纯音乐也写一句占位歌词，播放器会显示“纯音乐，请欣赏”，而不是“无歌词”
        return to_crlf("[00:00.00]纯音乐，请欣赏"), ""
    doc = build_doc(meta.lyrics, meta.translation)
    if doc.is_empty:
        return "", ""
    bilingual = bool(settings.lyrics_embed_translation and doc.has_translation)
    lyrics = to_crlf(
        build_lrc(
            doc,
            title=meta.title,
            artist=meta.artist_text,
            album=meta.album,
            bilingual=bilingual,
        )
    )
    translation = ""
    if doc.has_translation:
        translation = to_crlf(build_lrc(doc, bilingual=False, by="", translation_only=True))
    return lyrics, translation


def _cover_payload(meta: Meta, settings) -> tuple[bytes, str]:
    if not settings.write_cover or not meta.cover:
        return b"", ""
    return prepare_cover(
        meta.cover,
        meta.cover_mime,
        max_size=settings.cover_max_size,
        compress=settings.compress_cover,
    )


def _lyric_lang(text: str) -> str:
    """按歌词正文判断 USLT 的 lang：中文歌标 chi，其余标 eng。

    椒盐音乐这类播放器会按语言挑 USLT 帧，中文歌词标成 eng 时可能被跳过。
    只统计去掉 ``[ti:]``/时间轴之后的正文，避免英文歌名、艺术家名把比例拉低。
    """
    body: list[str] = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^\[[^\]]*\]", "", raw.strip()).strip()
        if line:
            body.append(line)
    sample = "\n".join(body)
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in sample if "a" <= ch.lower() <= "z")
    # 英文歌的双语歌词里中文译文约占一半，仍按英文标记；中文歌基本全是汉字
    if cjk and cjk > latin * 0.6:
        return "chi"
    return "eng"


def _field_flags(settings) -> tuple[bool, bool, bool, bool]:
    return (
        bool(getattr(settings, "write_title", True)),
        bool(getattr(settings, "write_artist", True)),
        bool(getattr(settings, "write_album", True)),
        bool(getattr(settings, "write_extra", True)),
    )


def _apply_id3(
    audio,
    meta: Meta,
    cover: bytes,
    cover_mime: str,
    lyrics: str,
    translation: str,
    settings,
    id3_major: int = 3,
) -> None:
    write_title, write_artist, write_album, write_extra = _field_flags(settings)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    field_keys: set[str] = set()
    if write_title:
        field_keys.add("TIT2")
    if write_artist:
        field_keys.update({"TPE1", "TPE2"})
    if write_album:
        field_keys.add("TALB")
    if write_extra:
        field_keys.update({"TDRC", "TYER", "TRCK", "TCON"})
    for key in list(tags.keys()):
        if key in field_keys:
            del tags[key]
        elif cover and key.startswith("APIC"):
            del tags[key]
        elif (lyrics or translation) and (key.startswith("USLT") or key.startswith("TXXX:LYRICS")):
            del tags[key]
    if write_title and meta.title:
        tags.add(TIT2(encoding=3, text=meta.title))
    if write_artist:
        if meta.artist_text:
            tags.add(TPE1(encoding=3, text=meta.artist_text))
        album_artist = meta.album_artist or (meta.artists[0] if meta.artists else "")
        if album_artist:
            tags.add(TPE2(encoding=3, text=album_artist))
    if write_album and meta.album:
        tags.add(TALB(encoding=3, text=meta.album))
    if write_extra:
        if meta.year:
            # ID3v2.3 用 TYER，ID3v2.4 用 TDRC；写错版本的话部分播放器会读不出年份
            if id3_major >= 4:
                tags.add(TDRC(encoding=3, text=meta.year))
            else:
                tags.add(TYER(encoding=3, text=meta.year))
        if meta.track:
            tags.add(TRCK(encoding=3, text=meta.track))
        if meta.genre:
            tags.add(TCON(encoding=3, text=meta.genre))
    if cover:
        tags.add(APIC(encoding=3, mime=cover_mime, type=3, desc="Cover", data=cover))
    if lyrics:
        # 只写一份双语 LRC 的 USLT：写两份（原文 + 译文）时，部分播放器会只挑中文
        # 那份纯文本显示，看起来就是“只有中文、没有时间轴”。
        tags.add(USLT(encoding=3, lang=_lyric_lang(lyrics), desc="", text=lyrics))
    if translation:
        tags.add(TXXX(encoding=3, desc="LYRICS_TRANSLATION", text=translation))


def _save(audio, v2_version: int | None = None) -> None:
    if v2_version is not None:
        try:
            audio.save(v2_version=v2_version)
            return
        except TypeError:
            pass
    audio.save()


def _apply_flac(
    audio: FLAC,
    meta: Meta,
    cover: bytes,
    cover_mime: str,
    lyrics: str,
    translation: str,
    settings,
) -> None:
    write_title, write_artist, write_album, write_extra = _field_flags(settings)
    keys: list[str] = []
    if write_title:
        keys.append("TITLE")
    if write_artist:
        keys.extend(["ARTIST", "ALBUMARTIST"])
    if write_album:
        keys.append("ALBUM")
    if write_extra:
        keys.extend(["DATE", "YEAR", "TRACKNUMBER", "TRACKTOTAL", "GENRE"])
    if lyrics:
        keys.extend(["LYRICS", "UNSYNCEDLYRICS"])
    if translation:
        keys.append("LYRICS_TRANSLATION")
    for key in keys:
        audio.pop(key, None)

    if write_title and meta.title:
        audio["TITLE"] = [meta.title]
    if write_artist:
        if meta.artists:
            audio["ARTIST"] = list(meta.artists)
        elif meta.artist_text:
            audio["ARTIST"] = [meta.artist_text]
        album_artist = meta.album_artist or (meta.artists[0] if meta.artists else "")
        if album_artist:
            audio["ALBUMARTIST"] = [album_artist]
    if write_album and meta.album:
        audio["ALBUM"] = [meta.album]
    if write_extra:
        if meta.year:
            audio["DATE"] = [meta.year]
        if meta.track:
            audio["TRACKNUMBER"] = [meta.track]
        if meta.genre:
            audio["GENRE"] = [meta.genre]
    if lyrics:
        audio["LYRICS"] = [lyrics]
    if translation:
        audio["LYRICS_TRANSLATION"] = [translation]
    if cover:
        audio.clear_pictures()
        picture = Picture()
        picture.type = 3
        picture.mime = cover_mime or "image/jpeg"
        picture.desc = "Cover"
        picture.data = cover
        audio.add_picture(picture)


def _apply_mp4(
    audio: MP4,
    meta: Meta,
    cover: bytes,
    cover_mime: str,
    lyrics: str,
    translation: str,
    settings,
) -> None:
    write_title, write_artist, write_album, write_extra = _field_flags(settings)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    keys: list[str] = []
    if write_title:
        keys.append("\xa9nam")
    if write_artist:
        keys.extend(["\xa9ART", "aART"])
    if write_album:
        keys.append("\xa9alb")
    if write_extra:
        keys.extend(["\xa9day", "\xa9gen", "trkn"])
    if lyrics:
        keys.append("\xa9lyr")
    if translation:
        keys.append("----:com.apple.iTunes:LYRICS_TRANSLATION")
    for key in keys:
        if key in tags:
            del tags[key]

    if write_title and meta.title:
        tags["\xa9nam"] = [meta.title]
    if write_artist:
        if meta.artist_text:
            tags["\xa9ART"] = [meta.artist_text]
        album_artist = meta.album_artist or (meta.artists[0] if meta.artists else "")
        if album_artist:
            tags["aART"] = [album_artist]
    if write_album and meta.album:
        tags["\xa9alb"] = [meta.album]
    if write_extra:
        if meta.year:
            tags["\xa9day"] = [meta.year]
        if meta.genre:
            tags["\xa9gen"] = [meta.genre]
        if meta.track:
            track_no = 0
            try:
                track_no = int(str(meta.track).split("/")[0])
            except ValueError:
                track_no = 0
            if track_no:
                tags["trkn"] = [(track_no, 0)]
    if lyrics:
        tags["\xa9lyr"] = [lyrics]
    if translation:
        tags["----:com.apple.iTunes:LYRICS_TRANSLATION"] = [MP4FreeForm(translation.encode("utf-8"))]
    if cover:
        fmt = MP4Cover.FORMAT_PNG if (cover_mime or "").endswith("png") else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(cover, imageformat=fmt)]


def _apply_ogg(
    audio,
    meta: Meta,
    cover: bytes,
    cover_mime: str,
    lyrics: str,
    translation: str,
    settings,
) -> None:
    write_title, write_artist, write_album, write_extra = _field_flags(settings)
    keys: list[str] = []
    if write_title:
        keys.append("TITLE")
    if write_artist:
        keys.extend(["ARTIST", "ALBUMARTIST"])
    if write_album:
        keys.append("ALBUM")
    if write_extra:
        keys.extend(["DATE", "TRACKNUMBER", "GENRE"])
    if lyrics:
        keys.extend(["LYRICS", "UNSYNCEDLYRICS"])
    if translation:
        keys.append("LYRICS_TRANSLATION")
    if cover:
        keys.append("METADATA_BLOCK_PICTURE")
    for key in keys:
        audio.pop(key, None)

    if write_title and meta.title:
        audio["TITLE"] = [meta.title]
    if write_artist:
        if meta.artists:
            audio["ARTIST"] = list(meta.artists)
        elif meta.artist_text:
            audio["ARTIST"] = [meta.artist_text]
        album_artist = meta.album_artist or (meta.artists[0] if meta.artists else "")
        if album_artist:
            audio["ALBUMARTIST"] = [album_artist]
    if write_album and meta.album:
        audio["ALBUM"] = [meta.album]
    if write_extra:
        if meta.year:
            audio["DATE"] = [meta.year]
        if meta.track:
            audio["TRACKNUMBER"] = [meta.track]
        if meta.genre:
            audio["GENRE"] = [meta.genre]
    if lyrics:
        audio["LYRICS"] = [lyrics]
    if translation:
        audio["LYRICS_TRANSLATION"] = [translation]
    if cover:
        picture = Picture()
        picture.type = 3
        picture.mime = cover_mime or "image/jpeg"
        picture.desc = "Cover"
        picture.data = cover
        encoded = base64.b64encode(picture.write()).decode("ascii")
        audio["METADATA_BLOCK_PICTURE"] = [encoded]


def _apply_to_file(path: Path, meta: Meta, settings) -> list[str]:
    ext = path.suffix.lower()
    if ext not in SUPPORTED_WRITE_EXTENSIONS:
        raise TagError(f"暂不支持写入 {ext or '未知'} 格式，支持：MP3 / FLAC / M4A / OGG / Opus / WAV / AIFF")
    cover, cover_mime = _cover_payload(meta, settings)
    if cover and not cover_mime:
        cover_mime = image_mime(cover) or "image/jpeg"
    lyrics, translation = _lyrics_payload(meta, settings)
    warnings: list[str] = []

    try:
        if ext in (".mp3", ".wav", ".aiff", ".aif"):
            if ext == ".mp3":
                audio = MP3(str(path))
            elif ext == ".wav":
                audio = WAVE(str(path))
            else:
                audio = AIFF(str(path))
            _apply_id3(audio, meta, cover, cover_mime, lyrics, translation, settings, id3_major=3)
            _save(audio, v2_version=3)
        elif ext == ".flac":
            audio = FLAC(str(path))
            _apply_flac(audio, meta, cover, cover_mime, lyrics, translation, settings)
            audio.save()
        elif ext in (".m4a", ".mp4"):
            audio = MP4(str(path))
            _apply_mp4(audio, meta, cover, cover_mime, lyrics, translation, settings)
            audio.save()
        elif ext in (".ogg", ".oga"):
            audio = OggVorbis(str(path))
            _apply_ogg(audio, meta, cover, cover_mime, lyrics, translation, settings)
            audio.save()
        elif ext == ".opus":
            audio = OggOpus(str(path))
            _apply_ogg(audio, meta, cover, cover_mime, lyrics, translation, settings)
            audio.save()
        else:
            raise TagError(f"暂不支持写入 {ext} 格式")
    except TagError:
        raise
    except Exception as exc:
        raise TagError(f"写入标签失败：{exc}") from exc
    return warnings


def _write_sidecars(path: Path, meta: Meta, settings, cover: bytes) -> list[str]:
    warnings: list[str] = []
    if settings.write_lrc:
        try:
            _write_lrc(path, meta, settings)
        except OSError as exc:
            warnings.append(f"LRC 写入失败：{exc}")
    if settings.write_cover_file and cover:
        try:
            cover_path = path.with_name(path.stem + ".cover.jpg")
            cover_path.write_bytes(cover)
        except OSError as exc:
            warnings.append(f"封面文件写入失败：{exc}")
    return warnings


def _write_lrc(path: Path, meta: Meta, settings) -> None:
    if meta.instrumental and settings.skip_instrumental_lyrics:
        return
    doc = build_doc(meta.lyrics, meta.translation)
    if doc.is_empty:
        return
    text = build_lrc(
        doc,
        title=meta.title,
        artist=meta.artist_text,
        album=meta.album,
        bilingual=settings.lrc_bilingual,
    )
    if not text:
        return
    lrc_path = path.with_suffix(".lrc")
    lrc_path.write_bytes(b"\xef\xbb\xbf" + to_crlf(text).encode("utf-8"))


def _has_embedded_lyrics(audio) -> bool:
    tags = getattr(audio, "tags", None)
    if tags is None:
        return False
    try:
        keys = list(tags.keys())
    except Exception:
        return False
    for raw in keys:
        key = str(raw)
        upper = key.upper()
        if upper.startswith("USLT") or upper in {"LYRICS", "UNSYNCEDLYRICS"}:
            return True
        if key in {"\xa9lyr", "©lyr"} or upper.endswith(":LYRICS"):
            return True
    return False


def _has_embedded_cover(audio) -> bool:
    try:
        if getattr(audio, "pictures", None):
            return True
    except Exception:
        pass
    tags = getattr(audio, "tags", None)
    if tags is None:
        return False
    try:
        if hasattr(tags, "getall") and tags.getall("APIC"):
            return True
        if tags.get("covr"):
            return True
        if tags.get("METADATA_BLOCK_PICTURE"):
            return True
    except Exception:
        return False
    return False


def _verify(path: Path, meta: Meta, settings) -> list[str]:
    """写完后回读，确认标题、歌词、封面确实进了音频标签。"""
    warnings: list[str] = []
    try:
        audio = mutagen.File(path)
    except Exception as exc:
        return [f"写入后回读失败：{exc}"]
    if audio is None:
        return ["写入后回读失败：无法识别写入后的文件"]
    info = read_existing(path)
    if settings.write_title and meta.title and info.title and info.title.strip() != meta.title.strip():
        # 某些格式读取时会合并多值，不做严格失败，仅记录
        log.debug("标签回读标题不一致：%r != %r", info.title, meta.title)
    lyrics, _translation = _lyrics_payload(meta, settings)
    if lyrics and not _has_embedded_lyrics(audio):
        warnings.append("歌词没有写进音频标签")
    if settings.write_cover and meta.cover and not _has_embedded_cover(audio):
        warnings.append("封面没有写进音频标签")
    return warnings


def write_tags(track_path: Path, meta: Meta, settings) -> WriteResult:
    path = Path(track_path)
    if not path.exists():
        return WriteResult(False, "文件不存在", path)
    if not meta.title.strip():
        return WriteResult(False, "标题为空，无法写入", path)
    if path.suffix.lower() not in SUPPORTED_WRITE_EXTENSIONS:
        return WriteResult(False, f"暂不支持 {path.suffix or '该'} 格式", path)

    warnings: list[str] = []
    safe_write = settings.safe_write
    if safe_write and is_network_path(path):
        # 网络共享避免整文件复制+原子替换，直接原地写，速度更快也更兼容 SMB。
        safe_write = False
        warnings.append("网络共享/飞牛等 SMB 路径已切换为原地写入")
    prepared_cover, _ = _cover_payload(meta, settings) if settings.write_cover_file else (b"", "")
    if safe_write:
        tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:8]}.musetag{path.suffix}")
        try:
            shutil.copy2(path, tmp)
            warnings.extend(_apply_to_file(tmp, meta, settings))
            warnings.extend(_verify(tmp, meta, settings))
            for attempt in range(2):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 0:
                        time.sleep(0.35)
                        continue
                    raise
        except PermissionError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return WriteResult(
                False,
                "文件被占用或没有写入权限（原文件未改动）："
                "请关闭播放器/同步软件，或把文件复制到本地磁盘后再试；"
                f"MuMu 等共享文件夹需要额外权限。{exc}",
                path,
            )
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return WriteResult(False, f"写入失败（原文件未改动）：{exc}", path)
    else:
        try:
            warnings.extend(_apply_to_file(path, meta, settings))
            warnings.extend(_verify(path, meta, settings))
        except Exception as exc:
            return WriteResult(False, f"写入失败：{exc}", path)

    if settings.write_cover_file and not prepared_cover:
        prepared_cover, _ = _cover_payload(meta, settings)
    warnings.extend(_write_sidecars(path, meta, settings, prepared_cover))
    return WriteResult(True, "标签写入成功", path, warnings)


def supported_file(path: Path) -> bool:
    return path.suffix.lower() in WRITABLE_EXTENSIONS
