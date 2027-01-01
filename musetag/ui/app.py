"""主窗口：音乐库、文件扫描、自动匹配、标签编辑与写入。"""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..config import Settings, load_settings, save_settings
from ..images import image_mime
from ..lyrics import LyricDoc, build_doc, build_lrc, to_crlf
from ..models import (
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_MATCHED,
    STATUS_NOT_FOUND,
    STATUS_PENDING,
    STATUS_SCANNING,
    STATUS_SEARCHING,
    STATUS_WRITING,
    Candidate,
    SongDetail,
    Track,
    make_track,
)
from ..parser import AUDIO_EXTENSIONS, split_artists
from ..service import MatchResult, MusicService
from ..sources import SOURCE_COLORS, SOURCE_LABELS, SOURCE_ORDER, SOURCE_SHORT
from ..tagging import read_existing, write_tags
from ..version import APP_TITLE, APP_VERSION
from . import theme as T
from .playlist_dialog import PlaylistDialog
from .unmatched_dialog import UnmatchedDialog
from .search_dialog import SearchDialog
from .write_dialog import WriteOptionsDialog
from .settings_dialog import SettingsDialog
from .tutorial_dialog import TutorialDialog
from .widgets import Card, CoverView, LyricsText, Segmented, ToolTip, make_button, make_entry

log = logging.getLogger(__name__)

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
AUDIO_FILETYPES = [
    ("音频文件", "*.mp3 *.flac *.m4a *.mp4 *.ogg *.opus *.wav *.aiff *.aif *.aac *.wma *.ape *.wv"),
    ("所有文件", "*.*"),
]


def _rounded_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, **kwargs):
    points = [
        x1 + radius, y1, x1 + radius, y1, x2 - radius, y1, x2 - radius, y1,
        x2, y1, x2, y1 + radius, x2, y1 + radius, x2, y2 - radius, x2, y2 - radius,
        x2, y2, x2 - radius, y2, x2 - radius, y2, x1 + radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y2 - radius, x1, y1 + radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class MuseTagApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = load_settings()
        self.service = MusicService(self.settings)
        self.tracks: dict[str, Track] = {}
        self.order: list[str] = []
        self._next_id = 1
        self._current_id: str | None = None
        self._cover_bytes = b""
        self._lyric_doc = LyricDoc()
        self._lyric_mode = "双语"
        self._loading_editor = False
        self._editor_dirty = False
        self._busy = False
        self._cancel_event = threading.Event()
        self._events: queue.Queue = queue.Queue()
        self._batch = {"mode": "", "total": 0, "done": 0, "ok": 0, "failed": 0, "notfound": 0}
        self._error_messages: list[str] = []
        self._write_warnings: list[str] = []
        self._unmatched_dialog = None
        self._search_queue: list[str] = []
        self._search_queue_total = 0
        self._search_queue_index = 0
        self._drag = None
        self._drag_rects: list[tk.Frame] = []
        self._source_chips: dict[str, tk.Label] = {}
        self._buttons_to_disable: list[tk.Widget] = []
        self._build_ui()
        self._apply_geometry()
        self._update_source_chips()
        self._set_editor_enabled(False)
        self._update_counts()
        self._set_status("就绪 · 从文件名解析作者与曲名，搜索后写入标签、封面与双语歌词")
        self._poll_events()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._bind_shortcuts()
        self._bind_drop_files()
        if not self.settings.tutorial_seen and not os.environ.get("MUSETAG_SKIP_TUTORIAL"):
            self.root.after(700, self._show_tutorial)

    # ------------------------------------------------------------------ 构建
    def _build_ui(self):
        T.apply_theme(self.root)
        self.root.title(APP_TITLE)
        self.root.configure(bg=T.BG)
        # 4K/高缩放下屏幕逻辑高度可能只有 720p 左右，固定 1180x820
        # 会把右侧底部的写入按钮顶出屏幕；按实际屏幕收紧最小尺寸。
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        self.root.minsize(
            min(1160, max(900, screen_w - 80)),
            min(760, max(560, screen_h - 140)),
        )
        try:
            png = BASE_DIR / "assets" / "icon.png"
            if png.exists():
                self._icon = tk.PhotoImage(file=str(png))
                self.root.iconphoto(True, self._icon)
        except Exception:
            pass
        try:
            ico = BASE_DIR / "assets" / "icon.ico"
            if ico.exists():
                self.root.iconbitmap(default=str(ico))
        except Exception:
            pass

        self._build_header()
        self._build_statusbar()
        body = tk.Frame(self.root, bg=T.BG)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 8))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0, minsize=440)
        self._build_library(body)
        self._build_inspector(body)
        self._build_context_menu()
        T.enable_dark_titlebar(self.root)

    def _build_header(self):
        header = tk.Frame(self.root, bg=T.BG)
        header.pack(fill="x", padx=24, pady=(15, 10))
        logo = tk.Canvas(header, width=42, height=42, bg=T.BG, highlightthickness=0)
        logo.pack(side="left")
        _rounded_rect(logo, 1, 1, 41, 41, 12, fill=T.ACCENT, outline="")
        logo.create_text(21, 20, text="♫", fill="#FFFFFF", font=(T.FONT_UI, 22, "bold"))
        brand = tk.Frame(header, bg=T.BG)
        brand.pack(side="left", padx=(12, 0))
        tk.Label(brand, text="MuseTag", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 19, "bold")).pack(anchor="w")
        tk.Label(
            brand,
            text="音乐标签工坊 · 从文件名出发，写回标题 / 艺术家 / 专辑 / 封面 / 双语歌词",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 8),
        ).pack(anchor="w", pady=(1, 0))

        right = tk.Frame(header, bg=T.BG)
        right.pack(side="right")
        chips = tk.Frame(right, bg=T.BG)
        chips.pack(side="left", padx=(0, 12))
        for key in SOURCE_ORDER:
            label = tk.Label(
                chips,
                text=f"● {SOURCE_SHORT.get(key, key)}",
                bg=T.BG,
                fg=T.MUTED,
                font=(T.FONT_UI, 8),
                cursor="hand2",
            )
            label.pack(side="left", padx=(0, 8))
            label.bind("<Button-1>", lambda _event: self._open_settings())
            self._source_chips[key] = label
        self.btn_settings = make_button(right, "⚙ 设置", self._open_settings, kind="ghost", padx=12, pady=6)
        self.btn_settings.pack(side="right")
        self.btn_playlist = make_button(
            right, "☁ 歌单同步", self._open_playlist, kind="ghost", padx=12, pady=6
        )
        self.btn_playlist.pack(side="right", padx=(0, 6))

    def _build_library(self, body):
        card = Card(body)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.library_card = card

        top = tk.Frame(card, bg=T.CARD)
        top.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(top, text="音乐库", bg=T.CARD, fg=T.TEXT, font=(T.FONT_UI, 12, "bold")).pack(side="left")
        self.count_label = tk.Label(top, text="0 首", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8))
        self.count_label.pack(side="left", padx=8, pady=(3, 0))

        actions = tk.Frame(top, bg=T.CARD)
        actions.pack(side="right")
        self.btn_add = make_button(actions, "＋ 添加文件", self._add_files, kind="primary", padx=10, pady=5, font_size=8)
        self.btn_add.pack(side="left")
        self.btn_add_folder = make_button(
            actions, "＋ 文件夹", self._add_folder, kind="secondary", padx=9, pady=5, font_size=8
        )
        self.btn_add_folder.pack(side="left", padx=(6, 0))
        self.btn_remove = make_button(actions, "移除", self._remove_selected, kind="ghost", padx=8, pady=5, font_size=8)
        self.btn_remove.pack(side="left", padx=(6, 0))
        self.btn_clear = make_button(actions, "清空", self._clear_library, kind="ghost", padx=8, pady=5, font_size=8)
        self.btn_clear.pack(side="left", padx=(4, 0))
        self.btn_auto = make_button(actions, "⚡ 自动匹配", self._auto_match, kind="primary", padx=10, pady=5, font_size=8)
        self.btn_auto.pack(side="left", padx=(12, 0))
        self.btn_write_all = make_button(
            actions, "写入全部", self._write_all, kind="secondary", padx=9, pady=5, font_size=8
        )
        self.btn_write_all.pack(side="left", padx=(6, 0))
        ToolTip(self.btn_auto, "自动匹配所有未完成的歌曲；选中多首时只匹配选中的（Ctrl/Shift 可多选）")
        ToolTip(self.btn_write_all, "把所有已匹配的歌曲写入标签")

        filter_row = tk.Frame(card, bg=T.CARD)
        filter_row.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(filter_row, text="筛选", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8)).pack(side="left", padx=(0, 6))
        self.filter_var = tk.StringVar()
        self.filter_entry = make_entry(filter_row, self.filter_var, font_size=9)
        self.filter_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.filter_var.trace_add("write", lambda *_args: self._rebuild_tree())
        self.btn_unmatched = make_button(
            filter_row, "待匹配 0", self._open_unmatched, kind="ghost", padx=8, pady=4, font_size=8
        )
        self.btn_unmatched.pack(side="left", padx=(8, 0))
        tk.Label(
            filter_row, text="Ctrl+F", bg=T.CARD, fg=T.MUTED_DARK, font=(T.FONT_UI, 7)
        ).pack(side="left", padx=(8, 0))

        tree_frame = tk.Frame(card, bg=T.CARD)
        tree_frame.pack(fill="both", expand=True, padx=14, pady=(0, 4))
        columns = ("status", "file", "title", "artist", "album", "duration", "source")
        self.tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            style="Tracks.Treeview",
            selectmode="extended",
        )
        headings = {
            "status": "状态",
            "file": "文件名",
            "title": "标题",
            "artist": "艺术家",
            "album": "专辑",
            "duration": "时长",
            "source": "音源",
        }
        widths = {"status": 76, "file": 220, "title": 180, "artist": 145, "album": 180, "duration": 54, "source": 76}
        for key in columns:
            self.tree.heading(
                key,
                text=headings[key],
                anchor="w" if key in ("file", "title", "artist") else "center",
            )
            self.tree.column(
                key,
                width=widths[key],
                minwidth=48,
                anchor="w" if key in ("file", "title", "artist", "album") else "center",
                stretch=key in ("file", "title", "artist", "album"),
            )
        self.tree.tag_configure("pending", foreground=T.MUTED)
        self.tree.tag_configure("scanning", foreground=T.BLUE)
        self.tree.tag_configure("searching", foreground=T.BLUE)
        self.tree.tag_configure("matched", foreground="#CFC8FF")
        self.tree.tag_configure("writing", foreground=T.ORANGE)
        self.tree.tag_configure("done", foreground="#9FE3C9")
        self.tree.tag_configure("error", foreground=T.RED)
        self.tree.tag_configure("not_found", foreground=T.MUTED_DARK)
        self.tree.tag_configure("skipped", foreground=T.MUTED_DARK)
        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<ButtonPress-3>", self._on_tree_right_press)
        self.tree.bind("<B3-Motion>", self._on_tree_right_motion)
        self.tree.bind("<ButtonRelease-3>", self._on_tree_right_release)
        self._tree_frame = tree_frame

        self.empty_label = tk.Label(
            tree_frame,
            text="还没有添加音乐\n\n点击「＋ 添加文件」或「＋ 文件夹」开始\n搜索只使用文件名；已有专辑仅用于校验\n也可以直接把文件或文件夹拖进窗口",
            bg=T.CARD,
            fg=T.MUTED,
            font=(T.FONT_UI, 10),
            justify="center",
        )
        self.empty_label.place(relx=0.5, rely=0.43, anchor="center")

        bottom = tk.Frame(card, bg=T.CARD)
        bottom.pack(fill="x", padx=14, pady=(0, 11))
        self.progress = ttk.Progressbar(bottom, mode="determinate", maximum=100, length=150)
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.progress_label = tk.Label(bottom, text="", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8))
        self.progress_label.pack(side="left", padx=(0, 8))
        self.btn_stop = make_button(bottom, "停止", self._stop_batch, kind="danger", padx=10, pady=4, font_size=8)

    def _build_inspector(self, body):
        card = Card(body)
        card.grid(row=0, column=1, sticky="nsew")
        self.inspector_card = card
        inner = tk.Frame(card, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=16, pady=13)

        top = tk.Frame(inner, bg=T.CARD)
        top.pack(fill="x")
        self.cover = CoverView(top, size=108)
        self.cover.pack(side="left")
        info = tk.Frame(top, bg=T.CARD)
        info.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.file_label = tk.Label(
            info,
            text="未选择歌曲",
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_UI, 10, "bold"),
            wraplength=255,
            justify="left",
            anchor="w",
        )
        self.file_label.pack(fill="x", anchor="w")
        self.meta_line = tk.Label(
            info, text="从左侧列表选择一首歌曲开始", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8),
            wraplength=255, justify="left", anchor="w",
        )
        self.meta_line.pack(fill="x", anchor="w", pady=(4, 0))
        self.existing_label = tk.Label(
            info, text="", bg=T.CARD, fg=T.MUTED_DARK, font=(T.FONT_UI, 7),
            wraplength=255, justify="left", anchor="w",
        )
        self.existing_label.pack(fill="x", anchor="w", pady=(2, 0))
        self.match_label = tk.Label(
            info, text="", bg=T.CARD, fg=T.ACCENT_DIM, font=(T.FONT_UI, 8, "bold"),
            wraplength=255, justify="left", anchor="w",
        )
        self.match_label.pack(fill="x", anchor="w", pady=(6, 0))
        cover_buttons = tk.Frame(info, bg=T.CARD)
        cover_buttons.pack(fill="x", pady=(7, 0))
        self.btn_change_cover = make_button(
            cover_buttons, "换封面", self._choose_cover, kind="ghost", padx=8, pady=3, font_size=7
        )
        self.btn_change_cover.pack(side="left")
        self.btn_search_track = make_button(
            cover_buttons, "在线搜索", self._search_current, kind="secondary", padx=8, pady=3, font_size=7
        )
        self.btn_search_track.pack(side="left", padx=(5, 0))
        ToolTip(
            self.btn_search_track,
            "搜索选中的歌曲；多选会依次打开搜索窗口，应用后自动下一首；列表里右键拖动可框选",
        )

        separator = tk.Frame(inner, bg=T.BORDER_SOFT, height=1)
        separator.pack(fill="x", pady=(11, 9))

        fields = tk.Frame(inner, bg=T.CARD)
        fields.pack(fill="x")
        fields.grid_columnconfigure(0, weight=1)
        fields.grid_columnconfigure(1, weight=1)
        fields.grid_columnconfigure(2, weight=1)
        self.title_var = tk.StringVar()
        self.artist_var = tk.StringVar()
        self.album_var = tk.StringVar()
        self.year_var = tk.StringVar()
        self.track_var = tk.StringVar()
        self.genre_var = tk.StringVar()
        self.entries: list[tk.Entry] = []
        self.entries.append(self._field(fields, "标题", self.title_var, 0, 0, 3, font_size=10))
        self.entries.append(self._field(fields, "艺术家（多个用、分隔）", self.artist_var, 1, 0, 3))
        self.entries.append(self._field(fields, "专辑", self.album_var, 2, 0, 3))
        self.entries.append(self._field(fields, "年份", self.year_var, 3, 0, 1))
        self.entries.append(self._field(fields, "音轨", self.track_var, 3, 1, 1))
        self.entries.append(self._field(fields, "流派", self.genre_var, 3, 2, 1))
        for entry in self.entries:
            entry.bind("<KeyRelease>", lambda _event: setattr(self, "_editor_dirty", True))

        lyric_header = tk.Frame(inner, bg=T.CARD)
        lyric_header.pack(fill="x", pady=(2, 5))
        tk.Label(lyric_header, text="歌词", bg=T.CARD, fg=T.TEXT, font=(T.FONT_UI, 10, "bold")).pack(side="left")
        self.mode_switch = Segmented(lyric_header, ["双语", "原文", "翻译"], command=self._set_lyric_mode, value="双语")
        self.mode_switch.pack(side="left", padx=(10, 0))
        self.btn_copy_lyrics = tk.Button(
            lyric_header,
            text="复制",
            command=self._copy_lyrics,
            bg=T.CARD,
            fg=T.MUTED,
            activebackground=T.CARD_2,
            activeforeground=T.TEXT,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            font=(T.FONT_UI, 8),
        )
        self.btn_copy_lyrics.pack(side="right")

        self.lyrics = LyricsText(inner, height=6)
        self.lyrics.pack(fill="both", expand=True)

        write_row = tk.Frame(inner, bg=T.CARD)
        write_row.pack(fill="x", pady=(7, 0))
        tk.Label(
            write_row, text="写入", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 7)
        ).pack(side="left", padx=(0, 2))
        self.var_write_cover = tk.BooleanVar(value=self.settings.write_cover)
        self.var_write_lyrics = tk.BooleanVar(value=self.settings.write_lyrics)
        self.var_write_lrc = tk.BooleanVar(value=self.settings.write_lrc)
        self.chk_write_cover = self._write_check(write_row, "封面", self.var_write_cover, "write_cover")
        self.chk_write_lyrics = self._write_check(write_row, "歌词", self.var_write_lyrics, "write_lyrics")
        self.chk_write_lrc = self._write_check(write_row, "另存 .lrc", self.var_write_lrc, "write_lrc")
        for check in (self.chk_write_cover, self.chk_write_lyrics, self.chk_write_lrc):
            check.pack(side="left", padx=(0, 7))

        actions = tk.Frame(inner, bg=T.CARD)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.btn_apply = make_button(actions, "应用标签到当前文件", self._apply_current, kind="primary", font_size=10)
        self.btn_apply.pack(fill="x")
        row2 = tk.Frame(inner, bg=T.CARD)
        row2.pack(side="bottom", fill="x", pady=(6, 0))
        self.btn_save_lrc = make_button(row2, "导出当前 LRC", self._save_lrc_current, kind="secondary", pady=5, font_size=8)
        self.btn_save_lrc.pack(side="left", fill="x", expand=True)
        self.btn_rematch = make_button(row2, "重新匹配", self._auto_match_current, kind="ghost", pady=5, font_size=8)
        self.btn_rematch.pack(side="left", fill="x", expand=True, padx=(6, 0))

        self._buttons_to_disable = [
            self.btn_add, self.btn_add_folder, self.btn_remove, self.btn_clear,
            self.btn_auto, self.btn_write_all, self.btn_settings, self.btn_playlist, self.btn_search_track,
            self.btn_apply, self.btn_save_lrc, self.btn_rematch, self.btn_change_cover, self.btn_unmatched,
            self.btn_status_write, self.btn_status_write_all,
            self.chk_write_cover, self.chk_write_lyrics, self.chk_write_lrc,
        ]

    @staticmethod
    def _field(parent, label, variable, row, column, colspan, font_size=9):
        wrapper = tk.Frame(parent, bg=T.CARD)
        wrapper.grid(row=row, column=column, columnspan=colspan, sticky="ew", padx=(0, 6), pady=(0, 5))
        tk.Label(wrapper, text=label, bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 7)).pack(anchor="w")
        entry = make_entry(wrapper, variable, font_size=font_size)
        entry.pack(fill="x", ipady=4, pady=(3, 0))
        return entry

    def _write_check(self, parent, text, variable, key):
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            command=lambda k=key, v=variable: self._toggle_write_option(k, v),
            bg=T.CARD,
            fg=T.TEXT_SOFT,
            activebackground=T.CARD,
            activeforeground=T.TEXT,
            selectcolor=T.FIELD,
            bd=0,
            highlightthickness=0,
            font=(T.FONT_UI, 8),
            cursor="hand2",
            padx=0,
            pady=0,
        )

    def _toggle_write_option(self, key: str, variable: tk.BooleanVar):
        """主界面的写入开关：立刻生效并写回配置。"""
        setattr(self.settings, key, bool(variable.get()))
        if not save_settings(self.settings):
            self._set_status("设置没有保存成功，请检查配置目录是否可写")
            return
        if key == "write_lrc":
            if variable.get():
                self._set_status("已开启：写入时会在歌曲旁额外生成同名 .lrc 歌词文件")
            else:
                self._set_status("已关闭：歌词只写入音频标签，不再生成 .lrc 文件")
        elif key == "write_lyrics":
            self._set_status("写歌词：已开启" if variable.get() else "写歌词：已关闭")
        elif key == "write_cover":
            self._set_status("写封面：已开启" if variable.get() else "写封面：已关闭")
        log.info("写入选项 %s=%s", key, variable.get())

    def _sync_write_options(self):
        self.var_write_cover.set(self.settings.write_cover)
        self.var_write_lyrics.set(self.settings.write_lyrics)
        self.var_write_lrc.set(self.settings.write_lrc)

    def _build_statusbar(self):
        bar = tk.Frame(self.root, bg=T.BG_SOFT, height=36)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.status_var = tk.StringVar(value="")
        tk.Label(
            bar, textvariable=self.status_var, bg=T.BG_SOFT, fg=T.MUTED, font=(T.FONT_UI, 8),
            anchor="w", padx=24,
        ).pack(side="left", fill="x", expand=True)
        self.stats_var = tk.StringVar(value="")
        tk.Label(
            bar, textvariable=self.stats_var, bg=T.BG_SOFT, fg=T.MUTED_DARK, font=(T.FONT_UI, 8),
            anchor="e", padx=12,
        ).pack(side="right")
        # 状态栏常驻按钮：4K/低逻辑高度下，右侧编辑区底部按钮可能不可见，
        # 这里始终保留一键写入入口。
        self.btn_status_write_all = make_button(
            bar, "写入全部", self._write_all, kind="secondary", padx=9, pady=2, font_size=8
        )
        self.btn_status_write_all.pack(side="right", padx=(6, 4))
        self.btn_status_write = make_button(
            bar, "写入当前", self._apply_current, kind="primary", padx=9, pady=2, font_size=8
        )
        self.btn_status_write.pack(side="right", padx=(0, 4))

    def _build_context_menu(self):
        self.menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=T.CARD_2,
            fg=T.TEXT,
            activebackground=T.ACCENT_BG,
            activeforeground=T.TEXT,
            bd=0,
            font=(T.FONT_UI, 9),
        )
        self.menu.add_command(label="在线搜索选中…", command=self._search_current)
        self.menu.add_command(label="自动匹配选中的歌曲", command=self._auto_match_current)
        self.menu.add_command(label="写入选中的歌曲", command=self._write_selected)
        self.menu.add_command(label="导出当前歌曲的 LRC 文件", command=self._save_lrc_current)
        self.menu.add_separator()
        self.menu.add_command(label="打开文件所在位置", command=self._open_in_explorer)
        self.menu.add_command(label="从列表移除", command=self._remove_selected)

    # ------------------------------------------------------------------ 状态
    def _set_status(self, text: str):
        self.status_var.set(text)
        log.info(text)

    def _update_counts(self):
        total = len(self.order)
        matched = sum(1 for tid in self.order if self.tracks[tid].status == STATUS_MATCHED)
        done = sum(1 for tid in self.order if self.tracks[tid].status == STATUS_DONE)
        visible = len(self.tree.get_children())
        if total == 0:
            text = "共 0 首"
        elif visible != total:
            text = f"共 {total} 首 · 显示 {visible} · 已匹配 {matched} · 已写入 {done}"
        else:
            text = f"共 {total} 首 · 已匹配 {matched} · 已写入 {done}"
        self.count_label.configure(text=f"{total} 首")
        unmatched = sum(
            1 for tid in self.order
            if self.tracks[tid].status in (STATUS_PENDING, STATUS_NOT_FOUND, STATUS_ERROR)
        )
        try:
            self.btn_unmatched.configure(
                text=f"待匹配 {unmatched}", state="normal" if unmatched else "disabled"
            )
        except tk.TclError:
            pass
        self.stats_var.set(text + (f" · 待处理 {unmatched}" if unmatched and (matched or done) else ""))

    def _set_progress(self, done: int, total: int, text: str = ""):
        if total <= 0:
            self.progress.configure(value=0)
        else:
            self.progress.configure(value=max(0, min(100, done * 100 / total)))
        self.progress_label.configure(text=text)

    def _set_busy(self, busy: bool, cancellable: bool = True):
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in self._buttons_to_disable:
            try:
                button.configure(state=state)
            except tk.TclError:
                pass
        if busy and cancellable:
            self.btn_stop.pack(side="right")
        else:
            self.btn_stop.pack_forget()
        if not busy:
            self._update_editor_buttons()

    def _update_editor_buttons(self):
        enabled = self._current_id is not None and not self._busy
        for button in (self.btn_apply, self.btn_save_lrc, self.btn_change_cover, self.btn_search_track, self.btn_rematch, self.btn_status_write):
            button.configure(state="normal" if enabled else "disabled")
        for entry in self.entries:
            entry.configure(state="normal" if (self._current_id is not None and not self._busy) else "disabled")

    def _update_source_chips(self):
        for key, label in self._source_chips.items():
            enabled = self.settings.is_enabled(key)
            label.configure(fg=SOURCE_COLORS.get(key, T.MUTED) if enabled else T.MUTED_DARK)

    # ------------------------------------------------------------------ 文件
    def _add_files(self):
        if self._busy:
            return
        initial = self.settings.last_dir if Path(self.settings.last_dir).exists() else str(Path.home())
        paths = filedialog.askopenfilenames(parent=self.root, title="选择音乐文件", initialdir=initial, filetypes=AUDIO_FILETYPES)
        if paths:
            self.settings.last_dir = str(Path(paths[0]).parent)
            self._add_paths([Path(path) for path in paths])

    def _add_folder(self):
        if self._busy:
            return
        initial = self.settings.last_dir if Path(self.settings.last_dir).exists() else str(Path.home())
        folder = filedialog.askdirectory(parent=self.root, title="选择音乐文件夹", initialdir=initial)
        if not folder:
            return
        self.settings.last_dir = folder
        found: list[Path] = []
        for root_dir, dirs, files in os.walk(folder):
            dirs[:] = [
                name for name in dirs
                if not name.startswith(".") and name not in ("$RECYCLE.BIN", "System Volume Information")
            ]
            for name in files:
                path = Path(root_dir) / name
                if path.suffix.lower() in AUDIO_EXTENSIONS:
                    found.append(path)
            if len(found) >= 3000:
                break
        if not found:
            messagebox.showinfo("没有音频文件", "所选文件夹中没有找到支持的音频文件。", parent=self.root)
            return
        if len(found) >= 3000:
            messagebox.showwarning("数量较多", "一次最多添加 3000 个文件，已截取前 3000 个。", parent=self.root)
            found = found[:3000]
        self._add_paths(sorted(found))

    def _add_paths(self, paths: list[Path]):
        existing = {str(track.path.resolve()).casefold() for track in self.tracks.values()}
        added: list[str] = []
        skipped = 0
        for path in paths:
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if not resolved.exists() or not resolved.is_file():
                continue
            if resolved.suffix.lower() not in AUDIO_EXTENSIONS:
                skipped += 1
                continue
            key = str(resolved).casefold()
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            from ..parser import parse_filename

            parsed = parse_filename(resolved.name)
            track_id = f"t{self._next_id}"
            self._next_id += 1
            track = make_track(track_id, resolved, parsed)
            track.status = STATUS_SCANNING
            self.tracks[track_id] = track
            self.order.append(track_id)
            self.tree.insert("", "end", iid=track_id, values=self._row_values(track), tags=(track.status,))
            added.append(track_id)
        if added:
            self.empty_label.place_forget()
            self._update_counts()
            self._set_progress(0, len(added), f"正在读取 {len(added)} 个文件…")
            self._set_status(f"已添加 {len(added)} 首歌曲" + (f"，跳过 {skipped} 个" if skipped else ""))
            self._start_scan(added)
            if len(added) == 1:
                self.tree.selection_set(added[0])
                self.tree.focus(added[0])
        elif skipped:
            messagebox.showinfo("没有新增文件", "这些文件已经在列表中，或格式不受支持。", parent=self.root)

    def _start_scan(self, track_ids: list[str]):
        snapshots = [(tid, self.tracks[tid].path) for tid in track_ids if tid in self.tracks]

        def work():
            for index, (tid, path) in enumerate(snapshots, start=1):
                info = read_existing(path)
                self._events.put(("scan", {"track_id": tid, "duration": info.duration, "summary": info.summary, "album": info.album}))
                self._events.put(("scan_progress", {"done": index, "total": len(snapshots)}))
            self._events.put(("scan_done", {"total": len(snapshots)}))

        threading.Thread(target=work, daemon=True, name="scan-audio").start()

    def _row_values(self, track: Track):
        status = f"{track.status_dot} {track.status_label}"
        title = _shorten(track.meta.title or track.parsed.title, 30)
        artist = _shorten(track.meta.artist_text or track.parsed.artist_text, 24)
        album = _shorten(track.meta.album, 26) if track.meta.album else ""
        source = ""
        if track.meta.source and track.status in (STATUS_MATCHED, STATUS_DONE, STATUS_WRITING):
            source = f"{SOURCE_SHORT.get(track.meta.source, track.meta.source)} {track.score * 100:.0f}%"
        return (status, _shorten(track.filename, 34), title, artist, album, track.duration_text, source)

    def _refresh_row(self, track: Track):
        if track.id not in self.tree.get_children():
            if not self._matches_filter(track):
                return
            self.tree.insert("", "end", iid=track.id, values=self._row_values(track), tags=(track.status,))
        else:
            self.tree.item(track.id, values=self._row_values(track), tags=(track.status,))
        self._update_counts()

    def _matches_filter(self, track: Track) -> bool:
        needle = self.filter_var.get().strip().casefold()
        if not needle:
            return True
        haystack = " ".join(
            (
                track.filename,
                track.parsed.title,
                track.parsed.artist_text,
                track.meta.title,
                track.meta.artist_text,
                track.meta.album,
            )
        ).casefold()
        return needle in haystack

    def _rebuild_tree(self):
        selected = set(self.tree.selection())
        current = self._current_id
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for tid in self.order:
            track = self.tracks.get(tid)
            if track and self._matches_filter(track):
                self.tree.insert("", "end", iid=tid, values=self._row_values(track), tags=(track.status,))
        visible = set(self.tree.get_children())
        keep = [tid for tid in selected if tid in visible]
        if keep:
            self.tree.selection_set(keep)
        elif current in visible:
            self.tree.selection_set(current)
        if not self.order:
            self.empty_label.configure(text="还没有添加音乐\n\n点击「＋ 添加文件」或「＋ 文件夹」开始\n搜索只使用文件名；已有专辑仅用于校验\n也可以直接把文件或文件夹拖进窗口")
            self.empty_label.place(relx=0.5, rely=0.43, anchor="center")
        elif not visible:
            self.empty_label.configure(text="没有符合筛选条件的歌曲")
            self.empty_label.place(relx=0.5, rely=0.43, anchor="center")
        else:
            self.empty_label.place_forget()
        self._update_counts()

    # ------------------------------------------------------------------ 选择
    def _on_tree_select(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            self._commit_editor()
            self._current_id = None
            self._set_editor_enabled(False)
            return
        new_id = selection[0]
        if new_id == self._current_id:
            return
        self._commit_editor()
        self._load_editor(new_id)

    def _on_tree_double_click(self, _event=None):
        self._search_current()

    def _on_tree_right_press(self, event):
        self._drag = {
            "x": event.x,
            "y": event.y,
            "dragged": False,
            "base": set(self.tree.selection()) if event.state & 0x0004 else set(),
        }

    def _on_tree_right_motion(self, event):
        drag = self._drag
        if drag is None:
            return
        if not drag["dragged"]:
            if abs(event.x - drag["x"]) < 4 and abs(event.y - drag["y"]) < 4:
                return
            drag["dragged"] = True
            if not drag["base"]:
                self.tree.selection_remove(*self.tree.selection())
            self._ensure_drag_rects()
        width = max(self.tree.winfo_width(), 1)
        height = max(self.tree.winfo_height(), 1)
        # 拖到边缘时自动滚动，方便跨屏选择
        if event.y < 18:
            self.tree.yview_scroll(-1, "units")
        elif event.y > height - 18:
            self.tree.yview_scroll(1, "units")
        x0 = min(max(drag["x"], 0), width)
        y0 = min(max(drag["y"], 0), height)
        x1 = min(max(event.x, 0), width)
        y1 = min(max(event.y, 0), height)
        self._update_drag_rects(x0, y0, x1, y1)
        left, right = min(x0, x1), max(x0, x1)
        top, bottom = min(y0, y1), max(y0, y1)
        selected = set(drag["base"])
        for item in self.tree.get_children():
            bbox = self.tree.bbox(item)
            if not bbox:
                continue
            x, y, w, h = bbox
            if x < right and x + w > left and y < bottom and y + h > top:
                selected.add(item)
        current = set(self.tree.selection())
        if selected != current:
            if selected:
                self.tree.selection_set(*sorted(selected, key=self._tree_sort_key))
            else:
                self.tree.selection_remove(*current)

    def _tree_sort_key(self, track_id: str) -> int:
        try:
            return self.order.index(track_id)
        except ValueError:
            return 10**9

    def _on_tree_right_release(self, event):
        drag = self._drag
        self._drag = None
        self._destroy_drag_rects()
        if drag is not None and drag["dragged"]:
            return
        self._on_tree_right_click(event)

    def _on_tree_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self.tree.focus(row)
            self.menu.tk_popup(event.x_root, event.y_root)

    def _ensure_drag_rects(self):
        if self._drag_rects:
            return
        for _ in range(4):
            frame = tk.Frame(self._tree_frame, bg=T.ACCENT, bd=0, highlightthickness=0)
            frame.place(in_=self.tree, x=0, y=0, width=1, height=2)
            self._drag_rects.append(frame)

    def _update_drag_rects(self, x0: int, y0: int, x1: int, y1: int):
        left, right = min(x0, x1), max(x0, x1)
        top, bottom = min(y0, y1), max(y0, y1)
        if not self._drag_rects:
            return
        top_bar, bottom_bar, left_bar, right_bar = self._drag_rects
        top_bar.place(in_=self.tree, x=left, y=top, width=max(right - left, 1), height=2)
        bottom_bar.place(in_=self.tree, x=left, y=max(bottom - 2, top), width=max(right - left, 1), height=2)
        left_bar.place(in_=self.tree, x=left, y=top, width=2, height=max(bottom - top, 1))
        right_bar.place(in_=self.tree, x=max(right - 2, left), y=top, width=2, height=max(bottom - top, 1))
        for frame in self._drag_rects:
            frame.lift()

    def _destroy_drag_rects(self):
        for frame in self._drag_rects:
            try:
                frame.destroy()
            except tk.TclError:
                pass
        self._drag_rects = []

    def _load_editor(self, track_id: str):
        track = self.tracks.get(track_id)
        if track is None:
            return
        self._current_id = track_id
        self._loading_editor = True
        self.title_var.set(track.meta.title)
        self.artist_var.set(track.meta.artist_text)
        self.album_var.set(track.meta.album)
        self.year_var.set(track.meta.year)
        self.track_var.set(track.meta.track)
        self.genre_var.set(track.meta.genre)
        self.file_label.configure(text=track.filename)
        self._update_editor_context(track)
        self._cover_bytes = track.meta.cover
        self.cover.set_image(self._cover_bytes)
        self._lyric_doc = build_doc(track.meta.lyrics, track.meta.translation)
        self.lyrics.set_doc(self._lyric_doc, self._lyric_mode)
        if track.meta.source:
            label = SOURCE_LABELS.get(track.meta.source, track.meta.source)
            color = SOURCE_COLORS.get(track.meta.source, T.ACCENT_DIM)
            suffix = ""
            metadata_source = (track.detail.extra.get("metadata_source") if track.detail else "") or ""
            if metadata_source and metadata_source != track.meta.source:
                suffix += f" · 封面/歌词来自{SOURCE_LABELS.get(metadata_source, metadata_source)}"
            if track.meta.instrumental:
                suffix += " · 纯音乐"
            elif track.meta.translation:
                suffix += " · 双语歌词"
            elif track.meta.lyrics:
                suffix += " · 原文歌词"
            self.match_label.configure(
                text=f"{label} · 匹配 {track.score * 100:.0f}%{suffix}", fg=color
            )
        else:
            self.match_label.configure(text="尚未匹配 · 可在线搜索", fg=T.MUTED)
        self._set_editor_enabled(True)
        self._loading_editor = False
        self._editor_dirty = False

    def _update_editor_context(self, track: Track):
        parts = [track.duration_text, track.size_text]
        if track.extension:
            parts.append(track.extension.lstrip(".").upper())
        if track.parsed.had_separator:
            parts.append("文件名解析：作者 / 曲名")
        else:
            parts.append("文件名无分隔符，仅按曲名搜索")
        if track.meta.instrumental:
            parts.append("纯音乐：不写入歌词")
        self.meta_line.configure(text=" · ".join(parts))
        if track.existing_summary:
            self.existing_label.configure(text="原标签：" + track.existing_summary[:80])
        else:
            self.existing_label.configure(text="")

    def _set_editor_enabled(self, enabled: bool):
        state = "normal" if (enabled and not self._busy) else "disabled"
        for entry in self.entries:
            entry.configure(state=state)
        for button in (self.btn_apply, self.btn_save_lrc, self.btn_change_cover, self.btn_search_track, self.btn_rematch, self.btn_status_write):
            button.configure(state=state)
        if not enabled:
            self.file_label.configure(text="未选择歌曲")
            self.meta_line.configure(text="从左侧列表选择一首歌曲开始")
            self.existing_label.configure(text="")
            self.match_label.configure(text="")
            self.cover.clear()
            self._lyric_doc = LyricDoc()
            self.lyrics.set_doc(self._lyric_doc, self._lyric_mode)
            self._cover_bytes = b""

    def _commit_editor(self):
        if self._loading_editor or not self._current_id:
            return
        track = self.tracks.get(self._current_id)
        if track is None:
            return
        old = track.meta.copy()
        meta = track.meta
        meta.title = self.title_var.get().strip()
        artist_text = self.artist_var.get().strip()
        meta.artists = split_artists(artist_text)
        if not meta.artists and artist_text:
            meta.artists = [artist_text]
        meta.album = self.album_var.get().strip()
        meta.year = self.year_var.get().strip()
        meta.track = self.track_var.get().strip()
        meta.genre = self.genre_var.get().strip()
        meta.cover = self._cover_bytes
        if meta.cover and not meta.cover_mime:
            meta.cover_mime = image_mime(meta.cover)
        changed = (
            old.title != meta.title
            or old.artists != meta.artists
            or old.album != meta.album
            or old.year != meta.year
            or old.track != meta.track
            or old.genre != meta.genre
            or old.cover != meta.cover
        )
        if changed:
            self._refresh_row(track)
            if track.status == STATUS_DONE:
                track.status = STATUS_MATCHED
                self._refresh_row(track)
        self._editor_dirty = False

    def _choose_cover(self):
        if not self._current_id:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择封面图片",
            filetypes=[("图片", "*.jpg *.jpeg *.png *.webp *.bmp"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            messagebox.showerror("读取失败", f"无法读取图片：{exc}", parent=self.root)
            return
        mime = image_mime(data)
        if not mime:
            messagebox.showerror("不是图片", "选择的文件不是可识别的图片。", parent=self.root)
            return
        self._cover_bytes = data
        self.cover.set_image(data)
        track = self.tracks[self._current_id]
        track.meta.cover = data
        track.meta.cover_mime = mime
        self._editor_dirty = True
        self._set_status(f"已更换封面：{Path(path).name}")

    def _set_lyric_mode(self, mode: str):
        self._lyric_mode = mode
        self.lyrics.set_doc(self._lyric_doc, mode)

    def _copy_lyrics(self):
        if self._lyric_doc.is_empty:
            return
        if self._lyric_mode == "原文":
            text = self._lyric_doc.plain_lyrics
        elif self._lyric_mode == "翻译":
            text = self._lyric_doc.plain_translation
        else:
            text = self._lyric_doc.bilingual_text()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status("歌词已复制到剪贴板")

    # ------------------------------------------------------------------ 匹配
    def _selected_or_current(self) -> list[str]:
        selection = list(self.tree.selection())
        if selection:
            return selection
        return [self._current_id] if self._current_id else []

    def _auto_match_current(self):
        ids = self._selected_or_current()
        if ids:
            self._start_auto_match(ids)

    def _auto_match(self):
        if self._busy:
            return
        selection = list(self.tree.selection())
        if len(selection) > 1:
            # 明确多选时只匹配选中的这些；单选/不选都按“全部待处理”走，
            # 避免上一轮结束后残留的一行选中状态把批量匹配悄悄变成单曲匹配。
            targets = selection
        else:
            targets = [
                tid for tid in self.order
                if self.tracks[tid].status in (STATUS_PENDING, STATUS_ERROR, STATUS_NOT_FOUND)
            ]
            if not targets:
                if any(self.tracks[tid].status == STATUS_DONE for tid in self.order):
                    if not messagebox.askyesno(
                        "全部已处理",
                        f"所有歌曲都已处理。要重新匹配全部 {len(self.order)} 首歌曲吗？\n\n"
                        "只想重匹配某一首时，可以选中多首（Ctrl/Shift）或点右侧「重新匹配」。",
                        parent=self.root,
                    ):
                        return
                    targets = list(self.order)
                else:
                    return
        if len(targets) > 8:
            if not messagebox.askyesno(
                "自动匹配", f"将要匹配 {len(targets)} 首歌曲，可能需要数分钟。是否继续？", parent=self.root
            ):
                return
        self._start_auto_match(targets)

    def _start_auto_match(self, ids: list[str]):
        if self._busy:
            return
        self._commit_editor()
        for tid in ids:
            if tid in self.tracks:
                self.tracks[tid].status = STATUS_SEARCHING
                self._refresh_row(self.tracks[tid])
        snapshots = [self.tracks[tid] for tid in ids if tid in self.tracks]
        if not snapshots:
            return
        workers = max(1, min(self.settings.search_concurrency, len(snapshots)))
        concurrency_text = "单曲 · 多音源并发" if len(snapshots) == 1 else f"并发 {workers}"
        self._set_busy(True)
        self._cancel_event = threading.Event()
        cancel = self._cancel_event
        self._batch = {
            "mode": "match",
            "total": len(snapshots),
            "done": 0,
            "ok": 0,
            "failed": 0,
            "notfound": 0,
            "workers": workers,
            "single": len(snapshots) == 1,
        }
        self._error_messages = []
        self._set_progress(0, len(snapshots), f"0 / {len(snapshots)} · {concurrency_text}")
        self._set_status(f"开始自动匹配 {len(snapshots)} 首歌曲（{concurrency_text}）…")

        def work():
            try:
                for result in self.service.iter_auto_match(snapshots, workers, cancel):
                    self._events.put(("match_result", {"result": result}))
            except Exception as exc:
                log.exception("并发自动匹配异常")
                self._error_messages.append(f"批量匹配异常：{exc}")
            finally:
                # 所有匹配结果（或停止信号）处理完后自动收尾，不依赖用户点停止
                self._events.put(("batch_done", {}))

        threading.Thread(target=work, daemon=True, name="auto-match").start()

    def _handle_match_result(self, result: MatchResult):
        track = self.tracks.get(result.track_id)
        if track is None:
            return
        self._batch["done"] += 1
        if result.candidates:
            track.candidates = result.candidates
        if result.selected:
            track.selected = result.selected
        if result.not_found:
            self._batch["notfound"] += 1
            track.status = STATUS_NOT_FOUND
            track.error = result.error
            if result.meta:
                track.meta = result.meta
            if result.selected:
                track.score = result.selected.score
        else:
            self._batch["ok"] += 1
            track.status = STATUS_MATCHED
            track.error = ""
            track.score = result.selected.score if result.selected else 0.0
            if result.meta:
                track.meta = result.meta
            if result.detail:
                track.detail = result.detail
        self._refresh_row(track)
        if track.id == self._current_id:
            self._load_editor(track.id)
        if result.not_found:
            self._set_status(f"{track.filename}：{result.error or '未找到匹配'}")
        else:
            label = SOURCE_SHORT.get(track.meta.source, track.meta.source)
            self._set_status(f"已匹配：{track.meta.title} · {label} {track.score * 100:.0f}%")
        if result.warnings:
            log.info("匹配提醒 %s：%s", track.filename, "；".join(result.warnings))
        self._set_progress(
            self._batch["done"],
            self._batch["total"],
            (f"{self._batch['done']} / {self._batch['total']} · 单曲 · 多音源并发"
             if self._batch.get("single")
             else f"{self._batch['done']} / {self._batch['total']} · 并发 {self._batch.get('workers', 1)}"),
        )

    # ------------------------------------------------------------------ 写入
    def _apply_current(self):
        if self._busy or not self._current_id:
            return
        self._commit_editor()
        track = self.tracks.get(self._current_id)
        if track is None:
            return
        if not track.meta.title.strip():
            messagebox.showwarning("标题为空", "标题不能为空。", parent=self.root)
            return
        options = self._ask_write_options(1)
        if options is None:
            return
        self._start_write([track.id], options)

    def _write_selected(self):
        if self._busy:
            return
        self._commit_editor()
        selection = list(self.tree.selection())
        targets = [
            tid for tid in selection
            if tid in self.tracks
            and self.tracks[tid].status in (STATUS_MATCHED, STATUS_DONE)
            and self.tracks[tid].meta.title.strip()
        ]
        if not targets:
            messagebox.showinfo(
                "没有可写入的歌曲", "请先匹配选中的歌曲，再使用「写入选中的歌曲」。", parent=self.root
            )
            return
        options = self._ask_write_options(len(targets))
        if options is None:
            return
        self._start_write(targets, options)

    def _write_all(self):
        if self._busy:
            return
        self._commit_editor()
        targets = [
            tid for tid in self.order
            if self.tracks[tid].status in (STATUS_MATCHED, STATUS_DONE) and self.tracks[tid].meta.title.strip()
        ]
        if not targets:
            messagebox.showinfo("没有可写入的歌曲", "请先自动匹配或在线搜索，确认标签后再写入。", parent=self.root)
            return
        options = self._ask_write_options(len(targets))
        if options is None:
            return
        self._start_write(targets, options)

    def _ask_write_options(self, count: int) -> Settings | None:
        """写入全部/写入选中的歌曲之前，让用户选择这次要写哪些字段。"""
        dialog = WriteOptionsDialog(self.root, self.settings, count)
        self.root.wait_window(dialog)
        if not dialog.result:
            return None
        for key, value in dialog.result.items():
            setattr(self.settings, key, bool(value))
        if not save_settings(self.settings):
            self._set_status("写入选项没有保存成功（本次仍会按所选执行）")
        self._sync_write_options()
        return replace(self.settings)

    def _start_write(self, ids: list[str], write_settings: Settings | None = None):
        self._commit_editor()
        snapshots = []
        for tid in ids:
            track = self.tracks.get(tid)
            if track is not None and track.meta.title.strip():
                snapshots.append((tid, track.path, track.meta.copy()))
        if not snapshots:
            return
        self._set_busy(True)
        self._cancel_event = threading.Event()
        cancel = self._cancel_event
        self._batch = {"mode": "write", "total": len(snapshots), "done": 0, "ok": 0, "failed": 0, "notfound": 0}
        self._error_messages = []
        self._write_warnings = []
        for tid, _path, _meta in snapshots:
            if tid in self.tracks:
                self.tracks[tid].status = STATUS_WRITING
                self._refresh_row(self.tracks[tid])
        settings_for_write = write_settings or self.settings
        self._set_progress(0, len(snapshots), f"0 / {len(snapshots)}")
        self._set_status(f"正在写入 {len(snapshots)} 首歌曲…")

        def work():
            for tid, path, meta in snapshots:
                if cancel.is_set():
                    break
                result = write_tags(path, meta, settings_for_write)
                self._events.put(("write_result", {"track_id": tid, "result": result}))
            self._events.put(("batch_done", {}))

        threading.Thread(target=work, daemon=True, name="tag-writer").start()

    def _handle_write_result(self, track_id: str, result):
        track = self.tracks.get(track_id)
        if track is None:
            return
        self._batch["done"] += 1
        if result.ok:
            self._batch["ok"] += 1
            track.status = STATUS_DONE
            track.error = ""
            if result.warnings:
                log.info("写入提醒 %s：%s", track.filename, "；".join(result.warnings))
                self._write_warnings.append(f"{track.filename}：{'；'.join(result.warnings)}")
                self._set_status(f"已写入：{track.filename}（提醒：{result.warnings[0]}）")
            else:
                self._set_status(f"已写入：{track.filename}")
        else:
            self._batch["failed"] += 1
            track.status = STATUS_ERROR
            track.error = result.message
            self._error_messages.append(f"{track.filename}：{result.message}")
            self._set_status(f"写入失败：{track.filename} · {result.message}")
        self._refresh_row(track)
        if track.id == self._current_id:
            self._update_editor_context(track)
        self._set_progress(self._batch["done"], self._batch["total"], f"{self._batch['done']} / {self._batch['total']}")

    def _save_lrc_current(self):
        if not self._current_id:
            return
        self._commit_editor()
        track = self.tracks[self._current_id]
        meta = track.meta
        doc = build_doc(meta.lyrics, meta.translation)
        if doc.is_empty:
            messagebox.showinfo("没有歌词", "当前歌曲没有歌词，请先匹配或在线搜索。", parent=self.root)
            return
        text = build_lrc(
            doc,
            title=meta.title,
            artist=meta.artist_text,
            album=meta.album,
            bilingual=self.settings.lrc_bilingual,
        )
        try:
            lrc_path = track.path.with_suffix(".lrc")
            lrc_path.write_bytes(b"\xef\xbb\xbf" + to_crlf(text).encode("utf-8"))
        except OSError as exc:
            messagebox.showerror("保存失败", f"无法写入 LRC：{exc}", parent=self.root)
            return
        self._set_status(f"LRC 已保存：{lrc_path.name}（{len(doc.lines)} 行）")

    # ------------------------------------------------------------------ 搜索
    def _search_current(self):
        if self._busy:
            return
        self._commit_editor()
        ids = [tid for tid in self.tree.selection() if tid in self.tracks]
        if not ids and self._current_id:
            ids = [self._current_id]
        if not ids:
            return
        ids.sort(key=self._tree_sort_key)
        self._search_queue = ids
        self._search_queue_total = len(ids)
        self._search_queue_index = 0
        self._open_next_search()

    def _open_next_search(self):
        if not self._search_queue:
            if self._search_queue_total > 1:
                self._set_status("手动搜索完成")
            return
        track_id = self._search_queue.pop(0)
        self._search_queue_index += 1
        track = self.tracks.get(track_id)
        if track is None:
            self._open_next_search()
            return
        self.tree.selection_set(track_id)
        self.tree.focus(track_id)
        self.tree.see(track_id)
        self._on_tree_select()
        if self._search_queue_total > 1:
            self._set_status(
                f"手动搜索：第 {self._search_queue_index} / {self._search_queue_total} 首"
                " · 应用后自动下一首，关闭搜索窗口可停止"
            )
        SearchDialog(
            self.root,
            self.service,
            track,
            lambda detail, candidate, score: self._apply_search_result_for(
                track_id, detail, candidate, score
            ),
            on_close=self._stop_search_queue,
        )

    def _stop_search_queue(self):
        if self._search_queue_total > 1:
            self._set_status("已停止手动搜索")
        self._search_queue = []
        self._search_queue_total = 0
        self._search_queue_index = 0

    def _apply_search_result(self, detail: SongDetail, candidate: Candidate, score: float):
        if not self._current_id:
            return
        self._apply_search_result_for(self._current_id, detail, candidate, score)

    def _apply_search_result_for(self, track_id: str, detail: SongDetail, candidate: Candidate, score: float):
        track = self.tracks.get(track_id)
        if track is None:
            return
        self.service.sanitize_detail(detail, track)
        meta = self.service.meta_from_detail(detail, candidate)
        track.meta = meta
        track.detail = detail
        track.selected = candidate
        track.score = score
        track.status = STATUS_MATCHED
        track.error = ""
        self._refresh_row(track)
        self._load_editor(track.id)
        self._set_status(f"已采用搜索结果：{meta.title} · {SOURCE_SHORT.get(candidate.source, candidate.source)} {score * 100:.0f}%")
        if self._search_queue:
            self.root.after(260, self._open_next_search)

    # ------------------------------------------------------------------ 删除
    def _remove_selected(self):
        if self._busy:
            return
        ids = list(self.tree.selection())
        if not ids:
            return
        for tid in ids:
            self.tracks.pop(tid, None)
            self.order = [item for item in self.order if item != tid]
            if tid in self.tree.get_children():
                self.tree.delete(tid)
            if self._current_id == tid:
                self._current_id = None
                self._set_editor_enabled(False)
        self._update_counts()
        if not self.order:
            self.empty_label.place(relx=0.5, rely=0.43, anchor="center")
        remaining = self.tree.get_children()
        if remaining and self._current_id is None:
            self.tree.selection_set(remaining[0])
            self.tree.focus(remaining[0])

    def _clear_library(self):
        if self._busy or not self.order:
            return
        if not messagebox.askyesno("清空列表", f"从列表中移除全部 {len(self.order)} 首歌曲？\n不会删除任何音频文件。", parent=self.root):
            return
        self.tracks.clear()
        self.order.clear()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._current_id = None
        self._set_editor_enabled(False)
        self.empty_label.configure(text="还没有添加音乐\n\n点击「＋ 添加文件」或「＋ 文件夹」开始\n搜索只使用文件名；已有专辑仅用于校验\n也可以直接把文件或文件夹拖进窗口")
        self.empty_label.place(relx=0.5, rely=0.43, anchor="center")
        self._set_progress(0, 0, "")
        self._update_counts()
        self._set_status("列表已清空")

    def _open_in_explorer(self):
        ids = self._selected_or_current()
        if not ids:
            return
        track = self.tracks.get(ids[0])
        if track is None:
            return
        try:
            subprocess.Popen(["explorer", "/select,", str(track.path)])
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self.root)

    # ------------------------------------------------------------------ 批量
    def _stop_batch(self):
        if not self._busy:
            return
        self._cancel_event.set()
        self._set_status("正在停止…（当前请求完成后停止）")
        self.btn_stop.configure(state="disabled")

    def _handle_batch_done(self):
        mode = self._batch.get("mode")
        total = self._batch.get("total", 0)
        done = self._batch.get("done", 0)
        ok = self._batch.get("ok", 0)
        failed = self._batch.get("failed", 0)
        notfound = self._batch.get("notfound", 0)
        # 停止时，未处理的歌曲恢复为可再次操作的状态
        for tid in self.order:
            track = self.tracks.get(tid)
            if track is None:
                continue
            if mode == "match" and track.status == STATUS_SEARCHING:
                track.status = STATUS_PENDING
                self._refresh_row(track)
            elif mode == "write" and track.status == STATUS_WRITING:
                track.status = STATUS_MATCHED
                self._refresh_row(track)
        self._set_busy(False)
        self.btn_stop.configure(state="normal")
        if mode == "match":
            text = f"匹配完成：成功 {ok} 首"
            if notfound:
                text += f"，未找到 {notfound} 首"
            if failed:
                text += f"，失败 {failed} 首"
            if total > done:
                text += f"，已停止（{done}/{total}）"
            text += (" · 单曲 · 多音源并发" if self._batch.get("single")
                     else f" · 并发 {self._batch.get('workers', 1)}")
            self._set_status(text)
            self._set_progress(0, 0, "")
            if any(
                self.tracks[tid].status in (STATUS_PENDING, STATUS_NOT_FOUND, STATUS_ERROR)
                for tid in self.order
            ):
                self.after(350, lambda: self._open_unmatched(auto=True))
        elif mode == "write":
            text = f"写入完成：成功 {ok} 首"
            if failed:
                text += f"，失败 {failed} 首"
            if total > done:
                text += f"，已停止（{done}/{total}）"
            self._set_status(text)
            self._set_progress(0, 0, "")
            if failed and self._error_messages:
                preview = "\n".join(self._error_messages[:6])
                if len(self._error_messages) > 6:
                    preview += f"\n… 还有 {len(self._error_messages) - 6} 个错误"
                messagebox.showwarning("部分文件写入失败", preview, parent=self.root)
            if self._write_warnings:
                preview = "\n".join(self._write_warnings[:6])
                if len(self._write_warnings) > 6:
                    preview += f"\n… 还有 {len(self._write_warnings) - 6} 个提醒"
                messagebox.showinfo(
                    "写入提醒",
                    "以下文件写入了标签，但有些内容没能确认写进音频：\n\n" + preview,
                    parent=self.root,
                )
        else:
            self._set_status("就绪")
            self._set_progress(0, 0, "")
        self._update_counts()
        self._update_editor_buttons()

    # ------------------------------------------------------------------ 事件
    def _poll_events(self):
        try:
            while True:
                kind, payload = self._events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        except Exception:
            log.exception("处理事件失败")
        try:
            self.root.after(80, self._poll_events)
        except tk.TclError:
            pass

    def _handle_event(self, kind: str, payload: dict):
        if kind == "scan":
            track = self.tracks.get(payload["track_id"])
            if track is None:
                return
            track.duration = payload.get("duration", 0.0)
            track.existing_summary = payload.get("summary", "")
            track.existing_album = payload.get("album", "")
            track.album_hint = MusicService._album_hint(track)
            if track.existing_album:
                track.meta.album = track.existing_album
            elif not track.meta.album:
                track.meta.album = track.album_hint
            if track.status == STATUS_SCANNING:
                track.status = STATUS_PENDING
            self._refresh_row(track)
            if track.id == self._current_id:
                self._update_editor_context(track)
        elif kind == "scan_progress":
            self._set_progress(payload["done"], payload["total"], f"读取 {payload['done']} / {payload['total']}")
        elif kind == "scan_done":
            self._set_progress(0, 0, "")
            if self.order:
                self._set_status("文件信息读取完成，可开始自动匹配")
        elif kind == "track_searching":
            track = self.tracks.get(payload["track_id"])
            if track and track.status != STATUS_SEARCHING:
                track.status = STATUS_SEARCHING
                self._refresh_row(track)
        elif kind == "match_result":
            self._handle_match_result(payload["result"])
        elif kind == "write_result":
            self._handle_write_result(payload["track_id"], payload["result"])
        elif kind == "batch_done":
            self._handle_batch_done()

    # ------------------------------------------------------------------ 其它
    def _open_settings(self):
        if self._busy:
            return
        SettingsDialog(
            self.root,
            self.settings,
            on_save=self._on_settings_saved,
            on_show_tutorial=self._show_tutorial,
        )

    def _show_tutorial(self):
        if self._busy:
            return
        TutorialDialog(self.root, on_finish=self._on_tutorial_finished)

    def _on_tutorial_finished(self, seen: bool):
        changed = bool(self.settings.tutorial_seen) != bool(seen)
        self.settings.tutorial_seen = bool(seen)
        if changed:
            if save_settings(self.settings):
                self._set_status("新手教程设置已保存")
            else:
                self._set_status("教程设置没有保存成功，请检查配置目录是否可写")

    def _open_playlist(self):
        if self._busy:
            return
        PlaylistDialog(self.root, self, on_done=self._after_playlist_sync)

    def _after_playlist_sync(self):
        self._open_unmatched(auto=True)

    def _open_unmatched(self, auto: bool = False):
        if self._busy:
            return
        if self._unmatched_dialog is not None:
            try:
                if self._unmatched_dialog.winfo_exists():
                    self._unmatched_dialog.refresh()
                    self._unmatched_dialog.lift()
                    return
            except tk.TclError:
                pass
            self._unmatched_dialog = None
        self._search_queue: list[str] = []
        self._search_queue_total = 0
        self._search_queue_index = 0
        self._drag = None
        self._drag_rects: list[tk.Frame] = []
        has_unmatched = any(
            self.tracks[tid].status in (STATUS_PENDING, STATUS_NOT_FOUND, STATUS_ERROR)
            for tid in self.order
        )
        if not has_unmatched:
            if not auto:
                messagebox.showinfo("没有未匹配歌曲", "当前列表里的歌曲都已经匹配上了。", parent=self.root)
            return

        def closed():
            self._unmatched_dialog = None
        self._search_queue: list[str] = []
        self._search_queue_total = 0
        self._search_queue_index = 0
        self._drag = None
        self._drag_rects: list[tk.Frame] = []

        self._unmatched_dialog = UnmatchedDialog(self.root, self, on_close=closed)

    def _on_settings_saved(self, settings: Settings):
        self.settings = settings
        self.service = MusicService(settings)
        self._sync_write_options()
        self._update_source_chips()
        self._set_status("设置已保存并生效")

    def _apply_geometry(self):
        geometry = self.settings.window_geometry or "1380x900"
        if not re_match_geometry(geometry):
            geometry = "1380x900"
        try:
            self.root.geometry(geometry)
            if self.settings.window_state == "zoomed":
                self.root.state("zoomed")
                return
            self.root.update_idletasks()
            width, height = self.root.winfo_width(), self.root.winfo_height()
            screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            height = min(height, max(560, screen_h - 100))
            width = min(width, max(900, screen_w - 60))
            x = max(20, (screen_w - width) // 2)
            y = max(20, (screen_h - height - 70) // 2)
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            self.root.geometry("1380x900")

    def _bind_drop_files(self):
        """Windows 文件拖拽：使用 TkDnD，把文件/文件夹拖进任意界面区域即可添加。"""
        if not hasattr(self.root, "drop_target_register"):
            return
        try:
            from tkinterdnd2 import DND_FILES

            def register(widget):
                try:
                    widget.drop_target_register(DND_FILES)
                    # 某些 TkDnD 版本首次拖入会因缺少 Enter/Leave 处理而被拒绝，
                    # 这里一并绑定，避免“拖了没反应”。
                    widget.dnd_bind("<<DropEnter>>", self._on_tk_drop_enter)
                    widget.dnd_bind("<<DropLeave>>", self._on_tk_drop_leave)
                    widget.dnd_bind("<<Drop>>", self._on_tk_drop)
                except (tk.TclError, AttributeError):
                    pass
                for child in widget.winfo_children():
                    register(child)

            register(self.root)
            log.info("拖拽目标已注册：根窗口及子控件")
        except Exception as exc:
            log.warning("拖拽初始化失败：%s", exc)

    def _on_tk_drop_enter(self, event):
        return getattr(event, "action", "copy")

    def _on_tk_drop_leave(self, event):
        return None

    def _on_tk_drop(self, event):
        try:
            raw_items = self.root.tk.splitlist(event.data or "")
            paths: list[Path] = []
            for item in raw_items:
                text = str(item)
                if text.startswith("file://"):
                    from urllib.parse import unquote, urlparse
                    from urllib.request import url2pathname

                    text = url2pathname(unquote(urlparse(text).path))
                if text:
                    paths.append(Path(text))
            log.info("收到拖拽文件：%s 个", len(paths))
            self._add_dropped_paths(paths)
        except Exception as exc:
            log.warning("处理拖拽文件失败：%s", exc)
        return getattr(event, "action", "copy")

    def _on_drop_files(self, files):
        # windnd 在 Windows 消息回调中触发；用 after 回到 Tk 主线程再处理。
        paths = [Path(item) for item in (files or []) if item]
        if not paths:
            return
        try:
            self.root.after(0, self._add_dropped_paths, paths)
        except tk.TclError:
            pass

    def _add_dropped_paths(self, paths: list[Path]):
        if self._busy:
            self._set_status("正在处理当前任务，完成后可继续拖入文件")
            return
        found: list[Path] = []
        ignored = 0
        for path in paths:
            try:
                if path.is_dir():
                    for root_dir, dirs, files in os.walk(path):
                        dirs[:] = [
                            name for name in dirs
                            if not name.startswith(".") and name not in ("$RECYCLE.BIN", "System Volume Information")
                        ]
                        for name in files:
                            candidate = Path(root_dir) / name
                            if candidate.suffix.lower() in AUDIO_EXTENSIONS:
                                found.append(candidate)
                        if len(found) >= 3000:
                            break
                elif path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS:
                    found.append(path)
                else:
                    ignored += 1
            except OSError:
                ignored += 1
        if not found:
            messagebox.showinfo("没有音频文件", "拖入的内容里没有找到支持的音频文件。", parent=self.root)
            return
        if len(found) >= 3000:
            messagebox.showwarning("数量较多", "一次最多添加 3000 个文件，已截取前 3000 个。", parent=self.root)
            found = found[:3000]
        self.settings.last_dir = str(found[0].parent)
        self._add_paths(found)
        if ignored and not self._busy:
            self._set_status(f"已添加拖入文件；忽略 {ignored} 个不支持的项目")

    def _bind_shortcuts(self):
        self.root.bind("<Control-o>", lambda _event: self._add_files())
        self.root.bind("<Control-O>", lambda _event: self._add_files())
        self.root.bind("<Control-f>", lambda _event: self._focus_filter())
        self.root.bind("<Control-F>", lambda _event: self._focus_filter())
        self.root.bind("<F5>", lambda _event: self._auto_match())
        self.root.bind("<Control-s>", lambda _event: self._apply_current())
        self.root.bind("<Control-S>", lambda _event: self._apply_current())
        self.root.bind("<Control-s>", lambda _event: self._apply_current())
        self.root.bind("<Delete>", lambda _event: self._remove_selected())
        self.root.bind("<Escape>", lambda _event: self._clear_filter())

    def _focus_filter(self):
        self.filter_entry.focus_set()
        self.filter_entry.selection_range(0, "end")

    def _clear_filter(self):
        if self.filter_var.get():
            self.filter_var.set("")

    def _on_close(self):
        if self._busy:
            if not messagebox.askyesno("任务进行中", "正在匹配或写入，确定退出吗？", parent=self.root):
                return
            self._cancel_event.set()
        try:
            self._commit_editor()
        except Exception:
            pass
        try:
            if self.root.state() == "normal":
                self.settings.window_geometry = self.root.geometry()
                self.settings.window_state = "normal"
            else:
                self.settings.window_state = self.root.state()
            save_settings(self.settings)
        except Exception:
            pass
        self.root.destroy()


def re_match_geometry(geometry: str) -> bool:
    try:
        size, x, y = geometry.replace("+", " +").split(" ")
        width, height = size.split("x")
        return int(width) >= 900 and int(height) >= 600
    except Exception:
        return False


def _shorten(text: str, limit: int) -> str:
    text = (text or "").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"
