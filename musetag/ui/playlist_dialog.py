"""歌单同步：读取酷狗/网易云/QQ 歌单，用歌单里的精确 ID 给本地文件打标签。

歌单里的每首歌都有平台内部 ID（酷狗 hash、网易云 song id、QQ songmid），
按这个 ID 取详情，标题/艺术家/专辑/封面/歌词都是平台原数据，比按名字搜索准。
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import tkinter as tk
from tkinter import messagebox, ttk

from ..models import STATUS_MATCHED
from ..playlists import PLAYLIST_LABELS, PlaylistInfo
from ..service import MusicService
from . import theme as T
from .settings_dialog import center_window
from .widgets import Card, Segmented, make_button, make_entry

SOURCE_OPTIONS = ["酷狗", "网易云", "QQ"]
OPTION_TO_SOURCE = {"酷狗": "kugou", "网易云": "netease", "QQ": "qq"}


class PlaylistDialog(tk.Toplevel):
    def __init__(self, parent, app, on_done=None):
        super().__init__(parent)
        self.app = app
        self.on_done = on_done
        self.service: MusicService = app.service
        self.playlist: PlaylistInfo | None = None
        self._queue: queue.Queue = queue.Queue()
        self._busy = False

        self.title("歌单同步 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.resizable(False, False)
        center_window(self, parent, 720, 570)
        self._build()
        T.enable_dark_titlebar(self)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self._close())
        self.after(100, self._poll)

    # ------------------------------------------------------------------ UI
    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=28, pady=(22, 8))
        tk.Label(header, text="从歌单同步标签", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 18, "bold")).pack(anchor="w")
        tk.Label(
            header,
            text="读取你收藏的歌单，用歌单里的原始 ID 匹配本地文件；标题、艺术家、专辑、封面、歌词都按平台原数据写入。",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 9),
            wraplength=640,
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        body = tk.Frame(self, bg=T.BG)
        body.pack(fill="both", expand=True, padx=28)
        card = Card(body)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=22, pady=16)

        source_row = tk.Frame(inner, bg=T.CARD)
        source_row.pack(fill="x", pady=(0, 10))
        tk.Label(source_row, text="平台", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 9), width=6, anchor="w").pack(side="left")
        self.source_seg = Segmented(source_row, SOURCE_OPTIONS, command=self._on_source, value="酷狗")
        self.source_seg.pack(side="left")

        link_row = tk.Frame(inner, bg=T.CARD)
        link_row.pack(fill="x", pady=(0, 10))
        tk.Label(link_row, text="歌单", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 9), width=6, anchor="w").pack(side="left")
        self.link_var = tk.StringVar()
        self.link_entry = make_entry(link_row, self.link_var, font_size=10)
        self.link_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.link_entry.bind("<Return>", lambda _event: self._start_load())
        self.hint_var = tk.StringVar(value=self._hint_for("kugou"))
        tk.Label(
            inner,
            textvariable=self.hint_var,
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
            wraplength=600,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))

        cookie_row = tk.Frame(inner, bg=T.CARD)
        cookie_row.pack(fill="x", pady=(0, 4))
        tk.Label(cookie_row, text="Cookie", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 9), width=6, anchor="w").pack(side="left")
        self.cookie_var = tk.StringVar()
        self.cookie_entry = make_entry(cookie_row, self.cookie_var, font_size=9)
        self.cookie_entry.pack(side="left", fill="x", expand=True, ipady=5)
        tk.Label(
            inner,
            text="公开歌单只填链接或 ID 即可；私有歌单需要先登录网页版，按 F12 → Network 复制请求里的 Cookie 贴到这里。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
            wraplength=600,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        buttons = tk.Frame(inner, bg=T.CARD)
        buttons.pack(fill="x", pady=(2, 10))
        self.load_button = make_button(buttons, "读取歌单", self._start_load, kind="primary", padx=18)
        self.load_button.pack(side="left")
        self.apply_button = make_button(
            buttons, "匹配并应用标签", self._start_apply, kind="secondary", padx=18
        )
        self.apply_button.pack(side="left", padx=(8, 0))
        self.apply_button.configure(state="disabled")

        self.status_var = tk.StringVar(value="等待读取歌单")
        tk.Label(
            inner, textvariable=self.status_var, bg=T.CARD, fg=T.TEXT_SOFT, font=(T.FONT_UI, 9), anchor="w"
        ).pack(fill="x", pady=(4, 6))
        self.progress = ttk.Progressbar(inner, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(0, 10))
        self.summary_var = tk.StringVar(value="")
        tk.Label(
            inner,
            textvariable=self.summary_var,
            bg=T.CARD,
            fg=T.MUTED,
            font=(T.FONT_UI, 8),
            wraplength=600,
            justify="left",
        ).pack(fill="x", anchor="w")

        footer = tk.Frame(self, bg=T.BG)
        footer.pack(fill="x", padx=28, pady=(12, 18))
        make_button(footer, "关闭", self._close, kind="secondary").pack(side="right")
        tk.Label(
            footer,
            text="同步完成后回到主界面，检查后点「写入全部」即可。",
            bg=T.BG,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(side="left")

    @staticmethod
    def _hint_for(source: str) -> str:
        if source == "kugou":
            return ("酷狗 / 酷狗概念版：歌单 → 分享 → 复制链接；支持 t1.kugou.com/xxxx 短链、"
                    "m.kugou.com/songlist/gcid_... 概念版链接和普通版 special/single 链接")
        if source == "netease":
            return "网易云：网页版打开歌单 → 分享 → 复制链接；形如 music.163.com/#/playlist?id=123456"
        return "QQ 音乐：网页版打开歌单 → 分享 → 复制链接；形如 y.qq.com/n/ryqq/playlist/123456"

    def _on_source(self, value: str):
        self.hint_var.set(self._hint_for(OPTION_TO_SOURCE.get(value, "kugou")))
        self.playlist = None
        self.apply_button.configure(state="disabled")
        self.status_var.set("等待读取歌单")
        self.summary_var.set("")

    # ------------------------------------------------------------------ 任务
    def _set_busy(self, busy: bool):
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.load_button.configure(state=state)
        self.apply_button.configure(
            state="normal" if (not busy and self.playlist is not None) else "disabled"
        )
        self.link_entry.configure(state=state)
        self.cookie_entry.configure(state=state)

    def _start_load(self):
        if self._busy:
            return
        source = OPTION_TO_SOURCE.get(self.source_seg.value, "kugou")
        raw = self.link_var.get().strip()
        if not raw:
            messagebox.showinfo("需要歌单链接", "请先粘贴歌单分享链接或歌单 ID。", parent=self)
            return
        cookie = self.cookie_var.get().strip()
        self._set_busy(True)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("正在读取歌单…")
        self.summary_var.set("")
        self.playlist = None

        def work():
            try:
                info = self.service.fetch_playlist(source, raw, cookie)
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("load_error", str(exc)))
            else:
                self._queue.put(("loaded", info))

        threading.Thread(target=work, daemon=True, name="playlist-load").start()

    def _start_apply(self):
        if self._busy or self.playlist is None:
            return
        tracks = [track for track in self.app.tracks.values()]
        if not tracks:
            messagebox.showinfo("没有本地歌曲", "请先在主界面导入音乐文件。", parent=self)
            return
        playlist = self.playlist
        self._set_busy(True)
        self.progress.stop()
        self.progress.configure(mode="determinate", value=0, maximum=max(len(tracks), 1))
        self.status_var.set(f"正在匹配本地歌曲：0 / {len(tracks)}")
        self.summary_var.set("")

        def report_match(done: int, total: int):
            self._queue.put(("match_progress", (done, total)))

        def work():
            try:
                pairs = self.service.match_playlist(tracks, playlist, progress=report_match)
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("apply_error", str(exc)))
                return
            total = len(pairs)
            self._queue.put(("matched", (total, len(tracks), len(playlist.entries))))
            results = []
            errors = []
            if not pairs:
                self._queue.put(("applied", (results, errors, len(tracks), len(playlist.entries))))
                return
            with ThreadPoolExecutor(max_workers=5, thread_name_prefix="playlist-apply") as pool:
                futures = {
                    pool.submit(self.service.apply_playlist_entry, track, entry): (track, entry, score)
                    for track, entry, score in pairs
                }
                done = 0
                for future in as_completed(futures):
                    track, entry, score = futures[future]
                    done += 1
                    try:
                        meta, detail, candidate = future.result()
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"{track.filename}：{exc}")
                    else:
                        results.append((track.id, meta, detail, candidate, score))
                    if done % 3 == 0 or done == total:
                        self._queue.put(("progress", (done, total)))
            self._queue.put(("applied", (results, errors, len(tracks), len(playlist.entries))))

        threading.Thread(target=work, daemon=True, name="playlist-apply").start()

    # ------------------------------------------------------------------ 事件
    def _poll(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self.after(100, self._poll)
        except tk.TclError:
            pass

    def _handle(self, kind: str, payload):
        if kind == "loaded":
            self.playlist = payload
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0, maximum=100)
            self.status_var.set(f"已读取：{payload.label}")
            preview = "、".join(
                f"{entry.artist_text} - {entry.title}" if entry.artist_text else entry.title
                for entry in payload.entries[:4]
            )
            self.summary_var.set(
                f"平台：{PLAYLIST_LABELS.get(payload.source, payload.source)} · 歌单 ID：{payload.playlist_id}\n"
                f"前几首：{preview}" + ("…" if len(payload.entries) > 4 else "")
            )
            self._set_busy(False)
        elif kind == "load_error":
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self.status_var.set("读取失败")
            self._set_busy(False)
            messagebox.showerror("读取歌单失败", payload, parent=self)
        elif kind == "match_progress":
            done, total = payload
            self.progress.configure(maximum=max(total, 1), value=done)
            self.status_var.set(f"正在匹配本地歌曲：{done} / {total}")
        elif kind == "matched":
            total, local_count, entry_count = payload
            self.progress.configure(maximum=max(total, 1), value=0)
            self.status_var.set(
                f"本地 {local_count} 首，歌单 {entry_count} 首；匹配到 {total} 首，正在取详情…"
            )
        elif kind == "progress":
            done, total = payload
            self.progress.configure(maximum=max(total, 1), value=done)
            self.status_var.set(f"正在应用标签：{done} / {total}")
        elif kind == "applied":
            self._apply_results(*payload)
        elif kind == "apply_error":
            self.status_var.set("同步失败")
            self._set_busy(False)
            messagebox.showerror("同步失败", payload, parent=self)

    def _apply_results(self, results, errors, local_count, entry_count):
        for track_id, meta, detail, candidate, score in results:
            track = self.app.tracks.get(track_id)
            if track is None:
                continue
            track.meta = meta
            track.detail = detail
            track.selected = candidate
            track.score = score
            track.status = STATUS_MATCHED
            track.error = ""
            self.app._refresh_row(track)
            if track_id == self.app._current_id:
                self.app._load_editor(track_id)
        self.app._update_counts()
        self.app._set_status(
            f"歌单同步完成：匹配 {len(results)} 首"
            + (f"，失败 {len(errors)} 首" if errors else "")
        )
        self.progress.configure(value=self.progress.cget("maximum"))
        self.status_var.set(f"完成：匹配 {len(results)} 首" + (f"，失败 {len(errors)} 首" if errors else ""))
        lines = [
            f"本地 {local_count} 首 / 歌单 {entry_count} 首",
            f"已匹配并应用 {len(results)} 首；未匹配 {local_count - len(results)} 首。",
        ]
        if errors:
            lines.append("失败示例：" + "；".join(errors[:3]))
        lines.append("回到主界面检查后点「写入全部」即可。")
        self.summary_var.set("\n".join(lines))
        self._set_busy(False)
        if errors:
            messagebox.showwarning("部分文件同步失败", "\n".join(errors[:8]), parent=self)
        remaining = local_count - len(results)
        if remaining > 0 and self.on_done is not None:
            self.status_var.set(f"完成：匹配 {len(results)} 首，还有 {remaining} 首待匹配…")
            self.after(1200, self._go_unmatched)

    def _go_unmatched(self):
        callback = self.on_done
        self.destroy()
        if callback is not None:
            callback()

    def _close(self):
        if self._busy:
            if not messagebox.askyesno("正在同步", "任务还在进行，确定要关闭吗？", parent=self):
                return
        self.destroy()
