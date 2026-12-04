"""Groups of settings every panel follows unless it chooses its own value.

A group is a few of a panel's own settings that Panel Assistant keeps once for
every panel, in one section of the shared settings (``settings.<name>``). A
panel may hold its own value for any of them; it then keeps it until it is
reset to the All panels value. A panel's effective value is its own, else the
All panels value, else the default, as for gestures.

Each group is one declaration (``CentralGroup``): the Built-in renderer
settings (``renderer_settings``) and the System settings (``system_settings``).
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
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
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

# The management reads a panel answers: its values with each group's status
# block, and its settings' descriptions (options among them).
_CONFIG_VALUES: Final = "config.values"
_CONFIG_SCHEMA: Final = "config.schema"
# Per panel entry, the session whose settings' options were read and what they were.
_DATA_OPTIONS: Final = "central_settings_options"


@dataclass(frozen=True, slots=True)
class CentralPanel:
    """What one connected panel that follows a group reports."""

    entry_id: str
    panel: str
    values: dict[str, Any]
    own: frozenset[str]
    unavailable: frozenset[str]
    # Whether Ambient can work on the panel (renderer group); None when not said.
    ambient: bool | None = None
    # The All panels values the panel has applied; None when none, or unusable.
    fleet: dict[str, Any] | None = None
    # Per key whose choices the panel reports, the values it accepts; a key
    # is missing when the panel did not say.
    options: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # What the group reads besides (``CentralGroup.extra``).
    extra: Mapping[str, Any] = field(default_factory=dict)


def _tied_first(votes: list[Any], default: Any) -> Any:
    """Most used; a tie goes to the default when tied, else the first vote."""
    counts = Counter(votes)
    most = max(counts.values())
    tied = [value for value in votes if counts[value] == most]
    return default if default in tied else tied[0]


@dataclass(frozen=True, slots=True)
class CentralGroup:
    """One group of central settings: its keys and what differs between groups."""

    # The section of ``shared_settings.apply``, the sidebar topic and the
    # WebSocket commands' name.
    name: str
    keys: tuple[str, ...]
    defaults: Mapping[str, Any]
    # One key's value as sent to a panel, or ``vol.Invalid``. Shape only: a
    # saved or reported value is checked without any panel to ask.
    check: Callable[[str, Any], Any]
    # A value a panel reports (often its stored string), as sent; None if unusable.
    read: Callable[[str, Any], Any]
    # What a Reset error is called when the panel keeps its own value.
    reset_refused: str
    # Keys whose All panels value is not the most used one: per key, the
    # value from the votes of the panels that offer it (never empty).
    seed_rules: Mapping[str, Callable[[list[Any]], Any]] = field(default_factory=dict)
    # Keys whose choices each panel reports in its settings' descriptions:
    # only a value every reporting panel accepts may be sent.
    reported_options: tuple[str, ...] = ()
    # What the group reads besides, from a panel's ``settings`` and status block.
    extra: (
        Callable[[Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]] | None
    ) = None
    # What the group's card shows besides, from the panels that answered.
    view_extra: Callable[[list[CentralPanel]], dict[str, Any]] | None = None
    # A Differs line's extra fields for one panel and key.
    differs_extra: Callable[[CentralPanel, str], dict[str, Any]] | None = None

    @property
    def status_key(self) -> str:
        """The hello field, the session's flag and the panel's status block."""
        return f"{self.name}_central"

    @property
    def own_clear(self) -> str:
        """The panel's managed setting that drops one key from its own values."""
        return f"{self.name}_own_clear"

    def valid_value(self, key: str, value: Any) -> Any:
        """One key's value as sent to a panel, or ``vol.Invalid``."""
        if key not in self.keys:
            raise vol.Invalid(f"not a central {self.name} setting")
        return self.check(key, value)

    def valid(self, value: Any) -> dict[str, Any]:
        """The wire shape: every key, each valid, nothing else; or ``vol.Invalid``."""
        if not isinstance(value, dict) or set(value) != set(self.keys):
            raise vol.Invalid(f"expected the {len(self.keys)} {self.name} settings")
        return {key: self.valid_value(key, value[key]) for key in self.keys}

    def choices(self, panels: Iterable[CentralPanel], key: str) -> list[str]:
        """The values every panel that reported its choices for ``key`` accepts.

        In the first reporting panel's order. With no report, only the default:
        Panel Assistant keeps no list of its own.
        """
        reported = [
            panel.options[key]
            for panel in sorted(panels, key=_by_name)
            if key in panel.options
        ]
        if not reported:
            return [self.defaults[key]]
        common = set(reported[0]).intersection(*reported[1:])
        return [value for value in reported[0] if value in common]

    def seed(self, panels: Iterable[CentralPanel]) -> dict[str, Any] | None:
        """The first All panels values; None when there is no panel to take them from.

        The one place the seeding policy lives: per key, the value most of the
        panels use now. A tie goes to the default when it is among the tied
        values, else to the value of the first of the tied panels by name. A
        panel that does not offer a key, or reports no usable value, has no say
        on it. A key with its own rule takes it; a value some panel would refuse
        is never sent, so it falls back to the default.
        """
        panels = sorted(panels, key=_by_name)
        if not panels:
            return None
        seeded: dict[str, Any] = {}
        for key in self.keys:
            votes = [
                panel.values[key]
                for panel in panels
                if key not in panel.unavailable and panel.values.get(key) is not None
            ]
            if not votes:
                seeded[key] = self.defaults[key]
            elif (rule := self.seed_rules.get(key)) is not None:
                seeded[key] = rule(votes)
            else:
                seeded[key] = _tied_first(votes, self.defaults[key])
            if key in self.reported_options and seeded[key] not in self.choices(
                panels, key
            ):
                seeded[key] = self.defaults[key]
        return self.valid(seeded)

    def follows(self, session: PanelSession | None) -> bool:
        """Whether the panel takes this group's settings in its session."""
        return (
            session is not None
            and getattr(session, self.status_key) is True
            and session.shared_settings_offer is not None
            and session_manages(session)
        )


def _by_name(panel: CentralPanel) -> tuple[str, str]:
    return (panel.panel.casefold(), panel.entry_id)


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
        dict(group.extra(settings, status)) if group.extra is not None else {},
    )


def _following(
    hass: HomeAssistant, group: CentralGroup
) -> list[tuple[str, str, PanelSession]]:
    from .device import panel_display_name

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
    from .device import panel_display_name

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
    from .shared_settings import async_get_shared_settings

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
        "following": len(panels) - len(pending),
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
        from .shared_settings import async_get_shared_settings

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
        from .shared_settings import async_get_shared_settings
        from .transport_sessions import async_sidebar_changed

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
    from .renderer_settings import RENDERER
    from .system_settings import SYSTEM

    return (RENDERER, SYSTEM)


def group(name: str) -> CentralGroup:
    """The group with this name."""
    return next(each for each in groups() if each.name == name)


@callback
def async_setup_central(hass: HomeAssistant) -> None:
    """Register every group's sidebar commands."""
    for each in groups():
        for command in commands(each):
            websocket_api.async_register_command(hass, command)
