"""Durable central-filter entry selection through Core setup and authenticated hello."""

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.entity_filter_documents import DATA_DOCUMENTS
from custom_components.panel_assistant.entity_filter_runtime import (
    async_get_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_transport import (
    native_filter_transport_selected,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save
from tests.test_management import Panel
from tests.test_transport import HEALTH, STATUS, WsClientFactory, _hello, _send
from tests.test_transport import forced_socket_cleanup as forced_socket_cleanup

_DIDS = {"kitchen": "1" * 64, "hall": "2" * 64, "office": "3" * 64}


@pytest.fixture
def fleet(
    hass: HomeAssistant, hass_read_only_user: Any, monkeypatch: pytest.MonkeyPatch
) -> dict[str, MockConfigEntry]:
    """Only the three hardware REST peers are faked; entry setup and WS stay real."""

    async def health(client: HaPaneldClient) -> Any:
        location = client.address.host.split(".")[0]
        return replace(HEALTH, discovery_id=_DIDS[location], panel_id=location)

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    monkeypatch.setattr(
        HaPaneldClient, "async_get_status", AsyncMock(return_value=STATUS)
    )
    entries = {
        name: MockConfigEntry(
            domain=DOMAIN,
            title=name.title(),
            unique_id=did,
            data={
                CONF_ADDRESS: name + ".local",
                CONF_TRANSPORT_USER_ID: hass_read_only_user.id,
                "installation_identity": True,
            },
        )
        for name, did in _DIDS.items()
    }
    for entry in entries.values():
        entry.add_to_hass(hass)
    return entries


async def _hello_from(
    hass: HomeAssistant, clients: WsClientFactory, token: str, location: str
) -> tuple[Any, dict[str, Any]]:
    client = await clients(hass, token)
    response = await _send(
        client,
        _hello(
            did=_DIDS[location],
            capabilities=["state", "commands", "management", "entity_filter"],
        ),
    )
    assert response["success"], response
    assert "management" in response["result"]["capabilities"]
    return client, response["result"]


async def test_yaml_enrolls_two_live_publishers_and_preserves_peer_across_entry_reload(
    hass: HomeAssistant,
    fleet: dict[str, MockConfigEntry],
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    forced_socket_cleanup: None,
) -> None:
    """Selecting one exact panel never displaces the other, even during reload."""
    kitchen, hall, office = (fleet[name] for name in ("kitchen", "hall", "office"))
    other = MockConfigEntry(domain="other_integration", data={})
    other.add_to_hass(hass)
    absent = "9" * 32
    assert await async_setup_component(
        hass,
        DOMAIN,
        {
            DOMAIN: {
                "entity_filter_entries": [
                    kitchen.entry_id,
                    hall.entry_id,
                    other.entry_id,
                    absent,
                ]
            }
        },
    )
    await hass.async_block_till_done()
    assert all(entry.state is ConfigEntryState.LOADED for entry in fleet.values())
    owner = async_get_filter_runtime(hass)
    assert owner is not None
    sessions = async_get_sessions(hass)
    sockets = []
    try:
        for location, entry in fleet.items():
            socket, reply = await _hello_from(
                hass, hass_ws_client, hass_read_only_access_token, location
            )
            sockets.append(socket)
            selected = entry is not office
            assert ("entity_filter" in reply["capabilities"]) is selected
            assert owner.consumption_selected(entry.entry_id) is selected
        for unused in (other.entry_id, absent):
            assert not native_filter_transport_selected(hass, unused)
            assert not owner.consumption_selected(unused)
        old_kitchen = sessions.get(kitchen.entry_id)
        old_hall = sessions.get(hall.entry_id)
        old_office = sessions.get(office.entry_id)
        assert old_hall is not None and "entity_filter" in old_hall.capabilities
        assert old_office is not None and "entity_filter" not in old_office.capabilities

        assert await hass.config_entries.async_unload(kitchen.entry_id)
        assert not owner.consumption_selected(kitchen.entry_id)
        assert not native_filter_transport_selected(hass, kitchen.entry_id)
        assert sessions.get(kitchen.entry_id) is None
        assert sessions.get(hall.entry_id) is old_hall
        assert owner.consumption_selected(hall.entry_id)
        assert native_filter_transport_selected(hass, hall.entry_id)
        assert sessions.get(office.entry_id) is old_office
        assert await hass.config_entries.async_setup(kitchen.entry_id)
        socket, reply = await _hello_from(
            hass, hass_ws_client, hass_read_only_access_token, "kitchen"
        )
        sockets.append(socket)
        assert "entity_filter" in reply["capabilities"]
        assert owner.consumption_selected(kitchen.entry_id)
        assert sessions.get(kitchen.entry_id) is not old_kitchen
        assert sessions.get(hall.entry_id) is old_hall
        assert sessions.get(office.entry_id) is old_office
    finally:
        for socket in sockets:
            await socket.close()


@pytest.mark.parametrize("options", [{}, {"entity_filter_entries": []}])
async def test_absent_and_empty_yaml_default_leave_native_grant_and_publisher_off(
    hass: HomeAssistant,
    fleet: dict[str, MockConfigEntry],
    options: dict[str, Any],
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: options})
    await hass.async_block_till_done()
    owner = async_get_filter_runtime(hass)
    assert owner is not None
    socket, reply = await _hello_from(
        hass, hass_ws_client, hass_read_only_access_token, "kitchen"
    )
    try:
        assert "entity_filter" not in reply["capabilities"]
        assert not owner.consumption_selected(fleet["kitchen"].entry_id)
    finally:
        await socket.close()


async def test_enrolled_entry_requests_native_handover_inventory(
    hass: HomeAssistant,
    fleet: dict[str, MockConfigEntry],
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    forced_socket_cleanup: None,
) -> None:
    kitchen = fleet["kitchen"]
    assert await async_setup_component(hass, "lovelace", {})
    hass.states.async_set("light.marker", "on")
    await _save(hass, _config("light.marker"))
    assert await async_setup_component(
        hass, DOMAIN, {DOMAIN: {"entity_filter_entries": [kitchen.entry_id]}}
    )
    await hass.async_block_till_done()
    documents = hass.data[DOMAIN][DATA_DOCUMENTS]
    await documents.async_set_panel_scope(
        kitchen.entry_id, "lovelace", hass_read_only_user.id
    )
    await documents.async_refresh()
    socket, result = await _hello_from(
        hass, hass_ws_client, hass_read_only_access_token, "kitchen"
    )
    panel = Panel(socket, {"result": result})
    try:
        assert "entity_filter" in result["capabilities"]
        event = await panel.manage()
        assert event["op"] == "config.values", event
        response = await panel.answer(event, "applied", result={})
        assert response["success"], response
    finally:
        await socket.close()
