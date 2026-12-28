"""Python binding for the AirBridge protocol core (Rust, compiled to WebAssembly).

The protocol logic lives in ``/protocol``; this module only moves bytes in
and out of the WebAssembly instance. A ``Session`` is sans-IO: feed it the
packets that arrive and the clock, pull the packets to write and the events.
"""
from __future__ import annotations

import json
import struct
import sys
import time
from pathlib import Path
from typing import Any

import wasmtime

OP_LINK_UP = 1
OP_RECEIVE = 2
OP_SEND_JSON = 3
OP_SEND_BUNDLE = 4
OP_TICK = 5
OP_PING = 6
OP_SET_PAIRING_CODE = 7
OP_SUBMIT_CODE = 8
OP_SET_KEY = 9

WASM_NAME = "airbridge_protocol.wasm"


def _wasm_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / WASM_NAME


class ProtocolError(RuntimeError):
    pass


class Protocol:
    """One WebAssembly instance; create sessions from it. Not thread-safe."""

    def __init__(self, wasm_path: str | Path | None = None) -> None:
        engine = wasmtime.Engine()
        module = wasmtime.Module.from_file(engine, str(wasm_path or _wasm_path()))
        self._store = wasmtime.Store(engine)
        exports = wasmtime.Instance(self._store, module, []).exports(self._store)
        self._memory = exports["memory"]
        self._fn = {name: exports[name] for name in (
            "ab_alloc", "ab_free", "ab_new", "ab_drop", "ab_call", "ab_poll_packet",
            "ab_poll_event", "ab_out_ptr", "ab_out_len", "ab_protocol", "ab_pending_packets",
        )}

    def _call(self, name: str, *args: Any) -> Any:
        return self._fn[name](self._store, *args)

    def _read(self) -> bytes:
        ptr = self._call("ab_out_ptr")
        length = self._call("ab_out_len")
        return bytes(self._memory.read(self._store, ptr, ptr + length))

    def _with_input(self, data: bytes, fn: Any) -> Any:
        ptr = self._call("ab_alloc", len(data))
        try:
            if data:
                self._memory.write(self._store, data, ptr)
            return fn(ptr, len(data))
        finally:
            self._call("ab_free", ptr, len(data))

    def create_session(self, config: dict[str, Any]) -> "Session":
        raw = json.dumps(config, separators=(",", ":")).encode("utf-8")
        handle = self._with_input(raw, lambda ptr, length: self._call("ab_new", ptr, length))
        if handle < 0:
            raise ProtocolError(self._read().decode("utf-8", "replace"))
        return Session(self, handle)


def _to_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class Session:
    def __init__(self, protocol: Protocol, handle: int) -> None:
        self._p = protocol
        self._handle = handle
        self._closed = False

    @staticmethod
    def now_ms() -> float:
        return time.monotonic() * 1000.0

    def _op(self, op: int, data: Any = None) -> None:
        raw = _to_bytes(data)
        rc = self._p._with_input(
            raw, lambda ptr, length: self._p._call("ab_call", self._handle, op, self.now_ms(), ptr, length)
        )
        if rc != 0:
            raise ProtocolError(self._p._read().decode("utf-8", "replace"))

    def link_up(self, entropy: bytes) -> None:
        """Start the handshake. ``entropy``: 64 fresh random bytes, for the keys too."""
        self._op(OP_LINK_UP, entropy)

    def receive(self, packet: bytes) -> None:
        self._op(OP_RECEIVE, packet)

    def send_json(self, message: Any) -> None:
        self._op(OP_SEND_JSON, message)

    def send_bundle(self, metadata: Any, image: bytes) -> None:
        meta = _to_bytes(metadata)
        self._op(OP_SEND_BUNDLE, struct.pack("<I", len(meta)) + meta + bytes(image))

    def tick(self) -> None:
        self._op(OP_TICK)

    def ping(self) -> None:
        self._op(OP_PING)

    def set_pairing_code(self, code: str) -> None:
        self._op(OP_SET_PAIRING_CODE, code)

    def submit_code(self, code: str) -> None:
        self._op(OP_SUBMIT_CODE, code)

    def set_key(self, peer_id: str, key_hex: str | None) -> None:
        self._op(OP_SET_KEY, f"{peer_id}\n{key_hex or ''}")

    @property
    def protocol(self) -> int:
        """0 = handshake pending, 1 = legacy protocol, 2 = protocol v2."""
        return self._p._call("ab_protocol", self._handle)

    @property
    def pending_packets(self) -> int:
        return self._p._call("ab_pending_packets", self._handle)

    def poll_packet(self) -> bytes | None:
        if self._p._call("ab_poll_packet", self._handle, self.now_ms()) < 0:
            return None
        return self._p._read()

    def poll_event(self) -> dict[str, Any] | None:
        """Next event: ``{"kind": "event", "event": ...}`` or
        ``{"kind": "message", "message": {...}, "image": bytes | None}``."""
        if self._p._call("ab_poll_event", self._handle) < 0:
            return None
        out = self._p._read()
        (json_len,) = struct.unpack_from("<I", out, 1)
        payload = json.loads(out[5:5 + json_len].decode("utf-8"))
        if out[0] == 0:
            return {"kind": "event", **payload}
        image = out[5 + json_len:]
        return {"kind": "message", "message": payload, "image": image or None}

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._p._call("ab_drop", self._handle)
