from __future__ import annotations

import platform
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))

import system_start  # noqa: E402


class SystemStartTests(unittest.TestCase):
    def test_second_copy_asks_the_first_to_show(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            first = system_start.claim_single_run(folder)
            self.assertIsNotNone(first)
            self.assertIsNone(system_start.claim_single_run(folder))
            self.assertIn("show_window", (folder / "quick_inbox.jsonl").read_text())
            first.close()
            again = system_start.claim_single_run(folder)
            self.assertIsNotNone(again)
            again.close()

    @unittest.skipIf(platform.system() == "Windows", "would write to the real registry")
    def test_open_at_login_can_be_turned_on_and_off(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            program = str(home / "Applications/AirBridge.app/Contents/MacOS/AirBridge")
            self.assertFalse(system_start.opens_at_login(home))
            system_start.set_open_at_login(True, program, home)
            self.assertTrue(system_start.opens_at_login(home))
            system_start.set_open_at_login(False, program, home)
            system_start.set_open_at_login(False, program, home)
            self.assertFalse(system_start.opens_at_login(home))


if __name__ == "__main__":
    unittest.main()
