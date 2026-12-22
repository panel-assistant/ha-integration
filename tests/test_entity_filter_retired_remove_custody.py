"""Retain real index and deletion custody across cancellation and uncertain IO."""

import asyncio
import builtins
import copy
import json
import threading
from typing import Any

import pytest
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import (
    entity_filter_retirement,
    entity_filter_seed_schema,
)
from tests.test_entity_filter_manual_rework import _pause_replacement
from tests.test_entity_filter_retired import PATH, Retired
from tests.test_entity_filter_retired import hass_storage as hass_storage
from tests.test_entity_filter_retired import retired as retired
from tests.test_entity_filter_retired_remove import (
    _archive_path,
    _bytes,
    _exists,
    _fail_unlink,
    _index,
    _path,
    _pending,
    _reload,
    _remove,
)


@pytest.mark.parametrize("phase", ["mark", "final"])
async def test_cancelled_index_phase_keeps_owner_until_replacement_can_load(
    retired: Retired, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    entered, release = asyncio.Event(), threading.Event()
    incarnation = retired.archive["incarnation"]

    def selected(data: dict[str, Any]) -> bool:
        rows = [r for r in data["retired"] if r["incarnation"] == incarnation]
        return bool(rows and "removal" in rows[0]) if phase == "mark" else not rows

    _pause_replacement(
        monkeypatch,
        retired.hass,
        str(_path(retired, documents.INDEX_KEY)),
        selected,
        entered,
        release,
    )
    hints: list[bool] = []
    unsubscribe = retired.service.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    first = asyncio.create_task(_remove(retired))
    replacement = documents.EntityFilterDocuments(retired.hass)
    loading: asyncio.Task[None] | None = None
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        loading = asyncio.create_task(replacement.async_load())
        await asyncio.sleep(0.02)
        assert not first.done() and not loading.done()
        assert await _exists(retired, _archive_path(retired)) == (phase == "mark")
        # A mark is not published until its write/readback is confirmed.
        assert hints == ([] if phase == "mark" else [True])
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(first, 5)
        await asyncio.wait_for(loading, 5)
        assert hints == [True, True]
    finally:
        release.set()
        unsubscribe()
        await asyncio.gather(
            first, *([loading] if loading else []), return_exceptions=True
        )
    assert not await _exists(retired, _archive_path(retired))
    async with replacement.lock:
        assert await replacement.retirement.async_list_retired() == []
    # A replacement retains evidence but must reanalyze before serving it.
    assert await replacement.async_get_document(PATH) == {
        **retired.current,
        "analysis_available": False,
    }
    assert await retired.disk() == retired.current


@pytest.mark.parametrize("phase", ["mark", "final"])
async def test_uncertain_index_confirmation_requires_validated_replacement(
    retired: Retired, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    path = _path(retired, documents.INDEX_KEY)
    incarnation = retired.archive["incarnation"]
    failed_reads = 0

    def unreadable(filename: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal failed_reads
        if str(filename) == str(path):
            with builtins.open(path) as handle:
                data = json.load(handle)["data"]
            rows = [r for r in data["retired"] if r["incarnation"] == incarnation]
            selected = (
                bool(rows and "removal" in rows[0]) if phase == "mark" else not rows
            )
            if selected:
                failed_reads += 1
                raise PermissionError("controlled uncertain retirement index")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable, raising=False)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
        assert failed_reads == 2
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
        unavailable = documents.EntityFilterDocuments(retired.hass)
        with pytest.raises(OSError, match="unreadable"):
            await unavailable.async_load()
    raw = await _index(retired)
    assert bool(raw["retired"]) == (phase == "mark")
    assert await _exists(retired, _archive_path(retired)) == (phase == "mark")
    old = retired.service
    await _reload(retired)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="storage_error"
    ):
        await old.retirement.async_remove_retired(
            PATH,
            incarnation,
            retired_snapshot=entity_filter_retirement.retired_snapshot(retired.archive),
            actor_id="stale-admin",
            authorize=lambda: asyncio.sleep(0, result=True),
        )
    if phase == "mark":
        assert (await _remove(retired))["removed"]
    else:
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="retired_not_found"
        ):
            await _remove(retired)
    assert not await _exists(retired, _archive_path(retired))
    assert (await _index(retired))["retired"] == []
    assert await retired.disk() == retired.current


async def test_pending_snapshot_cannot_delete_changed_archive(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _archive_path(retired)
    with monkeypatch.context() as patch:
        _fail_unlink(patch, archive)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _remove(retired)
    pending = await _pending(retired)
    key = pending["storage_key"]
    changed = copy.deepcopy(retired.archive)
    changed["analyzed_at"] = "2026-11-14T01:01:01+00:00"
    await Store[Any](retired.hass, 1, key, atomic_writes=True).async_save(changed)
    before = await _bytes(retired, archive)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="snapshot_changed"
    ):
        await _remove(retired)
    assert await _bytes(retired, archive) == before
    assert await _pending(retired) == pending
    assert await retired.disk() == retired.current
