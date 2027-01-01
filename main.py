"""程序入口。"""

from __future__ import annotations

import multiprocessing
import sys
import tkinter as tk
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# 源码运行时使用项目内置依赖；打包后 PyInstaller 会自动收集
if str(BASE_DIR / "vendor") not in sys.path:
    sys.path.insert(0, str(BASE_DIR / "vendor"))
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def main():
    multiprocessing.freeze_support()
    from musetag.logging_setup import set_windows_app_id, setup_logging
    from musetag.ui.app import MuseTagApp
    from musetag.ui.theme import enable_dpi_awareness

    set_windows_app_id()
    if "--selftest" in sys.argv[1:]:
        from musetag.selftest import run_selftest

        raise SystemExit(run_selftest())
    enable_dpi_awareness()
    setup_logging()
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    if "--dragtest" in sys.argv[1:]:
        import os as _os
        _os.environ["MUSETAG_SKIP_TUTORIAL"] = "1"
    try:
        MuseTagApp(root)
        if "--dragtest" in sys.argv[1:]:
            import logging
            root.update()
            logging.getLogger("musetag").info(
                "DRAGTEST root=%s has_drop=%s tkdnd=%s",
                type(root).__name__, hasattr(root, "drop_target_register"),
                getattr(root, "tkdnd_version", ""),
            )
            root.after(800, root.destroy)
    except Exception:
        import logging

        logging.getLogger("musetag").exception("初始化失败")
        root.destroy()
        raise
    root.mainloop()


if __name__ == "__main__":
    main()
