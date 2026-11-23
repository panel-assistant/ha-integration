"""Keep exact copies of reclaimed SQLite backups for owner recovery."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
from contextlib import closing
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile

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


class RecoveryCustody:
    """Raw recovery files under the HA backup root, outside snapshot retention."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, entry_id: str, digest: str) -> Path:
        if not _ENTRY_ID.fullmatch(entry_id) or not _DIGEST.fullmatch(digest):
            raise RecoveryInvalidError
        return self._root / "recovery" / entry_id / f"{digest}.sqlite"

    def _directories(self, path: Path) -> tuple[Path, ...]:
        return (path.parent, path.parent.parent, self._root, self._root.parent)

    def _sync_publication(self, path: Path) -> None:
        for directory in (*self._directories(path), self._root.parent.parent):
            _sync_directory(directory)

    def keep_file(
        self, entry_id: str, source: Path, digest: str, size: int, version: int
    ) -> None:
        """Publish a verified, durable, byte-identical SQLite file."""
        destination = self._path(entry_id, digest)
        # Include every directory in the durability barrier: this may be the
        # first backup under the integration's /config directory.
        for directory in reversed(self._directories(destination)):
            directory.mkdir(mode=0o700, exist_ok=True)

        temporary = None
        try:
            with (
                source.open("rb") as original,
                NamedTemporaryFile(
                    dir=destination.parent, suffix=".partial", delete=False
                ) as handle,
            ):
                temporary = Path(handle.name)
                copyfileobj(original, handle)
                handle.flush()
                os.fsync(handle.fileno())
            _verify_file(temporary, digest, size, version)
            os.replace(temporary, destination)
            self._sync_publication(destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def verify(self, entry_id: str, digest: str, size: int, version: int) -> None:
        """Recheck the exact stored SQLite image before a retry releases custody."""
        path = self._path(entry_id, digest)
        _verify_file(path, digest, size, version, sync=True)
        self._sync_publication(path)

    def verified_path(self, entry_id: str, digest: str) -> Path:
        """Return a verified SQLite file for an administrator download."""
        path = self._path(entry_id, digest)
        _verify_file(path, digest)
        return path

    def list_all(self) -> dict[str, list[dict[str, str | int]]]:
        """Find recovery files even when the associated snapshot is gone."""
        recovery = self._root / "recovery"
        if not recovery.is_dir():
            return {}
        panels: dict[str, list[dict[str, str | int]]] = {}
        for directory in sorted(recovery.iterdir()):
            if not _ENTRY_ID.fullmatch(directory.name) or not directory.is_dir():
                continue
            files: list[dict[str, str | int]] = []
            for path in directory.glob("*.sqlite"):
                if not _DIGEST.fullmatch(path.stem):
                    continue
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
                    files, key=lambda item: str(item["stored_at"]), reverse=True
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
