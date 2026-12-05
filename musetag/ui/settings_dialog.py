"""设置窗口。"""

from __future__ import annotations

import os
import subprocess
import tkinter as tk
from tkinter import messagebox

from ..config import Settings, config_path, log_dir, save_settings
from ..sources import SOURCE_COLORS, SOURCE_LABELS, SOURCE_ORDER
from ..version import APP_VERSION
from . import theme as T
from .widgets import Card, make_button, make_entry


def center_window(win: tk.Toplevel, parent: tk.Misc, width: int, height: int):
    win.update_idletasks()
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    x = max(0, px + (pw - width) // 2)
    y = max(0, py + (ph - height) // 2)
    win.geometry(f"{width}x{height}+{x}+{y}")


def _check(parent, text, variable, color=T.TEXT_SOFT):
    return tk.Checkbutton(
        parent,
        text=text,
        variable=variable,
        bg=T.CARD,
        fg=color,
        activebackground=T.CARD,
        activeforeground=T.TEXT,
        selectcolor=T.FIELD,
        bd=0,
        highlightthickness=0,
        font=(T.FONT_UI, 9),
        anchor="w",
        cursor="hand2",
        padx=0,
        pady=3,
    )


class SettingsDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        settings: Settings,
        on_save=None,
        on_clear_cache=None,
        on_show_tutorial=None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.on_save = on_save
        self.on_clear_cache = on_clear_cache
        self.on_show_tutorial = on_show_tutorial
        self.title("设置 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.resizable(False, False)
        center_window(self, parent, 620, 812)
        self._build()
        T.enable_dark_titlebar(self)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._save)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.focus_set()

    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=26, pady=(22, 12))
        tk.Label(header, text="设置", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 18, "bold")).pack(anchor="w")
        tk.Label(
            header,
            text="搜索源、匹配阈值与标签写入方式，修改后立即生效",
            bg=T.BG,
            fg=T.MUTED,
            font=(T.FONT_UI, 9),
        ).pack(anchor="w", pady=(3, 0))

        body = tk.Frame(self, bg=T.BG)
        body.pack(fill="both", expand=True, padx=26)
        card = Card(body)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)

        # ---------------------------------------------------------- 搜索源
        self._section(inner, "搜索源")
        source_row = tk.Frame(inner, bg=T.CARD)
        source_row.pack(fill="x", pady=(2, 12))
        self.source_vars: dict[str, tk.BooleanVar] = {}
        for index, key in enumerate(SOURCE_ORDER):
            var = tk.BooleanVar(value=key in self.settings.enabled_sources)
            self.source_vars[key] = var
            box = tk.Frame(source_row, bg=T.CARD)
            box.grid(row=index // 3, column=index % 3, sticky="w", padx=(0, 14), pady=2)
            dot = tk.Canvas(box, width=10, height=10, bg=T.CARD, highlightthickness=0)
            dot.create_oval(2, 2, 9, 9, fill=SOURCE_COLORS.get(key, T.MUTED), outline="")
            dot.pack(side="left", padx=(0, 6))
            _check(box, SOURCE_LABELS.get(key, key), var, color=T.TEXT_SOFT).pack(side="left")

        # ---------------------------------------------------------- 匹配
        self._section(inner, "自动匹配")
        threshold_row = tk.Frame(inner, bg=T.CARD)
        threshold_row.pack(fill="x", pady=(0, 4))
        tk.Label(threshold_row, text="匹配阈值", bg=T.CARD, fg=T.TEXT_SOFT, font=(T.FONT_UI, 9)).pack(side="left")
        self.threshold_var = tk.DoubleVar(value=round(self.settings.threshold * 100))
        self.threshold_label = tk.Label(
            threshold_row,
            text=f"{self.threshold_var.get():.0f}%",
            bg=T.CARD,
            fg=T.ACCENT_DIM,
            font=(T.FONT_UI, 9, "bold"),
            width=5,
            anchor="e",
        )
        self.threshold_label.pack(side="right")
        scale = tk.Scale(
            inner,
            from_=30,
            to=98,
            orient="horizontal",
            variable=self.threshold_var,
            command=self._on_threshold,
            bg=T.CARD,
            fg=T.MUTED,
            troughcolor=T.CARD_2,
            activebackground=T.ACCENT,
            highlightthickness=0,
            bd=0,
            sliderrelief="flat",
            sliderlength=18,
            showvalue=0,
            length=520,
        )
        scale.pack(fill="x", pady=(0, 4))
        tk.Label(
            inner,
            text="低于阈值的结果不会自动选中，仍可在「在线搜索」中手动使用。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(anchor="w", pady=(0, 8))

        concurrency_row = tk.Frame(inner, bg=T.CARD)
        concurrency_row.pack(fill="x", pady=(0, 4))
        tk.Label(
            concurrency_row,
            text="并发匹配",
            bg=T.CARD,
            fg=T.TEXT_SOFT,
            font=(T.FONT_UI, 9),
        ).pack(side="left")
        self.concurrency_var = tk.StringVar(value=str(self.settings.search_concurrency))
        spinbox = tk.Spinbox(
            concurrency_row,
            from_=1,
            to=32,
            width=4,
            textvariable=self.concurrency_var,
            bg=T.FIELD,
            fg=T.TEXT,
            insertbackground=T.ACCENT_DIM,
            buttonbackground=T.CARD_2,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=T.BORDER,
            highlightcolor=T.ACCENT,
            font=(T.FONT_UI, 9),
            justify="center",
        )
        spinbox.pack(side="left", padx=(8, 8))
        tk.Label(
            concurrency_row,
            text="首歌曲同时搜索（每首歌内部还会并发查询多个音源）",
            bg=T.CARD,
            fg=T.MUTED,
            font=(T.FONT_UI, 8),
        ).pack(side="left")
        tk.Label(
            inner,
            text="建议 2–8；最高 32。设得太高容易触发平台限流，反而变慢。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(anchor="w", pady=(0, 12))

        # ---------------------------------------------------------- 写入
        self._section(inner, "标签与文件")
        tk.Label(
            inner,
            text="歌词默认直接写进音频标签，播放器打开歌曲就能读到；只有勾选「额外另存 .lrc」才会在歌曲旁再生成歌词文件。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(0, 4))
        self.var_cover = tk.BooleanVar(value=self.settings.write_cover)
        self.var_lyrics = tk.BooleanVar(value=self.settings.write_lyrics)
        self.var_embed_translation = tk.BooleanVar(value=self.settings.lyrics_embed_translation)
        self.var_lrc = tk.BooleanVar(value=self.settings.write_lrc)
        self.var_bilingual = tk.BooleanVar(value=self.settings.lrc_bilingual)
        self.var_cover_file = tk.BooleanVar(value=self.settings.write_cover_file)
        self.var_safe = tk.BooleanVar(value=self.settings.safe_write)
        self.var_translate = tk.BooleanVar(value=self.settings.translation_fallback)
        self.var_enrich_any = tk.BooleanVar(value=self.settings.enrich_any_source)
        self.var_machine = tk.BooleanVar(value=self.settings.machine_translation)
        self.var_skip_instrumental = tk.BooleanVar(value=self.settings.skip_instrumental_lyrics)
        self.var_compress = tk.BooleanVar(value=self.settings.compress_cover)

        checks = [
            ("写入封面到音频标签", self.var_cover),
            ("歌词写入音频标签（推荐）", self.var_lyrics),
            ("内嵌歌词带译文（双语 LRC）", self.var_embed_translation),
            ("额外另存 .lrc 歌词文件", self.var_lrc),
            ("LRC 使用双语（原文后紧跟译文）", self.var_bilingual),
            ("歌词/翻译缺失时从网易云补全", self.var_translate),
            ("缺失歌词/封面时用未启用的音源补全", self.var_enrich_any),
            ("小语种无翻译时机器翻译", self.var_machine),
            ("纯音乐/伴奏写占位歌词", self.var_skip_instrumental),
            ("另存封面图片（一般不需要）", self.var_cover_file),
            ("安全写入（先写临时副本，成功后再替换）", self.var_safe),
            ("压缩封面（JPEG，限制边长）", self.var_compress),
        ]
        grid = tk.Frame(inner, bg=T.CARD)
        grid.pack(fill="x", pady=(0, 10))
        for index, (text, var) in enumerate(checks):
            widget = _check(grid, text, var)
            widget.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 16), pady=1)

        # ---------------------------------------------------------- 网络
        self._section(inner, "网络")
        net_row = tk.Frame(inner, bg=T.CARD)
        net_row.pack(fill="x", pady=(0, 4))
        tk.Label(net_row, text="代理", bg=T.CARD, fg=T.TEXT_SOFT, font=(T.FONT_UI, 9), width=8, anchor="w").pack(side="left")
        self.proxy_var = tk.StringVar(value=self.settings.proxy)
        make_entry(net_row, self.proxy_var, font_size=9).pack(side="left", fill="x", expand=True)
        tk.Label(
            inner,
            text="例如 http://127.0.0.1:7890；留空表示直连。修改代理后新的请求立即使用。",
            bg=T.CARD,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(anchor="w", pady=(0, 8))

        # ---------------------------------------------------------- 底部
        footer = tk.Frame(self, bg=T.BG)
        footer.pack(fill="x", padx=26, pady=(14, 20))
        make_button(footer, "恢复默认", self._reset, kind="ghost").pack(side="left")
        make_button(footer, "打开日志目录", self._open_logs, kind="ghost").pack(side="left", padx=8)
        if self.on_show_tutorial is not None:
            make_button(footer, "新手教程", self.on_show_tutorial, kind="ghost").pack(
                side="left", padx=(0, 8)
            )
        make_button(footer, "取消", self.destroy, kind="secondary").pack(side="right")
        make_button(footer, "保存设置", self._save, kind="primary").pack(side="right", padx=(0, 8))
        tk.Label(
            footer,
            text=f"MuseTag v{APP_VERSION}",
            bg=T.BG,
            fg=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        ).pack(side="right", padx=16)

    @staticmethod
    def _section(parent, title: str):
        row = tk.Frame(parent, bg=T.CARD)
        row.pack(fill="x", pady=(4, 6))
        tk.Label(row, text=title, bg=T.CARD, fg=T.ACCENT_DIM, font=(T.FONT_UI, 9, "bold")).pack(side="left")
        line = tk.Frame(row, bg=T.BORDER_SOFT, height=1)
        line.pack(side="left", fill="x", expand=True, padx=(10, 0), pady=(8, 0))

    def _on_threshold(self, value):
        self.threshold_label.configure(text=f"{float(value):.0f}%")

    def _reset(self):
        defaults = Settings()
        for key, var in self.source_vars.items():
            var.set(key in defaults.enabled_sources)
        self.threshold_var.set(round(defaults.threshold * 100))
        self._on_threshold(defaults.threshold * 100)
        self.concurrency_var.set(str(defaults.search_concurrency))
        self.var_cover.set(defaults.write_cover)
        self.var_lyrics.set(defaults.write_lyrics)
        self.var_embed_translation.set(defaults.lyrics_embed_translation)
        self.var_lrc.set(defaults.write_lrc)
        self.var_bilingual.set(defaults.lrc_bilingual)
        self.var_cover_file.set(defaults.write_cover_file)
        self.var_safe.set(defaults.safe_write)
        self.var_translate.set(defaults.translation_fallback)
        self.var_enrich_any.set(defaults.enrich_any_source)
        self.var_machine.set(defaults.machine_translation)
        self.var_skip_instrumental.set(defaults.skip_instrumental_lyrics)
        self.var_compress.set(defaults.compress_cover)
        self.proxy_var.set(defaults.proxy)

    def _open_logs(self):
        try:
            os.startfile(str(log_dir()))  # type: ignore[attr-defined]
        except Exception:
            subprocess.Popen(["explorer", str(log_dir())])

    def _save(self):
        sources = [key for key, var in self.source_vars.items() if var.get()]
        if not sources:
            messagebox.showwarning("至少选择一个音源", "请至少启用一个搜索源。", parent=self)
            return
        self.settings.enabled_sources = sources
        self.settings.threshold = max(0.30, min(0.98, self.threshold_var.get() / 100))
        try:
            self.settings.search_concurrency = int(float(self.concurrency_var.get()))
        except (TypeError, ValueError):
            self.settings.search_concurrency = 3
        self.settings.write_cover = self.var_cover.get()
        self.settings.write_lyrics = self.var_lyrics.get()
        self.settings.lyrics_embed_translation = self.var_embed_translation.get()
        self.settings.write_lrc = self.var_lrc.get()
        self.settings.lrc_bilingual = self.var_bilingual.get()
        self.settings.write_cover_file = self.var_cover_file.get()
        self.settings.safe_write = self.var_safe.get()
        self.settings.translation_fallback = self.var_translate.get()
        self.settings.enrich_any_source = self.var_enrich_any.get()
        self.settings.machine_translation = self.var_machine.get()
        self.settings.skip_instrumental_lyrics = self.var_skip_instrumental.get()
        self.settings.compress_cover = self.var_compress.get()
        self.settings.proxy = self.proxy_var.get().strip()
        if not save_settings(self.settings):
            messagebox.showerror(
                "设置未保存",
                "无法写入配置文件，请检查当前用户对配置目录的写入权限。\n"
                f"配置目录：{config_path().parent}",
                parent=self,
            )
            return
        if self.on_save:
            self.on_save(self.settings)
        self.destroy()
