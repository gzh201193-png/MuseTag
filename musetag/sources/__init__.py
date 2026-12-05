"""音乐源注册表。"""

from __future__ import annotations

from ..http import HttpClient
from .base import MusicSource, SourceError
from .itunes import iTunesSource
from .kugou import KugouSource
from .kuwo import KuwoSource
from .netease import NetEaseSource
from .qq import QQSource

SOURCE_CLASSES = {
    NetEaseSource.key: NetEaseSource,
    KugouSource.key: KugouSource,
    QQSource.key: QQSource,
    KuwoSource.key: KuwoSource,
    iTunesSource.key: iTunesSource,
}

SOURCE_ORDER = ["netease", "kugou", "qq", "kuwo", "itunes"]
SOURCE_LABELS = {
    "netease": NetEaseSource.label,
    "kugou": KugouSource.label,
    "qq": QQSource.label,
    "kuwo": KuwoSource.label,
    "itunes": iTunesSource.label,
}
SOURCE_SHORT = {
    "netease": NetEaseSource.short,
    "kugou": KugouSource.short,
    "qq": QQSource.short,
    "kuwo": KuwoSource.short,
    "itunes": iTunesSource.short,
}
SOURCE_COLORS = {
    "netease": NetEaseSource.color,
    "kugou": KugouSource.color,
    "qq": QQSource.color,
    "kuwo": KuwoSource.color,
    "itunes": iTunesSource.color,
}


def create_sources(http: HttpClient) -> dict[str, MusicSource]:
    return {key: cls(http) for key, cls in SOURCE_CLASSES.items()}


__all__ = [
    "MusicSource",
    "SourceError",
    "SOURCE_CLASSES",
    "SOURCE_ORDER",
    "SOURCE_LABELS",
    "SOURCE_SHORT",
    "SOURCE_COLORS",
    "create_sources",
    "NetEaseSource",
    "KugouSource",
    "QQSource",
    "KuwoSource",
    "iTunesSource",
]
