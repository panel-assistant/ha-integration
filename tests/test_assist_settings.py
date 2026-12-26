"""The thinking sound every panel follows unless it chooses its own.

``test_system_settings`` covers the mechanism; these cover this group from the
administrator's commands and the panels' hellos to what each panel is sent.
"""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.assist_settings import ASSIST
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.transport_sessions import SIDEBAR_TOPICS
from tests.test_renderer_settings import _rename
from tests.test_system_settings import _RUNNING, _admin, _connect
from tests.test_transport import OTHER_DID, WsClientFactory
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/assist"
KEY = "voice_thinking_sound"
FOLLOWS = ("renderer_central", "system_central", "assist_central")


@pytest.fixture(autouse=True)
def _stop_panels() -> Any:
    """Stop every simulated panel, even after a failed assertion."""
    yield
    while _RUNNING:
        _RUNNING.pop().stop()


async def test_one_switch_sets_every_panel_that_follows_it_and_no_older_one(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    _rename(hass, await _second_entry(hass, hass_read_only_user.id), "beta")
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        values={KEY: "true"},
        fields=FOLLOWS,
        group="assist",
    )
    older = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["values"] == {KEY: True}
    assert view["older"] == ["beta"]
    change = {"type": f"{GET}/set", "key": KEY, "value": False}
    assert (await _admin(hass, hass_ws_client, change))["success"]

    assert panel.sent("assist")[-1] == {KEY: False}
    assert not any(older.sent("assist"))

    # The panel's own choice is named, and Reset asks it to follow again.
    panel.status["own"] = [KEY]
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["differs"] == {
        KEY: [
            {
                "entry_id": entry.entry_id,
                "panel": view["differs"][KEY][0]["panel"],
                "value": True,
            }
        ]
    }
    reset = {"type": f"{GET}/reset", "entry_id": entry.entry_id, "key": KEY}
    assert (await _admin(hass, hass_ws_client, reset))["success"]
    assert panel.ops("settings")[-1]["settings"] == {"assist_own_clear": KEY}


@pytest.mark.parametrize("value", ["off", 0, None])
async def test_a_value_that_is_not_on_or_off_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    value: Any,
) -> None:
    change = {"type": f"{GET}/set", "key": KEY, "value": value}
    assert not (await _admin(hass, hass_ws_client, change))["success"]


def test_the_open_sidebar_hears_of_a_change() -> None:
    assert ASSIST.name in SIDEBAR_TOPICS
    assert ASSIST.status_key == "assist_central"
