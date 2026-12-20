"""Roster updates when Home Assistant unloads a disconnected panel."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .test_ha_facts import _nothing_until_the_next_area_push
from .test_management import MANAGED, _connect
from .test_panel_roster import (
    LOUNGE,
    ROSTER_APP,
    ROSTER_FEATURES,
    STUDY,
    _roster_push,
    _row,
    _study,
    _two_entries,
)
from .test_transport import DID, OTHER_DID, WsClientFactory, _receive


async def test_unloading_a_held_panel_updates_the_surviving_roster(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    _, study_entry = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    study = await _study(
        hass, hass_ws_client, hass_read_only_access_token, [STUDY], channels=[]
    )
    assert await _roster_push(hass, lounge) == [
        _row(DID, None, [LOUNGE]),
        _row(OTHER_DID, "Study", [STUDY]),
    ]
    for sync in ("full_begin", "full_end"):
        await study.client.send_json_auto_id(
            {
                "type": "panel_assistant/report_state",
                "session": study.token,
                "sync": sync,
                "observations": [],
            }
        )
        while (reply := await _receive(study.client))["type"] != "result":
            pass
        assert reply["success"], reply

    await study.client.close()
    await _nothing_until_the_next_area_push(hass, lounge, "Porch")

    assert await hass.config_entries.async_unload(study_entry.entry_id)
    assert await _roster_push(hass, lounge) == [_row(DID, None, [LOUNGE])]
