"""自定义控件：卡片、按钮、封面预览、歌词视图、分段选择器。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..images import HAS_PIL, make_thumbnail
from ..lyrics import LyricDoc
from . import theme as T

try:
    from PIL import ImageTk
except Exception:  # pragma: no cover
    ImageTk = None


def make_button(parent, text, command, kind="primary", width=None, padx=14, pady=8, font_size=9, **kwargs):
    palettes = {
        "primary": (T.ACCENT, "#FFFFFF", T.ACCENT_HOVER),
        "secondary": (T.CARD_2, T.TEXT, T.CARD_HOVER),
        "ghost": (T.CARD, T.MUTED, T.CARD_2),
        "danger": (T.CARD, T.RED, "#2A1A22"),
        "subtle": (T.FIELD, T.TEXT_SOFT, T.CARD_HOVER),
    }
    bg, fg, hover = palettes.get(kind, palettes["secondary"])
    button = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        disabledforeground=T.MUTED_DARK,
        relief="flat",
        bd=0,
        highlightthickness=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=(T.FONT_UI, font_size, "bold" if kind == "primary" else "normal"),
        **kwargs,
    )
    if width:
        button.configure(width=width)

    def on_enter(_event):
        if str(button.cget("state")) != "disabled":
            button.configure(bg=hover)

    def on_leave(_event):
        if str(button.cget("state")) != "disabled":
            button.configure(bg=bg)

    button.bind("<Enter>", on_enter, add="+")
    button.bind("<Leave>", on_leave, add="+")
    return button


def make_entry(parent, textvariable=None, width=None, font_size=10, **kwargs):
    entry = tk.Entry(
        parent,
        textvariable=textvariable,
        bg=T.FIELD,
        fg=T.TEXT,
        insertbackground=T.ACCENT_DIM,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=T.BORDER,
        highlightcolor=T.ACCENT,
        font=(T.FONT_UI, font_size),
        selectbackground=T.ACCENT_BG,
        selectforeground=T.TEXT,
        disabledbackground=T.CARD_2,
        disabledforeground=T.MUTED,
        **kwargs,
    )
    if width:
        entry.configure(width=width)
    return entry


class Card(tk.Frame):
    def __init__(self, parent, **kwargs):
        super().__init__(
            parent,
            bg=T.CARD,
            highlightbackground=T.BORDER,
            highlightthickness=1,
            bd=0,
            **kwargs,
        )


class CoverView(tk.Canvas):
    def __init__(self, parent, size: int = 150, bg: str = T.CARD):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self.size = size
        self._data = b""
        self._photo = None
        self._placeholder = True
        self.bind("<Configure>", lambda _event: self._redraw())

    def set_image(self, data: bytes | None):
        self._data = data or b""
        self._redraw()

    def clear(self):
        self._data = b""
        self._redraw()

    def _redraw(self):
        self.delete("all")
        width = max(40, self.winfo_width() if self.winfo_width() > 1 else self.size)
        height = max(40, self.winfo_height() if self.winfo_height() > 1 else self.size)
        if self._data and HAS_PIL and ImageTk is not None:
            image = make_thumbnail(self._data, max(width, height) - 8)
            if image is not None:
                self._photo = ImageTk.PhotoImage(image)
                self.create_image(width // 2, height // 2, image=self._photo)
                self.create_rectangle(0, 0, width - 1, height - 1, outline=T.BORDER)
                return
        # 占位图
        self.create_rectangle(0, 0, width - 1, height - 1, fill=T.CARD_2, outline=T.BORDER)
        for offset, color in ((0, "#232A3B"), (-6, "#1B2130")):
            self.create_oval(
                width * 0.62 + offset,
                height * 0.12 + offset,
                width * 0.95 + offset,
                height * 0.45 + offset,
                fill="",
                outline=color,
            )
        self.create_text(
            width / 2,
            height / 2 - 8,
            text="♫",
            fill=T.MUTED_DARK,
            font=(T.FONT_UI, max(24, int(width * 0.28))),
        )
        self.create_text(
            width / 2,
            height / 2 + int(height * 0.26),
            text="暂无封面",
            fill=T.MUTED_DARK,
            font=(T.FONT_UI, 8),
        )


class LyricsText(tk.Frame):
    def __init__(self, parent, height=10):
        super().__init__(parent, bg=T.CARD)
        self.text = tk.Text(
            self,
            height=height,
            width=18,
            wrap="word",
            bg=T.FIELD,
            fg=T.TEXT,
            insertbackground=T.ACCENT_DIM,
            insertwidth=0,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=T.BORDER,
            highlightcolor=T.BORDER,
            padx=12,
            pady=10,
            spacing1=2,
            spacing3=4,
            font=(T.FONT_UI, 10),
            selectbackground=T.ACCENT_BG,
            selectforeground=T.TEXT,
        )
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.text.tag_configure("time", foreground=T.ACCENT_DIM, font=(T.FONT_MONO, 8))
        self.text.tag_configure("orig", foreground=T.TEXT, font=(T.FONT_UI, 10))
        self.text.tag_configure("trans", foreground=T.MUTED, font=(T.FONT_UI, 10))
        self.text.tag_configure("hint", foreground=T.MUTED_DARK, font=(T.FONT_UI, 9))
        self.text.tag_configure("gap", spacing1=6)
        self.text.bind("<Key>", self._block_keys)
        self._doc = LyricDoc()
        self._mode = "双语"

    @staticmethod
    def _block_keys(event):
        # 保留 Ctrl+C / Ctrl+A
        if event.state & 0x4 and event.keysym.lower() in ("c", "a"):
            return None
        return "break"

    def set_doc(self, doc: LyricDoc, mode: str = "双语"):
        self._doc = doc
        self._mode = mode
        self.render()

    def render(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        doc = self._doc
        if doc.is_empty:
            self.text.insert("end", "暂无歌词。\n\n可以点击「在线搜索」更换音源，或稍后重试。", "hint")
            self.text.configure(state="disabled")
            return
        mode = self._mode
        if mode == "翻译" and not doc.has_translation:
            self.text.insert("end", "该音源暂未提供翻译歌词。\n\n", "hint")
            if doc.plain_lyrics:
                self.text.insert("end", doc.plain_lyrics, "orig")
            self.text.configure(state="disabled")
            return
        for line in doc.lines:
            if not line.text.strip() and not line.translation.strip():
                continue
            if mode == "原文":
                self._insert_line(line.time, line.text, "orig")
            elif mode == "翻译":
                self._insert_line(line.time, line.translation, "trans")
            else:
                if line.text.strip():
                    self._insert_line(line.time, line.text, "orig")
                if line.translation.strip():
                    self._insert_line(line.time, line.translation, "trans")
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)

    def _insert_line(self, timestamp, content, tag):
        if not content.strip():
            return
        if timestamp is not None:
            minutes = int(timestamp // 60)
            seconds = timestamp - minutes * 60
            self.text.insert("end", f"{minutes:02d}:{seconds:05.2f}  ", "time")
        self.text.insert("end", content.strip() + "\n", tag)

    def yview(self, *args):
        return self.text.yview(*args)


class Segmented(tk.Frame):
    def __init__(self, parent, options: list[str], command=None, value: str | None = None):
        super().__init__(parent, bg=T.CARD)
        self.command = command
        self.value = value or options[0]
        self._buttons: dict[str, tk.Button] = {}
        for option in options:
            button = tk.Button(
                self,
                text=option,
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=10,
                pady=4,
                cursor="hand2",
                font=(T.FONT_UI, 8),
                command=lambda opt=option: self.set(opt, notify=True),
            )
            button.pack(side="left", padx=(0, 2))
            self._buttons[option] = button
        self._style()

    def _style(self):
        for option, button in self._buttons.items():
            active = option == self.value
            button.configure(
                bg=T.ACCENT_BG if active else T.CARD_2,
                fg=T.ACCENT_DIM if active else T.MUTED,
                activebackground=T.ACCENT_BG,
                activeforeground=T.ACCENT_DIM,
            )

    def set(self, value: str, notify: bool = False):
        self.value = value
        self._style()
        if notify and self.command:
            self.command(value)

    def get(self) -> str:
        return self.value


class ToolTip:
    def __init__(self, widget, text: str, delay: int = 500):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay, self._show)

    def _show(self):
        if self._tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        self._tip.wm_geometry(f"+{x}+{y}")
        frame = tk.Frame(self._tip, bg=T.BORDER, bd=0)
        frame.pack()
        label = tk.Label(
            frame,
            text=self.text,
            bg=T.CARD_2,
            fg=T.TEXT_SOFT,
            padx=8,
            pady=4,
            font=(T.FONT_UI, 8),
            justify="left",
        )
        label.pack(padx=1, pady=1)

    def _cancel(self):
        if self._after_id:
            self.widget.after_cancel(self._after_id)
            self._after_id = None

    def _hide(self, _event=None):
        self._cancel()
        if self._tip:
            self._tip.destroy()
            self._tip = None
