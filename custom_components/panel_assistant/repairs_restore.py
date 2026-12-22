"""Tell the owner when the panel app was stopped part way through a restore.

Android kills the app whenever an app-op or permission changes, which a
restore can trigger. The app reports the interruption until another restore
completes. The Repair clears when the panel stops reporting it.
"""

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .client import PanelInstallStatus
from .const import DOMAIN, help_url
from .panel_names import panel_display_name, sidebar_url

if TYPE_CHECKING:
    from .update_coordinator import PanelUpdateSnapshot


ISSUE_RESTORE_INTERRUPTED = "panel_restore_interrupted"


def restore_issue_id(entry_id: str) -> str:
    """One issue per configured panel."""
    return f"{ISSUE_RESTORE_INTERRUPTED}_{entry_id}"


def async_reconcile_restore_issue(
    hass: HomeAssistant, entry: ConfigEntry, snapshot: PanelUpdateSnapshot | None
) -> None:
    """Keep recorded custody visible even when the panel is unavailable."""
    operation = (
        snapshot.operation if snapshot is not None and snapshot.error is None else None
    )
    async_reconcile_restore_status(hass, entry, operation)


def async_reconcile_restore_status(
    hass: HomeAssistant, entry: ConfigEntry, operation: PanelInstallStatus | None
) -> None:
    """Apply an admitted status or promote an existing pre-upgrade Repair."""
    issue_id = restore_issue_id(entry.entry_id)
    if operation is None or not operation.restore_interrupted:
        if operation is not None and operation.restore_recovered:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            return
        recorded = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        if recorded is None or recorded.is_persistent:
            return

    url = help_url("repair", issue=ISSUE_RESTORE_INTERRUPTED)
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_RESTORE_INTERRUPTED,
        learn_more_url=url,
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "install_url": sidebar_url(entry.entry_id, "install"),
            "learn_more_url": url,
        },
        data={"entry_id": entry.entry_id},
    )
