from __future__ import annotations

import base64
import json
import unittest

from musetag.sources.kugou import KugouSource


class KugouLyricTests(unittest.TestCase):
    def test_krc_translation_is_aligned(self):
        language = {
            "content": [
                {"language": 0, "lyricContent": [["你好"], ["世界"], ["再见"]]}
            ]
        }
        payload = base64.b64encode(
            json.dumps(language, ensure_ascii=False).encode("utf-8")
        ).decode("ascii")
        text = "\n".join(
            [
                "[ar:Artist]",
                f"[language:{payload}]",
                "[0,1000]<0,100,0>Hello <100,100,0>world",
                "[2000,1000]<0,100,0>Bye",
                "[4000,1000]<0,100,0>Now",
            ]
        )
        lyrics, translation = KugouSource._parse_krc(text)
        self.assertIn("[00:00.00]Hello world", lyrics)
        self.assertIn("[00:04.00]再见", translation)
        self.assertIn("[00:04.00]Now", lyrics)

    def test_source_priority_is_kugou_first(self):
        from musetag.service import _SOURCE_PRIORITY

        self.assertEqual(_SOURCE_PRIORITY["kugou"], 0)


if __name__ == "__main__":
    unittest.main()
