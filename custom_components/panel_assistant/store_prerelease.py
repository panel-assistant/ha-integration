"""Read Panel Assistant's pre-release switch from the store that owns it."""

from __future__ import annotations

from typing import TypedDict

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

# Marketplace and HACS both use the GitHub repository ID as the switch unique ID.
_REPOSITORY_ID = "1354504334"
_REPOSITORY_QUERY = "owner=panel-assistant&repository=ha-integration"
STORE_DOMAINS = ("marketplace", "hacs")


class StorePrerelease(TypedDict):
    """Current state and navigation for the store's switch."""

    store: str | None
    entity_id: str | None
    state: str
    url: str


@callback
def store_prerelease(hass: HomeAssistant) -> StorePrerelease:
    """Look up the exact switch even when it is renamed or disabled."""
    registry = er.async_get(hass)
    for store in STORE_DOMAINS:
        entity_id = registry.async_get_entity_id("switch", store, _REPOSITORY_ID)
        if entity_id is None or (entry := registry.async_get(entity_id)) is None:
            continue
        current = hass.states.get(entity_id) if entry.disabled_by is None else None
        state = current.state if current else None
        return {
            "store": store,
            "entity_id": entity_id,
            "state": state if state in (STATE_ON, STATE_OFF) else "unknown",
            "url": (
                f"/config/devices/device/{entry.device_id}"
                if entry.device_id and entry.disabled_by is None
                else f"/{store}/repository?{_REPOSITORY_QUERY}&category=integration"
            ),
        }

    for store in STORE_DOMAINS:
        if hass.config_entries.async_entries(store):
            return {
                "store": store,
                "entity_id": None,
                "state": "unknown",
                "url": f"/{store}/repository?{_REPOSITORY_QUERY}&category=integration",
            }
    return {
        "store": None,
        "entity_id": None,
        "state": "unknown",
        "url": (
            "https://my.home-assistant.io/redirect/hacs_repository/"
            f"?{_REPOSITORY_QUERY}&category=integration"
        ),
    }
