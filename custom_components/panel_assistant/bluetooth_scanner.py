"""The remote scanner a panel feeds; imported only once a batch is accepted."""

from __future__ import annotations

from typing import Any

from bluetooth_data_tools import parse_advertisement_data_bytes
from homeassistant.components.bluetooth import (
    MONOTONIC_TIME,
    BaseHaRemoteScanner,
    BluetoothScanningMode,
)

# habluetooth 7.1 (Home Assistant 2026.11) parses raw advertisements itself and
# skips unchanged ones; older releases take the parsed fields.
RAW_INGEST = hasattr(BaseHaRemoteScanner, "_async_on_raw_advertisement")


class PanelScanner(BaseHaRemoteScanner):
    """A panel heard over its session: passive adverts only, never connectable."""

    def __init__(self, source: str) -> None:
        """Name the scanner and its adapter by the granted source."""
        super().__init__(
            source,
            source,
            connector=None,
            connectable=False,
            requested_mode=BluetoothScanningMode.ACTIVE,
            current_mode=BluetoothScanningMode.ACTIVE,
        )


def ingest(scanner: PanelScanner, adverts: list[dict[str, Any]]) -> None:
    """Back-date each validated advert by its age and hand it to the scanner."""
    now = MONOTONIC_TIME()
    for advert in adverts:
        seen = now - advert["age_ms"] / 1000
        if RAW_INGEST:
            scanner._async_on_raw_advertisement(
                advert["address"], advert["rssi"], advert["raw"], {}, seen
            )
            continue
        name, uuids, service_data, manufacturer_data, tx_power = (
            parse_advertisement_data_bytes(advert["raw"])
        )
        scanner._async_on_advertisement(
            advert["address"],
            advert["rssi"],
            name,
            uuids,
            service_data,
            manufacturer_data,
            tx_power,
            {},
            seen,
        )
