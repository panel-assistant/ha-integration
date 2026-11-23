"""Committed library changes reach the paired panel and live discovery owners."""

# ruff: noqa: F401, F811 -- shared native-session and network boundary fixtures.

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_discovery_runtime
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    async_get_profile_library,
    async_setup_device_profiles,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.profile_runtime import (
    async_setup_profile_runtime,
)

from .test_embed import HELLO, LoopClock, SessionPanel, _connect_panel
from .test_migration_targets import _offers, adb_open
from .test_profile_convergence import entry, live, native, panel, session_panels
from .test_profile_discovery_runtime import Network, network
from .test_transport import WsClientFactory

BODY = "schema: 2\nid: owner-test\nversion: '1'\ndisplay_name: Owner\nhardware: {}\n"


@pytest.fixture(autouse=True)
def _runtime_network(network: Network, adb_open: Any) -> None:
    """Keep network boundaries installed before domain startup fixtures run."""


async def drain(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_saved_current_heads_drive_discovery_once_and_stop_with_ha(
    hass: HomeAssistant, network: Network, caplog: pytest.LogCaptureFixture
) -> None:
    assert await async_setup_component(hass, "http", {})
    await async_setup_device_profiles(hass)
    owner = await async_setup_profile_runtime(hass)
    assert await async_setup_profile_runtime(hass) is owner
    assert len(network.browsers) == 1
    library = await async_get_profile_library(hass)
    network.announce("Workshop-1")
    saved = await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Workshop-*._custom._tcp']\n",
        library.generation,
    )
    await drain(hass)
    assert len(_offers(hass)) == 1

    # Replacing the current head withdraws its old rule.
    await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Other-*._custom._tcp']\n",
        library.generation,
        edit_key=saved["profile"]["key"],
    )
    await drain(hass)
    network.announce("Workshop-2", addresses=("192.168.1.71",))
    await drain(hass)
    assert len(_offers(hass)) == 1
    network.announce("Other-1", addresses=("192.168.1.72",))
    await drain(hass)
    assert len(_offers(hass)) == 2
    # No panel has been configured to use the superseded discovery profile.
    with pytest.raises(ValueError, match="No such profile revision"):
        library.get(saved["profile"]["key"])
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    assert all(browser.cancelled for browser in network.browsers)
    network.shared.async_close.assert_not_awaited()
    assert "Unable to remove unknown job listener" not in caplog.text


async def test_domain_start_save_and_authenticated_reconnect_follow_real_store(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    live: SessionPanel,
    session_panels: list[SessionPanel],
    native: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No page or explicit worker call connects edits to actual native requests."""
    library = await async_get_profile_library(hass)
    saved = await library.async_save(BODY, library.generation)
    await library.async_assign(
        "panel", entry.entry_id, saved["profile"]["key"], library.generation
    )
    await drain(hass)
    assert [request["body"] for request in native.applies] == [BODY]
    assert library.convergence(entry.entry_id)["state"] == "applying"
    native.healthy()
    clock = LoopClock(hass, monkeypatch)
    await clock.skip(3)
    await drain(hass)
    assert library.convergence(entry.entry_id)["state"] == "applied"

    await live.ws.close()
    await drain(hass)
    latest = BODY + "# saved while offline\n"
    await library.async_save(
        latest, library.generation, edit_key=saved["profile"]["key"]
    )
    await drain(hass)
    assert library.convergence(entry.entry_id)["state"] == "offline"
    reconnected = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "managed_profiles": {"version": 1}},
    )
    native.serve(reconnected)
    await drain(hass)
    assert [request["body"] for request in native.applies] == [BODY, latest]
    restored = ProfileLibrary(hass)
    await restored.async_load()
    desired = await restored.async_follow_intent(entry.entry_id, None)
    assert desired is not None and desired["yaml"] == latest
    assert desired["state"] == "applying"


async def test_shutdown_cancels_a_current_discovery_lookup(
    hass: HomeAssistant, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await async_setup_component(hass, "http", {})
    await async_setup_device_profiles(hass)
    await async_setup_profile_runtime(hass)
    library = await async_get_profile_library(hass)
    await library.async_save(
        BODY + "platform:\n  vendor_mdns: ['Waiting-*._custom._tcp']\n",
        library.generation,
    )
    await drain(hass)
    network.gate = asyncio.Event()
    lookup_started = asyncio.Event()

    def resolve(service_type: str, name: str) -> Any:
        lookup_started.set()
        return network.info(service_type, name)

    monkeypatch.setattr(profile_discovery_runtime, "AsyncServiceInfo", resolve)
    network.announce("Waiting-1")
    await asyncio.wait_for(lookup_started.wait(), 1)
    await asyncio.wait_for(hass.async_stop(force=True), 2)
    assert all(browser.cancelled for browser in network.browsers)
    assert not _offers(hass)
