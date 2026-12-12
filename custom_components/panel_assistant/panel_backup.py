"""Keep every panel's backups in Home Assistant, incrementally.

A panel sends its settings backup as one zip. Panel Assistant keeps the zip's
entries, not the zip: each entry is stored once under the SHA-256 of its bytes
(``backups/objects/``), and a snapshot is a record naming the entries it holds
(the ``panel_assistant.panel_backups`` Store). An entry that did not change
since any earlier snapshot, of any panel, costs nothing new. Both live under
``/config``, so Home Assistant's own backups carry them.

Retention thins by age only (``retained_snapshot_ids``), never by size: Home
Assistant has far more room than a panel, and a size limit that is reached
would stop the next backup. A removed panel's snapshots stay for
``REMOVED_PANEL_DAYS`` so they can be restored onto its replacement.

Today's whole-archive files (``<entry>-<stamp>-vc<N>.zip`` beside a receipt)
move into the store once, when it first loads.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import zlib
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Final
from uuid import uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from aiohttp import web
from homeassistant.components.http.decorators import require_admin
from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.helpers.json import prepare_save_json
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# The panel's archive is one manifest plus a small, deliberately bounded set of
# file-backed payloads. The app writes at most PanelBackup.MAX_ARCHIVE_ENTRIES
# (9: manifest, entity filter and overrides, profiles, app state, three
# Companion files, imported wake words); this is the same contract, read back.
_MANIFEST_ENTRY = "manifest.json"
_MAX_ARCHIVE_ENTRIES = 9

TRIGGER_BEFORE_UPDATE: Final = "before_update"
TRIGGER_BEFORE_RESTORE: Final = "before_restore"
TRIGGER_SCHEDULED: Final = "scheduled"
TRIGGER_CHANGE: Final = "change"
TRIGGER_MANUAL: Final = "manual"

STORE_KEY: Final = f"{DOMAIN}.panel_backups"
STORE_VERSION: Final = 1
DATA_PANEL_BACKUPS: Final = "panel_backups"

# Retention tiers (design note "Panel backups in Panel Assistant", agreed by the
# maintainer on 2026-11-18): every snapshot for a week, then the newest of each
# day for 30 days, of each week for 26 weeks and of each month for 12 months;
# always the newest, and the newest before each of the last five app updates
# (the rollback depth the five kept archives gave before).
_KEEP_ALL: Final = timedelta(days=7)
_KEEP_DAILY: Final = timedelta(days=30)
_KEEP_WEEKLY: Final = timedelta(weeks=26)
_KEEP_MONTHLY: Final = timedelta(days=365)
_KEEP_UPDATE_POINTS: Final = 5
REMOVED_PANEL_DAYS: Final = 30
# Every attempt is logged; 200 is over six months of daily checks.
_LOG_LENGTH: Final = 200

_LEGACY_ARCHIVE = re.compile(
    r"^(?P<entry>[^-./]+)-(?P<stamp>\d{8}T\d{6}Z)-vc(?P<code>\d+|unknown)\.zip\Z"
)
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class PanelBackupInvalidError(Exception):
    """The bytes returned by the panel are not a usable settings backup."""


class PanelBackupNotFoundError(Exception):
    """No such snapshot is held for that panel."""


class PanelBackupPinnedError(Exception):
    """A pending panel reclaim still relies on the snapshot."""


class PanelRawRecoveryUnavailableError(Exception):
    """The exact raw recovery copy is missing or failed verification."""


@dataclass(frozen=True, slots=True)
class ReclaimArtifact:
    id: str
    sha256: str
    size: int

    @property
    def version(self) -> int:
        return int(self.id.split("-")[1][1:])


@dataclass(frozen=True, slots=True)
class ReclaimIntent:
    did: str
    snapshot_id: str
    artifact: ReclaimArtifact


@dataclass(frozen=True, slots=True)
class PanelBackupSnapshot:
    """One kept backup: what it held, and what keeping it cost."""

    id: str
    taken_at: str
    trigger: str
    version_code: int | None
    archive_size: int
    archive_sha256: str
    entries: tuple[dict[str, Any], ...]
    new_bytes: int = 0
    new_entries: list[str] = field(default_factory=list)
    schema: int | None = None
    fingerprint: str | None = None
    profile: str | None = None

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> PanelBackupSnapshot:
        return cls(
            id=record["id"],
            taken_at=record["taken_at"],
            trigger=record["trigger"],
            version_code=record.get("version_code"),
            archive_size=record["archive_size"],
            archive_sha256=record["archive_sha256"],
            entries=tuple(record["entries"]),
            new_bytes=record.get("new_bytes", 0),
            new_entries=list(record.get("new_entries", [])),
            schema=record.get("schema"),
            fingerprint=record.get("fingerprint"),
            profile=record.get("profile"),
        )

    def as_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "taken_at": self.taken_at,
            "trigger": self.trigger,
            "version_code": self.version_code,
            "archive_size": self.archive_size,
            "archive_sha256": self.archive_sha256,
            "entries": list(self.entries),
            "new_bytes": self.new_bytes,
            "new_entries": self.new_entries,
            "schema": self.schema,
            "fingerprint": self.fingerprint,
            "profile": self.profile,
        }


def verify_panel_backup(data: bytes) -> tuple[int, str]:
    """Prove these bytes are a readable panel archive; return entries and digest.

    Existence is not proof: a copy can fail, truncate, or arrive empty while
    still producing a file. Every check here is on the bytes about to be kept,
    before anything upgrades or replaces the app that produced them.
    """
    if not data:
        raise PanelBackupInvalidError
    try:
        with ZipFile(BytesIO(data)) as archive:
            if archive.testzip() is not None:
                raise PanelBackupInvalidError
            names = archive.namelist()
            if (
                not names
                or len(names) > _MAX_ARCHIVE_ENTRIES
                or len(set(names)) != len(names)
                or _MANIFEST_ENTRY not in names
                or not archive.read(_MANIFEST_ENTRY)
            ):
                raise PanelBackupInvalidError
            manifest = json.loads(archive.read(_MANIFEST_ENTRY))
            if not isinstance(manifest, dict):
                raise PanelBackupInvalidError
            state = manifest.get("state")
            if state is not None and (not isinstance(state, dict) or "error" in state):
                # A failed app_state read makes the backup unusable for recovery,
                # even when the surrounding ZIP is valid.
                raise PanelBackupInvalidError
    except (BadZipFile, OSError, ValueError) as err:
        raise PanelBackupInvalidError from err
    return len(names), sha256(data).hexdigest()


def _split(
    data: bytes,
) -> tuple[list[tuple[str, bytes]], int | None, str | None]:
    """The archive's entries in order, its schema and hardware profile; verified."""
    verify_panel_backup(data)
    with ZipFile(BytesIO(data)) as archive:
        entries = [(name, archive.read(name)) for name in archive.namelist()]
        manifest = json.loads(archive.read(_MANIFEST_ENTRY))
    schema = manifest.get("schema")
    owner = manifest.get("owner_profile")
    profile = owner.get("id") if isinstance(owner, dict) else None
    return (
        entries,
        schema if isinstance(schema, int) else None,
        profile if isinstance(profile, str) else None,
    )


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def retained_snapshot_ids(
    snapshots: Iterable[dict[str, Any]], now: datetime
) -> set[str]:
    """Which snapshots the retention tiers keep. Age decides, never size."""
    ordered = [
        record
        for _, record in sorted(
            enumerate(snapshots),
            key=lambda pair: (_parse_time(pair[1]["taken_at"]), pair[0]),
            reverse=True,
        )
    ]
    if not ordered:
        return set()
    kept = {ordered[0]["id"]}
    seen: dict[tuple[str, Any], str] = {}
    for record in ordered:
        at = _parse_time(record["taken_at"])
        age = now - at
        if age < _KEEP_ALL:
            kept.add(record["id"])
            continue
        # Newest first, so the first record of each bucket is its newest.
        for limit, bucket in (
            (_KEEP_DAILY, ("day", at.date())),
            (_KEEP_WEEKLY, ("week", tuple(at.isocalendar())[:2])),
            (_KEEP_MONTHLY, ("month", (at.year, at.month))),
        ):
            if age < limit and bucket not in seen:
                seen[bucket] = record["id"]
                kept.add(record["id"])
    updates = [r for r in ordered if r.get("trigger") == TRIGGER_BEFORE_UPDATE]
    kept.update(record["id"] for record in updates[:_KEEP_UPDATE_POINTS])
    return kept


type _Panels = dict[str, dict[str, Any]]


async def _finish_write[T](job: asyncio.Future[T]) -> T:
    """Keep the store lock until a submitted write settles, even on cancellation."""
    cancellation = None
    while not job.done():
        try:
            await asyncio.wait((job,))
        except asyncio.CancelledError as err:
            cancellation = err
    try:
        return job.result()
    finally:
        if cancellation is not None:
            raise cancellation


def _stage_conditional_backup_index(path: str, data: dict[str, Any]) -> str:
    """Prepare a synced Store envelope beside its current index."""
    _, content = prepare_save_json(data)
    if isinstance(content, str):
        content = content.encode()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with NamedTemporaryFile(
        dir=os.path.dirname(path), prefix=".panel-backup-index-", delete=False
    ) as staged:
        try:
            staged.write(content)
            staged.flush()
            os.fsync(staged.fileno())
        except OSError:
            os.unlink(staged.name)
            raise
        return staged.name


def _finish_conditional_backup_index(staged: str, committed: bool) -> None:
    if not committed:
        with suppress(FileNotFoundError):
            os.unlink(staged)
        return
    directory = os.open(os.path.dirname(staged), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class _BackupIndex(Store[dict[str, Any]]):
    """Require Home Assistant's Store to confirm its atomic write."""

    _confirmed: dict[str, Any] | None = None
    _before_commit: Callable[[], None] | None = None

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        if self._before_commit is None:
            await super()._async_write_data(data)
        else:
            try:
                staged = await self.hass.async_add_executor_job(
                    _stage_conditional_backup_index, self.path, data
                )
            except OSError as err:
                raise WriteError(str(err)) from err
            committed = False
            try:
                self._before_commit()
                os.replace(staged, self.path)
                committed = True
            except OSError as err:
                raise WriteError(str(err)) from err
            finally:
                try:
                    await self.hass.async_add_executor_job(
                        _finish_conditional_backup_index, staged, committed
                    )
                except OSError:
                    if not committed:
                        raise
                    _LOGGER.warning(
                        "Could not finish panel backup index write", exc_info=True
                    )
        self._confirmed = data["data"]

    async def async_save_if_current(
        self, data: dict[str, Any], before_commit: Callable[[], None]
    ) -> None:
        self._before_commit = before_commit
        try:
            await self.async_save(data)
        finally:
            self._before_commit = None

    async def async_save(self, data: dict[str, Any]) -> None:
        if self.hass.state in {CoreState.stopping, CoreState.final_write}:
            raise OSError("Panel backup storage is stopping")
        try:
            await super().async_save(data)
        except WriteError as err:
            # Core 2027.1 (#195133) raises a failed write instead of logging it.
            raise OSError(str(err)) from err
        if self._confirmed is not data:
            raise OSError("Panel backup index write did not complete")


class PanelBackupStore:
    """The one owner of every panel's kept backups.

    Every change (objects written, the index saved, unreferenced objects
    removed) runs under one lock, so a sweep can never remove an object a
    snapshot being added is about to name. Reclaim verifies immutable
    objects outside this lock and rechecks the pin before advancing.
    """

    def __init__(
        self, hass: HomeAssistant, *, configured: Iterable[str] | None = None
    ) -> None:
        self._hass = hass
        self._root = Path(hass.config.path(DOMAIN, "backups"))
        self._objects = self._root / "objects"
        from .panel_backup_recovery import RecoveryCustody

        self.recovery_custody = RecoveryCustody(self._root)
        self._store = _BackupIndex(
            hass, STORE_VERSION, STORE_KEY, private=True, atomic_writes=True
        )
        self._configured = set(configured) if configured is not None else None
        self._panels: _Panels = {}
        self._lock = asyncio.Lock()
        self._recovery_publications: Counter[tuple[str, str]] = Counter()
        #: Called after every saved change, so open views can read it again.
        self.on_change: Callable[[], None] | None = None
        self.on_backup: Callable[[str], None] | None = None
        # Set while Home Assistant's backup copies the store (async_hold).
        self._hold_cancel: CALLBACK_TYPE | None = None

    # --- reading ------------------------------------------------------------

    def snapshots(self, entry_id: str) -> list[PanelBackupSnapshot]:
        """This panel's snapshots, newest first."""
        records = self._panels.get(entry_id, {}).get("snapshots", [])
        # Added in order, so a later record of the same second is the newer.
        return [
            PanelBackupSnapshot.from_record(record)
            for _, record in sorted(
                enumerate(records),
                key=lambda pair: (_parse_time(pair[1]["taken_at"]), pair[0]),
                reverse=True,
            )
        ]

    def log(self, entry_id: str) -> list[dict[str, Any]]:
        """This panel's attempts, newest first."""
        return list(self._panels.get(entry_id, {}).get("log", []))

    def reclaim_intents(self, entry_id: str) -> list[ReclaimIntent]:
        """Pending reclamations from the confirmed index."""
        return [
            ReclaimIntent(
                record["did"],
                record["snapshot_id"],
                ReclaimArtifact(**record["artifact"]),
            )
            for record in self._panels.get(entry_id, {}).get("reclaim", [])
        ]

    def recovery_pinned(self, entry_id: str, digest: str) -> bool:
        """Whether the file is being published or backs an unresolved reclaim."""
        return self._recovery_publications[entry_id, digest] > 0 or any(
            intent.artifact.sha256 == digest
            for intent in self.reclaim_intents(entry_id)
        )

    def reclaim_activity(self, entry_id: str) -> dict[str, Any] | None:
        panel = self._panels.get(entry_id, {})
        activity = panel.get("reclaim_activity")
        if activity is not None and (pending := panel.get("reclaim_holds")):
            hold = next(iter(pending.values()))
            return {**activity, **hold}
        return activity

    def reclaim_attention(self, entry_id: str) -> set[str]:
        return set(self._panels.get(entry_id, {}).get("reclaim_attention", []))

    def reclaim_discovery(self, entry_id: str) -> tuple[str, str] | None:
        record = self._panels.get(entry_id, {}).get("reclaim_discovery")
        if record is None:
            return None
        return record["did"], record["snapshot_id"]

    def panels(self) -> list[str]:
        return list(self._panels)

    def delete_after(self, entry_id: str) -> str | None:
        """When a removed panel's snapshots go; None for a panel still set up."""
        removed_at, _ = self.removed(entry_id)
        if removed_at is None:
            return None
        return _stamp(_parse_time(removed_at) + timedelta(days=REMOVED_PANEL_DAYS))

    def removed(self, entry_id: str) -> tuple[str | None, str | None]:
        """When a removed panel was removed, and its name then; (None, None) if not."""
        panel = self._panels.get(entry_id, {})
        date = panel.get("legacy_removed_at") or panel.get("removed_at")
        return date, panel.get("name")

    def stored_bytes(self, entry_id: str) -> int:
        """Bytes on disk of the entries this panel's snapshots hold, each once."""
        seen: dict[str, int] = {}
        for record in self._panels.get(entry_id, {}).get("snapshots", []):
            for entry in record["entries"]:
                seen[entry["sha256"]] = entry["stored"]
        return sum(seen.values())

    async def async_archive(self, entry_id: str, snapshot_id: str) -> bytes:
        """Rebuild the archive a snapshot holds, each entry re-checked first.

        Under the store's lock, so retention cannot remove an object while it
        is being read.
        """
        async with self._lock:
            record = self._record(entry_id, snapshot_id)
            return await self._hass.async_add_executor_job(
                self._rebuild, record["entries"]
            )

    async def async_reclaim_preview_archive(
        self, entry_id: str, snapshot_id: str
    ) -> bytes:
        """Read immutable settings for preview without blocking the backup hold."""
        record = self._record(entry_id, snapshot_id)
        # Preview is read-only. Pin replacement rechecks the record and bytes.
        return await self._hass.async_add_executor_job(self._rebuild, record["entries"])

    # --- changing -----------------------------------------------------------

    async def async_load(self) -> None:
        """Load the index and maintain legacy archives and retention where possible."""
        configured = self._configured_entries()
        async with self._lock:
            stored = await self._store.async_load() or {}
            self._panels = stored.get("panels", {})
            panels = self._copy_panels()
            try:
                imported = await _finish_write(
                    self._hass.async_add_executor_job(self._read_legacy)
                )
                for entry_id, records in imported.items():
                    panel = self._panel(panels, entry_id)
                    known = {r["id"] for r in panel["snapshots"]}
                    for record, _path in records:
                        if record["id"] not in known:
                            panel["snapshots"].append(record)
                            self._append_log(
                                panel, record["taken_at"], "imported", record["id"]
                            )
                    if entry_id not in configured and (
                        panel.get("removed_at") is None
                        or panel.get("removed_at_discovered")
                    ):
                        newest = max(r["taken_at"] for r, _ in records)
                        panel.setdefault("legacy_removed_at", newest)
                reconciled = await self._async_reconcile_recovery_removals(
                    panels, configured
                )
                if imported or reconciled:
                    await self._async_save(panels)
                    panels = self._copy_panels()
                await self._async_prune_locked(panels)
                # Keep the original archives if any startup index write fails.
                if imported:
                    await _finish_write(
                        self._hass.async_add_executor_job(
                            _remove_files,
                            [p for records in imported.values() for _, p in records],
                        )
                    )
            except OSError as err:
                _LOGGER.warning("Could not maintain panel backups at startup: %s", err)

    async def async_add(
        self,
        entry_id: str,
        data: bytes,
        *,
        trigger: str,
        version_code: int | None = None,
        fingerprint: str | None = None,
        reclaim_did: str | None = None,
        before_save: Callable[[], None] | None = None,
    ) -> PanelBackupSnapshot:
        """Verify one archive and keep what it adds; an unchanged one adds nothing."""
        now = dt_util.utcnow()
        async with self._lock:
            panels = self._copy_panels()
            panel = self._panel(panels, entry_id)
            try:
                written = await _finish_write(
                    self._hass.async_add_executor_job(
                        self._ingest, data, _stamp(now), trigger, version_code
                    )
                )
            except PanelBackupInvalidError:
                self._append_log(panel, _stamp(now), "failed", "unreadable archive")
                await self._async_save(panels, before_save=before_save)
                raise
            record, new_bytes, new_entries = written
            record["fingerprint"] = fingerprint
            newest = self._newest(panel)
            if newest is not None and [
                (e["name"], e["sha256"]) for e in newest["entries"]
            ] == [(e["name"], e["sha256"]) for e in record["entries"]]:
                self._append_log(panel, _stamp(now), "unchanged", newest["id"])
                if reclaim_did is not None:
                    self._set_reclaim_discovery(panel, reclaim_did, newest["id"])
                await self._async_save(panels, before_save=before_save)
                self._wake_after_backup(entry_id)
                return replace(
                    PanelBackupSnapshot.from_record(newest), new_bytes=0, new_entries=[]
                )
            record["new_bytes"] = new_bytes
            record["new_entries"] = new_entries
            panel["snapshots"].append(record)
            self._append_log(panel, record["taken_at"], "stored", record["id"])
            if reclaim_did is not None:
                self._set_reclaim_discovery(panel, reclaim_did, record["id"])
            await self._async_prune_locked(panels, save=True, before_save=before_save)
            self._wake_after_backup(entry_id)
            return PanelBackupSnapshot.from_record(record)

    def _wake_after_backup(self, entry_id: str) -> None:
        if self.on_backup is not None:
            try:
                self.on_backup(entry_id)
            except Exception:
                _LOGGER.debug("Could not schedule backup reclaim", exc_info=True)

    def _set_reclaim_discovery(
        self, panel: dict[str, Any], did: str, snapshot_id: str
    ) -> None:
        panel["reclaim_discovery"] = {"did": did, "snapshot_id": snapshot_id}
        if not panel.get("reclaim_holds"):
            self._reclaim_activity(panel, "pending")

    async def async_finish_reclaim_discovery(
        self,
        entry_id: str,
        discovery: tuple[str, str],
        *,
        unsupported: bool = False,
        empty_inventory: bool = False,
    ) -> None:
        async with self._lock:
            if self.reclaim_discovery(entry_id) != discovery:
                return
            panels = self._copy_panels()
            panel = panels[entry_id]
            panel.pop("reclaim_discovery")
            activity = panel.get("reclaim_activity", {})
            if unsupported:
                self._reclaim_activity(panel, "retained", reason="unsupported")
            elif activity.get("status") == "pending" or (
                empty_inventory
                and not panel.get("reclaim")
                and not panel.get("reclaim_holds")
            ):
                status = "reclaimed" if activity.get("reclaimed_bytes") else "clear"
                self._reclaim_activity(panel, status)
            await self._async_save(panels)

    async def async_keep_reclaim(
        self,
        entry_id: str,
        intent: ReclaimIntent,
        staged: Path,
        *,
        repairing: bool = False,
    ) -> None:
        """Move a verified upload into raw custody before retaining its snapshot."""
        record = self._record(entry_id, intent.snapshot_id)
        artifact = intent.artifact
        await _finish_write(
            self._hass.async_add_executor_job(
                self.recovery_custody.verify_staged,
                staged,
                artifact.sha256,
                artifact.size,
                artifact.version,
            )
        )
        publication = (entry_id, artifact.sha256)
        async with self._lock:
            self._check_reclaim_capture(entry_id, intent, record, repairing=repairing)
            if not repairing and intent in self.reclaim_intents(entry_id):
                return
            self._recovery_publications[publication] += 1
            try:
                destination = await _finish_write(
                    self._hass.async_add_executor_job(
                        self.recovery_custody.publish_file,
                        entry_id,
                        staged,
                        artifact.sha256,
                    )
                )
            except BaseException:
                self._end_recovery_publication(publication)
                raise
        try:
            # A Home Assistant backup can copy the immutable file while fsync
            # completes. Keep it pinned against owner deletion the whole time.
            await _finish_write(
                self._hass.async_add_executor_job(
                    self.recovery_custody.sync_publication, destination
                )
            )
            async with self._lock:
                self._check_reclaim_capture(
                    entry_id, intent, record, repairing=repairing
                )
                intents = self.reclaim_intents(entry_id)
                if repairing or intent in intents:
                    return
                panels = self._copy_panels()
                panel = panels[entry_id]
                panel["reclaim_dispatched"] = _reclaim_dispatches(panel)
                panel["reclaim"] = [asdict(pending) for pending in (*intents, intent)]
                self._reclaim_activity(panel, "pending", digest=artifact.sha256)
                await self._async_save(panels)
        finally:
            self._end_recovery_publication(publication)

    def _end_recovery_publication(self, publication: tuple[str, str]) -> None:
        self._recovery_publications[publication] -= 1
        if not self._recovery_publications[publication]:
            del self._recovery_publications[publication]

    def _check_reclaim_capture(
        self,
        entry_id: str,
        intent: ReclaimIntent,
        record: dict[str, Any],
        *,
        repairing: bool,
    ) -> None:
        if self._record(entry_id, intent.snapshot_id) is not record:
            raise PanelBackupNotFoundError
        if repairing:
            current = intent in self.reclaim_intents(entry_id)
        else:
            current = self.reclaim_discovery(entry_id) == (
                intent.did,
                intent.snapshot_id,
            )
        if not current:
            raise PanelBackupNotFoundError

    async def async_replace_reclaim(
        self,
        entry_id: str,
        previous: ReclaimIntent,
        intent: ReclaimIntent,
        previewed: bytes,
    ) -> None:
        """Exchange pins after verifying the complete replacement recovery point."""
        record = self._record(entry_id, intent.snapshot_id)
        # Verify the immutable data without blocking Home Assistant's backup hold.
        await self._async_verify_raw_reclaim(entry_id, intent)
        archive = await self._async_verify_reclaim_archive(record, intent.did)
        if archive != previewed:
            raise PanelBackupInvalidError
        async with self._lock:
            intents = self.reclaim_intents(entry_id)
            if (
                previous not in intents
                or self.reclaim_discovery(entry_id) != (intent.did, intent.snapshot_id)
                or self._record(entry_id, intent.snapshot_id) is not record
            ):
                raise PanelBackupNotFoundError
            panels = self._copy_panels()
            panel = panels[entry_id]
            panel["reclaim"] = [
                asdict(intent if pending == previous else pending)
                for pending in intents
            ]
            self._reclaim_activity(panel, "pending", digest=intent.artifact.sha256)
            await self._async_save(panels)

    async def async_verify_reclaim(self, entry_id: str, intent: ReclaimIntent) -> bytes:
        """Reopen both points and sync index and settings objects before commit."""
        if intent not in self.reclaim_intents(entry_id):
            raise PanelBackupNotFoundError
        record = self._record(entry_id, intent.snapshot_id)
        await self._async_verify_raw_reclaim(entry_id, intent)
        archive = await self._async_verify_reclaim_archive(record, intent.did)
        async with self._lock:
            if (
                intent not in self.reclaim_intents(entry_id)
                or self._record(entry_id, intent.snapshot_id) is not record
            ):
                raise PanelBackupNotFoundError
            return archive

    async def _async_verify_raw_reclaim(
        self, entry_id: str, intent: ReclaimIntent
    ) -> None:
        from .panel_backup_recovery import RecoveryInvalidError

        artifact = intent.artifact
        try:
            await self._hass.async_add_executor_job(
                self.recovery_custody.verify,
                entry_id,
                artifact.sha256,
                artifact.size,
                artifact.version,
            )
        except (FileNotFoundError, RecoveryInvalidError) as err:
            raise PanelRawRecoveryUnavailableError from err

    async def _async_verify_reclaim_archive(
        self, record: dict[str, Any], did: str
    ) -> bytes:
        """Verify and sync settings referenced by an immutable snapshot record."""
        from .panel_backup_durability import (
            sync_recovery_point,
            verify_recovery_archive,
        )

        def _verify() -> bytes:
            archive = self._rebuild(record["entries"])
            verify_recovery_archive(archive, did)
            sync_recovery_point(
                Path(self._store.path),
                self._objects,
                [entry["sha256"] for entry in record["entries"]],
            )
            return archive

        return await _finish_write(self._hass.async_add_executor_job(_verify))

    async def async_begin_reclaim_commit(
        self, entry_id: str, intent: ReclaimIntent
    ) -> str | None:
        """Pin both copies before sending and return the dispatch group ID."""
        async with self._lock:
            if intent not in self.reclaim_intents(entry_id):
                return None
            panels = self._copy_panels()
            panel = panels[entry_id]
            if panel.get("removed_at") is not None:
                return None
            dispatched = _reclaim_dispatches(panel)
            generation = intent.artifact.id
            group, pending = dispatched.get(generation, (None, 0))
            group = group or uuid4().hex
            dispatched[generation] = (group, pending + 1)
            panel["reclaim_dispatched"] = dispatched
            previous = self._panels
            try:
                await self._async_save(panels)
            except asyncio.CancelledError:
                # A submitted write may complete before propagating cancellation.
                # Keep the lock while restoring the count for the unsent attempt.
                if self._panels is panels:
                    try:
                        await self._async_save(previous)
                    except OSError as err:
                        _LOGGER.warning(
                            "Could not clear an unsent backup reclaim: %s", err
                        )
                raise
            return group

    async def async_abandon_reclaim_commit(
        self, entry_id: str, intent: ReclaimIntent, dispatch_group: str
    ) -> None:
        """Release the reservation for one commit that was never sent."""
        async with self._lock:
            if intent not in self.reclaim_intents(entry_id):
                return
            panels = self._copy_panels()
            if _settle_reclaim_attempt(
                panels[entry_id], intent.artifact.id, dispatch_group
            ):
                await self._async_save(panels)

    async def async_finish_reclaim(
        self,
        entry_id: str,
        intent: ReclaimIntent,
        status: str,
        *,
        reason: str | None = None,
        reclaimed_bytes: int = 0,
    ) -> None:
        """Settle a confirmed result and release the retention pin atomically."""
        async with self._lock:
            if intent not in self.reclaim_intents(entry_id):
                return
            panels = self._copy_panels()
            panel = panels[entry_id]
            generation = intent.artifact.id
            _clear_reclaim_dispatch(panel, generation)
            panel["reclaim"] = [r for r in panel["reclaim"] if r != asdict(intent)]
            panel["reclaim_holds"] = {
                key: hold
                for key, hold in panel.get("reclaim_holds", {}).items()
                if key != generation
            }
            panel["reclaim_attention"] = sorted(
                self.reclaim_attention(entry_id) - {generation}
            )
            if (
                reason == "changed"
                and panel.get("removed_at") is None
                and self.reclaim_discovery(entry_id) is None
            ):
                self._set_reclaim_discovery(panel, intent.did, intent.snapshot_id)
            self._reclaim_activity(
                panel,
                status,
                reason=reason,
                digest=intent.artifact.sha256,
                reclaimed_bytes=reclaimed_bytes,
            )
            await self._async_save(panels)

    async def async_note_reclaim(
        self,
        entry_id: str,
        status: str,
        reason: str,
        *,
        digest: str | None = None,
        generation: str | None = None,
        dispatch_group: str | None = None,
    ) -> None:
        """Record distinct outcomes without flooding the activity log on retry."""
        async with self._lock:
            if entry_id not in self._panels:
                return
            if generation is not None and not any(
                intent.artifact.id == generation
                for intent in self.reclaim_intents(entry_id)
            ):
                return
            panels = self._copy_panels()
            panel = panels[entry_id]
            answered = False
            if dispatch_group is not None and generation is not None:
                answered = _settle_reclaim_attempt(panel, generation, dispatch_group)
                if not answered:
                    return  # The dispatch group already settled.
            if panel.get("removed_at") is not None:
                if answered:
                    await self._async_save(panels)
                return
            changed = (
                self._reclaim_activity(panel, status, reason=reason, digest=digest)
                or answered
            )
            if generation is not None:
                holds = panel.get("reclaim_holds", {})
                hold = {"status": status, "reason": reason, "recovery_digest": digest}
                if holds.get(generation) != hold:
                    panel["reclaim_holds"] = {**holds, generation: hold}
                    changed = True
                if reason == "read-only-storage":
                    attention = self.reclaim_attention(entry_id)
                    if generation not in attention:
                        panel["reclaim_attention"] = sorted(attention | {generation})
                        changed = True
            if changed:
                await self._async_save(
                    panels,
                    best_effort=reason != "read-only-storage",
                )

    def _reclaim_activity(
        self,
        panel: dict[str, Any],
        status: str,
        *,
        reason: str | None = None,
        digest: str | None = None,
        reclaimed_bytes: int = 0,
    ) -> bool:
        previous = panel.get("reclaim_activity", {})
        activity = {
            "status": status,
            "reason": reason,
            "recovery_digest": digest or previous.get("recovery_digest"),
            "reclaimed_bytes": previous.get("reclaimed_bytes", 0) + reclaimed_bytes,
        }
        if activity == previous:
            return False
        panel["reclaim_activity"] = activity
        detail = reason or (str(reclaimed_bytes) if reclaimed_bytes else "")
        self._append_log(panel, _stamp(dt_util.utcnow()), f"reclaim_{status}", detail)
        return True

    async def async_delete(self, entry_id: str, snapshot_id: str) -> None:
        """Delete one snapshot; entries another snapshot holds stay."""
        async with self._lock:
            record = self._record(entry_id, snapshot_id)
            if any(
                intent.snapshot_id == snapshot_id
                for intent in self.reclaim_intents(entry_id)
            ):
                raise PanelBackupPinnedError
            if (discovery := self.reclaim_discovery(entry_id)) and discovery[
                1
            ] == snapshot_id:
                raise PanelBackupPinnedError
            panels = self._copy_panels()
            panel = panels[entry_id]
            panel["snapshots"].remove(record)
            self._append_log(panel, _stamp(dt_util.utcnow()), "deleted", snapshot_id)
            await self._async_prune_locked(panels, save=True)

    async def async_delete_recovery(self, entry_id: str, digest: str) -> None:
        """Delete a raw backup that no pending reclaim needs."""
        from .panel_backup_recovery import RecoveryInvalidError

        async with self._lock:
            if self.recovery_pinned(entry_id, digest):
                raise PanelBackupPinnedError
            try:
                await _finish_write(
                    self._hass.async_add_executor_job(
                        self.recovery_custody.delete_file, entry_id, digest
                    )
                )
            except (FileNotFoundError, RecoveryInvalidError) as err:
                raise PanelBackupNotFoundError from err
            if self.on_change is not None:
                self.on_change()

    async def async_mark_removed(self, entry_id: str, name: str | None = None) -> None:
        """Hold a removed panel's snapshots and recovery files for 30 days."""
        async with self._lock:
            if entry_id not in self._panels and entry_id not in (
                await self._hass.async_add_executor_job(self.recovery_custody.list_all)
            ):
                return
            panels = self._copy_panels()
            panel = self._panel(panels, entry_id)
            if panel.pop("removed_at_discovered", None):
                panel.pop("removed_at", None)
            _mark_removed(panel, _stamp(dt_util.utcnow()))
            panel.pop("legacy_removed_at", None)
            # Its entry is gone, so its name is kept here for the replacement list.
            panel["name"] = name
            await self._async_save(panels)

    async def async_note(self, entry_id: str, event: str, detail: str = "") -> None:
        """Log an attempt that kept nothing (a check, a failure, an inclusion)."""
        async with self._lock:
            panels = self._copy_panels()
            self._append_log(
                self._panel(panels, entry_id), _stamp(dt_util.utcnow()), event, detail
            )
            await self._async_save(panels, best_effort=True)

    async def async_note_all(self, event: str, detail: str = "") -> None:
        """Log one event on every panel the store holds."""
        async with self._lock:
            panels = self._copy_panels()
            at = _stamp(dt_util.utcnow())
            for panel in panels.values():
                self._append_log(panel, at, event, detail)
            await self._async_save(panels, best_effort=True)

    async def async_prune(self) -> None:
        """Apply retention and the removed-panel hold, and sweep loose objects."""
        async with self._lock:
            panels = self._copy_panels()
            await self._async_reconcile_recovery_removals(
                panels, self._configured_entries()
            )
            await self._async_prune_locked(panels, save=True)

    async def async_hold(self, wait: float, limit: float) -> bool:
        """Stop changes to the snapshot store until ``release`` or ``limit`` seconds.

        Waits at most ``wait`` seconds for a change in progress; False if it
        did not finish in time, in which case nothing is held.
        """
        try:
            async with asyncio.timeout(wait):
                await self._lock.acquire()
        except TimeoutError:
            return False
        self._release_hold()

        @callback
        def _limit_reached(_now: datetime) -> None:
            _LOGGER.warning(
                "Home Assistant's backup did not report its end; panel backups go on"
            )
            self.release()

        self._hold_cancel = async_call_later(self._hass, limit, _limit_reached)
        return True

    @callback
    def release(self) -> None:
        """End a hold; a second call, or one with no hold, does nothing."""
        if self._hold_cancel is None:
            return
        self._release_hold()
        self._lock.release()

    def _release_hold(self) -> None:
        if self._hold_cancel is not None:
            self._hold_cancel()
            self._hold_cancel = None

    # --- internals ----------------------------------------------------------

    def _configured_entries(self) -> set[str]:
        if self._configured is not None:
            return self._configured
        return {
            entry.entry_id for entry in self._hass.config_entries.async_entries(DOMAIN)
        }

    async def _async_reconcile_recovery_removals(
        self, panels: _Panels, configured: set[str]
    ) -> bool:
        # A failed index save can leave a removed entry looking live. An older
        # build could also leave raw recovery files without an index record.
        # With no durable removal date, start the hold on discovery.
        tracked = {
            entry_id for entry_id, panel in panels.items() if panel.get("reclaim")
        }
        try:
            recovery = await self._hass.async_add_executor_job(
                self.recovery_custody.list_all
            )
        except OSError as err:
            _LOGGER.warning("Could not discover untracked recovery files: %s", err)
        else:
            tracked.update(recovery)
        changed = False
        for entry_id in tracked - configured:
            panel = self._panel(panels, entry_id)
            if panel.get("removed_at") is None:
                _mark_removed(panel, _stamp(dt_util.utcnow()))
                panel["removed_at_discovered"] = True
                changed = True
        return changed

    def _copy_panels(self) -> _Panels:
        # Changes replace list items and panel fields. Existing records are immutable.
        return {
            entry_id: {
                **panel,
                "snapshots": list(panel["snapshots"]),
                "log": list(panel["log"]),
            }
            for entry_id, panel in self._panels.items()
        }

    async def _async_save(
        self,
        panels: _Panels,
        *,
        best_effort: bool = False,
        before_save: Callable[[], None] | None = None,
    ) -> None:
        async def _commit() -> None:
            if before_save is not None:
                before_save()
            try:
                if before_save is None:
                    await self._store.async_save({"panels": panels})
                else:
                    await self._store.async_save_if_current(
                        {"panels": panels}, before_save
                    )
            except OSError as err:
                if not best_effort:
                    raise
                _LOGGER.warning("Could not save panel backup activity: %s", err)
                return
            self._panels = panels
            if self.on_change is not None:
                self.on_change()

        await _finish_write(
            self._hass.async_create_task(
                _commit(), f"{DOMAIN} backup index write", eager_start=False
            )
        )

    @staticmethod
    def _panel(panels: _Panels, entry_id: str) -> dict[str, Any]:
        return panels.setdefault(
            entry_id, {"snapshots": [], "log": [], "removed_at": None}
        )

    @staticmethod
    def _newest(panel: dict[str, Any]) -> dict[str, Any] | None:
        records = panel["snapshots"]
        if not records:
            return None
        newest: dict[str, Any] = max(
            enumerate(records),
            key=lambda pair: (_parse_time(pair[1]["taken_at"]), pair[0]),
        )[1]
        return newest

    def _record(self, entry_id: str, snapshot_id: str) -> dict[str, Any]:
        for record in self._panels.get(entry_id, {}).get("snapshots", []):
            if record["id"] == snapshot_id:
                found: dict[str, Any] = record
                return found
        raise PanelBackupNotFoundError

    @staticmethod
    def _append_log(panel: dict[str, Any], at: str, event: str, detail: str) -> None:
        panel["log"].insert(0, {"at": at, "event": event, "detail": detail})
        del panel["log"][_LOG_LENGTH:]

    async def _async_prune_locked(
        self,
        panels: _Panels,
        *,
        save: bool = False,
        before_save: Callable[[], None] | None = None,
    ) -> None:
        now = dt_util.utcnow()
        hold = timedelta(days=REMOVED_PANEL_DAYS)
        changed = False
        for entry_id in list(panels):
            panel = panels[entry_id]
            removed_at = panel.get("removed_at")
            intents = panel.get("reclaim", [])
            legacy_removed_at = panel.get("legacy_removed_at")
            if (
                legacy_removed_at is not None
                and now - _parse_time(legacy_removed_at) >= hold
            ):
                # ZIP age measures settings retention, never the raw recovery hold.
                panel.pop("legacy_removed_at")
                changed = True
                if removed_at is None:
                    del panels[entry_id]
                    continue
                pinned = {intent["snapshot_id"] for intent in intents}
                panel["snapshots"] = [
                    record for record in panel["snapshots"] if record["id"] in pinned
                ]
            if removed_at is not None and now - _parse_time(removed_at) >= hold:
                if any(key[0] == entry_id for key in self._recovery_publications):
                    continue
                try:
                    await _finish_write(
                        self._hass.async_add_executor_job(
                            self.recovery_custody.delete_panel_files, entry_id
                        )
                    )
                except OSError as err:
                    _LOGGER.warning(
                        "Could not remove expired recovery files for %s: %s",
                        entry_id,
                        err,
                    )
                    continue
                if panel.get("legacy_removed_at") is None:
                    del panels[entry_id]
                else:
                    # An imported receipt may be dated after the raw discovery.
                    del panel["removed_at"]
                    del panel["removed_at_discovered"]
                    panel.pop("reclaim", None)
                    panel.pop("reclaim_dispatched", None)
                changed = True
                continue
            kept = retained_snapshot_ids(panel["snapshots"], now)
            kept.update(intent["snapshot_id"] for intent in intents)
            if (discovery := panel.get("reclaim_discovery")) is not None:
                kept.add(discovery["snapshot_id"])
            thinned = [r for r in panel["snapshots"] if r["id"] not in kept]
            if thinned:
                panel["snapshots"] = [r for r in panel["snapshots"] if r["id"] in kept]
                for record in thinned:
                    self._append_log(panel, _stamp(now), "thinned", record["id"])
                changed = True
        if changed or save:
            await self._async_save(panels, before_save=before_save)
        referenced = {
            entry["sha256"]
            for panel in panels.values()
            for record in panel["snapshots"]
            for entry in record["entries"]
        }
        try:
            await _finish_write(
                self._hass.async_add_executor_job(self._sweep_objects, referenced)
            )
        except OSError as err:
            _LOGGER.warning("Could not remove unused panel backup objects: %s", err)

    def _object_path(self, digest: str) -> Path:
        return self._objects / digest[:2] / digest

    def _ingest(
        self, data: bytes, taken_at: str, trigger: str, version_code: int | None
    ) -> tuple[dict[str, Any], int, list[str]]:
        """Write the archive's new entries as objects; return the snapshot record."""
        entries, schema, profile = _split(data)
        new_bytes = 0
        new_entries: list[str] = []
        described = []
        for name, body in entries:
            digest = sha256(body).hexdigest()
            path = self._object_path(digest)
            if path.exists():
                stored = path.stat().st_size
            else:
                stored = _write_object(path, zlib.compress(body, 6))
                new_bytes += stored
                new_entries.append(name)
            if _read_object(path) != body:
                path.unlink(missing_ok=True)
                raise PanelBackupInvalidError
            described.append(
                {"name": name, "sha256": digest, "size": len(body), "stored": stored}
            )
        archive_sha = sha256(data).hexdigest()
        record = {
            "id": f"{taken_at.replace('-', '').replace(':', '')}-{archive_sha[:8]}",
            "taken_at": taken_at,
            "trigger": trigger,
            "version_code": version_code,
            "archive_size": len(data),
            "archive_sha256": archive_sha,
            "entries": described,
            "schema": schema,
            "profile": profile,
        }
        return record, new_bytes, new_entries

    def _rebuild(self, entries: list[dict[str, Any]]) -> bytes:
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for entry in entries:
                body = _read_object(self._object_path(entry["sha256"]))
                if sha256(body).hexdigest() != entry["sha256"]:
                    raise PanelBackupInvalidError
                info = ZipInfo(entry["name"], _FIXED_ZIP_TIME)
                info.compress_type = ZIP_DEFLATED
                archive.writestr(info, body)
        return buffer.getvalue()

    def _sweep_objects(self, referenced: set[str]) -> None:
        if not self._objects.is_dir():
            return
        for shard in self._objects.iterdir():
            if not shard.is_dir():
                continue
            for path in shard.iterdir():
                if path.name not in referenced:
                    path.unlink(missing_ok=True)
            if not any(shard.iterdir()):
                shard.rmdir()

    def _read_legacy(self) -> dict[str, list[tuple[dict[str, Any], Path]]]:
        """Take in each whole-archive file whose receipt matches it."""
        imported: dict[str, list[tuple[dict[str, Any], Path]]] = {}
        if not self._root.is_dir():
            return imported
        for path in sorted(self._root.iterdir()):
            match = _LEGACY_ARCHIVE.match(path.name)
            if match is None or not path.is_file():
                continue
            receipt_path = path.with_name(f"{path.name}.json")
            try:
                data = path.read_bytes()
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                # The digest covers the size; a file that is not the one its
                # receipt names is never taken in.
                if receipt.get("sha256") != sha256(data).hexdigest():
                    raise PanelBackupInvalidError
                taken_at = _stamp(_parse_time(receipt["taken_at"]))
                code = match["code"]
                record, _, _ = self._ingest(
                    data,
                    taken_at,
                    TRIGGER_BEFORE_UPDATE,
                    None if code == "unknown" else int(code),
                )
            except OSError, ValueError, KeyError, PanelBackupInvalidError:
                _LOGGER.warning(
                    "Panel backup %s does not match its receipt; it is left as it is",
                    path.name,
                )
                continue
            record["new_bytes"] = 0
            record["new_entries"] = []
            imported.setdefault(match["entry"], []).append((record, path))
        return imported


def _write_object(path: Path, compressed: bytes) -> int:
    # backups/, objects/ and the shard: owner-only, whatever the umask.
    for directory in (path.parent.parent.parent, path.parent.parent, path.parent):
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)
    partial = path.with_name(f".{path.name}.partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(compressed)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)
    return len(compressed)


def _reclaim_dispatches(panel: dict[str, Any]) -> dict[str, tuple[str | None, int]]:
    dispatched = panel.get("reclaim_dispatched")
    if isinstance(dispatched, dict):
        return dict(dispatched)
    if dispatched is None:
        # The oldest writers did not record which intents might have been sent.
        dispatched = [pending["artifact"]["id"] for pending in panel.get("reclaim", [])]
    # Earlier markers represent one or more attempts with no matching callback.
    return {generation: (None, 1) for generation in dispatched}


def _clear_reclaim_dispatch(
    panel: dict[str, Any], generation: str, group: str | None = None
) -> bool:
    dispatched = _reclaim_dispatches(panel)
    if (current := dispatched.get(generation)) is None:
        return False
    current_group, count = current
    if group is not None and group != current_group:
        return False
    if group is not None and count > 1:
        dispatched[generation] = (group, count - 1)
    else:
        del dispatched[generation]
    panel["reclaim_dispatched"] = dispatched
    return True


def _settle_reclaim_attempt(panel: dict[str, Any], generation: str, group: str) -> bool:
    if not _clear_reclaim_dispatch(panel, generation, group):
        return False
    if panel.get("removed_at") is not None and generation not in _reclaim_dispatches(
        panel
    ):
        panel["reclaim"] = [
            pending
            for pending in panel["reclaim"]
            if pending["artifact"]["id"] != generation
        ]
    return True


def _mark_removed(panel: dict[str, Any], marked_at: str) -> None:
    panel["removed_at"] = panel.get("removed_at") or marked_at
    panel.pop("reclaim_discovery", None)
    # Removing the entry ends future retries. A request that might already
    # have left HA still needs both copies until its result or the hold ends.
    dispatched = _reclaim_dispatches(panel)
    unsettled = [
        pending
        for pending in panel.pop("reclaim", [])
        if pending["artifact"]["id"] in dispatched
    ]
    if unsettled:
        panel["reclaim"] = unsettled
    panel.pop("reclaim_holds", None)
    panel.pop("reclaim_attention", None)


def _read_object(path: Path) -> bytes:
    try:
        return zlib.decompress(path.read_bytes())
    except (OSError, zlib.error) as err:
        raise PanelBackupInvalidError from err


def _remove_files(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)
        path.with_name(f"{path.name}.json").unlink(missing_ok=True)


# --- the integration's one store ------------------------------------------------


async def async_setup_panel_backups(hass: HomeAssistant) -> PanelBackupStore:
    """Load the store once, before any panel can be backed up."""
    store = PanelBackupStore(hass)
    await store.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_PANEL_BACKUPS] = store
    from .panel_backup_reclaim import async_wake_reclaim
    from .panel_backup_recovery import PanelRecoveryDownloadView
    from .transport_sessions import async_sidebar_changed

    store.on_change = lambda: async_sidebar_changed(hass, "backups")
    store.on_backup = lambda entry_id: async_wake_reclaim(hass, entry_id)
    if getattr(hass, "http", None) is not None:
        hass.http.register_view(PanelBackupDownloadView(store))
        hass.http.register_view(PanelRecoveryDownloadView(hass, store.recovery_custody))
    return store


def async_get_panel_backups(hass: HomeAssistant) -> PanelBackupStore | None:
    store: PanelBackupStore | None = hass.data.get(DOMAIN, {}).get(DATA_PANEL_BACKUPS)
    return store


async def async_store_panel_backup(
    hass: HomeAssistant,
    entry_id: str,
    version_code: int | None,
    data: bytes,
    *,
    trigger: str = TRIGGER_BEFORE_UPDATE,
    fingerprint: str | None = None,
    reclaim_did: str | None = None,
    before_save: Callable[[], None] | None = None,
) -> PanelBackupSnapshot:
    """Verify one backup and keep it in the panel's store."""
    store = async_get_panel_backups(hass)
    if store is None:
        store = await async_setup_panel_backups(hass)
    return await store.async_add(
        entry_id,
        data,
        trigger=trigger,
        version_code=version_code,
        fingerprint=fingerprint,
        reclaim_did=reclaim_did,
        before_save=before_save,
    )


# --- taking a kept backup away as a file ------------------------------------------


class PanelBackupDownloadView(HomeAssistantView):
    """Give an administrator one kept snapshot as the archive the panel sent."""

    url = "/api/panel_assistant/panel_backups/{entry_id}/{snapshot_id}"
    name = "api:panel_assistant:panel_backups"
    requires_auth = True

    def __init__(self, store: PanelBackupStore) -> None:
        self._store = store

    @require_admin
    async def get(
        self, request: web.Request, entry_id: str, snapshot_id: str
    ) -> web.Response:
        try:
            data = await self._store.async_archive(entry_id, snapshot_id)
        except PanelBackupNotFoundError:
            return web.Response(status=404)
        except PanelBackupInvalidError:
            return web.Response(status=500)
        return web.Response(
            body=data,
            content_type="application/zip",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="panel-backup-{snapshot_id}.zip"'
                ),
                "Cache-Control": "no-store",
            },
        )
