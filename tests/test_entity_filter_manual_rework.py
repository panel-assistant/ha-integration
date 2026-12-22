"""Conserve document intent across real cancelled writes and rename retries."""

import asyncio
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util import file as file_util
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import (
    WsFactory,
    _edit,
    _request,
    _settle,
    _setup,
)
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core


def _pause_replacement(
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    path: str,
    selected: Callable[[dict[str, Any]], bool],
    entered: asyncio.Event,
    release: threading.Event,
    settled: asyncio.Event | None = None,
) -> None:
    """Pause actual legacy and atomic writers at their file replacement syscall."""
    replace, rename = file_util.os.replace, file_util.os.rename

    def gated(
        operation: Callable[..., Any], src: Any, dst: Any, *args: Any, **kwargs: Any
    ) -> None:
        match = str(dst) == path and selected(json.loads(Path(src).read_text())["data"])
        if match:
            hass.loop.call_soon_threadsafe(entered.set)
            assert release.wait(8), "real file writer was not released"
        try:
            operation(src, dst, *args, **kwargs)
        finally:
            if match and settled is not None:
                hass.loop.call_soon_threadsafe(settled.set)

    monkeypatch.setattr(
        file_util.os, "replace", lambda *args, **kwargs: gated(replace, *args, **kwargs)
    )
    monkeypatch.setattr(
        file_util.os, "rename", lambda *args, **kwargs: gated(rename, *args, **kwargs)
    )


def _fail_file_write(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    """Fault actual legacy/atomic Core IO while leaving every other Store alone."""
    legacy, atomic = storage.write_utf8_file, storage.write_utf8_file_atomic

    def failed(
        operation: Callable[..., Any], filename: Any, *args: Any, **kwargs: Any
    ) -> None:
        if str(filename) == path:
            raise WriteError("controlled document storage failure")
        operation(filename, *args, **kwargs)

    monkeypatch.setattr(
        storage,
        "write_utf8_file",
        lambda *args, **kwargs: failed(legacy, *args, **kwargs),
    )
    monkeypatch.setattr(
        storage,
        "write_utf8_file_atomic",
        lambda *args, **kwargs: failed(atomic, *args, **kwargs),
    )


@pytest.mark.parametrize("successor", ["manual", "raw"])
async def test_cancelled_refresh_cannot_overwrite_a_later_successful_writer(
    core: Core, monkeypatch: pytest.MonkeyPatch, successor: str
) -> None:
    """Cancellation keeps the real file writer's custody through publication."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    dashboard = "dashboard-cross-writer"
    p, q, r = "sensor.raw_p", "sensor.raw_q", "light.next_intent"
    await core.dashboard(dashboard)
    await core.service.async_refresh()
    for entity_id in (p, q, r):
        core.hass.states.async_set(entity_id, "1")
    assert (await _report(core.admin, dashboard=dashboard, read=[p]))["accepted"] == 1
    await core.service.async_refresh()
    store = Store[dict[str, Any]](core.hass, 1, documents.storage_key(dashboard))
    entered, settled = asyncio.Event(), asyncio.Event()
    release = threading.Event()

    def old_payload(data: dict[str, Any]) -> bool:
        return (
            set(data.get("raw_observations", {}).get("ids", {})) == {p, q}
            and not data.get("pins")
            and data.get("edit_revision", 0) == 0
        )

    _pause_replacement(
        monkeypatch, core.hass, store.path, old_payload, entered, release, settled
    )
    assert (await _report(core.admin, dashboard=dashboard, read=[q]))["accepted"] == 1
    first = asyncio.create_task(core.service.async_refresh())
    second: asyncio.Task[Any] | None = None
    current = await core.service.async_get_document(dashboard)

    async def authorized() -> bool:
        return True

    async def next_write() -> Any:
        if successor == "manual":
            return await core.service.manual.async_set_manual_mode(
                dashboard,
                r,
                "pinned",
                incarnation=current["incarnation"],
                edit_revision=current.get("edit_revision", 0),
                actor_id="cross-writer-admin",
                authorize=authorized,
            )
        result = await _report(core.admin, dashboard=dashboard, read=[r])
        assert result["accepted"] == 1
        await core.service.async_refresh()
        return result

    try:
        async with asyncio.timeout(5):
            await entered.wait()
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.wait({first}, timeout=0.1)
        kept_custody = not first.done()
        second = asyncio.create_task(next_write())
        await asyncio.wait({second}, timeout=0.1)
        successor_waited = not second.done()
    finally:
        release.set()
        async with asyncio.timeout(5):
            await settled.wait()
        await asyncio.gather(first, return_exceptions=True)
        if second is not None:
            async with asyncio.timeout(5):
                result = await second
    assert kept_custody and successor_waited
    assert first.cancelled()
    if successor == "manual":
        assert result["changed"] is True and result["edit_revision"] == 1
    live = await core.service.async_get_document(dashboard)
    durable = await Store[dict[str, Any]](core.hass, 1, store.key).async_load()
    assert durable == live
    await core.reload()
    restored = await core.service.async_get_document(dashboard)
    for field in (
        "pins",
        "exclusions",
        "manual_entries",
        "edit_revision",
        "raw_observations",
        "observed",
        "report_day",
    ):
        assert restored.get(field) == live.get(field)
    if successor == "manual":
        assert live["pins"] == [r] and live["edit_revision"] == 1
        assert live["manual_entries"][r]["actor"] == "cross-writer-admin"
        assert set(live["raw_observations"]["ids"]) == {p, q}
    else:
        assert set(live["raw_observations"]["ids"]) == {p, q, r}
    assert restored["observed"] == {} and restored["report_day"] == 0


async def _named_dashboard(
    hass: HomeAssistant, client: Any, service: Any, path: str, original: str
) -> dict[str, Any]:
    result = await _dashboard(
        client,
        "create",
        url_path=path,
        title=path,
        mode="storage",
        require_admin=False,
        show_in_sidebar=True,
    )
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[path]
        .async_save(
            {"views": [{"cards": [{"type": "entities", "entities": [original]}]}]}
        )
    )
    await service.async_set_panel_scope(path, path, None)
    await _settle(hass)
    return result


async def _named_edit(
    client: Any, dashboard: str, entity_id: str, mode: str
) -> dict[str, Any]:
    current = await _request(client, "get", dashboard=dashboard)
    return await _request(
        client,
        "set_mode",
        dashboard=dashboard,
        entity_id=entity_id,
        mode=mode,
        incarnation=current["document"]["incarnation"],
        edit_revision=current["document"]["edit_revision"],
    )


@pytest.mark.parametrize(
    "reuse", ["another_dashboard", "new_incarnation", "new_intent"]
)
async def test_rename_retry_cannot_capture_a_fresh_pin_for_reused_spelling(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    reuse: str,
) -> None:
    """A blocked old transition cannot bind to a new document or manual row."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "pinned")
    path = "dashboard-second"
    created = await _named_dashboard(hass, client, service, path, original)
    if reuse == "new_incarnation":
        await _named_edit(client, path, original, "pinned")
        await _named_edit(client, path, "sensor.destination", "pinned")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await _settle(hass)
    assert service.unavailable["lovelace"] == "manual_conflict"
    hass.states.async_remove(original)
    await _settle(hass)
    fresh = er.async_get(hass).async_get_or_create(
        "sensor", "test", "new-entity-with-old-spelling", suggested_object_id="original"
    )
    assert fresh.entity_id == original
    hass.states.async_set(original, "3")
    if reuse == "new_incarnation":
        old = await service.async_get_document(path)
        await _dashboard(client, "delete", dashboard_id=created["id"])
        await _settle(hass)
        await _named_dashboard(hass, client, service, path, original)
        current = await service.async_get_document(path)
        assert current["incarnation"] != old["incarnation"]
    elif reuse == "new_intent":
        path = "lovelace"
        await _named_edit(client, path, original, "automatic")
    assert (await _named_edit(client, path, original, "pinned"))["changed"]
    before = await service.async_get_document(path)
    await _settle(hass)
    await service.async_refresh()
    after = await service.async_get_document(path)
    assert original in after["pins"]
    assert after["manual_entries"][original] == before["manual_entries"][original]
    assert after["edit_revision"] == before["edit_revision"]
    assert (
        await Store[dict[str, Any]](hass, 1, documents.storage_key(path)).async_load()
        == after
    )


async def test_failed_rename_write_retries_the_original_transition(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scoped legitimate transition still migrates after disk recovery."""
    _client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    store = Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace"))
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.renamed")
    await hass.async_block_till_done()
    with monkeypatch.context() as patch:
        _fail_file_write(patch, store.path)
        with pytest.raises(OSError):
            await service.async_refresh()
    assert await service.async_get_document("lovelace") == before
    assert await store.async_load() == before
    await service.async_refresh()
    after = await service.async_get_document("lovelace")
    assert after["pins"] == ["sensor.renamed"]
    assert after["manual_entries"] == {
        "sensor.renamed": before["manual_entries"][original]
    }
    assert after["edit_revision"] == before["edit_revision"] + 1
    assert await store.async_load() == after


@pytest.mark.parametrize("timing", ["one_burst", "during_first_write"])
async def test_chained_renames_preserve_original_manual_attribution(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    timing: str,
) -> None:
    """A later transition retains custody of the original row through a burst."""
    _client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    registry = er.async_get(hass)
    store = Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace"))
    entered, observed = asyncio.Event(), asyncio.Event()
    release = threading.Event()

    @callback
    def changed(event: Any) -> None:
        if event.data.get("old_entity_id") == "sensor.middle":
            observed.set()

    unsubscribe = hass.bus.async_listen("entity_registry_updated", changed)
    first: asyncio.Task[Any] | None = None
    try:
        registry.async_update_entity(original, new_entity_id="sensor.middle")
        await hass.async_block_till_done()
        if timing == "during_first_write":
            _pause_replacement(
                monkeypatch,
                hass,
                store.path,
                lambda data: data["pins"] == ["sensor.middle"],
                entered,
                release,
            )
            first = asyncio.create_task(service.async_refresh())
            async with asyncio.timeout(5):
                await entered.wait()
        registry.async_update_entity("sensor.middle", new_entity_id="sensor.final")
        async with asyncio.timeout(5):
            await observed.wait()
    finally:
        release.set()
        unsubscribe()
        if first is not None:
            async with asyncio.timeout(5):
                await first
    await service.async_refresh()
    after = await service.async_get_document("lovelace")
    assert after["pins"] == ["sensor.final"]
    assert after["manual_entries"] == {
        "sensor.final": before["manual_entries"][original]
    }
    assert await store.async_load() == after


async def test_failed_archive_write_retains_intent_until_retirement_is_durable(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed archive cannot erase pinned intent during dashboard deletion."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    path = "dashboard-archive"
    created = await _named_dashboard(hass, client, service, path, original)
    await _named_edit(client, path, original, "pinned")
    before = await service.async_get_document(path)
    store = Store[dict[str, Any]](hass, 1, documents.storage_key(path))
    archive = Store[dict[str, Any]](
        hass, 1, f"{store.key}.retired.{before['incarnation']}"
    )
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    with monkeypatch.context() as patch:
        _fail_file_write(patch, archive.path)
        with pytest.raises(OSError):
            await service.async_refresh()
    assert await service.async_get_document(path) == before
    assert await store.async_load() == before
    assert await archive.async_load() is None
    await service.async_refresh()
    assert await service.async_get_document(path) is None
    assert await store.async_load() is None
    retired = await archive.async_load()
    for field in ("pins", "exclusions", "manual_entries", "edit_revision"):
        assert retired[field] == before[field]
    index = await Store[dict[str, Any]](hass, 1, documents.INDEX_KEY).async_load()
    assert any(item["storage_key"] == archive.key for item in index["retired"])


async def test_unindexed_document_cannot_accept_a_manual_pin_before_index_recovery(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful manual reply must survive reload through the actual index."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    dashboard, entity_id = "dashboard-index-fault", "light.manual_index"
    await core.dashboard(dashboard)
    core.hass.states.async_set(entity_id, "1")
    assert (await _report(core.admin, dashboard=dashboard, read=[entity_id]))[
        "accepted"
    ] == 1
    before = await core.service.async_get_document(dashboard)
    index = Store[dict[str, Any]](core.hass, 1, documents.INDEX_KEY)

    async def authorized() -> bool:
        return True

    async def pin() -> dict[str, Any]:
        return await core.service.manual.async_set_manual_mode(
            dashboard,
            entity_id,
            "pinned",
            incarnation=before["incarnation"],
            edit_revision=before.get("edit_revision", 0),
            actor_id="index-recovery-admin",
            authorize=authorized,
        )

    with monkeypatch.context() as patch:
        _fail_file_write(patch, index.path)
        with pytest.raises(OSError):
            await core.service.async_refresh()
        with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
            await pin()
        assert refused.value.code == "storage_error"
    current = await core.service.async_get_document(dashboard)
    assert current["pins"] == []
    assert current.get("edit_revision", 0) == 0
    assert entity_id not in current.get("manual_entries", {})
    assert dashboard not in (await index.async_load())["dashboards"]
    result = await pin()
    assert result["changed"] and result["edit_revision"] == 1
    assert dashboard in (await index.async_load())["dashboards"]
    await core.reload()
    restored = await core.service.async_get_document(dashboard)
    assert restored["pins"] == [entity_id]
    assert restored["edit_revision"] == 1
    assert restored["manual_entries"][entity_id]["actor"] == "index-recovery-admin"


async def test_replacement_load_waits_for_stopped_service_index_commit(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replacement loading and a stopped caller cannot split file/index custody."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    dashboard, entity_id = "dashboard-service-reload", "sensor.reload_intent"
    await core.dashboard(dashboard)
    core.hass.states.async_set(entity_id, "1")
    assert (await _report(core.admin, dashboard=dashboard, read=[entity_id]))[
        "accepted"
    ] == 1
    previous = core.service
    before = await previous.async_get_document(dashboard)
    index = Store[dict[str, Any]](core.hass, 1, documents.INDEX_KEY)
    entered = asyncio.Event()
    release = threading.Event()
    _pause_replacement(
        monkeypatch,
        core.hass,
        index.path,
        lambda data: dashboard in data["dashboards"],
        entered,
        release,
    )

    async def authorized() -> bool:
        return True

    async def pin(service: Any, actor: str) -> dict[str, Any]:
        return await service.manual.async_set_manual_mode(
            dashboard,
            entity_id,
            "pinned",
            incarnation=before["incarnation"],
            edit_revision=before.get("edit_revision", 0),
            actor_id=actor,
            authorize=authorized,
        )

    refresh = asyncio.create_task(previous.async_refresh())
    manual: asyncio.Task[Any] | None = None
    replacement: asyncio.Task[Any] | None = None
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        manual = asyncio.create_task(pin(previous, "stopped-admin"))
        await asyncio.wait({manual}, timeout=0.1)
        previous.async_stop()
        core.hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
        replacement = asyncio.create_task(
            documents.async_setup_filter_documents(core.hass)
        )
        await asyncio.wait({replacement}, timeout=0.1)
        replacement_waited = not replacement.done()
    finally:
        release.set()
        async with asyncio.timeout(5):
            await refresh
            if manual is not None:
                manual_result = (await asyncio.gather(manual, return_exceptions=True))[
                    0
                ]
            if replacement is not None:
                await replacement
    assert replacement_waited
    assert isinstance(manual_result, entity_filter_seed_schema.ManualEditError)
    assert manual_result.code == "storage_error"
    restored = await core.service.async_get_document(dashboard)
    assert restored["incarnation"] == before["incarnation"]
    assert set(restored["raw_observations"]["ids"]) == {entity_id}
    assert restored["pins"] == [] and restored.get("edit_revision", 0) == 0
    assert (
        await Store[dict[str, Any]](
            core.hass, 1, documents.storage_key(dashboard)
        ).async_load()
        == restored
    )
    result = await pin(core.service, "replacement-admin")
    assert result["changed"] and result["edit_revision"] == 1
    await core.reload()
    durable = await core.service.async_get_document(dashboard)
    assert durable["pins"] == [entity_id]
    assert durable["manual_entries"][entity_id]["actor"] == "replacement-admin"
