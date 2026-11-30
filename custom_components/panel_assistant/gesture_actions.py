"""The fleet gesture map in the sidebar, and the gestures Panel Assistant runs.

The All panels Settings card reads and sets the map through the WebSocket
commands here. A panel tells Panel Assistant about a gesture whose action runs
in Home Assistant through its ``gesture`` event channel; the action is resolved
for that panel (its own ``gesture_overrides``, else the fleet map) and run with
the panel's name, device, area and the gesture. A failure is logged, never
returned to the panel, whose event was already acknowledged.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN
from .device import panel_display_name
from .gestures import (
    DEFAULTS,
    MENU,
    TARGETS,
    TRIGGERS,
    action,
    effective_action,
    parse_overrides,
    runs_in_home_assistant,
)
from .lovelace_adapter import AnalysisUnavailable, async_list_dashboards
from .shared_settings import async_get_shared_settings
from .transport_protocol import MANAGE_SETTINGS, MANAGE_TIMEOUT, OUTCOME_APPLIED
from .transport_sessions import (
    async_get_sessions,
    async_manage,
    async_manage_outcome,
    async_sidebar_changed,
    session_manages,
    signal_event,
)

_LOGGER = logging.getLogger(__name__)

# The event channel a panel declares, whose event types are the triggers.
CHANNEL: Final = "gesture"
# The panel registry key holding its own choices, a JSON object string.
OVERRIDES_KEY: Final = "gesture_overrides"
# Fired for the "Send a gesture event" action.
EVENT_GESTURE: Final = f"{DOMAIN}_gesture"
# The management read that returns a panel's setting values.
_CONFIG_VALUES: Final = "config.values"
TOPIC: Final = "gestures"


async def async_panel_overrides(
    hass: HomeAssistant, entry_id: str
) -> dict[str, str] | None:
    """The panel's own gesture choices; None while they cannot be read.

    A panel whose app predates overrides reports no such key: it has none.
    """
    session = async_get_sessions(hass).get(entry_id)
    if not session_manages(session):
        return None
    assert session is not None
    try:
        outcome = await async_manage_outcome(
            hass, session, _CONFIG_VALUES, MANAGE_TIMEOUT
        )
    except HomeAssistantError:
        return None
    result = outcome.result
    if outcome.outcome != OUTCOME_APPLIED or not isinstance(result, dict):
        return None
    settings = result.get("settings")
    if not isinstance(settings, dict):
        return None
    return parse_overrides(settings.get(OVERRIDES_KEY))


def _named(hass: HomeAssistant, domain: str) -> list[dict[str, str]]:
    states = hass.states.async_all(domain)
    return sorted(
        ({"target": state.entity_id, "name": state.name} for state in states),
        key=lambda row: (row["name"].casefold(), row["target"]),
    )


async def _async_menu(hass: HomeAssistant, bound: set[str]) -> list[dict[str, Any]]:
    """Each menu group in order, with its fixed actions or its current targets.

    A bound target Home Assistant no longer has (a removed script) stays in its
    group under its own ID, so the card can still show what is set. An option
    Panel Assistant runs, not the panel, says so (``ha``).
    """
    try:
        dashboards = [
            {"target": row["dashboard"], "name": row["title"]}
            for row in await async_list_dashboards(hass)
        ]
    except AnalysisUnavailable:
        dashboards = []
    found: dict[str, list[dict[str, Any]]] = {}
    for prefix, (group, domain) in TARGETS.items():
        rows = dashboards if domain is None else _named(hass, domain)
        found[group] = [
            {"action": f"{prefix}:{row['target']}", "name": row["name"]} for row in rows
        ]
        known = {option["action"] for option in found[group]}
        found[group] += [
            {"action": choice, "name": choice.partition(":")[2]}
            for choice in sorted(bound - known)
            if choice.partition(":")[0] == prefix
        ]
    return [
        {
            "group": group,
            "options": [
                {**option, "ha": True}
                if runs_in_home_assistant(option["action"])
                else option
                for option in (
                    found[group]
                    if actions is None
                    else [{"action": choice} for choice in actions]
                )
            ],
        }
        for group, actions in MENU
    ]


async def _async_differs(
    hass: HomeAssistant, bindings: dict[str, str]
) -> dict[str, list[dict[str, str]]]:
    """Per trigger, the connected panels whose own choice is not the fleet's."""
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if session_manages(async_get_sessions(hass).get(entry.entry_id))
    ]
    read = await asyncio.gather(
        *(async_panel_overrides(hass, entry.entry_id) for entry in entries)
    )
    differs: dict[str, list[dict[str, str]]] = {}
    for entry, overrides in zip(entries, read, strict=True):
        for trigger, choice in (overrides or {}).items():
            if choice != bindings[trigger]:
                differs.setdefault(trigger, []).append(
                    {
                        "entry_id": entry.entry_id,
                        "panel": panel_display_name(hass, entry),
                        "action": choice,
                    }
                )
    for rows in differs.values():
        rows.sort(key=lambda row: (row["panel"].casefold(), row["entry_id"]))
    return differs


async def _async_view(hass: HomeAssistant) -> dict[str, Any]:
    bindings = async_get_shared_settings(hass).gestures["bindings"]
    differs = await _async_differs(hass, bindings)
    bound = {*bindings.values()} | {
        row["action"] for rows in differs.values() for row in rows
    }
    return {
        "triggers": list(TRIGGERS),
        "defaults": dict(DEFAULTS),
        "bindings": bindings,
        "menu": await _async_menu(hass, bound),
        "differs": differs,
    }


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/gestures"})
@async_response
async def ws_gestures(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Show the fleet gesture map, its menu and the panels that differ."""
    connection.send_result(msg["id"], await _async_view(hass))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/gestures/set",
        vol.Required("trigger"): vol.In(TRIGGERS),
        vol.Required("action"): action,
    }
)
@async_response
async def ws_gestures_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Bind one trigger for every panel; panels take it in their sessions."""
    shared = async_get_shared_settings(hass)
    if await shared.async_set_gesture(msg["trigger"], msg["action"]):
        async_sidebar_changed(hass, TOPIC)
    connection.send_result(msg["id"], await _async_view(hass))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/gestures/reset",
        vol.Required("entry_id"): str,
        vol.Required("trigger"): vol.In(TRIGGERS),
    }
)
@async_response
async def ws_gestures_reset(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove one panel's own choice for a trigger, so it follows the fleet map."""
    entry_id, trigger = msg["entry_id"], msg["trigger"]
    session = async_get_sessions(hass).get(entry_id)
    overrides = await async_panel_overrides(hass, entry_id)
    if session is None or overrides is None:
        connection.send_error(
            msg["id"], "panel_unavailable", "The panel is not connected."
        )
        return
    if trigger in overrides:
        del overrides[trigger]
        try:
            await async_manage(
                hass,
                session,
                MANAGE_SETTINGS,
                settings={OVERRIDES_KEY: json.dumps(overrides, separators=(",", ":"))},
            )
        except HomeAssistantError:
            connection.send_error(
                msg["id"], "gesture_reset_refused", "The panel kept its own choice."
            )
            return
        async_sidebar_changed(hass, TOPIC)
    connection.send_result(msg["id"], await _async_view(hass))


async def _async_perform(hass: HomeAssistant, entry: ConfigEntry, trigger: str) -> None:
    # The panel resolved the gesture against the fleet map it last applied,
    # which is the current one only once it has acknowledged this revision.
    # That map is pinned here, and the gesture is dropped if a newer one
    # replaces it while the panel's own choices are being read.
    shared = async_get_shared_settings(hass)
    session = async_get_sessions(hass).get(entry.entry_id)
    revision, bindings = shared.revision, dict(shared.gestures["bindings"])
    if session is None or session.shared_settings_applied != revision:
        _LOGGER.warning(
            "%s: gesture %s not run; the panel has not applied the current gesture map",
            entry.title,
            trigger,
        )
        return
    overrides = await async_panel_overrides(hass, entry.entry_id)
    if overrides is None:
        # The panel reports a gesture only when its own resolution runs in
        # Home Assistant, and that resolution may be a choice of its own: the
        # fleet map is no stand-in for a choice that could not be read.
        _LOGGER.warning(
            "%s: gesture %s not run; the panel's own gestures could not be read",
            entry.title,
            trigger,
        )
        return
    if shared.revision != revision:
        _LOGGER.warning(
            "%s: gesture %s not run; the gesture map changed meanwhile",
            entry.title,
            trigger,
        )
        return
    chosen = effective_action(trigger, overrides, bindings)
    if not runs_in_home_assistant(chosen):
        _LOGGER.debug(
            "%s: gesture %s is %s here, which the panel runs itself",
            entry.title,
            trigger,
            chosen,
        )
        return
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    area_id = device.area_id if device is not None else None
    data = {
        "panel": panel_display_name(hass, entry),
        "device_id": device.id if device is not None else None,
        "area_id": area_id,
        "gesture": trigger,
    }
    kind, _, target = chosen.partition(":")
    if chosen == "event":
        hass.bus.async_fire(EVENT_GESTURE, data)
    elif kind == "script":
        await hass.services.async_call(
            "script",
            "turn_on",
            {"entity_id": target, "variables": data},
            blocking=True,
        )
    elif kind == "automation":
        await hass.services.async_call(
            "automation",
            "trigger",
            {"entity_id": target, "variables": data},
            blocking=True,
        )
    elif area_id is None:
        _LOGGER.debug(
            "%s: gesture %s acts on the panel's area, and it has none",
            entry.title,
            trigger,
        )
    else:
        await hass.services.async_call(
            "light",
            "turn_off" if target == "lights_off" else "turn_on",
            {"area_id": area_id},
            blocking=True,
        )


async def _async_run(hass: HomeAssistant, entry: ConfigEntry, trigger: str) -> None:
    try:
        await _async_perform(hass, entry, trigger)
    except (HomeAssistantError, vol.Invalid) as err:
        _LOGGER.warning("%s: gesture %s did not run: %s", entry.title, trigger, err)


@callback
def async_follow_gestures(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Run the Home Assistant action of each gesture this panel reports."""

    @callback
    def reported(channel: str, event_type: str) -> None:
        if channel != CHANNEL or event_type not in DEFAULTS:
            return
        # Never in the panel's WebSocket handler: a script may take a while.
        hass.async_create_background_task(
            _async_run(hass, entry, event_type), f"{DOMAIN} gesture {event_type}"
        )

    return async_dispatcher_connect(hass, signal_event(entry.entry_id), reported)


@callback
def async_setup_gestures(hass: HomeAssistant) -> None:
    """Register the sidebar's gesture commands."""
    websocket_api.async_register_command(hass, ws_gestures)
    websocket_api.async_register_command(hass, ws_gestures_set)
    websocket_api.async_register_command(hass, ws_gestures_reset)
