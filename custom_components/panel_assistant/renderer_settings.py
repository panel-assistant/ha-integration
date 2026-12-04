"""The built-in renderer settings every panel follows unless it chooses its own.

Four of a panel's Built-in renderer settings are kept once for every panel in
the shared settings (``settings.renderer``): the dashboard theme, the idle
return to home, hiding Android's system bars and hiding Home Assistant's own
navigation. A panel may hold its own value for any of them; it then keeps it
until it is reset to the All panels value. A panel's effective value is its
own, else the All panels value, else the default, as for gestures.

A panel that follows them says so with the hello field ``renderer_central``
and reports, in its ``config.values`` answer, the block ``renderer_central``:
the All panels values it last applied, the keys it holds its own value for, the
keys it does not offer and whether Ambient can work on it.

The All panels Settings card reads, sets and resets them through the WebSocket
commands here. Seeding (``seed_renderer``) picks, per key, the value most of
the panels that can follow these settings use now.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .transport_protocol import MANAGE_SETTINGS, MANAGE_TIMEOUT, OUTCOME_APPLIED
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    async_manage_outcome,
    session_manages,
)

_LOGGER = logging.getLogger(__name__)

THEME: Final = "dashboard_theme"
IDLE_RETURN: Final = "dashboard_idle_return_min"
FULLSCREEN: Final = "dashboard_fullscreen"
NATIVE_KIOSK: Final = "dashboard_native_kiosk"
# The keys in the order the card lists them.
KEYS: Final = (THEME, IDLE_RETURN, FULLSCREEN, NATIVE_KIOSK)
THEMES: Final = ("Follow Home Assistant", "Dark", "Light", "Ambient")
DEFAULTS: Final[dict[str, Any]] = {
    THEME: "Follow Home Assistant",
    IDLE_RETURN: 0,
    FULLSCREEN: True,
    NATIVE_KIOSK: False,
}
MAX_IDLE_RETURN: Final = 1440
# The panel's managed setting that drops one key from its own values.
OWN_CLEAR: Final = "renderer_own_clear"
# The panel's config.values block, and the management read that returns it.
STATUS_KEY: Final = "renderer_central"
_CONFIG_VALUES: Final = "config.values"
TOPIC: Final = "renderer"
# Fallbacks for the spellings a panel's own value may use.
_THEME_ALIASES: Final = {
    "follow": "Follow Home Assistant",
    "follow_home_assistant": "Follow Home Assistant",
    "follow-home-assistant": "Follow Home Assistant",
    "auto": "Follow Home Assistant",
}


def valid_value(key: str, value: Any) -> Any:
    """One key's value as sent to a panel, or ``vol.Invalid``."""
    if key == THEME:
        if value in THEMES:
            return value
        raise vol.Invalid("expected a dashboard theme")
    if key == IDLE_RETURN:
        if type(value) is int and 0 <= value <= MAX_IDLE_RETURN:
            return value
        raise vol.Invalid("expected whole minutes from 0 to 1440")
    if key in (FULLSCREEN, NATIVE_KIOSK):
        if type(value) is bool:
            return value
        raise vol.Invalid("expected on or off")
    raise vol.Invalid("not a central renderer setting")


def valid_renderer(value: Any) -> dict[str, Any]:
    """The wire shape: every key, each valid, nothing else; or ``vol.Invalid``."""
    if not isinstance(value, dict) or set(value) != set(KEYS):
        raise vol.Invalid("expected the four renderer settings")
    return {key: valid_value(key, value[key]) for key in KEYS}


def panel_value(key: str, raw: Any) -> Any:
    """A value a panel reports (often its stored string), as sent; None if unusable."""
    if key == THEME:
        if isinstance(raw, str):
            text = raw.strip()
            for theme in THEMES:
                if text.casefold() == theme.casefold():
                    return theme
            return _THEME_ALIASES.get(text.casefold())
        return None
    if key == IDLE_RETURN:
        if isinstance(raw, str):
            raw = raw.strip()
            if not raw.isdigit():
                return None
            raw = int(raw)
        if type(raw) is int and 0 <= raw <= MAX_IDLE_RETURN:
            return raw
        return None
    if key in (FULLSCREEN, NATIVE_KIOSK):
        if isinstance(raw, str):
            raw = {"true": True, "false": False}.get(raw.strip().lower())
        return raw if type(raw) is bool else None
    return None


@dataclass(frozen=True, slots=True)
class RendererPanel:
    """What one connected panel that follows these settings reports."""

    entry_id: str
    panel: str
    values: dict[str, Any]
    own: frozenset[str]
    unavailable: frozenset[str]
    # None when the panel did not say.
    ambient: bool | None
    # The All panels values the panel has applied; None when none, or unusable.
    fleet: dict[str, Any] | None = None


def seed_renderer(panels: Iterable[RendererPanel]) -> dict[str, Any] | None:
    """The first All panels values; None when there is no panel to take them from.

    The one place the seeding policy lives: per key, the value most of the
    panels use now. A tie goes to the default when it is among the tied values,
    else to the value of the first of the tied panels by name. A panel that
    does not offer a key, or reports no usable value, has no say on it.
    """
    panels = sorted(panels, key=lambda each: (each.panel.casefold(), each.entry_id))
    if not panels:
        return None
    seeded: dict[str, Any] = {}
    for key in KEYS:
        votes = [
            panel.values[key]
            for panel in panels
            if key not in panel.unavailable and panel.values.get(key) is not None
        ]
        if not votes:
            seeded[key] = DEFAULTS[key]
            continue
        counts = Counter(votes)
        most = max(counts.values())
        tied = [value for value in votes if counts[value] == most]
        seeded[key] = DEFAULTS[key] if DEFAULTS[key] in tied else tied[0]
    return valid_renderer(seeded)


def follows_renderer(session: PanelSession | None) -> bool:
    """Whether the panel takes central renderer settings in its session."""
    return (
        session is not None
        and session.renderer_central
        and session.shared_settings_offer is not None
        and session_manages(session)
    )


async def async_panel_status(
    hass: HomeAssistant, entry_id: str, panel: str, session: PanelSession
) -> RendererPanel | None:
    """The panel's values and its ``renderer_central`` block; None when unread."""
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
    settings = settings if isinstance(settings, dict) else {}
    status = result.get(STATUS_KEY)
    status = status if isinstance(status, dict) else {}

    def keys(value: Any) -> frozenset[str]:
        return frozenset(
            key for key in (value if isinstance(value, list) else ()) if key in KEYS
        )

    ambient = status.get("ambient")
    try:
        fleet: dict[str, Any] | None = valid_renderer(status.get("fleet"))
    except vol.Invalid:
        fleet = None
    return RendererPanel(
        entry_id,
        panel,
        {key: panel_value(key, settings.get(key)) for key in KEYS},
        keys(status.get("own")),
        keys(status.get("unavailable")),
        ambient if type(ambient) is bool else None,
        fleet,
    )


async def async_read_panels(hass: HomeAssistant) -> list[RendererPanel]:
    """Every connected panel that follows these settings, as it reports itself."""
    return (await _async_read(hass))[0]


async def _async_read(hass: HomeAssistant) -> tuple[list[RendererPanel], list[str]]:
    """The panels that follow these settings: those read, and the names of the rest."""
    from .device import panel_display_name

    sessions = async_get_sessions(hass)
    found = [
        (entry.entry_id, panel_display_name(hass, entry), session)
        for entry in hass.config_entries.async_entries(DOMAIN)
        if follows_renderer(session := sessions.get(entry.entry_id))
    ]
    read = await asyncio.gather(
        *(
            async_panel_status(hass, entry_id, name, session)
            for entry_id, name, session in found
            if session is not None
        )
    )
    return (
        [panel for panel in read if panel is not None],
        [
            name
            for (_, name, _), panel in zip(found, read, strict=True)
            if panel is None
        ],
    )


def _older(hass: HomeAssistant) -> list[str]:
    """Panels connected for management that cannot follow these settings."""
    from .device import panel_display_name

    sessions = async_get_sessions(hass)
    return sorted(
        (
            panel_display_name(hass, entry)
            for entry in hass.config_entries.async_entries(DOMAIN)
            if session_manages(session := sessions.get(entry.entry_id))
            and session is not None
            and not session.renderer_central
        ),
        key=str.casefold,
    )


async def async_view(hass: HomeAssistant) -> dict[str, Any]:
    """What the All panels card shows; reading it seeds unseeded settings."""
    from .shared_settings import async_get_shared_settings

    shared = async_get_shared_settings(hass)
    if shared.renderer is None:
        await shared.async_seed_renderer()
    values = shared.renderer
    current = values if values is not None else dict(DEFAULTS)
    read, unread = await _async_read(hass)
    panels = sorted(read, key=lambda each: (each.panel.casefold(), each.entry_id))
    # A panel uses these settings only once it reports it has applied these very
    # values; until then (an older revision, a refused apply, or no answer) it
    # has not applied them yet.
    pending = [
        panel.panel for panel in panels if values is None or panel.fleet != values
    ]
    differs: dict[str, list[dict[str, Any]]] = {}
    for panel in panels:
        for key in KEYS:
            if (
                key in panel.own
                and key not in panel.unavailable
                and panel.values[key] is not None
                and panel.values[key] != current[key]
            ):
                differs.setdefault(key, []).append(
                    {
                        "entry_id": panel.entry_id,
                        "panel": panel.panel,
                        "value": panel.values[key],
                    }
                )
    return {
        "seeded": values is not None,
        "keys": list(KEYS),
        "values": current,
        "defaults": dict(DEFAULTS),
        "differs": differs,
        "following": len(panels) - len(pending),
        "pending": sorted(pending + unread, key=str.casefold),
        # The panels that answered: what "bars" is counted among.
        "read": len(panels),
        "ambient_off": [panel.panel for panel in panels if panel.ambient is False],
        "bars": sum(1 for panel in panels if FULLSCREEN not in panel.unavailable),
        "older": _older(hass),
        "panels": len(hass.config_entries.async_entries(DOMAIN)),
    }


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/renderer"})
@async_response
async def ws_renderer(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Show the All panels renderer settings and the panels that differ."""
    connection.send_result(msg["id"], await async_view(hass))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/renderer/set",
        vol.Required("key"): vol.In(KEYS),
        vol.Required("value"): object,
    }
)
@async_response
async def ws_renderer_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Set one value for every panel; panels take it in their sessions."""
    from .shared_settings import async_get_shared_settings

    try:
        value = valid_value(msg["key"], msg["value"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    await async_get_shared_settings(hass).async_set_renderer(msg["key"], value)
    connection.send_result(msg["id"], await async_view(hass))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/renderer/reset",
        vol.Required("entry_id"): str,
        vol.Required("key"): vol.In(KEYS),
    }
)
@async_response
async def ws_renderer_reset(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Drop one panel's own value for a key, so it follows All panels again."""
    from .shared_settings import async_get_shared_settings
    from .transport_sessions import async_sidebar_changed

    session = async_get_sessions(hass).get(msg["entry_id"])
    if not follows_renderer(session):
        connection.send_error(
            msg["id"], "panel_unavailable", "The panel is not connected."
        )
        return
    assert session is not None
    # The panel goes back to the values it holds, so it must hold the current
    # ones first: a panel that refused the last delivery is sent it again, and
    # keeps its own value if it still cannot take it.
    if not await async_get_shared_settings(hass).async_bring_current(session):
        connection.send_error(
            msg["id"], "renderer_reset_refused", "The panel kept its own value."
        )
        return
    try:
        await async_manage(
            hass, session, MANAGE_SETTINGS, settings={OWN_CLEAR: msg["key"]}
        )
    except HomeAssistantError:
        connection.send_error(
            msg["id"], "renderer_reset_refused", "The panel kept its own value."
        )
        return
    async_sidebar_changed(hass, TOPIC)
    connection.send_result(msg["id"], await async_view(hass))


@callback
def async_setup_renderer(hass: HomeAssistant) -> None:
    """Register the sidebar's renderer commands."""
    websocket_api.async_register_command(hass, ws_renderer)
    websocket_api.async_register_command(hass, ws_renderer_set)
    websocket_api.async_register_command(hass, ws_renderer_reset)
