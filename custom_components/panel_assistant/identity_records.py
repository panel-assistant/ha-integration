"""What a config entry records about its panel's identity."""

from __future__ import annotations

import re

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_LOCAL_ACCOUNT_REFRESH_ID, CONF_LOCAL_ACCOUNT_SETUP_DID, DOMAIN
from .wire_values import is_valid_discovery_id

CONF_INSTALL_IDENTITY = "installation_identity"
CONF_PREVIOUS_IDENTITY = "previous_installation_identity"
CONF_IDENTITY_PENDING = "identity_pending"

# The legacy identity the panel reported beside the entry's own identity. The
# device keeps it across a clean reinstall, which mints a new installation
# identity, so it is what links a reinstalled panel back to its entry.
CONF_LEGACY_DID = "legacy_did"

# A panel took this entry over from another one: the identities that never get
# it back unasked, and the note that undoes the newest replacement.
CONF_REPLACED = "replaced"
# What that change still owes. Present until all of it is on disk.
CONF_MOVE = "identity_move"


def is_installation(entry: ConfigEntry) -> bool:
    """Whether the saved identity was established by the installation protocol."""
    return entry.data.get(CONF_INSTALL_IDENTITY) is True


def has_local_account_custody(entry: ConfigEntry) -> bool:
    """Whether an enrollment or its managed grant is tied to this installation."""
    return (
        entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) is not None
        or entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) is not None
    )


def identity_available(hass: HomeAssistant, entry: ConfigEntry, did: str) -> bool:
    """Include unloaded entries when reserving an identity."""
    return not any(
        other.entry_id != entry.entry_id and other.unique_id == did
        for other in hass.config_entries.async_entries(DOMAIN)
    )


def _native_identities(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    return {
        item.unique_id[:64]
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.platform == DOMAIN and re.fullmatch(r"[0-9a-f]{64}_.+", item.unique_id)
    }


def _reported_did(entry: ConfigEntry) -> str | None:
    """Return the identity the entry's panel reported in its last health read."""
    runtime_data = getattr(entry, "runtime_data", None)
    coordinator = getattr(runtime_data, "coordinator", None)
    snapshot = getattr(coordinator, "data", None)
    health = getattr(snapshot, "health", None)
    reported = getattr(health, "discovery_id", None)
    return reported if isinstance(reported, str) else None


def _panel_did(entry: ConfigEntry) -> str | None:
    """Return saved identity; only entries predating it may use reported identity."""
    if entry.unique_id is not None and is_valid_discovery_id(entry.unique_id):
        return entry.unique_id
    return _reported_did(entry)
