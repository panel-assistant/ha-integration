"""Conserve selected archive custody through real Core removal and disk faults."""

import asyncio
import builtins
import copy
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import (
    entity_filter_retirement,
    entity_filter_seed_schema,
)
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_rework import (
    _fail_file_write,
    _named_dashboard,
    _named_edit,
)
from tests.test_entity_filter_retired import PATH, Retired, _yes
from tests.test_entity_filter_retired import hass_storage as hass_storage
from tests.test_entity_filter_retired import retired as retired


async def _remove(retired: Retired, **changes: Any) -> dict[str, Any]:
    fields = {
        "retired_snapshot": entity_filter_retirement.retired_snapshot(retired.archive),
        "actor_id": "removing-admin",
        "authorize": _yes,
    } | changes
    dashboard = fields.pop("dashboard", PATH)
    incarnation = fields.pop("retired_incarnation", retired.archive["incarnation"])
    return await retired.service.retirement.async_remove_retired(
        dashboard, incarnation, **fields
    )


def _path(retired: Retired, key: str) -> Path:
    return Path(Store[Any](retired.hass, 1, key).path)


def _archive_path(retired: Retired) -> Path:
    return _path(
        retired,
        f"{documents.storage_key(PATH)}.retired.{retired.archive['incarnation']}",
    )


async def _bytes(retired: Retired, path: Path) -> bytes:
    return await retired.hass.async_add_executor_job(path.read_bytes)


async def _exists(retired: Retired, path: Path) -> bool:
    return await retired.hass.async_add_executor_job(path.exists)


async def _index(retired: Retired) -> dict[str, Any]:
    return json.loads(await _bytes(retired, _path(retired, documents.INDEX_KEY)))[
        "data"
    ]


async def _reload(retired: Retired) -> None:
    replacement = documents.EntityFilterDocuments(retired.hass)
    await replacement.async_load()
    retired.service.async_stop()
    retired.hass.data[documents.DOMAIN][documents.DATA_DOCUMENTS] = replacement
    retired.service = replacement


def _fail_unlink(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    unlink = storage.os.unlink

    def denied(filename: Any, *args: Any, **kwargs: Any) -> None:
        if str(filename) == str(path):
            raise PermissionError("controlled selected archive unlink failure")
        unlink(filename, *args, **kwargs)

    monkeypatch.setattr(storage.os, "unlink", denied)


async def _pending(retired: Retired) -> dict[str, Any]:
    index = await _index(retired)
    row = next(
        row
        for row in index["retired"]
        if row["incarnation"] == retired.archive["incarnation"]
    )
    assert row["removal"]["snapshot"] == entity_filter_retirement.retired_snapshot(
        retired.archive
    )
    assert row["removal"]["actor"] == "removing-admin"
    assert row["removal"]["at"]
    return row


async def test_remove_exact_archive_preserves_other_archive_active_and_index(
    retired: Retired,
) -> None:
    other = "dashboard-retained-archive"
    created = await _named_dashboard(
        retired.hass,
        retired.client,
        retired.service,
        other,
        retired.archive["static"][0],
    )
    await retired.service.async_refresh()
    await _named_edit(retired.client, other, retired.archive["static"][0], "pinned")
    await _dashboard(retired.client, "delete", dashboard_id=created["id"])
    await retired.service.async_refresh()
    before = await _index(retired)
    other_row = next(row for row in before["retired"] if row["dashboard"] == other)
    other_path = _path(retired, other_row["storage_key"])
    other_bytes = await _bytes(retired, other_path)
    active = _path(retired, documents.storage_key(PATH))
    active_bytes = await _bytes(retired, active)
    current = await retired.service.async_get_document(PATH)

    assert await _remove(retired) == {
        "dashboard": PATH,
        "retired_incarnation": retired.archive["incarnation"],
        "removed": True,
    }
    assert not await _exists(retired, _archive_path(retired))
    expected = copy.deepcopy(before)
    expected["retired"] = [
        row
        for row in expected["retired"]
        if row["incarnation"] != retired.archive["incarnation"]
    ]
    assert await _index(retired) == expected
    assert await _bytes(retired, other_path) == other_bytes
    assert await _bytes(retired, active) == active_bytes
    assert await retired.service.async_get_document(PATH) == current
    await _reload(retired)
    async with retired.service.lock:
        rows = await retired.service.retirement.async_list_retired()
        assert [row["incarnation"] for row in rows] == [other_row["incarnation"]]
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="retired_not_found"
        ):
            await retired.service.retirement.async_get_retired(
                PATH, retired.archive["incarnation"]
            )
    assert await retired.service.async_get_document(PATH) == {
        **current,
        "analysis_available": False,
    }


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"retired_snapshot": "0" * 64}, "snapshot_changed"),
        ({"retired_incarnation": "0" * 32}, "retired_not_found"),
        ({"dashboard": "../foreign"}, "invalid_edit"),
    ],
)
async def test_remove_refuses_unselected_archive_without_disk_changes(
    retired: Retired, changes: dict[str, Any], error: str
) -> None:
    paths = [
        _archive_path(retired),
        _path(retired, documents.INDEX_KEY),
        _path(retired, documents.storage_key(PATH)),
    ]
    before = [await _bytes(retired, path) for path in paths]
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match=error):
        await _remove(retired, **changes)
    assert [await _bytes(retired, path) for path in paths] == before


@pytest.mark.parametrize("fault", ["foreign_locator", "malformed_marker"])
async def test_invalid_persisted_removal_custody_never_touches_foreign_file(
    retired: Retired, fault: str
) -> None:
    index = Store[Any](retired.hass, 1, documents.INDEX_KEY)
    data = await _index(retired)
    row = next(
        row
        for row in data["retired"]
        if row["incarnation"] == retired.archive["incarnation"]
    )
    active = _path(retired, documents.storage_key(PATH))
    active_bytes = await _bytes(retired, active)
    archive_bytes = await _bytes(retired, _archive_path(retired))
    if fault == "foreign_locator":
        row["storage_key"] = documents.storage_key(PATH)
    else:
        row["removal"] = {"snapshot": "0" * 64, "actor": [], "at": "invalid"}
    await index.async_save(data)
    await _reload(retired)
    before_index = await _bytes(retired, _path(retired, documents.INDEX_KEY))
    # Reload quarantines malformed marker data; a forged locator is rejected
    # when selected. Both paths must conserve the same physical files.
    error = "storage_error" if fault == "malformed_marker" else "invalid_document"
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match=error):
        await _remove(retired)
    assert await _bytes(retired, active) == active_bytes
    assert await _bytes(retired, _archive_path(retired)) == archive_bytes
    assert await _bytes(retired, _path(retired, documents.INDEX_KEY)) == before_index


async def test_index_mark_failure_preserves_archive_and_never_submits_unlink(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    index = _path(retired, documents.INDEX_KEY)
    before = await _bytes(retired, archive), await _bytes(retired, index)
    unlinked: list[str] = []
    unlink = storage.os.unlink

    def observed(filename: Any, *args: Any, **kwargs: Any) -> None:
        if str(filename) == str(archive):
            unlinked.append(str(filename))
        unlink(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        _fail_file_write(patch, str(index))
        patch.setattr(storage.os, "unlink", observed)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
    assert not unlinked
    assert (await _bytes(retired, archive), await _bytes(retired, index)) == before
    assert (await _remove(retired))["removed"]


async def test_unlink_denied_retains_visible_pending_intent_and_blocks_adoption(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    before = await _bytes(retired, archive)
    with monkeypatch.context() as patch:
        _fail_unlink(patch, archive)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
    pending = await _pending(retired)
    assert await _bytes(retired, archive) == before
    async with retired.service.lock:
        row = next(
            row
            for row in await retired.service.retirement.async_list_retired()
            if row["incarnation"] == retired.archive["incarnation"]
        )
        assert row["removal"] == pending["removal"]
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="removal_pending"
        ):
            await retired.service.retirement.async_get_retired(
                PATH, retired.archive["incarnation"]
            )
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="removal_pending"
    ):
        await retired.adopt()
    assert await retired.disk() == retired.current
    assert (await _remove(retired))["removed"]


async def test_final_index_failure_after_real_unlink_survives_reload_and_exact_retry(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    index = _path(retired, documents.INDEX_KEY)
    legacy, atomic = storage.write_utf8_file, storage.write_utf8_file_atomic

    def final_failed(
        operation: Any, filename: Any, content: Any, *args: Any, **kwargs: Any
    ) -> Any:
        if str(filename) == str(index):
            rows = json.loads(content)["data"]["retired"]
            if not any(
                row["incarnation"] == retired.archive["incarnation"] for row in rows
            ):
                raise WriteError("controlled final index write failure")
        return operation(filename, content, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(
            storage, "write_utf8_file", lambda *a, **kw: final_failed(legacy, *a, **kw)
        )
        patch.setattr(
            storage,
            "write_utf8_file_atomic",
            lambda *a, **kw: final_failed(atomic, *a, **kw),
        )
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
    assert not await _exists(retired, archive)
    pending = await _pending(retired)
    raw_index = await _bytes(retired, index)
    await _reload(retired)
    assert not await _exists(retired, archive)
    assert await _bytes(retired, index) == raw_index
    assert await _pending(retired) == pending
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="snapshot_changed"
    ):
        await _remove(retired, retired_snapshot="0" * 64)
    assert (await _remove(retired))["removed"]
    assert await retired.disk() == retired.current
    assert not any(
        row["incarnation"] == retired.archive["incarnation"]
        for row in (await _index(retired))["retired"]
    )


async def test_repeated_cancel_during_real_unlink_keeps_replacement_waiting(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    entered, release = asyncio.Event(), threading.Event()
    unlink = storage.os.unlink

    def paused(filename: Any, *args: Any, **kwargs: Any) -> None:
        if str(filename) == str(archive):
            retired.hass.loop.call_soon_threadsafe(entered.set)
            assert release.wait(8), "selected archive unlink was not released"
        unlink(filename, *args, **kwargs)

    monkeypatch.setattr(storage.os, "unlink", paused)
    first = asyncio.create_task(_remove(retired))
    replacement = documents.EntityFilterDocuments(retired.hass)
    loading: asyncio.Task[None] | None = None
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        await _pending(retired)
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        loading = asyncio.create_task(replacement.async_load())
        await asyncio.sleep(0.02)
        assert not first.done() and not loading.done()
        assert await _exists(retired, archive)
        assert await retired.disk() == retired.current
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, 5)
        await asyncio.wait_for(loading, 5)
    finally:
        release.set()
        await asyncio.gather(
            first, *([loading] if loading is not None else []), return_exceptions=True
        )
    assert not await _exists(retired, archive)
    async with replacement.lock:
        assert await replacement.retirement.async_list_retired() == []
    # A replacement retains evidence but must reanalyze before serving it.
    assert await replacement.async_get_document(PATH) == {
        **retired.current,
        "analysis_available": False,
    }
    assert await retired.disk() == retired.current


async def test_unreadable_delete_confirmation_preserves_pending_marker_until_retry(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    reads = 0

    def unreadable(filename: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal reads
        if str(filename) == str(archive) and not archive.exists():
            reads += 1
            raise PermissionError("controlled archive absence confirmation failure")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable, raising=False)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
    assert reads and not await _exists(retired, archive)
    pending = await _pending(retired)
    await _reload(retired)
    assert await _pending(retired) == pending
    assert (await _remove(retired))["removed"]
    assert await retired.disk() == retired.current


async def test_incomplete_retirement_cannot_remove_same_active_incarnation(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _named_edit(retired.client, PATH, "sensor.already", "pinned")
    current = await retired.service.async_get_document(PATH)
    await _dashboard(retired.client, "delete", dashboard_id=retired.created["id"])
    active = _path(retired, documents.storage_key(PATH))
    with monkeypatch.context() as patch:
        _fail_unlink(patch, active)
        with pytest.raises(OSError):
            await retired.service.async_refresh()
    async with retired.service.lock:
        archive = await retired.service.retirement.async_get_retired(
            PATH, current["incarnation"]
        )
    before = await _bytes(retired, active), await _index(retired)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="retirement_pending"
    ):
        await _remove(
            retired,
            retired_incarnation=current["incarnation"],
            retired_snapshot=entity_filter_retirement.retired_snapshot(archive),
        )
    assert (await _bytes(retired, active), await _index(retired)) == before
    assert await retired.service.async_get_document(PATH) == current
