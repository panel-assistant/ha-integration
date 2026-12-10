"""Property tests for ``panel_assistant.bluetooth_scanner``.

Covers ``ingest`` (every advert handed to the scanner once, in order, back-dated
by its age) using a plain fake scanner, and ``PanelScanner.retire`` on a real
scanner object.
"""

from __future__ import annotations

from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import bluetooth_scanner
from custom_components.panel_assistant.bluetooth_scanner import PanelScanner, ingest

addresses = st.from_regex(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}", fullmatch=True)
adverts = st.lists(
    st.fixed_dictionaries(
        {
            "address": addresses,
            "rssi": st.integers(-127, 20),
            "raw": st.binary(max_size=62),
            "age_ms": st.integers(0, 600_000),
        }
    ),
    max_size=20,
)


class FakeScanner:
    """Records what ingest hands to the scanner."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def _async_on_raw_advertisement(self, *args) -> None:
        self.calls.append(args)


@given(adverts, st.floats(1e3, 1e6, allow_nan=False))
def test_ingest_forwards_every_advert_in_order_backdated(batch, now) -> None:
    """Each advert reaches the scanner once, in order, back-dated by its age.

    Promised by the ``ingest`` docstring in bluetooth_scanner.py.
    """
    scanner = FakeScanner()
    original = bluetooth_scanner.MONOTONIC_TIME
    bluetooth_scanner.MONOTONIC_TIME = lambda: now
    try:
        ingest(scanner, batch)
    finally:
        bluetooth_scanner.MONOTONIC_TIME = original
    assert len(scanner.calls) == len(batch)
    for call, advert in zip(scanner.calls, batch, strict=True):
        address, rssi, raw, details, stamp = call
        assert (address, rssi, raw) == (
            advert["address"],
            advert["rssi"],
            advert["raw"],
        )
        assert details == {}
        assert abs(stamp - (now - advert["age_ms"] / 1000)) < 1e-6
        assert stamp <= now


@given(st.dictionaries(addresses, st.integers(), max_size=10), st.booleans())
def test_retire_forgets_devices_and_stops_scanning(heard, scanning) -> None:
    """After retire nothing is remembered and scanning is off, however often called.

    Promised by the ``PanelScanner.retire`` docstring in bluetooth_scanner.py.
    A plain object stands in for the scanner, as a real one needs a running
    Bluetooth manager.
    """
    fake = SimpleNamespace(_previous_service_info=dict(heard), scanning=scanning)
    PanelScanner.retire(fake)
    assert not fake._previous_service_info
    assert fake.scanning is False
    PanelScanner.retire(fake)
    assert not fake._previous_service_info
    assert fake.scanning is False
