"""The household Bluetooth proxy switch every panel follows unless it chose.

Driven through the real callers, as ``test_system_settings`` drives the System
group; these tests cover what this group adds: it starts Off whatever the panels
use, only panels with a radio count, and the card names the panels that are on
but not listening, with why.
"""

import asyncio
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.bluetooth_settings import BLUETOOTH, WAITING
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.transport_sessions import SIGNAL_SIDEBAR
from tests.test_bluetooth_proxy import PROXY as CHANNEL
from tests.test_renderer_settings import _rename
from tests.test_system_settings import (
    APPLY,
    Panel,
    _admin,
    _connect,
    _settle,
    _stored,
)
from tests.test_system_settings import _stop_panels as _stop_panels
from tests.test_transport import DID, OTHER_DID, SWITCH, WsClientFactory
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/bluetooth"
SET = f"{DOMAIN}/bluetooth/set"
RESET = f"{DOMAIN}/bluetooth/reset"
KEY = "bluetooth_proxy"


async def _join(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    on: bool = False,
    unavailable: list[str] | None = None,
    fields: tuple[str, ...] = ("system_central", "bluetooth_central"),
) -> Panel:
    return await _connect(
        hass,
        hass_ws_client,
        token,
        did=did,
        values={**_stored(), KEY: str(on).lower()},
        unavailable=unavailable,
        fields=fields,
        channels=[SWITCH, CHANNEL],
        group="bluetooth",
    )


async def _report(panel: Panel, on: bool, status: str) -> None:
    await panel.ws.send_json_auto_id(
        {
            "type": "panel_assistant/report_state",
            "session": panel.token,
            "sync": "delta",
            "observations": [
                {
                    "channel": KEY,
                    "state": "known",
                    "value": on,
                    "attributes": {"status": status},
                }
            ],
        }
    )
    # Replies to the panel's own answers share the queue and carry no "rejected".
    async with asyncio.timeout(5):
        while "rejected" not in ((await panel.results.get()).get("result") or {}):
            pass


def test_the_wire_shape_takes_exactly_the_one_switch() -> None:
    assert BLUETOOTH.valid({KEY: True}) == {KEY: True}
    for bad in (
        {},
        {KEY: "true"},
        {KEY: 1},
        {KEY: None},
        {KEY: True, "rest_api": True},
    ):
        with pytest.raises(vol.Invalid):
            BLUETOOTH.valid(bad)


async def test_all_panels_starts_off_though_every_panel_has_it_on(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Following is opt-in: what panels do now never becomes the household's choice."""
    panel = await _join(hass, hass_ws_client, hass_read_only_access_token, on=True)
    assert panel.sent("bluetooth") == [None]

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]

    assert view["seeded"] is True and view["values"] == {KEY: False}
    assert panel.sent("bluetooth")[-1] == {KEY: False}
    assert async_get_shared_settings(hass).central("system") is None


async def test_the_switch_reaches_only_panels_that_follow_it_and_reset_drops_an_own(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    second = await _second_entry(hass, hass_read_only_user.id)
    _rename(hass, second, "beta")
    panel = await _join(hass, hass_ws_client, hass_read_only_access_token)
    # The released app: it follows the System settings and no Bluetooth switch.
    older = await _join(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        fields=("renderer_central", "system_central"),
    )

    view = (
        await _admin(hass, hass_ws_client, {"type": SET, "key": KEY, "value": True})
    )["result"]

    assert view["values"] == {KEY: True}
    assert view["older"] == ["beta"]
    assert panel.sent("bluetooth")[-1] == {KEY: True}
    assert older.ops(APPLY)
    assert all("bluetooth" not in e["args"]["settings"] for e in older.ops(APPLY))

    panel.status["own"] = [KEY]
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["differs"] == {
        KEY: [{"entry_id": entry.entry_id, "panel": entry.title, "value": False}]
    }
    reset = {"type": RESET, "entry_id": entry.entry_id, "key": KEY}
    assert (await _admin(hass, hass_ws_client, reset))["success"]
    assert [e["settings"] for e in panel.ops("settings")] == [
        {"bluetooth_own_clear": KEY}
    ]
    panel.settings_outcome = "refused"
    refused = await _admin(hass, hass_ws_client, reset)
    assert refused["error"]["code"] == "bluetooth_reset_refused"


async def test_the_card_counts_only_panels_that_take_the_household_value(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    second = await _second_entry(hass, hass_read_only_user.id)
    _rename(hass, second, "beta")
    await _join(hass, hass_ws_client, hass_read_only_access_token, unavailable=[KEY])
    set_on = {"type": SET, "key": KEY, "value": True}
    assert (await _admin(hass, hass_ws_client, set_on))["success"]
    await _settle(hass)

    async def counts() -> tuple[int, int, list[str]]:
        view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        return view["capable"], view["following"], view["pending"]

    # It has the household's choice, and no radio to use it with.
    assert await counts() == (0, 0, [])

    other = await _join(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID, on=True
    )
    await _settle(hass)
    assert await counts() == (1, 1, [])
    other.status["own"] = [KEY]
    assert await counts() == (1, 1, [])
    other.values[KEY] = "false"
    assert await counts() == (1, 0, [])


async def test_the_card_names_each_panel_that_is_on_but_not_listening(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    second = await _second_entry(hass, hass_read_only_user.id)
    _rename(hass, second, "no radio")
    panel = await _join(hass, hass_ws_client, hass_read_only_access_token, on=True)
    await _join(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        unavailable=[KEY],
    )
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )

    async def waiting() -> list[dict[str, str]]:
        view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
        assert view["capable"] == 1
        rows: list[dict[str, str]] = view["waiting"]
        return rows

    # The owner has not decided the switch, and no status has come yet.
    assert await waiting() == []
    for status in WAITING:
        topics.clear()
        await _report(panel, True, status)
        await _settle(hass)
        # The open card is told, so it reads the new reason.
        assert "bluetooth" in topics
        assert await waiting() == [{"panel": entry.title, "status": status}]
    await _report(panel, True, "scanning")
    assert await waiting() == []
    # Off needs nothing, whatever the last status was.
    await _report(panel, True, "failed")
    panel.values[KEY] = "false"
    assert await waiting() == []
