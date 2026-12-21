"""The home picker and text field share one saved route."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.const import EVENT_PANELS_UPDATED, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from .test_native import DESCRIPTORS, _native_entries, _report, panel_patches
from .test_transport import DID, WsClientFactory, _receive, _send
from .test_transport_commands import ALL_CAPABILITIES, Panel, _call, _connect
from .test_transport_commands import native as native


async def test_home_dashboard_picker(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A catalogue refresh never edits a custom or no-longer-listed route."""
    channels = [
        d for d in DESCRIPTORS if d["channel"] in ("home_dashboard", "navigate")
    ]

    async def connect() -> Panel:
        return await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            [*ALL_CAPABILITIES, "management"],
            sync=False,
            channels=channels,
        )

    panel = await connect()
    await hass.async_block_till_done()
    entries = _native_entries(hass, native.entry_id)
    picker = entries[f"{DID}_home_dashboard_picker"]
    assert picker.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    await panel.nothing_sent()
    await panel.client.close()
    with panel_patches():
        er.async_get(hass).async_update_entity(picker.entity_id, disabled_by=None)
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
        await hass.async_block_till_done()
    # Exercise the real retry timer before unrelated health polls come due.
    with patch(
        "custom_components.panel_assistant.select._RETRY_INTERVAL", timedelta(seconds=2)
    ):
        panel = await connect()
        await hass.async_block_till_done()
    text = entries[f"{DID}_home_dashboard"].entity_id
    custom = "/dash-a/view?key=one#two"

    async def request() -> dict:
        event = (await _receive(panel.client))["event"]
        assert (event["kind"], event["op"]) == ("manage", "config.home_dashboards")
        return event

    async def report(home: str, sync: str = "delta") -> None:
        result = await _send(
            panel.client,
            _report(
                panel.token,
                sync,
                [
                    {"channel": "home_dashboard", "state": "known", "value": home},
                    {"channel": "navigate", "state": "known", "value": "/temporary"},
                ],
            ),
        )
        assert result["success"], result
        assert result["result"]["rejected"] == []

    async def catalogue(*paths: str) -> None:
        event = await request()
        result = await panel.answer(
            event["command_id"],
            "applied",
            result={
                "queried": True,
                "items": [{"path": p, "title": "Room"} for p in paths],
            },
        )
        assert result["success"]
        await hass.async_block_till_done()
        await panel.nothing_sent()

    await _send(panel.client, _report(panel.token, "full_begin", []))
    await report(custom, "full_end")
    await catalogue("/dash-a", "/dash-b")
    state = hass.states.get(picker.entity_id)
    assert state.state == "custom"
    assert state.attributes["options"] == [
        "account_default",
        "Room (/dash-a)",
        "Room (/dash-b)",
        "custom",
    ]
    assert hass.states.get(text).state == custom

    async def choose(option: str, route: str) -> None:
        call = _call(
            hass,
            "select",
            "select_option",
            {"entity_id": picker.entity_id, "option": option},
        )
        command = await panel.command()
        assert (command["channel"], command["value"]) == ("home_dashboard", route)
        await panel.answer(command["command_id"], "applied")
        await call
        await report(route)
        await hass.async_block_till_done()
        assert hass.states.get(text).state == route
        assert hass.states.get(picker.entity_id).state == option

    await choose("Room (/dash-b)", "/dash-b")
    hass.bus.async_fire(EVENT_PANELS_UPDATED)
    # A second event arrives before the previous catalogue read completes.
    first = await request()
    hass.bus.async_fire(EVENT_PANELS_UPDATED)
    await panel.answer(
        first["command_id"], "applied", result={"queried": True, "items": []}
    )
    await catalogue("/dash-a")
    assert hass.states.get(picker.entity_id).state == "custom"
    assert hass.states.get(text).state == "/dash-b"
    with pytest.raises(ServiceValidationError):
        await _call(
            hass,
            "select",
            "select_option",
            {"entity_id": picker.entity_id, "option": "Room (/dash-b)"},
        )
    await panel.nothing_sent()
    await choose("account_default", "")
    assert hass.states.get(entries[f"{DID}_navigate"].entity_id).state == "/temporary"

    hass.bus.async_fire(EVENT_PANELS_UPDATED)
    failed = await request()
    await panel.answer(failed["command_id"], "failed", code="hardware_unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(picker.entity_id).state == STATE_UNAVAILABLE
    assert hass.states.get(text).state == ""
    await panel.nothing_sent()

    panel = await connect()
    hass.bus.async_fire(EVENT_PANELS_UPDATED)
    await hass.async_block_till_done()
    await panel.nothing_sent()
    assert hass.states.get(picker.entity_id).state == STATE_UNAVAILABLE

    await _send(panel.client, _report(panel.token, "full_begin", []))
    await report("/dash-a", "full_end")
    retry = await request()
    await panel.answer(
        retry["command_id"], "applied", result={"queried": False, "items": []}
    )
    await hass.async_block_till_done()
    assert hass.states.get(picker.entity_id).state == STATE_UNAVAILABLE
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await catalogue("/dash-a")
    assert hass.states.get(picker.entity_id).state == "Room (/dash-a)"
