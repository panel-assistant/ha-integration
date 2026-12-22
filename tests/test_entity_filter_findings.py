"""Attributed finding actions through the authoritative owner and real Core IO."""

import asyncio
import copy
import threading
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_document_schema as schema
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from custom_components.panel_assistant.const import DOMAIN
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service


async def _yes() -> bool:
    return True


def _broad_config(title: str = "C") -> dict[str, Any]:
    config = _config("light.first")
    config["title"] = title
    config["views"][0]["cards"].append(
        {
            "type": "custom:auto-entities",
            "filter": {"include": [{"entity_id": "sensor.broad_*"}]},
        }
    )
    return config


async def _broad(
    hass: HomeAssistant, service: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    for index in range(251):
        hass.states.async_set(f"sensor.broad_{index:03}", "0")
    await _save(hass, _broad_config())
    await _settle(hass)
    await service.async_refresh(reason="refresh")
    document = await service.async_get_document("lovelace")
    async with service.lock:
        rows = service.manual.finding_rows(document)
    finding = next(row for row in rows if row["type"] == "broad_selector")
    assert finding["size"] == 251 and finding["present"]
    assert len(finding["acceptance_confirmation"]) == 64
    assert document["static"] == ["light.first"]
    return document, finding


async def _action(
    service: Any,
    document: dict[str, Any],
    finding: dict[str, Any],
    action: str,
    **kwargs: Any,
) -> dict[str, Any]:
    return await service.manual.async_set_finding_action(
        "lovelace",
        finding["id"],
        action,
        incarnation=document["incarnation"],
        edit_revision=document["edit_revision"],
        actor_id="finding-admin",
        acceptance_confirmation=finding.get("acceptance_confirmation"),
        authorize=kwargs.pop("authorize", _yes),
        **kwargs,
    )


async def _current(service: Any, fid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    document = await service.async_get_document("lovelace")
    async with service.lock:
        rows = service.manual.finding_rows(document)
    return document, next(row for row in rows if row["id"] == fid)


async def _disk(hass: HomeAssistant) -> dict[str, Any]:
    return await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace"), read_only=True
    ).async_load()


async def _replacement(hass: HomeAssistant, service: Any) -> Any:
    service.async_stop()
    replacement = documents.EntityFilterDocuments(hass)
    await replacement.async_load()
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = replacement
    return replacement


async def test_acknowledge_noop_restore_preserve_attribution(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    hints = []
    remove = service.async_subscribe_documents(lambda: hints.append(True), lambda: None)
    try:
        result = await _action(service, before, finding, "acknowledge")
        assert (
            result["changed"] and result["edit_revision"] == before["edit_revision"] + 1
        )
        acknowledged, row = await _current(service, finding["id"])
        assert row["acknowledged"] and not row["accepted"]
        assert row["acknowledgement"]["actor"] == "finding-admin"
        assert (
            acknowledged["revision"] == before["revision"]
            and acknowledged["static"] == before["static"]
        )
        assert acknowledged == await _disk(hass)
        assert hints == [True]
        assert not (await _action(service, acknowledged, row, "acknowledge"))["changed"]
        assert await service.async_get_document("lovelace") == acknowledged
        assert hints == [True]
        restored = await _action(service, acknowledged, row, "restore")
        assert restored["changed"] and restored["revision"] == before["revision"]
        after, row = await _current(service, finding["id"])
        assert not row["acknowledged"] and not after["finding_acknowledgements"]
        assert after["edit_revision"] == before["edit_revision"] + 2 and hints == [
            True,
            True,
        ]
    finally:
        remove()


async def test_accept_expands_server_members_exclusions_win_and_restore_uses_provenance(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    # One exclusion that is not yet in static needs no special static confirmation.
    await service.manual.async_set_manual_mode(
        "lovelace",
        "sensor.broad_000",
        "excluded",
        incarnation=before["incarnation"],
        edit_revision=before["edit_revision"],
        actor_id="exclude-admin",
        authorize=_yes,
    )
    before, finding = await _current(service, finding["id"])
    result = await _action(service, before, finding, "accept")
    accepted, row = await _current(service, finding["id"])
    assert result["changed"] and accepted["revision"] == before["revision"] + 1
    assert accepted["static_base"] == ["light.first"] and len(accepted["static"]) == 252
    assert (
        "sensor.broad_000" not in accepted["effective"]
        and len(accepted["effective"]) == 251
    )
    assert (
        row["accepted"]
        and not row["acceptance_stale"]
        and row["acceptance"]["actor"] == "finding-admin"
    )
    assert accepted == await _disk(hass)
    assert not (await _action(service, accepted, row, "accept"))["changed"]
    await _action(service, accepted, row, "acknowledge")
    acknowledged, row = await _current(service, finding["id"])
    assert row["accepted"] and row["acknowledged"], (
        "acknowledge must not revoke accepted members"
    )
    await _action(service, acknowledged, row, "restore")
    restored, row = await _current(service, finding["id"])
    assert restored["static"] == ["light.first"] and restored["effective"] == [
        "light.first"
    ]
    assert (
        restored["exclusions"] == ["sensor.broad_000"]
        and not row["accepted"]
        and not row["acknowledged"]
    )
    assert restored == await _disk(hass)


async def test_saved_source_change_and_return_does_not_reactivate_approval(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")
    accepted, row = await _current(service, finding["id"])
    await _action(service, accepted, row, "acknowledge")
    for title in ("D", "C"):
        await _save(hass, _broad_config(title))
        await _settle(hass)
        await service.async_refresh(reason="refresh")
        changed, row = await _current(service, finding["id"])
        assert row["acceptance_stale"] and not row["accepted"] and row["acknowledged"]
        assert changed["static"] == ["light.first"]
    assert changed["source_hash"] == accepted["source_hash"]
    assert changed["source_revision"] > accepted["source_revision"]
    replacement = await _replacement(hass, service)
    await replacement.async_refresh(reason="refresh")
    reloaded, row = await _current(replacement, finding["id"])
    assert (
        row["acceptance_stale"]
        and row["acknowledged"]
        and reloaded["static"] == ["light.first"]
    )


async def test_absent_finding_intent_remains_visible_and_restorable(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")
    accepted, row = await _current(service, finding["id"])
    await _action(service, accepted, row, "acknowledge")
    await _save(hass, _config("light.first"))
    await _settle(hass)
    await service.async_refresh(reason="refresh")
    absent, row = await _current(service, finding["id"])
    assert not row["present"] and row["acknowledged"] and row["acceptance_stale"]
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="finding_not_acceptable"
    ):
        await _action(service, absent, row, "accept")
    await _action(service, absent, row, "restore")
    current = await service.async_get_document("lovelace")
    assert current["finding_acceptances"] == current["finding_acknowledgements"] == {}
    assert service.manual.finding_rows(current) == []
    assert current == await _disk(hass)


async def test_registry_recomputes_acceptance_preserving_attribution(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")
    accepted, row = await _current(service, finding["id"])
    attribution = row["acceptance"]
    hass.states.async_set("sensor.broad_new", "0")
    await _settle(hass)
    await service.async_refresh(reason="refresh")
    after, row = await _current(service, finding["id"])
    assert "sensor.broad_new" in after["static"] and row["size"] == 252
    assert (
        after["edit_revision"] == accepted["edit_revision"]
        and row["acceptance"] == attribution
    )
    assert after["source_hash"] == accepted["source_hash"]
    assert after["revision"] == accepted["revision"] + 1
    assert after == await _disk(hass)


@pytest.mark.parametrize("fault", ["source", "authorization", "stop"])
async def test_final_authorization_await_cannot_admit_stale_acceptance(
    hass: HomeAssistant, service: Any, fault: str
) -> None:
    before, finding = await _broad(hass, service)
    entered, release = asyncio.Event(), asyncio.Event()

    async def held() -> bool:
        entered.set()
        await release.wait()
        return fault != "authorization"

    task = asyncio.create_task(
        _action(service, before, finding, "accept", authorize=held)
    )
    try:
        await asyncio.wait_for(entered.wait(), 3)
        if fault == "source":
            await _save(hass, _broad_config("D"))
        elif fault == "stop":
            service.async_stop()
        release.set()
        with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
            await asyncio.wait_for(task, 3)
        assert (
            refused.value.code
            == {
                "source": "analysis_unavailable",
                "authorization": "unauthorized",
                "stop": "storage_error",
            }[fault]
        )
        stored = await _disk(hass)
        assert (
            stored["finding_acceptances"] == {}
            and stored["edit_revision"] == before["edit_revision"]
        )
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_double_cancel_keeps_confirmed_finding_intent_and_notifies_other_readers(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, finding = await _broad(hass, service)
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    entered, release = threading.Event(), threading.Event()
    writer = storage.write_utf8_file_atomic
    hints = []
    remove = service.async_subscribe_documents(lambda: hints.append(True), lambda: None)

    def held(*args: Any, **kwargs: Any) -> None:
        if str(args[0]) == str(path):
            entered.set()
            assert release.wait(5)
        writer(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "write_utf8_file_atomic", held)
        task = asyncio.create_task(_action(service, before, finding, "accept"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done() and hints == []
            assert (await service.async_get_document("lovelace"))[
                "edit_revision"
            ] == before["edit_revision"]
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            remove()
    current, row = await _current(service, finding["id"])
    assert current == await _disk(hass) and row["accepted"] and hints == [True]
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="conflict"):
        await _action(service, before, finding, "restore")


async def test_failed_actual_store_does_not_publish_finding_intent(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, finding = await _broad(hass, service)
    hints = []
    remove = service.async_subscribe_documents(lambda: hints.append(True), lambda: None)

    def failed(*args: Any, **kwargs: Any) -> None:
        raise WriteError("controlled finding write refusal")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(storage, "write_utf8_file_atomic", failed)
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="storage_error"
            ):
                await _action(service, before, finding, "accept")
        assert (
            await service.async_get_document("lovelace") == before == await _disk(hass)
        )
        assert hints == []
        assert (await _action(service, before, finding, "accept"))["changed"]
        assert hints == [True]
    finally:
        remove()


async def test_restore_with_failed_analysis_removes_only_accepted_provenance(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")

    async def failed(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("controlled analyzer unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(documents, "async_analyze_dashboard", failed)
        await service.async_refresh(reason="refresh")
    unavailable, row = await _current(service, finding["id"])
    assert (
        not unavailable["analysis_available"]
        and row["accepted"]
        and "acceptance_confirmation" not in row
    )
    await _action(service, unavailable, row, "restore")
    restored, row = await _current(service, finding["id"])
    assert restored["static"] == ["light.first"] and not row["accepted"]
    assert restored == await _disk(hass)


@pytest.mark.parametrize("limit", ["bytes", "ids"])
async def test_finding_metadata_limits_refuse_without_replacing_live_or_disk(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    before, finding = await _broad(hass, service)
    with monkeypatch.context() as patch:
        # The stored-document shape check lives in the schema module.
        if limit == "bytes":
            patch.setattr(schema, "MAX_MANUAL_METADATA_BYTES", 256)
        else:
            patch.setattr(documents, "MAX_ENTITY_IDS", 250)
            patch.setattr(schema, "MAX_ENTITY_IDS", 250)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="result_limit"
        ):
            await _action(service, before, finding, "accept")
    assert await service.async_get_document("lovelace") == before == await _disk(hass)
    assert (await _action(service, before, finding, "accept"))["changed"]


async def test_missing_broad_members_preserves_last_good(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.panel_assistant import entity_filter_analyzer as analyzer

    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")
    accepted, _ = await _current(service, finding["id"])
    with monkeypatch.context() as patch:
        # Real analyzer still reports broad251 but cannot retain its member map.
        patch.setattr(analyzer, "MAX_ENTITY_IDS", 250)
        await service.async_refresh(reason="refresh")
    unavailable, row = await _current(service, finding["id"])
    assert not unavailable["analysis_available"] and row["accepted"]
    assert "acceptance_confirmation" not in row
    assert (
        unavailable["static"] == accepted["static"]
        and unavailable["effective"] == accepted["effective"]
    )
    assert unavailable["finding_acceptances"] == accepted["finding_acceptances"]
    await _action(service, unavailable, row, "restore")
    restored, row = await _current(service, finding["id"])
    assert restored["static"] == ["light.first"] and not row["accepted"]


async def test_legacy_document_load_defaults_finding_provenance(
    hass: HomeAssistant, service: Any
) -> None:
    before, finding = await _broad(hass, service)
    # Public Store writes an existing-schema snapshot lacking optional fields.
    legacy = {
        k: v
        for k, v in before.items()
        if k not in {"static_base", "finding_acceptances", "finding_acknowledgements"}
    }
    await Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace")).async_save(
        legacy
    )
    replacement = await _replacement(hass, service)
    migrated = await replacement.async_get_document("lovelace")
    assert migrated["static_base"] == before["static"]
    assert migrated["finding_acceptances"] == migrated["finding_acknowledgements"] == {}
    await replacement.async_refresh(reason="refresh")
    migrated, row = await _current(replacement, finding["id"])
    await _action(replacement, migrated, row, "acknowledge")


@pytest.mark.parametrize(
    "fault", ["ack_group", "descriptor", "non_broad", "source_revision", "ids", "bytes"]
)
async def test_corrupt_persisted_finding_intent_is_unavailable_after_actual_store_load(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from custom_components.panel_assistant.entity_filter_analyzer import finding_id

    before, finding = await _broad(hass, service)
    await _action(service, before, finding, "accept")
    accepted, row = await _current(service, finding["id"])
    await _action(service, accepted, row, "acknowledge")
    acknowledged, _ = await _current(service, finding["id"])
    corrupted = copy.deepcopy(acknowledged)
    approval = corrupted["finding_acceptances"][finding["id"]]
    group, acknowledgement = next(iter(corrupted["finding_acknowledgements"].items()))
    if fault == "ack_group":
        corrupted["finding_acknowledgements"] = {"0" * 64: acknowledgement}
        assert group != "0" * 64
    elif fault == "descriptor":
        acknowledgement["finding"]["view"] = "another-view"
    elif fault == "non_broad":
        approval["finding"]["type"] = "broad_template"
        corrupted["finding_acceptances"] = {finding_id(approval["finding"]): approval}
    elif fault == "source_revision":
        approval["source_revision"] = True
    elif fault == "ids":
        second = copy.deepcopy(approval)
        second["finding"]["source"] += ".second"
        corrupted["finding_acceptances"][finding_id(second["finding"])] = second
    await Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace")).async_save(
        corrupted
    )
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    disk_bytes = await hass.async_add_executor_job(path.read_bytes)
    with monkeypatch.context() as patch:
        if fault == "ids":
            patch.setattr(documents, "MAX_ENTITY_IDS", 500)
            patch.setattr(schema, "MAX_ENTITY_IDS", 500)
        elif fault == "bytes":
            patch.setattr(schema, "MAX_MANUAL_METADATA_BYTES", 256)
        replacement = await _replacement(hass, service)
        assert await replacement.async_get_document("lovelace") is None
        assert (
            replacement.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
        )
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="not_found"
        ):
            await _action(replacement, acknowledged, finding, "restore")
    assert await hass.async_add_executor_job(path.read_bytes) == disk_bytes
