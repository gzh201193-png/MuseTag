"""在线手动搜索窗口：跨音源搜索、试听信息预览、应用结果。"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from ..lyrics import build_doc
from ..models import Candidate, ParsedName, SongDetail, Track
from ..parser import is_instrumental, search_queries
from ..service import MusicService
from ..sources import SOURCE_COLORS, SOURCE_LABELS, SOURCE_ORDER, SOURCE_SHORT
from . import theme as T
from .settings_dialog import center_window
from .widgets import Card, CoverView, LyricsText, Segmented, make_button, make_entry


class SearchDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        service: MusicService,
        track: Track | None,
        on_apply,
        initial_query: str = "",
        on_close=None,
    ):
        super().__init__(parent)
        self.service = service
        self.track = track
        self.on_apply = on_apply
        self.on_close = on_close
        self.candidates: dict[str, Candidate] = {}
        self.detail: SongDetail | None = None
        self.selected: Candidate | None = None
        self._search_token = 0
        self._detail_token = 0
        self._doc = build_doc("", "")
        self._mode = "双语"

        self.title("在线搜索 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.minsize(1000, 680)
        center_window(self, parent, 1180, 760)
        self._build()
        T.enable_dark_titlebar(self)

        query = initial_query
        if not query and track is not None:
            queries = search_queries(track.parsed)
            query = queries[0] if queries else f"{track.parsed.artist_display} {track.parsed.title}".strip()
        self.query_var.set(query)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.query_entry.focus_set()
        if query:
            self.after(120, self.start_search)

    # ------------------------------------------------------------------ UI
    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=24, pady=(20, 8))
        left = tk.Frame(header, bg=T.BG)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text="在线搜索", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 18, "bold")).pack(anchor="w")
        subtitle = "按标题、作者搜索，挑选最合适的结果；歌词会同时显示原文与翻译"
        if self.track is not None:
            subtitle = f"为「{self.track.filename}」选择更准确的版本"
        tk.Label(left, text=subtitle, bg=T.BG, fg=T.MUTED, font=(T.FONT_UI, 9)).pack(anchor="w", pady=(3, 0))
        make_button(header, "✕", self._close, kind="ghost", padx=10, pady=4).pack(side="right")

        query_bar = tk.Frame(self, bg=T.BG)
        query_bar.pack(fill="x", padx=24, pady=(4, 10))
        self.query_var = tk.StringVar()
        self.query_entry = make_entry(query_bar, self.query_var, font_size=11)
        self.query_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.query_entry.bind("<Return>", lambda _event: self.start_search())
        self.source_vars: dict[str, tk.BooleanVar] = {}
        for key in SOURCE_ORDER:
            var = tk.BooleanVar(value=self.service.settings.is_enabled(key))
            self.source_vars[key] = var
            button = tk.Checkbutton(
                query_bar,
                text=SOURCE_SHORT.get(key, key),
                variable=var,
                bg=T.BG,
                fg=SOURCE_COLORS.get(key, T.MUTED),
                activebackground=T.BG,
                activeforeground=T.TEXT,
                selectcolor=T.FIELD,
                font=(T.FONT_UI, 8),
                bd=0,
                highlightthickness=0,
                cursor="hand2",
            )
            button.pack(side="left", padx=(7, 0))
        self.search_button = make_button(query_bar, "搜索", self.start_search, kind="primary", padx=22)
        self.search_button.pack(side="left", padx=(12, 0))

        body = tk.Frame(self, bg=T.BG)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=3, minsize=540)
        body.grid_columnconfigure(1, weight=2, minsize=360)

        results_card = Card(body)
        results_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        results_inner = tk.Frame(results_card, bg=T.CARD)
        results_inner.pack(fill="both", expand=True, padx=12, pady=12)
        results_header = tk.Frame(results_inner, bg=T.CARD)
        results_header.pack(fill="x", pady=(0, 8))
        tk.Label(results_header, text="搜索结果", bg=T.CARD, fg=T.TEXT, font=(T.FONT_UI, 11, "bold")).pack(side="left")
        self.result_count = tk.Label(results_header, text="", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8))
        self.result_count.pack(side="left", padx=8)

        columns = ("source", "score", "title", "artist", "album", "duration")
        self.tree = ttk.Treeview(
            results_inner,
            columns=columns,
            show="headings",
            style="Results.Treeview",
            selectmode="browse",
        )
        headings = {
            "source": "来源",
            "score": "匹配",
            "title": "标题",
            "artist": "艺术家",
            "album": "专辑",
            "duration": "时长",
        }
        widths = {"source": 56, "score": 48, "title": 210, "artist": 140, "album": 120, "duration": 48}
        for key in columns:
            self.tree.heading(
                key,
                text=headings[key],
                anchor="w" if key in ("title", "artist", "album") else "center",
            )
            self.tree.column(key, width=widths[key], minwidth=44, anchor="w" if key in ("title", "artist", "album") else "center")
        scrollbar = ttk.Scrollbar(results_inner, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _event: self._use_selected())

        preview_card = Card(body)
        preview_card.grid(row=0, column=1, sticky="nsew")
        preview = tk.Frame(preview_card, bg=T.CARD)
        preview.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(preview, text="结果详情", bg=T.CARD, fg=T.TEXT, font=(T.FONT_UI, 11, "bold")).pack(anchor="w", pady=(0, 8))

        top = tk.Frame(preview, bg=T.CARD)
        top.pack(fill="x")
        self.cover = CoverView(top, size=108)
        self.cover.pack(side="left")
        info = tk.Frame(top, bg=T.CARD)
        info.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.detail_title = tk.Label(
            info,
            text="选择左侧结果查看详情",
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_UI, 11, "bold"),
            wraplength=220,
            justify="left",
            anchor="w",
        )
        self.detail_title.pack(fill="x", anchor="w")
        self.detail_artist = tk.Label(
            info, text="", bg=T.CARD, fg=T.TEXT_SOFT, font=(T.FONT_UI, 9), wraplength=220, justify="left", anchor="w"
        )
        self.detail_artist.pack(fill="x", anchor="w", pady=(5, 0))
        self.detail_album = tk.Label(
            info, text="", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8), wraplength=220, justify="left", anchor="w"
        )
        self.detail_album.pack(fill="x", anchor="w", pady=(3, 0))
        self.detail_source = tk.Label(
            info, text="", bg=T.CARD, fg=T.ACCENT_DIM, font=(T.FONT_UI, 8), wraplength=220, justify="left", anchor="w"
        )
        self.detail_source.pack(fill="x", anchor="w", pady=(5, 0))

        buttons_row = tk.Frame(preview, bg=T.CARD)
        buttons_row.pack(fill="x", pady=(10, 6))
        self.mode_switch = Segmented(buttons_row, ["双语", "原文", "翻译"], command=self._set_mode, value="双语")
        self.mode_switch.pack(side="left")
        tk.Button(
            buttons_row,
            text="复制歌词",
            command=self._copy_lyrics,
            bg=T.CARD,
            fg=T.MUTED,
            activebackground=T.CARD_2,
            activeforeground=T.TEXT,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            font=(T.FONT_UI, 8),
        ).pack(side="right")

        self.lyrics = LyricsText(preview, height=8)
        self.lyrics.pack(fill="both", expand=True)

        footer = tk.Frame(self, bg=T.BG)
        footer.pack(side="bottom", fill="x", padx=24, pady=(12, 18))
        self.status = tk.Label(footer, text="输入关键词后回车搜索", bg=T.BG, fg=T.MUTED, font=(T.FONT_UI, 8))
        self.status.pack(side="left")
        self.use_button = make_button(footer, "使用此结果", self._use_selected, kind="primary", padx=20)
        self.use_button.configure(state="disabled")
        self.use_button.pack(side="right")
        make_button(footer, "关闭", self._close, kind="secondary").pack(side="right", padx=(0, 8))
        body.pack(fill="both", expand=True, padx=24)

    # ------------------------------------------------------------------ 搜索
    def start_search(self):
        query = self.query_var.get().strip()
        if not query:
            messagebox.showinfo("需要关键词", "请输入歌曲名或作者名进行搜索。", parent=self)
            return
        sources = [key for key, var in self.source_vars.items() if var.get()]
        if not sources:
            messagebox.showinfo("需要音源", "请至少勾选一个搜索源。", parent=self)
            return
        self._search_token += 1
        token = self._search_token
        self._detail_token += 1
        self.search_button.configure(state="disabled", text="搜索中…")
        self.status.configure(text="正在搜索多个音源，请稍候…")
        self.result_count.configure(text="")
        self._clear_results()
        started = time.time()

        parsed = self.track.parsed if self.track is not None else ParsedName("", "", "", [], query, False)
        duration = self.track.duration if self.track is not None else 0.0

        def work():
            outcome = self.service.search_ranked(parsed, query, sources=sources, duration=duration)
            elapsed = time.time() - started
            try:
                self.after(0, lambda: self._on_results(token, outcome, elapsed))
            except tk.TclError:
                pass

        threading.Thread(target=work, daemon=True, name="dialog-search").start()

    def _on_results(self, token: int, outcome, elapsed: float):
        if token != self._search_token or not self.winfo_exists():
            return
        self.search_button.configure(state="normal", text="搜索")
        self.candidates.clear()
        for index, candidate in enumerate(outcome.candidates):
            self.candidates[candidate.uid] = candidate
            self.tree.insert(
                "",
                "end",
                iid=candidate.uid,
                values=(
                    SOURCE_SHORT.get(candidate.source, candidate.source),
                    f"{candidate.score * 100:.0f}%",
                    candidate.title,
                    candidate.artist_text,
                    candidate.album or "—",
                    candidate.duration_text,
                ),
                tags=(f"src_{candidate.source}",),
            )
        for key, color in SOURCE_COLORS.items():
            self.tree.tag_configure(f"src_{key}", foreground=color)
        self.result_count.configure(text=f"共 {len(outcome.candidates)} 条 · {elapsed:.1f}s")
        if outcome.candidates:
            self.status.configure(text="已按匹配度排序；点击结果查看封面与歌词")
            first = self.tree.get_children()
            if first:
                self.tree.selection_set(first[0])
                self.tree.focus(first[0])
                self.tree.see(first[0])
        else:
            self.status.configure(text=outcome.error_text or "没有找到结果，换个关键词试试")

    def _clear_results(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.candidates.clear()
        self.selected = None
        self.detail = None
        self.use_button.configure(state="disabled")
        self.detail_title.configure(text="选择左侧结果查看详情")
        self.detail_artist.configure(text="")
        self.detail_album.configure(text="")
        self.detail_source.configure(text="")
        self.cover.clear()
        self.lyrics.set_doc(build_doc("", ""), self._mode)

    def _set_mode(self, mode: str):
        self._mode = mode
        self.lyrics.set_doc(self._doc, mode)

    def _on_select(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            return
        candidate = self.candidates.get(selection[0])
        if candidate is None:
            return
        self.selected = candidate
        self.detail = None
        self.use_button.configure(state="disabled", text="加载中…")
        self.detail_title.configure(text=candidate.title)
        self.detail_artist.configure(text=candidate.artist_text or "未知艺术家")
        self.detail_album.configure(text=candidate.album or "未知专辑")
        self.detail_source.configure(
            text=f"{SOURCE_LABELS.get(candidate.source, candidate.source)} · 匹配 {candidate.score * 100:.0f}% · {candidate.duration_text}"
        )
        self.cover.clear()
        self._doc = build_doc("", "")
        self.lyrics.set_doc(self._doc, self._mode)
        self.status.configure(text="正在获取封面和歌词…")
        self._detail_token += 1
        token = self._detail_token

        def work():
            try:
                detail = self.service.fetch_detail(candidate)
                if not detail.lyrics or not detail.translation:
                    self.service.enrich_lyrics(
                        detail, candidate, list(self.candidates.values())
                    )
                if (
                    is_instrumental(detail.title)
                    or is_instrumental(detail.album)
                    or is_instrumental(candidate.title)
                ):
                    detail.instrumental = True
                    detail.lyrics = ""
                    detail.translation = ""
            except Exception as exc:
                detail = SongDetail(
                    source=candidate.source,
                    source_id=candidate.source_id,
                    title=candidate.title,
                    artists=candidate.artists,
                    album=candidate.album,
                    duration=candidate.duration,
                    year=candidate.year,
                    warnings=[f"详情获取失败：{exc}"],
                )
            try:
                self.after(0, lambda: self._on_detail(token, candidate, detail))
            except tk.TclError:
                pass

        threading.Thread(target=work, daemon=True, name="dialog-detail").start()

    def _on_detail(self, token: int, candidate: Candidate, detail: SongDetail):
        if token != self._detail_token or not self.winfo_exists() or self.selected is not candidate:
            return
        self.detail = detail
        if detail.title:
            self.detail_title.configure(text=detail.title)
        self.detail_artist.configure(text=detail.artist_text or candidate.artist_text)
        self.detail_album.configure(text=detail.album or candidate.album or "未知专辑")
        warning = f" · {'；'.join(detail.warnings)}" if detail.warnings else ""
        self.detail_source.configure(
            text=(
                f"{SOURCE_LABELS.get(candidate.source, candidate.source)} · 匹配 {candidate.score * 100:.0f}%"
                f" · 歌词 {len(detail.lyrics)} 字符 · 翻译 {len(detail.translation)} 字符{warning}"
            )
        )
        self.cover.set_image(detail.cover)
        self._doc = build_doc(detail.lyrics, detail.translation)
        self.lyrics.set_doc(self._doc, self._mode)
        self.use_button.configure(state="normal", text="使用此结果")
        if self._doc.is_empty:
            self.status.configure(text="该结果没有歌词，仍可使用标题/作者/专辑信息")
        elif not self._doc.has_translation:
            self.status.configure(text="该结果暂无翻译歌词；可在设置中开启「歌词/翻译缺失时从网易云补全」")
        else:
            self.status.configure(text="歌词已就绪，包含原文与翻译")

    def _copy_lyrics(self):
        if self._doc.is_empty:
            return
        text = self._doc.bilingual_text() if self._mode == "双语" else (
            self._doc.plain_lyrics if self._mode == "原文" else self._doc.plain_translation
        )
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status.configure(text="歌词已复制到剪贴板")

    def _close(self):
        if self.on_close is not None:
            self.on_close()
        self.destroy()

    def _use_selected(self):
        if self.selected is None:
            return
        detail = self.detail
        if detail is None:
            candidate = self.selected
            detail = SongDetail(
                source=candidate.source,
                source_id=candidate.source_id,
                title=candidate.title,
                artists=candidate.artists,
                album=candidate.album,
                duration=candidate.duration,
                year=candidate.year,
            )
        candidate = self.selected
        self.on_apply(detail, candidate, candidate.score)
        self.destroy()
