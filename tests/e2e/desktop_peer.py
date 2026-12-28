"""Desktop side of the end-to-end test.

Runs the real desktop Bluetooth client (`BleChatClient`) with the GATT server
replaced by a pipe: packets leave on stdout and arrive on stdin as JSON
lines, so a browser running the iPhone bridge page can sit on the other end.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))

import ble_client  # noqa: E402

_out_lock = threading.Lock()


def emit(obj: dict) -> None:
    with _out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


class _Characteristic:
    def __init__(self, uuid: str) -> None:
        self.uuid = uuid
        self.value = None


class FakeGattServer:
    """Stands in for bless.BlessServer."""

    instance: "FakeGattServer | None" = None

    def __init__(self, name: str, loop=None) -> None:
        self.name = name
        self.characteristics: dict[str, _Characteristic] = {}
        self.read_request_func = None
        self.write_request_func = None
        FakeGattServer.instance = self

    async def add_new_service(self, uuid: str) -> None:
        self.service = uuid

    async def add_new_characteristic(self, service_uuid, char_uuid, properties, value, permissions) -> None:
        self.characteristics[char_uuid] = _Characteristic(char_uuid)

    async def start(self, **kwargs) -> None:
        emit({"op": "advertising", "name": self.name, "service": self.service})

    async def stop(self) -> None:
        emit({"op": "stopped"})

    def get_characteristic(self, uuid: str) -> _Characteristic:
        return self.characteristics[uuid]

    def update_value(self, service_uuid: str, char_uuid: str) -> bool:
        emit({"op": "notify", "hex": bytes(self.characteristics[char_uuid].value).hex()})
        return True


def main() -> None:
    ble_client.BlessServer = FakeGattServer
    keys: dict[str, str] = {}

    def sink(event: dict) -> None:
        if event.get("type") == "paired":
            keys[event["peer_id"]] = event["key"]
        emit({"op": "event", "event": event})

    client = ble_client.BleChatClient(sink)
    client.configure("desktop-e2e", "Mac di prova", "2.0.0", keys={})
    client.start()
    client.set_mode(ble_client.MODE_IPHONE)

    image_path = Path(tempfile.mkdtemp()) / "shot.png"
    from PIL import Image

    Image.effect_noise((640, 480), 80).convert("RGB").save(image_path)

    for line in sys.stdin:
        msg = json.loads(line)
        op = msg["op"]
        if op == "write":
            server = FakeGattServer.instance
            char = server.characteristics[ble_client.HOSTED_TO_DESKTOP_UUID]
            server.write_request_func(char, bytearray.fromhex(msg["hex"]))
        elif op == "prompt":
            request_id = client.send_prompt(
                msg["prompt"],
                model=msg.get("model"),
                image_path=str(image_path) if msg.get("image") else None,
                context_blocks=msg.get("context"),
                memory_turns=msg.get("memory"),
                enable_web_search=bool(msg.get("web")),
                thinking_enabled=bool(msg.get("thinking")),
                include_thoughts=bool(msg.get("thinking")),
            )
            emit({"op": "request", "id": request_id, "tag": msg.get("tag")})
        elif op == "cancel":
            client.cancel_request(msg["id"])
        elif op == "containers":
            client.request_container_list()
        elif op == "quit":
            break
    client.stop()


if __name__ == "__main__":
    main()
