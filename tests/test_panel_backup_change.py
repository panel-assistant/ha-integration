"""A panel is backed up when what a restore would put back changes.

The panel reports a fingerprint of that content on its status. Panel Assistant
takes a backup once a new fingerprint has been seen on two reads in a row, at
most once an hour, and a check that finds nothing changed moves no bytes.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import panel_backup_sweep
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_CHANGE,
    TRIGGER_SCHEDULED,
    async_setup_panel_backups,
)
from custom_components.panel_assistant.panel_backup_sweep import (
    PanelBackupChangeWatch,
    async_sweep_panel_backups,
)
from custom_components.panel_assistant.status import parse_status_response

from .test_panel_backup_store import _archive

A = "a" * 64
B = "b" * 64


def _status(fingerprint: object) -> str:
    return (
        '{"warnings":[],"capabilities":[],"backup":'
        + (
            '{"fingerprint":"' + fingerprint + '"}'
            if isinstance(fingerprint, str)
            else "7"
        )
        + "}"
    )


def test_the_status_carries_the_backup_fingerprint() -> None:
    assert parse_status_response(_status(A)).backup_fingerprint == A
    # A value that is not a digest is no fingerprint; the rest of the status stands.
    assert parse_status_response(_status("not-hex")).backup_fingerprint is None
    assert parse_status_response(_status(7)).backup_fingerprint is None
    assert (
        parse_status_response('{"warnings":[],"capabilities":[]}').backup_fingerprint
        is None
    )


async def _watch(
    hass: HomeAssistant, fingerprint: str = A
) -> tuple[PanelBackupChangeWatch, AsyncMock]:
    store = await async_setup_panel_backups(hass)
    backup = AsyncMock(return_value=(_archive(fingerprint[:1]), fingerprint))
    watch = PanelBackupChangeWatch(hass, "panel", backup, lambda: 2650)
    assert store is not None
    return watch, backup


async def test_a_new_fingerprint_seen_twice_takes_one_backup(
    hass: HomeAssistant,
) -> None:
    watch, backup = await _watch(hass)
    watch.observe(A)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert backup.await_count == 0  # once could be a read in the middle of an edit

    watch.observe(A)
    await hass.async_block_till_done(wait_background_tasks=True)
    watch.observe(A)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert backup.await_count == 1
    store = panel_backup_sweep.async_get_panel_backups(hass)
    assert store is not None
    snapshot = store.snapshots("panel")[0]
    assert (snapshot.trigger, snapshot.fingerprint, snapshot.version_code) == (
        TRIGGER_CHANGE,
        A,
        2650,
    )


async def test_changes_are_backed_up_at_most_once_an_hour(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    watch, backup = await _watch(hass)
    for _ in range(2):
        watch.observe(A)
        await hass.async_block_till_done(wait_background_tasks=True)
    backup.return_value = (_archive("b"), B)

    freezer.tick(timedelta(minutes=59))
    for _ in range(2):
        watch.observe(B)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert backup.await_count == 1

    freezer.tick(timedelta(minutes=2))
    watch.observe(B)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert backup.await_count == 2


async def test_no_fingerprint_takes_no_backup(hass: HomeAssistant) -> None:
    watch, backup = await _watch(hass)
    for _ in range(3):
        watch.observe(None)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert backup.await_count == 0


async def test_the_sweep_moves_no_bytes_for_an_unchanged_panel(
    hass: HomeAssistant,
) -> None:
    store = await async_setup_panel_backups(hass)
    await store.async_add(
        "panel", _archive("1"), trigger=TRIGGER_SCHEDULED, fingerprint=A
    )
    backup = AsyncMock()
    target = SimpleNamespace(entry_id="panel", backup=backup, code=1, fingerprint=A)

    with patch.object(panel_backup_sweep, "_sweep_targets", return_value=[target]):
        await async_sweep_panel_backups(hass)

    backup.assert_not_awaited()
    assert store.log("panel")[0]["event"] == "unchanged"
    assert len(store.snapshots("panel")) == 1


@pytest.mark.parametrize(
    "first",
    [
        "interrupted",
        "legacy",
        "legacy-interrupted",
        "legacy-ambiguous",
        "legacy-no-fingerprint",
        "legacy-running",
        "legacy-postflight",
        "legacy-unknown-custody",
        "legacy-turnover-before",
        "legacy-turnover-after",
        "custody-unavailable",
        "offline",
        "ready",
        "failed",
    ],
)
async def test_a_set_up_panel_is_backed_up_when_its_fingerprint_changes(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_ws_client: Any,
    hass_client: Any,
    hass_read_only_access_token: str,
    first: str,
) -> None:
    from dataclasses import replace

    from custom_components.panel_assistant.coordinator import PanelSnapshot

    from .test_session_update import NEW, OLD, FakePanel
    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id)
    await _set_up(hass, entry, CURRENT)
    store = panel_backup_sweep.async_get_panel_backups(hass)
    assert store is not None
    await store.async_add(
        entry.entry_id, _archive("a"), trigger=TRIGGER_SCHEDULED, fingerprint=A
    )
    panel = FakePanel(hass, hass_ws_client, hass_client, hass_read_only_access_token)
    panel.backup = _archive("b")
    panel.backup_fingerprint = B
    panel.status = {**panel.status, "backup": {"fingerprint": B}}
    status = parse_status_response(_status(B))
    version_code = 2706 if first.startswith("legacy") else 2650

    async def poll_twice() -> None:
        for _ in range(2):
            entry.runtime_data.coordinator.async_set_updated_data(
                PanelSnapshot(
                    health=replace(CURRENT, version_code=version_code),
                    status=status,
                    status_error=None,
                )
            )
            await hass.async_block_till_done(wait_background_tasks=True)

    async def refuse(_args: Any) -> list[tuple[str, str, dict[str, str] | None]]:
        if first.startswith("legacy"):
            return [("refused", "unknown_command", None)]
        if first == "failed":
            return [("refused", "failed", {"error": "backup-capture-failed"})]
        error = (
            "restore-custody-unavailable"
            if first == "custody-unavailable"
            else "restore-interrupted"
        )
        return [("refused", "failed", {"error": error})]

    successor = FakePanel(
        hass, hass_ws_client, hass_client, hass_read_only_access_token
    )
    successor.backup = panel.backup
    successor.backup_fingerprint = B
    http = AsyncMock(return_value=_archive("wrong"))
    with patch.object(HaPaneldClient, "async_backup_panel", http):
        if first == "offline":
            await poll_twice()
            assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [A]
        await panel.connect(
            ("1.1.0", "1.1.0", 2706) if first.startswith("legacy") else OLD
        )
        successor_connected = False
        try:
            if first.startswith("legacy-turnover"):
                successor.http = panel.http
                replacement_socket = await hass_ws_client(
                    hass, hass_read_only_access_token
                )
                panel.answers["backup.automatic"] = refuse
                reads = 0
                at_turnover = asyncio.Event()
                turned_over = asyncio.Event()

                async def install_status(_args: Any) -> list[Any]:
                    nonlocal reads
                    reads += 1
                    if reads == (1 if first.endswith("before") else 2):
                        at_turnover.set()
                        await turned_over.wait()
                    return [("applied", None, dict(panel.install))]

                panel.answers["install.status"] = install_status
                with patch.object(
                    successor, "_ws_client", AsyncMock(return_value=replacement_socket)
                ):
                    polls = asyncio.create_task(poll_twice())
                    try:
                        async with asyncio.timeout(5):
                            await at_turnover.wait()
                            await successor.connect(NEW)
                            successor_connected = True
                    finally:
                        turned_over.set()
                        await polls
                assert ("backup" in panel.ops) == first.endswith("after")
                assert "backup" not in successor.ops
                assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [A]
                await poll_twice()
                assert "backup.automatic" in successor.ops
                assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [
                    B,
                    A,
                ]
                http.assert_not_awaited()
                return

            if first.startswith("legacy"):
                panel.answers["backup.automatic"] = refuse
                if first == "legacy-interrupted":
                    panel.install = {
                        "running": False,
                        "component": "Restore",
                        "result": {"status": "partial", "interrupted": True},
                    }
                elif first == "legacy-ambiguous":
                    panel.install = {"component": "Restore"}
                elif first == "legacy-no-fingerprint":
                    panel.status = {**panel.status, "backup": {"fingerprint": "bad"}}
                elif first == "legacy-running":
                    panel.install = {"running": True, "component": "Restore"}
                elif first == "legacy-unknown-custody":
                    panel.install = {
                        "running": False,
                        "component": "",
                        "restore_interrupted": None,
                    }
                elif first == "legacy-postflight":
                    status_reads = 0

                    async def uncertain_after_capture(_args: Any) -> list[Any]:
                        nonlocal status_reads
                        status_reads += 1
                        status = (
                            dict(panel.install)
                            if status_reads == 1
                            else {"component": "Restore"}
                        )
                        return [("applied", None, status)]

                    panel.answers["install.status"] = uncertain_after_capture
                if first != "legacy":
                    await poll_twice()
                    assert ("backup" in panel.ops) == (first == "legacy-postflight")
                    assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [
                        A
                    ]
                    if first == "legacy-interrupted":
                        panel.install = {"running": False, "component": "Backup"}
                        await poll_twice()
                        assert "backup" not in panel.ops
                    if first == "legacy-postflight":
                        del panel.answers["install.status"]
                    panel.status = {**panel.status, "backup": {"fingerprint": B}}
                    panel.install = {
                        "running": False,
                        "component": "Restore",
                        "result": {"status": "succeeded"},
                    }
            if first in ("interrupted", "custody-unavailable", "failed"):
                panel.answers["backup.automatic"] = refuse
                await poll_twice()
                assert "backup.automatic" in panel.ops
                assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [A]
                failures = [
                    event["event"]
                    for event in store.log(entry.entry_id)
                    if event["event"] == "failed"
                ]
                assert failures == (["failed"] if first == "failed" else [])
                del panel.answers["backup.automatic"]

            await poll_twice()
            assert "backup.automatic" in panel.ops
            assert ("backup" in panel.ops) == first.startswith("legacy")
            assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [B, A]
            snapshot = store.snapshots(entry.entry_id)[0]
            assert (snapshot.trigger, snapshot.version_code) == (
                TRIGGER_CHANGE,
                version_code,
            )
            http.assert_not_awaited()
        finally:
            if successor_connected:
                await successor.close()
            await panel.close()
