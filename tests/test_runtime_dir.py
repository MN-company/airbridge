from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

import install_macos_quick_action as quick  # noqa: E402
from runtime_dir import ensure_runtime_dir  # noqa: E402


class RuntimeDirTests(unittest.TestCase):
    def test_old_folder_moves_and_old_paths_still_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".gemini_ble").mkdir()
            (home / ".gemini_ble" / "quick_inbox.jsonl").write_text("x")
            new = ensure_runtime_dir(home)
            self.assertEqual((new / "quick_inbox.jsonl").read_text(), "x")
            self.assertEqual((home / ".gemini_ble" / "quick_inbox.jsonl").read_text(), "x")
            self.assertEqual(ensure_runtime_dir(home), new)

    def test_wrappers_keep_their_old_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            real = quick.ensure_runtime_dir
            quick.ensure_runtime_dir = lambda: ensure_runtime_dir(home)
            try:
                for _ in range(2):  # reinstalling must work too
                    quick._ensure_wrapper(ROOT / "desktop" / "macos_quick_ask.sh")
            finally:
                quick.ensure_runtime_dir = real
            new = home / ".airbridge" / "ask_airbridge_shot.sh"
            old = home / ".gemini_ble" / "ask_gemini_ble_shot.sh"
            self.assertIn("quick_overlay", new.read_text())
            self.assertEqual(old.read_text(), new.read_text())


if __name__ == "__main__":
    unittest.main()
