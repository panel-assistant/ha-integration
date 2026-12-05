"""Keep exact copies of reclaimed SQLite backups for owner recovery."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
from contextlib import closing, suppress
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from typing import TypedDict

from aiohttp import web
from homeassistant.components.http.decorators import require_admin
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import DOMAIN

_ENTRY_ID = re.compile(r"[a-zA-Z0-9_-]+")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_SQLITE_HEADER = b"SQLite format 3\0"


class RecoveryInvalidError(Exception):
    """The recovery identity or its stored SQLite bytes failed verification."""


class RecoveryFile(TypedDict):
    digest: str
    size: int
    stored_at: str


class RecoveryCustody:
    """Raw recovery files under the Home Assistant backup root."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _panel_dir(self, entry_id: str) -> Path:
        return self._root / "recovery" / entry_id

    def _path(self, entry_id: str, digest: str) -> Path:
        if not _ENTRY_ID.fullmatch(entry_id) or not _DIGEST.fullmatch(digest):
            raise RecoveryInvalidError
        return self._panel_dir(entry_id) / f"{digest}.sqlite"

    def delete_file(self, entry_id: str, digest: str) -> None:
        """Delete a recovery file while the backup store holds its lock."""
        path = self._path(entry_id, digest)
        if path.parent.is_symlink() or path.parent.parent.is_symlink():
            raise RecoveryInvalidError
        path.unlink()
        # The file is already gone. Empty-directory cleanup is opportunistic.
        with suppress(OSError):
            if not any(path.parent.iterdir()):
                path.parent.rmdir()

    def delete_panel_files(self, entry_id: str) -> None:
        """Remove recognised recovery files for a panel whose hold expired."""
        if not _ENTRY_ID.fullmatch(entry_id):
            return
        directory = self._panel_dir(entry_id)
        try:
            # Predicates and glob can mask permission failures. Only absence
            # permits expiry to forget the marker when this directory is unreadable.
            if not stat.S_ISDIR(directory.parent.lstat().st_mode) or not stat.S_ISDIR(
                directory.lstat().st_mode
            ):
                return
            for path in directory.iterdir():
                if path.suffix == ".sqlite" and _DIGEST.fullmatch(path.stem):
                    path.unlink(missing_ok=True)
        except FileNotFoundError:
            return
        if not any(directory.iterdir()):
            directory.rmdir()

    def _directories(self, path: Path) -> tuple[Path, ...]:
        return (path.parent, path.parent.parent, self._root, self._root.parent)

    def sync_publication(self, path: Path) -> None:
        """Make the published name durable before setting the reclaim pin."""
        for directory in (*self._directories(path), self._root.parent.parent):
            _sync_directory(directory)

    @staticmethod
    def verify_staged(path: Path, digest: str, size: int, version: int) -> None:
        """Verify and sync a complete upload before it can enter the backup tree."""
        _verify_file(path, digest, size, version, sync=True)

    def publish_file(self, entry_id: str, source: Path, digest: str) -> Path:
        """Move a verified upload into the store while the caller holds its lock."""
        destination = self._path(entry_id, digest)
        for directory in reversed(self._directories(destination)):
            directory.mkdir(mode=0o700, exist_ok=True)
        os.replace(source, destination)
        return destination

    def verify(self, entry_id: str, digest: str, size: int, version: int) -> None:
        """Recheck the exact stored SQLite image before a retry releases custody."""
        path = self._path(entry_id, digest)
        _verify_file(path, digest, size, version, sync=True)
        self.sync_publication(path)

    def verified_path(self, entry_id: str, digest: str) -> Path:
        """Return a verified SQLite file for an administrator download."""
        path = self._path(entry_id, digest)
        _verify_file(path, digest)
        return path

    def list_all(self) -> dict[str, list[RecoveryFile]]:
        """Find recovery files even when the associated snapshot is gone."""
        recovery = self._root / "recovery"
        if not recovery.is_dir() or recovery.is_symlink():
            return {}
        panels: dict[str, list[RecoveryFile]] = {}
        for directory in sorted(recovery.iterdir()):
            if (
                not _ENTRY_ID.fullmatch(directory.name)
                or directory.is_symlink()
                or not directory.is_dir()
            ):
                continue
            files: list[RecoveryFile] = []
            for path in directory.glob("*.sqlite"):
                if not _DIGEST.fullmatch(path.stem):
                    continue
                # One inaccessible file cannot hide other panels' recoveries.
                with suppress(OSError):
                    info = path.stat(follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode):
                        files.append(
                            {
                                "digest": path.stem,
                                "size": info.st_size,
                                "stored_at": datetime.fromtimestamp(
                                    info.st_mtime, UTC
                                ).isoformat(timespec="seconds"),
                            }
                        )
            if files:
                panels[directory.name] = sorted(
                    files, key=lambda item: item["stored_at"], reverse=True
                )
        return panels


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _verify_file(
    path: Path,
    digest: str,
    size: int | None = None,
    version: int | None = None,
    *,
    sync: bool = False,
) -> None:
    with path.open("rb") as handle:
        if (
            size is not None and os.fstat(handle.fileno()).st_size != size
        ) or handle.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
            raise RecoveryInvalidError
        handle.seek(0)
        if file_digest(handle, "sha256").hexdigest() != digest:
            raise RecoveryInvalidError
        if sync:
            os.fsync(handle.fileno())
    try:
        # A recovery object must be usable as a single database file. Check it
        # without applying a journal, looking for a WAL, or modifying the bytes.
        with closing(
            sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
        ) as database:
            database.execute("PRAGMA trusted_schema=OFF")
            if version is not None and database.execute(
                "PRAGMA user_version"
            ).fetchone() != (version,):
                raise RecoveryInvalidError
            if database.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RecoveryInvalidError
    except sqlite3.Error as err:
        raise RecoveryInvalidError from err


class PanelRecoveryDownloadView(HomeAssistantView):
    """Give an administrator the exact SQLite file kept for a panel."""

    url = f"/api/{DOMAIN}/panel_backups/{{entry_id}}/recovery/{{digest}}"
    name = f"api:{DOMAIN}:panel_backup_recovery"
    requires_auth = True

    def __init__(self, hass: HomeAssistant, custody: RecoveryCustody) -> None:
        self._hass = hass
        self._custody = custody

    @require_admin
    async def get(
        self, request: web.Request, entry_id: str, digest: str
    ) -> web.StreamResponse:
        if not _ENTRY_ID.fullmatch(entry_id) or not _DIGEST.fullmatch(digest):
            return web.Response(status=404)
        try:
            path = await self._hass.async_add_executor_job(
                self._custody.verified_path, entry_id, digest
            )
        except FileNotFoundError:
            return web.Response(status=404)
        except OSError, RecoveryInvalidError:
            return web.Response(status=500)
        return web.FileResponse(
            path,
            headers={
                "Content-Type": "application/vnd.sqlite3",
                "Content-Disposition": (
                    f'attachment; filename="panel-recovery-{digest}.sqlite"'
                ),
                "Cache-Control": "no-store",
            },
        )
