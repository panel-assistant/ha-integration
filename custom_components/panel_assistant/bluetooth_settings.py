"""The household Bluetooth proxy switch: every panel follows it unless it chose.

One switch is kept once for every panel in the shared settings
(``settings.bluetooth``): whether panels pass the Bluetooth advertisements they
hear to Home Assistant. It is a group of its own rather than a System setting,
because released apps refuse a System section that names a key they do not know.

A panel that follows it says so with the hello field ``bluetooth_central`` and
reports the ``bluetooth_central`` block, in which a panel without a Bluetooth
radio lists the switch as unavailable. The owner opts in: All panels always
starts Off, whatever panels use now, and a panel already On keeps it as its own.
On a panel added later the switch was never chosen, so it follows.

Android's permissions stay with the owner, so a panel can be On and not
listening. The card names those panels from the status each one reports with its
own switch. The mechanism is ``central_settings``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

import voluptuous as vol

from .bluetooth_proxy import CHANNEL
from .central_group import CentralGroup, CentralPanel
from .transport_sessions import PanelSession

TOPIC: Final = "bluetooth"
PROXY: Final = "bluetooth_proxy"
# The reported statuses that need the owner; ``off`` and ``scanning`` do not.
WAITING: Final = (
    "permission_needed",
    "location_off",
    "bluetooth_off",
    "not_granted",
    "failed",
)


def valid_value(_key: str, value: Any) -> bool:
    """The switch as sent to a panel, or ``vol.Invalid``."""
    if type(value) is bool:
        return value
    raise vol.Invalid("expected on or off")


def panel_value(_key: str, raw: Any) -> bool | None:
    """The switch as a panel reports it (often as a string); None if unusable."""
    if isinstance(raw, str):
        return {"true": True, "false": False}.get(raw.strip().lower())
    return raw if type(raw) is bool else None


def _extra(
    _settings: Mapping[str, Any], _status: Mapping[str, Any], session: PanelSession
) -> dict[str, Any]:
    observation = session.observations.get(CHANNEL)
    status = None if observation is None else observation.attributes.get("status")
    return {"status": status} if status in WAITING else {}


def _view_extra(panels: list[CentralPanel]) -> dict[str, Any]:
    capable = [panel for panel in panels if PROXY not in panel.unavailable]
    return {
        "capable": len(capable),
        "waiting": [
            {"panel": panel.panel, "status": panel.extra["status"]}
            for panel in capable
            if panel.values[PROXY] is True and "status" in panel.extra
        ],
    }


BLUETOOTH: Final = CentralGroup(
    name=TOPIC,
    keys=(PROXY,),
    defaults={PROXY: False},
    check=valid_value,
    read=panel_value,
    reset_refused="bluetooth_reset_refused",
    seed_rules={PROXY: lambda _votes: False},
    extra=_extra,
    view_extra=_view_extra,
)
