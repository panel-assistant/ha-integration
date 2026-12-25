"""What the add window asks about: silent and deleted panels a new one may replace."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .address import async_probe_addresses
from .client import PanelHealth, normalize_address
from .const import DOMAIN
from .discovery_cards import announced_addresses
from .identity_records import CONF_LEGACY_DID, CONF_MOVE, is_installation
from .refused_hellos import async_last_refused_call
from .removed_panels import PanelPlace, async_load_removed_panels, panel_place

# A panel that Home Assistant told it was removed asks again every 15 minutes, so
# the owner is told to wait for 20.
_LAST_CALL: Final = timedelta(minutes=16)


async def async_replaceable(hass: HomeAssistant, joining: str) -> dict[str, PanelPlace]:
    """The places the panel `joining` could take: silent panels, then deleted ones."""
    places = {
        entry.entry_id: panel_place(hass, entry)
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and entry.unique_id not in (None, joining)
        and is_installation(entry)
        and CONF_MOVE not in entry.data
        and not entry.runtime_data.coordinator.available
    }
    removed = (await async_load_removed_panels(hass)).places(joining)
    return places | {place.entry_id: place for place in removed}


def place_name(place: PanelPlace) -> str:
    """Name a panel, and its room, as its owner did."""
    name = f"{place.name} ({place.area})" if place.area else place.name
    return " ".join(name.split())


async def async_common_texts(hass: HomeAssistant) -> dict[str, str]:
    """The window's words that are not a form's own, in the owner's language."""
    prefix = f"component.{DOMAIN}.common."
    texts = await async_get_translations(hass, hass.config.language, "common", [DOMAIN])
    return {key.removeprefix(prefix): text for key, text in texts.items()}


def place_labels(
    hass: HomeAssistant, places: dict[str, PanelPlace], texts: dict[str, str]
) -> dict[str, str]:
    """Tell the places apart by name, area and what became of the panel."""
    labels = {}
    for entry_id, place in places.items():
        listed = hass.config_entries.async_get_entry(entry_id) is not None
        at = dt_util.parse_datetime(place.given_up_at)
        labels[entry_id] = texts[
            "replace_silent" if listed else "replace_deleted"
        ].format(
            panel=place_name(place),
            date=dt_util.as_local(at).date().isoformat() if at is not None else "",
        )
    return labels


def same_device(place: PanelPlace, health: PanelHealth) -> bool:
    """Whether this is the place's own device, with its app installed again."""
    link = place.data.get(CONF_LEGACY_DID)
    return link is not None and link == health.legacy_discovery_id


async def async_sign_of_life(
    hass: HomeAssistant, place: PanelPlace, joining: PanelHealth
) -> str | None:
    """The error that says the old panel is alive. Silence proves nothing."""
    did = place.unique_id
    addresses = {place.data[CONF_ADDRESS], *announced_addresses(hass)}
    answers = await async_probe_addresses(
        hass, tuple(normalize_address(address) for address in sorted(addresses))
    )
    # One that calls is refused, and must stop for longer than one that answers.
    # Calls from before the same device was installed again do not count.
    call = None if same_device(place, joining) else async_last_refused_call(hass, did)
    if call is not None and dt_util.utcnow() - call < _LAST_CALL:
        return "old_panel_called"
    if any(
        health is not None
        and health.discovery_id != joining.discovery_id
        and (health.discovery_id == did or same_device(place, health))
        for health in answers
    ):
        return "old_panel_answers"
    return None


def taken_entity_ids(hass: HomeAssistant, place: PanelPlace) -> list[str]:
    """The entity ids of a deleted panel that something else uses by now."""
    if hass.config_entries.async_get_entry(place.entry_id) is not None:
        return []
    registry = er.async_get(hass)
    return sorted(
        row.entity_id
        for row in registry.deleted_entities.values()
        if row.id in place.entities
        and (
            registry.async_get(row.entity_id) is not None
            or hass.states.get(row.entity_id) is not None
        )
    )
