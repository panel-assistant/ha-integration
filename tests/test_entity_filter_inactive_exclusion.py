"""Activate historical exclusions through the real document owner and Core Store."""

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import (
    entity_filter_manual,
    entity_filter_retirement,
    entity_filter_seed_schema,
)
from tests.test_entity_filter_documents import (
    WsFactory,
    _config,
    _create_dashboard,
    _dashboard,
    _save,
    _settle,
)
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_rework import _fail_file_write
from tests.test_entity_filter_observations import Core, _report, _wait_saved
from tests.test_entity_filter_observations import core as core

HISTORICAL = {
    "reason": "panel_conflict",
    "source": "historical-panel-origin",
    "at": "2026-10-01T10:00:00+00:00",
}


async def _yes() -> bool:
    return True


async def _reload(hass: HomeAssistant, service: Any) -> Any:
    service.async_stop()
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    return await documents.async_setup_filter_documents(hass)


async def _persist_history(
    hass: HomeAssistant,
    service: Any,
    rows: Any,
    *,
    dashboard: str = "lovelace",
) -> Any:
    """Historical fixtures enter through persisted Store data, never an importer."""
    service.async_stop()
    # A canceled refresh retains custody until its write has been read back.
    # Finish that transaction before replacing its persisted historical data.
    await hass.async_block_till_done()
    before = await service.async_get_document(dashboard)
    before["inactive_exclusions"] = copy.deepcopy(rows)
    await Store(hass, 1, documents.storage_key(dashboard)).async_save(before)
    restored = await _reload(hass, service)
    # Establish current source/static proof using the normal analysis caller.
    await restored.async_refresh()
    return restored


async def _edit(
    service: Any,
    entity_id: str,
    mode: str = "excluded",
    *,
    dashboard: str = "lovelace",
    **changes: Any,
) -> dict[str, Any]:
    current = await service.async_get_document(dashboard)
    args = {
        "incarnation": current["incarnation"],
        "edit_revision": current["edit_revision"],
        "actor_id": "activating-admin",
        "authorize": _yes,
    } | changes
    return await service.manual.async_set_manual_mode(
        dashboard, entity_id, mode, **args
    )


async def _activate(
    service: Any, entity_id: str, *, dashboard: str = "lovelace", **changes: Any
) -> dict[str, Any]:
    current = await service.async_get_document(dashboard)
    args: dict[str, Any] = {
        "inactive_snapshot": entity_filter_manual.inactive_exclusion_snapshot(
            current, entity_id
        )
    }
    async with service.lock:
        confirmation = service.manual.manual_exclusion_confirmation(current, entity_id)
    if confirmation is not None:
        args["exclusion_confirmation"] = confirmation
    return await _edit(service, entity_id, dashboard=dashboard, **(args | changes))


async def _disk(hass: HomeAssistant, dashboard: str = "lovelace") -> Any:
    return await Store(hass, 1, documents.storage_key(dashboard)).async_load()


@pytest.mark.parametrize("entity_id", ["light.first", "light.second", "sensor.gone"])
async def test_activation_consumes_only_history_and_uses_current_admin_attribution(
    hass: HomeAssistant, service: Any, entity_id: str
) -> None:
    """A dormant ID is explicit authority, including when it no longer exists."""
    rows = {entity_id: HISTORICAL, "sensor.other": HISTORICAL}
    if entity_id == "light.second":
        await _edit(service, entity_id, "pinned", actor_id="previous-pin-admin")
    restored = await _persist_history(hass, service, rows)
    before = await restored.async_get_document("lovelace")
    assert before["exclusions"] == []
    assert before["inactive_exclusions"] == rows
    result = await _activate(restored, entity_id)
    after = await restored.async_get_document("lovelace")
    assert result["changed"] is True
    assert result["edit_revision"] == before["edit_revision"] + 1
    assert after["inactive_exclusions"] == {"sensor.other": HISTORICAL}
    assert entity_id not in after["pins"]
    assert after["exclusions"] == [entity_id]
    assert after["manual_entries"][entity_id]["mode"] == "excluded"
    assert after["manual_entries"][entity_id]["actor"] == "activating-admin"
    assert after["manual_entries"][entity_id]["at"] != HISTORICAL["at"]
    assert HISTORICAL["source"] not in json.dumps(after["manual_entries"])
    removed_effective = entity_id in before["effective"]
    assert after["revision"] == before["revision"] + removed_effective
    assert entity_id not in after["effective"]
    assert after == await _disk(hass)
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="conflict"):
        await _edit(
            restored,
            entity_id,
            edit_revision=before["edit_revision"],
            inactive_snapshot=entity_filter_manual.inactive_exclusion_snapshot(
                before, entity_id
            ),
        )
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="inactive_exclusion_not_found"
    ):
        await _edit(restored, entity_id, inactive_snapshot="0" * 64)


async def test_ordinary_modes_preserve_history_until_explicit_activation(
    hass: HomeAssistant, service: Any
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    for mode in ("pinned", "pinned", "automatic", "automatic"):
        await _edit(restored, "light.second", mode)
        current = await restored.async_get_document("lovelace")
        assert current["inactive_exclusions"] == {"light.second": HISTORICAL}
        assert current == await _disk(hass)
    before = await restored.async_get_document("lovelace")
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="inactive_confirmation_required",
    ):
        await _edit(restored, "light.second")
    assert await restored.async_get_document("lovelace") == before
    assert await _disk(hass) == before
    # Historical admission does not turn ordinary unknown IDs into accepted edits.
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="unknown_entity"
    ):
        await _edit(restored, "sensor.unrecorded")


@pytest.mark.parametrize("changed_field", ["reason", "source", "at"])
async def test_snapshot_binds_the_exact_persisted_dormant_row(
    hass: HomeAssistant, service: Any, changed_field: str
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    stale = entity_filter_manual.inactive_exclusion_snapshot(before, "light.second")
    updated = HISTORICAL | {
        changed_field: {
            "reason": "previously_served",
            "source": "another-historical-origin",
            "at": "2026-10-02T10:00:00+00:00",
        }[changed_field]
    }
    restored = await _persist_history(hass, restored, {"light.second": updated})
    current = await restored.async_get_document("lovelace")
    assert current["edit_revision"] == before["edit_revision"]
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="inactive_confirmation_required",
    ):
        await _edit(restored, "light.second", inactive_snapshot=stale)
    assert await restored.async_get_document("lovelace") == current
    assert await _disk(hass) == current


async def test_activation_requires_current_static_confirmation_and_source(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    restored = await _persist_history(hass, service, {"light.first": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    token = entity_filter_manual.inactive_exclusion_snapshot(before, "light.first")
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="exclusion_confirmation_required",
    ):
        await _edit(restored, "light.first", inactive_snapshot=token)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="exclusion_confirmation_required",
    ):
        await _activate(restored, "light.first", exclusion_confirmation="0" * 64)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _save(hass, _config("light.second"))
    await hass.async_block_till_done()
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="analysis_unavailable"
    ):
        await _activate(restored, "light.first")
    assert await restored.async_get_document("lovelace") == before
    assert await _disk(hass) == before
    await restored.async_refresh()
    await _activate(restored, "light.first")


@pytest.mark.parametrize("post_await_change", ["permission", "source"])
async def test_activation_rechecks_authority_after_await_before_consuming_history(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    post_await_change: str,
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)

    async def changed_authority() -> bool:
        if post_await_change == "permission":
            return False
        await _save(hass, _config("light.second"))
        await hass.async_block_till_done()
        return True

    code = (
        "unauthorized" if post_await_change == "permission" else "analysis_unavailable"
    )
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match=code):
        await _activate(restored, "light.second", authorize=changed_authority)
    assert await restored.async_get_document("lovelace") == before
    assert await _disk(hass) == before


@pytest.mark.parametrize("fault", ["write", "readback"])
async def test_failed_activation_keeps_dormant_intent_and_never_publishes(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    path = documents.storage_key("lovelace")
    previous = await hass.async_add_executor_job(
        lambda: Path(hass.config.path(".storage", path)).read_bytes()
    )
    hints: list[bool] = []
    remove = restored.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    with monkeypatch.context() as patch:
        if fault == "write":
            _fail_file_write(patch, Store(hass, 1, path).path)
        else:
            atomic = storage.write_utf8_file_atomic

            def replaced_by_previous(filename: Any, *args: Any, **kwargs: Any) -> None:
                atomic(filename, *args, **kwargs)
                if str(filename) == Store(hass, 1, path).path:
                    Path(filename).write_bytes(previous)

            patch.setattr(storage, "write_utf8_file_atomic", replaced_by_previous)
        try:
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="storage_error"
            ):
                await _activate(restored, "light.second")
            assert await restored.async_get_document("lovelace") == before
            assert await _disk(hass) == before
            assert hints == []
        finally:
            remove()
    await _activate(restored, "light.second")
    assert (await _disk(hass))["inactive_exclusions"] == {}


async def test_cancelled_activation_keeps_custody_until_consumption_is_confirmed(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    entered, release = asyncio.Event(), asyncio.Event()
    load = Store.async_load
    hints: list[bool] = []
    remove = restored.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )

    async def suspended_load(store: Any) -> Any:
        loaded = await load(store)
        if (
            store.key == documents.storage_key("lovelace")
            and loaded is not None
            and loaded.get("edit_revision") == before["edit_revision"] + 1
            and not entered.is_set()
        ):
            entered.set()
            await release.wait()
        return loaded

    first: asyncio.Task[Any] | None = None
    second: asyncio.Task[Any] | None = None
    with monkeypatch.context() as patch:
        patch.setattr(Store, "async_load", suspended_load)
        try:
            first = asyncio.create_task(_activate(restored, "light.second"))
            async with asyncio.timeout(5):
                await entered.wait()
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done()
            assert hints == []
            assert await restored.async_get_document("lovelace") == before
            second = asyncio.create_task(
                _edit(
                    restored,
                    "light.second",
                    incarnation=before["incarnation"],
                    edit_revision=before["edit_revision"],
                    inactive_snapshot=entity_filter_manual.inactive_exclusion_snapshot(
                        before, "light.second"
                    ),
                )
            )
            await asyncio.wait({second}, timeout=0.05)
            assert not second.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(first, 3)
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="conflict"
            ):
                await asyncio.wait_for(second, 3)
            current = await restored.async_get_document("lovelace")
            assert current["inactive_exclusions"] == {}
            assert current["exclusions"] == ["light.second"]
            assert current["edit_revision"] == before["edit_revision"] + 1
            assert current == await _disk(hass)
            assert hints == [True]
        finally:
            remove()
            release.set()
            await asyncio.gather(
                *(t for t in (first, second) if t), return_exceptions=True
            )


@pytest.mark.parametrize("conflicting", [False, True])
async def test_registry_rename_conserves_dormant_rows_through_reload(
    hass: HomeAssistant, service: Any, conflicting: bool
) -> None:
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", "test", "dormant-rename", suggested_object_id="dormant_old"
    ).entity_id
    rows = {old: HISTORICAL}
    destination = "sensor.dormant_destination"
    if conflicting:
        rows[destination] = HISTORICAL | {"source": "destination-origin"}
    restored = await _persist_history(hass, service, rows)
    before = await restored.async_get_document("lovelace")
    registry.async_update_entity(old, new_entity_id=destination)
    await _settle(hass)
    after = await restored.async_get_document("lovelace")
    if conflicting:
        assert after["inactive_exclusions"] == rows
        assert after["manual_conflict"]["old"] == old
        assert after["manual_conflict"]["new"] == destination
        assert HISTORICAL in after["manual_conflict"]["source"].values()
        assert rows[destination] in after["manual_conflict"]["destination"].values()
        assert after["edit_revision"] == before["edit_revision"]
    else:
        assert after["inactive_exclusions"] == {destination: HISTORICAL}
        assert after["edit_revision"] == before["edit_revision"] + 1
    assert after == await _disk(hass)
    reloaded = await _reload(hass, restored)
    assert (await reloaded.async_get_document("lovelace"))[
        "inactive_exclusions"
    ] == after["inactive_exclusions"]


async def test_archive_recreation_and_pin_adoption_never_inherit_dormant_authority(
    hass: HomeAssistant, service: Any, hass_ws_client: WsFactory
) -> None:
    client = await hass_ws_client(hass)
    dashboard = "dashboard-inactive-retirement"
    created = await _create_dashboard(hass, client, dashboard, "light.first")
    await service.async_set_panel_scope("historical-panel", dashboard, None)
    await _settle(hass)
    await _edit(service, "light.second", "pinned", dashboard=dashboard)
    restored = await _persist_history(
        hass, service, {"sensor.historical": HISTORICAL}, dashboard=dashboard
    )
    before = await restored.async_get_document(dashboard)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await _settle(hass)
    reloaded = await _reload(hass, restored)
    async with reloaded.lock:
        archive = await reloaded.retirement.async_get_retired(
            dashboard, before["incarnation"]
        )
    assert archive["inactive_exclusions"] == before["inactive_exclusions"]
    await _create_dashboard(hass, client, dashboard, "light.first")
    await _settle(hass)
    current = await reloaded.async_get_document(dashboard)
    assert current["incarnation"] != before["incarnation"]
    assert current.get("inactive_exclusions", {}) == {}
    await reloaded.retirement.async_adopt_retired_pins(
        dashboard,
        archive["incarnation"],
        retired_snapshot=entity_filter_retirement.retired_snapshot(archive),
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id="adopting-admin",
        authorize=_yes,
    )
    adopted = await reloaded.async_get_document(dashboard)
    assert adopted["pins"] == ["light.second"]
    assert adopted.get("inactive_exclusions", {}) == {}
    async with reloaded.lock:
        assert archive == await reloaded.retirement.async_get_retired(
            dashboard, before["incarnation"]
        )


@pytest.mark.parametrize(
    "rows",
    [
        [],
        {"invalid": HISTORICAL},
        {"sensor.old": None},
        {"sensor.old": HISTORICAL | {"reason": "unsupported"}},
        {"sensor.old": HISTORICAL | {"source": ""}},
        {"sensor.old": HISTORICAL | {"source": "x" * 129}},
        {"sensor.old": HISTORICAL | {"at": "invalid"}},
        {"sensor.old": HISTORICAL | {"actor": "invented-admin"}},
        {"sensor.old": {"reason": "panel_conflict", "at": HISTORICAL["at"]}},
    ],
)
async def test_malformed_dormant_metadata_is_quarantined_on_real_load(
    hass: HomeAssistant, service: Any, rows: Any
) -> None:
    restored = await _persist_history(hass, service, rows)
    assert restored.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
    assert await restored.async_get_document("lovelace") is None


@pytest.mark.parametrize("limit", ["count", "bytes", "active_overlap"])
async def test_dormant_limits_and_active_overlap_are_rejected_on_real_load(
    hass: HomeAssistant, service: Any, limit: str
) -> None:
    if limit == "active_overlap":
        await _edit(service, "light.second")
        rows = {"light.second": HISTORICAL}
    else:
        count = documents.MAX_ENTITY_IDS + 1 if limit == "count" else 6000
        rows = {
            f"sensor.old_{i}": HISTORICAL | {"source": "x" * 128} for i in range(count)
        }
        assert len(json.dumps(rows, separators=(",", ":")).encode()) > 1048576
    restored = await _persist_history(hass, service, rows)
    assert restored.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
    assert await restored.async_get_document("lovelace") is None


async def test_activation_leaves_source_and_diagnostic_raw_evidence_unchanged(
    core: Core,
) -> None:
    """Historical origin grants one edit; it does not become source evidence."""
    observed = "sensor.history_observation"
    core.hass.states.async_set(observed, "1")
    assert (await _report(core.admin, "lovelace", read=[observed]))["accepted"] == 1
    await _wait_saved(core.hass, "lovelace", {observed})
    restored = await _persist_history(
        core.hass, core.service, {"light.static": HISTORICAL}
    )
    before = await restored.async_get_document("lovelace")
    await _activate(restored, "light.static")
    after = await restored.async_get_document("lovelace")
    for field in (
        "raw_observations",
        "source_hash",
        "source_revision",
        "static",
        "observed",
        "report_day",
        "seeded",
    ):
        assert after[field] == before[field]
    assert after == await _disk(core.hass)


async def test_historical_fixture_preserves_an_inflight_refresh(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Installing historical data must finish an old owner's confirmed write."""
    # Change the source so the old owner has a real write to confirm.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _save(core.hass, _config("light.static", "light.new"))
    await core.hass.async_block_till_done()
    entered, release = asyncio.Event(), asyncio.Event()
    original_load, original_save = Store.async_load, Store.async_save
    original_drain = core.hass.async_block_till_done
    history_task = None

    async def load(store: Any) -> Any:
        if store.key == documents.storage_key("lovelace") and not entered.is_set():
            entered.set()
            await release.wait()
        return await original_load(store)

    async def save(store: Any, data: Any) -> None:
        await original_save(store, data)
        if data.get("inactive_exclusions") == {"light.static": HISTORICAL}:
            # The old fixture overwrites disk before draining its former owner.
            release.set()
            await refresh

    async def drain(*args: Any, **kwargs: Any) -> None:
        if asyncio.current_task() is history_task:
            release.set()
        await original_drain(*args, **kwargs)

    monkeypatch.setattr(Store, "async_load", load)
    monkeypatch.setattr(Store, "async_save", save)
    monkeypatch.setattr(core.hass, "async_block_till_done", drain)
    refresh = core.hass.async_create_task(core.service.async_refresh())
    try:
        async with asyncio.timeout(5):
            await entered.wait()
            history_task = asyncio.create_task(
                _persist_history(core.hass, core.service, {"light.static": HISTORICAL})
            )
            restored = await history_task
            await refresh
        saved = await _disk(core.hass)
        assert saved == await restored.async_get_document("lovelace")
        assert saved["inactive_exclusions"] == {"light.static": HISTORICAL}
    finally:
        release.set()
        await asyncio.gather(
            refresh,
            *([history_task] if history_task else []),
            return_exceptions=True,
        )
