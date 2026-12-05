from __future__ import annotations

import io
import time
import unittest
from pathlib import Path

from PIL import Image

from musetag.config import Settings
from musetag.models import Candidate, ParsedName, SongDetail, make_track
from musetag.service import MatchResult, MusicService
from musetag.sources.base import SourceError


def _cover_bytes(color, size=240) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


class InstrumentalSourcePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.service = MusicService(Settings())
        self.cover_a = _cover_bytes((40, 120, 180), 240)
        self.cover_b = _cover_bytes((40, 120, 180), 500)
        self.cover_c = _cover_bytes((200, 50, 40), 240)

        class FakeSource:
            def __init__(self, detail):
                self.detail = detail

            def fetch(self, _candidate):
                return self.detail

        self.fake_source = FakeSource
        self.service.sources["netease"] = FakeSource(
            SongDetail(
                source="netease",
                source_id="n1",
                title="Ascension (Remix)",
                artists=["MitiS"],
                album="Ascension",
                duration=221,
                cover=self.cover_b,
                lyrics="[00:05.00]纯音乐，请欣赏",
            )
        )

    def _candidate(self, source="kugou", source_id="k1"):
        return Candidate(
            source=source,
            source_id=source_id,
            title="Ascension (Remix)",
            artists=["MitiS"],
            album="Ascension",
            duration=221,
            score=0.99,
        )

    def test_same_cover_prefers_instrumental_source(self):
        selected = self._candidate()
        detail = SongDetail(
            source="kugou",
            source_id="k1",
            title="Ascension (Remix)",
            artists=["MitiS"],
            album="Ascension",
            duration=221,
            cover=self.cover_a,
            lyrics="[00:01.00]not real lyrics",
        )
        alt = self._candidate("netease", "n1")
        picked, picked_detail = self.service._prefer_rich_detail(
            selected, detail, [selected, alt]
        )
        self.assertEqual(picked.source, "netease")
        self.assertTrue(picked_detail.instrumental)
        self.assertIn("纯音乐，请欣赏", picked_detail.lyrics)

    def test_different_cover_does_not_switch_to_instrumental(self):
        selected = self._candidate()
        detail = SongDetail(
            source="kugou",
            source_id="k1",
            title="Ascension (Remix)",
            artists=["MitiS"],
            album="Ascension",
            duration=221,
            cover=self.cover_a,
            lyrics="[00:01.00]not real lyrics",
        )
        # 换成完全不同的封面
        self.service.sources["netease"] = self.fake_source(
            SongDetail(
                source="netease",
                source_id="n1",
                title="Ascension (Remix)",
                artists=["MitiS"],
                album="Ascension",
                duration=221,
                cover=self.cover_c,
                lyrics="[00:05.00]纯音乐，请欣赏",
            )
        )
        alt = self._candidate("netease", "n1")
        picked, _ = self.service._prefer_rich_detail(selected, detail, [selected, alt])
        self.assertEqual(picked.source, "kugou")


class InstrumentalLyricsTests(unittest.TestCase):
    def test_sanitize_sets_placeholder_lyrics(self):
        service = MusicService(Settings())
        track = make_track(
            "t1",
            Path("tmp/A Little Story.mp3"),
            ParsedName("", "", "Valentin", ["Valentin"], "A Little Story", True),
        )
        detail = SongDetail(
            source="kugou",
            source_id="x",
            title="A Little Story",
            artists=["Valentin"],
            lyrics="[00:01.00]wrong lyrics",
            instrumental=True,
        )
        service.sanitize_detail(detail, track)
        self.assertTrue(detail.instrumental)
        self.assertIn("纯音乐，请欣赏", detail.lyrics)


class ConcurrencyTests(unittest.TestCase):
    def test_settings_clamp_concurrency(self):
        self.assertEqual(Settings(search_concurrency=99).normalized().search_concurrency, 32)
        self.assertEqual(Settings(search_concurrency=0).normalized().search_concurrency, 1)

    def test_old_config_enables_new_sources(self):
        migrated = Settings.from_dict({"enabled_sources": ["netease"], "search_concurrency": 2})
        self.assertIn("kuwo", migrated.enabled_sources)
        self.assertIn("itunes", migrated.enabled_sources)
        self.assertEqual(migrated.schema_version, 3)

    def test_canonical_album_prefers_original_over_compilations(self):
        service = MusicService(Settings())
        detail = SongDetail(
            source="kuwo",
            source_id="k1",
            title="Heat Waves",
            artists=["Glass Animals"],
            album="Hits en Inglés (Explicit)",
            duration=238,
        )
        selected = Candidate(
            "kuwo", "k1", "Heat Waves", ["Glass Animals"], "Hits en Inglés (Explicit)", 238, score=0.99
        )
        candidates = [
            Candidate("netease", "n1", "Heat Waves", ["Glass Animals"], "ADULTHOOD", 238, "http://x/1.jpg", "2020", score=0.99),
            Candidate("netease", "n2", "Heat Waves", ["Glass Animals"], "Dreamland", 238, "http://x/2.jpg", "2020", score=0.99),
            Candidate("kugou", "g1", "Heat Waves", ["Glass Animals"], "Dreamland (Explicit)", 238, "http://x/3.jpg", "2020", score=0.99),
            Candidate("kuwo", "k1", "Heat Waves", ["Glass Animals"], "Hits en Inglés (Explicit)", 238, "http://x/4.jpg", "2021", score=0.99),
        ]
        picked = service._pick_canonical_metadata(detail, selected, candidates)
        self.assertIsNotNone(picked)
        self.assertEqual(service._album_key(picked.album), service._album_key("Dreamland"))
        self.assertEqual(picked.source, "kugou")

    def test_concurrency_setting_is_clamped_to_32(self):
        from musetag.config import Settings

        self.assertEqual(Settings(search_concurrency=99).normalized().search_concurrency, 32)
        self.assertEqual(Settings(search_concurrency=1).normalized().search_concurrency, 1)

    def test_itunes_rate_limit_cooldown(self):
        service = MusicService(Settings())
        calls = []

        def fail(*_args, **_kwargs):
            calls.append(1)
            raise SourceError("iTunes 搜索失败：HTTP 429")

        service.sources["itunes"].search = fail  # type: ignore[method-assign]
        service.search("first", sources=["itunes"])
        service.search("second", sources=["itunes"])
        # 第一次会重试 2 次，随后进入冷却；第二次不应再请求
        self.assertEqual(len(calls), 2)

    def test_iter_auto_match_runs_tracks_in_parallel(self):
        service = MusicService(Settings())
        tracks = [
            make_track(
                f"t{index}",
                Path(f"tmp/fake{index}.mp3"),
                ParsedName("", "", "Artist", ["Artist"], f"Song {index}", True),
            )
            for index in range(4)
        ]

        def fake_auto_match(track, cancel_event=None):
            time.sleep(0.25)
            return MatchResult(track_id=track.id, not_found=True, error="fake")

        service.auto_match = fake_auto_match  # type: ignore[method-assign]
        started = time.perf_counter()
        results = list(service.iter_auto_match(tracks, max_workers=4))
        elapsed = time.perf_counter() - started
        self.assertEqual(len(results), 4)
        self.assertLess(elapsed, 0.8, f"4 首并发耗时 {elapsed:.2f}s，未体现并发")


class CoverFallbackTests(unittest.TestCase):
    def test_same_recording_handles_qq_joined_artists(self):
        service = MusicService(Settings())
        detail = SongDetail(
            source="qq", source_id="1", title="Ascension (飞升) (Remix)",
            artists=["D**e Arcade;MitiS"], duration=221.0,
        )
        cand = Candidate(
            "kugou", "2", "Ascension (Remix)", ["Dope Arcade", "MitiS"],
            "Ascension(MitiS Remix)", 221.0, "http://x/cover.jpg", score=0.9,
        )
        self.assertTrue(service._same_recording(detail, cand))

    def test_ensure_cover_borrows_from_other_source(self):
        class FakeSource:
            def __init__(self):
                self.candidate = Candidate(
                    "kugou", "k1", "Ascension (Remix)", ["Dope Arcade", "MitiS"],
                    "Ascension(MitiS Remix)", 221.0, "http://x/cover.jpg", score=0.9,
                )

            def search(self, query, limit=10):
                return [self.candidate]

            def fetch(self, candidate):
                return SongDetail(
                    source="kugou", source_id="k1", title=candidate.title,
                    artists=list(candidate.artists), album=candidate.album,
                    duration=221.0, cover=b"cover-bytes", cover_mime="image/jpeg",
                )

        service = MusicService(Settings())
        service.sources["kugou"] = FakeSource()
        detail = SongDetail(
            source="qq", source_id="1", title="Ascension (飞升) (Remix)",
            artists=["D**e Arcade;MitiS"], duration=221.0,
        )
        service._ensure_cover(detail, None, [])
        self.assertEqual(detail.cover, b"cover-bytes")
        self.assertEqual(detail.album, "Ascension(MitiS Remix)")
        self.assertEqual(detail.extra.get("metadata_source"), "kugou")


class SanitizeLyricsTests(unittest.TestCase):
    def setUp(self):
        self.service = MusicService(Settings())

    def test_invalid_lyrics_become_instrumental_placeholder(self):
        cases = {
            "placeholder": "[ti:x]\n[00:01.58]纯音乐，请欣赏\n",
            "credit": "[00:00.00]作词:DJ 文宝\n[00:21.81]作曲:DJ 文宝\n[00:43.62]编曲:DJ 文宝\n",
            "ai": "[by:AI歌词制作]\n[00:00.00]TME AI 生成\n[00:02.00]The yeah\n",
        }
        for name, text in cases.items():
            detail = SongDetail(
                source="kugou", source_id="1", title="Blank", artists=["Disfigure"],
                duration=208, lyrics=text,
            )
            self.service.sanitize_detail(detail)
            self.assertTrue(detail.instrumental, name)
            self.assertIn("纯音乐，请欣赏", detail.lyrics, name)

    def test_normal_lyrics_kept(self):
        text = "[00:01.00]Some days you're the only thing I know\n[00:06.00]有些日子\n"
        detail = SongDetail(
            source="kugou", source_id="1", title="Teeth", artists=["5 Seconds of Summer"],
            duration=200, lyrics=text,
        )
        self.service.sanitize_detail(detail)
        self.assertEqual(detail.lyrics, text)

    def test_default_threshold_is_30(self):
        self.assertAlmostEqual(Settings().threshold, 0.30)


if __name__ == "__main__":
    unittest.main()
