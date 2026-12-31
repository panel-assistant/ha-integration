"""All panels' Overview tab: one card of facts and controls per panel.

The overview reads what Panel Assistant already holds for each panel (its
coordinator, its live session's channels and Home Assistant's registries) and
pushes one list of cards to the browser whenever any of it changes. Nothing
here opens a connection to a panel or polls one.

Controls go to the panel over its session, the same command a native entity
sends, so a card works whether or not that entity is enabled in Home Assistant.
Only the channels in ``CONTROLS`` can be sent, and only to a panel whose
session describes them. The screen preview is the panel's own screenshot and
tap operations, carried by the sidebar relay with the administrator's identity.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .const import DOMAIN, update_unique_id
from .hero_images import CHECK_S, SIGNAL_HERO_IMAGES, HeroImages, hero_images
from .issue_ids import panel_failure_issue_id
from .panel_names import attached_panels, panel_display_name
from .panel_status import panel_status
from .renderer_order import resolve_renderers
from .renderer_preference import AUTOMATIC, renderer_preference, set_renderer_preference
from .runtime import async_get_panel_updates
from .shelly_overlay import (
    SHELLY_OVERLAY_CHOICES,
    SHELLY_OVERLAY_SHOWN,
    async_apply_shelly_overlay,
    has_shelly_launcher,
    shelly_overlay_is_showing,
    shelly_overlay_preference,
)
from .subscription_end import send_ended
from .transport_protocol import (
    CAPABILITY_COMMANDS,
    CAPABILITY_UI_BUNDLE,
    STATE_KNOWN,
)
from .transport_sessions import (
    SIGNAL_SIDEBAR,
    async_get_sessions,
    async_send_command,
    async_sidebar_changed,
    signal_observations,
    signal_session_changed,
)
from .ui_relay import async_browser_manage

# The panel actions a card can take, in the order the card shows them. Each is
# a channel the panel describes; a panel that does not describe one has no
# such control.
CONTROLS: Final = (
    "screen",
    "reload",
    "dashboard",
    "identify",
    "back",
    "launcher",
    "android_settings",
    "reboot",
)
# The panel refuses these while its kiosk lock keeps it on its dashboard.
KIOSK_LOCKED: Final = frozenset({"launcher", "android_settings"})
# The card's one Dashboard button: the panel brings its dashboard forward, or
# reloads it when it is already in front. Sent as the panel's remote action.
DASHBOARD_OR_RELOAD: Final = "dashboard_or_reload"
# Channel readings a card shows.
READINGS: Final = (
    "diag_cpu",
    "diag_memory",
    "diag_soc_temp",
    "diag_wifi_rssi",
    "diag_boot",
    "diag_ip",
)
# Readings such as CPU use change every few seconds; one push a second at most.
PUSH_INTERVAL_S: Final = 1.0
# The panel's own deadline for a tap and its fresh screenshot (the Dashboard's).
TAP_DEADLINE_MS: Final = 60_000
MAX_PANELS: Final = 200


def _coordinator(entry: ConfigEntry) -> Any:
    if entry.state is not ConfigEntryState.LOADED:
        return None
    return getattr(getattr(entry, "runtime_data", None), "coordinator", None)


def _known(session: Any, channel: str) -> Any:
    observation = session.observations.get(channel) if session is not None else None
    if observation is None or observation.state != STATE_KNOWN:
        return None
    return observation.value


def _described(session: Any, channel: str) -> bool:
    return (
        session is not None
        and channel in session.descriptors
        and channel not in session.unknown_channels
    )


def _reading(session: Any, channel: str) -> dict[str, Any] | None:
    if not _described(session, channel):
        return None
    value = _known(session, channel)
    unit = session.descriptors[channel].get("unit")
    return {"value": value, "unit": unit}


def _issues(issues: list[ir.IssueEntry], entry_id: str) -> list[dict[str, Any]]:
    """The panel's open Repairs, most severe first, as Home Assistant shows them."""
    order = {"critical": 0, "error": 1, "warning": 2}
    # An update failure's ID is a hash, so it does not contain the entry's.
    update_failure = panel_failure_issue_id(f"update:{entry_id}")
    found = [
        issue
        for issue in issues
        if (entry_id in issue.issue_id or issue.issue_id == update_failure)
        and issue.active
        and issue.dismissed_version is None
    ]
    found.sort(key=lambda issue: (order.get(str(issue.severity), 3), issue.issue_id))
    return [
        {
            "issue_id": issue.issue_id,
            "translation_key": issue.translation_key,
            "placeholders": dict(issue.translation_placeholders or {}),
            "severity": str(issue.severity),
        }
        for issue in found
    ]


def _update(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    entity_id = er.async_get(hass).async_get_entity_id(
        "update", DOMAIN, update_unique_id(entry_id)
    )
    state = hass.states.get(entity_id) if entity_id is not None else None
    if state is None:
        return None
    return {
        "available": state.state == "on",
        "installed": state.attributes.get("installed_version"),
        "latest": state.attributes.get("latest_version"),
        # Opening this entity shows Home Assistant's update dialog, with Install.
        "entity_id": entity_id,
    }


def _hero(
    heroes: HeroImages, device: Any, coordinator: Any, role: str = "url"
) -> str | None:
    """The exact model the panel states, where its profile covers several, or
    last stated on its device card while it is away, else the device card's
    model. ``role`` "dark" asks for its dark-background hero, "icon" and
    "icon_dark" for its square icons."""
    if device is None:
        return None
    status = getattr(getattr(coordinator, "data", None), "status", None)
    hardware = getattr(status, "panel_assistant_hardware", None) or {}
    variant = hardware.get("model_variant") or device.model_id
    if variant:
        # A matched exact model decides, even with no hero of its own.
        matched, url = heroes.match(device.manufacturer, variant, role)
        if matched:
            return url
    return heroes.lookup(device.manufacturer, device.model, role)


def _renderer_order(hass: HomeAssistant, entry: ConfigEntry) -> tuple[str, ...]:
    status = getattr(getattr(_coordinator(entry), "data", None), "status", None)
    webview = getattr(status, "webview", None)
    if webview is None:
        return ()
    return resolve_renderers(hass, entry.entry_id, webview.profile_id)


def _renderer_menu(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any] | None:
    order = _renderer_order(hass, entry)
    preference = renderer_preference(entry)
    if preference == AUTOMATIC and order in ((), ("webview",)):
        return None
    updates = async_get_panel_updates(hass)
    choice = updates.offered_choice(entry.entry_id) if updates else None
    blocked = choice.blocked_reason if choice else None
    if preference == AUTOMATIC and blocked != "insufficient_storage":
        # The menu's only other reason tells the owner to choose Automatic.
        blocked = None
    return {
        "order": order,
        "preference": preference,
        "blocked": blocked,
        "chosen": choice.chosen if choice else None,
    }


def _shelly_overlay_menu(entry: ConfigEntry) -> dict[str, Any] | None:
    """Return Shelly overlay control state for panels with Shelly's launcher."""
    if not has_shelly_launcher(entry):
        return None
    return {
        "preference": shelly_overlay_preference(entry),
        "showing": shelly_overlay_is_showing(entry),
    }


def _card(
    hass: HomeAssistant,
    entry: ConfigEntry,
    issues: list[ir.IssueEntry],
    heroes: HeroImages,
) -> dict[str, Any]:
    coordinator = _coordinator(entry)
    sessions = async_get_sessions(hass)
    session = sessions.get(entry.entry_id)
    if session is not None and not session.full_sync_complete:
        session = None
    # What the card shows stays through a reconnect, as the entities' states
    # do; what it sends needs the live session.
    shown = sessions.rendered(entry.entry_id)
    if shown is not None and not shown.full_sync_complete:
        shown = None
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    area = (
        ar.async_get(hass).async_get_area(device.area_id)
        if device is not None and device.area_id
        else None
    )
    health = getattr(getattr(coordinator, "data", None), "health", None)
    if coordinator is None:
        state = "not_loaded"
    elif coordinator.restart_notice is not None:
        state = "restarting"
    elif coordinator.available:
        state = "online"
    else:
        state = "offline"
    address = getattr(getattr(coordinator, "client", None), "address", None)
    screen = _known(shown, "screen") if _described(shown, "screen") else None
    commands = session is not None and CAPABILITY_COMMANDS in session.capabilities
    kiosk_locked = _known(shown, "kiosk_lock") is True
    relay = session is not None and CAPABILITY_UI_BUNDLE in session.capabilities
    # An older app states nothing; its screen view keeps offering both.
    access = getattr(session, "screen_access", None) or {"view": True, "control": True}
    evidence = getattr(coordinator, "connection_evidence", None)
    return {
        "entry_id": entry.entry_id,
        "title": panel_display_name(hass, entry),
        "device_id": device.id if device is not None else None,
        "state": state,
        "status": panel_status(hass, coordinator, entry.entry_id)
        if coordinator is not None
        else None,
        "area": area.name if area is not None else None,
        "model": device.model if device is not None else None,
        "manufacturer": device.manufacturer if device is not None else None,
        # The model's product picture from the image CMS, or None for the icon.
        "hero": _hero(heroes, device, coordinator),
        # Its picture for a dark theme, or None to keep the hero there too.
        "hero_dark": _hero(heroes, device, coordinator, "dark"),
        # Its square icons, which the card's square prefers to the hero.
        "icon": _hero(heroes, device, coordinator, "icon"),
        "icon_dark": _hero(heroes, device, coordinator, "icon_dark"),
        "version": getattr(health, "version", None),
        "version_code": getattr(health, "version_code", None),
        "update": _update(hass, entry.entry_id),
        "renderer": _renderer_menu(hass, entry),
        "shelly_overlay": _shelly_overlay_menu(entry),
        "address": getattr(address, "host", None),
        "readings": {channel: _reading(shown, channel) for channel in READINGS},
        "screen": {
            "on": bool(screen.get("on")),
            "brightness": screen.get("brightness"),
        }
        if isinstance(screen, dict)
        else None,
        # Commands need the commands grant; the preview needs the sidebar relay.
        "controls": [
            channel
            for channel in CONTROLS
            if commands
            and _described(session, channel)
            and not (kiosk_locked and channel in KIOSK_LOCKED)
        ],
        # The screen view: the panel's screenshot over the sidebar relay, and
        # taps on it where the panel can take them.
        "preview": relay and access["view"],
        "preview_control": relay and access["view"] and access["control"],
        # When Home Assistant last heard the panel answer a poll.
        "last_seen": evidence.get("last_success")
        if isinstance(evidence, dict)
        else None,
        "issues": _issues(issues, entry.entry_id),
    }


@callback
def overview_cards(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every attached panel's card, in the sidebar's order (by display name)."""
    entries = sorted(
        attached_panels(hass),
        key=lambda entry: (panel_display_name(hass, entry).casefold(), entry.entry_id),
    )[:MAX_PANELS]
    issues = [
        issue
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    ]
    heroes = hero_images(hass)
    return [_card(hass, entry, issues, heroes) for entry in entries]


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/overview"})
@callback
def ws_overview(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Push every panel's card now and whenever what a card shows changes.

    A burst of changes is one push, and readings that change every few seconds
    are pushed at most once a second. A list equal to the last one sent is
    sent again only while a panel is offline: the page works out its "Last
    seen" age when a list arrives, and each failed poll signals one.
    """
    msg_id = msg["id"]
    sent: list[dict[str, Any]] | None = None
    handle: asyncio.TimerHandle | asyncio.Handle | None = None
    last_push = 0.0
    unsubscribers: list[Callable[[], None]] = []
    per_entry: dict[str, list[Callable[[], None]]] = {}
    tracked: set[str] = set()
    cancel_tracking: Callable[[], None] | None = None

    @callback
    def close() -> None:
        nonlocal handle, cancel_tracking
        if handle is not None:
            handle.cancel()
            handle = None
        if cancel_tracking is not None:
            cancel_tracking()
            cancel_tracking = None
        while unsubscribers:
            unsubscribers.pop()()
        for listeners in per_entry.values():
            for unsubscribe in listeners:
                unsubscribe()
        per_entry.clear()

    @callback
    def follow_entries() -> None:
        """Listen to each attached panel's session and update entity."""
        nonlocal cancel_tracking, tracked
        entry_ids = {
            entry.entry_id for entry in hass.config_entries.async_entries(DOMAIN)
        }
        for entry_id in list(per_entry):
            if entry_id not in entry_ids:
                for unsubscribe in per_entry.pop(entry_id):
                    unsubscribe()
        for entry_id in entry_ids - per_entry.keys():
            per_entry[entry_id] = [
                async_dispatcher_connect(hass, signal_observations(entry_id), observed),
                async_dispatcher_connect(
                    hass, signal_session_changed(entry_id), schedule
                ),
            ]
        registry = er.async_get(hass)
        updates = {
            entity_id
            for entry_id in entry_ids
            if (
                entity_id := registry.async_get_entity_id(
                    "update", DOMAIN, update_unique_id(entry_id)
                )
            )
            is not None
        }
        if updates != tracked:
            if cancel_tracking is not None:
                cancel_tracking()
            tracked = updates
            cancel_tracking = (
                async_track_state_change_event(hass, sorted(updates), schedule)
                if updates
                else None
            )

    @callback
    def flush() -> None:
        nonlocal handle, sent, last_push
        handle = None
        if connection.subscriptions.get(msg_id) is not ended:
            close()
            return
        user = connection.user
        if user is None or not user.is_active or not user.is_admin:
            connection.subscriptions.pop(msg_id, None)
            close()
            connection.send_error(msg_id, "unauthorized", "Administrator required")
            return
        follow_entries()
        cards = overview_cards(hass)
        last_push = hass.loop.time()
        if cards != sent or any(card["state"] == "offline" for card in cards):
            sent = cards
            connection.send_message(event_message(msg_id, {"panels": cards}))

    @callback
    def schedule(*_: Any) -> None:
        nonlocal handle
        if handle is not None:
            return
        wait = last_push + PUSH_INTERVAL_S - hass.loop.time()
        handle = (
            hass.loop.call_later(wait, flush)
            if wait > 0
            else hass.loop.call_soon(flush)
        )

    @callback
    def observed(_channels: Any = None) -> None:
        schedule()

    @callback
    def any_event(_event: Event[Any]) -> None:
        schedule()

    unsubscribers.append(async_dispatcher_connect(hass, SIGNAL_SIDEBAR, schedule))
    unsubscribers.append(async_dispatcher_connect(hass, SIGNAL_HERO_IMAGES, schedule))
    for event_type in (
        dr.EVENT_DEVICE_REGISTRY_UPDATED,
        ar.EVENT_AREA_REGISTRY_UPDATED,
        er.EVENT_ENTITY_REGISTRY_UPDATED,
        ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED,
    ):
        unsubscribers.append(hass.bus.async_listen(event_type, any_event))

    @callback
    def refresh_pictures(_now: datetime | None = None) -> None:
        hero_images(hass).refresh()

    # Only an open Overview asks for the pictures, so a failed read is retried
    # while somebody is looking and never otherwise.
    unsubscribers.append(
        async_track_time_interval(hass, refresh_pictures, timedelta(seconds=CHECK_S))
    )

    @callback
    def ended() -> None:
        close()
        send_ended(connection, msg_id)

    connection.subscriptions[msg_id] = ended
    connection.send_result(msg_id)
    refresh_pictures()
    follow_entries()
    sent = overview_cards(hass)
    last_push = hass.loop.time()
    connection.send_message(event_message(msg_id, {"panels": sent}))


def _screen_value(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or type(value.get("on")) is not bool:
        raise vol.Invalid("screen needs on")
    result: dict[str, Any] = {"on": value["on"]}
    if value["on"] and "brightness" in value:
        brightness = value["brightness"]
        if type(brightness) is not int or not 1 <= brightness <= 255:
            raise vol.Invalid("brightness is 1 to 255")
        result["brightness"] = brightness
    return result


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/overview/command",
        vol.Required("entry_id"): str,
        vol.Required("channel"): vol.In(
            (*CONTROLS, DASHBOARD_OR_RELOAD, "renderer", "shelly_overlay")
        ),
        vol.Optional("value"): object,
    }
)
@async_response
async def ws_overview_command(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send one card control to its panel and answer when the panel has."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "No such panel.")
        return
    channel = msg["channel"]
    if channel == "renderer":
        preference = msg.get("value")
        try:
            if not isinstance(preference, str):
                raise ValueError
            set_renderer_preference(
                hass, entry, preference, _renderer_order(hass, entry)
            )
        except ValueError:
            connection.send_error(msg["id"], "invalid_renderer", "Unavailable renderer")
            return
        async_sidebar_changed(hass, "renderer")
        connection.send_result(msg["id"], _renderer_menu(hass, entry))
        return
    if channel == "shelly_overlay":
        if not has_shelly_launcher(entry):
            connection.send_error(
                msg["id"], "not_supported", "This panel has no such control."
            )
            return
        raw = msg.get("value")
        authorize = False
        if isinstance(raw, dict):
            choice = raw.get("value")
            authorize = raw.get("authorize") is True
        else:
            choice = raw
        if not isinstance(choice, str) or choice not in SHELLY_OVERLAY_CHOICES:
            connection.send_error(
                msg["id"], "invalid_format", "Expected hidden or shown."
            )
            return
        result = await async_apply_shelly_overlay(
            hass,
            entry,
            show=(choice == SHELLY_OVERLAY_SHOWN),
            authorize=authorize,
        )
        if result.needs_adb_authorization:
            connection.send_error(
                msg["id"],
                "adb_authorization_required",
                "Approve Home Assistant on the panel first.",
            )
            return
        if not result.applied:
            connection.send_error(
                msg["id"],
                result.error or "shelly_overlay_failed",
                "Could not update Shelly's buttons on this panel.",
            )
            return
        current = hass.config_entries.async_get_entry(entry.entry_id)
        connection.send_result(
            msg["id"],
            None if current is None else _shelly_overlay_menu(current),
        )
        return
    session = async_get_sessions(hass).get(entry.entry_id)
    if channel == DASHBOARD_OR_RELOAD and session is not None:
        # An app that states its screen access also takes the combined action;
        # an older one brings its dashboard forward.
        if (
            session.screen_access is not None
            and CAPABILITY_UI_BUNDLE in session.capabilities
            and _described(session, "dashboard")
        ):
            await _remote_action(hass, connection, msg, DASHBOARD_OR_RELOAD)
            return
        channel = "dashboard"
    if (
        session is None
        or not _described(session, channel)
        or CAPABILITY_COMMANDS not in session.capabilities
    ):
        connection.send_error(
            msg["id"], "not_supported", "This panel has no such control."
        )
        return
    try:
        value = _screen_value(msg.get("value")) if channel == "screen" else None
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    try:
        await async_send_command(hass, session, channel, value)
    except HomeAssistantError as err:
        connection.send_error(
            msg["id"],
            err.translation_key or "failed",
            str(err) or "The panel did not apply it.",
        )
        return
    connection.send_result(msg["id"])


async def _remote_action(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any], action: str
) -> None:
    """Run one of the panel's remote actions and answer when the panel has taken it."""
    try:
        outcome, _ = await async_browser_manage(
            hass, connection, msg["entry_id"], "action", {"a": action}
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "panel_unavailable", str(err))
        return
    if outcome.outcome != "applied":
        connection.send_error(
            msg["id"],
            outcome.code or outcome.outcome or "failed",
            "The panel did not apply it.",
        )
        return
    connection.send_result(msg["id"])


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/overview/screen",
        vol.Required("entry_id"): str,
        vol.Optional("tap"): {
            vol.Required("x"): vol.All(int, vol.Range(min=0, max=16383)),
            vol.Required("y"): vol.All(int, vol.Range(min=0, max=16383)),
        },
    }
)
@async_response
async def ws_overview_screen(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the panel's screenshot, after a tap at a screenshot pixel if asked.

    A tap is sent once. Its outcome can be unknown (the panel's answer was
    lost); the browser then asks for a plain screenshot, never the tap again.
    """
    tap = msg.get("tap")
    # A dialog opened before the panel reconnected may still offer taps: the
    # panel's current hello decides, and one that says it cannot take taps
    # gets none. An app that states nothing keeps taps.
    access = getattr(
        async_get_sessions(hass).get(msg["entry_id"]), "screen_access", None
    )
    if tap is not None and access is not None and not access["control"]:
        connection.send_error(
            msg["id"], "not_supported", "This panel cannot take taps now."
        )
        return
    op, args, deadline = (
        ("input", {"x": tap["x"], "y": tap["y"], "capture": 1}, TAP_DEADLINE_MS)
        if tap is not None
        else ("screenshot", {}, None)
    )
    try:
        outcome, data = await async_browser_manage(
            hass, connection, msg["entry_id"], op, args, deadline_ms=deadline
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "panel_unavailable", str(err))
        return
    image = data if data is not None else outcome.result
    if outcome.outcome != "applied" or not isinstance(image, bytes | bytearray):
        connection.send_error(
            msg["id"],
            outcome.code or outcome.outcome or "failed",
            "The panel did not return a screenshot.",
        )
        return
    connection.send_result(
        msg["id"],
        {
            "tapped": tap is not None,
            "type": "image/png",
            "data": base64.b64encode(bytes(image)).decode("ascii"),
        },
    )


@callback
def async_setup_overview(hass: HomeAssistant) -> None:
    """Register the overview's commands."""
    websocket_api.async_register_command(hass, ws_overview)
    websocket_api.async_register_command(hass, ws_overview_command)
    websocket_api.async_register_command(hass, ws_overview_screen)
