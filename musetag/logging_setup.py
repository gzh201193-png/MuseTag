"""日志初始化与全局异常记录。"""

from __future__ import annotations

import logging
import logging.handlers
import sys

from .config import log_dir


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    path = None
    try:
        path = log_dir() / "musetag.log"
        handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        root.addHandler(handler)
    except OSError:
        root.addHandler(logging.NullHandler())
    if not getattr(sys, "frozen", False):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(console)

    def handle_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            return
        logging.getLogger("musetag").critical(
            "未捕获异常", exc_info=(exc_type, exc_value, exc_traceback)
        )
        try:
            from tkinter import messagebox

            location = str(path) if path else "（日志不可用）"
            messagebox.showerror(
                "MuseTag 发生错误",
                f"程序遇到未处理的错误：\n{exc_value}\n\n详细日志：{location}",
            )
        except Exception:
            pass

    sys.excepthook = handle_exception


def set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MuseTag.MusicTagger.1")
    except Exception:
        pass
