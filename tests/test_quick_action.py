"""The shell script behind the macOS right-click entry, read back by the app's decoder."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "desktop" / "macos_quick_ask.sh"


@unittest.skipUnless(shutil.which("zsh"), "needs zsh")
class QuickActionTests(unittest.TestCase):
    def run_script(self, *args: str, stdin: str = "") -> dict:
        with tempfile.TemporaryDirectory() as home:
            subprocess.run(["zsh", str(SCRIPT), *args], input=stdin, text=True, check=True, env={**os.environ, "HOME": home})
            return json.loads((Path(home) / ".airbridge" / "quick_inbox.jsonl").read_text())

    def test_selected_text_survives_quotes_and_lines(self) -> None:
        text = 'Perché "così"?\nSeconda riga \\n $HOME'
        event = self.run_script(stdin=text)
        self.assertEqual(event["type"], "quick_send")
        self.assertEqual(base64.b64decode(event["text_b64"]).decode(), text)

    def test_options(self) -> None:
        event = self.run_script("--clip-ask", "In", "breve")
        self.assertEqual((event["type"], base64.b64decode(event["prompt_b64"]).decode()), ("quick_clipboard", "In breve"))
        self.assertEqual(self.run_script("--toggle")["type"], "toggle_visibility")


if __name__ == "__main__":
    unittest.main()
