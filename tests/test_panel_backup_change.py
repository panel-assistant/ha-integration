"""A panel is backed up when what a restore would put back changes.

The panel reports a fingerprint of that content on its status. Panel Assistant
takes a backup once a new fingerprint has been seen on two reads in a row, at
most once an hour, and a check that finds nothing changed moves no bytes.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import panel_backup_sweep
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    parse_panel_install_status,
)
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
COMPLETED = parse_panel_install_status(
    b'{"running":false,"component":"Restore","result":{"status":"succeeded"}}'
)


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
    watch = PanelBackupChangeWatch(
        hass, "panel", backup, lambda: 2650, AsyncMock(return_value=COMPLETED)
    )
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


async def test_a_set_up_panel_is_backed_up_when_its_fingerprint_changes(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """Through the entry's own coordinator, not the watch alone."""
    from dataclasses import replace

    from custom_components.panel_assistant.coordinator import PanelSnapshot
    from custom_components.panel_assistant.session_carrier import SessionFirst

    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id)
    await _set_up(hass, entry, CURRENT)
    coordinator = entry.runtime_data.coordinator
    status = parse_status_response(_status(A))
    taken = AsyncMock(return_value=(_archive("x"), A))

    with (
        patch.object(
            HaPaneldClient,
            "async_get_panel_install_status",
            AsyncMock(return_value=COMPLETED),
        ),
        patch.object(SessionFirst, "async_backup_with_fingerprint", taken),
    ):
        for _ in range(2):
            coordinator.async_set_updated_data(
                PanelSnapshot(
                    health=replace(CURRENT, version_code=2650),
                    status=status,
                    status_error=None,
                )
            )
            await hass.async_block_till_done(wait_background_tasks=True)

    store = panel_backup_sweep.async_get_panel_backups(hass)
    assert store is not None
    snapshot = store.snapshots(entry.entry_id)[0]
    assert (snapshot.trigger, snapshot.fingerprint, snapshot.version_code) == (
        TRIGGER_CHANGE,
        A,
        2650,
    )
    taken.assert_awaited_once()


@pytest.mark.parametrize(
    ("interrupted", "during_capture"),
    [
        pytest.param(
            b'{"running":false,"component":"Restore","result":{"interrupted":true}}',
            False,
            id="legacy",
        ),
        pytest.param(
            b'{"running":true,"component":"Backup","restore_interrupted":true}',
            False,
            id="another-operation",
        ),
        pytest.param(
            b'{"running":false,"component":"Backup","restore_interrupted":true}',
            True,
            id="during-capture",
        ),
    ],
)
async def test_an_interrupted_restore_cannot_become_the_newest_change_backup(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    interrupted: bytes,
    during_capture: bool,
) -> None:
    from custom_components.panel_assistant.coordinator import PanelSnapshot
    from custom_components.panel_assistant.session_carrier import SessionFirst

    from .test_upgrade_repairs import CURRENT, _entry, _set_up

    entry = _entry(hass, hass_read_only_user.id)
    await _set_up(hass, entry, CURRENT)
    coordinator = entry.runtime_data.coordinator
    store = panel_backup_sweep.async_get_panel_backups(hass)
    assert store is not None
    await store.async_add(
        entry.entry_id, _archive("a"), trigger=TRIGGER_SCHEDULED, fingerprint=A
    )
    taken = AsyncMock(return_value=(_archive("b"), B))
    interruption = parse_panel_install_status(interrupted)
    operation = AsyncMock(return_value=interruption)
    if during_capture:
        operation.side_effect = [COMPLETED, interruption, COMPLETED, COMPLETED]

    async def poll() -> None:
        coordinator.async_set_updated_data(
            PanelSnapshot(
                health=CURRENT,
                status=parse_status_response(_status(B)),
                status_error=None,
            )
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    with (
        patch.object(HaPaneldClient, "async_get_panel_install_status", operation),
        patch.object(SessionFirst, "async_backup_with_fingerprint", taken),
    ):
        await poll()
        await poll()
        assert taken.await_count == int(during_capture)
        assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [A]

        operation.return_value = COMPLETED
        await poll()
        await poll()
        assert taken.await_count == int(during_capture) + 1
        assert [s.fingerprint for s in store.snapshots(entry.entry_id)] == [B, A]
