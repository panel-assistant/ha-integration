"""Panel Assistant's shared runtime types and objects, for modules their owners use.

An owner puts its object in ``hass.data`` or on the config entry. The types and
getters here name the owner's class without importing its module, so a module
the owner itself needs can still read the object.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

if TYPE_CHECKING:
    from .client import HaPaneldClient, PanelHealth
    from .coordinator import HaPaneldDataUpdateCoordinator
    from .entity_filter_runtime import EntityFilterRuntime
    from .feed_coordinator import BuildFeedCoordinator
    from .local_account import LocalAccounts
    from .panel_backup import PanelBackupStore
    from .panel_logs import PanelLogRouter
    from .panel_updates import PanelUpdates
    from .profile_library import ProfileLibrary
    from .shared_settings import SharedSettings
    from .status import PanelStatus
    from .update_coordinator import PanelUpdateCoordinator

DATA_BUILD_FEED: Final = "build_feed"
DATA_FILTER_RUNTIME: Final = "entity_filter_runtime"
DATA_LOCAL_ACCOUNTS: HassKey[LocalAccounts] = HassKey(f"{DOMAIN}.local_account")
DATA_PANEL_BACKUPS: Final = "panel_backups"
DATA_PANEL_LOGS: Final = "panel_logs"
DATA_PANEL_UPDATES: Final = "panel_updates"
DATA_PROFILES: Final = "device_profiles"
DATA_REMOVED_PANELS: Final = "removed_panels"
DATA_SHARED_SETTINGS: Final = "shared_settings"


@dataclass(frozen=True, slots=True)
class PanelSnapshot:
    """Cached health authority and optional sanitized status diagnostics."""

    health: PanelHealth
    status: PanelStatus | None
    status_error: str | None
    # Native session token or HTTP address revision and proof generation.
    status_carrier: str | tuple[int, int] | None = field(default=None, repr=False)
    setup_observation_revision: int | None = field(default=None, repr=False)


@dataclass(slots=True)
class HaPaneldRuntimeData:
    """Runtime data for one config entry."""

    client: HaPaneldClient
    coordinator: HaPaneldDataUpdateCoordinator
    update_coordinator: PanelUpdateCoordinator
    platforms: list[Platform]
    voice_setup: Callable[[], Awaitable[None]] | None = None


type HaPaneldConfigEntry = ConfigEntry[HaPaneldRuntimeData]


@callback
def async_get_feed_coordinator(hass: HomeAssistant) -> BuildFeedCoordinator | None:
    """Return the feed coordinator, or None when no feed is configured."""
    coordinator: BuildFeedCoordinator | None = hass.data.get(DOMAIN, {}).get(
        DATA_BUILD_FEED
    )
    return coordinator


@callback
def async_get_filter_runtime(hass: HomeAssistant) -> EntityFilterRuntime | None:
    """Return the optional integration-owned lifecycle object."""
    owner: EntityFilterRuntime | None = hass.data.get(DOMAIN, {}).get(
        DATA_FILTER_RUNTIME
    )
    return owner


@callback
def async_get_log_router(hass: HomeAssistant) -> PanelLogRouter:
    """Return the installation-wide router initialized during domain setup."""
    router: PanelLogRouter = hass.data[DOMAIN][DATA_PANEL_LOGS]
    return router


def async_get_panel_backups(hass: HomeAssistant) -> PanelBackupStore | None:
    """Return the kept panel backups, once Panel Assistant is set up."""
    store: PanelBackupStore | None = hass.data.get(DOMAIN, {}).get(DATA_PANEL_BACKUPS)
    return store


@callback
def async_get_panel_updates(hass: HomeAssistant) -> PanelUpdates | None:
    """The automatic update setting, once Panel Assistant is set up."""
    updates: PanelUpdates | None = hass.data.get(DOMAIN, {}).get(DATA_PANEL_UPDATES)
    return updates


@callback
def async_get_profile_library(hass: HomeAssistant) -> ProfileLibrary | None:
    """Return the device profile library, once Panel Assistant is set up."""
    library: ProfileLibrary | None = hass.data.get(DOMAIN, {}).get(DATA_PROFILES)
    return library


@callback
def async_get_shared_settings(hass: HomeAssistant) -> SharedSettings:
    """Return the installation's shared settings, loaded at domain setup."""
    shared: SharedSettings = hass.data[DOMAIN][DATA_SHARED_SETTINGS]
    return shared


# The identities of panels whose entry was removed (see ``guards.py``).


def get_local_accounts(hass: HomeAssistant) -> LocalAccounts | None:
    """Return the service after loading if it is available to synchronous callers."""
    accounts = hass.data.get(DATA_LOCAL_ACCOUNTS)
    return accounts if accounts is not None and accounts._loaded else None
