"""Desktop settings file: load, migrate between versions, save atomically.

Version history
- 1 (0.2.x): flat JSON, no version field.
- 2 (2.0): adds identity, connection mode, known phones and paired bridges.
- 3 (3.0): the 13 overlay options become 5, the reasoning budget becomes a level.
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

SETTINGS_VERSION = 3
CONNECTION_MODES = ("auto", "android", "iphone")


def _number(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _simplify_quick_reply(out: dict[str, Any]) -> None:
    if any(key.startswith("overlay_") for key in out):
        font = _number(out.get("overlay_font_size"), 16)
        out.setdefault("quick_size", "small" if font <= 13 else "medium" if font <= 16 else "large")
        out.setdefault("quick_corner", out.get("overlay_corner", "bottom_left"))
        out.setdefault("quick_boxed", bool(out.get("overlay_show_background", False)))
        seconds = _number(out.get("overlay_auto_dismiss_ms"), 20000) // 1000
        out.setdefault("quick_seconds", min((10, 20, 40), key=lambda option: abs(option - seconds)))
    for key in [key for key in out if key.startswith("overlay_")]:
        del out[key]
    # The macOS toolbar adds a step and covers the screen: select directly.
    if out.get("macos_screenshot_mode") == "native_toolbar":
        out["macos_screenshot_mode"] = "selection"
    if out.pop("thinking_auto", False):
        out.setdefault("thinking_level", "auto")
        out.pop("thinking_budget", None)
    elif "thinking_budget" in out:
        budget = _number(out.pop("thinking_budget"), 1024)
        out.setdefault("thinking_level", "light" if budget <= 2048 else "medium" if budget <= 8192 else "high")


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Return settings upgraded to the current version. Existing values are kept."""
    out = dict(data)
    version = out.get("settings_version")
    if not isinstance(version, int) or version < 1:
        version = 1

    if version < 2:
        known: list[str] = []
        last = str(out.get("last_connected_address") or "").strip()
        if last:
            known.append(last)
        out.setdefault("known_addresses", known)
        out.setdefault("connection_mode", "auto")
        out.setdefault("paired_bridges", {})

    if version < 3:
        _simplify_quick_reply(out)

    if not str(out.get("device_id") or "").strip():
        out["device_id"] = f"desktop-{uuid.uuid4().hex[:16]}"
    if out.get("connection_mode") not in CONNECTION_MODES:
        out["connection_mode"] = "auto"
    if not isinstance(out.get("known_addresses"), list):
        out["known_addresses"] = []
    if not isinstance(out.get("paired_bridges"), dict):
        out["paired_bridges"] = {}
    out["settings_version"] = SETTINGS_VERSION
    return out


class SettingsStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        """Load and migrate. A missing or unreadable file yields fresh defaults."""
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                raw = {}
        migrated = migrate(raw)
        if migrated != raw:
            self.save(migrated)
        return migrated

    def save(self, data: dict[str, Any]) -> bool:
        payload = dict(data)
        payload["settings_version"] = SETTINGS_VERSION
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            try:
                os.chmod(tmp, 0o600)  # holds pairing keys
            except OSError:
                pass
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.load()
        current.update(patch)
        self.save(current)
        return current
