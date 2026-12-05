from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from musetag.config import Settings, load_settings, save_settings


class ConfigPersistenceTests(unittest.TestCase):
    def test_settings_roundtrip(self):
        temp = tempfile.mkdtemp(prefix="musetag-config-")
        env = {
            "APPDATA": temp,
            "USERPROFILE": temp,
            "HOME": temp,
        }
        with patch.dict(os.environ, env):
            settings = Settings(
                search_concurrency=17,
                threshold=0.81,
                enabled_sources=["kugou", "netease"],
                machine_translation=False,
                skip_instrumental_lyrics=False,
                tutorial_seen=True,
            )
            self.assertTrue(save_settings(settings))
            loaded = load_settings()
            self.assertEqual(loaded.search_concurrency, 17)
            self.assertAlmostEqual(loaded.threshold, 0.81)
            self.assertEqual(loaded.enabled_sources, ["kugou", "netease"])
            self.assertFalse(loaded.machine_translation)
            self.assertFalse(loaded.skip_instrumental_lyrics)
            self.assertTrue(loaded.tutorial_seen)


if __name__ == "__main__":
    unittest.main()
