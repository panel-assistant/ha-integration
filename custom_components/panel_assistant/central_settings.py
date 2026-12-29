"""Groups of settings every panel follows unless it chooses its own value.

A group is a few of a panel's own settings that Panel Assistant keeps once for
every panel, in one section of the shared settings (``settings.<name>``). A
panel may hold its own value for any of them; it then keeps it until it is
reset to the All panels value. A panel's effective value is its own, else the
All panels value, else the default, as for gestures.

Each group is one declaration (``CentralGroup``): the Built-in renderer
settings (``renderer_settings``), the System settings (``system_settings``),
the Bluetooth proxy switch (``bluetooth_settings``), the Assist sounds
(``assist_settings``) and the behaviour settings (``behaviour_settings``).
Everything else is shared: the panel's hello field and status block named after
the group (``<name>_central``), the managed setting that drops a panel's own
value (``<name>_own_clear``), seeding from what most panels use now, the All
panels card's view and the WebSocket commands ``<name>``, ``<name>/set`` and
``<name>/reset``. Delivery, the revision and the resend of a refused revision
belong to ``shared_settings``, one for every group.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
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

from .assist_settings import ASSIST
from .behaviour_settings import BEHAVIOUR
from .bluetooth_settings import BLUETOOTH
from .central_group import CentralGroup, CentralPanel, _by_name
from .const import DOMAIN
from .panel_names import panel_display_name
from .renderer_settings import RENDERER
from .runtime import async_get_shared_settings
from .system_settings import SYSTEM
from .transport_protocol import MANAGE_SETTINGS, MANAGE_TIMEOUT, OUTCOME_APPLIED
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    async_manage_outcome,
    async_sidebar_changed,
    session_manages,
)

_LOGGER = logging.getLogger(__name__)

# The management reads a panel answers: its values with each group's status
# block, and its settings' descriptions (options among them).
_CONFIG_VALUES: Final = "config.values"
_CONFIG_SCHEMA: Final = "config.schema"
# Per panel entry, the session whose settings' options were read and what they were.
_DATA_OPTIONS: Final = "central_settings_options"


async def _async_options(
    hass: HomeAssistant, group: CentralGroup, session: PanelSession
) -> dict[str, tuple[str, ...]]:
    """The choices the panel reports for the group's keys; read once per session."""
    if not group.reported_options:
        return {}
    cache: dict[str, tuple[PanelSession, dict[str, tuple[str, ...]]]] = (
        hass.data.setdefault(DOMAIN, {}).setdefault(_DATA_OPTIONS, {})
    )
    if (held := cache.get(session.entry_id)) is not None and held[0] is session:
        return {k: v for k, v in held[1].items() if k in group.reported_options}
    try:
        outcome = await async_manage_outcome(
            hass, session, _CONFIG_SCHEMA, MANAGE_TIMEOUT
        )
    except HomeAssistantError:
        return {}
    schema = outcome.result
    if outcome.outcome != OUTCOME_APPLIED or not isinstance(schema, list):
        return {}
    found: dict[str, tuple[str, ...]] = {}
    for setting in schema:
        if not isinstance(setting, dict):
            continue
        options = setting.get("options")
        if isinstance(setting.get("key"), str) and isinstance(options, list):
            found[setting["key"]] = tuple(o for o in options if isinstance(o, str))
    # Only the keys some group reads are kept.
    kept = {key: found[key] for key in _reported_keys() if key in found}
    cache[session.entry_id] = (session, kept)
    return {k: v for k, v in kept.items() if k in group.reported_options}


def _reported_keys() -> set[str]:
    return {key for group in groups() for key in group.reported_options}


async def async_panel_status(
    hass: HomeAssistant,
    group: CentralGroup,
    entry_id: str,
    panel: str,
    session: PanelSession,
) -> CentralPanel | None:
    """The panel's values and its status block for the group; None when unread."""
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
    status = result.get(group.status_key)
    status = status if isinstance(status, dict) else {}

    def keys(value: Any) -> frozenset[str]:
        return frozenset(
            key
            for key in (value if isinstance(value, list) else ())
            if key in group.keys
        )

    ambient = status.get("ambient")
    try:
        fleet: dict[str, Any] | None = group.valid(status.get("fleet"))
    except vol.Invalid:
        fleet = None
    return CentralPanel(
        entry_id,
        panel,
        {key: group.read(key, settings.get(key)) for key in group.keys},
        keys(status.get("own")),
        keys(status.get("unavailable")),
        ambient if type(ambient) is bool else None,
        fleet,
        await _async_options(hass, group, session),
        dict(group.extra(settings, status, session)) if group.extra is not None else {},
    )


def _following(
    hass: HomeAssistant, group: CentralGroup
) -> list[tuple[str, str, PanelSession]]:
    sessions = async_get_sessions(hass)
    return [
        (entry.entry_id, panel_display_name(hass, entry), session)
        for entry in hass.config_entries.async_entries(DOMAIN)
        if group.follows(session := sessions.get(entry.entry_id))
        and session is not None
    ]


async def async_read_panels(
    hass: HomeAssistant, group: CentralGroup
) -> list[CentralPanel]:
    """Every connected panel that follows the group, as it reports itself."""
    return (await async_read(hass, group))[0]


async def async_read(
    hass: HomeAssistant, group: CentralGroup
) -> tuple[list[CentralPanel], list[str]]:
    """The panels that follow the group: those read, and the names of the rest."""
    found = _following(hass, group)
    read = await asyncio.gather(
        *(
            async_panel_status(hass, group, entry_id, name, session)
            for entry_id, name, session in found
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


async def async_choices(
    hass: HomeAssistant, group: CentralGroup, key: str
) -> list[str]:
    """The values every following panel that reports its choices accepts for ``key``."""
    found = _following(hass, group)
    options = await asyncio.gather(
        *(_async_options(hass, group, session) for _, _, session in found)
    )
    return group.choices(
        (
            CentralPanel(entry_id, name, {}, frozenset(), frozenset(), options=held)
            for (entry_id, name, _), held in zip(found, options, strict=True)
        ),
        key,
    )


def _older(hass: HomeAssistant, group: CentralGroup) -> list[str]:
    """Panels connected for management that cannot follow the group."""
    sessions = async_get_sessions(hass)
    return sorted(
        (
            panel_display_name(hass, entry)
            for entry in hass.config_entries.async_entries(DOMAIN)
            if session_manages(session := sessions.get(entry.entry_id))
            and session is not None
            and getattr(session, group.status_key) is not True
        ),
        key=str.casefold,
    )


async def async_view(hass: HomeAssistant, group: CentralGroup) -> dict[str, Any]:
    """What the group's All panels card shows; reading it seeds unseeded settings."""
    shared = async_get_shared_settings(hass)
    if shared.central(group.name) is None:
        await shared.async_seed(group.name)
    values = shared.central(group.name)
    current = values if values is not None else dict(group.defaults)
    read, unread = await async_read(hass, group)
    panels = sorted(read, key=_by_name)
    # A panel uses these settings only once it reports it has applied these very
    # values; until then (an older revision, a refused apply, or no answer) it
    # has not applied them yet.
    pending = [
        panel.panel for panel in panels if values is None or panel.fleet != values
    ]
    # A panel that offers none of them, or differs in every one, uses none.
    following = [
        panel
        for panel in panels
        if values is not None
        and panel.fleet == values
        and any(
            key not in panel.unavailable
            and (key not in panel.own or panel.values[key] == current[key])
            for key in group.keys
        )
    ]
    differs: dict[str, list[dict[str, Any]]] = {}
    for panel in panels:
        for key in group.keys:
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
                        **(
                            group.differs_extra(panel, key)
                            if group.differs_extra is not None
                            else {}
                        ),
                    }
                )
    view: dict[str, Any] = {
        "seeded": values is not None,
        "keys": list(group.keys),
        "values": current,
        "defaults": dict(group.defaults),
        "differs": differs,
        "following": len(following),
        "pending": sorted(pending + unread, key=str.casefold),
        # The panels that answered: what the card's counts are among.
        "read": len(panels),
        "older": _older(hass, group),
        "panels": len(hass.config_entries.async_entries(DOMAIN)),
    }
    if group.reported_options:
        view["options"] = {}
        for key in group.reported_options:
            choices = group.choices(panels, key)
            # The value in use is shown even when no panel offers it now.
            if current[key] not in choices:
                choices.append(current[key])
            view["options"][key] = choices
    if group.view_extra is not None:
        view.update(group.view_extra(panels))
    return view


def commands(group: CentralGroup) -> tuple[Callable[..., Any], ...]:
    """The group's WebSocket commands: read, set one value and reset one panel's."""

    @require_admin
    @websocket_command({vol.Required("type"): f"{DOMAIN}/{group.name}"})
    @async_response
    async def ws_view(
        hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
    ) -> None:
        """Show the group's All panels settings and the panels that differ."""
        connection.send_result(msg["id"], await async_view(hass, group))

    @require_admin
    @websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/{group.name}/set",
            vol.Required("key"): vol.In(group.keys),
            vol.Required("value"): object,
        }
    )
    @async_response
    async def ws_set(
        hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
    ) -> None:
        """Set one value for every panel; panels take it in their sessions."""
        key = msg["key"]
        try:
            value = group.valid_value(key, msg["value"])
        except vol.Invalid as err:
            connection.send_error(msg["id"], "invalid_format", str(err))
            return
        shared = async_get_shared_settings(hass)
        current = shared.central(group.name)
        if (
            key in group.reported_options
            and (current is None or value != current[key])
            and value not in await async_choices(hass, group, key)
        ):
            connection.send_error(
                msg["id"], "invalid_format", "Not every panel offers that value."
            )
            return
        await shared.async_set(group.name, key, value)
        connection.send_result(msg["id"], await async_view(hass, group))

    @require_admin
    @websocket_command(
        {
            vol.Required("type"): f"{DOMAIN}/{group.name}/reset",
            vol.Required("entry_id"): str,
            vol.Required("key"): vol.In(group.keys),
        }
    )
    @async_response
    async def ws_reset(
        hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
    ) -> None:
        """Drop one panel's own value for a key, so it follows All panels again."""
        session = async_get_sessions(hass).get(msg["entry_id"])
        if not group.follows(session):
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
                msg["id"], group.reset_refused, "The panel kept its own value."
            )
            return
        try:
            await async_manage(
                hass, session, MANAGE_SETTINGS, settings={group.own_clear: msg["key"]}
            )
        except HomeAssistantError:
            connection.send_error(
                msg["id"], group.reset_refused, "The panel kept its own value."
            )
            return
        async_sidebar_changed(hass, group.name)
        connection.send_result(msg["id"], await async_view(hass, group))

    return ws_view, ws_set, ws_reset


def groups() -> tuple[CentralGroup, ...]:
    """Every group, in the order panels are sent them."""
    return (RENDERER, SYSTEM, BLUETOOTH, ASSIST, BEHAVIOUR)


def group(name: str) -> CentralGroup:
    """The group with this name."""
    return next(each for each in groups() if each.name == name)


@callback
def async_setup_central(hass: HomeAssistant) -> None:
    """Register every group's sidebar commands."""
    for each in groups():
        for command in commands(each):
            websocket_api.async_register_command(hass, command)
