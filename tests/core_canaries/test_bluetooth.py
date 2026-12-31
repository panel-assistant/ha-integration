"""The Bluetooth parts behind a panel used as a Bluetooth proxy."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.bluetooth_proxy import (
    adapter_disabled,
    async_get_bluetooth_proxies,
    source_owner,
)
from custom_components.panel_assistant.const import DOMAIN

from . import core_part

SOURCE = "AA:BB:CC:DD:EE:01"
ADDRESS = "C0:FF:EE:00:00:01"
# Flags, then a complete local name "pa".
RAW = bytes([0x02, 0x01, 0x06, 0x03, 0x09, 0x70, 0x61])

type Register = Callable[[], Any]


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Core 2026.8's mocked local adapter leaves its expiry timer behind."""
    return True


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def register(
    hass: HomeAssistant, mock_bluetooth: None, entry: MockConfigEntry
) -> Register:
    """Register the panel's scanner with the real Bluetooth integration."""
    assert await async_setup_component(hass, "bluetooth", {})
    session: Any = SimpleNamespace(entry_id=entry.entry_id)
    proxies = async_get_bluetooth_proxies(hass)
    return lambda: proxies._register(session, SOURCE, connectable=False).scanner


async def test_a_raw_advert_reaches_the_bluetooth_integration(
    hass: HomeAssistant, register: Register
) -> None:
    with core_part(
        "habluetooth.BaseHaRemoteScanner._async_on_raw_advertisement",
        used_in="bluetooth_scanner.py",
        owners_lose="Bluetooth devices heard through a panel",
    ):
        from homeassistant.components.bluetooth import (
            MONOTONIC_TIME,
            async_last_service_info,
        )

        from custom_components.panel_assistant.bluetooth_scanner import ingest

        advert = {"address": ADDRESS, "rssi": -71, "raw": RAW, "age_ms": 10_000}
        ingest(register(), [advert])
        info = async_last_service_info(hass, ADDRESS, connectable=False)
        assert info is not None
        assert (info.name, info.rssi, info.source) == ("pa", -71, SOURCE)
        assert 10 <= MONOTONIC_TIME() - info.time < 120


async def test_a_retired_scanner_forgets_its_devices(register: Register) -> None:
    with core_part(
        "habluetooth.BaseHaRemoteScanner._previous_service_info and scanning",
        used_in="bluetooth_scanner.py",
        owners_lose="a clean handover when another Bluetooth adapter takes over a"
        " panel's address; devices only the panel heard stay shown as present",
    ):
        from custom_components.panel_assistant.bluetooth_scanner import ingest

        scanner = register()
        advert = {"address": ADDRESS, "rssi": -71, "raw": RAW, "age_ms": 0}
        ingest(scanner, [advert])
        assert scanner.scanning and list(scanner.discovered_addresses) == [ADDRESS]
        scanner.retire()
        assert list(scanner.discovered_addresses) == []


async def test_the_scanners_config_entry_names_its_panel(
    hass: HomeAssistant, entry: MockConfigEntry, register: Register
) -> None:
    with core_part(
        "homeassistant.components.bluetooth.const.CONF_SOURCE_CONFIG_ENTRY_ID",
        used_in="bluetooth_proxy.py",
        owners_lose="turning a panel's Bluetooth proxy off: its adapter stays in Home"
        " Assistant, and disabling that adapter no longer stops the panel",
    ):
        register()
        await hass.async_block_till_done()
        proxies = async_get_bluetooth_proxies(hass)
        proxies.entry_unloaded(entry.entry_id)
        # As after a restart, only Home Assistant's own entry records the panel.
        proxies._sources.clear()
        adapter = hass.config_entries.async_entry_for_domain_unique_id(
            "bluetooth", SOURCE
        )
        assert adapter is not None
        assert source_owner(hass, entry.entry_id, SOURCE) is None
        assert source_owner(hass, "another panel", SOURCE) is not None

        await hass.config_entries.async_set_disabled_by(
            adapter.entry_id, ConfigEntryDisabler.USER
        )
        assert adapter_disabled(hass, entry.entry_id)

        proxies.remove(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.config_entries.async_get_entry(adapter.entry_id) is None
