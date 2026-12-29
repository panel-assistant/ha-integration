"""How a panel looks, sounds and locks, for every panel unless it chooses its own.

Dark mode, the touch sound, the start-up chime and the Android lock
(``settings.behaviour``), shown in the System card but a group of their own, so
an app that follows only the System settings keeps doing so. A panel that
follows them sends the hello field ``behaviour_central`` and reports as
unavailable what it cannot do: dark mode where Android decides it, the chime
without a way to write its volume, the lock without root. The mechanism is
``central_settings``.

All panels always starts at the defaults, whatever panels use now. Panels update
one at a time and one that never stored a setting follows at once, so a start
taken from the first panels could lock a later one that nobody locked. A panel
that chose another value keeps it as its own.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from .bluetooth_settings import panel_value, valid_value
from .central_group import CentralGroup, CentralPanel

DEFAULTS: Final[dict[str, Any]] = {
    "dark_mode": True,
    "touch_sound": True,
    "silence_boot_chime": True,
    "kiosk_lock": False,
}


def _view_extra(panels: list[CentralPanel]) -> dict[str, Any]:
    # Per setting, how many of the panels that answered can use it.
    return {
        "capable": {
            key: sum(key not in panel.unavailable for panel in panels)
            for key in DEFAULTS
        }
    }


def _start_at(default: Any) -> Callable[[list[Any]], Any]:
    return lambda _votes: default


BEHAVIOUR: Final = CentralGroup(
    name="behaviour",
    keys=tuple(DEFAULTS),
    defaults=DEFAULTS,
    check=valid_value,
    read=panel_value,
    reset_refused="behaviour_reset_refused",
    seed_rules={key: _start_at(default) for key, default in DEFAULTS.items()},
    view_extra=_view_extra,
)
