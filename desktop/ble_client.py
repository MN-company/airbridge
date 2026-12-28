from __future__ import annotations

import asyncio
import io
import mimetypes
import os
import platform
import random
import secrets
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

from airbridge_core import Protocol, ProtocolError, Session

try:
    from PIL import Image, ImageOps, UnidentifiedImageError
except Exception:  # pragma: no cover - Pillow is optional but recommended
    Image = None
    ImageOps = None
    UnidentifiedImageError = Exception

try:  # GATT server, needed only when an iPhone is the bridge
    if platform.system() == "Windows":
        from windows_peripheral import BlessServer, GATTAttributePermissions, GATTCharacteristicProperties
    else:
        from bless import BlessServer, GATTAttributePermissions, GATTCharacteristicProperties
except Exception:  # pragma: no cover - optional dependency
    BlessServer = None
    GATTAttributePermissions = None
    GATTCharacteristicProperties = None

# Phone-hosted link (Android bridge): the phone is the GATT peripheral.
SERVICE_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c01"
WRITE_CHAR_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c02"
NOTIFY_CHAR_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c03"
# Desktop-hosted link (iPhone bridge page): this computer is the peripheral.
HOSTED_SERVICE_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c11"
HOSTED_TO_DESKTOP_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c12"
HOSTED_FROM_DESKTOP_UUID = "8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c13"
HOSTED_ADVERTISED_NAME = "AirBridge"  # <= 10 chars, or macOS drops the service UUID
HOSTED_MAX_PACKET = 180
HOSTED_HANDSHAKE_PACKET = 20

DEFAULT_MAX_PACKET_SIZE = 20
MAX_GATT_ATTRIBUTE_VALUE_BYTES = 512
MAX_IMAGE_BYTES = 140 * 1024
TARGET_IMAGE_BYTES = 56 * 1024
MAX_IMAGE_DIMENSION = 768
MAX_REQUEST_BYTES = 220 * 1024
MAX_CONTAINER_BYTES = 12 * 1024 * 1024
PING_INTERVAL_SECONDS = 30.0
PING_TIMEOUT_SECONDS = 90.0
HOSTED_PING_INTERVAL_SECONDS = 8.0
HOSTED_PING_TIMEOUT_SECONDS = 26.0
MAX_SILENT_ANSWERS = 3  # then an Android phone is not tried again on our own
RECONNECT_BASE_SECONDS = 1.5
RECONNECT_MAX_SECONDS = 8.0
DISCOVERY_INTERVAL_SECONDS = 8.0
TICK_SECONDS = 0.1
QUEUE_REPORTS_FULL = platform.system() == "Darwin"

MODE_AUTO = "auto"
MODE_ANDROID = "android"
MODE_IPHONE = "iphone"
MODES = (MODE_AUTO, MODE_ANDROID, MODE_IPHONE)

DESKTOP_CAPS = ("nack", "crc", "gzip", "bundle", "partial_delta", "bridge_info")

EventSink = Callable[[dict[str, Any]], None]


def iphone_mode_available() -> bool:
    return BlessServer is not None


@dataclass
class _Segment:
    request_id: str
    total: int
    remaining: int
    emit_sent: bool
    reliable: bool


@dataclass
class _Link:
    kind: str  # "android" | "iphone"
    session: Session
    write: Callable[[bytes, bool], Awaitable[None]]
    address: str = ""
    name: str = ""
    max_packet: int = DEFAULT_MAX_PACKET_SIZE
    ready: bool = False
    protocol: int = 0
    caps: tuple[str, ...] = ()
    peer: dict[str, Any] = field(default_factory=dict)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)
    segments: deque[_Segment] = field(default_factory=deque)
    last_pong: float = field(default_factory=time.monotonic)
    last_ping: float = 0.0
    writes: int = 0
    partials: dict[tuple[str, str], str] = field(default_factory=dict)


class BleChatClient:
    def __init__(self, event_sink: EventSink) -> None:
        self._event_sink = event_sink
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._client: BleakClient | None = None
        self._thread_started = False
        self._closing = False
        self._last_connected_address: str | None = None
        self._reconnect_task: asyncio.Task[Any] | None = None
        self._discovery_task: asyncio.Task[Any] | None = None
        self._auto_reconnect_enabled = True
        self._is_windows = platform.system().lower().startswith("windows")
        self._last_scan_results: list[dict[str, str]] = []

        self._protocol: Protocol | None = None
        self._android: _Link | None = None
        self._iphone: _Link | None = None
        self._server: Any = None
        self._mode = MODE_ANDROID
        self._connecting = False
        self._known_addresses: set[str] = set()
        self._device_id = f"desktop-{uuid.uuid4().hex[:16]}"
        self._device_name = platform.node() or "Computer"
        self._app_version = "2.0.0"
        self._keys: dict[str, str] = {}
        self._pairing_code: str | None = None
        self._silent_answers: dict[str, int] = {}

    # ── Lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._thread_started:
            return
        self._closing = False
        self._thread.start()
        self._thread_started = True

    def stop(self) -> None:
        if not self._thread_started:
            return

        self._closing = True
        future = self._run_coro(self._shutdown())
        try:
            future.result(timeout=6)
        except Exception:
            pass

        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2)
        self._thread_started = False

    def configure(
        self,
        device_id: str,
        device_name: str,
        app_version: str,
        keys: dict[str, str] | None = None,
        known_addresses: list[str] | None = None,
    ) -> None:
        """Identity and pairing memory. Call before `set_mode`."""
        self._device_id = device_id or self._device_id
        self._device_name = device_name or self._device_name
        self._app_version = app_version or self._app_version
        self._keys = dict(keys or {})
        self._known_addresses = {a for a in (known_addresses or []) if a}

    def set_mode(self, mode: str) -> None:
        """Which bridges to look for: "auto", "android" or "iphone"."""
        self._run_coro(self._apply_mode(mode if mode in MODES else MODE_AUTO))

    def forget_bridge(self, peer_id: str) -> None:
        self._keys.pop(peer_id, None)
        self._run_coro(self._forget_bridge(peer_id))

    def forget_address(self, address: str) -> None:
        """Stop reconnecting on our own to this Android phone."""
        self._known_addresses.discard(address)
        if self._last_connected_address == address:
            self._last_connected_address = None

    def new_pairing_code(self) -> None:
        self._run_coro(self._issue_pairing_code(None))

    def submit_pairing_code(self, code: str) -> None:
        """The code an Android phone is showing."""
        self._run_coro(self._submit_pairing_code(code))

    def cancel_pairing(self) -> None:
        """Nobody typed the code: leave that phone alone until asked again."""
        self._run_coro(self._drop_phone())

    def scan_devices(self) -> None:
        self._run_coro(self._scan_devices())

    def connect(self, address: str) -> None:
        self._last_connected_address = address
        self._known_addresses.add(address)
        self._silent_answers.pop(address, None)
        self._stop_reconnect()
        self._run_coro(self._connect(address))

    def disconnect(self) -> None:
        self._last_connected_address = None
        self._stop_reconnect()
        self._run_coro(self._disconnect())

    def set_auto_reconnect(self, enabled: bool) -> None:
        self._auto_reconnect_enabled = bool(enabled)
        if not self._auto_reconnect_enabled:
            self._stop_reconnect()

    # ── Requests ──────────────────────────────────────────────────────────

    def send_prompt(
        self,
        prompt: str,
        model: str | None = None,
        image_path: str | None = None,
        image_target_bytes: int | None = None,
        image_max_dimension: int | None = None,
        context_blocks: list[dict[str, Any]] | None = None,
        memory_turns: list[dict[str, str]] | None = None,
        enable_web_search: bool = False,
        thinking_enabled: bool = False,
        thinking_budget: int | None = None,
        include_thoughts: bool = False,
        active_container_id: str | None = None,
        active_container_name: str | None = None,
    ) -> str:
        request_id = str(uuid.uuid4())
        message: dict[str, Any] = {
            "type": "prompt",
            "messageId": request_id,
            "prompt": prompt,
            "enableWebSearch": bool(enable_web_search),
            "thinkingEnabled": bool(thinking_enabled),
            "includeThoughts": bool(include_thoughts),
        }
        if model is not None and model.strip():
            message["model"] = model.strip()
        if isinstance(thinking_budget, int):
            message["thinkingBudget"] = thinking_budget
        if active_container_id is not None:
            message["activeContainerId"] = active_container_id
        if active_container_name is not None and active_container_name.strip():
            message["activeContainerName"] = active_container_name.strip()
        if context_blocks:
            message["contextBlocks"] = context_blocks
        if memory_turns:
            message["conversationMemory"] = memory_turns

        image: bytes | None = None
        if image_path is not None:
            image_file, image, mime_type = self._prepare_image_payload(
                image_path,
                target_bytes=image_target_bytes,
                max_dimension=image_max_dimension,
            )
            message["imageMimeType"] = mime_type
            message["imageName"] = image_file.name

        self._run_coro(self._send_message(message, image, request_id, limit=MAX_REQUEST_BYTES))
        return request_id

    def request_container_list(self) -> str:
        request_id = str(uuid.uuid4())
        message = {"type": "list_containers", "messageId": request_id}
        self._run_coro(self._send_message(message, None, request_id, needs="containers"))
        return request_id

    def send_container(self, container_dict: dict[str, Any]) -> str:
        """Transfer a full container to the bridge. Returns request_id for ACK matching.

        `terms` are stripped from chunks: the bridge recomputes them from `text`.
        """
        request_id = str(uuid.uuid4())
        lean_chunks = [
            {"source": ch["source"], "page": ch.get("page", 0), "text": ch["text"]}
            for ch in container_dict.get("chunks", [])
        ]
        message = {
            "type": "load_container",
            "messageId": request_id,
            "containerId": container_dict["id"],
            "containerName": container_dict["name"],
            "chunks": lean_chunks,
        }
        self._run_coro(
            self._send_message(
                message, None, request_id, reliable=True, needs="containers", limit=MAX_CONTAINER_BYTES
            )
        )
        return request_id

    def cancel_request(self, target_message_id: str) -> str:
        target_id = target_message_id.strip()
        if not target_id:
            raise ValueError("target_message_id is required")
        request_id = str(uuid.uuid4())
        message = {"type": "cancel", "messageId": request_id, "targetMessageId": target_id}
        self._run_coro(self._send_message(message, None, request_id))
        return request_id

    # ── Plumbing ──────────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run_coro(self, coro: Any) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def _emit(self, event: dict[str, Any]) -> None:
        self._event_sink(event)

    def _core(self) -> Protocol:
        if self._protocol is None:
            self._protocol = Protocol()
        return self._protocol

    def _active_link(self) -> _Link | None:
        for link in (self._iphone, self._android):
            if link is not None and link.ready:
                return link
        return None

    async def _shutdown(self) -> None:
        self._stop_reconnect()
        self._stop_discovery()
        await self._stop_hosted_link()
        await self._disconnect(silent=True)

    async def _apply_mode(self, mode: str) -> None:
        self._mode = mode
        if mode in (MODE_AUTO, MODE_IPHONE):
            await self._start_hosted_link(quiet=mode == MODE_AUTO)
        else:
            await self._stop_hosted_link()
        if mode in (MODE_AUTO, MODE_ANDROID):
            self._start_discovery()
        else:
            self._stop_discovery()
            self._stop_reconnect()
            await self._disconnect(silent=self._android is None)

    async def _send_message(
        self,
        message: dict[str, Any],
        image: bytes | None,
        request_id: str,
        reliable: bool = False,
        needs: str | None = None,
        limit: int | None = None,
    ) -> None:
        link = self._active_link()
        if link is None:
            self._emit({"type": "error", "text": "Non collegato a nessun telefono"})
            return
        if needs is not None and needs not in link.caps:
            self._emit({"type": "error", "text": "Il telefono collegato non supporta questa funzione"})
            return
        before = link.session.pending_packets
        try:
            if image is not None:
                link.session.send_bundle(message, image)
            else:
                link.session.send_json(message)
        except ProtocolError as exc:
            self._emit({"type": "error", "text": f"Invio fallito: {exc}"})
            return
        packets = max(link.session.pending_packets - before, 1)
        if limit is not None and packets * link.max_packet > limit * 1.2:
            self._emit(
                {
                    "type": "status",
                    "text": f"Richiesta molto grande ({packets} pacchetti Bluetooth): riduci testo, contesto o immagine.",
                }
            )
        elif packets > 220:
            self._emit({"type": "status", "text": f"Invio di una richiesta grande ({packets} pacchetti Bluetooth)..."})
        link.segments.append(_Segment(request_id, packets, packets, True, reliable))
        link.wake.set()

    # ── Link machinery shared by both transports ──────────────────────────

    def _start_link(self, link: _Link) -> None:
        link.session.link_up(os.urandom(64))
        link.tasks = [
            self._loop.create_task(self._pump(link)),
            self._loop.create_task(self._ticker(link)),
        ]
        link.wake.set()

    def _stop_link(self, link: _Link | None) -> None:
        if link is None:
            return
        for task in link.tasks:
            if not task.done():
                task.cancel()
        link.tasks = []
        link.ready = False
        link.session.close()

    def _feed(self, link: _Link, packet: bytes) -> None:
        try:
            link.session.receive(packet)
        except ProtocolError as exc:
            self._emit({"type": "error", "text": f"Pacchetto non valido dal telefono: {exc}"})
            return
        self._drain(link)

    async def _pump(self, link: _Link) -> None:
        while True:
            packet = link.session.poll_packet()
            if packet is None:
                link.wake.clear()
                await link.wake.wait()
                continue
            reliable = bool(link.segments and link.segments[0].reliable)
            try:
                await link.write(packet, reliable)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Protocol v2 resends what the other side reports missing.
                self._emit({"type": "status", "text": f"Scrittura Bluetooth fallita: {exc}"})
                await asyncio.sleep(0.25)
                continue
            is_data = packet[0] == 1 or (packet[0] == 2 and len(packet) > 1 and packet[1] == 0)
            if is_data and link.segments:
                self._account(link)

    def _account(self, link: _Link) -> None:
        segment = link.segments[0]
        segment.remaining -= 1
        done = segment.total - segment.remaining
        step = max(segment.total // 12, 1)
        if segment.total > 12 and (done % step == 0 or segment.remaining <= 0):
            self._emit(
                {
                    "type": "transfer_progress",
                    "request_id": segment.request_id,
                    "current_packets": done,
                    "total_packets": segment.total,
                    "percent": int((done / segment.total) * 100),
                }
            )
        if segment.remaining <= 0:
            link.segments.popleft()
            if segment.emit_sent:
                self._emit({"type": "sent", "request_id": segment.request_id})

    async def _ticker(self, link: _Link) -> None:
        hosted = link.kind == "iphone"
        interval = HOSTED_PING_INTERVAL_SECONDS if hosted else PING_INTERVAL_SECONDS
        timeout = HOSTED_PING_TIMEOUT_SECONDS if hosted else PING_TIMEOUT_SECONDS
        while True:
            await asyncio.sleep(TICK_SECONDS)
            try:
                link.session.tick()
            except ProtocolError:
                pass
            self._drain(link)
            if not link.ready:
                continue
            now = time.monotonic()
            if now - link.last_pong > timeout:
                self._emit(
                    {
                        "type": "link_status",
                        "state": "timeout",
                        "text": f"Collegamento scaduto ({now - link.last_pong:.0f}s senza risposta)",
                    }
                )
                if hosted:
                    link.ready = False
                    link.partials.clear()
                    self._emit({"type": "disconnected"})
                else:
                    client = self._client
                    if client is not None:
                        try:
                            await client.disconnect()
                        except Exception:
                            pass
                    return
            elif now - link.last_ping >= interval:
                link.last_ping = now
                link.session.ping()
                link.wake.set()

    def _drain(self, link: _Link) -> None:
        while True:
            event = link.session.poll_event()
            if event is None:
                break
            if event["kind"] == "message":
                self._on_message(link, event["message"])
            else:
                self._on_core_event(link, event)
        link.wake.set()

    def _on_message(self, link: _Link, message: dict[str, Any]) -> None:
        mtype = message.get("type")
        message_id = str(message.get("messageId", ""))
        if mtype == "partial" and "delta" in message:
            # v2 bridges stream increments; the app shows the text so far.
            key = (message_id, str(message.get("channel", "answer")))
            text = link.partials.get(key, "") + str(message.get("delta", ""))
            link.partials[key] = text
            message = {**message, "text": text}
        elif mtype in ("result", "error") or (
            mtype == "status" and str(message.get("state", "")).startswith("canceled")
        ):
            for key in [k for k in link.partials if k[0] == message_id]:
                link.partials.pop(key, None)
        self._emit({"type": "incoming", "message": message})

    def _on_core_event(self, link: _Link, event: dict[str, Any]) -> None:
        name = event.get("event")
        if name == "ready":
            peer = event.get("peer") or {}
            link.ready = True
            link.protocol = int(event.get("protocol", 2))
            link.peer = peer
            link.max_packet = int(event.get("maxPacket") or link.max_packet)
            link.caps = tuple(peer.get("caps") or ())
            link.last_pong = time.monotonic()
            link.last_ping = time.monotonic()
            if peer.get("deviceName"):
                link.name = str(peer["deviceName"])
            self._emit(
                {
                    "type": "connected",
                    "address": link.address,
                    "device": link.name or link.address,
                    "max_packet_size": link.max_packet,
                    "bridge": link.kind,
                    "protocol": link.protocol,
                    "encrypted": bool(event.get("encrypted")),
                    "caps": list(link.caps),
                    "default_model": str(peer.get("defaultModel") or ""),
                }
            )
            self._emit({"type": "link_status", "state": "healthy", "text": "Collegamento attivo"})
            self._silent_answers.pop(link.address, None)
            self._emit({"type": "pairing_closed"})
        elif name == "pong":
            link.last_pong = time.monotonic()
            quality: dict[str, Any] = {"type": "link_quality"}
            if isinstance(event.get("rttMs"), (int, float)):
                quality["rtt_ms"] = int(event["rttMs"])
            self._emit(quality)
        elif name == "pairing_started":
            peer = event.get("peer") or {}
            self._loop.create_task(self._issue_pairing_code(str(peer.get("deviceName") or "iPhone")))
        elif name == "need_code":  # Android: the phone shows it, we type it
            peer = event.get("peer") or {}
            self._emit(
                {
                    "type": "pairing_code_needed",
                    "peer": str(peer.get("deviceName") or "Il telefono"),
                    "problem": {
                        "bad_code": "Codice sbagliato, riprova.",
                        "no_code": "Il telefono non mostra ancora un codice: aspetta che compaia.",
                    }.get(str(event.get("reason")), ""),
                }
            )
        elif name == "pairing_attempt_failed":
            self._emit(
                {
                    "type": "status",
                    "text": f"Codice di abbinamento sbagliato ({event.get('attemptsLeft', 0)} tentativi rimasti)",
                }
            )
        elif name == "paired":
            peer = event.get("peer") or {}
            peer_id = str(event.get("peerId", ""))
            key = str(event.get("key", ""))
            if peer_id and key:
                self._keys[peer_id] = key
                self._pairing_code = None
                self._emit(
                    {
                        "type": "paired",
                        "peer_id": peer_id,
                        "key": key,
                        "bridge": link.kind,
                        "name": str(peer.get("deviceName") or ("iPhone" if link.kind == "iphone" else "Android")),
                    }
                )
        elif name == "auth_failed":
            self._pairing_code = None
            reason = str(event.get("reason"))
            self._emit({"type": "pairing_closed"})
            self._emit({"type": "error", "text": self._refusal_text(link, reason)})
            if link.kind == "android":
                gave_up = self._gave_up_on(link.address) or reason != "handshake_timeout"
                self._loop.create_task(self._drop_phone(forget=gave_up))
        elif name == "link_reset":
            link.ready = False
            link.partials.clear()
            self._emit({"type": "status", "text": "L'iPhone si sta ricollegando..."})
        elif name in ("message_lost", "send_failed"):
            self._emit({"type": "status", "text": "Un messaggio Bluetooth è andato perso: riprova se la risposta non arriva."})

    def _gave_up_on(self, address: str) -> bool:
        """Counts a connection that never got verified; three in a row are enough."""
        self._silent_answers[address] = self._silent_answers.get(address, 0) + 1
        return self._silent_answers[address] >= MAX_SILENT_ANSWERS

    @staticmethod
    def _refusal_text(link: _Link, reason: str) -> str:
        phone = "l'iPhone" if link.kind == "iphone" else "il telefono"
        old = (
            "La pagina sull'iPhone è di una versione precedente: ricaricala in Bluefy."
            if link.kind == "iphone"
            else "Il telefono non risponde in modo cifrato: aggiorna l'app AirBridge su Android."
        )
        return {
            "locked": f"Troppi codici sbagliati. Aspetta mezzo minuto, poi ricollega {phone}.",
            "peer_too_old": old,
            "handshake_timeout": old,
        }.get(reason, f"Abbinamento non riuscito ({reason})")

    # ── Android bridge: this computer is the GATT central ─────────────────

    async def _scan(self, timeout: float) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        target_uuid = SERVICE_UUID.lower()
        try:
            discovered = await BleakScanner.discover(timeout=timeout, return_adv=True, service_uuids=[SERVICE_UUID])
            for device, adv_data in discovered.values():
                service_uuids = {value.lower() for value in (adv_data.service_uuids or [])}
                if service_uuids and target_uuid not in service_uuids:
                    continue
                found.append({"name": device.name or adv_data.local_name or "Device", "address": device.address})
        except TypeError:
            # Backward-compatible fallback if the backend does not support return_adv.
            for device in await BleakScanner.discover(timeout=timeout, service_uuids=[SERVICE_UUID]):
                found.append({"name": device.name or "Unknown", "address": device.address})
        return found

    async def _scan_devices(self) -> None:
        self._emit({"type": "status", "text": "Ricerca dei telefoni in corso..."})
        try:
            payload = await self._scan(6.0)
            self._last_scan_results = list(payload)
            self._emit({"type": "scan_result", "devices": payload})
            if not payload:
                self._emit(
                    {
                        "type": "status",
                        "text": "Nessun telefono Android trovato. Tieni attivo il servizio sul telefono e riprova.",
                    }
                )
        except Exception as exc:
            self._emit({"type": "error", "text": f"Ricerca fallita: {exc}"})

    def _start_discovery(self) -> None:
        if self._discovery_task is None or self._discovery_task.done():
            self._discovery_task = self._loop.create_task(self._discovery_loop())

    def _stop_discovery(self) -> None:
        task = self._discovery_task
        self._discovery_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _discovery_loop(self) -> None:
        """Autodiscovery: connect on our own to a phone we have used before."""
        while not self._closing:
            busy = (
                self._connecting
                or self._active_link() is not None
                or self._android is not None  # connected, waiting for the code
                or (self._reconnect_task is not None and not self._reconnect_task.done())
            )
            if not busy:
                try:
                    found = await self._scan(4.0)
                except Exception:
                    found = []
                if found and found != self._last_scan_results:
                    self._last_scan_results = list(found)
                    self._emit({"type": "scan_result", "devices": found})
                known = [d for d in found if d["address"] in self._known_addresses]
                if known and self._active_link() is None and not self._connecting:
                    address = known[0]["address"]
                    self._last_connected_address = address
                    await self._connect(address, from_reconnect=True)
            await asyncio.sleep(DISCOVERY_INTERVAL_SECONDS + random.uniform(0.0, 1.0))

    async def _connect(self, address: str, from_reconnect: bool = False) -> None:
        self._connecting = True
        try:
            await self._connect_inner(address, from_reconnect)
        finally:
            self._connecting = False

    async def _connect_inner(self, address: str, from_reconnect: bool) -> None:
        await self._disconnect(silent=True)
        if from_reconnect:
            self._emit({"type": "status", "text": f"Collegamento automatico a {address}..."})
        else:
            self._emit({"type": "status", "text": f"Collegamento a {address}..."})

        try:
            client = BleakClient(address, disconnected_callback=self._on_disconnected)
            await client.connect(timeout=15.0)

            write_char = client.services.get_characteristic(WRITE_CHAR_UUID)
            if write_char is None:
                raise RuntimeError("Write characteristic not found on device")

            write_size = getattr(write_char, "max_write_without_response_size", DEFAULT_MAX_PACKET_SIZE)
            if not isinstance(write_size, int) or write_size < DEFAULT_MAX_PACKET_SIZE:
                write_size = DEFAULT_MAX_PACKET_SIZE
            max_packet = min(write_size, MAX_GATT_ATTRIBUTE_VALUE_BYTES)

            session = self._core().create_session(
                {
                    "gattRole": "central",
                    "role": "client",
                    "app": "desktop",
                    "appVersion": self._app_version,
                    "caps": list(DESKTOP_CAPS),
                    "deviceId": self._device_id,
                    "deviceName": self._device_name,
                    "maxPacket": max_packet,
                    "handshakePacket": DEFAULT_MAX_PACKET_SIZE,
                    "keys": dict(self._keys),
                }
            )
            link = _Link(
                kind="android",
                session=session,
                write=self._write_to_phone,
                address=address,
                name=(client.address or address).strip(),
                max_packet=max_packet,
            )
            self._client = client
            self._android = link
            await client.start_notify(NOTIFY_CHAR_UUID, self._on_notification)
            self._last_connected_address = address
            self._known_addresses.add(address)
            self._stop_reconnect()
            # "connected" is emitted once the phone is verified.
            self._start_link(link)
        except Exception as exc:
            self._stop_link(self._android)
            self._android = None
            self._client = None
            if from_reconnect:
                self._emit({"type": "status", "text": f"Collegamento automatico fallito: {exc}"})
            else:
                self._emit({"type": "error", "text": f"Collegamento fallito: {exc}"})
                if self._auto_reconnect_enabled and self._last_connected_address == address:
                    self._start_reconnect()

    async def _write_to_phone(self, packet: bytes, reliable: bool) -> None:
        client = self._client
        link = self._android
        if client is None or link is None or not client.is_connected:
            raise RuntimeError("telefono non collegato")
        backlog = link.session.pending_packets
        try:
            await client.write_gatt_char(WRITE_CHAR_UUID, packet, response=reliable)
        except BleakError:
            await client.write_gatt_char(WRITE_CHAR_UUID, packet, response=True)
            return
        link.writes += 1
        if not reliable:  # acknowledged writes set the pace by themselves
            if self._is_windows:
                every, delay = (16, 0.0008) if backlog > 140 else (8, 0.0012)
            else:
                every, delay = (12, 0.0015) if backlog > 140 else (5, 0.003)
            if link.writes % every == 0:
                await asyncio.sleep(delay)

    def _on_notification(self, _: Any, data: bytearray) -> None:
        link = self._android
        if link is not None:
            self._feed(link, bytes(data))

    async def _disconnect(self, silent: bool = False) -> None:
        link = self._android
        self._android = None
        self._stop_link(link)
        if self._client is None:
            return

        client = self._client
        self._client = None

        try:
            if client.is_connected:
                try:
                    await client.stop_notify(NOTIFY_CHAR_UUID)
                except Exception:
                    pass
                await client.disconnect()
        finally:
            if not silent:
                self._emit({"type": "disconnected"})

    def _on_disconnected(self, _: BleakClient) -> None:
        self._loop.call_soon_threadsafe(self._handle_phone_lost)

    def _handle_phone_lost(self) -> None:
        if self._client is None and self._android is None:
            return
        self._client = None
        link = self._android
        self._android = None
        waiting_code = link is not None and not link.ready
        self._stop_link(link)
        self._emit({"type": "pairing_closed"})
        self._emit({"type": "disconnected"})
        if waiting_code and link is not None and self._gave_up_on(link.address):
            self.forget_address(link.address)
        self._start_reconnect()

    def _start_reconnect(self) -> None:
        if self._closing or self._last_connected_address is None or not self._auto_reconnect_enabled:
            return
        if self._mode == MODE_IPHONE:
            return
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._reconnect_task = self._loop.create_task(self._reconnect_loop(self._last_connected_address))

    def _stop_reconnect(self) -> None:
        task = self._reconnect_task
        self._reconnect_task = None
        if task is not None and not task.done():
            task.cancel()

    async def _reconnect_loop(self, address: str) -> None:
        attempt = 1
        current_address = address
        while not self._closing:
            if self._client is not None and self._client.is_connected:
                return
            if self._last_connected_address != current_address and self._last_connected_address != address:
                return

            self._emit({"type": "status", "text": f"Ricollegamento automatico, tentativo {attempt}..."})
            await self._connect(current_address, from_reconnect=True)
            if self._client is not None and self._client.is_connected:
                return

            if attempt >= 2:
                discovered_address = await self._discover_known_device(address)
                if discovered_address is not None and discovered_address != current_address:
                    current_address = discovered_address
                    self._last_connected_address = discovered_address
                    self._emit(
                        {
                            "type": "status",
                            "text": f"Telefono noto ritrovato a {discovered_address}, riprovo...",
                        }
                    )

            base_backoff = min(RECONNECT_BASE_SECONDS * (1.6 ** (attempt - 1)), RECONNECT_MAX_SECONDS)
            # Small jitter reduces reconnect collisions in multi-client scenarios.
            await asyncio.sleep(base_backoff + random.uniform(0.0, 0.4))
            attempt += 1

    async def _discover_known_device(self, preferred_address: str) -> str | None:
        try:
            matches = await self._scan(4.0)
        except Exception:
            return None
        if matches:
            self._last_scan_results = matches
        for device in matches:
            if device["address"] == preferred_address:
                return preferred_address
        if len(matches) == 1 and matches[0]["address"] in self._known_addresses:
            return matches[0]["address"]
        return None

    # ── iPhone bridge: this computer is the GATT peripheral ───────────────

    async def _start_hosted_link(self, quiet: bool = False) -> None:
        if self._server is not None:
            return
        if BlessServer is None:
            if not quiet:
                self._emit(
                    {
                        "type": "error",
                        "text": "Modalità iPhone non disponibile: manca un componente. Chiudi e riapri AirBridge dallo script di avvio.",
                    }
                )
            return
        try:
            server = BlessServer(name=HOSTED_ADVERTISED_NAME, loop=self._loop)
            server.read_request_func = lambda characteristic, **_: characteristic.value
            server.write_request_func = self._on_hosted_write
            await server.add_new_service(HOSTED_SERVICE_UUID)
            await server.add_new_characteristic(
                HOSTED_SERVICE_UUID,
                HOSTED_TO_DESKTOP_UUID,
                GATTCharacteristicProperties.write | GATTCharacteristicProperties.write_without_response,
                None,
                GATTAttributePermissions.writeable,
            )
            await server.add_new_characteristic(
                HOSTED_SERVICE_UUID,
                HOSTED_FROM_DESKTOP_UUID,
                GATTCharacteristicProperties.notify | GATTCharacteristicProperties.read,
                None,
                GATTAttributePermissions.readable,
            )
            try:
                await server.start(prioritize_local_name=False)
            except TypeError:
                await server.start()
        except Exception as exc:
            self._emit({"type": "error", "text": f"Modalità iPhone non avviata: {exc}"})
            return

        session = self._core().create_session(
            {
                "gattRole": "peripheral",
                "role": "client",
                "app": "desktop",
                "appVersion": self._app_version,
                "caps": list(DESKTOP_CAPS),
                "deviceId": self._device_id,
                "deviceName": self._device_name,
                "maxPacket": HOSTED_MAX_PACKET,
                "handshakePacket": HOSTED_HANDSHAKE_PACKET,
                "keys": dict(self._keys),
            }
        )
        self._server = server
        self._iphone = _Link(
            kind="iphone",
            session=session,
            write=self._write_to_iphone,
            address="iphone",
            name="iPhone",
            max_packet=HOSTED_MAX_PACKET,
        )
        self._start_link(self._iphone)
        self._emit({"type": "hosted_link", "state": "listening"})
        if not quiet:
            self._emit({"type": "status", "text": "In attesa dell'iPhone: apri la pagina AirBridge in Bluefy e tocca Collega."})

    async def _stop_hosted_link(self) -> None:
        server = self._server
        link = self._iphone
        self._server = None
        self._iphone = None
        was_ready = bool(link and link.ready)
        self._stop_link(link)
        if server is not None:
            try:
                await server.stop()
            except Exception:
                pass
            self._emit({"type": "hosted_link", "state": "stopped"})
        if was_ready:
            self._emit({"type": "disconnected"})

    def _on_hosted_write(self, characteristic: Any, value: Any, **_: Any) -> None:
        packet = bytes(value)
        try:
            characteristic.value = value
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._feed_hosted, packet)

    def _feed_hosted(self, packet: bytes) -> None:
        link = self._iphone
        if link is not None:
            self._feed(link, packet)

    async def _write_to_iphone(self, packet: bytes, _reliable: bool) -> None:
        server = self._server
        if server is None:
            raise RuntimeError("modalità iPhone non attiva")
        if hasattr(server, "notify"):  # Windows: it tells when there is room
            await server.notify(HOSTED_FROM_DESKTOP_UUID, packet)
            return
        characteristic = server.get_characteristic(HOSTED_FROM_DESKTOP_UUID)
        for _ in range(320):
            characteristic.value = bytearray(packet)
            # CoreBluetooth returns False while its transmit queue is full, so
            # there the queue sets the pace. The others never say no: wait a
            # little after each packet instead.
            if server.update_value(HOSTED_SERVICE_UUID, HOSTED_FROM_DESKTOP_UUID) is not False:
                await asyncio.sleep(0 if QUEUE_REPORTS_FULL else 0.004)
                return
            await asyncio.sleep(0.005)
        raise RuntimeError("coda delle notifiche piena")

    async def _issue_pairing_code(self, peer_name: str | None) -> None:
        link = self._iphone
        if link is None:
            return
        if peer_name is None or self._pairing_code is None:
            self._pairing_code = f"{secrets.randbelow(1_000_000):06d}"
        link.session.set_pairing_code(self._pairing_code)
        self._emit({"type": "pairing_code", "code": self._pairing_code, "peer": peer_name or "iPhone"})

    async def _submit_pairing_code(self, code: str) -> None:
        link = self._android
        if link is None:
            self._emit({"type": "error", "text": "Il telefono si è scollegato: collegalo di nuovo."})
            return
        try:
            link.session.submit_code(code)
        except ProtocolError:
            return  # typed twice, or the phone already gave up
        link.wake.set()

    async def _drop_phone(self, forget: bool = True) -> None:
        link = self._android
        if link is not None and forget:
            self.forget_address(link.address)
        await self._disconnect()

    async def _forget_bridge(self, peer_id: str) -> None:
        link = self._iphone
        if link is not None:
            link.session.set_key(peer_id, None)

    # ── Images ────────────────────────────────────────────────────────────

    def _prepare_image_payload(
        self,
        image_path: str,
        target_bytes: int | None = None,
        max_dimension: int | None = None,
    ) -> tuple[Path, bytes, str]:
        target_limit = max(8 * 1024, int(target_bytes or TARGET_IMAGE_BYTES))
        max_dim = max(256, int(max_dimension or MAX_IMAGE_DIMENSION))
        image_file = Path(image_path)
        try:
            raw = image_file.read_bytes()
        except OSError as exc:
            raise ValueError(f"Cannot read image file: {exc}") from exc

        if not raw:
            raise ValueError("Selected image is empty")

        mime_type, _ = mimetypes.guess_type(image_path)
        if mime_type is None or not mime_type.startswith("image/"):
            raise ValueError("Selected file is not a supported image format")

        if len(raw) <= target_limit:
            return image_file, raw, mime_type

        if Image is None:
            if len(raw) > MAX_IMAGE_BYTES:
                raise ValueError(
                    "Image too large for BLE bridge. Install Pillow or use a smaller image "
                    f"(<= {MAX_IMAGE_BYTES // 1024} KB)."
                )
            return image_file, raw, mime_type

        optimized = self._optimize_image_to_jpeg(
            image_file,
            target_bytes=target_limit,
            max_dimension=max_dim,
        )
        if optimized is not None:
            optimized_bytes, optimized_mime = optimized
            raw = optimized_bytes
            mime_type = optimized_mime

        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError(
                f"Image too large after optimization ({len(raw)} bytes). "
                f"Use a smaller image (max {MAX_IMAGE_BYTES} bytes)."
            )

        return image_file, raw, mime_type

    def _optimize_image_to_jpeg(
        self,
        image_file: Path,
        target_bytes: int = TARGET_IMAGE_BYTES,
        max_dimension: int = MAX_IMAGE_DIMENSION,
    ) -> tuple[bytes, str] | None:
        try:
            with Image.open(image_file) as img:  # type: ignore[arg-type]
                if ImageOps is not None:
                    img = ImageOps.exif_transpose(img)

                if img.mode in ("RGBA", "LA"):
                    alpha = img.getchannel("A")
                    background = Image.new("RGB", img.size, (255, 255, 255))
                    background.paste(img.convert("RGB"), mask=alpha)
                    img = background
                elif img.mode != "RGB":
                    img = img.convert("RGB")

                if max(img.size) > max_dimension:
                    img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

                png_candidate = self._optimize_text_image_to_png(img, target_bytes=target_bytes)
                if png_candidate is not None:
                    return png_candidate, "image/png"

                best: bytes | None = None
                for quality in (76, 68, 60, 52, 44, 36):
                    buffer = io.BytesIO()
                    img.save(buffer, format="JPEG", quality=quality, optimize=True)
                    candidate = buffer.getvalue()
                    if best is None or len(candidate) < len(best):
                        best = candidate
                    if len(candidate) <= target_bytes:
                        return candidate, "image/jpeg"
                if best is not None:
                    return best, "image/jpeg"
                return None
        except (UnidentifiedImageError, OSError):
            return None

    def _optimize_text_image_to_png(self, img: Image.Image, target_bytes: int) -> bytes | None:
        try:
            grayscale = img.convert("L")
            for colors in (16, 24, 32, 48):
                candidate = grayscale.quantize(colors=colors)
                buffer = io.BytesIO()
                candidate.save(buffer, format="PNG", optimize=True)
                data = buffer.getvalue()
                if len(data) <= int(target_bytes * 1.25):
                    return data
        except Exception:
            return None
        return None
