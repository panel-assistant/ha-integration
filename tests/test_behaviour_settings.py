"""Dark mode, touch sound, boot chime and kiosk lock, one value for every panel.

``test_system_settings`` covers the mechanism; these cover this group from the
administrator's commands and the panels' hellos to what each panel is sent.
"""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.transport_sessions import SIGNAL_SIDEBAR
from tests.test_renderer_settings import _rename
from tests.test_system_settings import (
    _RUNNING,
    APPLY,
    Panel,
    _admin,
    _connect,
    _settle,
)
from tests.test_transport import DID, OTHER_DID, SWITCH, WsClientFactory
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

GET = f"{DOMAIN}/behaviour"
SET = f"{GET}/set"
RESET = f"{GET}/reset"
DEFAULTS = {
    "dark_mode": True,
    "touch_sound": True,
    "silence_boot_chime": True,
    "kiosk_lock": False,
}


@pytest.fixture(autouse=True)
def _stop_panels() -> Any:
    """Stop every simulated panel, even after a failed assertion."""
    yield
    while _RUNNING:
        _RUNNING.pop().stop()


async def _join(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    unavailable: list[str] | None = None,
    fields: tuple[str, ...] = ("system_central", "behaviour_central"),
    channels: tuple[str, ...] = (),
    **values: bool,
) -> Panel:
    return await _connect(
        hass,
        hass_ws_client,
        token,
        did=did,
        values={k: str(v).lower() for k, v in {**DEFAULTS, **values}.items()},
        unavailable=unavailable,
        fields=fields,
        group="behaviour",
        channels=[
            {**SWITCH, "channel": key, "translation_key": key, "unique_suffix": key}
            for key in channels
        ],
    )


async def test_all_panels_starts_at_the_defaults_whatever_the_first_panels_use(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    """A panel that updates later must not be locked or silenced by an earlier one."""
    await _second_entry(hass, hass_read_only_user.id)
    changed = {key: not value for key, value in DEFAULTS.items()}
    await _join(hass, hass_ws_client, hass_read_only_access_token, **changed)

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["seeded"] is True
    assert view["keys"] == list(DEFAULTS)
    assert view["values"] == DEFAULTS

    later = await _join(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID
    )
    assert later.sent("behaviour") == [DEFAULTS]


async def test_a_change_reaches_only_panels_that_follow_it_and_reset_drops_an_own(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    _rename(hass, await _second_entry(hass, hass_read_only_user.id), "beta")
    panel = await _join(hass, hass_ws_client, hass_read_only_access_token)
    older = await _join(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        fields=("system_central",),
    )

    lock = {"type": SET, "key": "kiosk_lock", "value": True}
    view = (await _admin(hass, hass_ws_client, lock))["result"]

    assert view["older"] == ["beta"]
    assert panel.sent("behaviour")[-1] == {**DEFAULTS, "kiosk_lock": True}
    assert older.ops(APPLY)
    assert all("behaviour" not in e["args"]["settings"] for e in older.ops(APPLY))

    # The panel keeps its own Off: it is named, and Reset asks it to follow again.
    panel.status["own"] = ["kiosk_lock"]
    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]
    assert view["differs"] == {
        "kiosk_lock": [
            {"entry_id": entry.entry_id, "panel": entry.title, "value": False}
        ]
    }
    reset = {"type": RESET, "entry_id": entry.entry_id, "key": "kiosk_lock"}
    assert (await _admin(hass, hass_ws_client, reset))["success"]
    assert [e["settings"] for e in panel.ops("settings")] == [
        {"behaviour_own_clear": "kiosk_lock"}
    ]
    panel.settings_outcome = "refused"
    refused = await _admin(hass, hass_ws_client, reset)
    assert refused["error"]["code"] == "behaviour_reset_refused"


async def test_a_panel_that_cannot_do_a_setting_neither_differs_nor_waits(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> None:
    await _second_entry(hass, hass_read_only_user.id)
    await _join(hass, hass_ws_client, hass_read_only_access_token)
    panel = await _join(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        did=OTHER_DID,
        unavailable=["dark_mode", "kiosk_lock"],
        dark_mode=False,
    )
    lock = {"type": SET, "key": "kiosk_lock", "value": True}
    assert (await _admin(hass, hass_ws_client, lock))["success"]
    panel.status["own"] = ["dark_mode", "kiosk_lock"]

    view = (await _admin(hass, hass_ws_client, {"type": GET}))["result"]

    assert view["differs"] == {}
    assert view["pending"] == []
    assert view["following"] == 2
    assert view["read"] == 2
    # How many panels each setting applies to, for the note under it.
    assert view["capable"] == {
        "dark_mode": 1,
        "touch_sound": 2,
        "silence_boot_chime": 2,
        "kiosk_lock": 1,
    }


@pytest.mark.parametrize(
    ("key", "value"),
    [("dark_mode", "off"), ("kiosk_lock", 1), ("touch_sound", None), ("wifi", True)],
)
async def test_anything_but_on_or_off_for_a_known_setting_is_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    key: str,
    value: Any,
) -> None:
    change = {"type": SET, "key": key, "value": value}
    refused = await _admin(hass, hass_ws_client, change)
    assert refused["error"]["code"] == "invalid_format"
    assert async_get_shared_settings(hass).central("behaviour") is None


@pytest.mark.parametrize("key", ["kiosk_lock", "touch_sound", "silence_boot_chime"])
async def test_an_open_card_is_told_when_a_panel_changes_a_setting_itself(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    key: str,
) -> None:
    """Unlocked at the panel: the card names it, with a Reset, without a reload."""
    panel = await _join(
        hass, hass_ws_client, hass_read_only_access_token, channels=(key,)
    )
    topics: list[str | None] = []
    async_dispatcher_connect(
        hass, SIGNAL_SIDEBAR, lambda _e, topic: topics.append(topic)
    )
    reported = await panel.request(
        {
            "type": "panel_assistant/report_state",
            "session": panel.token,
            "sync": "delta",
            "observations": [{"channel": key, "state": "known", "value": False}],
        }
    )
    assert reported["result"] == {"rejected": []}
    await _settle(hass)
    assert "behaviour" in topics
