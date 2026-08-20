from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import traceback
from pathlib import Path


def _show_startup_error(message: str) -> None:
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "WHU_HPC_Desktop",
        Path(sys.executable).resolve().parent,
        Path(tempfile.gettempdir()) / "WHU_HPC_Desktop",
    ]
    log_path = None
    for log_dir in candidates:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            candidate = log_dir / "startup_error.log"
            candidate.write_text(message, encoding="utf-8")
            log_path = candidate
            break
        except OSError:
            continue
    detail = f"\n\n错误日志已写入:\n{log_path}" if log_path else "\n\n错误日志写入失败。"
    ctypes.windll.user32.MessageBoxW(
        None,
        f"WHU-HPC-Desktop 启动失败。{detail}",
        "WHU-HPC-Desktop",
        0x10,
    )


if __name__ == "__main__":
    try:
        from whu_hpc_desktop.app import main

        main()
    except Exception:
        _show_startup_error(traceback.format_exc())
