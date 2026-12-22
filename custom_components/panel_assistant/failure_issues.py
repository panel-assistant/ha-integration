"""The Repairs issue each panel's failure raises."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, help_url
from .failure_store import _failure_store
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
    from .install_receipt import InstallJobReceipt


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


_INSTALL_CAUSES = frozenset(
    {
        "authorization_failed",
        "preflight_rejected",
        "artifact_rejected",
        "transport_failed",
        "install_failed",
        "launch_failed",
        "health_check_failed",
        "ambiguous_mutation",
        "verification_required",
        "health_unreachable",
    }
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
) -> None:
    if kind == "install" and reason in _INSTALL_CAUSES:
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
    elif kind == "retry_hold":
        translation_key = f"{ISSUE_INSTALLER_FAILURE}_retry_hold"
    else:
        translation_key = ISSUE_INSTALLER_FAILURE
    # These update explanations share the update Repair's help page, and an
    # unreachable panel shares the health check's.
    anchor = (
        translation_key.removesuffix("_webview")
        .removesuffix("_slow_transfer")
        .removesuffix("_panel")
        .replace("_health_unreachable", "_health_check_failed")
    )
    if translation_key == "installer_failure_adb_authorization" and entry_id:
        ir.async_delete_issue(hass, DOMAIN, adb_authorization_issue_id(entry_id))
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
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
            **({"entry_id": entry_id} if entry_id else {}),
            **(
                {"install_reason": install_reason} if install_reason is not None else {}
            ),
        },
    )


def record_install_failure(hass: HomeAssistant, receipt: InstallJobReceipt) -> None:
    """Record a verified terminal receipt without delaying its store commit."""
    issue_id = panel_failure_issue_id(f"install:{receipt.target.adb_serial}")
    reason = receipt.result_code.value if receipt.result_code else "install_failed"
    cause = (
        "health_unreachable"
        if receipt.result_subcode == HEALTH_UNREACHABLE_SUBCODE
        else reason
    )
    event = {
        "kind": "install",
        "address": receipt.target.address,
        "panel": receipt.target.address,
        "reason": reason,
        "job_id": receipt.job_id,
        "receipt": asdict(receipt),
    }
    _issue(hass, issue_id, receipt.target.address, "install", cause)
    hass.async_create_task(
        _failure_store(hass).append(issue_id, event), eager_start=False
    )


def clear_install_failure(hass: HomeAssistant, receipt: InstallJobReceipt) -> None:
    """A successful install makes its old error obsolete."""
    clear_install_failure_of(hass, receipt.target.adb_serial)


def clear_install_failure_of(hass: HomeAssistant, adb_serial: str) -> None:
    """Clear the install failure Repair of the panel with this ADB serial."""
    issue_id = panel_failure_issue_id(f"install:{adb_serial}")
    hass.async_create_task(
        _failure_store(hass).clear(
            issue_id, lambda: ir.async_delete_issue(hass, DOMAIN, issue_id)
        ),
        eager_start=False,
    )
