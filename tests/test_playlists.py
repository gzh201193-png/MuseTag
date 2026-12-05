from __future__ import annotations

import unittest
from pathlib import Path

from musetag.config import Settings
from musetag.models import ParsedName, make_track
from musetag.playlists import (
    PlaylistEntry,
    PlaylistInfo,
    _fetch_kugou_global,
    _resolve_kugou_gcid,
    entry_to_candidate,
    parse_playlist_id,
)
from musetag.service import MusicService


class PlaylistIdTests(unittest.TestCase):
    def test_kugou(self):
        self.assertEqual(parse_playlist_id("kugou", "https://www.kugou.com/yy/special/single/125032.html"), "125032")
        self.assertEqual(parse_playlist_id("kugou", "125032"), "125032")

    def test_kugou_concept_link(self):
        url = "https://m.kugou.com/songlist/gcid_3z18r5q99z9z0b3/?src_cid=3z18r5q99z9z0b3&uid=1"
        self.assertEqual(parse_playlist_id("kugou", url), "gcid_3z18r5q99z9z0b3")
        self.assertEqual(
            parse_playlist_id("kugou", "https://m.kugou.com/songlist/?global_collection_id=gcid_abc123"),
            "gcid_abc123",
        )

    def test_netease(self):
        self.assertEqual(parse_playlist_id("netease", "https://music.163.com/#/playlist?id=3778678"), "3778678")
        self.assertEqual(parse_playlist_id("netease", "3778678"), "3778678")

    def test_qq(self):
        self.assertEqual(parse_playlist_id("qq", "https://y.qq.com/n/ryqq/playlist/8891058126"), "8891058126")
        self.assertEqual(parse_playlist_id("qq", "8891058126"), "8891058126")


class KugouConceptResolveTests(unittest.TestCase):
    def test_resolve_specialid_from_page(self):
        class FakeHttp:
            def get_text(self, url, **kwargs):
                return (
                    "<script>window.$output = "
                    + '{"encode_gic":"gcid_x","info":{"listinfo":{"specialid":8397350,'
                    ' "name":"新声代","pic":"http://x/{size}/cover.jpg","count":25}}}'
                    + ";</script>"
                )

        resolved = _resolve_kugou_gcid(FakeHttp(), "gcid_x", "")
        self.assertEqual(resolved["specialid"], "8397350")
        self.assertEqual(resolved["name"], "新声代")
        self.assertIn("300", resolved["cover"])


class KugouGlobalPlaylistTests(unittest.TestCase):
    def test_global_playlist_mapping(self):
        class FakeHttp:
            def get_json(self, url, **kwargs):
                return {
                    "error_code": 0,
                    "data": {
                        "count": 1,
                        "list_info": {"name": "郭大帅喜欢的音乐", "pic": "http://x/{size}.jpg", "count": 1},
                        "songs": [
                            {
                                "name": "Feint - We Won't Be Alone",
                                "hash": "ABCDEF",
                                "timelen": 235000,
                                "album_id": "123",
                                "albuminfo": {"name": "Single"},
                                "cover": "http://x/{size}.jpg",
                            }
                        ],
                    },
                }

        info = _fetch_kugou_global(FakeHttp(), "collection_3_1_2_0", "")
        self.assertEqual(info.name, "郭大帅喜欢的音乐")
        self.assertEqual(len(info.entries), 1)
        entry = info.entries[0]
        self.assertEqual(entry.title, "We Won't Be Alone")
        self.assertEqual(entry.artists, ["Feint"])
        self.assertEqual(entry.album, "Single")
        self.assertAlmostEqual(entry.duration, 235.0)
        self.assertIn("300", info.cover_url)


class PlaylistMatchTests(unittest.TestCase):
    def test_entry_to_candidate(self):
        entry = PlaylistEntry(
            "netease", "123", "冬天又来临", ["罗言"], "冬天又来临", 169.0, "http://x.jpg"
        )
        candidate = entry_to_candidate(entry)
        self.assertEqual(candidate.source_id, "123")
        self.assertEqual(candidate.title, "冬天又来临")
        self.assertEqual(candidate.artists, ["罗言"])
        self.assertEqual(candidate.score, 1.0)

    def test_match_playlist(self):
        service = MusicService(Settings())
        track = make_track(
            "t1",
            Path("tmp/符白牙 - 云女孩_MQ.mp3"),
            ParsedName("", "", "符白牙", ["符白牙"], "云女孩", True),
        )
        track.duration = 180
        entries = [
            PlaylistEntry("kugou", "a", "云女孩", ["符白牙"], duration=180),
            PlaylistEntry("kugou", "b", "另一个世界", ["别人"], duration=200),
        ]
        playlist = PlaylistInfo("kugou", "1", "测试歌单", "", entries)
        pairs = service.match_playlist([track], playlist)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][1].source_id, "a")
        self.assertGreaterEqual(pairs[0][2], 0.78)

    def test_match_playlist_reports_progress(self):
        service = MusicService(Settings())
        track = make_track(
            "t1",
            Path("tmp/符白牙 - 云女孩_MQ.mp3"),
            ParsedName("", "", "符白牙", ["符白牙"], "云女孩", True),
        )
        track.duration = 180
        playlist = PlaylistInfo(
            "kugou", "1", "测试", "", [PlaylistEntry("kugou", "a", "云女孩", ["符白牙"], duration=180)]
        )
        calls = []
        service.match_playlist([track], playlist, progress=lambda done, total: calls.append((done, total)))
        self.assertEqual(calls[-1], (1, 1))

    def test_match_playlist_does_not_reuse_entry(self):
        service = MusicService(Settings())
        tracks = [
            make_track("t1", Path("tmp/甲 - 同一首.mp3"), ParsedName("", "", "甲", ["甲"], "同一首", True)),
            make_track("t2", Path("tmp/乙 - 同一首.mp3"), ParsedName("", "", "乙", ["乙"], "同一首", True)),
        ]
        for track in tracks:
            track.duration = 200
        playlist = PlaylistInfo(
            "kugou", "1", "测试", "", [PlaylistEntry("kugou", "a", "同一首", ["甲"], duration=200)]
        )
        pairs = service.match_playlist(tracks, playlist)
        self.assertEqual(len(pairs), 1)


if __name__ == "__main__":
    unittest.main()
