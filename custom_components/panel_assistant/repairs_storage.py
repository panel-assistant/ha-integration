"""The Repair that warns before a panel is too full for its next app update."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, help_url
from .panel_names import panel_display_name
from .panel_storage import StorageUsage
from .runtime import async_get_panel_updates

ISSUE_PANEL_STORAGE_LOW = "panel_storage_low"
# Room beyond a build the size of the installed app. The warning starts before
# an update is refused, and ends only once there is clearly more room again.
_WARN_BELOW = 32 * 1024 * 1024
_CLEAR_FROM = 64 * 1024 * 1024


def storage_issue_id(entry_id: str) -> str:
    return f"{ISSUE_PANEL_STORAGE_LOW}_{entry_id}"


@callback
def async_reconcile_storage_issue(
    hass: HomeAssistant, entry: ConfigEntry, sample: StorageUsage
) -> None:
    """Follow the panel's own limit; a report without one judges nothing."""
    limit, app = sample.max_app_update_bytes, sample.categories.get("apk")
    if limit is None or app is None:
        return
    issue_id = storage_issue_id(entry.entry_id)
    if limit >= app + _CLEAR_FROM:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    elif limit < app + _WARN_BELOW and not (
        # An update in progress takes room it gives back.
        (updates := async_get_panel_updates(hass)) is not None
        and updates.in_progress(entry.entry_id)
    ):
        url = help_url("repair", issue=ISSUE_PANEL_STORAGE_LOW)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PANEL_STORAGE_LOW,
            learn_more_url=url,
            translation_placeholders={
                "panel": panel_display_name(hass, entry),
                "learn_more_url": url,
            },
            data={"entry_id": entry.entry_id},
        )
