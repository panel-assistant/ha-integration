"""One private failure report and one Repairs issue for each panel."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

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
    from .release import ReleaseArtifact

from .device_setup import async_await_update, async_replace_awaited, async_update_failed
from .failure_evidence import _async_failure_webview, _async_panel_logs
from .failure_issues import _issue, raise_install_issue
from .failure_store import _failure_store
from .install_jobs import async_get_install_job_manager
from .install_receipt import InstallJobStoreError, InstallPhase
from .issue_ids import (
    ISSUE_INSTALLER_FAILURE,
    ISSUE_UPDATE_PANEL_FAILURE,
    panel_failure_issue_id,
)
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
from .update_errors import PanelInstallFailureError

_LOGGER = logging.getLogger(__name__)


class RendererNotGiven(Enum):
    """The type of NOT_GIVEN."""

    NOT_GIVEN = "not_given"


# The caller says nothing about the panel's engine. None says it is unknown.
NOT_GIVEN: Final = RendererNotGiven.NOT_GIVEN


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
    observed_renderer: str | RendererNotGiven | None = NOT_GIVEN,
) -> None:
    """Resolve a saved failure only after this panel reaches its failed build."""
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    # A record can exist without its Repair (an update still running, or one
    # restored at startup), so the record decides, not the registry.
    cleared_event: dict[str, Any] | None = None
    # The panel proved it runs the APK this update delivered.
    apk_delivered = False
    # The report names a build the panel has not reached: its Repair stays.
    owed: list[dict[str, Any]] = []
    proved_record: dict[str, Any] | None = None
    store = _failure_store(hass)

    # Recovery and provider-only operations report a label, not a delivered
    # APK. Only a matching panel snapshot can supply their missing identity.
    if (
        observed_renderer is NOT_GIVEN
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

    def other_file(event: dict[str, Any]) -> bool:
        """Whether this file of the running build is for the other engine.

        Update proved the APK it delivered. Only indirect observations need the
        failed transfer's engine.
        """
        observed = NOT_GIVEN if installed_artifact is not None else observed_renderer
        artifact, target = event.get("artifact"), event.get("target_version")
        expected = saved_target_renderer(artifact)
        if observed in (NOT_GIVEN, expected) or not (
            expected and isinstance(target, str)
        ):
            return False
        saved = _saved_app_build(target, artifact)
        return saved.version == installed_version and installed_code in (
            None,
            saved.code,
        )

    def matches(
        event: dict[str, Any], record: dict[str, Any], *, successor: bool
    ) -> bool:
        if other_file(event):
            return False
        sha = installed_artifact.sha256 if installed_artifact is not None else None
        events = record.get("events")
        if sha is None and isinstance(events, list):
            for proof in reversed(events):
                if (
                    not isinstance(proof, dict)
                    or not _verified_app_bundle(proof)
                    or (observed_renderer and other_file(proof))
                ):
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
                if saved.get("owner_cleared") is not True
                and not (observed_renderer and other_file(saved))
                and _matches_failed_app(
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

    def passed(event: dict[str, Any], record: dict[str, Any]) -> bool:
        """Whether the panel runs this build, for either engine, or a newer one."""
        return matches(event, record, successor=True) or other_file(event)

    def judged(events: object, record: dict[str, Any]) -> dict[str, Any] | None:
        """The update the running build answers for: the newest APK it proves."""
        if not isinstance(events, list):
            return None
        sent = saved_apk_update(
            events, lambda event: matches(event, record, successor=verified_successor)
        ) or saved_apk_update(events)
        if sent is not None:
            return sent
        # A failure that names no build ends without the APK the owner cleared
        # before it, but only while the panel runs an older app. From that app on
        # its proof is owed: it can end the wait that it replaced, and one reading
        # may not know yet what the next one proves.
        named = [
            event
            for event in events
            if isinstance(event, dict) and isinstance(event.get("target_version"), str)
        ]
        for sent in (
            # Known not to run, a file for the other engine hides none that does.
            saved_apk_update(
                named,
                lambda event: observed_renderer is None or not other_file(event),
            ),
            # Alone it is owed: the panel may be about to switch to that engine.
            saved_apk_update(named),
        ):
            if sent is not None and passed(sent, record):
                return sent
        return _latest_update(events)

    # Fetch live readiness outside the storage lock. Only the inspected report
    # can be resolved with this observation.
    if read_home_proof is not None:
        async with store.lock:
            record = (await store.load()).get(issue_id, {})
        previous = judged(record.get("events"), record)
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

    def proved(record: dict[str, Any]) -> bool:
        nonlocal cleared_event, apk_delivered, owed
        # The shield lets the write settle, but a cancellation requested
        # before publication retires its proof even before the caller resumes.
        if caller is not None and caller.cancelling() > prior_cancellations:
            return False
        if is_current is not None and not is_current():
            return False
        events = record.get("events", [])
        if not isinstance(events, list):
            return False
        previous = judged(events, record)
        cleared_event = previous
        if previous is None:
            return verified_success
        if previous.get("webview_pending") and not webview_completed:
            return False
        updates = [
            event
            for event in events
            if isinstance(event, dict)
            and event.get("kind") == "update"
            # What the owner cleared asks nothing of a newer delivery's proof.
            and (event is previous or event.get("owner_cleared") is not True)
        ]
        if observed_renderer is None and any(other_file(event) for event in updates):
            # Until the engine is known, one of them may be the file that runs.
            return False
        unanswered: list[dict[str, Any]] = []
        if requires_app_completion_proof(hass, issue_id, previous):
            if not matches(previous, record, successor=verified_successor) or not (
                app_completed
                or (
                    record is proved_record
                    and not panel_operation_active(hass, entry_id)
                )
            ):
                return False
            # The APK's proof is its own build's alone: every other update up to
            # the last APK sent still needs its build, and so does a later one
            # that chose no APK. A later attempt that sent none ends with that
            # APK, unless the owner has cleared it. What they cleared comes
            # after it only once the Repair was kept for an older update, which
            # was then put last.
            last = saved_apk_update(events)
            sent = [event for event in events if isinstance(event, dict)]
            unresolved = _unresolved_apk_updates(sent)
            # One that still holds the other panels keeps its Repair, even with
            # the version and code that the panel runs.
            unanswered = [
                event
                for event in unresolved
                # A Clear error marks the report, and its events once more follow.
                if True not in (record.get("owner_cleared"), event.get("owner_cleared"))
                and not matches(event, record, successor=True)
            ]
            # The wait ends with the last one that replaced it, once the panel is
            # past it, unless one sent after that is still ahead of the panel.
            replaced = [
                index
                for index, event in enumerate(sent)
                if event.get("replaces_awaited") is True
                and (
                    event is previous
                    or (event in unresolved and matches(event, record, successor=True))
                )
            ]
            apk_delivered = bool(replaced) and not saved_apk_update(
                sent[replaced[-1] + 1 :], lambda event: not passed(event, record)
            )
            governed = max(
                index
                for index, event in enumerate(updates)
                if event is previous or event is last
            )
            # Two tries of one build in one second are equal: compare identities.
            at = next(i for i, event in enumerate(sent) if event is previous)
            put_aside = any(event.get("owner_cleared") is True for event in sent[at:])
            updates = [
                event
                for index, event in enumerate(updates)
                if event is not previous
                and (index <= governed or "artifact" not in event or put_aside)
            ]

        def reached(named: list[dict[str, Any]]) -> bool:
            # One the owner cleared asks for no proof, whichever engine it is for.
            if any(
                event in unanswered
                or (event.get("owner_cleared") is not True and other_file(event))
                for event in named
            ):
                return False
            return updates_reached(
                named,
                installed_version,
                installed_code,
                verified_success=verified_success,
                verified_current_code=verified_current_code,
            )

        # Every build the report's updates named, not the newest alone.
        if not reached(updates):
            owed = [
                event
                for event in events
                if isinstance(event, dict)
                and (event.get("kind") != "update" or not reached([event]))
            ]
        return True

    def settled() -> None:
        if apk_delivered and (entry := hass.config_entries.async_get_entry(entry_id)):
            # An APK sent after the owner cleared an update, that the panel
            # proved it runs after its install timed out, replaces that wait,
            # as a returned delivery does (``_replace_awaited`` in update.py).
            async_replace_awaited(hass, entry)

    def cleared() -> None:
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
            proved,
            # ``proved`` is of the running build, and no older one installs over
            # it: a delivery of one is settled, for the other panels too, even
            # while the Repair stays for a build the panel has not reached. One
            # the owner cleared holds none of them, whichever engine it is for.
            retain_apk=lambda event, record: (
                not (
                    matches(event, record, successor=True)
                    or (event.get("owner_cleared") is True and other_file(event))
                )
            ),
            retain_repair=lambda: owed,
            after_save=settled,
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
    try:
        receipts = await manager.async_list()
    except InstallJobStoreError:
        # The Repair still opens, so that its owner can clear it.
        _LOGGER.warning("The saved installs cannot be read: a Repair has no report")
        return []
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
