"""One private failure report and one Repairs issue for each panel."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import traceback
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import prepare_save_json
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import UNDEFINED, UndefinedType
from homeassistant.util.file import WriteError

from .app_identity import PACKAGE_ID, reports_package
from .build_feed import parse_build_request
from .client import (
    LEGACY_HELPER_FAILURE,
    PANEL_INSTALL_FAILURE_REASONS,
    PanelHealth,
    is_newer_stable_version,
    is_version_at_least,
)
from .client_errors import HaPaneldError, InvalidResponseError
from .const import CONF_DEVICE_SETUP_AWAITS, CONF_TRANSPORT_USER_ID, DOMAIN, help_url
from .device import panel_display_name
from .install_adb import InstallAdbTransferError
from .panel_operations import panel_operation_active
from .release import artifact_record, is_install_release_tag, renderer_for_abis
from .status import PanelStatus, home_ui_allows, running_renderer
from .transport_protocol import CAPABILITY_UI_SUBSCRIBE, OUTCOME_APPLIED
from .transport_sessions import async_get_sessions, session_manages
from .transport_sessions import async_manage as async_observe_management
from .ui_relay import async_manage
from .webview import parse_webview

if TYPE_CHECKING:
    from .install_receipt import InstallJobReceipt
    from .release import ReleaseArtifact

from .support_report import (
    compact_support_report,
    render_support_report,
)

_LOGGER = logging.getLogger(__name__)

ISSUE_INSTALLER_FAILURE = "installer_failure"
ISSUE_UPDATE_PANEL_FAILURE = "installer_failure_update_panel"
ISSUE_ADB_AUTHORIZATION = "adb_update_authorization"
_STORE_KEY = f"{DOMAIN}.failure_repairs"
_PENDING_CLEAR = "_pending_conditional_clear"
_DATA_KEY = f"{DOMAIN}.failure_repair_store"
_MAX_EVENTS = 16
_PANEL_LOG_TIMEOUT = 3.0
_MAX_PANEL_LOG_BYTES = 16 * 1024
_LOG_WARNING = re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}\s+\d+\s+\d+\s+[WEF]\s")


class _PanelLogSnapshot:
    """One initial logs update, delivered by the existing session relay."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.backlog: asyncio.Future[list[Any] | None] = hass.loop.create_future()

    def update(self, observations: list[dict[str, Any]]) -> None:
        for observation in observations:
            if observation.get("channel") != "logs" or self.backlog.done():
                continue
            value = observation.get("value")
            self.backlog.set_result(
                value
                if observation.get("state") == "known" and isinstance(value, list)
                else None
            )

    def session_ended(self) -> None:
        if not self.backlog.done():
            self.backlog.set_result(None)


async def _async_panel_logs(
    hass: HomeAssistant,
    entry_id: str,
    *,
    warnings_only: bool = True,
    max_bytes: int = _MAX_PANEL_LOG_BYTES,
) -> dict[str, Any]:
    unavailable = {
        "status": "unavailable",
        "reason": "No panel log lines could be taken.",
    }
    session = async_get_sessions(hass).get(entry_id)
    if session is None:
        return {
            **unavailable,
            "reason": "No panel log lines could be taken: panel not connected.",
        }
    if (
        not session_manages(session)
        or CAPABILITY_UI_SUBSCRIBE not in session.capabilities
    ):
        return unavailable
    command_id = secrets.token_urlsafe(24)
    # A separate origin keeps this source and lifetime independent of any Logs page.
    origin = {"user": session.user_id, "connection": command_id}
    snapshot = _PanelLogSnapshot(hass)
    session.ui_relays[command_id] = [snapshot]
    try:
        async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
            outcome, _ = await async_manage(
                hass,
                session,
                "subscribe",
                {"family": "logs", "source": "app"},
                origin,
                command_id=command_id,
            )
            if outcome.outcome != OUTCOME_APPLIED:
                return unavailable
            backlog = await snapshot.backlog
        if backlog is None:
            return unavailable
        # Keep the newest warnings, bounded even if a panel sends oversized lines.
        lines: list[str] = []
        size = 0
        truncated = len(backlog) > 400
        for line in reversed(backlog[-400:]):
            if not isinstance(line, str) or (
                warnings_only and not _LOG_WARNING.match(line)
            ):
                continue
            encoded = line.encode("utf-8")
            remaining = max_bytes - size - bool(lines)
            if len(encoded) > remaining:
                truncated = True
                if not lines:
                    lines.append(encoded[:remaining].decode("utf-8", errors="ignore"))
                break
            lines.append(line)
            size += len(encoded) + (len(lines) > 1)
        return {
            "status": "captured",
            "lines": list(reversed(lines)),
            "truncated": truncated,
        }
    except HomeAssistantError, TimeoutError:
        return unavailable
    finally:
        session.ui_relays.pop(command_id, None)
        # The command ID remains the handle even when the subscribe answer was lost.
        if async_get_sessions(hass).get(entry_id) is session:
            try:
                async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
                    await async_manage(
                        hass,
                        session,
                        "unsubscribe",
                        {"subscription": command_id},
                        origin,
                    )
            except HomeAssistantError, TimeoutError:
                pass  # Optional diagnostics must not prevent saving the failure.


class RetrySafetyHold(Exception):
    """The old receipt no longer authorizes a new mutation."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def panel_failure_issue_id(identity: str) -> str:
    """Use physical install identity or the update entry, not a changeable address."""
    return f"{ISSUE_INSTALLER_FAILURE}_{sha256(identity.encode()).hexdigest()[:24]}"


def adb_authorization_issue_id(entry_id: str) -> str:
    """Keep the authorization request attached to the configured panel."""
    return f"{ISSUE_ADB_AUTHORIZATION}_{entry_id}"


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


class UpdateReportStorageError(HomeAssistantError):
    """Home Assistant could not confirm a panel update report write."""

    def __init__(self) -> None:
        super().__init__(
            "Home Assistant could not save the panel update report. "
            "Check the Home Assistant logs, then try again.",
            translation_domain=DOMAIN,
            translation_key="update_report_storage_failed",
        )


def _stage_conditional_report(path: str, data: dict[str, Any]) -> str:
    """Prepare a private snapshot beside the Store file without replacing it."""
    _, content = prepare_save_json(data)
    if isinstance(content, str):
        content = content.encode()
    staged_path: str | None = None
    try:
        with NamedTemporaryFile(
            dir=os.path.dirname(path), prefix=".failure-report-", delete=False
        ) as staged:
            staged_path = staged.name
            staged.write(content)
            staged.flush()
            os.fsync(staged.fileno())
            return staged_path
    except OSError:
        if staged_path is not None:
            with suppress(OSError):
                os.unlink(staged_path)
        raise


def _finish_conditional_report(staged: str, committed: bool) -> None:
    if not committed:
        with suppress(FileNotFoundError):
            os.unlink(staged)
        return
    directory = os.open(os.path.dirname(staged), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class _AcknowledgedStore(Store[dict[str, Any]]):
    """Track whether Core finished the atomic write requested by its caller."""

    _written: dict[str, Any] | None = None
    _clear_when: Callable[[], bool] | None = None
    _clear_committed = False

    async def async_save(self, data: dict[str, Any]) -> None:
        # Core normally defers shutdown writes and only logs filesystem and
        # serialization failures. An APK goal needs an acknowledged write.
        if self.hass.is_stopping:
            raise UpdateReportStorageError
        try:
            await super().async_save(data)
            if self._written is not data:
                raise UpdateReportStorageError
        except WriteError as err:
            # Core 2027.1 (#195133) raises a failed write instead of logging it.
            raise UpdateReportStorageError from err
        finally:
            self._written = None

    async def async_save_if_current(
        self, data: dict[str, Any], when: Callable[[], bool]
    ) -> bool:
        self._clear_when = when
        try:
            await self.async_save(data)
            return self._clear_committed
        finally:
            self._clear_when = None
            self._clear_committed = False

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        # Both supported Core versions use this hook after invalidating their
        # caches. Preserve Core's storage envelope and other Store writes.
        if (when := self._clear_when) is None:
            await super()._async_write_data(data)
        else:
            try:
                staged = await self.hass.async_add_executor_job(
                    _stage_conditional_report, self.path, data
                )
                try:
                    # HA authority changes on this loop. Only the atomic rename
                    # shares its turn with the proof; all staging and sync I/O
                    # happen off the loop. Until rename, the old file survives.
                    if not self.hass.is_stopping and when():
                        os.replace(staged, self.path)
                        self._clear_committed = True
                finally:
                    try:
                        await self.hass.async_add_executor_job(
                            _finish_conditional_report, staged, self._clear_committed
                        )
                    except OSError:
                        # A successful rename already changed the live Store.
                        # Keep memory and Repairs aligned even if sync fails.
                        _LOGGER.warning(
                            "Could not finish update report write", exc_info=True
                        )
            except OSError as err:
                raise WriteError(str(err)) from err
        self._written = data["data"]


class _FailureStore:
    """Serialize the small private history; the issue itself holds no report."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.store = _AcknowledgedStore(
            hass, 1, _STORE_KEY, private=True, atomic_writes=True
        )
        self.lock = asyncio.Lock()
        self.records: dict[str, dict[str, Any]] | None = None
        self.submissions: dict[str, tuple[dict[str, Any], asyncio.Task[Any]]] = {}

    def mark_submission(
        self, issue_id: str, event: dict[str, Any], owner: asyncio.Task[Any]
    ) -> None:
        """Recognize only this operation's in-flight APK marker on owner Clear."""
        pending = (event, owner)
        self.submissions[issue_id] = pending

        def retire(_task: asyncio.Task[Any]) -> None:
            if self.submissions.get(issue_id) is pending:
                self.submissions.pop(issue_id)

        owner.add_done_callback(retire)

    async def load(self) -> dict[str, dict[str, Any]]:
        if self.records is None:
            saved = await self.store.async_load()
            self.records = saved if isinstance(saved, dict) else {}
            if _PENDING_CLEAR in self.records:
                self.records = self.records.copy()
                pending = self.records.pop(_PENDING_CLEAR)
                if isinstance(pending, dict):
                    issue_id = pending.get("issue_id")
                    record = pending.get("record")
                    if (
                        isinstance(issue_id, str)
                        and issue_id.startswith(f"{ISSUE_INSTALLER_FAILURE}_")
                        and isinstance(record, dict)
                        and isinstance(record.get("events"), list)
                    ):
                        self.records.setdefault(issue_id, record)
        return self.records

    async def append(
        self,
        issue_id: str,
        event: dict[str, Any],
        after_save: Callable[[], None] | None = None,
        when: Callable[[], bool] | None = None,
        *,
        reopen_report: bool = False,
        supersedes: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        async with self.lock:
            records = await self.load()
            if when is not None and not when():
                return
            previous = records.get(issue_id, {})
            events = previous.get("events", [])
            if not isinstance(events, list):
                events = []
            if supersedes is not None:
                events = [
                    saved
                    for saved in events
                    if not (isinstance(saved, dict) and supersedes(saved))
                ]
            recent = [*events, event]
            if len(recent) > _MAX_EVENTS:
                # Drop the oldest diagnostics first. Keep unresolved goals,
                # the last concrete panel reason and the new observation.
                pending = self.submissions.get(issue_id)
                pinned = {
                    id(event),
                    id(saved_apk_update(events)),
                    id(saved_typed_update(events)),
                    id(
                        next(
                            (
                                saved
                                for saved in reversed(events)
                                if isinstance(saved, dict)
                                and _verified_app_bundle(saved)
                            ),
                            None,
                        )
                    ),
                    *(
                        id(goal)
                        for goal in _unresolved_apk_updates(
                            events, retractable=pending[0] if pending else None
                        )
                    ),
                }
                # Clear error still waits for every named build, even when
                # there are more goals than diagnostic slots. Keep the newest
                # evidence for each target or pre-restart observation.
                builds = {
                    repr(
                        (saved.get("target_version"), saved.get("observed_before"))
                    ): id(saved)
                    for saved in recent
                    if isinstance(saved, dict)
                    and saved.get("kind") == "update"
                    and names_app_build(saved)
                }
                pinned.update(builds.values())
                excess = len(recent) - _MAX_EVENTS
                kept = []
                for saved in recent:
                    if excess and id(saved) not in pinned:
                        excess -= 1
                    else:
                        kept.append(saved)
                recent = kept
            report = {} if reopen_report else previous
            updated = {
                **records,
                issue_id: {
                    **report,
                    "events": recent,
                    "generation": report.get("generation") or secrets.token_hex(8),
                },
            }
            await self.store.async_save(updated)
            self.records = updated
            if after_save is not None:
                after_save()

    async def replace_event(
        self,
        issue_id: str,
        event: dict[str, Any],
        replacement: dict[str, Any] | None,
    ) -> None:
        """Change an event only while that exact saved observation survives."""
        async with self.lock:
            records = await self.load()
            previous = records.get(issue_id, {})
            events = previous.get("events", [])
            for index, saved in enumerate(events):
                if saved is event:
                    events = [*events]
                    events[index : index + 1] = (
                        [] if replacement is None else [replacement]
                    )
                    updated = {**records, issue_id: {**previous, "events": events}}
                    try:
                        await self.store.async_save(updated)
                    except UpdateReportStorageError:
                        if (
                            replacement is not None
                            and replacement.get("apk_refused") is not True
                        ):
                            raise
                        # Retry a terminal APK result once. A persistent
                        # error leaves the conservative on-disk goal intact.
                        await self.store.async_save(updated)
                    self.records = updated
                    return

    async def clear(
        self,
        issue_id: str,
        after_clear: Callable[[], None] | None = None,
        when: Callable[[dict[str, Any]], bool] | None = None,
        *,
        dismiss_report: bool = False,
        retain_apk: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
        read: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        async with self.lock:
            records = await self.load()
            if read is not None:
                read(records.get(issue_id, {}))
            if when is not None and not when(records.get(issue_id, {})):
                return
            keep_repair = False
            if issue_id in records:
                updated = {
                    key: value for key, value in records.items() if key != issue_id
                }
                if dismiss_report or retain_apk is not None:
                    previous = records[issue_id]
                    events = previous.get("events")
                    pending = self.submissions.get(issue_id)
                    unresolved = [
                        event
                        for event in _unresolved_apk_updates(
                            events, retractable=pending[0] if pending else None
                        )
                        if retain_apk is None or retain_apk(event, previous)
                    ]
                    if unresolved:
                        submission = unresolved[-1]
                        active = (
                            pending is not None
                            and pending[0] is submission
                            and not pending[1].done()
                            and isinstance(events, list)
                            and events[-1] is submission
                            and panel_operation_active(
                                self.store.hass, submission["entry_id"]
                            )
                        )
                        # A dismissed report can still have a package-changing
                        # command outstanding on the panel.
                        if dismiss_report:
                            updated[issue_id] = {
                                "events": unresolved,
                                "owner_cleared": True,
                                "report_hidden": not active,
                            }
                        else:
                            # A verified APK can disambiguate later health reads
                            # that report only version, build code and package.
                            assert isinstance(events, list)
                            kept = [
                                event
                                for event in events
                                if isinstance(event, dict)
                                and (event in unresolved or _verified_app_bundle(event))
                            ]
                            keep_repair = any(
                                _verified_app_bundle(event) for event in kept
                            )
                            retained = {**previous, "events": kept}
                            if not keep_repair:
                                # Keep the outstanding delivery for the fleet,
                                # even if this health proof resolves the Repair.
                                retained["report_hidden"] = not active
                            if keep_repair and retained == previous:
                                return
                            updated[issue_id] = retained
                if when is None:
                    await self.store.async_save(updated)
                elif not await self.store.async_save_if_current(
                    updated, lambda: when(records[issue_id])
                ):
                    return
                self.records = updated
                # A cleared update report may be the one that held a build
                # back from the other panels.
                from .panel_updates import async_get_panel_updates

                if (updates := async_get_panel_updates(self.store.hass)) is not None:
                    updates.poke()
            if after_clear is not None and not keep_repair:
                after_clear()


def _failure_store(hass: HomeAssistant) -> _FailureStore:
    store = hass.data.get(_DATA_KEY)
    if isinstance(store, _FailureStore):
        return store
    store = _FailureStore(hass)
    hass.data[_DATA_KEY] = store
    return store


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
    from .install_receipt import HEALTH_UNREACHABLE_SUBCODE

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


_BUNDLE_UNFINISHED = "The combined app and WebView update is unfinished"


def _is_unverified_bundle(event: dict[str, Any], target_version: str | None) -> bool:
    """The intent an update saved for its target before the panel had the app."""
    return (
        event.get("reason") == _BUNDLE_UNFINISHED
        and event.get("app_verified") is not True
        and event.get("target_version") == target_version
    )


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


async def _async_failure_webview(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Read bounded failure-time facts without submitting any provider work."""
    unavailable = {"status": "unavailable"}
    entry = hass.config_entries.async_get_entry(entry_id)
    session = async_get_sessions(hass).get(entry_id)
    if (
        entry is None
        or not session_manages(session)
        or session is None
        or session.did != entry.unique_id
        or session.user_id != entry.data.get(CONF_TRANSPORT_USER_ID)
    ):
        return unavailable
    try:
        async with asyncio.timeout(_PANEL_LOG_TIMEOUT):
            status = parse_webview(
                await async_observe_management(hass, session, "webview.observe")
            )
        if (
            hass.config_entries.async_get_entry(entry_id) is not entry
            or async_get_sessions(hass).get(entry_id) is not session
            or session.did != entry.unique_id
            or session.user_id != entry.data.get(CONF_TRANSPORT_USER_ID)
        ):
            return unavailable
        observed = {
            "reason": status.reason,
            "transaction_state": status.transaction_state,
            "transaction_reason": status.transaction_reason,
        }
        if status.transaction_cause is not None:
            observed["transaction_cause"] = status.transaction_cause
        return observed
    except HomeAssistantError, TimeoutError, InvalidResponseError:
        return unavailable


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
    from .update_errors import PanelInstallFailureError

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
        from .device_setup import async_update_failed

        async_update_failed(hass, entry_id)


def _slow_transfer_rate(event: dict[str, Any]) -> str | None:
    transfer = event.get("transfer")
    if isinstance(transfer, dict) and transfer.get("slow") is True:
        rate = transfer.get("bytes_per_second")
        if isinstance(rate, (int, float)) and rate >= 0:
            return f"{rate / 1000:.0f}"
    return None


def saved_panel_install_reason(event: dict[str, Any]) -> str | None:
    """Read a fixed panel cause, including old reports with only a result line."""
    reason = event.get("install_reason")
    if isinstance(reason, str) and (
        reason in PANEL_INSTALL_FAILURE_REASONS or reason == "helper_failure"
    ):
        return reason
    message = event.get("reason")
    if (
        event.get("translation_key") == "update_refused_by_panel"
        and isinstance(message, str)
        and message.endswith(f" refused the update: {LEGACY_HELPER_FAILURE}")
    ):
        return "helper_failure"
    return None


def saved_typed_update(events: object) -> dict[str, Any] | None:
    """Find the latest concrete APK result independently of Retry diagnostics."""
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("kind") == "update"
            and saved_panel_install_reason(event) is not None
        ),
        None,
    )


def saved_apk_update(events: object) -> dict[str, Any] | None:
    """Find the APK whose submission or saved terminal result requires proof."""
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("kind") == "update"
            and isinstance(event.get("target_version"), str)
            and (
                event.get("apk_submission") is True
                or _verified_app_bundle(event)
                or saved_panel_install_reason(event) is not None
            )
        ),
        None,
    )


def _verified_app_bundle(event: dict[str, Any]) -> bool:
    # Older combined-updater receipts attached the selected artifact after
    # proving the app; WebView-only and preflight errors never set both.
    return event.get("app_verified") is True or (
        event.get("translation_key") == "update_webview_unfinished"
        and isinstance(event.get("artifact"), dict)
    )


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


def requires_app_completion_proof(
    hass: HomeAssistant, issue_id: str, event: dict[str, Any] | None
) -> bool:
    """Keep typed Repairs under app completion rules, including during Retry."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    return (
        issue is not None and issue.translation_key == ISSUE_UPDATE_PANEL_FAILURE
    ) or (
        event is not None
        and (
            event.get("apk_submission") is True
            or _verified_app_bundle(event)
            or saved_panel_install_reason(event) is not None
            or saved_target_renderer(event.get("artifact")) == "gecko"
        )
    )


def _latest_update(events: object) -> dict[str, Any] | None:
    if not isinstance(events, list):
        return None
    return next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict) and event.get("kind") == "update"
        ),
        None,
    )


def _saved_target_code(target: str, artifact: object) -> int | None:
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    if isinstance(descriptor, dict) and isinstance(
        code := descriptor.get("version_code"), int
    ):
        return code
    return parse_build_request(target)


def saved_target_renderer(artifact: object) -> str | None:
    """A staging failure can name either APK before a submission is saved."""
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    abis = descriptor.get("supported_abis") if isinstance(descriptor, dict) else None
    return renderer_for_abis(abis) if isinstance(abis, (list, tuple)) and abis else None


def _saved_target_package(artifact: object) -> str:
    descriptor = artifact.get("descriptor") if isinstance(artifact, dict) else None
    package = descriptor.get("package_id") if isinstance(descriptor, dict) else None
    return package if isinstance(package, str) else PACKAGE_ID


def _unresolved_apk_updates(
    events: object, *, retractable: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Track each APK goal until a result for that goal settles its outcome."""
    unresolved: dict[UnprovenAppBuild, dict[str, Any]] = {}
    prior = None
    if not isinstance(events, list):
        return []
    for event in events:
        if not isinstance(event, dict) or event.get("kind") != "update":
            continue
        target = event.get("target_version")
        if not isinstance(target, str):
            continue
        goal = _saved_app_build(target, event.get("artifact"))
        reason = saved_panel_install_reason(event)
        if event.get("apk_refused") is True:
            continue
        if event.get("apk_submission") is True or reason in {
            "unknown_reply",
            "helper_failure",
        }:
            previous = unresolved.pop(goal, None)
            if event is retractable:
                prior = previous
            unresolved[goal] = event
        elif _verified_app_bundle(event) or (
            reason is not None and event.get("apk_attempt_scoped") is not True
        ):
            # Legacy terminal reports carried the whole goal. Current attempts
            # settle their own submission through its exact callback.
            for saved in tuple(unresolved):
                if (
                    saved.version == goal.version
                    and saved.code == goal.code
                    and saved.package == goal.package
                    and (
                        saved.sha256 is None
                        or goal.sha256 is None
                        or saved.sha256 == goal.sha256
                    )
                ):
                    del unresolved[saved]
    retained = list(unresolved.values())
    if prior is not None:
        # Withdrawing the current attempt cannot settle an earlier one.
        for index, event in enumerate(retained):
            if event is retractable:
                retained.insert(index, prior)
                break
    return retained


def _matches_failed_app(
    event: dict[str, Any],
    version: str,
    code: int | None,
    package: str | None,
    verified_successor: bool,
    verified_stable_code: int | None,
    installed_sha256: str | None = None,
) -> bool:
    target = event.get("target_version")
    if not isinstance(target, str):
        return False
    target_version = target.partition(" build ")[0].removeprefix("v")
    artifact = event.get("artifact")
    target_code = _saved_target_code(target, artifact)
    if not reports_package(package, _saved_target_package(artifact)):
        return False
    # Old stable receipts have only a version label. Only a signed stable
    # descriptor for this version can supply their missing build identity.
    exact_code = target_code if target_code is not None else verified_stable_code
    if version == target_version and code is not None and code == exact_code:
        saved_sha = _saved_app_build(target, artifact).sha256
        return installed_sha256 is None or saved_sha in (None, installed_sha256)
    if not verified_successor:
        return False
    if target_code is not None:
        if (
            isinstance(artifact, dict)
            and is_install_release_tag(artifact.get("tag"))
            and version != target_version
            and not is_newer_stable_version(version, target_version)
        ):
            return False
        return code is not None and code > target_code
    return (
        version != target_version
        and is_version_at_least(version, target_version) is True
    )


def update_target_reached(
    event: dict[str, Any] | None,
    installed_version: str,
    installed_code: int | None,
    *,
    verified_success: bool = False,
    verified_current_code: int | None = None,
) -> bool:
    """Whether the panel's app reached the build a saved update event names."""
    target = event.get("target_version") if event is not None else None
    if not isinstance(target, str):
        if event is None:
            return verified_success
        before = event.get("observed_before")
        if "observed_before" in event:
            if isinstance(before, list) and len(before) == 2:
                old_version, old_code = before
                if isinstance(old_version, str) and (
                    is_newer_stable_version(installed_version, old_version)
                    or (
                        installed_version == old_version
                        and isinstance(old_code, int)
                        and installed_code is not None
                        and installed_code > old_code
                    )
                ):
                    return True
            return verified_success
        return verified_success or (
            verified_current_code is not None
            and installed_code is not None
            and installed_code >= verified_current_code
        )
    target_code = parse_build_request(target)
    if target_code is not None:
        return installed_code is not None and installed_code >= target_code
    return is_version_at_least(installed_version, target.removeprefix("v")) is True


def names_app_build(event: dict[str, Any]) -> bool:
    """Whether a failed update names an app build the panel must reach.

    A pending WebView the provider recovered names none: no target, and no
    build the panel ran before. It proves no build, and needs none.
    """
    return not (
        event.get("webview_pending")
        and not isinstance(event.get("target_version"), str)
        and "observed_before" not in event
    )


def updates_reached(
    updates: list[Any],
    installed_version: str,
    installed_code: int | None,
    *,
    verified_success: bool = False,
    verified_current_code: int | None = None,
) -> bool:
    """Whether the panel's app reached every build these failed updates named.

    A later WebView-only failure names only the build already running, so it
    never confirms the app build an earlier failed update still needs. One
    that names no app build (``names_app_build``) needs none.
    """
    return all(
        isinstance(update, dict)
        and (
            not names_app_build(update)
            or update_target_reached(
                update,
                installed_version,
                installed_code,
                verified_success=verified_success,
                verified_current_code=verified_current_code,
            )
        )
        for update in updates
    )


def _cleared_update_goal(
    issue_id: str, events: Any
) -> tuple[str, list[dict[str, Any]], bool] | None:
    """What an update Repair the owner clears leaves unconfirmed.

    Its panel's entry, every build its report's updates name (the fields
    ``update_target_reached`` reads), and whether an APK the panel has not
    proved it runs is among its goals.
    """
    if not isinstance(events, list):
        return None
    entry_id = update_failure_entry_id(issue_id, events)
    updates = [
        event
        for event in events
        if isinstance(event, dict) and event.get("kind") == "update"
    ]
    if entry_id is None or not updates:
        return None
    return entry_id, _awaited_builds(updates), bool(_unresolved_apk_updates(events))


def _awaited_builds(updates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The builds a cleared report's updates leave the panel to reach."""
    return [
        {
            key: event[key]
            for key in ("target_version", "observed_before")
            if key in event
        }
        for event in updates
        if names_app_build(event)
    ]


async def async_setup_update_pending(
    hass: HomeAssistant, entry_id: str, health: PanelHealth | None = None
) -> bool:
    """Check outstanding APK goals, optionally against current panel health."""
    store = _failure_store(hass)
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    async with store.lock:
        record = (await store.load()).get(issue_id, {})
        unresolved = _unresolved_apk_updates(record.get("events"))
    if health is None:
        return bool(unresolved)
    return any(
        not _matches_failed_app(
            event, health.version, health.version_code, health.package, False, None
        )
        for event in unresolved
    )


@dataclass(frozen=True, slots=True)
class UnprovenAppBuild:
    """Saved identity of a dispatched APK, including legacy receipts."""

    version: str
    code: int | None
    package: str
    sha256: str | None

    def matches(self, target: str, artifact: ReleaseArtifact) -> bool:
        """Match the offer with the identity available in the receipt."""
        descriptor = artifact.descriptor
        if self.version != app_version(target):
            return False
        if self.sha256 is not None and self.sha256 != artifact.sha256:
            return False
        return descriptor is None or (
            self.package == descriptor.package_id
            and (self.code is None or self.code == descriptor.version_code)
        )


def _saved_app_build(target: str, artifact: object) -> UnprovenAppBuild:
    sha = artifact.get("sha256") if isinstance(artifact, dict) else None
    return UnprovenAppBuild(
        app_version(target),
        _saved_target_code(target, artifact),
        _saved_target_package(artifact),
        sha if isinstance(sha, str) and sha else None,
    )


async def async_unproven_app_builds(
    hass: HomeAssistant, entry_ids: Iterable[str], *, settled_only: bool = False
) -> dict[str, set[UnprovenAppBuild]]:
    """Take one snapshot of unanswered app builds across the requested panels.

    A build is on this list from the moment its install request leaves Home
    Assistant until the panel reports that build, refuses it, says why the
    install failed, or the owner clears the update's Repair. A panel that
    answered is still running its app; one that was offline, or failed
    before anything was sent, was never asked.

    ``settled_only`` leaves out the receipt of a delivery that is still in
    flight: it holds the others like any other, but nobody has to act on it.
    """
    store = _failure_store(hass)
    found: dict[str, set[UnprovenAppBuild]] = {}
    async with store.lock:
        records = await store.load()
        for entry_id in entry_ids:
            issue_id = panel_failure_issue_id(f"update:{entry_id}")
            record = records.get(issue_id, {})
            if record.get("owner_cleared") is True:
                # What is still awaited is the owner's now.
                continue
            pending = store.submissions.get(issue_id) if settled_only else None
            live = pending[0] if pending and not pending[1].done() else None
            # Typed retry results settle their own submission via its callback,
            # never an older outstanding submission with the same label. A live
            # retry of the same APK leaves that older settled receipt reported.
            if builds := {
                _saved_app_build(sent["target_version"], sent.get("artifact"))
                for sent in _unresolved_apk_updates(
                    record.get("events"), retractable=live
                )
                if sent is not live
            }:
                found[entry_id] = builds
    return found


def app_version(label: str) -> str:
    """The app version a target label names, without its build number."""
    return label.partition(" build ")[0].removeprefix("v")


async def async_awaited_replacement_pending(hass: HomeAssistant, entry_id: str) -> bool:
    """Whether an APK sent after Clear error still owes the proof that ends the wait."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or CONF_DEVICE_SETUP_AWAITS not in entry.data:
        return False
    store = _failure_store(hass)
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    async with store.lock:
        record = (await store.load()).get(issue_id, {})
        unresolved = _unresolved_apk_updates(record.get("events"))
    return any(event.get("replaces_awaited") is True for event in unresolved)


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
            from .device_setup import async_replace_awaited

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
    from .install_jobs import async_get_install_job_manager
    from .install_receipt import InstallPhase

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


def update_failure_entry_id(issue_id: str, events: list[Any]) -> str | None:
    """Return the entry an update failure Repair belongs to, if it is one."""
    for event in events:
        if not isinstance(event, dict):
            continue
        entry_id = event.get("entry_id")
        if (
            event.get("kind") in {"update", "retry_hold"}
            and isinstance(entry_id, str)
            and panel_failure_issue_id(f"update:{entry_id}") == issue_id
        ):
            return entry_id
    return None


async def async_update_failure_entry_ids(hass: HomeAssistant) -> set[str]:
    """Return every entry that a saved update failure report names."""
    store = _failure_store(hass)
    async with store.lock:
        records = await store.load()
    named = (
        update_failure_entry_id(issue_id, record.get("events", []))
        for issue_id, record in records.items()
        if isinstance(record, dict) and isinstance(record.get("events"), list)
    )
    return {entry_id for entry_id in named if entry_id is not None}


def _await_cleared_before_upgrade(
    hass: HomeAssistant, entry_id: str, record: dict[str, Any]
) -> None:
    """Carry a Clear error saved before cleared updates waited for their builds.

    The version that saved it kept its APK fence on the stored report alone;
    the pass now waits on the entry, as a Clear error records it today.
    """
    from .device_setup import async_await_update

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
            from .device_setup import async_update_failed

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
    from .diagnostics import panel_report_section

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
    from .diagnostics import hide_panel_identifiers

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
    from .adb_credentials import async_get_durable_adb_credential
    from .adb_protocol import same_physical_target
    from .client import normalize_address
    from .install_adb import async_installed_artifact_size, async_preflight_install
    from .install_executor import _adb_target
    from .install_jobs import async_get_install_job_manager
    from .install_network import (
        async_pin_install_target,
        async_revalidate_install_target,
    )
    from .install_plan import _build_artifact, build_install_plan
    from .install_receipt import InstallPhase
    from .install_renderer import InstallPanel
    from .provisioning import InstallTargetState, async_probe_install_target
    from .release_catalog import async_resolve_install_choice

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
