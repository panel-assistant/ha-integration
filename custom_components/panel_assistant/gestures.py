"""The gestures every panel follows: the one definition of triggers and actions.

A gesture binding maps one trigger to one action string. Panel Assistant keeps
one map for every panel in the shared settings (``settings.gestures``), and a
panel may hold its own override of some triggers in its registry key
``gesture_overrides``. A panel's effective action for a trigger is its own
override, else the fleet map, else the default. The bottom-edge swipe, the
seven-tap unlock and touch-to-wake are not triggers: they stay fixed on every
panel, so no binding can take a panel's way out away.

Everything else (the shared settings Store, the sidebar's card and the Home
Assistant actions Panel Assistant runs) reads these sets from here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Final

import voluptuous as vol
from homeassistant.core import valid_entity_id

# The closed set of triggers, in the order every list shows them.
TRIGGERS: Final = (
    "edge_top",
    "edge_left",
    "edge_right",
    "two_left",
    "two_right",
    "two_up",
    "two_down",
    "two_double_tap",
    "hold_top_left",
    "hold_top_right",
    "hold_bottom_left",
    "hold_bottom_right",
    "wave",
)
NONE: Final = "none"
# Caught and ignored ("Nothing"): the panel takes the gesture and does nothing, so
# the dashboard never sees it. NONE leaves the gesture to the dashboard.
IGNORE: Final = "ignore"
# Today's behaviour: pull from the top reloads; nothing else acts. Wake on wave
# was always opt-in, so a wave does nothing until it is set; a panel that had it
# on keeps Wake as its own choice.
DEFAULTS: Final[Mapping[str, str]] = {
    trigger: {"edge_top": "reload"}.get(trigger, NONE) for trigger in TRIGGERS
}

# The menu, group by group in the card's order. A group of fixed actions names
# them; a group of targets (None) is filled from Home Assistant when it is read.
MENU: Final[tuple[tuple[str, tuple[str, ...] | None], ...]] = (
    (
        "navigation",
        (
            "back",
            "next_view",
            "previous_view",
            "default_dashboard",
            "reload",
            "search",
        ),
    ),
    ("dashboards", None),
    (
        "screen",
        ("wake", "screen_off", "screensaver", "brightness_up", "brightness_down"),
    ),
    ("panel", ("navbar", "settings", "launcher", "lock", "guide")),
    ("cameras", None),
    ("assist", ("assist", "assist_stop")),
    ("scripts", None),
    ("automations", None),
    ("area", ("area:lights_off", "area:lights_on")),
    ("home_assistant", ("event",)),
    ("media", ("play_pause",)),
)
# Actions Panel Assistant runs in Home Assistant rather than the panel itself.
HA_FIXED: Final = frozenset({"area:lights_off", "area:lights_on", "event"})
FIXED: Final = frozenset(action for _group, actions in MENU for action in actions or ())
# The target groups: an action ``<prefix>:<target>``, its menu group and, for
# an entity target, the entity's domain. A dashboard is named by its url_path.
TARGETS: Final[Mapping[str, tuple[str, str | None]]] = {
    "dashboard": ("dashboards", None),
    "camera": ("cameras", "camera"),
    "script": ("scripts", "script"),
    "automation": ("automations", "automation"),
}
HA_TARGETS: Final = frozenset({"script", "automation"})
# A Lovelace url_path: Home Assistant's lowercase URL slug, or ``lovelace`` for
# the default dashboard. Bounded as an entity ID is (MAX_LENGTH_STATE_ENTITY_ID).
_URL_PATH: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,254}")


def valid_action(value: Any) -> bool:
    """Return whether a value is an action the contract defines."""
    if not isinstance(value, str):
        return False
    if value in (NONE, IGNORE) or value in FIXED:
        return True
    prefix, separator, target = value.partition(":")
    if not separator or prefix not in TARGETS:
        return False
    domain = TARGETS[prefix][1]
    if domain is None:
        return _URL_PATH.fullmatch(target) is not None
    return valid_entity_id(target) and target.partition(".")[0] == domain


def action(value: Any) -> str:
    """Validate one action, as a voluptuous validator."""
    if not valid_action(value):
        raise vol.Invalid("unknown gesture action")
    assert isinstance(value, str)
    return value


def runs_in_home_assistant(value: str) -> bool:
    """Return whether Panel Assistant, not the panel, runs this action."""
    return value in HA_FIXED or value.partition(":")[0] in HA_TARGETS


def normalized_bindings(value: Any) -> dict[str, str]:
    """Every trigger with a valid action, taking the default where none is valid.

    For a saved map: one bad entry, or a trigger a later version added, costs
    that trigger its saved choice, never the rest of the map.
    """
    saved = value if isinstance(value, Mapping) else {}
    return {
        trigger: saved[trigger] if valid_action(saved.get(trigger)) else default
        for trigger, default in DEFAULTS.items()
    }


def parse_overrides(value: Any) -> dict[str, str]:
    """A panel's own choices, from its ``gesture_overrides`` JSON object string.

    An unknown trigger or an action the contract does not define is dropped,
    as the panel itself ignores it.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else {}
        except ValueError:
            return {}
    if not isinstance(value, Mapping):
        return {}
    return {
        trigger: choice
        for trigger, choice in value.items()
        if trigger in DEFAULTS and valid_action(choice)
    }
