"""The real Bluetooth client of the computer against an Android phone made of
the same protocol core, with a radio that only exists in memory."""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))

import airbridge_core  # noqa: E402
import ble_client  # noqa: E402

CODE = "135790"


class FakePhone:
    """GATT server side: what ClientLink.kt does with a new connection."""

    def __init__(self, answers: bool = True) -> None:
        self.answers = answers
        self.keys: dict[str, str] = {}
        self.air: list[bytes] = []
        self.got: list[dict] = []
        self.codes_shown = 0

    def client(self, address: str, disconnected_callback=None):
        return FakeBleak(self, address, disconnected_callback)

    def open(self):
        session = airbridge_core.Protocol().create_session({
            "gattRole": "peripheral", "role": "bridge", "app": "android", "deviceId": "droid-1", "deviceName": "Pixel",
            "maxPacket": 120, "handshakePacket": 20, "caps": ["containers"], "keys": self.keys,
        })
        session.link_up(os.urandom(64))
        return session


class FakeBleak:
    def __init__(self, phone: FakePhone, address: str, lost) -> None:
        self.phone, self.address, self.lost = phone, address, lost
        self.is_connected = False
        char = SimpleNamespace(max_write_without_response_size=180)
        self.services = SimpleNamespace(get_characteristic=lambda _uuid: char)

    async def connect(self, timeout: float = 0) -> None:
        self.session = self.phone.open()
        self.is_connected = True

    async def start_notify(self, _uuid, callback) -> None:
        self.notify = callback

    async def stop_notify(self, _uuid) -> None:
        return None

    async def disconnect(self) -> None:
        self.is_connected = False
        self.lost(self)

    async def write_gatt_char(self, _uuid, packet, response=False) -> None:
        self.phone.air.append(bytes(packet))
        if not self.phone.answers:
            return
        self.session.receive(bytes(packet))
        while (event := self.session.poll_event()) is not None:
            if event["kind"] == "message":
                self.phone.got.append(event["message"])
                self.session.send_json({"type": "result", "messageId": event["message"]["messageId"], "text": "segreto due"})
            elif event["event"] == "pairing_started":
                self.phone.codes_shown += 1
                self.session.set_pairing_code(CODE)
            elif event["event"] == "paired":
                self.phone.keys = {event["peerId"]: event["key"]}
        while (reply := self.session.poll_packet()) is not None:
            self.phone.air.append(reply)
            asyncio.get_running_loop().call_soon(self.notify, None, bytearray(reply))


class AndroidLinkTests(unittest.TestCase):
    def start(self, phone: FakePhone, keys: dict[str, str] | None = None) -> ble_client.BleChatClient:
        patcher = mock.patch.object(ble_client, "BleakClient", phone.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.events: list[dict] = []
        client = ble_client.BleChatClient(self.events.append)
        client.configure("desk-1", "Mac", "3.1.0", keys)
        client.start()
        self.addCleanup(client.stop)
        client.connect("AA:BB")
        return client

    def wait(self, kind: str, count: int = 1) -> dict:
        end = time.monotonic() + 8
        while time.monotonic() < end:
            found = [e for e in list(self.events) if e["type"] == kind]
            if len(found) >= count:
                return found[count - 1]
            time.sleep(0.01)
        self.fail(f"no {kind}: {self.events}")

    def test_pairs_with_the_code_of_the_phone_and_talks_encrypted(self) -> None:
        phone = FakePhone()
        client = self.start(phone)
        self.assertEqual(self.wait("pairing_code_needed")["peer"], "Pixel")
        client.submit_pairing_code("000000")
        self.assertIn("sbagliato", self.wait("pairing_code_needed", 2)["problem"])
        client.submit_pairing_code(CODE)
        connected = self.wait("connected")
        self.assertTrue(connected["encrypted"])
        self.assertEqual((connected["bridge"], connected["caps"]), ("android", ["containers"]))
        paired = self.wait("paired")
        self.assertEqual(paired["bridge"], "android")

        client.send_prompt("segreto uno")
        self.assertEqual(self.wait("incoming")["message"]["text"], "segreto due")
        self.assertEqual(phone.got[0]["prompt"], "segreto uno")
        self.assertFalse([p for p in phone.air if b"segreto" in p])
        client.stop()

        # Next time the key is enough.
        shown = phone.codes_shown
        self.start(phone, {paired["peer_id"]: paired["key"]})
        self.assertTrue(self.wait("connected")["encrypted"])
        self.assertEqual(phone.codes_shown, shown)

    def test_a_phone_with_the_old_app_is_refused(self) -> None:
        phone = FakePhone(answers=False)
        fast = mock.patch.object(airbridge_core.Session, "now_ms", staticmethod(lambda: time.monotonic() * 20_000.0))
        fast.start()
        self.addCleanup(fast.stop)
        client = self.start(phone)
        self.assertIn("aggiorna l'app AirBridge su Android", self.wait("error")["text"])
        self.wait("disconnected")
        client.send_prompt("segreto")
        self.wait("error", 2)
        self.assertFalse([p for p in phone.air if b"segreto" in p])

    def test_giving_up_on_the_code_leaves_the_phone_alone(self) -> None:
        client = self.start(FakePhone())
        self.wait("pairing_code_needed")
        client.cancel_pairing()
        self.wait("disconnected")
        self.assertEqual((client._known_addresses, client._last_connected_address), (set(), None))


if __name__ == "__main__":
    unittest.main()
