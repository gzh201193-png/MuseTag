"""在线接口检查（需要网络）：验证三个音源的搜索、封面、歌词与翻译。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, "vendor")
sys.path.insert(0, ".")

from musetag.config import Settings
from musetag.models import make_track
from musetag.parser import parse_filename, rank_candidates, search_queries
from musetag.service import MusicService

FILENAME = "Virtual Riot、The Chainsmokers、Phoebe Ryan - All We Know (remix：Virtual Riot).mp3"


def main() -> int:
    settings = Settings()
    service = MusicService(settings)
    parsed = parse_filename(FILENAME)
    query = search_queries(parsed)[0]
    print("解析：", parsed.artist_text, "|", parsed.title)
    print("查询：", query)

    failed = []
    for key in ("netease", "kugou", "qq", "kuwo", "itunes"):
        source = service.source(key)
        try:
            candidates = source.search(query, limit=10)
        except Exception as exc:
            print(f"[FAIL] {key} 搜索：{exc}")
            failed.append(key)
            continue
        ranked = rank_candidates(parsed, candidates, 292)
        best = ranked[0]
        print(f"[OK] {key} 搜索 {len(candidates)} 条，最高 {best.score * 100:.0f}%：{best.title} / {best.artist_text}")
        detail = source.fetch(best)
        print(
            f"     {detail.title} | {detail.artist_text} | {detail.album} | {detail.year} | "
            f"封面 {len(detail.cover)}B | 歌词 {len(detail.lyrics)} | 翻译 {len(detail.translation)}"
        )
        if not detail.cover:
            failed.append(f"{key}-cover")
        if key == "itunes":
            service.enrich_lyrics(detail, best)
            print(f"     iTunes 补全后歌词 {len(detail.lyrics)} / 翻译 {len(detail.translation)}")
        elif key in ("netease", "kugou", "qq") and not detail.lyrics:
            failed.append(f"{key}-lyrics")

    track = make_track("live", Path(FILENAME), parsed)
    track.duration = 292
    result = service.auto_match(track)
    print(
        f"[AUTO] {result.selected.source if result.selected else '无'} "
        f"{result.selected.score * 100 if result.selected else 0:.0f}% -> "
        f"翻译来源 {result.detail.translation_source if result.detail else '无'}"
    )
    if not result.detail or not result.detail.translation:
        failed.append("translation-fallback")

    if failed:
        print("失败项：", failed)
        return 1
    print("在线接口检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
