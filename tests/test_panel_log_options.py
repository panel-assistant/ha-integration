"""The fleet log policy is set under All panels, not in each panel's options."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.gestures import DEFAULTS
from tests.test_transport import DID, WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

POLICY = "panel_assistant/fleet_log_policy"
SET = "panel_assistant/fleet_log_policy/set"


async def test_options_flow_no_longer_offers_panel_logs(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    opened = await hass.config_entries.options.async_init(entry.entry_id)
    assert "panel_logs" not in opened["menu_options"]
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            opened["flow_id"], {"next_step_id": "panel_logs"}
        )


async def test_policy_card_saves_one_fleet_policy_to_the_same_store(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_storage: dict[str, Any],
) -> None:
    admin = await hass_ws_client(hass)
    shown = await _send(admin, {"type": POLICY})
    assert shown["success"], shown
    assert shown["result"]["policy"] == {
        "destination": "none",
        "host": "",
        "port": 514,
        "app_level": 5,
        "system_level": 0,
        "also_home_assistant": False,
    }
    assert shown["result"]["panels"] == [
        {"entry_id": entry.entry_id, "title": "alpha", "logs": "off"}
    ]
    before = dict(entry.options)
    saved = await _send(
        admin,
        {
            "type": SET,
            "destination": "udp",
            "host": " logs.local ",
            "port": 5514,
            "app_level": 4,
            "system_level": 0,
            "also_home_assistant": True,
        },
    )
    assert saved["success"], saved
    assert saved["result"]["policy"]["host"] == "logs.local"
    assert dict(entry.options) == before
    expected = {
        "destination": {"protocol": "udp", "host": "logs.local", "port": 5514},
        "sources": {"app": 4},
        "also_home_assistant": True,
    }
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    assert async_get_log_router(hass).policy == expected
    saved = hass_storage["panel_assistant.shared_settings"]["data"]
    # Saved beside the other shared setting, the gesture map, which it leaves alone.
    assert saved["settings"] == {"logs": expected, "gestures": {"bindings": DEFAULTS}}
    assert saved["revision"] == 2


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"destination": "udp", "host": "  "}, "log_host_required"),
        ({"destination": "tcp", "host": "bad/host"}, "log_destination_invalid"),
        ({"destination": f"saved:{DID}"}, "log_sink_unavailable"),
        ({"system_level": 1}, "invalid_format"),
        ({"app_level": 8}, "invalid_format"),
    ],
)
async def test_policy_card_refuses_an_invalid_policy(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    change: dict[str, Any],
    code: str,
) -> None:
    admin = await hass_ws_client(hass)
    refused = await _send(
        admin,
        {
            "type": SET,
            "destination": "home_assistant",
            "app_level": 5,
            "system_level": 0,
            **change,
        },
    )
    assert refused["error"]["code"] == code
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    assert async_get_log_router(hass).policy["destination"] is None


async def test_saved_destination_is_offered_and_adopted_only_explicitly(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    panel = await hass_ws_client(hass, hass_read_only_access_token)
    offered = {"protocol": "udp", "host": "saved.local", "port": 5514}
    hello = await _send(
        panel,
        _hello(
            capabilities=["state", "logs"],
            logs={"saved_sink": {"enabled": True, "system_enabled": True, **offered}},
        ),
    )
    assert hello["success"], hello
    router = async_get_log_router(hass)
    admin = await hass_ws_client(hass)
    shown = await _send(admin, {"type": POLICY})
    assert shown["result"]["saved"] == [{"did": DID, "panel": "alpha", **offered}]
    assert shown["result"]["panels"][0]["logs"] == "off"
    assert router.policy["destination"] is None
    saved = await _send(
        admin,
        {
            "type": SET,
            "destination": f"saved:{DID}",
            "app_level": 5,
            "system_level": 0,
        },
    )
    assert saved["success"], saved
    assert router.policy == {"destination": offered, "sources": {"app": 5}}
    # A panel that makes no shared-settings offer receives the policy by having
    # its session closed, so it asks again and receives the new grant.
    closed = await _receive(panel)
    while closed.get("event", {}).get("kind") != "session_closed":
        closed = await _receive(panel)
    assert closed["event"]["reason"] == "log_policy_changed"
    shown = await _send(admin, {"type": POLICY})
    assert shown["result"]["saved"] == []
    assert shown["result"]["policy"]["destination"] == "udp"


@pytest.mark.parametrize("destination", ["none", "home_assistant"])
async def test_local_destinations_need_no_host(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    destination: str,
) -> None:
    from custom_components.panel_assistant.panel_logs import async_get_log_router

    admin = await hass_ws_client(hass)
    saved = await _send(
        admin,
        {
            "type": SET,
            "destination": destination,
            "app_level": 5,
            "system_level": 6,
            "also_home_assistant": True,
        },
    )
    assert saved["success"], saved
    assert async_get_log_router(hass).policy == {
        "destination": None
        if destination == "none"
        else {"protocol": "home_assistant"},
        "sources": {"app": 5, "system": 6},
    }


async def test_panel_status_says_which_panels_send_logs(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    admin = await hass_ws_client(hass)
    saved = await _send(
        admin,
        {
            "type": SET,
            "destination": "home_assistant",
            "app_level": 5,
            "system_level": 0,
        },
    )
    assert saved["success"], saved
    status = await _send(admin, {"type": POLICY})
    assert status["result"]["panels"][0]["logs"] == "not_connected"
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    old = await _send(panel, _hello(capabilities=["state"]))
    assert old["success"], old
    status = await _send(admin, {"type": POLICY})
    assert status["result"]["panels"][0]["logs"] == "not_offered"
    await panel.close()
    panel = await hass_ws_client(hass, hass_read_only_access_token)
    granted = await _send(panel, _hello(capabilities=["state", "logs"]))
    assert granted["success"], granted
    status = await _send(admin, {"type": POLICY})
    assert status["result"]["panels"][0]["logs"] == "sending"
