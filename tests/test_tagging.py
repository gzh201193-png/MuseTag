from __future__ import annotations

import io
import shutil
import struct
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path

import mutagen
from PIL import Image
from mutagen.flac import FLAC
from mutagen.id3 import APIC, USLT
from mutagen.mp3 import MP3

from musetag.config import Settings
from musetag.lyrics import build_doc
from musetag.models import Meta
from musetag.tagging import is_network_path, read_existing, write_tags


def make_cover() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (640, 640), (80, 60, 150)).save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def make_mp3(path: Path) -> None:
    frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + b"\x00" * 413
    path.write_bytes(frame * 200)


def make_flac(path: Path) -> None:
    packed = (44100 << 44) | ((2 - 1) << 41) | ((16 - 1) << 36) | 0
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00\x00\x00\x00\x00\x00"
        + struct.pack(">Q", packed)
        + b"\x00" * 16
    )
    path.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + streaminfo)


class TaggingTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path("tmp") / f"unit_{uuid.uuid4().hex[:8]}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cover = make_cover()
        self.meta = Meta(
            title="All We Know (remix：Virtual Riot)",
            artists=["Virtual Riot", "The Chainsmokers", "Phoebe Ryan"],
            album="All We Know (Virtual Riot Remix)",
            year="2016",
            track="1",
            genre="EDM",
            cover=self.cover,
            cover_mime="image/jpeg",
            lyrics="[00:01.00]Fighting flames of fire\n",
            translation="[00:01.00]宛若在烈焰中苦苦挣扎\n",
            source="kugou",
            source_id="abc",
            source_label="酷狗音乐",
        )
        self.settings = Settings(safe_write=True)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_instrumental_lyrics_placeholder(self):
        path = self.dir / "instrumental.mp3"
        make_mp3(path)
        meta = Meta(
            title="A Little Story",
            artists=["Valentin"],
            instrumental=True,
            lyrics="[00:01.00]wrong lyrics",
        )
        result = write_tags(path, meta, self.settings)
        self.assertTrue(result.ok, result.message)
        lyrics = MP3(str(path)).tags.getall("USLT")[0].text
        self.assertIn("纯音乐，请欣赏", lyrics)

    def test_mp3_roundtrip(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        result = write_tags(path, self.meta, self.settings)
        self.assertTrue(result.ok, result.message)
        audio = MP3(path)
        self.assertEqual(str(audio.tags["TIT2"]), self.meta.title)
        self.assertEqual(str(audio.tags["TPE1"]), "Virtual Riot、The Chainsmokers、Phoebe Ryan")
        self.assertEqual(str(audio.tags["TALB"]), self.meta.album)
        apics = audio.tags.getall("APIC")
        self.assertEqual(len(apics), 1)
        self.assertEqual(apics[0].mime, "image/jpeg")
        uslts = audio.tags.getall("USLT")
        # 只写一份双语 LRC 的 USLT，避免播放器只挑到中文那一份
        self.assertEqual(len(uslts), 1)
        self.assertEqual(uslts[0].lang, "eng")
        lyric = uslts[0].text
        self.assertIn("[00:01.00]Fighting flames of fire", lyric)
        self.assertIn("[00:01.00]宛若在烈焰中苦苦挣扎", lyric)
        self.assertIn("\r\n", lyric)
        # 默认只写音频标签，不生成单独的 .lrc / 封面文件
        self.assertFalse(path.with_suffix(".lrc").exists())
        self.assertFalse(path.with_suffix(".cover.jpg").exists())
        self.assertEqual(list(self.dir.glob("*.musetag*")), [])

    def test_mp3_writes_id3v23_with_embedded_lyrics(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        result = write_tags(path, self.meta, self.settings)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.warnings, [])
        audio = MP3(path)
        # ID3v2.3 兼容性比 v2.4 好，年份用 v2.3 的 TYER（mutagen 读回来会显示成 TDRC）
        self.assertEqual(audio.tags.version[:2], (2, 3))
        raw = path.read_bytes()
        self.assertIn(b"TYER", raw)
        self.assertNotIn(b"TDRC", raw)
        self.assertEqual(str(audio.tags.get("TDRC")), self.meta.year)
        uslts = audio.tags.getall("USLT")
        self.assertEqual(len(uslts), 1)
        self.assertIn("[00:01.00]", uslts[0].text)
        self.assertEqual(len(audio.tags.getall("APIC")), 1)

    def test_sidecars_are_optional(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        result = write_tags(path, self.meta, self.settings)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(path.with_suffix(".lrc").exists())

        sidecar_settings = Settings(safe_write=True, write_lrc=True, write_cover_file=True)
        result = write_tags(path, self.meta, sidecar_settings)
        self.assertTrue(result.ok, result.message)
        lrc = path.with_suffix(".lrc")
        self.assertTrue(lrc.exists())
        self.assertTrue(path.with_suffix(".cover.jpg").exists())
        raw = lrc.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\r\r\n", raw)
        self.assertIn("[00:01.00]", raw.decode("utf-8-sig"))

    def test_flac_roundtrip(self):
        path = self.dir / "song.flac"
        make_flac(path)
        result = write_tags(path, self.meta, self.settings)
        self.assertTrue(result.ok, result.message)
        audio = FLAC(path)
        self.assertEqual(audio["title"], [self.meta.title])
        self.assertEqual(audio["artist"], ["Virtual Riot", "The Chainsmokers", "Phoebe Ryan"])
        self.assertEqual(len(audio.pictures), 1)
        self.assertEqual(audio.pictures[0].mime, "image/jpeg")
        self.assertIn("LYRICS", audio)
        self.assertIn("LYRICS_TRANSLATION", audio)
        self.assertIn("[00:01.00]Fighting flames of fire", audio["LYRICS"][0])
        self.assertIn("[00:01.00]宛若在烈焰中苦苦挣扎", audio["LYRICS"][0])
        self.assertIn("[00:01.00]宛若在烈焰中苦苦挣扎", audio["LYRICS_TRANSLATION"][0])

    def test_lyric_headers_without_time_are_dropped(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        meta = self.meta.copy()
        meta.lyrics = (
            "Teeth - 5 Seconds Of Summer\n"
            "作词 : Someone\n"
            "[00:06.80]Some days\n"
            "[00:10.30]Only thing\n"
        )
        meta.translation = ""
        self.assertTrue(write_tags(path, meta, self.settings).ok)
        text = MP3(path).tags.getall("USLT")[0].text
        self.assertNotIn("作词", text)
        self.assertNotIn("Teeth - 5 Seconds", text)
        self.assertIn("[00:06.80]Some days", text)

    def test_chinese_lyrics_use_chi_language(self):
        path = self.dir / "cn.mp3"
        make_mp3(path)
        meta = self.meta.copy()
        meta.lyrics = "[00:01.00]苦涩的沙 吹痛脸庞的感觉\n[00:05.00]像父亲的责骂 母亲的哭泣\n"
        meta.translation = ""
        self.assertTrue(write_tags(path, meta, self.settings).ok)
        uslt = MP3(path).tags.getall("USLT")[0]
        self.assertEqual(uslt.lang, "chi")
        self.assertIn("[00:01.00]苦涩的沙", uslt.text)

    def test_unsynced_lyrics_still_written(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        meta = self.meta.copy()
        meta.lyrics = "line one\nline two\n"
        meta.translation = ""
        self.assertTrue(write_tags(path, meta, self.settings).ok)
        text = MP3(path).tags.getall("USLT")[0].text
        self.assertIn("line one", text)
        self.assertIn("line two", text)
        self.assertNotIn("[00:", text)

    def test_text_fields_can_be_preserved(self):
        path = self.dir / "keep.mp3"
        make_mp3(path)
        first = self.meta.copy()
        first.title = "Old Title"
        first.artists = ["Old Artist"]
        first.album = "Old Album"
        first.year = "1999"
        self.assertTrue(write_tags(path, first, self.settings).ok)

        second = self.meta.copy()
        second.title = "New Title"
        second.artists = ["New Artist"]
        second.album = "New Album"
        second.year = "2026"
        second.lyrics = "[00:02.00]new lyric\n"
        second.translation = ""
        keep = Settings(safe_write=True, write_title=False, write_artist=False, write_album=False, write_extra=False)
        result = write_tags(path, second, keep)
        self.assertTrue(result.ok, result.message)

        audio = MP3(path)
        self.assertEqual(str(audio.tags["TIT2"]), "Old Title")
        self.assertEqual(str(audio.tags["TPE1"]), "Old Artist")
        self.assertEqual(str(audio.tags["TALB"]), "Old Album")
        self.assertEqual(str(audio.tags.get("TDRC")), "1999")
        # 歌词仍然更新
        self.assertIn("new lyric", audio.tags.getall("USLT")[0].text)

    def test_cover_preserved_when_disabled(self):

        path = self.dir / "song.mp3"
        make_mp3(path)
        self.assertTrue(write_tags(path, self.meta, self.settings).ok)
        second = self.meta.copy()
        second.title = "New Title"
        settings = Settings(safe_write=True, write_cover=False)
        self.assertTrue(write_tags(path, second, settings).ok)
        audio = MP3(path)
        self.assertEqual(str(audio.tags["TIT2"]), "New Title")
        self.assertEqual(len(audio.tags.getall("APIC")), 1)

    def test_empty_title_rejected(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        meta = self.meta.copy()
        meta.title = " "
        result = write_tags(path, meta, self.settings)
        self.assertFalse(result.ok)

    def test_unsupported_extension(self):
        path = self.dir / "song.xyz"
        path.write_bytes(b"x")
        result = write_tags(path, self.meta, self.settings)
        self.assertFalse(result.ok)

    def test_read_existing(self):
        path = self.dir / "song.mp3"
        make_mp3(path)
        self.assertTrue(write_tags(path, self.meta, self.settings).ok)
        info = read_existing(path)
        self.assertEqual(info.title, self.meta.title)
        self.assertIn("Virtual Riot", info.artist)
        self.assertEqual(info.album, self.meta.album)



    def test_network_path_uses_direct_write(self):
        path = self.dir / "smb.mp3"
        make_mp3(path)
        with patch("musetag.tagging.is_network_path", return_value=True):
            result = write_tags(path, self.meta, self.settings)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any("原地写入" in warning for warning in result.warnings))
        self.assertEqual(str(MP3(path).tags["TALB"]), self.meta.album)

if __name__ == "__main__":
    unittest.main()


class NetworkPathTests(unittest.TestCase):
    def test_unc_path_is_network(self):
        self.assertTrue(is_network_path(Path(r"\\NAS\Music\song.flac")))

    def test_local_path_is_not_network(self):
        self.assertFalse(is_network_path(Path(r"C:\Temp\song.flac")))

