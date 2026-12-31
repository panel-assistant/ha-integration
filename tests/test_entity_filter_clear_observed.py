"""Clear selected promoted evidence through the real document owner and Store."""

import asyncio
import builtins
import copy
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
from tests.test_entity_filter_findings import _action, _broad, _current
from tests.test_entity_filter_manual_rework import _fail_file_write
from tests.test_entity_filter_observations import Core, _begin, _binding, _report
from tests.test_entity_filter_observations import core as core

_SAFE = 2**53 - 1


async def _yes() -> bool:
    return True


async def _disk(hass: HomeAssistant) -> Any:
    return await Store(hass, 1, documents.storage_key("lovelace")).async_load()


async def _historical(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch, **changes: Any
) -> tuple[Any, dict[str, Any]]:
    """Start from validated historical persisted rows, not a promotion shortcut."""
    # Hold normal debounce while assertions compare the selected persisted rows.
    # Public refresh is invoked explicitly where that behavior is under test.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    service.async_stop()
    await hass.async_block_till_done()
    before = await service.async_get_document("lovelace")
    # Injected historical rows have not been analyzed by the replacement owner.
    before["analysis_available"] = False
    before.update(copy.deepcopy(changes))
    if "observed" not in changes:
        before["observed"] = {"sensor.learned": {"last_day": 7, "unfiltered": True}}
    before["report_day"] = changes.get("report_day", 8)
    before["effective"] = sorted(
        (set(before["static"]) | set(before["pins"]) | set(before["observed"]))
        - set(before["exclusions"])
    )
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(before)
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    restored = await documents.async_setup_filter_documents(hass)
    loaded = await restored.async_get_document("lovelace")
    assert loaded == before
    return restored, loaded


async def _selection(service: Any) -> dict[str, Any]:
    async with service.lock:
        before = await service.async_get_document("lovelace")
        return {
            "incarnation": before["incarnation"],
            "edit_revision": before["edit_revision"],
            "observed_snapshot": service.manual.clear_observed_confirmation(before)[
                "snapshot"
            ],
            "authorize": _yes,
        }


async def _clear(service: Any, **changes: Any) -> dict[str, Any]:
    return await service.manual.async_clear_observed(
        "lovelace", **(await _selection(service) | changes)
    )


async def test_clear_preserves_raw_manual_source_and_days_through_refresh_and_reload(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only selected promoted rows and their audit authority are discarded."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.hass.states.async_set("sensor.raw_only", "1")
    core.hass.states.async_set("sensor.pin", "1")
    assert (await _report(core.admin, read=["sensor.raw_only"], dropped=3))[
        "accepted"
    ] == 1
    await core.service.async_refresh()
    current = await core.service.async_get_document("lovelace")
    await core.service.manual.async_set_manual_mode(
        "lovelace",
        "sensor.pin",
        "pinned",
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id="prior-admin",
        authorize=_yes,
    )
    # Actual owner actions retain independent exclusion and finding attribution.
    core.hass.states.async_set("light.first", "1")
    current, finding = await _broad(core.hass, core.service)
    await core.service.manual.async_set_manual_mode(
        "lovelace",
        "sensor.broad_000",
        "excluded",
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id="exclude-admin",
        authorize=_yes,
    )
    current, finding = await _current(core.service, finding["id"])
    await _action(core.service, current, finding, "accept")
    current, finding = await _current(core.service, finding["id"])
    await _action(core.service, current, finding, "acknowledge")
    service, before = await _historical(
        core.hass,
        core.service,
        monkeypatch,
        # Inactive legacy intent enters through validated historical Store data.
        inactive_exclusions={
            "sensor.dormant": {
                "reason": "previously_served",
                "source": "previous-panel",
                "at": "2026-10-01T10:00:00+00:00",
            }
        },
        audits={"room": {"complete": True, "source_hash": "historical"}},
        seeded=["previous-panel"],
        report_day=19,
    )
    publications: list[str] = []
    unsubscribe = service.async_subscribe_documents(
        lambda: publications.append("changed"), lambda: None
    )
    old_fence = service.context_fence("lovelace")
    result = await _clear(service)
    after = await service.async_get_document("lovelace")
    assert result == {
        "dashboard": "lovelace",
        "incarnation": before["incarnation"],
        "edit_revision": before["edit_revision"] + 1,
        "revision": before["revision"] + 1,
        "audit_generation": before["audit_generation"] + 1,
        "changed": True,
        "cleared_observed": 1,
    }
    assert after["observed"] == {} and after["audits"] == {}
    assert service.context_fence("lovelace") != old_fence
    changed = {
        "observed",
        "audits",
        "audit_generation",
        "edit_revision",
        "effective",
        "revision",
        "last_change",
    }
    assert {k: v for k, v in after.items() if k not in changed} == {
        k: v for k, v in before.items() if k not in changed
    }
    assert set(after["raw_observations"]["ids"]) == {"sensor.raw_only"}
    assert after["pins"] == ["sensor.pin"]
    assert after["exclusions"] == ["sensor.broad_000"]
    assert after["inactive_exclusions"]["sensor.dormant"]["source"] == "previous-panel"
    assert after["finding_acknowledgements"] and after["finding_acceptances"]
    assert after["last_change"]["reasons"] == ["clear_observed"]
    assert after["last_change"]["removed"] == ["sensor.learned"]
    assert publications == ["changed"] and after == await _disk(core.hass)
    unsubscribe()
    await service.async_refresh()
    await core.reload()
    restored = await core.service.async_get_document("lovelace")
    for key in (
        "observed",
        "audits",
        "audit_generation",
        "edit_revision",
        "report_day",
        "raw_observations",
        "manual_entries",
        "pins",
        "exclusions",
        "inactive_exclusions",
        "finding_acknowledgements",
        "finding_acceptances",
        "static",
        "static_base",
        "source_binding",
        "source_hash",
        "source_revision",
        "seeded",
    ):
        assert restored[key] == after[key]
    # Reloaded evidence is last-good until the new owner analyzes its source.
    assert restored == {**(await _disk(core.hass)), "analysis_available": False}


async def test_overlapping_clear_changes_evidence_without_effective_revision(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Static membership remains while promoted retention and audit are removed."""
    service, before = await _historical(
        hass,
        service,
        monkeypatch,
        observed={"light.first": {"last_day": 0, "unfiltered": False}},
        audits={"room": {"complete": True}},
    )
    result = await _clear(service)
    after = await service.async_get_document("lovelace")
    assert result["changed"] and result["cleared_observed"] == 1
    assert after["revision"] == before["revision"]
    assert after["last_change"] == before["last_change"]
    assert after["effective"] == before["effective"]
    assert after["observed"] == {} and after["audits"] == {}
    assert after["edit_revision"] == before["edit_revision"] + 1
    assert after["audit_generation"] == before["audit_generation"] + 1
    assert after == await _disk(hass)
    repeated = await _clear(service)
    assert repeated["changed"] is False and repeated["cleared_observed"] == 0
    assert await service.async_get_document("lovelace") == after
    assert await _disk(hass) == after


async def test_empty_unindexed_owner_state_never_assures_or_writes_index(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The strict no-op authenticates without publishing any unrelated live state."""
    before = await service.async_get_document("lovelace")
    assert before["observed"] == {}
    path = Path(hass.config.path(".storage", documents.INDEX_KEY))
    initial_index = await hass.async_add_executor_job(path.read_bytes)
    service._indexed.clear()
    auth_calls: list[str] = []
    publications: list[str] = []
    service.async_subscribe_documents(
        lambda: publications.append("changed"), lambda: None
    )

    async def authorized() -> bool:
        auth_calls.append("current-admin")
        return True

    async def unexpected_write(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("empty clear attempted index assurance or storage")

    monkeypatch.setattr(service, "_save_index", unexpected_write)
    monkeypatch.setattr(Store, "async_save", unexpected_write)
    result = await _clear(service, authorize=authorized)
    assert result["changed"] is False and result["cleared_observed"] == 0
    assert auth_calls == ["current-admin"]
    assert publications == []
    assert await service.async_get_document("lovelace") == before
    assert await hass.async_add_executor_job(path.read_bytes) == initial_index


@pytest.mark.parametrize("field", ["revision", "audit_generation"])
@pytest.mark.parametrize("populated", [False, True])
async def test_unsafe_returned_counter_refuses_before_any_write(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    populated: bool,
) -> None:
    changes: dict[str, Any] = {field: _SAFE + 1}
    if not populated:
        changes["observed"] = {}
    service, before = await _historical(hass, service, monkeypatch, **changes)
    service._indexed.clear()
    saved = await _disk(hass)

    async def unexpected_write(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("counter refusal attempted index assurance or storage")

    monkeypatch.setattr(service, "_save_index", unexpected_write)
    monkeypatch.setattr(Store, "async_save", unexpected_write)
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="result_limit"):
        await _clear(service)
    assert await service.async_get_document("lovelace") == before
    assert await _disk(hass) == saved


@pytest.mark.parametrize("field", ["edit_revision", "revision", "audit_generation"])
async def test_required_counter_increment_is_preflighted_before_index_assurance(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
) -> None:
    service, before = await _historical(hass, service, monkeypatch, **{field: _SAFE})
    service._indexed.clear()

    async def unexpected_write(*_args: Any, **_kwargs: Any) -> None:
        pytest.fail("exhausted counter attempted index assurance or storage")

    monkeypatch.setattr(service, "_save_index", unexpected_write)
    monkeypatch.setattr(Store, "async_save", unexpected_write)
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="result_limit"):
        await _clear(service)
    assert await service.async_get_document("lovelace") == before
    assert await _disk(hass) == before


async def test_safe_max_effective_revision_is_not_incremented_for_static_overlap(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No revision headroom is required when the represented set cannot move."""
    service, before = await _historical(
        hass,
        service,
        monkeypatch,
        revision=_SAFE,
        observed={"light.first": {"last_day": 3}},
    )
    result = await _clear(service)
    assert result["changed"] is True and result["revision"] == _SAFE
    assert (await _disk(hass))["observed"] == {}
    assert (await service.async_get_document("lovelace"))["last_change"] == before[
        "last_change"
    ]


async def test_actual_write_refusal_has_no_publication_or_live_mutation(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, before = await _historical(hass, service, monkeypatch)
    publications: list[str] = []
    service.async_subscribe_documents(
        lambda: publications.append("changed"), lambda: None
    )
    path = Store(hass, 1, documents.storage_key("lovelace")).path
    with monkeypatch.context() as patch:
        _fail_file_write(patch, path)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await _clear(service)
    assert await service.async_get_document("lovelace") == before
    assert await _disk(hass) == before
    assert publications == []
    assert (await _clear(service))["changed"] is True
    assert publications == ["changed"]


async def test_cancelled_clear_retains_custody_through_confirmation_and_stale_writer(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    service, before = await _historical(hass, service, monkeypatch)
    selected = await _selection(service)
    entered, release = asyncio.Event(), asyncio.Event()
    load = Store.async_load
    publications: list[str] = []
    service.async_subscribe_documents(
        lambda: publications.append("changed"), lambda: None
    )

    async def suspended_load(store: Any) -> Any:
        value = await load(store)
        if (
            store.key == documents.storage_key("lovelace")
            and value is not None
            and value.get("edit_revision") == before["edit_revision"] + 1
            and value.get("observed") == {}
            and not entered.is_set()
        ):
            entered.set()
            await release.wait()
        return value

    first: asyncio.Task[Any] | None = None
    second: asyncio.Task[Any] | None = None
    with monkeypatch.context() as patch:
        patch.setattr(Store, "async_load", suspended_load)
        try:
            first = asyncio.create_task(
                service.manual.async_clear_observed("lovelace", **selected)
            )
            async with asyncio.timeout(5):
                await entered.wait()
            assert await service.async_get_document("lovelace") == before
            assert publications == []
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.wait({first}, timeout=0.05)
            assert not first.done()
            second = asyncio.create_task(
                service.manual.async_clear_observed("lovelace", **selected)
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
        finally:
            release.set()
            await asyncio.gather(
                *(task for task in (first, second) if task is not None),
                return_exceptions=True,
            )
    after = await service.async_get_document("lovelace")
    assert after["observed"] == {} and after["edit_revision"] == 1
    assert after == await _disk(hass)
    assert publications == ["changed"]


async def test_persistent_failed_confirmation_fences_stale_clear_until_replacement(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An uncertain committed clear cannot leave a stale writable live owner."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    service, before = await _historical(hass, service, monkeypatch)
    selected = await _selection(service)
    path = Store(hass, 1, documents.storage_key("lovelace")).path
    read_calls: list[str] = []
    publications: list[str] = []
    service.async_subscribe_documents(
        lambda: publications.append("changed"), lambda: None
    )

    def denied(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == path:
            read_calls.append(path)
            raise PermissionError("controlled clear confirmation failure")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", denied, raising=False)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await service.manual.async_clear_observed("lovelace", **selected)
        assert len(read_calls) == 2
        assert await service.async_get_document("lovelace") == before
        assert publications == []
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await service.manual.async_clear_observed("lovelace", **selected)
    committed = await _disk(hass)
    assert committed["observed"] == {}
    assert committed["edit_revision"] == before["edit_revision"] + 1
    recovered = documents.EntityFilterDocuments(hass)
    await recovered.async_load()
    assert await recovered.async_get_document("lovelace") == committed
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="storage_error"
    ):
        await service.manual.async_clear_observed("lovelace", **selected)


async def test_report_queued_after_clear_cannot_restore_promoted_rows(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Permitted later reads remain raw through persistence and public refresh."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.hass.states.async_set("sensor.learned", "1")
    service, before = await _historical(core.hass, core.service, monkeypatch)
    selected = await _selection(service)
    entered, release = asyncio.Event(), asyncio.Event()

    async def authorized() -> bool:
        entered.set()
        await release.wait()
        return True

    first: asyncio.Task[Any] | None = None
    queued: asyncio.Task[Any] | None = None
    try:
        first = asyncio.create_task(
            service.manual.async_clear_observed(
                "lovelace", **(selected | {"authorize": authorized})
            )
        )
        async with asyncio.timeout(5):
            await entered.wait()
        queued = asyncio.create_task(_report(core.admin, read=["sensor.learned"]))
        await asyncio.wait({queued}, timeout=0.05)
        assert not queued.done()
        release.set()
        assert (await asyncio.wait_for(first, 3))["changed"] is True
        assert (await asyncio.wait_for(queued, 3))["accepted"] == 1
    finally:
        release.set()
        await asyncio.gather(
            *(task for task in (first, queued) if task is not None),
            return_exceptions=True,
        )
    await service.async_refresh()
    await core.reload()
    after = await core.service.async_get_document("lovelace")
    assert after["observed"] == {} and after["audits"] == {}
    assert after["report_day"] == before["report_day"]
    assert set(after["raw_observations"]["ids"]) == {"sensor.learned"}
    assert after == {**(await _disk(core.hass)), "analysis_available": False}


async def test_old_bound_lease_remains_incomplete_after_clear_and_readback(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit-generation invalidation is enforced by the actual common caller."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.hass.states.async_set("sensor.learned", "1")
    service, _ = await _historical(core.hass, core.service, monkeypatch)
    context = await _begin(core.admin)
    before = await service.async_get_document("lovelace")
    result = await _clear(service)
    assert result["changed"] is True
    assert result["audit_generation"] == before["audit_generation"] + 1
    report = await _report(
        core.admin,
        read=["sensor.learned"],
        complete=True,
        **_binding(context),
    )
    assert report["accepted"] == 1
    assert report["audit"] == {"status": "incomplete", "reason": "stale_context"}
    after = await service.async_get_document("lovelace")
    assert after["raw_observations"]["ids"]["sensor.learned"]["context_status"] == (
        "stale_context"
    )
    assert after["observed"] == {} and after["audits"] == {}
    assert after["report_day"] == before["report_day"]
    await service.async_refresh()
    await core.reload()
    restored = await core.service.async_get_document("lovelace")
    assert restored["observed"] == {} and restored["audits"] == {}
    assert restored["report_day"] == before["report_day"]
    assert restored["audit_generation"] == after["audit_generation"]
    # Reloaded evidence is last-good until the new owner analyzes its source.
    assert restored == {**(await _disk(core.hass)), "analysis_available": False}
