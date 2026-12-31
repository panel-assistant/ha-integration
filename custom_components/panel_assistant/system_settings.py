"""The System settings every panel follows unless it chooses its own.

Four of a panel's System settings are kept once for every panel in the shared
settings (``settings.system``): the interface language, panel notifications,
the network warning on the dashboard and Keep ADB off. Per-panel settings
(CPU profile, Zigbee router, Launcher app, REST API, Network ADB) stay with each
panel; REST API is only ever the owner's. The Bluetooth proxy switch is a group
of its own (``bluetooth_settings``).

A panel that follows them says so with the hello field ``system_central`` and
reports, in its ``config.values`` answer, the block ``system_central``: the All
panels values it last applied, the keys it holds its own value for and the
keys it does not offer (Keep ADB off where it cannot control ADB).

The interface languages are the ones the panels report in their settings'
descriptions; Panel Assistant keeps no list of its own. Seeding takes, per key,
the value most panels use now, except Keep ADB off: All panels starts Off
unless every panel that offers it has it On, so an update never closes ADB on
a panel that had it open. The mechanism is ``central_settings``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

import voluptuous as vol

from .central_group import CentralGroup, CentralPanel
from .transport_sessions import PanelSession

TOPIC: Final = "system"
LANGUAGE: Final = "ui_language"
NOTIFICATIONS: Final = "notifications_enabled"
NETWORK_WARNING: Final = "dashboard_network_warning"
ADB_KEEP_OFF: Final = "adb_keep_off"
# The panel's own setting that opens ADB; turning it on keeps ADB off Off.
NETWORK_ADB: Final = "network_adb"
# The keys in the order the card lists them.
KEYS: Final = (LANGUAGE, NOTIFICATIONS, NETWORK_WARNING, ADB_KEEP_OFF)
DEFAULTS: Final[dict[str, Any]] = {
    LANGUAGE: "auto",
    NOTIFICATIONS: False,
    NETWORK_WARNING: True,
    ADB_KEEP_OFF: False,
}
# The shape of a language a panel may offer (a BCP 47 tag) or ``auto``; which
# languages there are is the panels' to say.
_LANGUAGE: Final = re.compile(r"^[A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,8}){0,3}\Z")
_BOOLS: Final = (NOTIFICATIONS, NETWORK_WARNING, ADB_KEEP_OFF)


def valid_value(key: str, value: Any) -> Any:
    """One key's value as sent to a panel, or ``vol.Invalid``."""
    if key == LANGUAGE:
        if isinstance(value, str) and _LANGUAGE.match(value):
            return value
        raise vol.Invalid("expected an interface language")
    if key in _BOOLS:
        if type(value) is bool:
            return value
        raise vol.Invalid("expected on or off")
    raise vol.Invalid("not a central system setting")


def panel_value(key: str, raw: Any) -> Any:
    """A value a panel reports (often its stored string), as sent; None if unusable."""
    if key == LANGUAGE:
        if isinstance(raw, str) and _LANGUAGE.match(raw.strip()):
            return raw.strip()
        return None
    if key in _BOOLS:
        if isinstance(raw, str):
            raw = {"true": True, "false": False}.get(raw.strip().lower())
        return raw if type(raw) is bool else None
    return None


def _keep_adb_off(votes: list[Any]) -> bool:
    """On only when every panel that offers it has it On."""
    return all(vote is True for vote in votes)


def _extra(
    settings: Mapping[str, Any], _status: Mapping[str, Any], _session: PanelSession
) -> dict[str, Any]:
    network_adb = panel_value(ADB_KEEP_OFF, settings.get(NETWORK_ADB))
    return {NETWORK_ADB: network_adb} if network_adb is not None else {}


def _view_extra(panels: list[CentralPanel]) -> dict[str, Any]:
    # The panels that answered and can control ADB: what Keep ADB off applies to.
    return {
        "adb_capable": sum(
            1 for panel in panels if ADB_KEEP_OFF not in panel.unavailable
        )
    }


def _differs_extra(panel: CentralPanel, key: str) -> dict[str, Any]:
    # A panel's own Off with Network ADB on: turning Network ADB on set it.
    if key == ADB_KEEP_OFF and panel.extra.get(NETWORK_ADB) is True:
        return {NETWORK_ADB: True}
    return {}


SYSTEM: Final = CentralGroup(
    name=TOPIC,
    keys=KEYS,
    defaults=DEFAULTS,
    check=valid_value,
    read=panel_value,
    reset_refused="system_reset_refused",
    seed_rules={ADB_KEEP_OFF: _keep_adb_off},
    reported_options=(LANGUAGE,),
    extra=_extra,
    view_extra=_view_extra,
    differs_extra=_differs_extra,
)
