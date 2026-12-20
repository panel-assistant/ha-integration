"""The remote scanner a panel feeds; imported only once a batch is accepted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.bluetooth import (
    MONOTONIC_TIME,
    BaseHaRemoteScanner,
    BluetoothScanningMode,
)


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
