"""待匹配 / 未匹配窗口：集中处理没匹配上的歌。

左边是待匹配列表，右边是选中歌曲的封面、标题、艺术家、专辑和歌词预览；
底部有独立的进度条，可以直接在窗口里自动匹配，不用跳回主窗口。
双击或「在线搜索」可以在窗口内手动换结果。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from ..models import (
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_MATCHED,
    STATUS_NOT_FOUND,
    STATUS_PENDING,
    Meta,
)
from ..sources import SOURCE_SHORT
from . import theme as T
from .search_dialog import SearchDialog
from .settings_dialog import center_window
from .widgets import Card, CoverView, make_button

UNMATCHED_STATUSES = (STATUS_PENDING, STATUS_NOT_FOUND, STATUS_ERROR)


class UnmatchedDialog(tk.Toplevel):
    def __init__(self, parent, app, on_close=None):
        super().__init__(parent)
        self.app = app
        self.on_close = on_close
        self._rows: dict[str, str] = {}  # track_id -> tree item
        self._session_ids: list[str] = []  # 本次窗口打开后处理过的歌曲，匹配成功也保留
        self._poll_job: str | None = None
        self._search_queue: list[str] = []
        self._search_total = 0
        self._search_index = 0

        self._match_busy = False
        self._match_stopped = False
        self._match_cancel: threading.Event | None = None
        self._match_done = 0
        self._match_total = 0
        self._match_ok = 0
        self._match_notfound = 0
        self._match_workers = 1
        self._events: queue.Queue = queue.Queue()

        self.title("待匹配 / 未匹配的歌曲 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.minsize(980, 680)
        center_window(self, parent, 1120, 780)
        self._session_ids = [track.id for track in self._unmatched()]
        self._build()
        T.enable_dark_titlebar(self)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.refresh()
        self._poll()

    # ------------------------------------------------------------------ UI
    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=24, pady=(18, 8))
        left = tk.Frame(header, bg=T.BG)
        left.pack(side="left", fill="x", expand=True)
        self.title_label = tk.Label(
            left, text="待匹配的歌曲", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 18, "bold")
        )
        self.title_label.pack(anchor="w")
        self.subtitle = tk.Label(
            left,
            text="这些歌还没有匹配结果。可以直接在窗口里自动匹配，选中后右侧预览封面和标签。",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 9),
        )
        self.subtitle.pack(anchor="w", pady=(3, 0))
        make_button(header, "✕", self._close, kind="ghost", padx=10, pady=4).pack(side="right")

        body = tk.Frame(self, bg=T.BG)
        body.pack(fill="both", expand=True, padx=24)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=360)

        # 左：歌曲列表
        left_card = Card(body)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        inner = tk.Frame(left_card, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=12, pady=12)
        columns = ("file", "album", "status", "result")
        self.tree = ttk.Treeview(
            inner, columns=columns, show="headings", style="Tracks.Treeview", selectmode="extended"
        )
        headings = {
            "file": ("文件名", 290),
            "album": ("专辑", 160),
            "status": ("状态", 65),
            "result": ("匹配结果 / 原因", 200),
        }
        for key, (label, width) in headings.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor="w", stretch=key in ("file", "album", "result"))
        scroll = ttk.Scrollbar(inner, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._show_selected_preview())
        self.tree.bind("<Double-1>", lambda _event: self._search_selected())

        # 右：封面与标签预览
        right_card = Card(body)
        right_card.grid(row=0, column=1, sticky="nsew")
        preview = tk.Frame(right_card, bg=T.CARD)
        preview.pack(fill="both", expand=True, padx=18, pady=16)
        tk.Label(
            preview, text="匹配预览", bg=T.CARD, fg=T.TEXT, font=(T.FONT_UI, 12, "bold")
        ).pack(anchor="w")
        self.cover = CoverView(preview, size=168, bg=T.CARD)
        self.cover.pack(pady=(10, 12))
        self.preview_title = tk.StringVar(value="选择一首歌查看")
        self.preview_artist = tk.StringVar(value="")
        self.preview_album = tk.StringVar(value="")
        self.preview_meta = tk.StringVar(value="")
        tk.Label(
            preview,
            textvariable=self.preview_title,
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_UI, 12, "bold"),
            wraplength=315,
            justify="left",
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            preview,
            textvariable=self.preview_artist,
            bg=T.CARD,
            fg=T.TEXT_SOFT,
            font=(T.FONT_UI, 9),
            wraplength=315,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(5, 0))
        tk.Label(
            preview,
            textvariable=self.preview_album,
            bg=T.CARD,
            fg=T.MUTED,
            font=(T.FONT_UI, 9),
            wraplength=315,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(3, 0))
        tk.Label(
            preview,
            textvariable=self.preview_meta,
            bg=T.CARD,
            fg=T.ACCENT_DIM,
            font=(T.FONT_UI, 8),
            wraplength=315,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(5, 8))
        tk.Frame(preview, bg=T.BORDER_SOFT, height=1).pack(fill="x", pady=(2, 8))
        tk.Label(
            preview, text="歌词预览", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8)
        ).pack(anchor="w")
        self.lyrics_preview = tk.Text(
            preview,
            height=8,
            width=30,
            bg=T.CARD_2,
            fg=T.TEXT_SOFT,
            insertbackground=T.TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=(T.FONT_UI, 8),
            padx=8,
            pady=8,
        )
        self.lyrics_preview.pack(fill="both", expand=True, pady=(5, 0))
        self.lyrics_preview.configure(state="disabled")

        # 底部进度条和按钮（分两行，避免按钮被窗口边缘裁掉）
        footer = tk.Frame(self, bg=T.BG)
        footer.pack(fill="x", padx=24, pady=(12, 16))
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.progress_label = tk.Label(
            footer,
            text="可以选中几首后自动匹配，或直接匹配全部待匹配歌曲",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 8),
            anchor="w",
        )
        self.progress_label.pack(fill="x", pady=(4, 8))
        buttons = tk.Frame(footer, bg=T.BG)
        buttons.pack(fill="x")
        make_button(buttons, "关闭", self._close, kind="secondary").pack(side="right")
        self.btn_write = make_button(
            buttons, "写入全部", self._write_all, kind="secondary", padx=12
        )
        self.btn_write.pack(side="right", padx=(0, 8))
        self.btn_search = make_button(
            buttons, "在线搜索选中", self._search_selected, kind="secondary"
        )
        self.btn_search.pack(side="right", padx=(0, 8))
        self.btn_stop = make_button(buttons, "停止", self._stop_match, kind="danger", padx=12)
        self.btn_stop.pack(side="right", padx=(0, 8))
        self.btn_auto = make_button(
            buttons, "自动匹配全部待匹配", self._auto_match, kind="primary", padx=14
        )
        self.btn_auto.pack(side="right", padx=(0, 8))
        self._set_buttons()

    # ------------------------------------------------------------------ 数据
    def _unmatched(self):
        return [
            track
            for track in self.app.tracks.values()
            if track.status in UNMATCHED_STATUSES
        ]

    def _pending_tracks(self):
        return [
            self.app.tracks[tid]
            for tid in self.app.order
            if tid in self.app.tracks and self.app.tracks[tid].status in UNMATCHED_STATUSES
        ]

    def _visible_tracks(self):
        tracks = []
        for tid in self.app.order:
            track = self.app.tracks.get(tid)
            if track is None:
                continue
            if tid in self._session_ids or track.status in UNMATCHED_STATUSES:
                tracks.append(track)
        return tracks

    def _selected_ids(self) -> list[str]:
        return list(self.tree.selection())

    def refresh(self):
        tracks = self._visible_tracks()
        alive = {track.id for track in tracks}
        for track_id in list(self._rows):
            if track_id not in alive:
                try:
                    self.tree.delete(self._rows.pop(track_id))
                except tk.TclError:
                    self._rows.pop(track_id, None)
        for track in tracks:
            if track.status == STATUS_MATCHED:
                result = track.meta.title or "已匹配"
                if track.meta.source:
                    result += f" · {SOURCE_SHORT.get(track.meta.source, track.meta.source)}"
                if track.score:
                    result += f" {track.score * 100:.0f}%"
            elif track.status == STATUS_ERROR and track.error:
                result = track.error
            elif track.status == STATUS_NOT_FOUND:
                result = "没有找到匹配结果"
            else:
                result = "等待匹配"
            values = (track.filename, track.meta.album, track.status_label, result[:120])
            item = self._rows.get(track.id)
            if item and self.tree.exists(item):
                self.tree.item(item, values=values)
            else:
                self._rows[track.id] = self.tree.insert("", "end", iid=track.id, values=values)
        pending = sum(1 for track in tracks if track.status in UNMATCHED_STATUSES)
        self.title_label.configure(
            text=f"待匹配 / 未匹配的歌曲（{pending}）" if pending else "待匹配的歌曲"
        )
        if pending:
            self.subtitle.configure(
                text=f"还有 {pending} 首没匹配上。可以直接在窗口里自动匹配，选中后右侧预览封面和标签。"
            )
        elif tracks:
            self.subtitle.configure(text="全部匹配完成，可以关闭窗口回主界面写入标签。")
        else:
            self.subtitle.configure(text="没有待匹配的歌曲。")
        if self.tree.selection():
            self._show_selected_preview()
        elif tracks:
            # 不自动选中第一行，否则“自动匹配”会只处理这一首
            self._show_preview(tracks[0])
        else:
            self._show_preview(None)
        self._set_buttons()

    def _selected_track(self):
        ids = self._selected_ids()
        if not ids:
            return None
        return self.app.tracks.get(ids[0])

    def _show_selected_preview(self):
        self._show_preview(self._selected_track())

    def _show_preview(self, track):
        if track is None:
            self.cover.clear()
            self.preview_title.set("选择一首歌查看")
            self.preview_artist.set("")
            self.preview_album.set("")
            self.preview_meta.set("")
            self._set_lyrics("")
            return
        meta = track.meta or Meta()
        self.cover.set_image(meta.cover)
        self.preview_title.set(meta.title or track.parsed.title or track.filename)
        artist = meta.artist_text if meta.artist_text else track.parsed.artist_display
        self.preview_artist.set(artist or "—")
        self.preview_album.set(f"专辑：{meta.album}" if meta.album else "专辑：—")
        if track.status == STATUS_MATCHED:
            source = SOURCE_SHORT.get(meta.source, meta.source) if meta.source else "—"
            self.preview_meta.set(f"已匹配 · {source} {track.score * 100:.0f}%")
        elif track.status == STATUS_ERROR:
            self.preview_meta.set(f"匹配出错：{track.error or '未知错误'}")
        elif track.status == STATUS_NOT_FOUND:
            self.preview_meta.set("没有找到匹配结果，可点「在线搜索选中」手动挑")
        else:
            self.preview_meta.set("等待匹配")
        self._set_lyrics(meta.lyrics)

    def _set_lyrics(self, text: str):
        self.lyrics_preview.configure(state="normal")
        self.lyrics_preview.delete("1.0", "end")
        self.lyrics_preview.insert("1.0", text or "暂无歌词")
        self.lyrics_preview.configure(state="disabled")

    def _set_buttons(self):
        selection = self.tree.selection()
        selected_pending = [
            tid
            for tid in selection
            if tid in self.app.tracks and self.app.tracks[tid].status in UNMATCHED_STATUSES
        ]
        pending = len(self._pending_tracks())
        busy = self._match_busy
        try:
            if busy:
                text, state = "自动匹配全部待匹配", "disabled"
            elif selected_pending:
                text, state = "自动匹配选中", "normal"
            elif pending:
                text, state = "自动匹配全部待匹配", "normal"
            else:
                text, state = "自动匹配全部待匹配", "disabled"
            self.btn_auto.configure(text=text, state=state)
            self.btn_search.configure(
                state="normal" if selection and not busy else "disabled"
            )
            self.btn_stop.configure(state="normal" if busy else "disabled")
            can_write = any(
                track.status in (STATUS_MATCHED, STATUS_DONE)
                and track.meta.title.strip()
                for track in self.app.tracks.values()
            )
            self.btn_write.configure(
                state="normal" if can_write and not busy and not self.app._busy else "disabled"
            )
        except tk.TclError:
            pass

    def _poll(self):
        try:
            self._drain_events()
        except Exception:
            pass
        try:
            if self.winfo_exists():
                self.refresh()
                self._poll_job = self.after(120 if self._match_busy else 600, self._poll)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 自动匹配
    def _auto_match(self):
        if self._match_busy:
            return
        selection = self._selected_ids()
        selected = [
            tid
            for tid in selection
            if tid in self.app.tracks and self.app.tracks[tid].status in UNMATCHED_STATUSES
        ]
        if selection:
            ids = selected
            if not ids:
                messagebox.showinfo(
                    "选中的歌曲已匹配", "选中的歌曲都已经匹配完成，请改选待匹配的歌曲。", parent=self
                )
                return
        else:
            ids = [track.id for track in self._pending_tracks()]
        if not ids:
            messagebox.showinfo("没有待匹配歌曲", "当前列表里的歌曲都已经匹配完成。", parent=self)
            return
        self._start_match(ids)

    def _start_match(self, ids: list[str]):
        tracks = [self.app.tracks[tid] for tid in ids if tid in self.app.tracks]
        if not tracks:
            return
        for track in tracks:
            if track.id not in self._session_ids:
                self._session_ids.append(track.id)
        self._match_busy = True
        self._match_stopped = False
        self._match_cancel = threading.Event()
        self._match_done = 0
        self._match_ok = 0
        self._match_notfound = 0
        self._match_total = len(tracks)
        self._match_workers = max(1, min(int(self.app.settings.search_concurrency or 4), len(tracks)))
        self.progress.configure(maximum=max(len(tracks), 1), value=0)
        self.progress_label.configure(
            text=f"0 / {len(tracks)} · 正在匹配，并发 {self._match_workers}"
        )
        self._set_buttons()
        self._set_match_status(f"开始自动匹配 {len(tracks)} 首…")

        def work():
            try:
                for result in self.app.service.iter_auto_match(
                    tracks, self._match_workers, self._match_cancel
                ):
                    self._events.put(("result", result))
            except Exception as exc:  # noqa: BLE001
                self._events.put(("error", str(exc)))
            finally:
                self._events.put(("done", None))

        threading.Thread(target=work, daemon=True, name="unmatched-auto-match").start()

    def _drain_events(self):
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                return
            if kind == "result":
                self._apply_match_result(payload)
            elif kind == "error":
                self._set_match_status(f"匹配异常：{payload}")
            elif kind == "done":
                self._finish_match()

    def _apply_match_result(self, result):
        track = self.app.tracks.get(result.track_id)
        if track is None:
            return
        self._match_done += 1
        if result.candidates:
            track.candidates = result.candidates
        if result.selected:
            track.selected = result.selected
        if result.not_found:
            self._match_notfound += 1
            track.status = STATUS_NOT_FOUND
            track.error = result.error
            if result.meta:
                track.meta = result.meta
            if result.selected:
                track.score = result.selected.score
        else:
            self._match_ok += 1
            track.status = STATUS_MATCHED
            track.error = ""
            track.score = result.selected.score if result.selected else 0.0
            if result.meta:
                track.meta = result.meta
            if result.detail:
                track.detail = result.detail
        self.app._refresh_row(track)
        if track.id == self.app._current_id:
            self.app._load_editor(track.id)
        self.progress.configure(value=self._match_done, maximum=max(self._match_total, 1))
        self.progress_label.configure(
            text=(
                f"{self._match_done} / {self._match_total} · 成功 {self._match_ok}"
                f" · 未找到 {self._match_notfound} · 并发 {self._match_workers}"
            )
        )
        self.tree.selection_set(track.id)
        self.tree.focus(track.id)
        self.tree.see(track.id)
        self._show_preview(track)

    def _finish_match(self):
        if not self._match_busy:
            return
        self._match_busy = False
        self._match_stopped = False
        self._match_cancel = None
        self.progress.configure(value=self._match_done, maximum=max(self._match_total, 1))
        result_text = (
            f"已停止：成功 {self._match_ok} 首，未找到 {self._match_notfound} 首"
            if self._match_stopped
            else f"匹配完成：成功 {self._match_ok} 首，未找到 {self._match_notfound} 首"
        )
        self.progress_label.configure(text=f"{result_text}（共 {self._match_total} 首）")
        self.app._update_counts()
        self.app._set_status(f"待匹配窗口：{result_text}（共 {self._match_total} 首）")
        self.refresh()
        self._set_buttons()

    def _stop_match(self):
        if not self._match_busy or self._match_cancel is None:
            return
        self._match_stopped = True
        self._match_cancel.set()
        self.progress_label.configure(text="正在停止…（当前请求完成后停止）")
        self.btn_stop.configure(state="disabled")

    def _set_match_status(self, text: str):
        self.progress_label.configure(text=text)

    # ------------------------------------------------------------------ 在线搜索
    def _search_selected(self):
        if self._match_busy:
            return
        ids = self._selected_ids()
        if not ids:
            messagebox.showinfo("先选一首歌", "请先在列表里选中要搜索的歌曲。", parent=self)
            return
        self._search_queue = list(ids)
        self._search_total = len(ids)
        self._search_index = 0
        self._open_next_search()

    def _open_next_search(self):
        if not self._search_queue:
            self.progress_label.configure(text="双击歌曲也可以直接打开搜索")
            self._search_total = 0
            self._search_index = 0
            self.refresh()
            return
        track_id = self._search_queue.pop(0)
        self._search_index += 1
        track = self._track(track_id)
        if track is None:
            self._open_next_search()
            return
        self.tree.selection_set(track_id)
        self.tree.focus(track_id)
        self.tree.see(track_id)
        if self._search_total > 1:
            self.progress_label.configure(
                text=f"在待匹配窗口内处理：第 {self._search_index} / {self._search_total} 首"
                "（应用后自动下一首，关闭搜索窗口可停止）"
            )
        SearchDialog(
            self,
            self.app.service,
            track,
            lambda detail, candidate, score: self._apply_search_for(
                track_id, detail, candidate, score
            ),
            on_close=self._stop_search,
        )

    def _apply_search_for(self, track_id: str, detail, candidate, score):
        self.app._apply_search_result_for(track_id, detail, candidate, score)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.tree.selection_set(track_id)
        self.tree.focus(track_id)
        self.refresh()
        self._show_preview(self.app.tracks.get(track_id))
        if self._search_queue:
            self.after(260, self._open_next_search)
        else:
            self.progress_label.configure(text="双击歌曲也可以直接打开搜索")
            self._search_total = 0
            self._search_index = 0

    def _stop_search(self):
        if self._search_total > 1:
            self.progress_label.configure(text="已停止批量搜索，双击歌曲可以继续单独搜索")
        else:
            self.progress_label.configure(text="双击歌曲也可以直接打开搜索")
        self._search_queue = []
        self._search_total = 0
        self._search_index = 0
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def _track(self, track_id: str):
        return self.app.tracks.get(track_id)

    def _write_all(self):
        if self._match_busy or self.app._busy:
            return
        self._search_queue = []
        callback = self.on_close
        self.destroy()
        if callback is not None:
            callback()
        self.app.root.after(150, self.app._write_all)

    def _close(self):
        if self._match_busy:
            if not messagebox.askyesno(
                "正在自动匹配", "自动匹配还在进行，确定停止并关闭窗口吗？", parent=self
            ):
                return
            if self._match_cancel is not None:
                self._match_cancel.set()
        if self._poll_job:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        if self.on_close:
            self.on_close()
        self.destroy()
