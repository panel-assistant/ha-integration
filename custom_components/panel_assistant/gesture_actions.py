"""The fleet gesture map in the sidebar, and the gestures Panel Assistant runs.

The All panels Settings card reads and sets the map through the WebSocket
commands here. A panel tells Panel Assistant about a gesture whose action runs
in Home Assistant through its ``gesture`` event channel, naming the action it
resolved. Panel Assistant runs it, with the panel's name, device, area and the
gesture, only when Home Assistant set that action for the trigger on that panel:
a fleet map that panel acknowledged binds it (a panel holds whichever map it
last took), or the panel's own choice is it. A failure is logged, never
returned to the panel, whose event was already acknowledged.
"""

from __future__ import annotations

import asyncio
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
from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .client import is_version_at_least
from .const import DOMAIN
from .gestures import (
    DEFAULTS,
    IGNORE,
    MENU,
    NONE,
    TARGETS,
    TRIGGERS,
    action,
    parse_overrides,
    runs_in_home_assistant,
    valid_action,
)
from .lovelace_adapter import AnalysisUnavailable, async_list_dashboards
from .panel_names import panel_display_name
from .runtime import async_get_shared_settings
from .transport_protocol import MANAGE_SETTINGS, MANAGE_TIMEOUT, OUTCOME_APPLIED
from .transport_sessions import (
    async_get_sessions,
    async_manage,
    async_manage_outcome,
    async_sidebar_changed,
    session_manages,
    signal_gesture,
)

_LOGGER = logging.getLogger(__name__)

# The panel registry key holding its own choices, a JSON object string.
OVERRIDES_KEY: Final = "gesture_overrides"
# The managed setting that removes one trigger from a panel's own choices. The
# panel does the removal under its own settings lock, so two Resets, or a Reset
# beside an edit on the panel, never write back a stale map.
CLEAR_OVERRIDE_KEY: Final = "gesture_override_clear"
# Fired for the "Send a gesture event" action.
EVENT_GESTURE: Final = f"{DOMAIN}_gesture"
# The management read that returns a panel's setting values.
_CONFIG_VALUES: Final = "config.values"
TOPIC: Final = "gestures"


# Gesture builds before the action report. Keep this fixed until those builds
# retire so a new menu entry never opts an older panel in.
_LEGACY_ACTIONS: Final = frozenset(
    {
        "back",
        "next_view",
        "previous_view",
        "default_dashboard",
        "reload",
        "dashboard:",
        "wake",
        "screen_off",
        "brightness_up",
        "brightness_down",
        "navbar",
        "settings",
        "launcher",
        "lock",
        "assist",
        "script:",
        "automation:",
        "area:lights_off",
        "area:lights_on",
        "event",
    }
)


def _predates_gestures(hass: HomeAssistant, entry_id: str) -> bool:
    """Even before action reports, gesture builds advertised the event channel."""
    session = async_get_sessions(hass).latest(entry_id)
    if session is not None:
        return session.descriptors.get("gesture", {}).get("platform") != "event"

    # Before the first hello after a restart, the registry retains the app
    # version, optionally followed by " (build)". Stable and development
    # builds overlap in number. Exclude only releases before the 1.1 series,
    # including its prereleases in the eligible series.
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry_id), entry_id
    )
    if device is None or not device.sw_version:
        return False
    version = device.sw_version.partition(" (")[0]
    return is_version_at_least(version, "1.1.0-0") is False


async def _async_panel_gestures(
    hass: HomeAssistant, entry_id: str
) -> tuple[dict[str, str] | None, frozenset[str] | None]:
    """Read overrides and performed actions together in one management request."""
    if _predates_gestures(hass, entry_id):
        return None, None
    session = async_get_sessions(hass).get(entry_id)
    if not session_manages(session):
        return None, _LEGACY_ACTIONS
    assert session is not None
    try:
        outcome = await async_manage_outcome(
            hass, session, _CONFIG_VALUES, MANAGE_TIMEOUT
        )
    except HomeAssistantError:
        return None, _LEGACY_ACTIONS
    result = outcome.result
    if outcome.outcome != OUTCOME_APPLIED or not isinstance(result, dict):
        return None, _LEGACY_ACTIONS
    settings = result.get("settings")
    if not isinstance(settings, dict):
        return None, _LEGACY_ACTIONS
    actions = _LEGACY_ACTIONS
    if "gesture_actions" in result:
        reported = result["gesture_actions"]
        actions = (
            frozenset(item for item in reported if isinstance(item, str))
            if isinstance(reported, list)
            else frozenset()
        )
    return parse_overrides(settings.get(OVERRIDES_KEY)), actions


def _named(hass: HomeAssistant, domain: str) -> list[dict[str, str]]:
    states = hass.states.async_all(domain)
    return sorted(
        ({"target": state.entity_id, "name": state.name} for state in states),
        key=lambda row: (row["name"].casefold(), row["target"]),
    )


async def _async_menu(
    hass: HomeAssistant, bound: set[str], performed: frozenset[str]
) -> list[dict[str, Any]]:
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
        if f"{prefix}:" not in performed:
            found[group] = []
            continue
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
                    else [
                        {"action": choice} for choice in actions if choice in performed
                    ]
                )
            ],
        }
        for group, actions in MENU
    ]


async def _async_fleet_gestures(
    hass: HomeAssistant, bindings: dict[str, str]
) -> tuple[dict[str, list[dict[str, str]]], frozenset[str], list[str]]:
    """Per trigger, the connected panels whose own choice is not the fleet's."""
    entries = hass.config_entries.async_entries(
        DOMAIN, include_ignore=False, include_disabled=False
    )
    read = await asyncio.gather(
        *(_async_panel_gestures(hass, entry.entry_id) for entry in entries)
    )
    differs: dict[str, list[dict[str, str]]] = {}
    older = []
    for entry, (overrides, actions) in zip(entries, read, strict=True):
        if actions is None:
            older.append(panel_display_name(hass, entry))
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
    # A shared binding must work on every panel, including disconnected ones
    # for which we can only assume the original gesture set.
    if older:
        return differs, frozenset(), sorted(older, key=str.casefold)
    reports = [actions for _, actions in read if actions is not None]
    return (
        differs,
        frozenset.intersection(*reports) if reports else _LEGACY_ACTIONS,
        older,
    )


async def _async_view(hass: HomeAssistant) -> dict[str, Any]:
    bindings = async_get_shared_settings(hass).gestures["bindings"]
    differs, performed, older = await _async_fleet_gestures(hass, bindings)
    bound = {*bindings.values()} | {
        row["action"] for rows in differs.values() for row in rows
    }
    return {
        "triggers": list(TRIGGERS),
        "defaults": dict(DEFAULTS),
        "bindings": bindings,
        "menu": await _async_menu(hass, bound, performed),
        "differs": differs,
        "older": older,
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
    # A panel may have joined while the card was open. Keep removal and
    # ignoring a touch separate from assigning an executable action.
    if msg["action"] not in (NONE, IGNORE) and any(
        _predates_gestures(hass, entry.entry_id)
        for entry in hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        )
    ):
        connection.send_error(
            msg["id"], "gesture_unavailable", "A panel does not support gestures."
        )
        return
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
    overrides, _ = await _async_panel_gestures(hass, entry_id)
    if session is None or overrides is None:
        connection.send_error(
            msg["id"], "panel_unavailable", "The panel is not connected."
        )
        return
    if trigger in overrides:
        try:
            await async_manage(
                hass,
                session,
                MANAGE_SETTINGS,
                settings={CLEAR_OVERRIDE_KEY: trigger},
            )
        except HomeAssistantError:
            connection.send_error(
                msg["id"], "gesture_reset_refused", "The panel kept its own choice."
            )
            return
        async_sidebar_changed(hass, TOPIC)
    connection.send_result(msg["id"], await _async_view(hass))


async def _async_perform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    trigger: str,
    chosen: str | None,
    user_id: str,
) -> None:
    # The panel names the action it resolved the gesture to, from its own
    # choice or the map it holds; Panel Assistant runs exactly that, once it
    # finds Home Assistant set it there. A report without one comes from a
    # build that did not say, and runs nothing.
    if chosen is None or not valid_action(chosen) or not runs_in_home_assistant(chosen):
        _LOGGER.warning(
            "%s: gesture %s not run; the panel reported no Home Assistant action",
            entry.title,
            trigger,
        )
        return
    if not async_get_shared_settings(hass).granted(entry.entry_id, trigger, chosen):
        overrides, _ = await _async_panel_gestures(hass, entry.entry_id)
        if (overrides or {}).get(trigger) != chosen:
            _LOGGER.warning(
                "%s: gesture %s not run; %s is not set for it on this panel",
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
    context = Context(user_id=user_id)
    kind, _, target = chosen.partition(":")
    if chosen == "event":
        hass.bus.async_fire(EVENT_GESTURE, data, context=context)
    elif kind == "script":
        await hass.services.async_call(
            "script",
            "turn_on",
            {"entity_id": target, "variables": data},
            blocking=True,
            context=context,
        )
    elif kind == "automation":
        await hass.services.async_call(
            "automation",
            "trigger",
            {"entity_id": target, "variables": data},
            blocking=True,
            context=context,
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
            context=context,
        )


async def _async_run(
    hass: HomeAssistant,
    entry: ConfigEntry,
    trigger: str,
    chosen: str | None,
    user_id: str,
) -> None:
    try:
        await _async_perform(hass, entry, trigger, chosen, user_id)
    except (HomeAssistantError, vol.Invalid) as err:
        _LOGGER.warning("%s: gesture %s did not run: %s", entry.title, trigger, err)


@callback
def async_follow_gestures(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Run the Home Assistant action of each gesture this panel reports."""

    @callback
    def reported(trigger: str, chosen: str | None, user_id: str) -> None:
        if trigger not in DEFAULTS:
            return
        # Never in the panel's WebSocket handler: a script may take a while.
        hass.async_create_background_task(
            _async_run(hass, entry, trigger, chosen, user_id),
            f"{DOMAIN} gesture {trigger}",
        )

    return async_dispatcher_connect(hass, signal_gesture(entry.entry_id), reported)


@callback
def async_setup_gestures(hass: HomeAssistant) -> None:
    """Register the sidebar's gesture commands."""
    websocket_api.async_register_command(hass, ws_gestures)
    websocket_api.async_register_command(hass, ws_gestures_set)
    websocket_api.async_register_command(hass, ws_gestures_reset)
