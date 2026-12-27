"""Reconcile saved failure reports with Home Assistant Repairs at startup."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import CONF_DEVICE_SETUP_AWAITS, DOMAIN
from .device_setup import async_await_update
from .failure_issues import _issue, raise_install_issue
from .failure_store import _failure_store
from .issue_ids import (
    ISSUE_INSTALLER_FAILURE,
    ISSUE_UPDATE_PANEL_FAILURE,
    panel_failure_issue_id,
)
from .panel_names import panel_display_name
from .saved_updates import (
    _awaited_builds,
    _slow_transfer_rate,
    _unresolved_apk_updates,
    _verified_app_bundle,
    saved_apk_update,
    saved_panel_install_reason,
    update_failure_entry_id,
)


def _await_cleared_before_upgrade(
    hass: HomeAssistant, entry_id: str, record: dict[str, Any]
) -> None:
    """Carry a Clear error saved before cleared updates waited for their builds.

    The version that saved it kept its APK fence on the stored report alone;
    the pass now waits on the entry, as a Clear error records it today.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    events = record.get("events")
    if (
        entry is None
        or CONF_DEVICE_SETUP_AWAITS in entry.data
        or not isinstance(events, list)
    ):
        return
    updates = [
        event
        for event in events
        if isinstance(event, dict) and event.get("kind") == "update"
    ]
    async_await_update(
        hass, entry, _awaited_builds(updates), bool(_unresolved_apk_updates(events))
    )


async def async_delete_ended_failures(hass: HomeAssistant) -> None:
    """Delete a Repair that outlived its report through the registry's delayed save.

    A Repair is raised only once its report is saved, or says that it has none.
    Reports that could not be read say nothing about a Repair, so it stays
    unless it is about an update of a panel that is gone. An install's Repair
    names no entry, and a retry hold can be an install's.
    """
    store = _failure_store(hass)
    panels = {
        panel_failure_issue_id(f"update:{entry.entry_id}")
        for entry in hass.config_entries.async_entries(DOMAIN)
    }
    async with store.lock:
        records = await store.load()
        for (domain, issue_id), issue in list(ir.async_get(hass).issues.items()):
            record = records.get(issue_id, {})
            if (
                domain == DOMAIN
                and not record.get("events")
                and not record.get("report_lost")
                and not (issue.data or {}).get("unreported")
                and (issue.translation_key or "").startswith(
                    f"{ISSUE_INSTALLER_FAILURE}_"
                )
            ):
                if store.unread and (
                    issue_id in panels
                    or not (issue.translation_key or "").startswith(
                        (
                            f"{ISSUE_INSTALLER_FAILURE}_update",
                            f"{ISSUE_INSTALLER_FAILURE}_adb_authorization",
                        )
                    )
                ):
                    # Saved with the next report, so a later start keeps it too.
                    records[issue_id] = {"report_lost": True}
                else:
                    ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_restore_install_failures(hass: HomeAssistant) -> None:
    """Raise the Repair of each saved install report, as its last event says.

    The report is saved at once and the Repair ten seconds later, so a power
    cut can leave an older Repair, or none.
    """
    store = _failure_store(hass)
    async with store.lock:
        for issue_id, record in (await store.load()).items():
            events = record.get("events") if isinstance(record, dict) else None
            latest = events[-1] if isinstance(events, list) and events else None
            issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
            if (
                isinstance(latest, dict)
                and (
                    latest.get("kind") == "install"
                    # Only an update's retry hold names an entry.
                    or (latest.get("kind") == "retry_hold" and "entry_id" not in latest)
                )
                # A Repair without a report is about a later failure than these.
                and (issue is None or not (issue.data or {}).get("unreported"))
            ):
                raise_install_issue(hass, issue_id, latest)


async def async_restore_update_failure(hass: HomeAssistant, entry_id: str) -> None:
    """Restore a Repair when its report outlived the registry's delayed save."""
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    store = _failure_store(hass)
    async with store.lock:
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        records = await store.load()
        record = records.get(issue_id, {})
        if record.get("owner_cleared") is True:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            _await_cleared_before_upgrade(hass, entry_id, record)
            return
        if issue is not None and issue.translation_key not in {
            "installer_failure_update",
            "installer_failure_retry_hold",
            ISSUE_UPDATE_PANEL_FAILURE,
        }:
            return
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return
        events = record.get("events", [])
        if (
            not isinstance(events, list)
            or update_failure_entry_id(issue_id, events) != entry_id
        ):
            return
        saved = (event for event in reversed(events) if isinstance(event, dict))
        latest = next(saved, {})
        # The old Retry wrapped the same helper failure in a generic hold.
        # The wrapper had no release or artifact fields of its own.
        if (
            latest.get("kind") == "retry_hold"
            and latest.get("reason") == "retry_failed"
        ):
            previous = next(saved, {})
            error = latest.get("exception")
            previous_reason = previous.get("reason")
            if (
                previous.get("kind") == "update"
                and previous.get("translation_key") == "update_refused_by_panel"
                and saved_panel_install_reason(previous) == "helper_failure"
                and latest.get("entry_id")
                == latest.get("previous")
                == previous.get("entry_id")
                == entry_id
                and latest.get("address")
                == previous.get("address")
                == entry.data.get(CONF_ADDRESS)
                and isinstance(previous.get("target_version"), str)
                and isinstance(previous_reason, str)
                and isinstance(error, str)
                and error.rstrip().endswith(f": {previous_reason}")
            ):
                latest = previous
        install_reason = saved_panel_install_reason(latest)
        if issue is not None and install_reason is None:
            goal = saved_apk_update(events)
            if (
                issue.translation_key != ISSUE_UPDATE_PANEL_FAILURE
                or goal is None
                or (
                    goal.get("apk_submission") is not True
                    and not _verified_app_bundle(goal)
                )
            ):
                return
        kind = (
            "retry_hold"
            if latest.get("kind") == "retry_hold"
            and latest.get("translation_key") != "update_webview_unfinished"
            else "update"
        )
        reason = str(latest.get("translation_key") or latest.get("reason", ""))
        _issue(
            hass,
            issue_id,
            panel_display_name(hass, entry),
            kind,
            reason,
            entry_id if install_reason is None else None,
            transfer_rate=_slow_transfer_rate(latest),
            install_reason=install_reason,
        )
