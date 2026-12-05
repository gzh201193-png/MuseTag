"""打包自检：验证 Tk、mutagen、Pillow 与标签写入链路是否完整。

用法：``MuseTag.exe --selftest``；结果写入配置目录下的 ``selftest.json``。
"""

from __future__ import annotations

import io
import json
import struct
import sys
import time
import traceback
from pathlib import Path

from .config import Settings, config_dir
from .models import Meta
from .tagging import read_existing, write_tags


def _make_mp3(path: Path) -> None:
    frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + b"\x00" * 413
    path.write_bytes(frame * 200)


def _make_flac(path: Path) -> None:
    packed = (44100 << 44) | ((2 - 1) << 41) | ((16 - 1) << 36) | 0
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00\x00\x00\x00\x00\x00"
        + struct.pack(">Q", packed)
        + b"\x00" * 16
    )
    path.write_bytes(b"fLaC" + bytes([0x80, 0, 0, 34]) + streaminfo)


def run_selftest() -> int:
    result: dict = {"ok": False, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        import tkinter  # noqa: F401

        import mutagen
        from PIL import Image

        result["tk"] = str(tkinter.TkVersion)
        result["mutagen"] = mutagen.version_string
        result["pillow"] = Image.__version__

        root = config_dir() / "selftest"
        root.mkdir(parents=True, exist_ok=True)
        buffer = io.BytesIO()
        Image.new("RGB", (320, 320), (90, 70, 160)).save(buffer, "JPEG")
        cover = buffer.getvalue()
        meta = Meta(
            title="MuseTag 自检",
            artists=["MuseTag", "Test"],
            album="Self Test",
            year="2026",
            track="1",
            genre="Test",
            cover=cover,
            cover_mime="image/jpeg",
            lyrics="[00:01.00]Hello\n",
            translation="[00:01.00]你好\n",
        )
        settings = Settings(safe_write=False)
        checks = {}
        for name, maker in (("selftest.mp3", _make_mp3), ("selftest.flac", _make_flac)):
            path = root / name
            maker(path)
            written = write_tags(path, meta, settings)
            info = read_existing(path)
            checks[name] = {
                "ok": written.ok and info.title == meta.title,
                "title": info.title,
                "duration": info.duration,
                "lrc": path.with_suffix(".lrc").exists(),
            }
        result["files"] = checks
        result["ok"] = all(item["ok"] for item in checks.values())
        result["log"] = str(root)
    except Exception as exc:
        result["error"] = f"{exc}"
        result["traceback"] = traceback.format_exc()
    try:
        target = config_dir() / "selftest.json"
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if not getattr(sys, "frozen", False):
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception:
        pass
    return 0 if result.get("ok") else 1
