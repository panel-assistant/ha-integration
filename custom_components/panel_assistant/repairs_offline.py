"""Warn after a full day without an answer from a previously seen panel."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .identity_records import is_installation

_CONTACT = "panel_contact"
_OFFLINE_AFTER = timedelta(days=1)


@callback
def async_clear_offline(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Withdraw on unload. Disabled time must not count towards an outage."""
    ir.async_delete_issue(hass, DOMAIN, f"panel_offline_{entry.entry_id}")
    if (
        entry.disabled_by
        and hass.config_entries.async_get_entry(entry.entry_id) is entry
        and (contact := entry.data.get(_CONTACT))
        and "since" in contact
    ):
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, _CONTACT: {"did": contact["did"]}}
        )


@callback
def async_record_contact(
    hass: HomeAssistant, entry: ConfigEntry, *, answered: bool
) -> None:
    """Persist only transitions, never a write per poll.

    Absence starts at the first failed poll, so Core downtime alone cannot
    establish an outage. A replacement installation needs its own answer.
    """
    if entry.disabled_by or hass.is_stopping:
        return
    previous = entry.data.get(_CONTACT)
    contact: dict[str, str | float | None] = {"did": entry.unique_id}
    # Older entries have no clock, but an accepted installation identity
    # already proves contact. A configured address or discovery ID alone cannot.
    if previous is None and entry.unique_id and is_installation(entry):
        previous = {"did": entry.unique_id}
    if answered:
        if previous == contact:
            return
        async_clear_offline(hass, entry)
    else:
        if not previous or previous.get("did") != entry.unique_id:
            return
        now = dt_util.utcnow().timestamp()
        since = previous.get("since")
        if since is not None:
            if now - since < _OFFLINE_AFTER.total_seconds():
                return
            from .const import help_url
            from .device import panel_display_name

            url = help_url("repair", issue="panel_offline")
            ir.async_create_issue(
                hass,
                DOMAIN,
                f"panel_offline_{entry.entry_id}",
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="panel_offline",
                translation_placeholders={
                    "panel": panel_display_name(hass, entry),
                    "learn_more_url": url,
                },
                learn_more_url=url,
            )
            return
        contact["since"] = now
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, _CONTACT: contact}
    )
