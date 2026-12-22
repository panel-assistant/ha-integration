"""Panel Assistant's shared objects in ``hass.data``, for modules their owners use.

Each getter is typed by its owner without importing it, so a module the owner
itself needs can still read it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant

from .const import DOMAIN

if TYPE_CHECKING:
    from .profile_library import ProfileLibrary

DATA_PROFILES = "device_profiles"


def get_profile_library(hass: HomeAssistant) -> ProfileLibrary | None:
    """Return the device profile library, once Panel Assistant is set up."""
    library: ProfileLibrary | None = hass.data.get(DOMAIN, {}).get(DATA_PROFILES)
    return library
