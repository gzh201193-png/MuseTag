"""歌单同步：读取酷狗 / 网易云 / QQ 音乐歌单，并用歌单里的精确 ID 匹配本地文件。

公开歌单只需要分享链接或歌单 ID；私有歌单可以在界面里填浏览器 Cookie。
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .http import HttpClient
from .models import Candidate
from .parser import parse_filename


@dataclass
class PlaylistEntry:
    source: str
    source_id: str
    title: str
    artists: list[str]
    album: str = ""
    duration: float = 0.0
    cover_url: str = ""
    year: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def artist_text(self) -> str:
        return "、".join(self.artists)


@dataclass
class PlaylistInfo:
    source: str
    playlist_id: str
    name: str
    cover_url: str
    entries: list[PlaylistEntry]

    @property
    def label(self) -> str:
        return f"{self.name or '未命名歌单'} · {len(self.entries)} 首"


PLAYLIST_SOURCES = ("kugou", "netease", "qq")
PLAYLIST_LABELS = {"kugou": "酷狗音乐", "netease": "网易云音乐", "qq": "QQ 音乐"}

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
_KUGOU_HEADERS = {"User-Agent": _UA, "Referer": "https://www.kugou.com/"}
_NETEASE_HEADERS = {"User-Agent": _UA, "Referer": "https://music.163.com/"}
_QQ_HEADERS = {"User-Agent": _UA, "Referer": "https://y.qq.com/"}


def _headers(base: dict, cookie: str) -> dict:
    headers = dict(base)
    if cookie.strip():
        headers["Cookie"] = cookie.strip()
    return headers


def parse_playlist_id(source: str, raw: str) -> str:
    """从分享链接里取出歌单 ID；也接受直接输入的数字。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if source == "kugou":
        # 概念版/新版分享链接：m.kugou.com/songlist/gcid_xxx/?src_cid=xxx
        match = re.search(r"gcid_[0-9A-Za-z]+", text)
        if match:
            return match.group(0)
        match = re.search(r"src_cid=([0-9A-Za-z]+)", text)
        if match:
            return f"gcid_{match.group(1)}"
        match = re.search(r"(?:special/single|plist/list|specialid=|specialid/)(\d+)", text)
        if match:
            return match.group(1)
        match = re.search(r"(\d{4,})", text)
        if match:
            return match.group(1)
        if "kugou.com" in text or re.fullmatch(r"[0-9A-Za-z]{6,}", text):
            return text
        return ""
    if source == "netease":
        match = re.search(r"(?:playlist\?id=|playlist/|id=)(\d+)", text)
        if match:
            return match.group(1)
        match = re.search(r"(\d{4,})", text)
        return match.group(1) if match else ""
    match = re.search(r"(?:playlist/|disstid=)(\d+)", text)
    if match:
        return match.group(1)
    match = re.search(r"(\d{4,})", text)
    return match.group(1) if match else ""


def entry_to_candidate(entry: PlaylistEntry) -> Candidate:
    return Candidate(
        source=entry.source,
        source_id=entry.source_id,
        title=entry.title,
        artists=list(entry.artists),
        album=entry.album,
        duration=entry.duration,
        cover_url=entry.cover_url,
        year=entry.year,
        extra=dict(entry.extra),
        score=1.0,
    )


# ------------------------------------------------------------------ 酷狗
_KUGOU_MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
)


def _resolve_kugou_gcid(http: HttpClient, gcid: str, cookie: str) -> dict:
    """概念版 gcid 分享页里带 specialid，用它转成普通歌单接口。"""
    url = f"https://m.kugou.com/songlist/{gcid}/"
    headers = _headers(_KUGOU_HEADERS, cookie)
    headers["User-Agent"] = _KUGOU_MOBILE_UA
    html = http.get_text(url, headers=headers, use_cache=False)
    match = re.search(r"window\.\$output\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if not match:
        raise ValueError("酷狗概念版歌单页解析失败，请确认链接是公开歌单")
    try:
        data = json.loads(match.group(1))
    except ValueError as exc:
        raise ValueError(f"酷狗概念版歌单数据解析失败：{exc}") from exc
    info = (data.get("info") or {}).get("listinfo") or {}
    specialid = str(info.get("specialid") or "")
    if not specialid:
        raise ValueError("这个酷狗歌单没有可用的 specialid，可能是私密歌单，需要填 Cookie")
    return {
        "specialid": specialid,
        "name": str(info.get("name") or ""),
        "cover": str(info.get("pic") or "").replace("{size}", "300"),
        "count": int(info.get("count") or 0),
    }


_KUGOU_SALT = "OIlwieks28dk2k092lksi2UIkp"
_KUGOU_ANDROID_UA = "Android712-AndroidPhone-20489-130-0-pubsongscdn-wifi"


def _kugou_signed_params(global_id: str, begin_idx: int = 0) -> tuple[dict, str]:
    mid = "".join(random.choices("0123456789abcdef", k=32))
    params = {
        "dfid": "-",
        "mid": mid,
        "uuid": "-",
        "appid": 1005,
        "clientver": 20489,
        "clienttime": int(time.time()),
        "area_code": 1,
        "begin_idx": begin_idx,
        "plat": 1,
        "type": 1,
        "mode": 1,
        "personal_switch": 1,
        "extend_fields": "abtags,hot_cmt,popularization",
        "pagesize": 300,
        "global_collection_id": global_id,
    }
    joined = "".join(f"{key}={params[key]}" for key in sorted(params))
    params["signature"] = hashlib.md5((_KUGOU_SALT + joined + _KUGOU_SALT).encode()).hexdigest()
    return params, mid


def _fetch_kugou_global(http: HttpClient, global_id: str, cookie: str) -> PlaylistInfo:
    """用酷狗 Android 接口按 global_collection_id 取完整歌单（概念版短链会跳到这里）。"""
    entries: list[PlaylistEntry] = []
    name = f"酷狗歌单 {global_id}"
    cover = ""
    count = 0
    begin = 0
    for _page in range(20):
        params, mid = _kugou_signed_params(global_id, begin)
        headers = {
            "User-Agent": _KUGOU_ANDROID_UA,
            "dfid": "-",
            "mid": mid,
            "clienttime": str(params["clienttime"]),
            "kg-rc": "1",
            "kg-thash": "5d816a0",
            "kg-rec": "1",
            "kg-rf": "B9EDA08A64250DEFFBCADDEE00F8F25F",
        }
        if cookie.strip():
            headers["Cookie"] = cookie.strip()
        data = http.get_json(
            "https://gateway.kugou.com/pubsongs/v2/get_other_list_file_nofilt",
            params=params,
            headers=headers,
            use_cache=False,
        )
        if data.get("error_code") not in (0, None):
            raise ValueError(f"酷狗歌单接口返回错误：{data.get('errmsg') or data.get('error_code')}")
        payload = data.get("data") or {}
        info = payload.get("list_info") or {}
        if info:
            name = str(info.get("name") or name)
            cover = str(info.get("pic") or cover).replace("{size}", "300")
            try:
                count = int(info.get("count") or count)
            except (TypeError, ValueError):
                pass
        songs = payload.get("songs") or []
        if not songs:
            break
        for item in songs:
            if not isinstance(item, dict):
                continue
            display = str(item.get("name") or "").strip()
            parsed = parse_filename(display) if display else None
            title = parsed.title if parsed and parsed.title else display
            artists = list(parsed.artists) if parsed and parsed.artists else []
            if not artists:
                artists = [
                    str(s.get("name"))
                    for s in (item.get("singerinfo") or [])
                    if isinstance(s, dict) and s.get("name")
                ]
            song_hash = str(item.get("hash") or "")
            if not title or not song_hash:
                continue
            entries.append(
                PlaylistEntry(
                    source="kugou",
                    source_id=song_hash,
                    title=title,
                    artists=artists,
                    album=str((item.get("albuminfo") or {}).get("name") or ""),
                    duration=float(item.get("timelen") or 0) / 1000.0,
                    cover_url=str(item.get("cover") or "").replace("{size}", "300"),
                    extra={
                        "hash": song_hash,
                        "album_id": item.get("album_id"),
                        "mixsongid": item.get("mixsongid"),
                    },
                )
            )
        begin += len(songs)
        if count and begin >= count:
            break
    return PlaylistInfo("kugou", global_id, name, cover, entries)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _resolve_kugou_short(raw: str, cookie: str) -> str:
    """跟随一次酷狗短链，拿到真正的分享页地址。"""
    url = raw if raw.startswith("http") else f"https://t1.kugou.com/{raw}"
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": _KUGOU_MOBILE_UA})
    if cookie.strip():
        request.add_header("Cookie", cookie.strip())
    try:
        opener.open(request, timeout=15)
        return url
    except urllib.error.HTTPError as exc:
        location = exc.headers.get("Location") or ""
        return location or url
    except Exception:
        return url


def _fetch_kugou(http: HttpClient, playlist_id: str, cookie: str) -> PlaylistInfo:
    headers = _headers(_KUGOU_HEADERS, cookie)
    # 短链 / 概念版 / global collection 先解析成普通 specialid 或直接走签名接口
    if playlist_id.startswith("http") or re.fullmatch(r"[0-9A-Za-z]{6,}", playlist_id):
        target = _resolve_kugou_short(playlist_id, cookie)
        match = re.search(r"global_specialid=(collection_[0-9A-Za-z_]+)", target)
        if match:
            return _fetch_kugou_global(http, match.group(1), cookie)
        match = re.search(r"gcid_[0-9A-Za-z]+", target)
        if match:
            playlist_id = match.group(0)
        else:
            match = re.search(r"specialid=(\d+)", target)
            if match:
                playlist_id = match.group(1)
    if playlist_id.startswith("collection_"):
        return _fetch_kugou_global(http, playlist_id, cookie)
    entries: list[PlaylistEntry] = []
    total = None
    page = 1
    name = f"酷狗歌单 {playlist_id}"
    cover = ""
    if not playlist_id.isdigit():
        resolved = _resolve_kugou_gcid(http, playlist_id, cookie)
        playlist_id = resolved["specialid"]
        name = resolved["name"] or name
        cover = resolved["cover"]
    while page <= 30:
        data = http.get_json(
            "https://mobiles.kugou.com/api/v5/special/song",
            params={
                "specialid": playlist_id,
                "page": page,
                "pagesize": 100,
                "version": 8000,
                "plat": 0,
            },
            headers=headers,
            use_cache=False,
        )
        payload = data.get("data") or {}
        items = payload.get("info") or []
        if not isinstance(items, list):
            items = []
        if total is None:
            try:
                total = int(payload.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            filename = str(item.get("filename") or "").strip()
            parsed = parse_filename(filename) if filename else None
            title = parsed.title if parsed else filename
            artists = list(parsed.artists) if parsed else []
            if not title:
                continue
            song_hash = str(item.get("hash") or "")
            if not song_hash:
                continue
            entries.append(
                PlaylistEntry(
                    source="kugou",
                    source_id=song_hash,
                    title=title,
                    artists=artists,
                    duration=float(item.get("duration") or 0),
                    extra={
                        "hash": song_hash,
                        "album_id": item.get("album_id"),
                        "mixsongid": item.get("album_audio_id") or item.get("audio_id"),
                    },
                )
            )
        if not items or (total and len(entries) >= total):
            break
        page += 1
    return PlaylistInfo("kugou", playlist_id, name, cover, entries)


# ------------------------------------------------------------------ 网易云
def _fetch_netease(http: HttpClient, playlist_id: str, cookie: str) -> PlaylistInfo:
    headers = _headers(_NETEASE_HEADERS, cookie)
    data = http.get_json(
        "https://music.163.com/api/v6/playlist/detail",
        params={"id": playlist_id, "n": 1000, "s": 0},
        headers=headers,
        use_cache=False,
    )
    playlist = data.get("playlist") or {}
    tracks = playlist.get("tracks") or []
    track_count = int(playlist.get("trackCount") or 0)
    if track_count and len(tracks) < track_count:
        try:
            more = http.get_json(
                "https://music.163.com/api/playlist/track/all",
                params={"id": playlist_id, "limit": 1000, "offset": 0},
                headers=headers,
                use_cache=False,
            )
            songs = more.get("songs") or []
            if songs:
                tracks = songs
        except Exception:
            pass

    entries: list[PlaylistEntry] = []
    for song in tracks:
        if not isinstance(song, dict):
            continue
        album = song.get("al") or song.get("album") or {}
        artists = song.get("ar") or song.get("artists") or []
        names = [str(a.get("name")) for a in artists if isinstance(a, dict) and a.get("name")]
        duration = song.get("dt") or song.get("duration") or 0
        entries.append(
            PlaylistEntry(
                source="netease",
                source_id=str(song.get("id") or ""),
                title=str(song.get("name") or ""),
                artists=names,
                album=str(album.get("name") or ""),
                duration=float(duration) / 1000.0 if duration else 0.0,
                cover_url=str(album.get("picUrl") or ""),
                year=str(album.get("publishTime") or "")[:4] if album.get("publishTime") else "",
                extra={"album_id": album.get("id")},
            )
        )
    entries = [entry for entry in entries if entry.source_id and entry.title]
    return PlaylistInfo(
        "netease",
        playlist_id,
        str(playlist.get("name") or f"网易云歌单 {playlist_id}"),
        str(playlist.get("coverImgUrl") or ""),
        entries,
    )


# ------------------------------------------------------------------ QQ 音乐
def _fetch_qq(http: HttpClient, playlist_id: str, cookie: str) -> PlaylistInfo:
    headers = _headers(_QQ_HEADERS, cookie)
    data = http.get_json(
        "https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg",
        params={
            "disstid": playlist_id,
            "type": 1,
            "json": 1,
            "utf8": 1,
            "onlysong": 0,
            "new_format": 1,
            "format": "json",
        },
        headers=headers,
        use_cache=False,
    )
    cdlist = data.get("cdlist") or []
    if not cdlist:
        raise ValueError("QQ 音乐没有返回歌单，可能歌单不存在或不是公开歌单")
    cd = cdlist[0]
    entries: list[PlaylistEntry] = []
    for song in cd.get("songlist") or []:
        if not isinstance(song, dict):
            continue
        album = song.get("album") or {}
        singers = song.get("singer") or []
        names = [str(s.get("name")) for s in singers if isinstance(s, dict) and s.get("name")]
        songmid = str(song.get("mid") or song.get("songmid") or "")
        albummid = str(album.get("mid") or song.get("albummid") or "")
        cover = f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{albummid}.jpg" if albummid else ""
        entries.append(
            PlaylistEntry(
                source="qq",
                source_id=songmid,
                title=str(song.get("name") or song.get("songname") or ""),
                artists=names,
                album=str(album.get("name") or ""),
                duration=float(song.get("interval") or 0),
                cover_url=cover,
                year=str(song.get("time_public") or "")[:4],
                extra={"album_mid": albummid},
            )
        )
    entries = [entry for entry in entries if entry.source_id and entry.title]
    return PlaylistInfo(
        "qq",
        playlist_id,
        str(cd.get("dissname") or f"QQ 音乐歌单 {playlist_id}"),
        str(cd.get("logo") or ""),
        entries,
    )


def fetch_playlist(http: HttpClient, source: str, raw: str, cookie: str = "") -> PlaylistInfo:
    playlist_id = parse_playlist_id(source, raw)
    if not playlist_id:
        raise ValueError("没有识别出歌单 ID，请粘贴歌单分享链接或数字 ID")
    if source == "kugou":
        info = _fetch_kugou(http, playlist_id, cookie)
    elif source == "netease":
        info = _fetch_netease(http, playlist_id, cookie)
    elif source == "qq":
        info = _fetch_qq(http, playlist_id, cookie)
    else:
        raise ValueError(f"不支持的音乐平台：{source}")
    if not info.entries:
        raise ValueError("歌单里没有读取到歌曲，可能歌单是私有的，需要填 Cookie")
    return info
