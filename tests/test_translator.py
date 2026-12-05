from __future__ import annotations

import unittest

from musetag.translator import MachineTranslator, detect_language


class TranslatorTests(unittest.TestCase):
    def test_detect_small_languages(self):
        self.assertEqual(detect_language("Привет мир, как дела"), "ru")
        self.assertEqual(detect_language("こんにちは世界、元気ですか"), "ja")
        self.assertEqual(detect_language("안녕하세요 세계"), "ko")
        self.assertEqual(detect_language("这是中文歌词"), "zh")
        self.assertEqual(detect_language("This is an English lyric"), "en")

    def test_chunking_keeps_lines(self):
        text = "\n".join(f"line {index}" for index in range(80))
        chunks = MachineTranslator._split_chunks(text, 60)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("\n".join(chunks), text)
        self.assertTrue(all(len(chunk) <= 60 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
