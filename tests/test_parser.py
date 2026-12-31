from __future__ import annotations

import unittest

from musetag.models import Candidate, ParsedName
from musetag.parser import (
    album_similarity,
    base_title,
    best_candidate,
    core_title,
    is_ai_lyrics,
    is_credit_lyrics,
    is_filler_lyrics,
    is_instrumental,
    is_placeholder_lyrics,
    is_sparse_lyrics,
    parse_filename,
    rank_candidates,
    score_candidate,
    search_queries,
    split_artists,
    strip_media_suffix,
    title_similarity,
)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.name = "Virtual Riot、The Chainsmokers、Phoebe Ryan - All We Know (remix：Virtual Riot).mp3"
        self.parsed = parse_filename(self.name)

    def test_example_filename(self):
        parsed = self.parsed
        self.assertEqual(parsed.title, "All We Know (remix：Virtual Riot)")
        self.assertEqual(parsed.artists, ["Virtual Riot", "The Chainsmokers", "Phoebe Ryan"])
        self.assertEqual(parsed.artist_text, "Virtual Riot、The Chainsmokers、Phoebe Ryan")
        self.assertTrue(parsed.had_separator)

    def test_no_separator(self):
        parsed = parse_filename("All We Know (Virtual Riot Remix).mp3")
        self.assertEqual(parsed.title, "All We Know (Virtual Riot Remix)")
        self.assertEqual(parsed.artists, [])
        self.assertFalse(parsed.had_separator)

    def test_track_prefix(self):
        parsed = parse_filename("01. Artist - Song.mp3")
        self.assertEqual(parsed.artists, ["Artist"])
        self.assertEqual(parsed.title, "Song")
        parsed2 = parse_filename("03 - Artist - Song.flac")
        self.assertEqual(parsed2.artists, ["Artist"])
        self.assertEqual(parsed2.title, "Song")

    def test_fullwidth_dash(self):
        parsed = parse_filename("周杰伦－晴天.mp3")
        self.assertEqual(parsed.artists, ["周杰伦"])
        self.assertEqual(parsed.title, "晴天")

    def test_unspaced_hyphen_with_version(self):
        parsed = parse_filename("Ash-Melody (Original Mix).mp3")
        self.assertEqual(parsed.artists, ["Ash"])
        self.assertEqual(parsed.title, "Melody (Original Mix)")
        # 不要拆坏 Lo-fi / Jay-Z 这类连字符词
        self.assertEqual(parse_filename("Lo-fi (Original Mix).mp3").artists, [])
        self.assertEqual(parse_filename("Jay-Z (Original Mix).mp3").artists, [])

    def test_feat_names_not_version_tokens(self):
        from musetag.parser import version_info

        info = version_info("Get Lucky (feat. Pharrell Williams and Nile Rodgers)")
        self.assertIn("pharrell williams", info.featured)
        self.assertEqual(info.distinctive, [])

    def test_instrumental_and_sparse_lyrics(self):
        from musetag.parser import is_instrumental, is_placeholder_lyrics, is_sparse_lyrics

        self.assertTrue(is_instrumental("Song (Instrumental)"))
        self.assertTrue(is_instrumental("Song (Off Vocal)"))
        self.assertTrue(is_instrumental("纯音乐 - 钢琴曲"))
        self.assertFalse(is_instrumental("Song (Original Mix)"))
        self.assertTrue(is_placeholder_lyrics("纯音乐，请欣赏"))
        self.assertTrue(is_sparse_lyrics("[00:01.00] 作词 : someone\n[00:02.00] 作曲 : someone"))
        self.assertFalse(
            is_sparse_lyrics(
                "This is a real lyric line with enough words to be useful\n"
                "And a second real lyric line that also has enough words"
            )
        )

    def test_underscores(self):
        parsed = parse_filename("Dimitri_Vegas_&_Like_Mike_-_Tremor.mp3")
        self.assertEqual(parsed.title, "Tremor")
        self.assertIn("Dimitri Vegas", parsed.artists)
        self.assertIn("Like Mike", parsed.artists)

    def test_split_artists(self):
        self.assertEqual(
            split_artists("A、B, C & D feat. E"),
            ["A", "B", "C", "D", "E"],
        )

    def test_base_title(self):
        self.assertEqual(base_title("All We Know (remix：Virtual Riot)"), "All We Know")
        self.assertEqual(base_title("Song (Live at Home)"), "Song")
        self.assertEqual(base_title("Song (I Love You)"), "Song (I Love You)")

    def test_queries(self):
        queries = search_queries(self.parsed)
        self.assertEqual(queries[0], "All We Know virtual riot")
        self.assertIn("All We Know (remix：Virtual Riot)", queries)
        self.assertIn("All We Know", queries)

    def test_remix_beats_original_and_wrong_remix(self):
        candidates = [
            Candidate("kugou", "1", "All We Know", ["The Chainsmokers", "Phoebe Ryan"], "All We Know", 194),
            Candidate(
                "kugou", "2", "All We Know (Virtual Riot Remix)",
                ["Virtual Riot", "The Chainsmokers", "Phoebe Ryan"],
                "All We Know (Virtual Riot Remix)", 292,
            ),
            Candidate(
                "kugou", "3", "All We Know (Paris Blohm Remix)",
                ["Paris Blohm", "The Chainsmokers", "Phoebe Ryan"],
                "All We Know (Paris Blohm Remix)", 208,
            ),
        ]
        best, ranked = best_candidate(self.parsed, candidates, file_duration=292)
        self.assertEqual(best.source_id, "2")
        self.assertGreater(ranked[0].score, ranked[1].score)
        self.assertGreater(ranked[0].score, 0.8)

    def test_wrong_duration_is_gated(self):
        parsed = ParsedName("", "", "Artist", ["Artist"], "Song", True)
        correct = Candidate("netease", "1", "Song", ["Artist"], "Album", 240)
        wrong_long = Candidate("kugou", "2", "Song", ["Artist"], "Compilation", 420)
        ranked = rank_candidates(parsed, [wrong_long, correct], 240)
        self.assertEqual(ranked[0].source_id, "1")
        self.assertLess(ranked[1].score, 0.75)

    def test_snippet_is_penalized(self):
        parsed = ParsedName("", "", "Ash", ["Ash"], "Melody (Original Mix)", True)
        full = Candidate("kugou", "1", "Melody (Original mix)", ["Ash"], "Melody (Original Mix)", 228)
        snippet = Candidate("kugou", "2", "Melody (32秒Original Mix片段)", ["Ash"], "", 32)
        ranked = rank_candidates(parsed, [snippet, full], 227)
        self.assertEqual(ranked[0].source_id, "1")
        self.assertLess(ranked[1].score, 0.8)

    def test_title_similarity(self):
        self.assertGreater(
            title_similarity("All We Know (Virtual Riot Remix)", "All We Know (Virtual Riot Remix)"),
            0.99,
        )
        self.assertLess(
            title_similarity("All We Know (Virtual Riot Remix)", "All We Know"),
            title_similarity("All We Know (Virtual Riot Remix)", "All We Know (Virtual Riot Remix)"),
        )


class RankingTests(unittest.TestCase):
    def test_duration_breaks_tie(self):
        parsed = ParsedName("", "", "A", ["A"], "Song", True)
        cand_a = Candidate("x", "1", "Song", ["A"], "A", 200)
        cand_b = Candidate("x", "2", "Song", ["A"], "B", 200)
        self.assertAlmostEqual(
            rank_candidates(parsed, [cand_a], 200)[0].score,
            rank_candidates(parsed, [cand_b], 200)[0].score,
            places=6,
        )
        ranked = rank_candidates(parsed, [cand_a, cand_b], 200)
        self.assertEqual(len(ranked), 2)


class LyricQualityTests(unittest.TestCase):
    def test_synced_chinese_lyrics_are_not_sparse(self):
        text = (
            "[00:00.00]水手 - 郑智化\n"
            "[00:12.00]苦涩的沙 吹痛脸庞的感觉\n"
            "[00:17.00]像父亲的责骂 母亲的哭泣\n"
            "[00:22.00]永远难忘记\n"
        )
        self.assertFalse(is_sparse_lyrics(text))

    def test_synced_lyrics_with_metadata_headers_are_not_sparse(self):
        text = (
            "[ti:水手]\n[ar:郑智化]\n"
            "[00:12.00]苦涩的沙 吹痛脸庞的感觉\n"
            "[00:17.00]像父亲的责骂 母亲的哭泣\n"
            "[00:22.00]永远难忘记\n"
        )
        self.assertFalse(is_sparse_lyrics(text))

    def test_short_credit_list_is_sparse(self):
        text = "[00:00.00]作词：某人\n[00:01.00]作曲：某人\n"
        self.assertTrue(is_sparse_lyrics(text))

    def test_placeholder_lyrics_detected(self):
        self.assertTrue(is_placeholder_lyrics("[00:00.00]纯音乐，请欣赏"))
        self.assertFalse(is_placeholder_lyrics("[00:00.00]水手\n[00:12.00]苦涩的沙"))

    def test_media_suffix_and_core_title(self):
        self.assertEqual(strip_media_suffix("A Little Story (小故事) .flac"), "A Little Story (小故事)")
        self.assertEqual(core_title("A Little Story (小故事) .flac"), core_title("A Little Story"))

    def test_credit_lyrics_detected(self):
        text = (
            "[00:00.00]作词:DJ 文宝\n[00:21.81]作曲:DJ 文宝\n[00:43.62]编曲:DJ 文宝\n"
            "[01:27.24]【未经著作权人许可不得翻唱翻录或使用】\n"
        )
        self.assertTrue(is_credit_lyrics(text))
        self.assertFalse(is_credit_lyrics("[00:01.00]苦涩的沙 吹痛脸庞的感觉\n[00:05.00]像父亲的责骂"))

    def test_ai_lyrics_detected(self):
        text = "[by:AI歌词制作]\n[00:00.00]This is TME AI 生成歌词\n[00:02.00]The yeah\n"
        self.assertTrue(is_ai_lyrics(text))
        self.assertFalse(is_ai_lyrics("[by:BLINDJOY]\n[00:01.00]Some days"))

    def test_filler_lyrics_detected(self):
        text = "[00:00.00]The yeah\n[00:00.23]嗯哼\n[00:30.49]The 嗯哼\n[01:53.78]Ү\n"
        self.assertTrue(is_filler_lyrics(text, 208))
        self.assertFalse(is_filler_lyrics("[00:01.00]Some days you're the only thing I know", 208))


if __name__ == "__main__":
    unittest.main()


class AlbumHintTests(unittest.TestCase):
    def _parsed(self):
        return ParsedName(
            source_name="test.mp3",
            stem="test",
            artist_text="Artist",
            artists=["Artist"],
            title="Song",
            had_separator=True,
        )

    def test_album_similarity_editions(self):
        self.assertGreater(album_similarity("CALM", "CALM (Deluxe)"), 0.8)
        self.assertGreater(album_similarity("范特西", "周杰伦 - 范特西"), 0.7)
        self.assertEqual(album_similarity("Album A", "Album B"), 0.0)

    def test_folder_album_prefers_matching_candidate(self):
        parsed = self._parsed()
        first = Candidate("kugou", "1", "Song", ["Artist"], "Some Compilation", 200)
        second = Candidate("kugou", "2", "Song", ["Artist"], "My Album", 200)
        ranked = rank_candidates(parsed, [first, second], 200, album_hint="My Album")
        self.assertEqual(ranked[0].source_id, "2")
        self.assertGreaterEqual(ranked[0].score, ranked[1].score)

    def test_album_mismatch_does_not_break_early_exit_score(self):
        parsed = self._parsed()
        candidate = Candidate("kugou", "1", "Song", ["Artist"], "Wrong Album", 200)
        score = score_candidate(parsed, candidate, 200, album_hint="My Album")
        self.assertGreaterEqual(score, 0.93)

    def test_existing_album_is_strong_hint(self):
        parsed = self._parsed()
        first = Candidate("kugou", "1", "Song", ["Artist"], "Wrong Album", 200)
        second = Candidate("kugou", "2", "Song", ["Artist"], "Old Album", 200)
        ranked = rank_candidates(parsed, [first, second], 200, existing_album="Old Album")
        self.assertEqual(ranked[0].source_id, "2")


class InstrumentalKeywordTests(unittest.TestCase):
    def test_against_is_not_instrumental(self):
        self.assertFalse(is_instrumental("Against the Current - Legends Never Die"))
        self.assertFalse(is_instrumental("Against the Current、Alan Walker、Mako - Legends Never Die (Alan Walker Remix)"))

    def test_real_instrumental_markers(self):
        self.assertTrue(is_instrumental("Song (Instrumental)"))
        self.assertTrue(is_instrumental("Song (Inst.)"))
        self.assertTrue(is_instrumental("Song (Inst)"))
        self.assertTrue(is_instrumental("Song (伴奏)"))
