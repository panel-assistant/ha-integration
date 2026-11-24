"""Recovery custody preserves a usable, exact copy of the panel database."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.panel_backup_recovery import (
    PanelRecoveryDownloadView,
    RecoveryCustody,
    RecoveryInvalidError,
)


@pytest.fixture
def recovery_db(tmp_path: Path) -> Path:
    path = tmp_path / "panel.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version=7")
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO settings VALUES ('layout', 'original')")
    return path


def _keep_file(
    custody: RecoveryCustody, source: Path, digest: str, size: int, version: int
) -> None:
    staged = source.with_suffix(".partial")
    try:
        staged.write_bytes(source.read_bytes())
        custody.verify_staged(staged, digest, size, version)
        destination = custody.publish_file("panel", staged, digest)
        custody.sync_publication(destination)
    finally:
        staged.unlink(missing_ok=True)


@pytest.mark.parametrize(
    "fault", ["wrong_digest", "wrong_size", "wrong_version", "truncated"]
)
def test_custody_refuses_an_unverified_database(
    tmp_path: Path, recovery_db: Path, fault: str
) -> None:
    root = tmp_path / "panel_assistant" / "backups"
    custody = RecoveryCustody(root)
    sent = recovery_db.read_bytes()
    if fault == "truncated":
        sent = sent[:4096]
        recovery_db.write_bytes(sent)
    digest = "0" * 64 if fault == "wrong_digest" else sha256(sent).hexdigest()
    size = 1 if fault == "wrong_size" else len(sent)
    version = 8 if fault == "wrong_version" else 7

    with pytest.raises(RecoveryInvalidError):
        _keep_file(custody, recovery_db, digest, size, version)
    assert custody.list_all() == {}
    assert not list(root.rglob("*.partial"))


def test_retry_recovers_a_failed_publication(
    tmp_path: Path, recovery_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "panel_assistant" / "backups"
    sent = recovery_db.read_bytes()
    digest = sha256(sent).hexdigest()
    custody = RecoveryCustody(root)

    def disk_failure(_source: Path, _target: Path) -> None:
        raise OSError("write failed")

    with monkeypatch.context() as patches:
        patches.setattr(
            "custom_components.panel_assistant.panel_backup_recovery.os.replace",
            disk_failure,
        )
        with pytest.raises(OSError, match="write failed"):
            _keep_file(custody, recovery_db, digest, len(sent), 7)
        with pytest.raises(FileNotFoundError):
            custody.verified_path("panel", digest)

    _keep_file(custody, recovery_db, digest, len(sent), 7)
    assert RecoveryCustody(root).verified_path("panel", digest).read_bytes() == sent
    assert list((root / "recovery" / "panel").iterdir()) == [
        root / "recovery" / "panel" / f"{digest}.sqlite"
    ]


def test_directory_sync_failure_does_not_confirm_custody(
    tmp_path: Path, recovery_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "panel_assistant" / "backups"
    sent = recovery_db.read_bytes()
    digest = sha256(sent).hexdigest()
    custody = RecoveryCustody(root)
    sync = os.fsync

    def disk_failure(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError("directory sync failed")
        sync(descriptor)

    with monkeypatch.context() as patches:
        patches.setattr(
            "custom_components.panel_assistant.panel_backup_recovery.os.fsync",
            disk_failure,
        )
        with pytest.raises(OSError, match="directory sync failed"):
            _keep_file(custody, recovery_db, digest, len(sent), 7)

    _keep_file(custody, recovery_db, digest, len(sent), 7)
    RecoveryCustody(root).verify("panel", digest, len(sent), 7)


async def test_administrator_downloads_exact_recovery_after_store_restart(
    hass: HomeAssistant,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_access_token: str,
    recovery_db: Path,
) -> None:
    assert await async_setup_component(hass, "http", {})
    sent = await hass.async_add_executor_job(recovery_db.read_bytes)
    digest = sha256(sent).hexdigest()
    root = Path(hass.config.path("panel_assistant", "backups"))
    custody = RecoveryCustody(root)
    await hass.async_add_executor_job(
        _keep_file, custody, recovery_db, digest, len(sent), 7
    )
    reloaded = RecoveryCustody(root)
    listed = await hass.async_add_executor_job(reloaded.list_all)
    assert list(listed) == ["panel"]
    assert len(listed["panel"]) == 1
    assert listed["panel"][0]["digest"] == digest
    assert listed["panel"][0]["size"] == len(sent)
    hass.http.register_view(PanelRecoveryDownloadView(hass, RecoveryCustody(root)))
    url = f"/api/panel_assistant/panel_backups/panel/recovery/{digest}"

    client = await hass_client()
    response = await client.get(url)
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert digest in response.headers["Content-Disposition"]
    assert await response.read() == sent
    assert (await client.get(url.replace("/panel/", "/other/"))).status == 404
    assert (await (await hass_client_no_auth()).get(url)).status == 401
    reader = await hass_client(hass_read_only_access_token)
    assert (await reader.get(url)).status == 401

    path = root / "recovery" / "panel" / f"{digest}.sqlite"
    await hass.async_add_executor_job(path.write_bytes, sent[:-1] + b"x")
    with pytest.raises(RecoveryInvalidError):
        await hass.async_add_executor_job(
            reloaded.verify, "panel", digest, len(sent), 7
        )
    assert (await client.get(url)).status == 500
