"""Relay labels set in Panel Assistant options and delivered via ha_facts."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.panel_assistant.const import CONF_RELAY_LABELS
from custom_components.panel_assistant.ha_facts import (
    relay_labels_from_options,
    session_relay_count,
)
from custom_components.panel_assistant.options_flow import HaPaneldOptionsFlow
from tests.property.test_options_flow_properties import make_flow, run

from .test_availability import _load
from .test_ha_facts import _answer, _next, _nothing_until_the_next_area_push
from .test_management import MANAGED, _connect
from .test_transport import HELLO, WsClientFactory

_NON_RELAY_CHANNELS: list[dict[str, Any]] = [
    channel for channel in HELLO["channels"] if channel.get("family") != "relay"
]


def _relay_channels(count: int) -> list[dict[str, Any]]:
    return [
        {
            "channel": f"relay{index}",
            "platform": "switch",
            "translation_key": "relay",
            "unique_suffix": f"relay{index}",
            "family": "relay",
            "index": index,
            "entity_category": None,
            "enabled_default": True,
            "device_class": None,
            "unit": None,
            "state_class": None,
            "force_update": False,
            "options": None,
            "min": None,
            "max": None,
            "step": None,
        }
        for index in range(1, count + 1)
    ]


def test_relay_labels_from_options_filters_invalid_entries() -> None:
    """Keep only canonical 1..16 keys with trimmed non-empty labels <= 64 chars."""
    assert relay_labels_from_options(
        {
            CONF_RELAY_LABELS: {
                "1": "  Ceiling light  ",
                "2": "   ",
                "0": "Zero",
                "17": "Too high",
                "01": "Leading zero",
                "3": "x" * 65,
                "4": "Wall sconce",
                "bad": "Ignored",
            }
        }
    ) == {"1": "Ceiling light", "4": "Wall sconce"}
    assert relay_labels_from_options({}) == {}
    assert relay_labels_from_options({CONF_RELAY_LABELS: "not-a-dict"}) == {}
    assert session_relay_count(None) == 0


def test_options_menu_omits_relays_without_relays_and_tolerates_unset_hass() -> None:
    """A panel with no relays or saved labels does not show the relays menu item."""
    flow = make_flow(options={})
    kind, kw = run(HaPaneldOptionsFlow.async_step_init(flow, None))
    assert kind == "menu"
    assert "relays" not in kw["menu_options"]

    saved_flow = make_flow(options={CONF_RELAY_LABELS: {"1": "Desk"}})
    kind2, kw2 = run(HaPaneldOptionsFlow.async_step_init(saved_flow, None))
    assert kind2 == "menu"
    assert "relays" in kw2["menu_options"]


async def test_options_flow_sets_and_clears_relay_labels_and_pushes_ha_facts(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """Relay labels appear in hello, edit in Configure -> Relays, and push live."""
    entry = await _load(hass, hass_admin_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        channels=[*_NON_RELAY_CHANNELS, *_relay_channels(2)],
    )

    # Before any label is saved, a relay panel's hello carries an empty map so
    # cleared/unlabelled mounted buttons stay synchronized across reconnects.
    assert panel.result["ha"]["relay_labels"] == {}

    # Configure menu offers relays when the live session describes relays.
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    assert "relays" in menu["menu_options"]

    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "relays"}
    )
    assert form["type"] is FlowResultType.FORM
    assert form["step_id"] == "relays"
    schema_keys = {key.schema for key in form["data_schema"].schema}
    assert schema_keys == {"relay_1", "relay_2"}

    saved = await hass.config_entries.options.async_configure(
        form["flow_id"], {"relay_1": "  Ceiling light  ", "relay_2": "Hallway"}
    )
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_RELAY_LABELS] == {
        "1": "Ceiling light",
        "2": "Hallway",
    }

    # Saving pushes ha_facts.update with the updated relay_labels section.
    request = await _next(hass, panel)
    assert request["op"] == "ha_facts.update"
    assert request["args"] == {
        "ha": {"relay_labels": {"1": "Ceiling light", "2": "Hallway"}}
    }
    await _answer(hass, panel, request, "applied")

    # Clearing both labels removes the option and pushes an empty map so the
    # panel drops its cached labels back to defaults.
    menu2 = await hass.config_entries.options.async_init(entry.entry_id)
    form2 = await hass.config_entries.options.async_configure(
        menu2["flow_id"], {"next_step_id": "relays"}
    )
    cleared = await hass.config_entries.options.async_configure(
        form2["flow_id"], {"relay_1": "  ", "relay_2": ""}
    )
    assert cleared["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_RELAY_LABELS not in entry.options

    clear_request = await _next(hass, panel)
    assert clear_request["op"] == "ha_facts.update"
    assert clear_request["args"] == {"ha": {"relay_labels": {}}}
    await _answer(hass, panel, clear_request, "applied")
    await _nothing_until_the_next_area_push(hass, panel, "Porch")


async def test_hello_carries_saved_relay_labels_and_omits_for_non_relay_panels(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """Saved labels travel in hello; panels without relays or labels omit them."""
    entry = await _load(hass, hass_admin_user.id)

    no_relay_panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, channels=[]
    )
    assert "relay_labels" not in no_relay_panel.result["ha"]
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert "relays" not in menu["menu_options"]
    await no_relay_panel.client.close()
    await hass.async_block_till_done()

    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Lamp"}}
    )
    await hass.async_block_till_done()

    relay_panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        channels=[*_NON_RELAY_CHANNELS, *_relay_channels(1)],
    )
    assert relay_panel.result["ha"]["relay_labels"] == {"1": "Lamp"}


async def test_failed_clear_push_retries_on_next_refresh(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """A failed {} clear push keeps the prior sent marker so refresh retries it."""
    entry = await _load(hass, hass_admin_user.id)
    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Ceiling"}}
    )
    await hass.async_block_till_done()
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        channels=[*_NON_RELAY_CHANNELS, *_relay_channels(1)],
    )
    assert panel.result["ha"]["relay_labels"] == {"1": "Ceiling"}

    # Clear labels; first push fails transiently on the panel.
    hass.config_entries.async_update_entry(entry, options={})
    first_clear = await _next(hass, panel)
    assert first_clear["op"] == "ha_facts.update"
    assert first_clear["args"] == {"ha": {"relay_labels": {}}}
    await _answer(hass, panel, first_clear, "failed", code="expired")
    await hass.async_block_till_done()

    # The next refresh retries the empty {} clear instead of leaving "Ceiling" stale.
    from custom_components.panel_assistant.ha_facts import async_get_ha_facts
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    async_get_ha_facts(hass).refresh(async_get_sessions(hass).get(entry.entry_id))
    retry_clear = await _next(hass, panel)
    assert retry_clear["op"] == "ha_facts.update"
    assert retry_clear["args"] == {"ha": {"relay_labels": {}}}
    await _answer(hass, panel, retry_clear, "applied")
    await _nothing_until_the_next_area_push(hass, panel, "Porch")


async def test_relays_form_survives_disconnect_and_clears_omitted_keys(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """Offered relay indices persist across disconnects and omitted fields clear."""
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    entry = await _load(hass, hass_admin_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        channels=[*_NON_RELAY_CHANNELS, *_relay_channels(2)],
    )
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "relays"}
    )
    assert form["type"] is FlowResultType.FORM

    # Panel disconnects and its held session expires before the owner clicks Save.
    await panel.client.close()
    await hass.async_block_till_done()
    async_get_sessions(hass).forget_entry(entry.entry_id)

    saved = await hass.config_entries.options.async_configure(
        form["flow_id"], {"relay_1": "Ceiling", "relay_2": "Hall"}
    )
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_RELAY_LABELS] == {"1": "Ceiling", "2": "Hall"}

    # Re-open and omit relay_2 (as HA does when clearing an optional text field).
    menu2 = await hass.config_entries.options.async_init(entry.entry_id)
    form2 = await hass.config_entries.options.async_configure(
        menu2["flow_id"], {"next_step_id": "relays"}
    )
    updated = await hass.config_entries.options.async_configure(
        form2["flow_id"], {"relay_1": "Ceiling"}
    )
    assert updated["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_RELAY_LABELS] == {"1": "Ceiling"}


async def test_failed_update_invalidates_dedup_so_revert_still_pushes(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """An uncertain failed push invalidates sent state so reverting to A pushes A."""
    entry = await _load(hass, hass_admin_user.id)
    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Ceiling"}}
    )
    await hass.async_block_till_done()
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        channels=[*_NON_RELAY_CHANNELS, *_relay_channels(1)],
    )
    assert panel.result["ha"]["relay_labels"] == {"1": "Ceiling"}

    # Push B ("Hall"), panel applies B but ACK fails/is lost.
    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Hall"}}
    )
    push_b = await _next(hass, panel)
    assert push_b["op"] == "ha_facts.update"
    assert push_b["args"] == {"ha": {"relay_labels": {"1": "Hall"}}}
    await _answer(hass, panel, push_b, "failed", code="expired")
    await hass.async_block_till_done()

    # Reverting back to A ("Ceiling") must still push A (not suppress as unchanged).
    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Ceiling"}}
    )
    push_a = await _next(hass, panel)
    assert push_a["op"] == "ha_facts.update"
    assert push_a["args"] == {"ha": {"relay_labels": {"1": "Ceiling"}}}
    await _answer(hass, panel, push_a, "applied")
    await _nothing_until_the_next_area_push(hass, panel, "Porch")


async def test_saved_label_cleared_on_zero_relay_session_pushes_empty_and_retries(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """Clearing a saved label on a zero-relay session pushes and retries {}."""
    from custom_components.panel_assistant.ha_facts import async_get_ha_facts
    from custom_components.panel_assistant.transport_sessions import async_get_sessions

    entry = await _load(hass, hass_admin_user.id)
    hass.config_entries.async_update_entry(
        entry, options={CONF_RELAY_LABELS: {"1": "Heater"}}
    )
    await hass.async_block_till_done()

    # Session advertises no relay descriptors, yet hello sent the saved Heater label.
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, channels=[]
    )
    assert panel.result["ha"]["relay_labels"] == {"1": "Heater"}

    # Owner clears the last label through Configure -> Relays.
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert "relays" in menu["menu_options"]
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "relays"}
    )
    cleared = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert cleared["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_RELAY_LABELS not in entry.options

    first_clear = await _next(hass, panel)
    assert first_clear["op"] == "ha_facts.update"
    assert first_clear["args"] == {"ha": {"relay_labels": {}}}
    await _answer(hass, panel, first_clear, "failed", code="expired")
    await hass.async_block_till_done()

    # Even after the failed clear invalidated ha_facts_sent, refresh retries {}.
    async_get_ha_facts(hass).refresh(async_get_sessions(hass).get(entry.entry_id))
    retry_clear = await _next(hass, panel)
    assert retry_clear["op"] == "ha_facts.update"
    assert retry_clear["args"] == {"ha": {"relay_labels": {}}}
    await _answer(hass, panel, retry_clear, "applied")
    await _nothing_until_the_next_area_push(hass, panel, "Porch")
