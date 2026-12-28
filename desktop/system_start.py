"""One running copy, and opening at login. Both only touch the user's own files."""
from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

SYSTEM = platform.system()
LABEL = "com.mncompany.airbridge.login"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def claim_single_run(folder: Path) -> Any | None:
    """The lock to keep for as long as the program runs, or None if a copy is
    already open: in that case that one is asked to show its window."""
    lock = open(folder / "running.lock", "a+b")
    try:
        if SYSTEM == "Windows":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except OSError:
        lock.close()
    with open(folder / "quick_inbox.jsonl", "a", encoding="utf-8") as inbox:
        inbox.write(json.dumps({"type": "show_window"}) + "\n")
    return None


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def _login_file(home: Path) -> Path:
    if SYSTEM == "Darwin":
        return home / "Library/LaunchAgents" / f"{LABEL}.plist"
    return home / ".config/autostart/airbridge.desktop"


def opens_at_login(home: Path | None = None) -> bool:
    if SYSTEM == "Windows":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, "AirBridge")
            return True
        except OSError:
            return False
    return _login_file(home or Path.home()).exists()


def set_open_at_login(enabled: bool, executable: str | None = None, home: Path | None = None) -> None:
    program = executable or sys.executable
    if SYSTEM == "Windows":
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, "AirBridge", 0, winreg.REG_SZ, f'"{program}"')
            else:
                try:
                    winreg.DeleteValue(key, "AirBridge")
                except FileNotFoundError:
                    pass
        return
    path = _login_file(home or Path.home())
    if not enabled:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if SYSTEM == "Darwin":
        import plistlib

        bundle = str(Path(program).parents[2])  # AirBridge.app/Contents/MacOS/AirBridge
        path.write_bytes(plistlib.dumps({
            "Label": LABEL, "ProgramArguments": ["/usr/bin/open", "-g", bundle], "RunAtLoad": True,
        }))
    else:
        path.write_text(f'[Desktop Entry]\nType=Application\nName=AirBridge\nExec="{program}"\n', encoding="utf-8")


def update_command(site: str) -> list[str]:
    if SYSTEM == "Windows":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {site}install.ps1 | iex"]
    return ["/bin/bash", "-c", f"set -o pipefail; curl -fsSL {site}install.sh | bash"]


def start_update(site: str, folder: Path) -> None:
    """The installer closes this program, replaces it and opens it again."""
    import subprocess

    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI", "PYINSTALLER", "LD_LIBRARY_PATH", "DYLD_"))}
    if SYSTEM == "Windows":
        subprocess.Popen(update_command(site), env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return
    with open(folder / "update.log", "wb") as log:
        subprocess.Popen(update_command(site), env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
