"""Authoritative one-ID edits through the actual document and Core Store owner."""

import asyncio
import copy
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service


async def _authorized() -> bool:
    return True


async def _edit(service: Any, entity_id: str, mode: str, **kwargs: Any) -> Any:
    current = await service.async_get_document("lovelace")
    return await service.manual.async_set_manual_mode(
        "lovelace",
        entity_id,
        mode,
        **(
            {
                "incarnation": current["incarnation"],
                "edit_revision": current.get("edit_revision", 0),
                "actor_id": "server-admin",
                "authorize": _authorized,
            }
            | kwargs
        ),
    )


async def test_redundant_pin_and_noop_preserve_effective_revision_and_attribution(
    hass: HomeAssistant, service: Any
) -> None:
    original = await service.async_get_document("lovelace")
    changed = await _edit(service, "light.first", "pinned")
    assert changed["edit_revision"] == 1 and changed["changed"] is True
    assert changed["revision"] == original["revision"]
    pinned = await service.async_get_document("lovelace")
    assert pinned["manual_entries"]["light.first"]["actor"] == "server-admin"
    unchanged = await _edit(service, "light.first", "pinned", actor_id="another-admin")
    assert unchanged["changed"] is False
    assert await service.async_get_document("lovelace") == pinned
    stored = await Store(hass, 1, documents.storage_key("lovelace")).async_load()
    assert stored == pinned


async def test_simultaneous_same_edit_revision_yields_one_commit_one_conflict(
    service: Any,
) -> None:
    current = await service.async_get_document("lovelace")
    outcomes = await asyncio.gather(
        _edit(service, "light.first", "pinned", edit_revision=current["edit_revision"]),
        _edit(
            service, "light.second", "pinned", edit_revision=current["edit_revision"]
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(item, dict) for item in outcomes) == 1
    refusals = [
        item
        for item in outcomes
        if isinstance(item, entity_filter_seed_schema.ManualEditError)
    ]
    assert len(refusals) == 1 and refusals[0].code == "conflict"
    assert len((await service.async_get_document("lovelace"))["pins"]) == 1


async def test_registry_only_admission_unknown_refusal_and_missing_cleanup(
    hass: HomeAssistant, service: Any
) -> None:
    entity = er.async_get(hass).async_get_or_create("sensor", "test", "manual-only")
    assert hass.states.get(entity.entity_id) is None
    await _edit(service, entity.entity_id, "pinned")
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="unknown_entity"
    ):
        await _edit(service, "sensor.never_existed", "pinned")
    er.async_get(hass).async_remove(entity.entity_id)
    await _edit(service, entity.entity_id, "automatic")
    assert (
        entity.entity_id not in (await service.async_get_document("lovelace"))["pins"]
    )


async def test_static_exclusion_needs_analyzed_id_bound_confirmation(
    service: Any,
) -> None:
    current = await service.async_get_document("lovelace")
    async with service.lock:
        token = service.manual.manual_exclusion_confirmation(current, "light.first")
        assert token is not None and len(token) == 64
        assert (
            service.manual.manual_exclusion_confirmation(current, "light.second")
            is None
        )
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="exclusion_confirmation_required",
    ):
        await _edit(service, "light.first", "excluded")
    await _edit(service, "light.first", "excluded", exclusion_confirmation=token)
    current = await service.async_get_document("lovelace")
    assert current["exclusions"] == ["light.first"]


async def test_real_pending_name_membership_change_refuses_formerly_nonstatic_exclusion(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    hass.states.async_set("sensor.new_member", "1", {"friendly_name": "Other"})
    config = {
        "views": [
            {
                "cards": [
                    {"type": "entities", "entities": ["light.first"]},
                    {
                        "type": "custom:auto-entities",
                        "filter": {
                            "include": [{"domain": "sensor", "name": "Selected *"}]
                        },
                    },
                ]
            }
        ]
    }
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(config)
    await service.async_refresh()
    original = await service.async_get_document("lovelace")
    assert "sensor.new_member" not in original["static"]
    hass.states.async_set("sensor.new_member", "1", {"friendly_name": "Selected A"})
    await hass.async_block_till_done()
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="analysis_unavailable"
    ):
        await _edit(service, "sensor.new_member", "excluded")
    assert await service.async_get_document("lovelace") == original


async def test_analysis_c_paused_save_d_does_not_certify_old_static(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    entered, resume = asyncio.Event(), asyncio.Event()
    analyze = documents.async_analyze_dashboard

    async def paused(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await resume.wait()
        return await analyze(*args, **kwargs)

    monkeypatch.setattr(documents, "async_analyze_dashboard", paused)
    task = asyncio.create_task(service.async_refresh())
    await entered.wait()
    try:
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(
                {
                    "views": [
                        {"cards": [{"type": "entities", "entities": ["light.second"]}]}
                    ]
                }
            )
        )
        await asyncio.sleep(0)
    finally:
        resume.set()
    await task
    current = await service.async_get_document("lovelace")
    assert current["static"] == ["light.first"]
    async with service.lock:
        assert (
            service.manual.manual_exclusion_confirmation(current, "light.first") is None
        )
    monkeypatch.setattr(documents, "async_analyze_dashboard", analyze)
    await service.async_refresh()
    current = await service.async_get_document("lovelace")
    assert current["static"] == ["light.second"]
    async with service.lock:
        assert (
            service.manual.manual_exclusion_confirmation(current, "light.second")
            is not None
        )


async def test_authorization_refusal_and_legacy_defaults_preserve_document(
    service: Any,
) -> None:
    async with service.lock:
        service.documents["lovelace"].pop("edit_revision")
        service.documents["lovelace"].pop("manual_entries")
    original = copy.deepcopy(await service.async_get_document("lovelace"))

    async def refused() -> bool:
        return False

    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="unauthorized"):
        await _edit(service, "light.first", "pinned", authorize=refused)
    assert await service.async_get_document("lovelace") == original
    result = await _edit(service, "light.first", "pinned")
    assert result["edit_revision"] == 1


@pytest.mark.parametrize("edit_revision", [True, -1, 2**53])
async def test_invalid_edit_counter_fails_before_mutation(
    service: Any, edit_revision: Any
) -> None:
    original = await service.async_get_document("lovelace")
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="invalid_edit"):
        await _edit(service, "light.first", "pinned", edit_revision=edit_revision)
    assert await service.async_get_document("lovelace") == original


@pytest.mark.parametrize(
    "patch",
    [
        {"edit_revision": True},
        {"edit_revision": -1},
        {"edit_revision": 2**53},
        {
            "manual_entries": {
                "light.first": {
                    "mode": [],
                    "actor": "admin",
                    "at": "2026-11-13T12:00:00+00:00",
                }
            }
        },
        {
            "manual_entries": {
                "light.first": {
                    "mode": {},
                    "actor": "admin",
                    "at": "2026-11-13T12:00:00+00:00",
                }
            }
        },
        {
            "manual_entries": {
                "light.first": {
                    "mode": "pinned",
                    "actor": "admin",
                    "at": "2026-11-13T12:00:00+00:00",
                }
            }
        },
        {
            "pins": ["light.first"],
            "manual_entries": {
                "light.first": {
                    "mode": "pinned",
                    "actor": "",
                    "at": "2026-11-13T12:00:00+00:00",
                }
            },
        },
        {
            "pins": ["light.first"],
            "manual_entries": {
                "light.first": {"mode": "pinned", "actor": "admin", "at": "invalid"}
            },
        },
    ],
)
async def test_malformed_persisted_manual_document_fails_closed_without_rewrite(
    hass: HomeAssistant, service: Any, patch: dict[str, Any]
) -> None:
    stored = await service.async_get_document("lovelace")
    service.async_stop()
    stored.update(patch)
    key = documents.storage_key("lovelace")
    await Store[dict[str, Any]](hass, 1, key).async_save(stored)
    path = Path(hass.config.path(".storage", key))
    original_bytes = await hass.async_add_executor_job(path.read_bytes)
    restarted = documents.EntityFilterDocuments(hass)
    await restarted.async_load()
    await restarted.async_refresh()
    restarted.async_stop()
    assert await restarted.async_get_document("lovelace") is None
    assert restarted.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
    assert await hass.async_add_executor_job(path.read_bytes) == original_bytes


async def test_legacy_document_reload_defaults_without_fabricating_actor_or_write(
    hass: HomeAssistant, service: Any
) -> None:
    service.async_stop()
    await hass.async_block_till_done()
    legacy = await service.async_get_document("lovelace")
    legacy.pop("edit_revision")
    legacy.pop("manual_entries")
    legacy["pins"] = ["light.first"]
    key = documents.storage_key("lovelace")
    await Store[dict[str, Any]](hass, 1, key).async_save(legacy)
    path = Path(hass.config.path(".storage", key))
    original_bytes = await hass.async_add_executor_job(path.read_bytes)
    restarted = documents.EntityFilterDocuments(hass)
    await restarted.async_load()
    migrated = await restarted.async_get_document("lovelace")
    assert migrated == legacy | {
        "edit_revision": 0,
        "manual_entries": {},
        "analysis_available": False,
    }
    assert await hass.async_add_executor_job(path.read_bytes) == original_bytes
    async with restarted.lock:
        assert (
            restarted.manual.manual_exclusion_confirmation(migrated, "light.first")
            is None
        )
