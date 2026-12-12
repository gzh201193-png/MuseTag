"""「写入全部」前的写入选项对话框。

用户可以决定这次要写哪些字段。取消勾选的字段会保留音频文件里原来的值，
适合原标签正确、只想补封面/歌词的情况，也适合反过来只修正错误的文字标签。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from ..config import Settings
from . import theme as T
from .settings_dialog import center_window, _check
from .widgets import Card, make_button

TEXT_OPTIONS = [
    ("write_title", "标题"),
    ("write_artist", "艺术家"),
    ("write_album", "专辑"),
    ("write_extra", "年份 / 音轨 / 流派"),
]
MEDIA_OPTIONS = [
    ("write_cover", "封面"),
    ("write_lyrics", "歌词（双语 LRC）"),
    ("write_lrc", "同时另存 .lrc"),
]


class WriteOptionsDialog(tk.Toplevel):
    def __init__(self, parent, settings: Settings, count: int):
        super().__init__(parent)
        self.settings = settings
        self.count = count
        self.result: dict[str, bool] | None = None
        self.title("写入选项 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.resizable(True, True)
        # 4K/高缩放或小屏下避免底部“开始写入”被挤出屏幕
        screen_h = self.winfo_screenheight()
        height = min(566, max(430, screen_h - 160))
        center_window(self, parent, 640, height)
        self.minsize(560, 420)
        self._vars: dict[str, tk.BooleanVar] = {}
        self._build()
        T.enable_dark_titlebar(self)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", lambda _event: self._confirm())
        self.focus_set()

    # ------------------------------------------------------------------ UI
    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=28, pady=(22, 10))
        tk.Label(header, text="写入选项", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 18, "bold")).pack(anchor="w")
        tk.Label(
            header,
            text=f"将写入 {self.count} 首歌曲。取消勾选的字段会保留音频文件里原来的内容。",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 9),
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        body = tk.Frame(self, bg=T.BG)
        body.pack(fill="both", expand=True, padx=28)
        card = Card(body)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=22, pady=16)

        self._section(inner, "文字标签")
        tk.Label(
            inner,
            text="原标签写错时勾选这几项，用匹配结果覆盖；想保留手动整理好的标签就取消勾选。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))
        grid = tk.Frame(inner, bg=T.CARD)
        grid.pack(fill="x", pady=(0, 14))
        for index, (key, label) in enumerate(TEXT_OPTIONS):
            var = tk.BooleanVar(value=bool(getattr(self.settings, key, True)))
            self._vars[key] = var
            _check(grid, label, var).grid(row=index // 3, column=index % 3, sticky="w", padx=(0, 18), pady=2)

        self._section(inner, "封面与歌词")
        grid2 = tk.Frame(inner, bg=T.CARD)
        grid2.pack(fill="x", pady=(0, 12))
        for index, (key, label) in enumerate(MEDIA_OPTIONS):
            var = tk.BooleanVar(value=bool(getattr(self.settings, key, True)))
            self._vars[key] = var
            _check(grid2, label, var).grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 18), pady=2)
        tk.Label(
            inner,
            text="「同时另存 .lrc」关闭时，歌词只写进音频标签。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(anchor="w", pady=(0, 10))

        preset = tk.Frame(inner, bg=T.CARD)
        preset.pack(fill="x", pady=(2, 0))
        tk.Label(preset, text="快捷选择", bg=T.CARD, fg=T.MUTED, font=(T.FONT_UI, 8)).pack(side="left", padx=(0, 8))
        make_button(preset, "全部写入", self._preset_all, kind="ghost", padx=10, pady=4, font_size=8).pack(side="left")
        make_button(
            preset, "只写封面和歌词", self._preset_media, kind="ghost", padx=10, pady=4, font_size=8
        ).pack(side="left", padx=(8, 0))
        make_button(
            preset, "只修正文字标签", self._preset_text, kind="ghost", padx=10, pady=4, font_size=8
        ).pack(side="left", padx=(8, 0))

        footer = tk.Frame(self, bg=T.BG)
        footer.pack(fill="x", padx=28, pady=(14, 18))
        make_button(footer, "开始写入", self._confirm, kind="primary").pack(side="right")
        make_button(footer, "取消", self.destroy, kind="secondary").pack(side="right", padx=(0, 8))
        tk.Label(
            footer,
            text="这些选择会记住，下次写入时继续使用。",
            bg=T.BG,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(side="left")

    @staticmethod
    def _section(parent, title: str):
        row = tk.Frame(parent, bg=T.CARD)
        row.pack(fill="x", pady=(4, 6))
        tk.Label(row, text=title, bg=T.CARD, fg=T.ACCENT_DIM, font=(T.FONT_UI, 9, "bold")).pack(side="left")
        line = tk.Frame(row, bg=T.BORDER_SOFT, height=1)
        line.pack(side="left", fill="x", expand=True, padx=(10, 0), pady=(8, 0))

    # ------------------------------------------------------------------ 操作
    def _set_all(self, text: bool, media: bool):
        for key, _label in TEXT_OPTIONS:
            self._vars[key].set(text)
        for key, _label in MEDIA_OPTIONS:
            if key == "write_lrc":
                self._vars[key].set(media and bool(getattr(self.settings, key, False)))
            else:
                self._vars[key].set(media)

    def _preset_all(self):
        self._set_all(True, True)

    def _preset_media(self):
        self._set_all(False, True)

    def _preset_text(self):
        self._set_all(True, False)

    def _confirm(self):
        values = {key: var.get() for key, var in self._vars.items()}
        if not any(values.values()):
            messagebox.showwarning("没有选择任何内容", "至少勾选一项要写入的内容。", parent=self)
            return
        self.result = values
        self.destroy()
