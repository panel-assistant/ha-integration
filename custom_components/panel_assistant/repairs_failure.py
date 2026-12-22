"""One private failure report and one Repairs issue for each panel."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import UNDEFINED, UndefinedType

from .app_identity import reports_package
from .client import (
    is_newer_stable_version,
)
from .client_errors import HaPaneldError
from .const import CONF_DEVICE_SETUP_AWAITS, CONF_TRANSPORT_USER_ID, DOMAIN
from .install_adb import InstallAdbTransferError
from .panel_names import panel_display_name
from .panel_operations import panel_operation_active
from .release import artifact_record
from .status import PanelStatus, home_ui_allows, running_renderer

if TYPE_CHECKING:
    from .install_receipt import InstallJobReceipt
    from .release import ReleaseArtifact

from .adb_credentials import async_get_durable_adb_credential
from .adb_protocol import same_physical_target
from .client import normalize_address
from .device_setup import async_await_update, async_replace_awaited, async_update_failed
from .diagnostics import hide_panel_identifiers, panel_report_section
from .failure_evidence import _async_failure_webview, _async_panel_logs
from .failure_issues import _issue
from .failure_store import UpdateReportStorageError, _failure_store
from .install_adb import async_installed_artifact_size, async_preflight_install
from .install_executor import _adb_target
from .install_jobs import async_get_install_job_manager
from .install_network import async_pin_install_target, async_revalidate_install_target
from .install_plan import _build_artifact, build_install_plan
from .install_receipt import InstallPhase
from .install_renderer import InstallPanel
from .issue_ids import ISSUE_UPDATE_PANEL_FAILURE, panel_failure_issue_id
from .provisioning import InstallTargetState, async_probe_install_target
from .release_catalog import async_resolve_install_choice
from .saved_updates import (
    _BUNDLE_UNFINISHED,
    _awaited_builds,
    _cleared_update_goal,
    _is_unverified_bundle,
    _latest_update,
    _matches_failed_app,
    _saved_app_build,
    _saved_target_code,
    _slow_transfer_rate,
    _unresolved_apk_updates,
    _verified_app_bundle,
    requires_app_completion_proof,
    saved_apk_update,
    saved_panel_install_reason,
    saved_target_renderer,
    update_failure_entry_id,
    updates_reached,
)
from .support_report import (
    compact_support_report,
    render_support_report,
)
from .update_errors import PanelInstallFailureError

_LOGGER = logging.getLogger(__name__)


class RetrySafetyHold(Exception):
    """The old receipt no longer authorizes a new mutation."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


async def async_record_update_bundle(
    hass: HomeAssistant,
    entry_id: str,
    target_version: str,
    artifact: dict[str, Any] | None,
    *,
    app_verified: bool = False,
) -> None:
    """Retain the bundle intent, or hand an already verified app to WebView."""
    entry = hass.config_entries.async_get_entry(entry_id)
    paired = bool(entry and entry.data.get(CONF_TRANSPORT_USER_ID))
    if app_verified and not paired and artifact is None:
        return
    events = await async_failure_events(
        hass, panel_failure_issue_id(f"update:{entry_id}")
    )
    previous = next(
        (event for event in reversed(events) if event.get("kind") == "update"), None
    )
    if previous is not None and isinstance(previous.get("target_version"), str):
        saved = previous["target_version"]
        old_code = _saved_target_code(saved, previous.get("artifact"))
        new_code = _saved_target_code(target_version, artifact)
        if (old_code is not None and new_code is not None and old_code > new_code) or (
            old_code is None and is_newer_stable_version(saved, target_version)
        ):
            return
    await async_record_update_failure(
        hass,
        entry_id,
        "",
        target_version,
        RuntimeError(_BUNDLE_UNFINISHED),
        artifact=artifact,
        webview_pending=paired,
        app_verified=app_verified,
        # A normal update is not a failure: only a startup that finds this
        # record left behind turns it into the Repair.
        raise_issue=False,
    )


async def _async_finish_repair_write(task: asyncio.Task[None]) -> None:
    """Settle a Store change even if its caller receives another cancellation."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    task.result()


@dataclass(frozen=True, slots=True)
class ApkSubmission:
    """Terminal outcomes for one admitted APK request."""

    discard: Callable[[], Awaitable[None]]
    refuse: Callable[[], Awaitable[None]]


async def async_record_apk_submission(
    hass: HomeAssistant, entry_id: str, target_version: str, artifact: ReleaseArtifact
) -> ApkSubmission:
    """Persist the exact goal before a package-changing request can escape HA."""
    entry = hass.config_entries.async_get_entry(entry_id)
    address = entry.data.get(CONF_ADDRESS) if entry is not None else None
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    store = _failure_store(hass)
    event: dict[str, Any] = {
        "kind": "update",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "address": address,
        "target_version": target_version,
        "artifact": artifact_record(artifact),
        "entry_id": entry_id,
        "reason": "The APK submission still needs verification",
        "apk_submission": True,
    }
    if entry is not None and CONF_DEVICE_SETUP_AWAITS in entry.data:
        # Sent after the owner cleared an update: proof the panel runs this
        # APK replaces that wait. Proof of an earlier APK never does.
        event["replaces_awaited"] = True

    async def settle(replacement: dict[str, Any] | None) -> None:
        write = hass.async_create_task(
            store.replace_event(issue_id, event, replacement),
            "Settle panel APK submission",
        )
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await _async_finish_repair_write(write)
            raise

    async def discard() -> None:
        await settle(None)

    async def refuse() -> None:
        # Keep the rejected target in the Update Repair report.
        await settle(
            {
                **event,
                "reason": "The panel refused the submitted APK",
                "apk_refused": True,
            }
        )

    if entry is not None and isinstance(address, str):
        event["panel"] = panel_display_name(hass, entry)
        owner = asyncio.current_task()
        assert owner is not None
        write = hass.async_create_task(
            store.append(
                issue_id,
                event,
                lambda: store.mark_submission(issue_id, event, owner),
                when=lambda: hass.config_entries.async_get_entry(entry_id) is entry,
            ),
            "Save panel APK submission",
        )
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            # The write can reach disk even when its caller is cancelled.
            # Nothing was dispatched. Settle the write and undo this exact
            # event before releasing the operation.
            await _async_finish_repair_write(write)
            await discard()
            raise

    return ApkSubmission(discard, refuse)


async def async_record_webview_completion(
    hass: HomeAssistant, issue_id: str, event: dict[str, Any]
) -> None:
    """Record a verified provider result without waiving the app target proof."""
    await _failure_store(hass).replace_event(
        issue_id, event, {**event, "webview_pending": False}
    )


async def async_record_update_failure(
    hass: HomeAssistant,
    entry_id: str,
    panel_title: str,
    target_version: str | None,
    error: BaseException,
    *,
    artifact: dict[str, Any] | None = None,
    observed_before: tuple[str, int | None] | None = None,
    webview_pending: bool = False,
    raise_issue: bool = True,
    app_verified: bool = False,
    apk_attempt_scoped: bool = False,
) -> None:
    """Retain the cause that Home Assistant's update toast otherwise loses."""
    entry = hass.config_entries.async_get_entry(entry_id)
    address = entry.data.get(CONF_ADDRESS) if entry else None
    if entry is None or not isinstance(address, str):
        return
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    panel = panel_display_name(hass, entry)
    reason = str(error)
    event: dict[str, Any] = {
        "kind": "update",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "address": address,
        "panel": panel,
        "reason": reason,
        "entry_id": entry_id,
        "target_version": target_version,
        "exception": "".join(traceback.format_exception(error))[-12000:],
    }
    if app_verified:
        event["app_verified"] = True
    if isinstance(error, PanelInstallFailureError):
        event["install_reason"] = error.install_reason
        if apk_attempt_scoped:
            event["apk_attempt_scoped"] = True
            if error.install_reason in {"unknown_reply", "helper_failure"}:
                # This result stands in for this attempt's own submission, so
                # it keeps that submission's claim on a cleared update's wait.
                store = _failure_store(hass)
                async with store.lock:
                    saved = (await store.load()).get(issue_id, {}).get("events")
                submission = next(
                    (
                        item
                        for item in reversed(saved if isinstance(saved, list) else [])
                        if isinstance(item, dict) and item.get("apk_submission") is True
                    ),
                    None,
                )
                if (
                    submission is not None
                    and submission.get("replaces_awaited") is True
                ):
                    event["replaces_awaited"] = True
    # The update service wraps transport failures for its toast. Keep only
    # structured transfer details in the Repair, never raw exception messages.
    cause: BaseException | None = error
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, InstallAdbTransferError):
            event["transfer"] = {
                "reason": cause.reason,
                "bytes_sent": cause.bytes_sent,
                "total_bytes": cause.total_bytes,
                "elapsed_seconds": cause.elapsed_seconds,
                "bytes_per_second": cause.bytes_per_second,
                "slow": cause.slow,
            }
            break
        cause = cause.__cause__ or cause.__context__
    event["panel_logs"] = await _async_panel_logs(hass, entry_id)
    if artifact is not None:
        event["artifact"] = artifact
    if observed_before is not None:
        event["observed_before"] = list(observed_before)
    if webview_pending:
        event["webview_pending"] = True
        if raise_issue:
            event["webview"] = await _async_failure_webview(hass, entry_id)
    if isinstance(cause := getattr(error, "translation_key", None), str):
        # A restart restores the same wording from the saved report.
        event["translation_key"] = cause
    await _failure_store(hass).append(
        issue_id,
        event,
        None
        if not raise_issue
        else lambda: _issue(
            hass,
            issue_id,
            panel,
            "update",
            getattr(error, "translation_key", None) or reason,
            entry_id
            if getattr(error, "translation_key", None) == "adb_authorization_required"
            else None,
            transfer_rate=_slow_transfer_rate(event),
            install_reason=saved_panel_install_reason(event),
        ),
        # An entry removed during the awaits above keeps neither report nor Repair.
        lambda: hass.config_entries.async_get_entry(entry_id) is entry,
        reopen_report=raise_issue,
        # A later record for the same build replaces the intent an update saved
        # before the app was delivered: a refused app has no WebView half.
        supersedes=lambda saved: _is_unverified_bundle(saved, target_version),
    )
    if raise_issue:
        async_update_failed(hass, entry_id)


def async_refresh_update_failure_name(hass: HomeAssistant, entry_id: str) -> None:
    """Refresh an existing Repair after its panel device name becomes known."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if issue is None:
        return
    kind = (
        "retry_hold"
        if issue.translation_key == "installer_failure_retry_hold"
        else "update"
    )
    _issue(
        hass,
        issue_id,
        panel_display_name(hass, entry),
        kind,
        "adb_authorization_required"
        if issue.translation_key == "installer_failure_adb_authorization"
        else "update_webview_unfinished"
        if issue.translation_key == "installer_failure_update_webview"
        else "",
        entry_id
        if issue.translation_key == "installer_failure_adb_authorization"
        else None,
        transfer_rate=(issue.translation_placeholders or {}).get("transfer_rate")
        if issue.translation_key == "installer_failure_update_slow_transfer"
        else None,
        install_reason=saved_panel_install_reason(issue.data or {}),
    )


async def async_clear_update_failure_if_installed(
    hass: HomeAssistant,
    entry_id: str,
    installed_version: str,
    installed_code: int | None,
    *,
    verified_success: bool = False,
    verified_current_code: int | None = None,
    is_current: Callable[[], bool] | None = None,
    webview_completed: bool = False,
    app_completed: bool = False,
    installed_package: str | None = None,
    verified_successor: bool = False,
    verified_stable_code: int | None = None,
    read_home_proof: Callable[[], Awaitable[PanelStatus]] | None = None,
    installed_artifact: ReleaseArtifact | None = None,
    observed_renderer: str | UndefinedType | None = UNDEFINED,
) -> None:
    """Resolve a saved failure only after this panel reaches its failed build."""
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    # A record can exist without its Repair (an update still running, or one
    # restored at startup), so the record decides, not the registry.
    cleared_event: dict[str, Any] | None = None
    # The panel proved it runs the APK this update delivered.
    apk_delivered = False
    proved_record: dict[str, Any] | None = None
    store = _failure_store(hass)

    # Recovery and provider-only operations report a label, not a delivered
    # APK. Only a matching panel snapshot can supply their missing identity.
    if (
        observed_renderer is UNDEFINED
        and read_home_proof is None
        and installed_artifact is None
        and (verified_success or webview_completed)
    ):
        observed_renderer = None
        entry = hass.config_entries.async_get_entry(entry_id)
        coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
        snapshot = getattr(coordinator, "data", None)
        if snapshot is not None:
            health = snapshot.health
            if health.version == installed_version and installed_code in (
                None,
                health.version_code,
            ):
                installed_package = health.package
                installed_code = health.version_code
                if snapshot.status is not None:
                    observed_renderer = running_renderer(snapshot.status)

    def matches(
        event: dict[str, Any], record: dict[str, Any], *, successor: bool
    ) -> bool:
        sha = installed_artifact.sha256 if installed_artifact is not None else None
        if installed_artifact is not None:
            target = event.get("target_version")
            if isinstance(target, str):
                saved = _saved_app_build(target, event.get("artifact"))
                if saved.sha256 is not None:
                    return saved.matches(installed_version, installed_artifact)
        events = record.get("events")
        if sha is None and isinstance(events, list):
            for proof in reversed(events):
                if not isinstance(proof, dict) or not _verified_app_bundle(proof):
                    continue
                target = proof.get("target_version")
                if isinstance(target, str) and _matches_failed_app(
                    proof,
                    installed_version,
                    installed_code,
                    installed_package,
                    False,
                    verified_stable_code,
                ):
                    sha = _saved_app_build(target, proof.get("artifact")).sha256
                    break
        if sha is None and _matches_failed_app(
            event,
            installed_version,
            installed_code,
            installed_package,
            False,
            verified_stable_code,
        ):
            digests = {
                _saved_app_build(saved["target_version"], saved.get("artifact")).sha256
                for saved in _unresolved_apk_updates(events)
                if _matches_failed_app(
                    saved,
                    installed_version,
                    installed_code,
                    installed_package,
                    False,
                    verified_stable_code,
                )
            }
            if len(digests - {None}) > 1:
                return False
        return _matches_failed_app(
            event,
            installed_version,
            installed_code,
            installed_package,
            successor,
            verified_stable_code,
            sha,
        )

    # Fetch live readiness outside the storage lock. Only the inspected report
    # can be resolved with this observation.
    if read_home_proof is not None:
        async with store.lock:
            record = (await store.load()).get(issue_id, {})
        events = record.get("events")
        previous = saved_apk_update(events) or _latest_update(events)
        if requires_app_completion_proof(hass, issue_id, previous):
            if (
                previous is None
                or panel_operation_active(hass, entry_id)
                or (is_current is not None and not is_current())
                or (previous.get("webview_pending") and not webview_completed)
                or not matches(previous, record, successor=verified_successor)
            ):
                return
            try:
                status = await read_home_proof()
            except HaPaneldError:
                return
            if not home_ui_allows(status):
                return
            observed_renderer = running_renderer(status)
            proved_record = record

    caller = asyncio.current_task()
    prior_cancellations = caller.cancelling() if caller is not None else 0

    def reached(record: dict[str, Any]) -> bool:
        nonlocal cleared_event, apk_delivered
        # The shield lets the write settle, but a cancellation requested
        # before publication retires its proof even before the caller resumes.
        if caller is not None and caller.cancelling() > prior_cancellations:
            return False
        if is_current is not None and not is_current():
            return False
        events = record.get("events", [])
        if not isinstance(events, list):
            return False
        previous = saved_apk_update(events) or _latest_update(events)
        cleared_event = previous
        if previous is None:
            return verified_success
        if previous.get("webview_pending") and not webview_completed:
            return False
        updates = [
            event
            for event in events
            if isinstance(event, dict) and event.get("kind") == "update"
        ]
        # Update proved the APK it delivered. Only indirect observations
        # need the failed transfer's engine. The store checks outstanding
        # submissions separately against the delivered digest.
        if installed_artifact is not None or observed_renderer is not UNDEFINED:
            for event in updates:
                artifact = event.get("artifact")
                expected = saved_target_renderer(artifact)
                target = event.get("target_version")
                if not expected or not isinstance(target, str):
                    continue
                saved = _saved_app_build(target, artifact)
                if saved.version != installed_version:
                    continue
                if installed_code is not None and saved.code != installed_code:
                    continue
                if not reports_package(installed_package, saved.package):
                    return False
                if installed_artifact is None and observed_renderer != expected:
                    return False
        if requires_app_completion_proof(hass, issue_id, previous):
            if not app_completed:
                proved = record is proved_record and not panel_operation_active(
                    hass, entry_id
                )
            else:
                proved = matches(previous, record, successor=verified_successor)
            if not proved:
                return False
            apk_delivered = previous.get("replaces_awaited") is True
            # The APK's proof is its own build's alone: every update recorded
            # before it still needs its build, and so does a later one that
            # sent no APK. A later APK attempt is the saved APK's to govern.
            at = updates.index(previous)
            updates = updates[:at] + [
                event for event in updates[at + 1 :] if "artifact" not in event
            ]
        # Every build the report's updates named, not the newest alone.
        return updates_reached(
            updates,
            installed_version,
            installed_code,
            verified_success=verified_success,
            verified_current_code=verified_current_code,
        )

    def cleared() -> None:
        if apk_delivered and (entry := hass.config_entries.async_get_entry(entry_id)):
            # An APK sent after the owner cleared an update, that the panel
            # proved it runs after its install timed out, replaces that wait,
            # as a returned delivery does (``_replace_awaited`` in update.py).
            async_replace_awaited(hass, entry)
        if (
            not verified_success
            and cleared_event is not None
            and ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
        ):
            elapsed = "unknown"
            at = cleared_event.get("at")
            if isinstance(at, str):
                try:
                    started = datetime.fromisoformat(at)
                    if started.tzinfo is None:
                        started = started.replace(tzinfo=UTC)
                    elapsed = (
                        f"{max(0, (datetime.now(UTC) - started).total_seconds()):.0f}s"
                    )
                except ValueError:
                    pass
            target = cleared_event.get("target_version") or "unknown"
            panel = cleared_event.get("panel", entry_id)
            if proved_record is not None and not _matches_failed_app(
                cleared_event,
                installed_version,
                installed_code,
                installed_package,
                False,
                verified_stable_code,
            ):
                _LOGGER.warning(
                    "Cleared update failure for %s after verifying successor %s (%s); "
                    "failed target: %s; elapsed since failure: %s",
                    panel,
                    installed_version,
                    installed_code,
                    target,
                    elapsed,
                )
            else:
                _LOGGER.warning(
                    "Cleared update failure for %s after observing target build %s; "
                    "elapsed since failure: %s",
                    panel,
                    target,
                    elapsed,
                )
        ir.async_delete_issue(hass, DOMAIN, issue_id)

    clear = hass.async_create_task(
        store.clear(
            issue_id,
            cleared,
            reached,
            retain_apk=lambda event, record: (
                not matches(event, record, successor=verified_successor)
            ),
        ),
        "Resolve proved panel update",
    )
    try:
        await asyncio.shield(clear)
    except asyncio.CancelledError:
        await _async_finish_repair_write(clear)
        raise


async def async_failure_events(
    hass: HomeAssistant, issue_id: str
) -> list[dict[str, Any]]:
    """Read only through the admin-gated fix flow, never through issue data."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        record = records.get(issue_id, {})
        if record.get("report_hidden") is True:
            return []
        value = record.get("events", [])
        if isinstance(value, list) and value:
            return value
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    if issue is None:
        return []

    manager = await async_get_install_job_manager(hass)
    receipts = await manager.async_list()
    return [
        {
            "kind": "install",
            "address": receipt.target.address,
            "panel": receipt.target.address,
            "reason": (
                receipt.result_code.value if receipt.result_code else "install_failed"
            ),
            "job_id": receipt.job_id,
            "receipt": asdict(receipt),
        }
        for receipt in receipts
        if receipt.phase in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}
        and panel_failure_issue_id(f"install:{receipt.target.adb_serial}") == issue_id
    ]


async def async_clear_failure(
    hass: HomeAssistant, issue_id: str
) -> tuple[str, list[dict[str, Any]], bool] | None:
    """Clear the stored report when the owner clears the repair.

    Returns what the cleared report leaves unconfirmed, read under the same
    lock as the clear, so a failure recorded meanwhile is never cleared unread.
    """
    goal = None

    def read(record: dict[str, Any]) -> None:
        nonlocal goal
        goal = _cleared_update_goal(issue_id, record.get("events"))

    await _failure_store(hass).clear(issue_id, dismiss_report=True, read=read)
    return goal


async def async_clear_judged_failure(
    hass: HomeAssistant, issue_id: str, judged: list[Any]
) -> bool:
    """Clear the report a retry judged; False when a newer failure joined it."""
    unchanged = True

    def updates(events: Any) -> list[Any]:
        if not isinstance(events, list):
            return []
        return [
            event
            for event in events
            if isinstance(event, dict) and event.get("kind") == "update"
        ]

    def same(record: dict[str, Any]) -> bool:
        nonlocal unchanged
        seen = updates(judged)
        unchanged = all(event in seen for event in updates(record.get("events")))
        return unchanged

    await _failure_store(hass).clear(issue_id, when=same, dismiss_report=True)
    return unchanged


async def async_delete_issue_and_report(hass: HomeAssistant, issue_id: str) -> None:
    """Delete a Repair together with any failure report saved for it."""
    await _failure_store(hass).clear(
        issue_id, lambda: ir.async_delete_issue(hass, DOMAIN, issue_id)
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


async def async_record_retry_hold(
    hass: HomeAssistant, issue_id: str, previous: dict[str, Any], error: Exception
) -> None:
    """Keep the repair and show why its latest Retry could not proceed."""
    reason = error.reason if isinstance(error, RetrySafetyHold) else "retry_failed"
    entry_id = previous.get("entry_id")
    if not isinstance(entry_id, str):
        entry_id = None
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    panel = (
        panel_display_name(hass, entry)
        if entry is not None
        else str(previous.get("panel", "Panel"))
    )
    event: dict[str, Any] = {
        "kind": "retry_hold",
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "address": previous.get("address"),
        "panel": panel,
        "reason": reason,
        "exception": "".join(traceback.format_exception(error))[-12000:],
        "previous": previous.get("job_id") or previous.get("entry_id"),
    }
    if entry_id is not None:
        event["entry_id"] = entry_id
    webview_failure = (
        previous.get("webview_pending")
        and entry_id is not None
        and str(error) in {"webview_deferred", "webview_unavailable"}
    )
    if webview_failure and entry_id is not None:
        event["webview"] = await _async_failure_webview(hass, entry_id)
        event["translation_key"] = "update_webview_unfinished"

    def published() -> None:
        _issue(
            hass,
            issue_id,
            panel,
            "update" if webview_failure else "retry_hold",
            "update_webview_unfinished" if webview_failure else reason,
        )
        if entry is not None and issue_id == panel_failure_issue_id(
            f"update:{entry.entry_id}"
        ):
            # A held Retry raises the update's Repair again, open or not: a
            # newer Try again's pass gives way to it once it is written.

            async_update_failed(hass, entry.entry_id)

    await _failure_store(hass).append(
        issue_id,
        event,
        published,
        # A panel removed while its Retry ran took its Repair with it; an
        # update Retry records nothing once its entry is no longer current.
        None
        if entry_id is None
        else lambda: (
            entry is not None and hass.config_entries.async_get_entry(entry_id) is entry
        ),
        reopen_report=True,
    )


def _report_entry_id(
    hass: HomeAssistant, issue_id: str, events: list[Any]
) -> str | None:
    """The panel a failure Repair is about; an install before adding has none."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    data = issue.data if issue is not None else None
    entry_id = data.get("entry_id") if isinstance(data, dict) else None
    if isinstance(entry_id, str):
        return entry_id
    return update_failure_entry_id(issue_id, events)


def _full_report(
    issue_id: str,
    events: list[Any],
    *,
    panel: dict[str, Any] | None = None,
    for_upload: bool = False,
) -> str:
    return render_support_report(
        {
            "repair": {"issue_id": issue_id},
            **({"panel": panel} if panel is not None else {}),
            "events": events,
        },
        for_upload=for_upload,
    )


def _panel(
    hass: HomeAssistant, issue_id: str, events: list[Any], *, redact: bool
) -> dict[str, Any]:
    return panel_report_section(
        hass, _report_entry_id(hass, issue_id, events), redact=redact
    )


async def async_support_report(hass: HomeAssistant, issue_id: str) -> str:
    """Produce the full, unredacted report for support."""
    events = await async_failure_events(hass, issue_id)
    return _full_report(
        issue_id, events, panel=_panel(hass, issue_id, events, redact=False)
    )


async def async_compact_support_report(hass: HomeAssistant, issue_id: str) -> str:
    """Produce the copyable report, bounded to one GitHub issue body."""
    events = await async_failure_events(hass, issue_id)
    entry_id = _report_entry_id(hass, issue_id, events)
    # The copy is meant for pasting in public: identifiers stay hidden.
    return compact_support_report(
        hide_panel_identifiers(
            hass,
            entry_id,
            {
                "repair": {"issue_id": issue_id},
                "panel": _panel(hass, issue_id, events, redact=True),
            },
        ),
        hide_panel_identifiers(hass, entry_id, events),
    )


async def async_support_report_upload(hass: HomeAssistant, issue_id: str) -> str:
    """The never-compacted body sent to the developer's report intake."""
    return (await async_report_snapshot(hass, issue_id)).body or ""


@dataclass(frozen=True, slots=True)
class ReportSnapshot:
    """One store read of a failure Repair's report.

    ``digest`` covers the saved failure only, never the panel section, whose
    cached status and age change with every poll: a confirmation stays bound to
    the failure the owner confirmed while the panel's status moves on. A body of
    None means the report was cleared or hidden.
    """

    body: str | None
    digest: str | None
    generation: str | None
    sent: dict[str, str]


async def async_report_snapshot(hass: HomeAssistant, issue_id: str) -> ReportSnapshot:
    """The upload body, its digest, the Repair's generation and sent references.

    One store read keeps the report and its generation together, so a Clear and a
    recurrence landing between two reads can never pair one with the other.
    """
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        record = records.get(issue_id, {})
    record = record if isinstance(record, dict) else {}
    if record.get("owner_cleared") or record.get("report_hidden"):
        return ReportSnapshot(None, None, None, {})
    events = record.get("events")
    if not (isinstance(events, list) and events):
        # An install failure without a saved record reads its receipts instead.
        events = await async_failure_events(hass, issue_id)
    generation = record.get("generation")
    sent = record.get("sent")
    # The failure alone, as sent before reports opened with the panel section:
    # its digest matches the references already recorded.
    failure = _full_report(issue_id, events, for_upload=True)
    return ReportSnapshot(
        body=_full_report(
            issue_id,
            events,
            panel=_panel(hass, issue_id, events, redact=False),
            for_upload=True,
        ),
        digest=sha256(failure.encode("utf-8")).hexdigest(),
        generation=generation if isinstance(generation, str) else None,
        sent={
            digest: reference
            for digest, reference in (sent.items() if isinstance(sent, dict) else [])
            if isinstance(digest, str) and isinstance(reference, str)
        },
    )


async def async_record_consent_failure(
    hass: HomeAssistant, issue_id: str, event: dict[str, Any], error: str
) -> None:
    """Annotate the same failure the owner tried to resolve, if still current."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        record = records.get(issue_id, {})
        events = record.get("events")
        if (
            not events
            or events[-1] is not event
            or record.get("owner_cleared")
            or record.get("report_hidden")
        ):
            return
        # Retry and pending APK submissions depend on the original event identity.
        event["authorize_adb"] = {
            "error": error,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        try:
            await store.store.async_save(records)
        except UpdateReportStorageError:
            # The owner can still send this report in the current runtime.
            _LOGGER.warning("Could not save the failed debugging consent")


async def async_record_sent_report(
    hass: HomeAssistant,
    issue_id: str,
    reference: str,
    digest: str,
    generation: str | None,
) -> None:
    """Keep the reference with the generation and digest that were sent."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        if issue is None or not issue.active:
            return
        record = records.get(issue_id, {})
        if (
            not isinstance(record, dict)
            or record.get("generation") != generation
            or record.get("owner_cleared")
            or record.get("report_hidden")
        ):
            return
        sent = record.get("sent")
        updated = {
            **records,
            issue_id: {
                **record,
                "sent": {**(sent if isinstance(sent, dict) else {}), digest: reference},
            },
        }
        try:
            await store.store.async_save(updated)
        except UpdateReportStorageError:
            # The report has already arrived. Keep the reference for this
            # runtime even if storage cannot persist it across a restart.
            _LOGGER.warning("Could not save the support report reference")
        store.records = updated


async def async_retry_install_job(
    hass: HomeAssistant, previous: InstallJobReceipt
) -> InstallJobReceipt:
    """Create a fresh job only if the previous physical target still matches."""
    if previous.phase not in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}:
        raise RetrySafetyHold("retry_no_longer_needed")
    try:
        address = normalize_address(previous.target.address)
        target = await async_pin_install_target(hass, address)
        if target.pinned.stored_value != previous.target.pinned_address:
            raise RetrySafetyHold("retry_target_changed")
        target = await async_revalidate_install_target(hass, target)
        credential = await async_get_durable_adb_credential(hass)
        if credential.generation_id != previous.adb_credential_id:
            raise RetrySafetyHold("retry_credential_changed")
        probe = await async_probe_install_target(target.pinned, credential.signer)
        # A panel holding only the old app is never given the new one beside it.
        if probe.state not in {
            InstallTargetState.INSTALL_CANDIDATE,
            InstallTargetState.INSTALLED,
        } or not same_physical_target(probe, _adb_target(previous)):
            raise RetrySafetyHold("retry_target_changed")
        rc_tag = previous.artifact.release_tag
        release = await async_resolve_install_choice(hass, rc_tag)
        entry = next(
            (
                item
                for item in hass.config_entries.async_entries(DOMAIN)
                if item.data.get(CONF_ADDRESS) == address.stored_value
            ),
            None,
        )
        # Honor a changed pin or storage constraint, but never retry different bytes.
        release = InstallPanel(
            probe.model or "",
            probe.device_name,
            (probe.primary_abi or "",),
            probe.android_sdk,
            probe.available_bytes,
            entry,
        ).select(hass, release)
        if (
            _build_artifact(
                release, rc_tag, prerelease_opt_in=previous.artifact.prerelease_opt_in
            )
            != previous.artifact
        ):
            raise RetrySafetyHold("retry_release_changed")
        if probe.state is InstallTargetState.INSTALLED:
            assert release.descriptor is not None
            adb_target = probe.adb_target(target.pinned)
            assert adb_target is not None
            observed = await async_preflight_install(
                adb_target,
                credential.signer,
                release.descriptor,
                admit_installed_target=True,
            )
            if not observed.target_installed:
                raise RetrySafetyHold("retry_panel_ambiguous")
            installed_bytes = await async_installed_artifact_size(
                adb_target,
                credential.signer,
                release.descriptor,
                expected_root_mode=observed.root_mode,
            )
            if installed_bytes is None:
                raise RetrySafetyHold("retry_panel_ambiguous")
            probe = replace(probe, installed_artifact_size=installed_bytes)
        plan = build_install_plan(
            target,
            probe,
            release,
            credential.generation_id,
            expected_rc_tag=rc_tag,
            prerelease_opt_in=previous.artifact.prerelease_opt_in,
        )
        if plan.target != previous.target or plan.artifact != previous.artifact:
            raise RetrySafetyHold("retry_target_changed")
        manager = await async_get_install_job_manager(hass)
        receipt, _created = await manager.async_create_or_join(
            plan.target, plan.artifact, plan.plan_sha256, plan.adb_credential_id
        )
        return receipt
    except RetrySafetyHold:
        raise
    except Exception as err:
        raise RetrySafetyHold("retry_cannot_prove_safe") from err
