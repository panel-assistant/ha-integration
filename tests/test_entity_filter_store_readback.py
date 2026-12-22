"""Confirm readable filter data before publishing edits or releasing custody."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_rework import _fail_file_write
from tests.test_entity_filter_manual_storage import _edit
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core


@pytest.mark.parametrize("readable", ["previous", "missing"])
async def test_manual_edit_requires_the_candidate_in_the_readable_file(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    readable: str,
) -> None:
    """A returned write does not suffice if the saved candidate cannot be read."""
    before = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    previous = await hass.async_add_executor_job(path.read_bytes)
    atomic = storage.write_utf8_file_atomic

    def changed_after_write(filename: Any, *args: Any, **kwargs: Any) -> None:
        atomic(filename, *args, **kwargs)
        if str(filename) == str(path):
            if readable == "previous":
                path.write_bytes(previous)
            else:
                path.unlink()

    with monkeypatch.context() as patch:
        patch.setattr(storage, "write_utf8_file_atomic", changed_after_write)
        with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
            await _edit(service, before)
        assert refused.value.code == "storage_error"
        assert await service.async_get_document("lovelace") == before
        saved = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace")
        ).async_load()
        assert saved == (before if readable == "previous" else None)

    accepted = await _edit(service, before)
    assert accepted["changed"] and accepted["edit_revision"] == 1
    current = await service.async_get_document("lovelace")
    assert current["pins"] == ["light.second"]
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace")
        ).async_load()
        == current
    )


async def test_cancelled_edit_keeps_custody_until_readback_finishes(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued stale editor waits through confirmation and then conflicts."""
    before = await service.async_get_document("lovelace")
    entered, release = asyncio.Event(), asyncio.Event()
    load = Store.async_load

    async def suspended_load(store: Any) -> Any:
        loaded = await load(store)
        if (
            store.key == documents.storage_key("lovelace")
            and loaded is not None
            and loaded.get("edit_revision") == 1
            and not entered.is_set()
        ):
            entered.set()
            await release.wait()
        return loaded

    first: asyncio.Task[dict[str, Any]] | None = None
    second: asyncio.Task[dict[str, Any]] | None = None
    with monkeypatch.context() as patch:
        patch.setattr(Store, "async_load", suspended_load)
        try:
            first = asyncio.create_task(_edit(service, before))
            async with asyncio.timeout(5):
                await entered.wait()
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done()
            assert await service.async_get_document("lovelace") == before
            second = asyncio.create_task(_edit(service, before, "light.first"))
            await asyncio.wait({second}, timeout=0.05)
            assert not second.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(first, 3)
            with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
                await asyncio.wait_for(second, 3)
            assert refused.value.code == "conflict"
            current = await service.async_get_document("lovelace")
            assert current["pins"] == ["light.second"]
            assert current["edit_revision"] == 1
            assert (
                await Store[dict[str, Any]](
                    hass, 1, documents.storage_key("lovelace")
                ).async_load()
                == current
            )
        finally:
            release.set()
            await asyncio.gather(
                *(task for task in (first, second) if task is not None),
                return_exceptions=True,
            )


async def test_failed_raw_save_retries_on_refresh_without_another_report(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An actual swallowed WriteError cannot clear the admitted raw retry work."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    dashboard = "dashboard-raw-retry"
    p, q = "sensor.raw_first", "sensor.raw_second"
    await core.dashboard(dashboard)
    await core.service.async_refresh()
    core.hass.states.async_set(p, "1")
    core.hass.states.async_set(q, "1")
    assert (await _report(core.admin, dashboard=dashboard, read=[p]))["accepted"] == 1
    await core.service.async_refresh()
    store = Store[dict[str, Any]](core.hass, 1, documents.storage_key(dashboard))
    persisted = await store.async_load()
    assert set(persisted["raw_observations"]["ids"]) == {p}
    assert (await _report(core.admin, dashboard=dashboard, read=[q]))["accepted"] == 1

    with monkeypatch.context() as patch:
        _fail_file_write(patch, store.path)
        with pytest.raises(OSError):
            await core.service.async_refresh()
    assert await store.async_load() == persisted
    admitted = await core.service.async_get_document(dashboard)
    assert set(admitted["raw_observations"]["ids"]) == {p, q}
    await core.service.async_refresh()
    await core.reload()
    restored = await core.service.async_get_document(dashboard)
    assert set(restored["raw_observations"]["ids"]) == {p, q}
    assert restored["observed"] == {} and restored["report_day"] == 0
    assert (
        await Store[dict[str, Any]](
            core.hass, 1, documents.storage_key(dashboard)
        ).async_load()
        == restored
    )
