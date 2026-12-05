"""深色主题、字体与 Windows 标题栏美化。"""

from __future__ import annotations

import ctypes
import logging
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

log = logging.getLogger(__name__)

FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

BG = "#0D0F15"
BG_SOFT = "#11141C"
CARD = "#161A24"
CARD_2 = "#1C2130"
CARD_HOVER = "#232A3B"
FIELD = "#0F1219"
BORDER = "#272E3F"
BORDER_SOFT = "#202634"
TEXT = "#E9EDF6"
TEXT_SOFT = "#C3CAD9"
MUTED = "#8B94A8"
MUTED_DARK = "#646D80"
ACCENT = "#7C5CFF"
ACCENT_HOVER = "#9479FF"
ACCENT_DIM = "#A99BFF"
ACCENT_BG = "#2A2350"
GREEN = "#33D69F"
RED = "#FF5D73"
ORANGE = "#FFB020"
BLUE = "#4CA6FF"

STATUS_COLORS = {
    "pending": MUTED,
    "scanning": BLUE,
    "searching": BLUE,
    "matched": ACCENT_DIM,
    "writing": ORANGE,
    "done": GREEN,
    "error": RED,
    "not_found": MUTED_DARK,
    "skipped": MUTED_DARK,
}


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def enable_dark_titlebar(root: tk.Misc) -> None:
    if sys.platform != "win32":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        if not hwnd:
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception as exc:
        log.debug("无法设置深色标题栏：%s", exc)


def apply_theme(root: tk.Tk) -> None:
    root.configure(bg=BG)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkTooltipFont"):
        try:
            font = tkfont.nametofont(name)
            font.configure(family=FONT_UI, size=10)
        except Exception:
            pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=BG, foreground=TEXT, fieldbackground=FIELD, bordercolor=BORDER)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(FONT_UI, 9))
    style.configure("Card.TLabel", background=CARD, foreground=TEXT)
    style.configure("CardTitle.TLabel", background=CARD, foreground=TEXT, font=(FONT_UI, 12, "bold"))
    style.configure("TSeparator", background=BORDER)

    style.configure(
        "Tracks.Treeview",
        background=CARD,
        fieldbackground=CARD,
        foreground=TEXT,
        rowheight=34,
        borderwidth=0,
        font=(FONT_UI, 10),
    )
    style.map(
        "Tracks.Treeview",
        background=[("selected", ACCENT_BG), ("!selected", CARD)],
        foreground=[("selected", TEXT), ("!selected", TEXT)],
    )
    style.configure(
        "Tracks.Treeview.Heading",
        background=CARD,
        foreground=MUTED,
        relief="flat",
        borderwidth=0,
        font=(FONT_UI, 9, "bold"),
        padding=(8, 9),
    )
    style.map("Tracks.Treeview.Heading", background=[("active", CARD_2)])
    style.layout("Tracks.Treeview", [("Tracks.Treeview.treearea", {"sticky": "nswe"})])

    style.configure(
        "Results.Treeview",
        background=CARD,
        fieldbackground=CARD,
        foreground=TEXT,
        rowheight=30,
        borderwidth=0,
        font=(FONT_UI, 9),
    )
    style.map(
        "Results.Treeview",
        background=[("selected", ACCENT_BG), ("!selected", CARD)],
        foreground=[("selected", TEXT)],
    )
    style.configure(
        "Results.Treeview.Heading",
        background=CARD,
        foreground=MUTED,
        relief="flat",
        font=(FONT_UI, 9, "bold"),
        padding=(6, 7),
    )
    style.layout("Results.Treeview", [("Results.Treeview.treearea", {"sticky": "nswe"})])

    for orient in ("Vertical", "Horizontal"):
        style.layout(
            f"{orient}.TScrollbar",
            [
                (
                    f"{orient}.Scrollbar.trough",
                    {
                        "children": [
                            (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})
                        ],
                        "sticky": "ns",
                    },
                )
            ],
        )
        style.configure(
            f"{orient}.TScrollbar",
            background=BORDER,
            troughcolor=BG_SOFT,
            bordercolor=BG_SOFT,
            arrowcolor=MUTED,
            borderwidth=0,
            arrowsize=0,
            width=9,
        )
        style.map(f"{orient}.TScrollbar", background=[("active", CARD_HOVER)])

    style.configure(
        "TProgressbar",
        troughcolor=CARD_2,
        background=ACCENT,
        bordercolor=CARD_2,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        thickness=5,
    )
    style.configure(
        "TCheckbutton",
        background=CARD,
        foreground=TEXT_SOFT,
        indicatorbackground=FIELD,
        indicatorforeground=ACCENT,
        bordercolor=BORDER,
        focuscolor=CARD,
        font=(FONT_UI, 9),
    )
    style.map(
        "TCheckbutton",
        background=[("active", CARD)],
        foreground=[("active", TEXT)],
        indicatorbackground=[("selected", ACCENT), ("active", CARD_HOVER)],
    )
    style.configure(
        "TCombobox",
        fieldbackground=FIELD,
        background=CARD_2,
        foreground=TEXT,
        arrowcolor=MUTED,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=6,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", FIELD)],
        foreground=[("readonly", TEXT)],
        selectbackground=[("readonly", FIELD)],
        selectforeground=[("readonly", TEXT)],
    )
    style.configure("TScale", background=CARD, troughcolor=CARD_2, bordercolor=BORDER)
