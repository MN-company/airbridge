"""The Python binding and the committed WebAssembly build of the protocol core."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

from airbridge_core import Protocol  # noqa: E402


def pair(core: Protocol, drop_every: int = 0):
    """Desktop (peripheral, asks a code) and phone page (central) as in iPhone mode."""
    desktop = core.create_session({
        "gattRole": "peripheral", "role": "client", "app": "test-desktop", "appVersion": "2.0.0",
        "deviceId": "desk-1", "deviceName": "Mac", "maxPacket": 180, "handshakePacket": 20,
        "authRequired": True, "caps": [],
    })
    phone = core.create_session({
        "gattRole": "central", "role": "bridge", "app": "test-bridge", "appVersion": "2.0.0",
        "deviceId": "web-1", "deviceName": "iPhone", "maxPacket": 180, "handshakePacket": 20,
        "caps": ["images"],
    })
    desktop.link_up(os.urandom(64))
    phone.link_up(os.urandom(64))
    return desktop, phone


def run(a, b, rounds: int = 400, drop_every: int = 0):
    """Shuttle packets both ways; return events seen as (side, event)."""
    seen = []
    count = 0
    for _ in range(rounds):
        moved = False
        for src, dst in ((a, b), (b, a)):
            while (packet := src.poll_packet()) is not None:
                moved = True
                count += 1
                if drop_every and count % drop_every == 0:
                    continue
                dst.receive(packet)
        for name, side in (("a", a), ("b", b)):
            while (event := side.poll_event()) is not None:
                seen.append((name, event))
        a.tick()
        b.tick()
        if not moved and not drop_every:
            break
    return seen


class CoreBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.core = Protocol()

    def test_pairing_then_bundle_roundtrip(self) -> None:
        desktop, phone = pair(self.core)
        desktop.set_pairing_code("428913")
        events = run(desktop, phone)
        self.assertTrue(any(e.get("event") == "need_code" for side, e in events if side == "b"), events)
        self.assertFalse(any(e.get("event") == "ready" for _, e in events))

        phone.submit_code("428913")
        events = run(desktop, phone)
        ready = [side for side, e in events if e.get("event") == "ready"]
        self.assertEqual(sorted(ready), ["a", "b"])
        paired = [e for _, e in events if e.get("event") == "paired"]
        self.assertEqual(len(paired), 2)
        self.assertEqual(paired[0]["key"], paired[1]["key"])
        self.assertEqual(desktop.protocol, 2)

        image = bytes(range(256)) * 16
        desktop.send_bundle({"type": "prompt", "messageId": "m1", "prompt": "ciao"}, image)
        events = run(desktop, phone)
        messages = [e for side, e in events if side == "b" and e["kind"] == "message"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["message"]["prompt"], "ciao")
        self.assertEqual(messages[0]["image"], image)

    def test_wrong_code_delivers_nothing(self) -> None:
        desktop, phone = pair(self.core)
        desktop.set_pairing_code("111111")
        run(desktop, phone)
        phone.submit_code("222222")
        events = run(desktop, phone)
        self.assertFalse(any(e.get("event") == "ready" for _, e in events))
        self.assertTrue(any(e.get("event") == "pairing_attempt_failed" for _, e in events), events)
        self.assertEqual(desktop.protocol, 0)


if __name__ == "__main__":
    unittest.main()
