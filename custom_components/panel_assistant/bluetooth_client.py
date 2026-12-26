"""One Bluetooth device, reached through a panel (protocol section 27).

What Home Assistant's Bluetooth libraries call a backend client. Imported only
with the scanner that offers it, once the ``bluetooth`` component is loaded.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from base64 import b64decode, b64encode
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final

from bleak.assigned_numbers import CHARACTERISTIC_PROPERTIES
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.client import BaseBleakClient, NotifyCallback
from bleak.backends.descriptor import BleakGATTDescriptor
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError

from .transport_protocol import (
    MAX_GATT_CONNECT_MS,
    MAX_GATT_OPERATION_MS,
    MAX_GATT_VALUE_BYTES,
    OUTCOME_APPLIED,
)
from .transport_sessions import CommandOutcome, async_manage_outcome

if TYPE_CHECKING:
    from bleak.args import SizedBuffer
    from bleak.backends.device import BLEDevice

    from .bluetooth_proxy import PanelConnections

# The panel keeps its own time limit; its answer may take this much longer.
_ANSWER_SECONDS: Final = 5.0
_DEFAULT_MTU: Final = 23
_WRITE_HEADER: Final = 3
# The retry library knows a full adapter by the words "connection slot".
_ERRORS: Final = {
    "no_slot": "The panel has no free connection slot",
    "not_found": "The panel has not heard this device yet",
    "timeout": "The device did not answer the panel in time",
    "disconnected": "The device disconnected from the panel",
    "failed": "The device refused the panel's request",
}


class PanelBleakClient(BaseBleakClient):
    """A connection that belongs to one panel session and ends with it."""

    def __init__(
        self,
        address_or_ble_device: BLEDevice | str,
        *,
        live: Callable[[], PanelConnections | None],
        **kwargs: Any,
    ) -> None:
        """Prepare a connection on the session ``live`` returns when it starts."""
        super().__init__(address_or_ble_device, **kwargs)
        self._live = live
        self._connections: PanelConnections | None = None
        # Named afresh for each attempt, so nothing late reaches a newer one.
        self._conn = ""
        self._up = False
        self._mtu = _DEFAULT_MTU
        self._notifying: dict[int, NotifyCallback] = {}

    @property
    def name(self) -> str:
        """The device, as the panel knows it."""
        return self.address

    @property
    def mtu_size(self) -> int:
        """The packet size the panel agreed with the device."""
        return self._mtu

    @property
    def is_connected(self) -> bool:
        """Whether the panel still holds this connection."""
        return self._up

    async def connect(self, pair: bool, **kwargs: Any) -> None:
        """Connect through the panel and read what the device offers."""
        if pair:
            raise NotImplementedError("Pairing through a panel is not supported")
        connections = self._live()
        if connections is None or not connections.free:
            raise BleakError(_ERRORS["no_slot"])
        conn = secrets.token_hex(8)
        self._connections, self._conn = connections, conn
        connections.clients[conn] = self
        limit = min(kwargs.get("timeout", self._timeout), MAX_GATT_CONNECT_MS / 1000)

        def answered(outcome: CommandOutcome) -> None:
            # The attempt was given up here, yet the panel made it after all.
            if conn not in connections.clients:
                connections.release(conn)

        try:
            answer = await self._ask(
                "bluetooth.connect",
                limit,
                on_outcome=answered,
                address=self.address,
                timeout_ms=int(limit * 1000),
            )
            # The end of a connection can be reported before its own answer is
            # read here; it then never becomes a connected client.
            if connections.clients.get(conn) is not self:
                raise BleakError(_ERRORS["disconnected"])
            self._read(answer)
        except BaseException:
            if connections.clients.pop(conn, None) is not None:
                connections.release(conn)
            raise
        self._up = True

    def _read(self, answer: dict[str, Any]) -> None:
        services = BleakGATTServiceCollection()
        try:
            self._mtu = int(answer["mtu"])
            for row in answer["services"]:
                service = BleakGATTService(row, row["handle"], row["uuid"])
                services.add_service(service)
                for item in row["characteristics"]:
                    characteristic = BleakGATTCharacteristic(
                        item,
                        item["handle"],
                        item["uuid"],
                        [
                            name
                            for bit, name in CHARACTERISTIC_PROPERTIES.items()
                            if item["properties"] & bit
                        ],
                        lambda: min(self._mtu - _WRITE_HEADER, MAX_GATT_VALUE_BYTES),
                        service,
                    )
                    services.add_characteristic(characteristic)
                    for part in item["descriptors"]:
                        services.add_descriptor(
                            BleakGATTDescriptor(
                                part, part["handle"], part["uuid"], characteristic
                            )
                        )
        except (KeyError, TypeError, ValueError) as err:
            raise BleakError("The panel's list of services is unreadable") from err
        self.services = services

    async def _ask(
        self,
        op: str,
        seconds: float,
        on_outcome: Callable[[CommandOutcome], None] | None = None,
        **args: Any,
    ) -> dict[str, Any]:
        """Ask the panel about this connection; every failure is a BleakError."""
        assert self._connections is not None
        try:
            outcome = await async_manage_outcome(
                self._connections.hass,
                self._connections.session,
                op,
                seconds + _ANSWER_SECONDS,
                on_outcome=on_outcome,
                args={"conn": self._conn, **args},
            )
        except HomeAssistantError as err:
            raise BleakError(f"The panel did not answer: {err}") from err
        answer = outcome.result
        if outcome.outcome != OUTCOME_APPLIED or not isinstance(answer, dict):
            raise BleakError(f"The panel refused {op}: {outcome.code}")
        if (error := answer.get("error")) is not None:
            text = _ERRORS.get(error, str(error))
            status = answer.get("status")
            raise BleakError(text if status is None else f"{text} (status {status})")
        return answer

    async def _operate(self, action: str, handle: int, **more: Any) -> dict[str, Any]:
        if not self._up:
            raise BleakError("Not connected")
        return await self._ask(
            "bluetooth.gatt",
            MAX_GATT_OPERATION_MS / 1000,
            action=action,
            handle=handle,
            **more,
        )

    async def _value(self, action: str, handle: int) -> bytearray:
        answer = await self._operate(action, handle)
        try:
            return bytearray(b64decode(answer["value"], validate=True))
        except (KeyError, TypeError, ValueError) as err:
            raise BleakError("The panel's value is unreadable") from err

    async def disconnect(self) -> None:
        """End the connection; the panel's slot is free once it reports so."""
        if not self._up:
            return
        self.lost()
        with contextlib.suppress(BleakError):
            await self._ask("bluetooth.disconnect", 0)

    def lost(self) -> None:
        """The connection has ended, whoever ended it."""
        assert self._connections is not None
        self._connections.clients.pop(self._conn, None)
        self._notifying.clear()
        if self._up:
            self._up = False
            if self._disconnected_callback is not None:
                # Later in the loop: a caller's error must not stop the session.
                asyncio.get_running_loop().call_soon(self._disconnected_callback)

    def notified(self, handle: int, value: bytes) -> None:
        """Hand on one value the device sent."""
        if (callback := self._notifying.get(handle)) is not None:
            asyncio.get_running_loop().call_soon(callback, bytearray(value))

    async def read_gatt_char(
        self,
        characteristic: BleakGATTCharacteristic,
        *,
        use_cached: bool = False,
        **kwargs: Any,
    ) -> bytearray:
        """Read a characteristic from the device."""
        return await self._value("read", characteristic.handle)

    async def read_gatt_descriptor(
        self,
        descriptor: BleakGATTDescriptor,
        *,
        use_cached: bool = False,
        **kwargs: Any,
    ) -> bytearray:
        """Read a descriptor from the device."""
        return await self._value("read_descriptor", descriptor.handle)

    async def write_gatt_char(
        self, characteristic: BleakGATTCharacteristic, data: SizedBuffer, response: bool
    ) -> None:
        """Write a characteristic, waiting for the device's answer if asked to."""
        await self._operate(
            "write",
            characteristic.handle,
            value=b64encode(bytes(data)).decode(),
            response=response,
        )

    async def write_gatt_descriptor(
        self, descriptor: BleakGATTDescriptor, data: SizedBuffer
    ) -> None:
        """Write a descriptor."""
        await self._operate(
            "write_descriptor",
            descriptor.handle,
            value=b64encode(bytes(data)).decode(),
        )

    async def start_notify(
        self,
        characteristic: BleakGATTCharacteristic,
        callback: NotifyCallback,
        **kwargs: Any,
    ) -> None:
        """Have the device send this characteristic whenever it changes."""
        handle = characteristic.handle
        if handle in self._notifying:
            raise BleakError(f"Already listening to {characteristic}")
        # Before asking: the first value can arrive right behind the answer.
        self._notifying[handle] = callback
        try:
            await self._operate("notify", handle)
        except BaseException:
            self._notifying.pop(handle, None)
            raise

    async def stop_notify(self, characteristic: BleakGATTCharacteristic) -> None:
        """Stop listening; nothing to do for one that is not listened to."""
        handle = characteristic.handle
        if self._notifying.pop(handle, None) is not None:
            await self._operate("stop_notify", handle)

    async def clear_cache(self) -> bool:
        """Android keeps its own list of a device's services: nothing is cleared."""
        return False

    async def set_connection_params(self, *args: Any) -> None:
        """The panel's Android chooses how often to talk to the device."""

    async def pair(self, *args: Any, **kwargs: Any) -> None:
        """Pairing is left out."""
        raise NotImplementedError("Pairing through a panel is not supported")

    async def unpair(self) -> None:
        """Pairing is left out."""
        raise NotImplementedError("Pairing through a panel is not supported")
