"""The remote scanner a panel feeds; imported only once a batch is accepted."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from bleak.backends.client import BaseBleakClient
from bleak_retry_connector import Allocations  # type: ignore[attr-defined]
from habluetooth import get_manager
from homeassistant.components.bluetooth import (
    MONOTONIC_TIME,
    BaseHaRemoteScanner,
    BluetoothScanningMode,
    HaBluetoothConnector,
)

from .bluetooth_client import PanelBleakClient

if TYPE_CHECKING:
    from .bluetooth_proxy import PanelConnections


class PanelScanner(BaseHaRemoteScanner):
    """A panel heard over its session, which may also connect to devices."""

    def __init__(
        self,
        source: str,
        live: Callable[[], PanelConnections | None],
        *,
        connectable: bool,
    ) -> None:
        """Name the scanner and its adapter by the granted source.

        ``live`` returns the connections of the panel's current session, if it
        has one that carries them. Whether a scanner can connect at all is
        fixed when Home Assistant registers it.
        """
        self._live = live
        connector = HaBluetoothConnector(
            client=cast("type[BaseBleakClient]", partial(PanelBleakClient, live=live)),
            source=source,
            can_connect=lambda: self._allocations().free > 0,
        )
        super().__init__(
            source,
            source,
            connector=connector if connectable else None,
            connectable=connectable,
            requested_mode=BluetoothScanningMode.ACTIVE,
            current_mode=BluetoothScanningMode.ACTIVE,
        )

    def _allocations(self) -> Allocations:
        if (connections := self._live()) is None:
            # Nothing can be reached until the panel is back.
            return Allocations(self.source, 0, 0, [])
        return Allocations(
            self.source,
            connections.limit or 0,
            connections.free,
            list(connections.allocated),
        )

    def get_allocations(self) -> Allocations | None:
        """Return the panel's connections; Home Assistant weighs its choice by them."""
        return self._allocations() if self.connectable else None

    def publish_allocations(self) -> None:
        """Show the connections in use on Home Assistant's Bluetooth page."""
        if self.connectable:
            get_manager().async_on_allocation_changed(self._allocations())

    def retire(self) -> None:
        """Forget every device heard and stop claiming to scan.

        For a scanner left registered because another took its source: it
        then supplies nothing, so what only the panel heard goes unavailable
        on Home Assistant's own schedule.
        """
        self._previous_service_info.clear()
        self.scanning = False


def ingest(scanner: PanelScanner, adverts: list[dict[str, Any]]) -> None:
    """Back-date each validated advert by its age and hand it to the scanner."""
    now = MONOTONIC_TIME()
    for advert in adverts:
        scanner._async_on_raw_advertisement(
            advert["address"],
            advert["rssi"],
            advert["raw"],
            {},
            now - advert["age_ms"] / 1000,
        )
