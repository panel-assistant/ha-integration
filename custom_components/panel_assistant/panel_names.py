"""A panel's name and sidebar address, as Home Assistant shows them."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN

# The app's Configure page flashes and scrolls to the element its hash names; this is
# its Presence & wake card. A page without it opens at the top.
PROXIMITY_SETUP_ANCHOR = "cfg-proximity-learning"


def sidebar_url(entry_id: str, page: str = "", anchor: str = "") -> str:
    """Return the sidebar path that opens a panel, optionally at one of its pages."""
    return "/".join(("/panel-assistant", entry_id, page, anchor)).rstrip("/")


def attached_panels(hass: HomeAssistant) -> list[ConfigEntry]:
    """The panels Home Assistant has, disabled ones too.

    A device the owner ignored under Discovered is an entry as well, but no panel.
    """
    return hass.config_entries.async_entries(DOMAIN, include_ignore=False)


def panel_display_name(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Name a panel as Home Assistant does, including the user's device rename."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    if device is None:
        return entry.title
    return device.name_by_user or device.name or entry.title
