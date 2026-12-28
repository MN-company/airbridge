"""The per-user folder where shortcuts leave requests for the running app.

Up to 2.0 it was ``~/.gemini_ble``. The old path stays as a link, so Apple
Shortcuts that people already made keep working.
"""
from __future__ import annotations

import os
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
