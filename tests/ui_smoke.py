"""开发用 UI 冒烟测试：真实添加文件、在线匹配、截图并写入示例文件。"""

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

from musetag.tagging import read_existing
from musetag.ui.app import MuseTagApp


def main():
    root = tk.Tk()
    app = MuseTagApp(root)
    library = Path("tmp/library").resolve()
    app._add_paths(sorted(p for p in library.iterdir() if p.is_file()))

    def scanned() -> bool:
        return all(t.status != "scanning" for t in app.tracks.values())

    def after_scan():
        if not scanned():
            root.after(300, after_scan)
            return
        print("scanned:", [(t.filename, round(t.duration, 1)) for t in app.tracks.values()])
        app._start_auto_match(list(app.order))

        def after_match():
            if app._busy:
                root.after(400, after_match)
                return
            print("statuses:", [(t.filename, t.status, round(t.score, 2)) for t in app.tracks.values()])
            first = next(
                (tid for tid in app.order if "Virtual Riot" in app.tracks[tid].filename),
                app.order[0],
            )
            app.tree.selection_set(first)
            app.tree.focus(first)
            root.update()
            track = app.tracks[first]
            print("meta:", track.meta.title, track.meta.artists, track.meta.album,
                  len(track.meta.lyrics), len(track.meta.translation), len(track.meta.cover))
            print("geometry:", root.geometry(), "apply rooty:", app.btn_apply.winfo_rooty())
            root.attributes("-topmost", True)
            root.lift()
            root.update()
            hwnd = ctypes.windll.user32.FindWindowW(None, "MuseTag · 音乐标签工坊")
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            time.sleep(1.0)
            ImageGrab.grab().save("tmp/shot_matched.png")
            print("screenshot saved")
            app._apply_current()

            def after_write():
                if app._busy:
                    root.after(300, after_write)
                    return
                status = app.tracks[first].status
                print("write status:", status, app.tracks[first].error)
                print("read back:", read_existing(track.path))
                print("lrc:", track.path.with_suffix(".lrc").exists())
                root.attributes("-topmost", False)
                if hwnd:
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                time.sleep(0.5)
                ImageGrab.grab().save("tmp/shot_after_write.png")
                root.after(300, root.destroy)

            root.after(400, after_write)

        root.after(400, after_match)

    def guard():
        try:
            after_scan()
        except Exception:
            traceback.print_exc()
            root.destroy()

    root.after(800, guard)
    root.mainloop()


if __name__ == "__main__":
    main()
