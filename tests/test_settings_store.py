from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

from settings_store import SETTINGS_VERSION, SettingsStore, migrate  # noqa: E402


class SettingsMigrationTests(unittest.TestCase):
    def test_0_2_settings_are_kept_and_upgraded(self) -> None:
        old = {
            "system_instructions": "Rispondi breve",
            "hotkey_shot_ask": "Cmd+Shift+Y",
            "last_connected_address": "AA:BB:CC:DD:EE:FF",
            "auto_check_updates": False,
        }
        new = migrate(old)
        for key, value in old.items():
            self.assertEqual(new[key], value)
        self.assertEqual(new["settings_version"], SETTINGS_VERSION)
        self.assertEqual(new["known_addresses"], ["AA:BB:CC:DD:EE:FF"])
        self.assertEqual(new["connection_mode"], "auto")
        self.assertEqual(new["paired_bridges"], {})
        self.assertTrue(new["device_id"].startswith("desktop-"))

    def test_overlay_options_become_the_quick_reply_ones(self) -> None:
        new = migrate({
            "settings_version": 2, "overlay_corner": "top_right", "overlay_font_size": 12, "overlay_width": 500,
            "overlay_auto_dismiss_ms": 18000, "thinking_budget": 8192, "macos_screenshot_mode": "native_toolbar",
        })
        self.assertEqual(
            (new["quick_corner"], new["quick_size"], new["quick_seconds"], new["thinking_level"], new["macos_screenshot_mode"]),
            ("top_right", "small", 20, "medium", "selection"),
        )
        self.assertFalse([key for key in new if key.startswith("overlay_")])

    def test_migration_is_stable(self) -> None:
        once = migrate({})
        self.assertEqual(migrate(once), once)

    def test_bad_values_are_repaired(self) -> None:
        fixed = migrate({"settings_version": 2, "connection_mode": "wifi", "paired_bridges": [], "known_addresses": "x"})
        self.assertEqual(fixed["connection_mode"], "auto")
        self.assertEqual(fixed["paired_bridges"], {})
        self.assertEqual(fixed["known_addresses"], [])

    def test_store_roundtrip_and_corrupt_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            store = SettingsStore(path)
            first = store.load()
            self.assertEqual(json.loads(path.read_text())["device_id"], first["device_id"])
            store.update({"connection_mode": "iphone"})
            self.assertEqual(store.load()["connection_mode"], "iphone")
            self.assertEqual(store.load()["device_id"], first["device_id"])
            path.write_text("{not json")
            self.assertEqual(store.load()["settings_version"], SETTINGS_VERSION)


if __name__ == "__main__":
    unittest.main()
