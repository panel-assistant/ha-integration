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

This module declares the group (``RENDERER``); the mechanism every group
shares, the All panels card's WebSocket commands and seeding among it, lives
in ``central_settings``. Seeding (``seed_renderer``) picks, per key, the value
most of the panels that can follow these settings use now.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

import voluptuous as vol

from .central_settings import CentralGroup, CentralPanel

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
TOPIC: Final = "renderer"
# The panel's managed setting that drops one key from its own values.
OWN_CLEAR: Final = "renderer_own_clear"
# The hello field, and the panel's config.values block.
STATUS_KEY: Final = "renderer_central"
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


# What one connected panel that follows these settings reports.
RendererPanel = CentralPanel


def _view_extra(panels: list[CentralPanel]) -> dict[str, Any]:
    return {
        "ambient_off": [panel.panel for panel in panels if panel.ambient is False],
        "bars": sum(1 for panel in panels if FULLSCREEN not in panel.unavailable),
    }


RENDERER: Final = CentralGroup(
    name=TOPIC,
    keys=KEYS,
    defaults=DEFAULTS,
    check=valid_value,
    read=panel_value,
    reset_refused="renderer_reset_refused",
    view_extra=_view_extra,
)


def valid_renderer(value: Any) -> dict[str, Any]:
    """The wire shape: every key, each valid, nothing else; or ``vol.Invalid``."""
    return RENDERER.valid(value)


def seed_renderer(panels: Iterable[CentralPanel]) -> dict[str, Any] | None:
    """The first All panels values; None when there is no panel to take them from."""
    return RENDERER.seed(panels)
