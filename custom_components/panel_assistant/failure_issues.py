"""The Repairs issue each panel's failure raises."""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, help_url
from .failure_store import UpdateReportStorageError, _failure_store
from .install_receipt import HEALTH_UNREACHABLE_SUBCODE
from .issue_ids import (
    ISSUE_ADB_AUTHORIZATION,
    ISSUE_INSTALLER_FAILURE,
    ISSUE_UPDATE_PANEL_FAILURE,
    adb_authorization_issue_id,
    panel_failure_issue_id,
)
from .panel_names import panel_display_name

if TYPE_CHECKING:
    from .client import PanelHealth
    from .install_receipt import InstallJobReceipt

_LOGGER = logging.getLogger(__name__)


def async_request_adb_authorization(hass: HomeAssistant, entry_id: str) -> None:
    """Ask for the physical approval by the panel's Home Assistant name."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    failed = ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id(f"update:{entry_id}")
    )
    if failed is not None:
        _issue(
            hass,
            panel_failure_issue_id(f"update:{entry_id}"),
            panel_display_name(hass, entry),
            "update",
            "adb_authorization_required",
            entry_id,
        )
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        adb_authorization_issue_id(entry_id),
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ADB_AUTHORIZATION,
        learn_more_url=help_url("repair", issue=ISSUE_ADB_AUTHORIZATION),
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "approval_url": help_url("repair", issue=ISSUE_ADB_AUTHORIZATION),
            "learn_more_url": help_url("repair", issue=ISSUE_ADB_AUTHORIZATION),
        },
        data={"entry_id": entry_id},
    )


def async_clear_adb_authorization(hass: HomeAssistant, entry_id: str) -> None:
    """An admitted ADB route no longer needs an approval request."""
    ir.async_delete_issue(hass, DOMAIN, adb_authorization_issue_id(entry_id))
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is not None
        and issue is not None
        and issue.translation_key == "installer_failure_adb_authorization"
    ):
        _issue(hass, issue_id, panel_display_name(hass, entry), "update", "")


def failure_help_topic(translation_key: str) -> str:
    """The help section one failure Repair opens.

    The update explanations share the update Repair's, and an unreachable panel
    shares the health check's.
    """
    return (
        translation_key.removesuffix("_webview")
        .removesuffix("_slow_transfer")
        .removesuffix("_panel")
        .replace("_health_unreachable", "_health_check_failed")
    )


def _issue(
    hass: HomeAssistant,
    issue_id: str,
    panel: str,
    kind: str,
    reason: str,
    entry_id: str | None = None,
    *,
    transfer_rate: str | None = None,
    install_reason: str | None = None,
    unreported: bool = False,
) -> None:
    if kind == "install":
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_{reason}"
    elif kind == "update" and reason == "adb_authorization_required":
        translation_key = "installer_failure_adb_authorization"
    elif kind == "update" and reason == "update_webview_unfinished":
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_update_webview"
    elif kind == "update" and transfer_rate is not None:
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_update_slow_transfer"
    elif kind == "update" and install_reason is not None:
        translation_key = ISSUE_UPDATE_PANEL_FAILURE
    elif kind == "update":
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_update"
    else:
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_retry_hold"
    anchor = failure_help_topic(translation_key)
    if translation_key == "installer_failure_adb_authorization" and entry_id:
        ir.async_delete_issue(hass, DOMAIN, adb_authorization_issue_id(entry_id))
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING
        if kind == "update" or (kind == "retry_hold" and entry_id is not None)
        else ir.IssueSeverity.ERROR,
        translation_key=translation_key,
        learn_more_url=help_url("repair", issue=anchor),
        translation_placeholders={
            "panel": panel,
            "repair_url": help_url("repair", issue=anchor),
            "learn_more_url": help_url("repair", issue=anchor),
            "guide_url": help_url("support-report"),
            "approval_url": help_url("repair", issue="adb_update_authorization"),
            **({"transfer_rate": transfer_rate} if transfer_rate is not None else {}),
        },
        data={
            "key": issue_id,
            # A retry hold needs the update severity without offering ADB approval.
            **({"entry_id": entry_id} if entry_id and kind != "retry_hold" else {}),
            **(
                {"install_reason": install_reason} if install_reason is not None else {}
            ),
            **({"unreported": True} if unreported else {}),
        },
    )


def record_install_failure(hass: HomeAssistant, receipt: InstallJobReceipt) -> None:
    """Record a verified terminal receipt without delaying its store commit.

    The report is saved first, so a start can tell a Repair that ended from one
    Home Assistant had no time to save. A Repair whose report cannot be saved
    is raised all the same, and says so for the next start.
    """
    issue_id = panel_failure_issue_id(f"install:{receipt.target.adb_serial}")
    reason = receipt.result_code.value if receipt.result_code else "install_failed"
    event = {
        "kind": "install",
        "address": receipt.target.address,
        "panel": receipt.target.address,
        "reason": reason,
        "job_id": receipt.job_id,
        "receipt": asdict(receipt),
    }

    async def record() -> None:
        def raise_issue() -> None:
            raise_install_issue(hass, issue_id, event)

        store = _failure_store(hass)
        try:
            try:
                await store.append(issue_id, event, raise_issue)
            except UpdateReportStorageError:
                # It may have reached the disk all the same. Saved again, it is
                # known here too, and goes from there when its Repair ends.
                await store.append(issue_id, event, raise_issue)
        except Exception:
            _LOGGER.exception("Could not save the report of a failed panel install")
            raise_install_issue(hass, issue_id, event, unreported=True)

    hass.async_create_task(record(), eager_start=False)


def _install_was_unreachable(event: dict[str, Any]) -> bool:
    """Whether nothing answered on the panel's port after this install."""
    receipt = event.get("receipt")
    return (
        isinstance(receipt, dict)
        and receipt.get("result_subcode") == HEALTH_UNREACHABLE_SUBCODE
    )


def raise_install_issue(
    hass: HomeAssistant,
    issue_id: str,
    event: dict[str, Any],
    *,
    unreported: bool = False,
) -> None:
    """Raise a first install's Repair from the last event of its report."""
    reason = str(event.get("reason"))
    if _install_was_unreachable(event):
        reason = "health_unreachable"
    _issue(
        hass,
        issue_id,
        str(event.get("panel")),
        str(event.get("kind")),
        reason,
        unreported=unreported,
    )


def clear_install_failure(hass: HomeAssistant, receipt: InstallJobReceipt) -> None:
    """A successful install makes its old error obsolete."""
    clear_install_failure_of(hass, receipt.target.adb_serial)


def clear_unreachable_install_failure(hass: HomeAssistant, health: PanelHealth) -> None:
    """The panel its last install could not reach answers Home Assistant again.

    Any other install failure stays: an answer from the app settles none of them.
    """
    issue_id = panel_failure_issue_id(f"install:{health.adb_serial}")
    issues = ir.async_get(hass)
    if health.adb_serial is None or issues.async_get_issue(DOMAIN, issue_id) is None:
        return

    def unreachable(record: dict[str, Any]) -> bool:
        issue = issues.async_get_issue(DOMAIN, issue_id)
        if issue is None or (issue.data or {}).get("unreported"):
            # The saved report is older than the install this Repair is about.
            return False
        # Read from the report: a Try again that failed renames the Repair.
        installs = [
            event
            for event in record.get("events", [])
            if event.get("kind") == "install"
        ]
        return bool(installs) and _install_was_unreachable(installs[-1])

    hass.async_create_task(
        _failure_store(hass).clear(
            issue_id,
            lambda: ir.async_delete_issue(hass, DOMAIN, issue_id),
            unreachable,
        ),
        eager_start=False,
    )


def clear_install_failure_of(hass: HomeAssistant, adb_serial: str) -> None:
    """Clear the install failure Repair of the panel with this ADB serial."""
    issue_id = panel_failure_issue_id(f"install:{adb_serial}")
    hass.async_create_task(
        _failure_store(hass).clear(
            issue_id, lambda: ir.async_delete_issue(hass, DOMAIN, issue_id)
        ),
        eager_start=False,
    )
