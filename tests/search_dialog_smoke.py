"""开发用：在线搜索窗口冒烟测试与截图。"""

from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
import traceback
from pathlib import Path

sys.path.insert(0, "vendor")
sys.path.insert(0, ".")

from PIL import ImageGrab

from musetag.ui.app import MuseTagApp
from musetag.ui.search_dialog import SearchDialog


def main():
    root = tk.Tk()
    app = MuseTagApp(root)
    app._add_paths([Path("tmp/library/Virtual Riot、The Chainsmokers、Phoebe Ryan - All We Know (remix：Virtual Riot).mp3")])

    def start():
        if any(t.status == "scanning" for t in app.tracks.values()):
            root.after(300, start)
            return
        track = next(iter(app.tracks.values()))
        app.tree.selection_set(track.id)
        app.tree.focus(track.id)
        root.update()
        dialog = SearchDialog(root, app.service, track, lambda *args: print("applied", args))
        wait_results(dialog)

    def wait_results(dialog):
        if not dialog.candidates:
            if dialog.winfo_exists():
                root.after(500, lambda: wait_results(dialog))
            return
        print("results:", len(dialog.candidates))
        first = dialog.tree.get_children()[0]
        dialog.tree.selection_set(first)
        dialog.tree.focus(first)
        wait_detail(dialog)

    def wait_detail(dialog):
        if dialog.detail is None:
            if dialog.winfo_exists():
                root.after(400, lambda: wait_detail(dialog))
            return
        d = dialog.detail
        print("detail:", d.title, d.artists, d.album, len(d.cover), len(d.lyrics), len(d.translation))
        root.update()
        dialog.attributes("-topmost", True)
        dialog.lift()
        hwnd = ctypes.windll.user32.FindWindowW(None, "在线搜索 · MuseTag")
        if hwnd:
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        time.sleep(1.0)
        ImageGrab.grab().save("tmp/shot_search.png")
        print("screenshot saved")
        dialog.attributes("-topmost", False)
        dialog.destroy()
        root.after(300, root.destroy)

    def guard():
        try:
            start()
        except Exception:
            traceback.print_exc()
            root.destroy()

    root.after(700, guard)
    root.mainloop()


if __name__ == "__main__":
    main()
