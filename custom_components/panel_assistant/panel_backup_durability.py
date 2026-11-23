"""Persist the settings restore point before a panel gives up local custody."""

import json
import os
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def sync_recovery_point(index: Path, objects: Path, digests: Iterable[str]) -> None:
    """Sync the committed index, objects and directory entries up to the HA config.

    Called under the backup store lock after validating the retained snapshot.
    Repeating this after restart also covers objects written by older releases.
    Any I/O failure prevents the caller from granting permission to reclaim.
    """
    config = index.parent.parent
    directories: set[Path] = set()
    paths = [index, *(objects / digest[:2] / digest for digest in set(digests))]
    for path in paths:
        path.relative_to(config)
        with path.open("rb") as handle:
            os.fsync(handle.fileno())
        parent = path.parent
        while parent != config:
            directories.add(parent)
            parent = parent.parent
    directories.add(config)
    for directory in sorted(
        directories, key=lambda path: len(path.parts), reverse=True
    ):
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def verify_recovery_archive(data: bytes, did: str) -> None:
    """Check current managing-session archive identity and declared restore entries.

    Only this producer's Companion-excluded archive can authorize offload.
    Raw database coverage is checked independently against the recovery object.
    """
    from .panel_backup import PanelBackupInvalidError, verify_panel_backup

    verify_panel_backup(data)
    try:
        with ZipFile(BytesIO(data)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            config = manifest.get("config")
            if (
                manifest.get("kind") != "ha-paneld-backup"
                or manifest.get("discovery_id") != did
                or type(manifest.get("schema")) is not int
                or manifest["schema"] < 1
                or not isinstance(config, dict)
                or not config
                or any(
                    not isinstance(v, (str, int, float, bool)) for v in config.values()
                )
                or "companion" in manifest
            ):
                raise PanelBackupInvalidError
            # RestoreRoutes previews these exact rebuilt bytes using the app's
            # own entry, configuration, entity and profile validators.
            if not isinstance(manifest.get("entity_state"), dict):
                raise PanelBackupInvalidError
    except (KeyError, TypeError, AttributeError, ValueError, BadZipFile) as error:
        raise PanelBackupInvalidError from error
