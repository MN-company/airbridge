"""This computer as a Bluetooth LE peripheral, on Windows.

Same small interface as `bless`, which serves macOS and Linux: on Windows it
needs a package that cannot be installed with pip. This uses the official
Windows components that `bleak` already brings.
"""
from __future__ import annotations

import asyncio
from collections import deque
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from winrt.windows.devices.bluetooth import BluetoothError
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicProperties as _Properties,
    GattLocalCharacteristic,
    GattLocalCharacteristicParameters,
    GattProtectionLevel,
    GattReadRequestedEventArgs,
    GattServiceProvider,
    GattServiceProviderAdvertisementStatus as _Status,
    GattServiceProviderAdvertisingParameters,
    GattWriteOption,
    GattWriteRequestedEventArgs,
)
from winrt.windows.storage.streams import DataWriter

GATTCharacteristicProperties = SimpleNamespace(
    read=_Properties.READ, notify=_Properties.NOTIFY, write=_Properties.WRITE,
    write_without_response=_Properties.WRITE_WITHOUT_RESPONSE,
)
GATTAttributePermissions = SimpleNamespace(readable=1, writeable=2)

MAX_IN_FLIGHT = 8  # notifications handed to Windows and not yet confirmed
REASONS = {
    BluetoothError.RADIO_NOT_AVAILABLE: "Bluetooth assente o spento",
    BluetoothError.NOT_SUPPORTED: "questo Bluetooth non può fare da periferica",
    BluetoothError.TRANSPORT_NOT_SUPPORTED: "questo Bluetooth non può fare da periferica",
    BluetoothError.DISABLED_BY_POLICY: "Bluetooth bloccato dall'amministratore",
    BluetoothError.DISABLED_BY_USER: "Bluetooth spento nelle impostazioni di Windows",
}


def _buffer(data: bytes) -> Any:
    writer = DataWriter()
    writer.write_bytes(data)
    return writer.detach_buffer()


def _require(error: BluetoothError) -> None:
    if error != BluetoothError.SUCCESS:
        raise RuntimeError(REASONS.get(error, f"errore Bluetooth di Windows ({error.name})"))


class BlessServer:
    def __init__(self, name: str, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.name = name  # Windows always advertises the name of the computer
        self.read_request_func: Any = None
        self.write_request_func: Any = None
        self._provider: GattServiceProvider | None = None
        self._native: dict[str, GattLocalCharacteristic] = {}
        self._values: dict[str, SimpleNamespace] = {}
        self._in_flight: deque[Any] = deque()

    async def add_new_service(self, uuid: str) -> None:
        try:
            result = await GattServiceProvider.create_async(UUID(uuid))
        except OSError as exc:  # no adapter at all
            raise RuntimeError(f"Bluetooth non disponibile ({exc.strerror or exc})") from exc
        _require(result.error)
        self._provider = result.service_provider

    async def add_new_characteristic(self, _service: str, uuid: str, properties: _Properties, value: Any, _permissions: int) -> None:
        assert self._provider is not None
        parameters = GattLocalCharacteristicParameters()
        parameters.characteristic_properties = _Properties(properties)
        parameters.read_protection_level = GattProtectionLevel.PLAIN
        parameters.write_protection_level = GattProtectionLevel.PLAIN
        result = await self._provider.service.create_characteristic_async(UUID(uuid), parameters)
        _require(result.error)
        native = result.characteristic
        key = str(UUID(uuid))
        self._native[key] = native
        self._values[key] = SimpleNamespace(uuid=key, value=value)
        if properties & _Properties.READ:
            native.add_read_requested(self._on_read)
        if properties & (_Properties.WRITE | _Properties.WRITE_WITHOUT_RESPONSE):
            native.add_write_requested(self._on_write)

    async def start(self) -> None:
        assert self._provider is not None
        parameters = GattServiceProviderAdvertisingParameters()
        parameters.is_connectable = True
        parameters.is_discoverable = True
        self._provider.start_advertising_with_parameters(parameters)
        for _ in range(50):
            status = self._provider.advertisement_status
            if status in (_Status.STARTED, _Status.STARTED_WITHOUT_ALL_ADVERTISEMENT_DATA):
                return
            if status == _Status.ABORTED:
                break
            await asyncio.sleep(0.1)
        raise RuntimeError("Windows non ha reso visibile il computer via Bluetooth")

    async def stop(self) -> None:
        if self._provider is not None:
            self._provider.stop_advertising()
        self._provider = None
        self._native.clear()
        self._in_flight.clear()

    def get_characteristic(self, uuid: str) -> SimpleNamespace:
        return self._values[str(UUID(uuid))]

    async def notify(self, uuid: str, data: bytes) -> None:
        """Send in order. Windows keeps a few packets going, then sets the pace."""
        self._in_flight.append(self._native[str(UUID(uuid))].notify_value_async(_buffer(data)))
        while len(self._in_flight) > MAX_IN_FLIGHT:
            await self._in_flight.popleft()

    # Called by Windows on its own threads.

    def _on_read(self, sender: GattLocalCharacteristic, args: GattReadRequestedEventArgs) -> None:
        deferral = args.get_deferral()
        try:
            value = self.read_request_func(self._values[str(sender.uuid)])
            args.get_request_async().get().respond_with_value(_buffer(bytes(value or b"")))
        finally:
            deferral.complete()

    def _on_write(self, sender: GattLocalCharacteristic, args: GattWriteRequestedEventArgs) -> None:
        deferral = args.get_deferral()
        try:
            request = args.get_request_async().get()
            data = bytes(request.value)
            if request.option == GattWriteOption.WRITE_WITH_RESPONSE:
                request.respond()
            self.write_request_func(self._values[str(sender.uuid)], data)
        finally:
            deferral.complete()
