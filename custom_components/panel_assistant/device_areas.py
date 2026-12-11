"""The area a device or entity sits in, as Home Assistant resolves it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

# Core 2026.11 added child devices, whose area comes from their parent when
# they have none of their own; Core 2026.8 has neither.
_EFFECTIVE_AREA_ID: Callable[[HomeAssistant, Any], str | None] | None = getattr(
    dr, "async_get_effective_area_id", None
)


def device_area_id(hass: HomeAssistant, device: Any) -> str | None:
    """Return the area a device sits in, a child device's parent area included."""
    if _EFFECTIVE_AREA_ID is not None:
        return _EFFECTIVE_AREA_ID(hass, device)
    area_id: str | None = device.area_id
    return area_id


def entity_area_id(hass: HomeAssistant, entry: er.RegistryEntry | None) -> str | None:
    """Return an entity's area, else its device's area as Core resolves it."""
    if entry is None:
        return None
    if entry.area_id or not entry.device_id:
        return entry.area_id
    device = dr.async_get(hass).async_get(entry.device_id)
    return device_area_id(hass, device) if device is not None else None
