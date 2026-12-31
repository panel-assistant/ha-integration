"""What a kept panel backup must be, shared by its store, proof and reclaim."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

# The panel's archive is one manifest plus a small, deliberately bounded set of
# file-backed payloads. The app writes at most PanelBackup.MAX_ARCHIVE_ENTRIES
# (9: manifest, entity filter and overrides, profiles, app state, three
# Companion files, imported wake words); this is the same contract, read back.
_MANIFEST_ENTRY = "manifest.json"
_MAX_ARCHIVE_ENTRIES = 9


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
