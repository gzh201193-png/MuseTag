"""新手教程：首次启动自动显示，也可以在设置里重新打开。

每一页是一段自动循环的动图，展示该板块的实际操作；下面只保留一句要点。
"""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

from . import theme as T
from .settings_dialog import center_window
from .widgets import Card, make_button

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
GIF_DIR = BASE_DIR / "assets" / "tutorial"

STEPS: list[tuple[str, str, str]] = [
    (
        "1. 导入音乐与多选",
        "＋添加文件/文件夹；Shift + 点击连选，右键拖动框选；多选后只处理选中的歌。",
        "step1-select.gif",
    ),
    (
        "2. 自动匹配",
        "点 ⚡ 自动匹配；右侧同步预览封面、标题、专辑、歌词，不准就双击换结果。",
        "step2-auto.gif",
    ),
    (
        "3. 处理待匹配",
        "待匹配窗口里自动匹配、看预览、在线搜索，处理完直接点「写入全部」。",
        "step3-pending.gif",
    ),
    (
        "4. 歌单同步",
        "粘贴酷狗（含概念版短链）/网易云/QQ 歌单链接 →「读取歌单」→「匹配并应用标签」。",
        "step4-playlist.gif",
    ),
]


class TutorialDialog(tk.Toplevel):
    def __init__(self, parent, on_finish=None):
        super().__init__(parent)
        self.on_finish = on_finish
        self.step = 0
        self._gif_frames: list[tk.PhotoImage] = []
        self._gif_index = 0
        self._gif_job: str | None = None
        self.title("新手教程 · MuseTag")
        self.configure(bg=T.BG)
        self.transient(parent)
        self.resizable(False, False)
        center_window(self, parent, 820, 700)
        self._build()
        T.enable_dark_titlebar(self)
        self.grab_set()
        self.bind("<Escape>", lambda _event: self._finish())
        self.protocol("WM_DELETE_WINDOW", self._finish)
        self._render()

    def _build(self):
        header = tk.Frame(self, bg=T.BG)
        header.pack(fill="x", padx=30, pady=(20, 6))
        tk.Label(
            header, text="新手教程", bg=T.BG, fg=T.TEXT, font=(T.FONT_UI, 20, "bold")
        ).pack(side="left")
        self.step_label = tk.Label(
            header, text="", bg=T.BG, fg=T.MUTED, font=(T.FONT_UI, 9)
        )
        self.step_label.pack(side="right", pady=(8, 0))

        self.card = Card(self)
        self.card.pack(fill="both", expand=True, padx=30)
        content = tk.Frame(self.card, bg=T.CARD)
        content.pack(fill="both", expand=True, padx=18, pady=14)

        self.title_var = tk.StringVar()
        tk.Label(
            content,
            textvariable=self.title_var,
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_UI, 15, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.image_label = tk.Label(content, bg="#0A0D15", bd=0, highlightthickness=0)
        self.image_label.pack(pady=(10, 8))
        self.caption_var = tk.StringVar()
        tk.Label(
            content,
            textvariable=self.caption_var,
            bg=T.CARD,
            fg=T.TEXT_SOFT,
            font=(T.FONT_UI, 10),
            anchor="w",
            justify="left",
            wraplength=740,
        ).pack(fill="x")

        footer = tk.Frame(self, bg=T.BG)
        footer.pack(fill="x", padx=30, pady=(12, 18))
        self.seen_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            footer,
            text="不再自动显示（以后可在「设置」里再看）",
            variable=self.seen_var,
            bg=T.BG,
            fg=T.MUTED,
            selectcolor=T.CARD_2,
            activebackground=T.BG,
            activeforeground=T.TEXT,
            font=(T.FONT_UI, 9),
            bd=0,
            highlightthickness=0,
        ).pack(side="left")
        self.next_button = make_button(footer, "下一步", self._next, kind="primary", padx=18)
        self.next_button.pack(side="right")
        self.prev_button = make_button(footer, "上一步", self._prev, kind="secondary")
        self.prev_button.pack(side="right", padx=(0, 8))
        make_button(footer, "跳过", self._finish, kind="ghost").pack(side="right", padx=(0, 8))

    def _render(self):
        title, caption, gif_name = STEPS[self.step]
        self.title_var.set(title)
        self.caption_var.set(caption)
        self.step_label.configure(text=f"{self.step + 1} / {len(STEPS)}")
        self.prev_button.configure(state="normal" if self.step > 0 else "disabled")
        self.next_button.configure(text="开始使用" if self.step == len(STEPS) - 1 else "下一步")
        self._start_gif(gif_name)

    def _start_gif(self, gif_name: str):
        self._stop_gif()
        self._gif_frames = []
        self._gif_index = 0
        path = GIF_DIR / gif_name
        if not path.exists():
            self.image_label.configure(image="", text="教程动图缺失", fg=T.MUTED, width=80, height=24)
            return
        index = 0
        while index < 240:
            try:
                frame = tk.PhotoImage(file=str(path), format=f"gif -index {index}")
            except tk.TclError:
                break
            self._gif_frames.append(frame)
            index += 1
        if not self._gif_frames:
            self.image_label.configure(image="", text="教程动图读取失败", fg=T.MUTED, width=80, height=24)
            return
        self.image_label.configure(image=self._gif_frames[0], text="")
        self._gif_job = self.after(120, self._animate_gif)

    def _animate_gif(self):
        if not self._gif_frames:
            return
        self._gif_index = (self._gif_index + 1) % len(self._gif_frames)
        try:
            self.image_label.configure(image=self._gif_frames[self._gif_index])
            self._gif_job = self.after(120, self._animate_gif)
        except tk.TclError:
            self._gif_job = None

    def _stop_gif(self):
        if self._gif_job is not None:
            try:
                self.after_cancel(self._gif_job)
            except tk.TclError:
                pass
            self._gif_job = None

    def _next(self):
        if self.step >= len(STEPS) - 1:
            self._finish()
            return
        self.step += 1
        self._render()

    def _prev(self):
        if self.step > 0:
            self.step -= 1
            self._render()

    def _finish(self):
        seen = bool(self.seen_var.get())
        callback = self.on_finish
        self._stop_gif()
        self.destroy()
        if callback is not None:
            callback(seen)
