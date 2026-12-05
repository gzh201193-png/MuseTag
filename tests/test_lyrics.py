from __future__ import annotations

import unittest

from musetag.lyrics import build_doc, build_lrc, parse_lrc


class LyricTests(unittest.TestCase):
    ORIGINAL = """[ti:All We Know]
[ar:A/B]
[00:01.63]Fighting flames of fire
[00:04.71]Hang on the burning wires
[00:07.27]We don't care anymore
"""
    TRANSLATION = """[by:someone]
[00:01.63]宛若在烈焰中苦苦挣扎
[00:04.71]倔强将火中之栗在手中紧握
[00:07.27]不在意伤痕痛苦的你我
"""

    def test_parse_metadata(self):
        doc = parse_lrc(self.ORIGINAL)
        self.assertTrue(doc.synced)
        self.assertEqual(doc.meta["ti"], "All We Know")
        self.assertEqual(len(doc.lines), 3)
        self.assertAlmostEqual(doc.lines[0].time, 1.63)

    def test_merge_same_timestamps(self):
        doc = build_doc(self.ORIGINAL, self.TRANSLATION)
        self.assertTrue(doc.has_translation)
        self.assertEqual(doc.lines[0].translation, "宛若在烈焰中苦苦挣扎")
        self.assertEqual(doc.lines[2].translation, "不在意伤痕痛苦的你我")

    def test_merge_shifted_timestamps(self):
        translation = """[00:02.05]宛若在烈焰中苦苦挣扎
[00:05.10]倔强将火中之栗在手中紧握
[00:07.60]不在意伤痕痛苦的你我
"""
        doc = build_doc(self.ORIGINAL, translation)
        self.assertTrue(doc.has_translation)
        self.assertEqual(doc.lines[0].translation, "宛若在烈焰中苦苦挣扎")

    def test_unsynced_translation(self):
        doc = build_doc(self.ORIGINAL, "第一句\n第二句\n第三句\n")
        self.assertTrue(doc.has_translation)
        self.assertEqual(doc.plain_translation, "第一句\n第二句\n第三句")

    def test_kugou_metadata_filtered(self):
        raw = "[id:$00000000]\n[ar:A]\n[hash:abc]\n[total:123]\n[00:01.00]Hello\n"
        doc = parse_lrc(raw)
        self.assertEqual(len(doc.lines), 1)
        self.assertEqual(doc.lines[0].text, "Hello")

    def test_build_bilingual_lrc(self):
        doc = build_doc(self.ORIGINAL, self.TRANSLATION)
        text = build_lrc(doc, title="All We Know", artist="A/B", album="Album")
        self.assertIn("[ti:All We Know]", text)
        self.assertIn("[00:01.63]Fighting flames of fire", text)
        self.assertIn("[00:01.63]宛若在烈焰中苦苦挣扎", text)
        self.assertIn("[by:MuseTag]", text)

    def test_translation_coverage(self):
        doc = build_doc(self.ORIGINAL, self.TRANSLATION)
        self.assertGreater(doc.translation_coverage, 0.99)
        partial = build_doc(self.ORIGINAL, "[00:01.63]只有第一句翻译\n")
        self.assertGreater(partial.translation_coverage, 0.0)
        self.assertLess(partial.translation_coverage, 0.5)

    def test_plain_text(self):
        doc = build_doc(self.ORIGINAL, self.TRANSLATION)
        self.assertIn("Fighting flames of fire", doc.bilingual_text())
        self.assertIn("宛若在烈焰中苦苦挣扎", doc.bilingual_text())
        self.assertEqual(len(doc.plain_lyrics.splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
