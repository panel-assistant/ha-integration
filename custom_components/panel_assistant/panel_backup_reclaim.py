"""Keep exact recovery custody before asking the owning panel to reclaim it."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .blob import BLOB_PATH, async_get_blobs
from .client_errors import UpdateBusyError
from .const import BACKUP_TIMEOUT_SECONDS, DOMAIN, help_url
from .panel_backup_archive import (
    PanelBackupInvalidError,
    PanelBackupNotFoundError,
    PanelRawRecoveryUnavailableError,
    ReclaimArtifact,
    ReclaimIntent,
    _finish_write,
)
from .panel_backup_recovery import RecoveryInvalidError
from .panel_names import panel_display_name
from .runtime import async_get_panel_backups
from .transport_protocol import (
    COMMAND_DEADLINE_MS,
    ERR_INVALID_VALUE,
    MAX_COMMAND_DEADLINE_MS,
    OUTCOME_APPLIED,
    OUTCOME_REFUSED,
)
from .transport_sessions import (
    CommandOutcome,
    ManagementSessionUnavailable,
    PanelSession,
    async_get_sessions,
    async_manage_outcome,
    session_manages,
    signal_session_changed,
)

if TYPE_CHECKING:
    from .panel_backup import PanelBackupStore


_LOGGER = logging.getLogger(__name__)
_ACTIVE = "backup_reclaim_active"
_ISSUE = "panel_backup_reclaim_attention"
_ARTIFACT_ID = re.compile(r"superseded-v[1-9][0-9]{0,9}-[a-f0-9]{64}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_RETAINED = {
    "busy",
    "changed",
    "local-recovery-required",
    "ambiguous",
    "delete-failed",
    "expired",
    "read-only-storage",
}


# RestoreRoutes emits these only after the managed restore has verified the
# downloaded blob. Local staging failures can use the same diagnostics.
# These replies permit a newer preview while the current recovery point stays pinned.
_ARCHIVE_REJECTION_CODES = {
    "companion-payload-invalid",
    "restore-app-state-invalid",
    "restore-archive-entries-invalid",
    "restore-archive-metadata-invalid",
    "restore-companion-section-invalid",
    "restore-config-invalid",
    "restore-config-missing",
    "restore-entity-object-invalid",
    "restore-entity-owner-missing",
    "restore-entity-state-invalid",
    "restore-legacy-too-large",
    "restore-not-panel-backup",
    "restore-passphrase-or-bundle-invalid",
    "restore-passphrase-required",
    "restore-profile-archive-invalid",
    "restore-profile-catalog-invalid",
    "restore-profiles-object-invalid",
    "restore-schema-missing",
    "restore-state-object-invalid",
}
# These restore checks have no structured presentation in the reply.
_ARCHIVE_REJECTION_ERRORS = {
    "bundle-too-large",
    "invalid dashboard ignored findings",
    "invalid owner choices",
}


type _CommitResult = Literal[
    "settled", "retained", "recovery-unavailable", "settings-invalid"
]


class ReclaimResponseError(Exception):
    """The panel's answer could not prove the requested action."""


class ReclaimRetainedError(ReclaimResponseError):
    """The panel refused and named why it kept the artifact."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _InvalidSettingsPreview(PanelBackupInvalidError):
    """Android rejected a verified download during restore planning."""


def _archive_rejected(result: dict[str, Any]) -> bool:
    if result.get("ok") is not False:
        return False
    presentation = result.get("presentation")
    if "presentation" not in result:
        error = result.get("error")
        return isinstance(error, str) and error in _ARCHIVE_REJECTION_ERRORS
    if not isinstance(presentation, dict) or presentation.get("params") != {}:
        return False
    code = presentation.get("code")
    return isinstance(code, str) and code in _ARCHIVE_REJECTION_CODES


def _artifact(raw: Any) -> ReclaimArtifact:
    if not isinstance(raw, dict):
        raise ReclaimResponseError
    name, digest, size = raw.get("id"), raw.get("sha256"), raw.get("size")
    if (
        not isinstance(name, str)
        or not _ARTIFACT_ID.fullmatch(name)
        or not isinstance(digest, str)
        or not _DIGEST.fullmatch(digest)
        or type(size) is not int
        or size <= 0
    ):
        raise ReclaimResponseError
    return ReclaimArtifact(name, digest, size)


def _spool(path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


@callback
def _reconcile_repair(
    hass: HomeAssistant, store: PanelBackupStore, entry: ConfigEntry
) -> None:
    issue_id = f"{_ISSUE}_{entry.entry_id}"
    if not store.reclaim_attention(entry.entry_id):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    url = help_url("repair", issue=_ISSUE)
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=_ISSUE,
        learn_more_url=url,
        translation_placeholders={
            "panel": panel_display_name(hass, entry),
            "backups_url": "/panel-assistant/all/backups",
        },
        data={"entry_id": entry.entry_id},
    )


class _Pass:
    """One entry and its current authenticated managing session."""

    def __init__(
        self,
        hass: HomeAssistant,
        store: PanelBackupStore,
        entry: ConfigEntry,
        session: PanelSession,
    ) -> None:
        self.hass = hass
        self.store = store
        self.entry = entry
        self.entry_id = entry.entry_id
        self.session = session
        self.runtime = entry.runtime_data

    def _current(self) -> bool:
        return (
            self.hass.config_entries.async_get_entry(self.entry_id) is self.entry
            and getattr(self.entry, "runtime_data", None) is self.runtime
            and self.entry.unique_id == self.session.did
            and async_get_sessions(self.hass).get(self.entry_id) is self.session
            and session_manages(self.session)
        )

    async def _request(
        self,
        op: str,
        args: dict[str, Any],
        *,
        on_outcome: Callable[[CommandOutcome], None] | None = None,
    ) -> CommandOutcome:
        if not self._current():
            raise ManagementSessionUnavailable("Panel session changed")
        # Inventory also hashes the entire raw candidate before replying.
        scans_database = op in {
            "backup_reclaim_inventory",
            "backup_reclaim_read",
            "backup_reclaim_commit",
        }
        try:
            outcome = await async_manage_outcome(
                self.hass,
                self.session,
                op,
                BACKUP_TIMEOUT_SECONDS,
                deadline_ms=(
                    MAX_COMMAND_DEADLINE_MS if scans_database else COMMAND_DEADLINE_MS
                ),
                args=args,
                wait_for_approval=False,
                on_outcome=on_outcome,
            )
        except OSError as err:
            raise ReclaimResponseError from err
        return outcome

    async def _ask(self, op: str, args: dict[str, Any]) -> dict[str, Any] | None:
        outcome = await self._request(op, args)
        if not self._current():
            raise HomeAssistantError("Panel session changed")
        # A panel without the request, or without a backup store, answers
        # unknown_command; its specific reason rides in result.code.
        if outcome.code == "unknown_command":
            return None
        result = outcome.result
        reason = result.get("code") if isinstance(result, dict) else None
        if not isinstance(result, dict):
            raise ReclaimResponseError
        if (
            op == "backup_reclaim_preview"
            and outcome.outcome == OUTCOME_REFUSED
            and outcome.code == ERR_INVALID_VALUE
            and _archive_rejected(result)
        ):
            raise _InvalidSettingsPreview
        if outcome.outcome == OUTCOME_REFUSED and reason in _RETAINED:
            raise ReclaimRetainedError(reason)
        if outcome.outcome != OUTCOME_APPLIED:
            raise ReclaimResponseError
        return result

    async def _capture(self, intent: ReclaimIntent, *, repairing: bool = False) -> None:
        artifact = intent.artifact
        # Core and Supervisor exclude .cache/* from the config archive.
        spool = Path(
            self.hass.config.path(
                ".cache", "panel_assistant", f"reclaim-{uuid4().hex}.partial"
            )
        )
        blobs = async_get_blobs(self.hass)
        token = None
        try:
            await _finish_write(self.hass.async_add_executor_job(_spool, spool))
            token, received = blobs.upload_file(
                self.entry_id,
                spool,
                artifact.size,
                artifact.sha256,
            )
            reply = await self._ask(
                "backup_reclaim_read",
                {**asdict(artifact), "blob_token": token},
            )
            expected = {
                "url": f"{BLOB_PATH}{token}",
                "sha256": artifact.sha256,
                "size": artifact.size,
                "type": "application/octet-stream",
            }
            if reply is None or reply.get("blob") != expected or not received.done():
                raise ReclaimResponseError
            await received
            await self.store.async_keep_reclaim(
                self.entry_id, intent, spool, repairing=repairing
            )
        finally:
            if token is not None:
                blobs.discard(token)
            await self.hass.async_add_executor_job(
                lambda: spool.unlink(missing_ok=True)
            )

    async def _preview(self, archive: bytes) -> None:
        blobs = async_get_blobs(self.hass)
        token, reference = await blobs.async_download(
            self.entry_id, archive, "application/zip"
        )
        try:
            preview = await self._ask(
                "backup_reclaim_preview",
                {"blob": reference},
            )
            if (
                preview is None
                or preview.get("ok") is not True
                or preview.get("dry_run") is not True
            ):
                raise ReclaimResponseError
        finally:
            blobs.discard(token)

    async def _commit(
        self, intent: ReclaimIntent, *, replaces: ReclaimIntent | None = None
    ) -> _CommitResult:
        digest = intent.artifact.sha256
        try:
            if replaces is None:
                try:
                    archive = await self.store.async_verify_reclaim(
                        self.entry_id, intent
                    )
                except PanelRawRecoveryUnavailableError:
                    await self._capture(intent, repairing=True)
                    archive = await self.store.async_verify_reclaim(
                        self.entry_id, intent
                    )
                await self._preview(archive)
            else:
                previewed = await self.store.async_reclaim_preview_archive(
                    self.entry_id, intent.snapshot_id
                )
                await self._preview(previewed)
                try:
                    await self.store.async_replace_reclaim(
                        self.entry_id, replaces, intent, previewed
                    )
                except PanelRawRecoveryUnavailableError:
                    await self._capture(replaces, repairing=True)
                    await self.store.async_replace_reclaim(
                        self.entry_id, replaces, intent, previewed
                    )
        except (
            OSError,
            PanelBackupInvalidError,
            PanelBackupNotFoundError,
            PanelRawRecoveryUnavailableError,
            RecoveryInvalidError,
        ) as err:
            _LOGGER.debug(
                "Could not verify recovery for %s", self.entry_id, exc_info=True
            )
            await self.store.async_note_reclaim(
                self.entry_id,
                "failed",
                "central-recovery-unavailable",
                digest=digest,
                generation=intent.artifact.id,
            )
            return (
                "settings-invalid"
                if isinstance(err, _InvalidSettingsPreview)
                else "recovery-unavailable"
            )
        dispatch_group = await self.store.async_begin_reclaim_commit(
            self.entry_id, intent
        )
        if dispatch_group is None:
            return "retained"
        terminal: asyncio.Task[_CommitResult | None] | None = None

        @callback
        def observe_outcome(outcome: CommandOutcome) -> None:
            nonlocal terminal
            # The transport calls this once for the matching authenticated
            # command, even after its original waiter has left.
            terminal = self.hass.async_create_background_task(
                self._settle_commit(intent, dispatch_group, outcome),
                f"{DOMAIN} settle backup reclaim {self.entry_id}",
            )

        try:
            outcome = await self._request(
                "backup_reclaim_commit",
                asdict(intent.artifact),
                on_outcome=observe_outcome,
            )
        except ManagementSessionUnavailable:
            await self.store.async_abandon_reclaim_commit(
                self.entry_id, intent, dispatch_group
            )
            return "retained"
        # The waiter and observer use the same settlement, including when
        # removal closes the session after delivery of the terminal reply.
        settlement = (
            asyncio.shield(terminal)
            if terminal is not None
            else self._settle_commit(intent, dispatch_group, outcome)
        )
        if (result := await settlement) is None:
            raise ReclaimResponseError
        return result

    async def _settle_commit(
        self, intent: ReclaimIntent, dispatch_group: str, outcome: CommandOutcome
    ) -> _CommitResult | None:
        """Settle an exact artifact result or account for one refused attempt."""
        reply = outcome.result
        reason: Any
        if outcome.code == "unknown_command":
            reason = "unsupported"
        elif not isinstance(reply, dict):
            return None
        elif outcome.outcome == OUTCOME_REFUSED:
            reason = reply.get("code")
        elif outcome.outcome == OUTCOME_APPLIED:
            status, count, reason = (
                reply.get("status"),
                reply.get("bytes"),
                reply.get("reason"),
            )
            if type(count) is not int:
                return None
            if status == "reclaimed" and count == intent.artifact.size:
                await self.store.async_finish_reclaim(
                    self.entry_id, intent, "reclaimed", reclaimed_bytes=count
                )
                return "settled"
            if status == "absent" and count == 0:
                await self.store.async_finish_reclaim(
                    self.entry_id, intent, "reclaimed"
                )
                return "settled"
            if status != "retained" or count != 0:
                return None
            if reason == "changed":
                await self.store.async_finish_reclaim(
                    self.entry_id, intent, "retained", reason=reason
                )
                return "settled"
        else:
            return None
        if not isinstance(reason, str) or (
            reason not in _RETAINED and outcome.code != "unknown_command"
        ):
            return None
        await self.store.async_note_reclaim(
            self.entry_id,
            "retained",
            reason,
            digest=intent.artifact.sha256,
            generation=intent.artifact.id,
            # The panel can report ambiguity after unlink but before fsync.
            dispatch_group=dispatch_group if reason != "ambiguous" else None,
        )
        return "retained"

    async def _try_commit(
        self, intent: ReclaimIntent, *, replaces: ReclaimIntent | None = None
    ) -> _CommitResult:
        try:
            return await self._commit(intent, replaces=replaces)
        except UpdateBusyError:
            reason = "busy"
        except ReclaimRetainedError as err:
            reason = err.reason
        except HomeAssistantError, ReclaimResponseError, OSError:
            reason = "ambiguous"
        except Exception:
            _LOGGER.debug(
                "Backup reclaim retry failed for %s", self.entry_id, exc_info=True
            )
            reason = "ambiguous"
        await self.store.async_note_reclaim(
            self.entry_id,
            "retained",
            reason,
            digest=intent.artifact.sha256,
            generation=intent.artifact.id,
        )
        return "retained"

    async def run(self) -> None:
        intents = [
            intent
            for intent in self.store.reclaim_intents(self.entry_id)
            if intent.did == self.session.did
        ]
        retries: dict[ReclaimIntent, _CommitResult] = {}
        for intent in intents:
            if not self._current():
                return
            retries[intent] = await self._try_commit(intent)
        discovery = self.store.reclaim_discovery(self.entry_id)
        if discovery is None or discovery[0] != self.session.did or not self._current():
            return
        reply = await self._ask("backup_reclaim_inventory", {})
        if reply is None:
            await self.store.async_finish_reclaim_discovery(
                self.entry_id, discovery, unsupported=True
            )
            return
        reason = reply.get("reason")
        if reason is not None:
            if not isinstance(reason, str) or reason not in _RETAINED:
                raise ReclaimResponseError
            await self.store.async_note_reclaim(self.entry_id, "retained", reason)
        items = reply.get("artifacts")
        if not isinstance(items, list):
            raise ReclaimResponseError
        artifacts = {_artifact(item) for item in items}
        # Keep discovery when its settings or custody could not be verified.
        done = reason is None and not any(
            (intent.did, intent.snapshot_id) == discovery
            and result in ("settings-invalid", "recovery-unavailable")
            for intent, result in retries.items()
        )
        for artifact in sorted(artifacts, key=lambda artifact: artifact.id):
            if not self._current():
                return
            intent = ReclaimIntent(*discovery, artifact)
            earlier = next(
                (pending for pending in intents if pending.artifact == artifact), None
            )
            # Only a recognized archive rejection permits trying a newer preview.
            if earlier is not None and (
                earlier == intent or retries[earlier] != "settings-invalid"
            ):
                if earlier != intent and earlier in self.store.reclaim_intents(
                    self.entry_id
                ):
                    done = False
                continue
            if earlier is None:
                try:
                    await self._capture(intent)
                except ReclaimRetainedError as err:
                    # The panel named why it kept the artifact; record that.
                    await self.store.async_note_reclaim(
                        self.entry_id, "retained", err.reason
                    )
                    done = False
                    continue
                except Exception:
                    _LOGGER.debug(
                        "Could not save panel recovery for %s",
                        self.entry_id,
                        exc_info=True,
                    )
                    await self.store.async_note_reclaim(
                        self.entry_id, "failed", "transfer-failed"
                    )
                    done = False
                    continue
            result = await self._try_commit(intent, replaces=earlier)
            if result in ("settings-invalid", "recovery-unavailable") or (
                earlier is not None
                and earlier in self.store.reclaim_intents(self.entry_id)
            ):
                done = False
        if done:
            await self.store.async_finish_reclaim_discovery(
                self.entry_id, discovery, empty_inventory=not artifacts
            )


@callback
def async_wake_reclaim(hass: HomeAssistant, entry_id: str) -> None:
    """Wake legacy-safe discovery and pending retries without delaying their caller."""
    store = async_get_panel_backups(hass)
    entry = hass.config_entries.async_get_entry(entry_id)
    if store is None or entry is None or getattr(entry, "runtime_data", None) is None:
        return
    discovery = store.reclaim_discovery(entry_id)
    if discovery is None and not store.reclaim_intents(entry_id):
        return
    session = async_get_sessions(hass).get(entry_id)
    if (
        session is None
        or not session_manages(session)
        or session.did != entry.unique_id
    ):
        return
    active: set[str] = hass.data.setdefault(DOMAIN, {}).setdefault(_ACTIVE, set())
    if entry_id in active:
        return
    active.add(entry_id)

    async def _run() -> None:
        reclaim = _Pass(hass, store, entry, session)
        try:
            await reclaim.run()
        except HomeAssistantError, ReclaimResponseError:
            _LOGGER.debug(
                "Panel backup reclaim not answered for %s", entry_id, exc_info=True
            )
        except Exception:
            _LOGGER.warning(
                "Panel backup reclaim failed for %s", entry_id, exc_info=True
            )
        finally:
            active.discard(entry_id)
            if hass.config_entries.async_get_entry(entry_id) is entry:
                _reconcile_repair(hass, store, entry)
        latest_discovery = store.reclaim_discovery(entry_id)
        if (
            latest_discovery is not None and latest_discovery != discovery
        ) or async_get_sessions(hass).get(entry_id) is not session:
            async_wake_reclaim(hass, entry_id)

    hass.async_create_background_task(_run(), f"{DOMAIN} reclaim backup {entry_id}")


@callback
def async_follow_reclaim(hass: HomeAssistant, entry_id: str) -> None:
    """Resume verified work after HA reload or the panel's next session."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    if (store := async_get_panel_backups(hass)) is not None:
        _reconcile_repair(hass, store, entry)

    @callback
    def _changed() -> None:
        # The session registry signals before the transport sends hello's
        # result. Let the panel receive its session ID before using it.
        hass.loop.call_soon(async_wake_reclaim, hass, entry_id)

    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_session_changed(entry_id), _changed)
    )
    _changed()
