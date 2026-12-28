from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

from PIL import Image, ImageDraw  # noqa: E402

from chat_sessions import ChatSessionsStore  # noqa: E402
from global_hotkeys import normalize  # noqa: E402
from quick_reply import corner_position, split_answer  # noqa: E402
from screen_text import Line, join_lines, text_is_enough  # noqa: E402


class SplitAnswerTests(unittest.TestCase):
    def test_first_line_is_the_answer(self) -> None:
        self.assertEqual(split_answer("**B) Parigi**\n\nPerché è la capitale.\nSicurezza: 95"), ("B) Parigi", "Perché è la capitale.\nSicurezza: 95"))

    def test_labels_and_headings_are_dropped(self) -> None:
        self.assertEqual(split_answer("Risposta: 42"), ("42", ""))
        self.assertEqual(split_answer("## Risposta:\n\n42\nperché sì"), ("42", "perché sì"))
        self.assertEqual(split_answer("  \n"), ("", ""))

    def test_a_long_first_line_is_cut_and_continues_in_the_details(self) -> None:
        text = " ".join(f"parola{i}" for i in range(60))
        short, details = split_answer(text)
        self.assertLessEqual(len(short), 221)
        self.assertEqual((short[:-1] + details[1:]), text)


class PlacementTests(unittest.TestCase):
    def test_corners_stay_inside_the_monitor_in_use(self) -> None:
        area = (-1920, 0, 0, 1040)  # a second monitor on the left
        self.assertEqual(corner_position(area, "bottom_left", 300, 60), (-1906, 966))
        self.assertEqual(corner_position(area, "top_right", 300, 60), (-314, 14))


class HotkeyTests(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(normalize("shift + cmd + g"), "Cmd+Shift+G")
        self.assertEqual(normalize("Control+alt+space"), "Ctrl+Option+Space")
        for bad in ("G", "Shift+G", "Ctrl+Foo", "", None, "Boh+G"):
            self.assertEqual(normalize(bad, "Ctrl+Shift+G"), "Ctrl+Shift+G")


class ScreenTextTests(unittest.TestCase):
    LINES = [Line("Qual è la capitale", (20, 20, 300, 40)), Line("della Francia?", (310, 21, 480, 41)), Line("A) Roma  B) Parigi", (20, 60, 300, 80))]

    def picture(self) -> Image.Image:
        image = Image.new("RGB", (600, 300), "white")
        draw = ImageDraw.Draw(image)
        for line in self.LINES:
            draw.text(line.box[:2], line.text, fill="black")
        return image

    def test_pieces_at_the_same_height_are_one_row(self) -> None:
        self.assertEqual(join_lines(self.LINES), "Qual è la capitale  della Francia?\nA) Roma  B) Parigi")

    def test_text_alone_is_enough_but_a_drawing_is_not(self) -> None:
        image = self.picture()
        self.assertTrue(text_is_enough(image, self.LINES))
        draw = ImageDraw.Draw(image)
        for step in range(12):
            draw.ellipse((200 + step * 8, 110 + step * 6, 400, 280), outline="blue", width=2)
        self.assertFalse(text_is_enough(image, self.LINES))

    def test_formulas_and_short_text_need_the_picture(self) -> None:
        self.assertFalse(text_is_enough(self.picture(), [Line("∫ x² dx da zero a uno, quanto vale?", (20, 20, 480, 41))]))
        self.assertFalse(text_is_enough(self.picture(), [Line("ciao", (20, 20, 60, 40))]))


class ChatHistoryTests(unittest.TestCase):
    def test_line_breaks_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "chats.json")
            store = ChatSessionsStore(path)
            text = "Passi:\n- uno\n- due\n\n```\nif x:\n    y()\n```"
            store.add_message(store.active_session_id, "assistant", text)
            again = ChatSessionsStore(path)
            self.assertEqual(again.get_messages(again.active_session_id)[-1]["text"], text)


if __name__ == "__main__":
    unittest.main()
