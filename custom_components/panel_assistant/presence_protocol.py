"""The wire vocabulary of presence sources and light history.

The hello's ``presence`` offer, the ``presence.update`` push, and the
``panel_assistant/presence`` and ``panel_assistant/ha_read`` commands (native
transport protocol section 28), and their twins for the room lights that count
as presence: the ``lights`` offer, ``lights.update`` and ``panel_assistant/lights``
(section 30; see ``presence_sources.py``). Pure: nothing
here reads Home Assistant. Kept apart from ``transport_protocol.py``, which
imports the offer for its hello schema.
"""

from __future__ import annotations

import re
from typing import Any, Final, TypeGuard

import voluptuous as vol

from .const import DOMAIN

COMMAND_PRESENCE: Final = f"{DOMAIN}/presence"
COMMAND_HA_READ: Final = f"{DOMAIN}/ha_read"
COMMAND_LIGHTS: Final = f"{DOMAIN}/lights"
# Tells the panel its changed presence result, as ``args: {"presence": ...}``.
MANAGE_PRESENCE_UPDATE: Final = "presence.update"
# Tells the panel its changed lights result, as ``args: {"lights": ...}``.
MANAGE_LIGHTS_UPDATE: Final = "lights.update"
# The panel's own cap on chosen sources (``MAX_PRESENCE_HA_SOURCES``).
MAX_PRESENCE_SOURCES: Final = 16
# The activity chart's longest window, 48 h, plus its 1 h warm-up.
# The panel keeps at most this many lights of one result (``MAX_LIGHTS``);
# an Area with more is cut to the first this many by name, then id.
MAX_AREA_LIGHTS: Final = 1024
MAX_PRESENCE_HISTORY_MS: Final = 49 * 3_600_000
MAX_PRESENCE_HISTORY_SOURCES: Final = 64
HA_READ_KINDS: Final = (
    "presence_sources",
    "lux_sources",
    "lux_history",
    "presence_history",
    "light_sources",
    "time",
)
_MAX_STRING_LENGTH: Final = 255
_PRESENCE_SOURCE = re.compile(r"^binary_sensor\.[a-z0-9_]+\Z")
_LIGHT_SOURCE = re.compile(r"^light\.[a-z0-9_]+\Z")
_DIGEST = re.compile(r"^[0-9a-f]{32}\Z")
_SESSION_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _plain(value: Any) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and len(value) <= _MAX_STRING_LENGTH
        and _CONTROL.search(value) is None
    )


def presence_offer(value: Any) -> dict[str, Any] | None:
    """The panel's Auto sleep inputs, or None for no offer.

    A field that is unreadable is left out rather than costing the hello:
    an unreadable Area name or digest is none, unreadable source ids are
    dropped, and sources past the panel's own cap are not read.
    """
    return _offer(value, _PRESENCE_SOURCE)


def lights_offer(value: Any) -> dict[str, Any] | None:
    """The panel's room-light inputs, read as leniently as ``presence_offer``."""
    return _offer(value, _LIGHT_SOURCE)


def _offer(value: Any, pattern: re.Pattern[str]) -> dict[str, Any] | None:
    if not (
        isinstance(value, dict)
        and type(value.get("version")) is int
        and value["version"] == 1
    ):
        return None
    raw_area = value.get("area")
    area = raw_area.strip() if _plain(raw_area) else ""
    raw = value.get("sources")
    sources: list[str] = []
    if isinstance(raw, list):
        for item in raw[: MAX_PRESENCE_SOURCES * 4]:
            if _plain(item) and pattern.fullmatch(item) and item not in sources:
                sources.append(item)
    held = value.get("held")
    if not (isinstance(held, str) and _DIGEST.fullmatch(held)):
        held = None
    return {
        "area": area or None,
        "sources": tuple(sorted(sources[:MAX_PRESENCE_SOURCES])),
        "held": held,
    }


def _token(value: Any) -> str:
    if not isinstance(value, str) or _SESSION_TOKEN.fullmatch(value) is None:
        raise vol.Invalid("invalid session")
    return value


def _string(value: Any) -> str:
    if not _plain(value):
        raise vol.Invalid("expected a bounded string")
    return str(value)


def _sources(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_PRESENCE_HISTORY_SOURCES:
        raise vol.Invalid("expected a bounded list")
    if not all(
        isinstance(item, str) and _PRESENCE_SOURCE.fullmatch(item) for item in value
    ):
        raise vol.Invalid("invalid entity id")
    return value


def _epoch_ms(minimum: int) -> Any:
    def validate(value: Any) -> int:
        if type(value) is not int or not minimum <= value <= 2**53 - 1:
            raise vol.Invalid("expected a bounded integer")
        return value

    return validate


PRESENCE_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_PRESENCE,
        vol.Required("session"): _token,
        # Null stops: the panel no longer uses Home Assistant presence.
        vol.Required("presence"): vol.Any(None, dict),
    },
    extra=vol.REMOVE_EXTRA,
)

LIGHTS_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_LIGHTS,
        vol.Required("session"): _token,
        # Null stops: no room light counts as presence on the panel any more.
        vol.Required("lights"): vol.Any(None, dict),
    },
    extra=vol.REMOVE_EXTRA,
)

HA_READ_SCHEMA: Final = vol.Schema(
    {
        vol.Required("type"): COMMAND_HA_READ,
        vol.Required("session"): _token,
        vol.Required("kind"): vol.In(HA_READ_KINDS),
        vol.Optional("entity_id"): _string,
        vol.Optional("entity_ids"): _sources,
        vol.Optional("start"): _epoch_ms(0),
        vol.Optional("end"): _epoch_ms(1),
    },
    extra=vol.REMOVE_EXTRA,
)
