"""Published analysis readiness through actual Core saves and confirmed stores."""

import asyncio
import builtins
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_source import source_identity
from tests.test_entity_filter_dependency_basis import DependencyCaller, _definitions
from tests.test_entity_filter_dependency_basis import dependency as dependency
from tests.test_entity_filter_documents import _config, _dashboard
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_storage import _edit
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core


async def _capture(service: Any, *dashboards: str) -> Any:
    async with service.lock:
        return service.capture_published_read_fence(dashboards or ("lovelace",))


async def _current(service: Any, fence: Any) -> bool:
    async with service.lock:
        return service.published_read_fence_current(fence)


async def _save_changed_source(hass: HomeAssistant, service: Any) -> None:
    """Wait for Core's real save event, without draining a held owner task."""
    before = service.context_fence("lovelace")
    changed = asyncio.Event()

    @callback
    def saved_source_changed(_event: Any) -> None:
        changed.set()

    unsubscribe = hass.bus.async_listen("lovelace_updated", saved_source_changed)
    try:
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(_config("light.second"))
        )
        async with asyncio.timeout(5):
            await changed.wait()
        assert service.context_fence("lovelace") != before
    finally:
        unsubscribe()


async def _saved(hass: HomeAssistant, key: str = "lovelace") -> dict[str, Any]:
    saved = await Store[dict[str, Any]](
        hass, 1, documents.storage_key(key), read_only=True
    ).async_load()
    assert saved is not None
    return saved


async def _deliver_input_event(
    hass: HomeAssistant, event_type: str, change: Callable[[], Any]
) -> None:
    """Wait for actual Core input callbacks while an owner await is held."""
    changed = asyncio.Event()

    @callback
    def input_changed(_event: Any) -> None:
        changed.set()

    unsubscribe = hass.bus.async_listen(event_type, input_changed)
    try:
        change()
        async with asyncio.timeout(5):
            await changed.wait()
    finally:
        unsubscribe()


async def test_pending_core_save_refuses_old_publication_before_refresh(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D's queued save cannot borrow the still-published STATIC C analysis."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None and await _current(service, before)
    assert before.documents[0].static == ("light.first",)
    with pytest.raises(FrozenInstanceError):
        before.documents = ()
    await _save_changed_source(hass, service)
    assert (await service.async_get_document("lovelace"))["static"] == ["light.first"]
    assert not await _current(service, before)
    assert await _capture(service) is None
    await service.async_refresh()
    after = await _capture(service)
    assert after is not None and await _current(service, after)
    assert after.documents[0].static == ("light.second",)
    identity = source_identity(_config("light.second"))
    assert identity is not None
    assert after.documents[0].source_hash == identity.hash
    assert (await _saved(hass))["static"] == ["light.second"]
    assert not await _current(service, before)


@pytest.mark.parametrize("boundary", ["source", "analysis", "document", "index"])
async def test_source_change_during_owner_await_cannot_bless_old_analysis(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    """A newer event fence cannot certify the C snapshot captured before it."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    # Exercise actual confirmation boundaries with changed Store payloads.
    if boundary == "document":
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save({**_config("light.first"), "title": "New title"})
        )
        await hass.async_block_till_done()
    elif boundary == "index":
        await service.async_report_browser("lovelace")
    entered, release = asyncio.Event(), asyncio.Event()
    held = False

    async def pause() -> None:
        nonlocal held
        if not held:
            held = True
            entered.set()
            await release.wait()

    with monkeypatch.context() as patch:
        if boundary == "source":
            original_load = documents.async_load_dashboard

            async def held_source(*args: Any, **kwargs: Any) -> Any:
                loaded = await original_load(*args, **kwargs)
                # The actual immutable C snapshot is already acquired.
                await pause()
                return loaded

            patch.setattr(documents, "async_load_dashboard", held_source)
        elif boundary == "analysis":
            original_analyze = documents.async_analyze_dashboard

            async def held_analysis(*args: Any, **kwargs: Any) -> Any:
                result = await original_analyze(*args, **kwargs)
                await pause()
                return result

            patch.setattr(documents, "async_analyze_dashboard", held_analysis)
        else:
            original_read = Store.async_load
            selected_key = (
                documents.storage_key("lovelace")
                if boundary == "document"
                else documents.INDEX_KEY
            )

            async def held_confirmation(store: Any) -> Any:
                value = await original_read(store)
                if store.key == selected_key:
                    # Actual disk read has completed; only its delivery is held.
                    await pause()
                return value

            patch.setattr(Store, "async_load", held_confirmation)
        task = asyncio.create_task(service.async_refresh())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            await _save_changed_source(hass, service)
            release.set()
            await asyncio.wait_for(task, 5)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    # Respect the caller-held lock contract after the owner transaction settles.
    assert (await _saved(hass))["static"] == ["light.first"]
    assert not await _current(service, before)
    assert await _capture(service) is None
    await service.async_refresh()
    current = await _capture(service)
    assert current is not None and await _current(service, current)
    assert current.documents[0].static == ("light.second",)
    assert (await _saved(hass))["static"] == ["light.second"]


async def test_replacement_startup_requires_its_own_qualifying_refresh(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readable persisted STATIC is insufficient for a fresh owner lifetime."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    service.async_stop()
    assert not await _current(service, before)
    assert await _capture(service) is None
    hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
    replacement = await documents.async_setup_filter_documents(hass)
    assert (await replacement.async_get_document("lovelace"))["static"] == [
        "light.first"
    ]
    assert await _capture(replacement) is None
    assert not await _current(replacement, before)
    await replacement.async_refresh()
    current = await _capture(replacement)
    assert current is not None and await _current(replacement, current)
    assert not await _current(replacement, before)


async def test_failed_refresh_refuses_previously_published_analysis(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed same-source refresh cannot leave the last-good C certified."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None

    async def unavailable_analyzer(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("controlled analyzer dependency failure")

    with monkeypatch.context() as patch:
        patch.setattr(documents, "async_analyze_dashboard", unavailable_analyzer)
        await service.async_refresh()
    assert (await _saved(hass))["static"] == ["light.first"]
    assert not await _current(service, before)
    assert await _capture(service) is None
    await service.async_refresh()
    assert await _capture(service) is not None
    assert not await _current(service, before)


async def test_final_registry_failure_cannot_revive_an_old_read_fence(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A final metadata outage invalidates old tokens through a clean retry."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    original_registry = documents.dashboard_registry
    registry_reads = 0

    def unavailable_final_registry(hass: HomeAssistant) -> Any:
        nonlocal registry_reads
        registry_reads += 1
        registry = original_registry(hass)
        if registry_reads == 2:
            raise documents.AnalysisUnavailable("controlled final registry failure")
        return registry

    with monkeypatch.context() as patch:
        patch.setattr(documents, "dashboard_registry", unavailable_final_registry)
        await service.async_refresh()
    assert registry_reads == 2
    assert (await _saved(hass))["static"] == ["light.first"]
    assert await _capture(service) is None
    assert not await _current(service, before)
    await service.async_refresh()
    current = await _capture(service)
    assert current is not None and await _current(service, current)
    assert not await _current(service, before)


async def test_raw_only_report_and_confirmed_flush_keep_publication_current(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Raw diagnostic persistence does not invalidate already-published analysis."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.hass.states.async_set("sensor.raw_only", "1")
    before = await _capture(core.service)
    assert before is not None
    assert (await _report(core.admin, read=["sensor.raw_only"]))["accepted"] == 1
    assert await _current(core.service, before)
    await core.service.async_refresh()
    saved = await _saved(core.hass)
    assert "sensor.raw_only" in saved["raw_observations"]["ids"]
    assert saved["static"] == ["light.static"]
    assert await _current(core.service, before)
    assert await _capture(core.service) == before


async def test_real_delete_recreate_refuses_retired_incarnation(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same dashboard path and config cannot restore a retired owner's fence."""
    created = await core.dashboard("dashboard-readiness")
    await core.service.async_set_panel_scope(
        "readiness-panel", "dashboard-readiness", None
    )
    await core.service.async_refresh()
    before = await _capture(core.service, "dashboard-readiness")
    assert before is not None
    # Hold reconciliation so the actual Core replacement is observed while
    # the old persisted document remains visible as diagnostic last-good.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(core.admin, "delete", dashboard_id=created["id"])
    recreated = await core.dashboard("dashboard-readiness")
    # Core reuses its path-derived ID; the delivered deletion still retires
    # the old incarnation even when path, registration ID and source match.
    assert recreated["id"] == created["id"]
    assert await _capture(core.service, "dashboard-readiness") is None
    assert not await _current(core.service, before)
    await core.service.async_refresh()
    current = await _capture(core.service, "dashboard-readiness")
    assert current is not None and await _current(core.service, current)
    assert current.documents[0].context[2] != before.documents[0].context[2]
    assert not await _current(core.service, before)


async def test_unconfirmed_document_write_quarantines_published_readiness(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Successful disk replacement with unreadable confirmation stays refused."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    await _save_changed_source(hass, service)
    path = hass.config.path(".storage", documents.storage_key("lovelace"))

    def refused_read(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == path:
            raise PermissionError("controlled document confirmation failure")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", refused_read, raising=False)
        with pytest.raises(OSError):
            await service.async_refresh()
    # The actual write succeeded, but this owner cannot certify its outcome.
    assert (await _saved(hass))["static"] == ["light.second"]
    assert await _capture(service) is None
    assert not await _current(service, before)
    with pytest.raises(OSError):
        await service.async_refresh()
    hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
    replacement = await documents.async_setup_filter_documents(hass)
    assert await _capture(replacement) is None
    await replacement.async_refresh()
    assert await _capture(replacement) is not None
    assert not await _current(replacement, before)


async def test_final_index_failure_refuses_until_confirmed_retry(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A confirmed document cannot certify a failed enclosing index publication."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    # Change real index bytes: unchanged old bytes could validly confirm after
    # Core swallowed a writer error, which would not exercise index failure.
    await service.async_report_browser("lovelace")
    await _save_changed_source(hass, service)
    original_write = Store._async_write_data

    async def refused_index(store: Any, data: Any) -> None:
        if store.key == documents.INDEX_KEY:
            raise WriteError("controlled changed-index refusal")
        await original_write(store, data)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", refused_index)
        with pytest.raises(OSError):
            await service.async_refresh()
    assert (await _saved(hass))["static"] == ["light.second"]
    assert await _capture(service) is None
    assert not await _current(service, before)
    await service.async_refresh()
    current = await _capture(service)
    assert current is not None and await _current(service, current)
    assert current.documents[0].static == ("light.second",)


async def test_capture_is_all_or_none_and_normalizes_requested_dashboards(
    service: Any,
) -> None:
    """One unavailable dashboard cannot yield a partially certified read set."""
    before = await _capture(service)
    assert before is not None
    async with service.lock:
        assert service.capture_published_read_fence([]) is None
        assert service.capture_published_read_fence(["lovelace", "missing"]) is None
        assert service.capture_published_read_fence(["lovelace", "lovelace"]) == before


@pytest.mark.parametrize("change", ["static_disappears", "candidate_appears"])
async def test_state_existence_change_refuses_pending_literal_analysis(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """State existence changes invalidate literal STATIC and candidate facts."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    if change == "candidate_appears":
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(_config("sensor.future"))
        )
        await hass.async_block_till_done()
        await service.async_refresh()

        def update() -> Any:
            return hass.states.async_set("sensor.future", "1")

        expected = ("sensor.future",)
    else:

        def update() -> Any:
            return hass.states.async_remove("light.first")

        expected = ()
    before = await _capture(service)
    assert before is not None
    await _deliver_input_event(hass, "state_changed", update)
    assert not await _current(service, before)
    assert await _capture(service) is None
    await service.async_refresh()
    current = await _capture(service)
    assert current is not None and await _current(service, current)
    assert current.documents[0].static == expected
    assert tuple((await _saved(hass))["static"]) == expected


async def test_ordinary_state_value_update_preserves_publication(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Changing a literal's value leaves its analyzed existence unchanged."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    await _deliver_input_event(
        hass, "state_changed", lambda: hass.states.async_set("light.first", "on")
    )
    assert await _current(service, before)
    assert await _capture(service) == before
    await service.async_refresh()
    assert await _current(service, before)


@pytest.mark.parametrize("input_kind", ["state", "registry"])
async def test_first_dashboard_load_fences_inputs_absent_from_previous_documents(
    core: Core, monkeypatch: pytest.MonkeyPatch, input_kind: str
) -> None:
    """First analysis cannot associate a fence predating new input existence."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    path = "dashboard-first-readiness"
    await core.dashboard(path)
    await (
        core.hass.data[LOVELACE_DATA]
        .dashboards[path]
        .async_save(_config("sensor.late"))
    )
    await core.service.async_set_panel_scope("new-readiness-panel", path, None)
    await core.hass.async_block_till_done()
    assert await core.service.async_get_document(path) is None
    entered, release = asyncio.Event(), asyncio.Event()
    original_load = documents.async_load_dashboard

    async def held_source(hass: HomeAssistant, key: str, **kwargs: Any) -> Any:
        loaded = await original_load(hass, key, **kwargs)
        if key == path:
            entered.set()
            await release.wait()
        return loaded

    with monkeypatch.context() as patch:
        patch.setattr(documents, "async_load_dashboard", held_source)
        task = asyncio.create_task(core.service.async_refresh())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            if input_kind == "state":
                await _deliver_input_event(
                    core.hass,
                    "state_changed",
                    lambda: core.hass.states.async_set("sensor.late", "1"),
                )
            else:
                await _deliver_input_event(
                    core.hass,
                    "entity_registry_updated",
                    lambda: er.async_get(core.hass).async_get_or_create(
                        "sensor", "test", "late", suggested_object_id="late"
                    ),
                )
            release.set()
            await asyncio.wait_for(task, 5)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    assert (await _saved(core.hass, path))["static"] == ["sensor.late"]
    assert await _capture(core.service, path) is None
    await core.service.async_refresh()
    current = await _capture(core.service, path)
    assert current is not None and await _current(core.service, current), (
        core.service.diagnostics(),
        await core.service.async_get_document(path),
    )
    assert current.documents[0].static == ("sensor.late",)


async def test_confirmed_manual_pin_renews_read_fence_without_reanalysis(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manual revision changes stale a read while preserving source readiness."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await _capture(service)
    assert before is not None
    document = await service.async_get_document("lovelace")
    assert (await _edit(service, document))["changed"] is True
    current = await _capture(service)
    assert current is not None and await _current(service, current)
    assert not await _current(service, before)
    old, new = before.documents[0], current.documents[0]
    assert new.static == old.static
    assert new.source_hash == old.source_hash
    assert new.edit_revision == old.edit_revision + 1
    assert new.revision == old.revision + 1
    assert (await _saved(hass))["pins"] == ["light.second"]


async def test_registration_replaced_between_registry_snapshot_and_first_load(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first load cannot certify metadata superseded before source loading."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    path = "dashboard-registration-readiness"
    created = await core.dashboard(path)
    await core.service.async_set_panel_scope("new-registration-panel", path, None)
    await core.hass.async_block_till_done()
    assert await core.service.async_get_document(path) is None
    entered, release = asyncio.Event(), asyncio.Event()
    original_home = core.service._home

    async def held_home(panel: dict[str, Any]) -> str:
        home = await original_home(panel)
        if home == path:
            # The owner has already captured Core's registry metadata, and has
            # not yet captured its first source lifetime fence for this path.
            entered.set()
            await release.wait()
        return home

    with monkeypatch.context() as patch:
        patch.setattr(core.service, "_home", held_home)
        task = asyncio.create_task(core.service.async_refresh())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            await _dashboard(core.admin, "delete", dashboard_id=created["id"])
            recreated = await _dashboard(
                core.admin,
                "create",
                url_path=path,
                title="Replacement registered dashboard",
                mode="storage",
                require_admin=False,
                show_in_sidebar=True,
            )
            assert recreated["id"] == created["id"]
            await (
                core.hass.data[LOVELACE_DATA]
                .dashboards[path]
                .async_save(_config("light.static"))
            )
            release.set()
            await asyncio.wait_for(task, 5)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    assert (await _saved(core.hass, path))["static"] == ["light.static"]
    assert await _capture(core.service, path) is None
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    current = await _capture(core.service, path)
    assert current is not None and await _current(core.service, current)


async def test_external_only_input_renews_readiness_without_changing_raw_core_identity(
    dependency: DependencyCaller,
) -> None:
    """The combined internal basis participates even when STATIC and Core match."""
    caller, owner = dependency, dependency.core.service
    before = await _capture(owner)
    assert before is not None and await _current(owner, before)
    old_document = await caller.document()
    caller.replace(_definitions("D"))
    await owner.async_refresh(reason="dependency_changed")
    changed = await caller.document()
    current = await _capture(owner)
    assert current is not None and await _current(owner, current)
    assert not await _current(owner, before)
    assert current != before
    assert changed["source_hash"] != old_document["source_hash"]
    assert changed["audit_generation"] == old_document["audit_generation"] + 1
    for field in ("source_binding", "static", "effective", "revision"):
        assert changed[field] == old_document[field], field
    assert current.documents[0].source_hash == before.documents[0].source_hash
    assert changed == await caller.disk()

    assert (await _report(caller.core.admin, read=["sensor.broad_000"]))[
        "accepted"
    ] == 1
    assert await _current(owner, current)
    await owner.async_refresh()
    assert await _capture(owner) == current
    assert await _current(owner, current)
    assert "sensor.broad_000" in (await caller.disk())["raw_observations"]["ids"]


@pytest.mark.parametrize("boundary", ["source", "analysis"])
async def test_resource_change_during_external_load_cannot_bless_old_snapshot(
    dependency: DependencyCaller,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    """Core's real resource event fences captured C before D is reanalyzed."""
    caller, owner = dependency, dependency.core.service
    before = await _capture(owner)
    assert before is not None
    initial = await caller.document()
    entered, release = asyncio.Event(), asyncio.Event()
    original = (
        documents.async_load_dashboard
        if boundary == "source"
        else documents.async_analyze_dashboard
    )

    async def held(*args: Any, **kwargs: Any) -> Any:
        captured = await original(*args, **kwargs)
        entered.set()
        await release.wait()
        return captured

    with monkeypatch.context() as patch:
        patch.setattr(
            documents,
            "async_load_dashboard"
            if boundary == "source"
            else "async_analyze_dashboard",
            held,
        )
        task = asyncio.create_task(owner.async_refresh())
        try:
            await asyncio.wait_for(entered.wait(), 5)
            old_context = owner.context_fence("lovelace")
            caller.replace(_definitions("D"))
            resources = caller.core.hass.data[LOVELACE_DATA].resources
            await resources.async_create_item(
                {"res_type": "module", "url": "/local/readiness-dependency.js"}
            )
            assert owner.context_fence("lovelace") != old_context
            release.set()
            await asyncio.wait_for(task, 5)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    assert await _capture(owner) is None
    assert not await _current(owner, before)
    held_document = await caller.document()
    assert held_document["source_hash"] == initial["source_hash"]
    assert held_document["static"] == initial["static"]
    assert held_document == await caller.disk()
    await owner.async_refresh()
    current = await _capture(owner)
    assert current is not None and await _current(owner, current)
    assert not await _current(owner, before)
    final = await caller.document()
    assert final["source_hash"] != initial["source_hash"]
    assert final["source_binding"] == initial["source_binding"]
    assert final["static"] == initial["static"]
    assert final == await caller.disk()
