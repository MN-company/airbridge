"""The per-user folder: settings, chats, and requests left by shortcuts.

Up to 2.0 it was ``~/.gemini_ble``. The old path stays as a link, so Apple
Shortcuts that people already made keep working.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

NAME = ".airbridge"
OLD_NAME = ".gemini_ble"


def ensure_runtime_dir(home: Path | None = None) -> Path:
    home = home or Path.home()
    new, old = home / NAME, home / OLD_NAME
    try:
        if not new.exists() and old.is_dir() and not old.is_symlink():
            old.rename(new)
        new.mkdir(parents=True, exist_ok=True)
        if not old.exists() and not old.is_symlink():
            old.symlink_to(new, target_is_directory=True)
    except OSError:
        # Windows may refuse links: only the old path is lost there.
        os.makedirs(new, exist_ok=True)
    return new


# Written next to the program up to 2.1. Inside a packaged app that place is
# replaced by every update.
DATA_FILES = ("settings.json", "chat_sessions.json", "chat_memory.json", "containers.json")


def adopt_old_data(data_dir: Path, program_dir: Path) -> None:
    """Copy data of earlier versions once. The old files are left untouched."""
    for name in DATA_FILES:
        old, new = program_dir / name, data_dir / name
        if old.is_file() and not new.exists():
            try:
                shutil.copy2(old, new)
            except OSError:
                pass
