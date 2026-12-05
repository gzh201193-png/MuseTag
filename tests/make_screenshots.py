"""生成 README 用截图（需要真实网络匹配）。"""

from __future__ import annotations

import ctypes
import os
import sys
import time
import tkinter as tk
import traceback
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, "vendor")
sys.path.insert(0, ".")

from PIL import Image

os.environ["MUSETAG_SKIP_TUTORIAL"] = "1"

from musetag.ui.app import MuseTagApp
from musetag.ui.search_dialog import SearchDialog
from musetag.ui.settings_dialog import SettingsDialog


def capture_window(hwnd: int, path: Path) -> bool:
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return False
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    gdi32.SelectObject(mem, bitmap)
    ok = user32.PrintWindow(hwnd, mem, 2)
    if not ok:
        user32.PrintWindow(hwnd, mem, 1)

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    header = BitmapInfoHeader()
    header.biSize = ctypes.sizeof(BitmapInfoHeader)
    header.biWidth = width
    header.biHeight = -height
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buffer = ctypes.create_string_buffer(width * height * 4)
    lines = gdi32.GetDIBits(mem, bitmap, 0, height, buffer, ctypes.byref(header), 0)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    if lines != height:
        return False
    image = Image.frombuffer("RGBA", (width, height), buffer, "raw", "BGRA", 0, 1)
    image.convert("RGB").save(path)
    print("saved", path, image.size)
    return True


def hwnd_of(widget: tk.Misc) -> int:
    widget.update_idletasks()
    return ctypes.windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()


def main():
    docs = Path("docs")
    docs.mkdir(exist_ok=True)
    root = tk.Tk()
    app = MuseTagApp(root)
    library = Path("tmp/library").resolve()
    app._add_paths(sorted(p for p in library.iterdir() if p.is_file()))

    def wait_scan():
        if any(t.status == "scanning" for t in app.tracks.values()):
            root.after(300, wait_scan)
            return
        app._start_auto_match(list(app.order))
        wait_match()

    def wait_match():
        if app._busy:
            root.after(400, wait_match)
            return
        tid = next((t for t in app.order if "Virtual Riot" in app.tracks[t].filename), app.order[0])
        app.tree.selection_set(tid)
        app.tree.focus(tid)
        root.update()
        capture_window(hwnd_of(root), docs / "screenshot-main.png")
        open_search()

    def open_search():
        track = app.tracks[app.order[0]]
        tid = next((t for t in app.order if "Virtual Riot" in app.tracks[t].filename), app.order[0])
        track = app.tracks[tid]
        dialog = SearchDialog(root, app.service, track, lambda *args: None)
        wait_search(dialog)

    def wait_search(dialog):
        if not dialog.candidates:
            root.after(500, lambda: wait_search(dialog))
            return
        first = dialog.tree.get_children()[0]
        dialog.tree.selection_set(first)
        dialog.tree.focus(first)
        root.update()
        wait_detail(dialog)

    def wait_detail(dialog):
        if dialog.detail is None:
            root.after(400, lambda: wait_detail(dialog))
            return
        dialog.update()
        capture_window(hwnd_of(dialog), docs / "screenshot-search.png")
        dialog.destroy()
        root.after(300, open_settings)

    def open_settings():
        settings_dialog = SettingsDialog(root, app.settings, on_save=lambda _s: None)
        settings_dialog.update()
        capture_window(hwnd_of(settings_dialog), docs / "screenshot-settings.png")
        settings_dialog.destroy()
        root.after(300, root.destroy)

    def guard():
        try:
            wait_scan()
        except Exception:
            traceback.print_exc()
            root.destroy()

    root.after(700, guard)
    root.mainloop()


if __name__ == "__main__":
    main()
