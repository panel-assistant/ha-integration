"""Keep unresolved attributed rename conflicts visible through stored lifecycles."""

import builtins
import copy
import json
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import (
    WsFactory,
    _current,
    _edit,
    _request,
    _settle,
    _setup,
)
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_manual_rework import (
    _fail_file_write,
    _named_dashboard,
    _named_edit,
)
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core


async def _replace(hass: HomeAssistant, previous: Any) -> Any:
    """Use actual setup/load for an explicit same-HA service replacement."""
    previous.async_stop()
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    return await documents.async_setup_filter_documents(hass)


async def _durable(hass: HomeAssistant, dashboard: str = "lovelace") -> Any:
    return await Store[dict[str, Any]](
        hass, 1, documents.storage_key(dashboard), read_only=True
    ).async_load()


@pytest.mark.parametrize("timing", ["control", "one_burst", "after_conflict"])
async def test_first_conflict_survives_chain_refresh_and_service_replacement(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    timing: str,
) -> None:
    """A later real rename cannot erase or reinterpret historical attribution."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    if timing != "control":
        await _edit(client, "sensor.destination", "excluded")
        hass.states.async_remove("sensor.destination")
        await _settle(hass)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    registry = er.async_get(hass)
    middle = "sensor.middle" if timing == "control" else "sensor.destination"
    registry.async_update_entity(original, new_entity_id=middle)
    await hass.async_block_till_done()
    if timing == "after_conflict":
        await service.async_refresh()
        assert (await _current(client))["document"]["unavailable"] == "manual_conflict"
    registry.async_update_entity(middle, new_entity_id="sensor.final")
    await hass.async_block_till_done()
    assert registry.async_get("sensor.final") is not None
    assert registry.async_get(original) is None
    assert registry.async_get(middle) is None
    await service.async_refresh()
    after = await service.async_get_document("lovelace")
    assert await _durable(hass) == after
    if timing == "control":
        assert "manual_conflict" not in after
        assert after["pins"] == ["sensor.final"]
        assert after["manual_entries"] == {
            "sensor.final": before["manual_entries"][original]
        }
        assert after["edit_revision"] == before["edit_revision"] + 1
    else:
        assert "manual_conflict" in after
        marker = after["manual_conflict"]
        assert marker == {
            "old": original,
            "new": middle,
            "source": {
                "entry": before["manual_entries"][original],
                "pinned": True,
                "excluded": False,
            },
            "destination": {
                "entry": before["manual_entries"][middle],
                "pinned": False,
                "excluded": True,
            },
        }
        assert {
            key: value for key, value in after.items() if key != "manual_conflict"
        } == before
        assert (await _current(client))["document"]["unavailable"] == "manual_conflict"

    service = await _replace(hass, service)
    try:
        if timing != "control":
            assert service.diagnostics()["unavailable"]["lovelace"] == "manual_conflict"
        await service.async_refresh()
        restored = await service.async_get_document("lovelace")
        # A reload invalidates analysis authority in memory without changing disk.
        assert await _durable(hass) == (restored if timing == "control" else after)
        if timing == "control":
            assert restored["pins"] == ["sensor.final"]
            assert restored["manual_entries"] == after["manual_entries"]
            assert (await _current(client))["document"]["unavailable"] is None
        else:
            assert restored == {**after, "analysis_available": False}
            state = (await _current(client))["document"]
            assert state["unavailable"] == "manual_conflict"
            assert state["analysis_available"] is False
            assert state["last_good"] is True
            # New saved source and repeated ordinary refresh cannot silently
            # claim that this unresolved historical conflict has recovered.
            await (
                hass.data[LOVELACE_DATA]
                .dashboards[None]
                .async_save(
                    {
                        "views": [
                            {
                                "cards": [
                                    {"type": "entities", "entities": ["sensor.final"]}
                                ]
                            }
                        ]
                    }
                )
            )
            await hass.async_block_till_done()
            await service.async_refresh()
            await service.async_refresh()
            assert await service.async_get_document("lovelace") == {
                **after,
                "analysis_available": False,
            }
            assert await _durable(hass) == after
            assert (await _current(client))["document"][
                "unavailable"
            ] == "manual_conflict"
    finally:
        service.async_stop()


async def test_manual_noop_and_unrelated_edit_do_not_resolve_conflict(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    core: Core,
) -> None:
    """Ordinary edit controls do not implicitly choose historical lineage policy."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await _settle(hass)
    before = await service.async_get_document("lovelace")
    marker = before["manual_conflict"]
    noop = await _edit(client, original, "pinned")
    assert noop["changed"] is False
    assert noop["edit_revision"] == before["edit_revision"]
    hass.states.async_set("sensor.unrelated", "3")
    changed = await _edit(client, "sensor.unrelated", "pinned")
    assert changed["changed"] is True
    assert changed["edit_revision"] == before["edit_revision"] + 1
    await service.async_refresh()
    after = await service.async_get_document("lovelace")
    assert after["manual_conflict"] == marker
    for entity_id in (original, "sensor.destination"):
        assert after["manual_entries"][entity_id] == before["manual_entries"][entity_id]
    assert original in after["pins"] and "sensor.destination" in after["exclusions"]
    assert await _durable(hass) == after
    assert (await _current(client))["document"]["unavailable"] == "manual_conflict"
    automatic = await _edit(client, original, "automatic")
    assert automatic["changed"] is True
    assert automatic["edit_revision"] == after["edit_revision"] + 1
    assert (await _report(core.admin, read=["sensor.unrelated"]))["accepted"] == 1
    await service.async_refresh()
    with_raw = await service.async_get_document("lovelace")
    assert "sensor.unrelated" in with_raw["raw_observations"]["ids"]
    assert with_raw["manual_conflict"] == marker
    assert original not in with_raw["pins"]
    assert with_raw["manual_entries"][original]["mode"] == "automatic"
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    await service.async_refresh()
    expired = await service.async_get_document("lovelace")
    assert "raw_observations" not in expired
    assert expired["manual_conflict"] == marker
    assert expired["manual_entries"] == with_raw["manual_entries"]
    assert expired["edit_revision"] == with_raw["edit_revision"]
    assert await _durable(hass) == expired
    assert (await _current(client))["document"]["unavailable"] == "manual_conflict"


async def test_conflict_write_failure_retries_without_changing_manual_intent(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Actual Core IO failure cannot publish a falsely durable conflict record."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    store = Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace"))
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await hass.async_block_till_done()
    with monkeypatch.context() as patch:
        _fail_file_write(patch, store.path)
        with pytest.raises(OSError):
            await service.async_refresh()
    assert await _durable(hass) == before
    assert await service.async_get_document("lovelace") == before
    await service.async_refresh()
    after = await service.async_get_document("lovelace")
    assert after["manual_conflict"]["old"] == original
    assert {
        key: value for key, value in after.items() if key != "manual_conflict"
    } == before
    assert await _durable(hass) == after
    restored = await _replace(hass, service)
    try:
        await restored.async_refresh()
        assert await restored.async_get_document("lovelace") == {
            **after,
            "analysis_available": False,
        }
        assert (await _current(client))["document"]["unavailable"] == "manual_conflict"
    finally:
        restored.async_stop()


async def test_conflict_is_archived_with_old_incarnation_not_inherited_by_recreation(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Actual route retirement conserves conflict attribution in its old archive."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    path = "dashboard-conflict"
    created = await _named_dashboard(hass, client, service, path, original)
    await _named_edit(client, path, original, "pinned")
    await _named_edit(client, path, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await _settle(hass)
    before = await service.async_get_document(path)
    assert before["manual_conflict"]["old"] == original
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await _settle(hass)
    assert await service.async_get_document(path) is None
    index = await Store[dict[str, Any]](hass, 1, documents.INDEX_KEY).async_load()
    locator = next(
        row for row in index["retired"] if row["incarnation"] == before["incarnation"]
    )
    archived = await Store[dict[str, Any]](hass, 1, locator["storage_key"]).async_load()
    assert archived["retired_at"]
    assert {
        key: value for key, value in archived.items() if key != "retired_at"
    } == before
    await _named_dashboard(hass, client, service, path, "sensor.destination")
    recreated = await service.async_get_document(path)
    assert recreated["incarnation"] != before["incarnation"]
    assert recreated["pins"] == [] and recreated["exclusions"] == []
    assert recreated["manual_entries"] == {}
    assert "manual_conflict" not in recreated
    assert (await _request(client, "get", dashboard=path))["document"][
        "unavailable"
    ] is None
    assert (
        await Store[dict[str, Any]](hass, 1, locator["storage_key"]).async_load()
        == archived
    )


@pytest.mark.parametrize("fault", ["null", "old_id", "entry", "oversize"])
async def test_invalid_stored_conflict_is_visible_not_silently_dropped(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """A malformed persisted marker cannot silently restore successful analysis."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await _settle(hass)
    stored = await _durable(hass)
    marker = copy.deepcopy(stored["manual_conflict"])
    if fault == "null":
        marker = None
    elif fault == "old_id":
        marker["old"] = "not-an-entity-id"
    elif fault == "entry":
        marker["source"]["entry"] = {"mode": "pinned"}
    else:
        marker["source"]["entry"]["actor"] = "x" * 4096
    stored["manual_conflict"] = marker
    service.async_stop()
    await Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace")).async_save(
        stored
    )
    restored = await _replace(hass, service)
    try:
        await restored.async_refresh()
        assert await restored.async_get_document("lovelace") is None
        assert restored.diagnostics()["unavailable"]["lovelace"] == "invalid_document"
        assert await _durable(hass) == stored
    finally:
        restored.async_stop()


async def test_valid_legacy_attribution_is_not_truncated_by_conflict_record(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Already valid persisted attribution fits the bounded first-conflict record."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    before = await _durable(hass)
    # Core accepts arbitrarily precise fractional seconds. This is persisted
    # legacy input, not a new manual edit timestamp generated by this service.
    at = "2026-11-13T00:00:00." + "0" * 5000 + "+00:00"
    before["manual_entries"][original]["at"] = at
    service.async_stop()
    await Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace")).async_save(
        before
    )
    service = await _replace(hass, service)
    try:
        await service.async_refresh()
        assert (await service.async_get_document("lovelace"))[
            "manual_entries"
        ] == before["manual_entries"]
        er.async_get(hass).async_update_entity(
            original, new_entity_id="sensor.destination"
        )
        await _settle(hass)
        current = await service.async_get_document("lovelace")
        assert "manual_conflict" in current
        record = current["manual_conflict"]
        assert len(json.dumps(record).encode()) > 4096
        assert record["source"]["entry"]["at"] == at
        assert current["manual_entries"] == before["manual_entries"]
        assert await _durable(hass) == current
        assert (await _current(client))["document"]["unavailable"] == "manual_conflict"
    finally:
        service.async_stop()


async def test_unreadable_committed_conflict_is_recovered_by_validated_replacement(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown confirmation keeps custody until the durable conflict is reconciled."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    await _edit(client, "sensor.destination", "excluded")
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    path = Store[dict[str, Any]](hass, 1, documents.storage_key("lovelace")).path
    er.async_get(hass).async_update_entity(original, new_entity_id="sensor.destination")
    await hass.async_block_till_done()
    failed_reads = 0

    def unreadable(filename: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal failed_reads
        if str(filename) == path:
            failed_reads += 1
            raise PermissionError("controlled unreadable committed conflict")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable, raising=False)
        with pytest.raises(OSError):
            await service.async_refresh()
        assert failed_reads == 2
    committed = await _durable(hass)
    assert "manual_conflict" in committed
    assert committed["manual_conflict"]["old"] == original
    assert {
        key: value for key, value in committed.items() if key != "manual_conflict"
    } == before
    assert await service.async_get_document("lovelace") == before
    # A new stale writer cannot run while actual durable outcome is unresolved.
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="storage_error"
    ):
        await service.manual.async_set_manual_mode(
            "lovelace",
            original,
            "automatic",
            incarnation=before["incarnation"],
            edit_revision=before["edit_revision"],
            actor_id="queued-admin",
            authorize=lambda: _authorized(),
        )
    restored = await _replace(hass, service)
    try:
        assert restored.diagnostics()["unavailable"]["lovelace"] == "manual_conflict"
        await restored.async_refresh()
        assert await restored.async_get_document("lovelace") == {
            **committed,
            "analysis_available": False,
        }
        assert await _durable(hass) == committed
        state = (await _current(client))["document"]
        assert state["unavailable"] == "manual_conflict"
        assert state["analysis_available"] is False
    finally:
        restored.async_stop()


async def _authorized() -> bool:
    return True
