"""Conserve committed intent when cancellation and confirmation failure coincide."""

import asyncio
import builtins
import json
import threading
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_conflict import WsFactory, _setup
from tests.test_entity_filter_manual_rework import (
    _named_dashboard,
    _named_edit,
    _pause_replacement,
)
from tests.test_entity_filter_manual_storage import _edit


async def _outcome(call: Awaitable[Any]) -> Any:
    """Keep expected refusal evidence without hiding a hung caller."""
    async with asyncio.timeout(5):
        return (await asyncio.gather(call, return_exceptions=True))[0]


def _describe(value: Any) -> Any:
    if isinstance(value, BaseException):
        return {"error": type(value).__name__, "code": getattr(value, "code", None)}
    return value


async def test_cancelled_committed_edit_survives_failed_confirmation_and_stale_edit(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lost caller plus one real read fault cannot admit an old edit counter."""
    before = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    original_bytes = await hass.async_add_executor_job(path.read_bytes)
    write_entered, write_settled = asyncio.Event(), asyncio.Event()
    read_entered = asyncio.Event()
    write_release, read_release = threading.Event(), threading.Event()
    read_failed = False

    def fail_one_confirmation_read(filename: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal read_failed
        if str(filename) == str(path) and not read_failed:
            read_failed = True
            hass.loop.call_soon_threadsafe(read_entered.set)
            assert read_release.wait(8), "confirmation reader was not released"
            raise PermissionError("controlled confirmation read failure")
        return builtins.open(filename, *args, **kwargs)

    first: asyncio.Task[Any] | None = None
    competing: asyncio.Task[Any] | None = None
    outcomes: list[Any] = []
    with monkeypatch.context() as patch:
        _pause_replacement(
            patch,
            hass,
            str(path),
            lambda data: (
                data.get("pins") == ["light.second"]
                and data.get("edit_revision") == before["edit_revision"] + 1
            ),
            write_entered,
            write_release,
            write_settled,
        )
        # Core's actual load_json wraps this underlying read error. Its public
        # Store save/load methods and the successful writer remain unchanged.
        patch.setattr(
            storage.json_util, "open", fail_one_confirmation_read, raising=False
        )
        try:
            first = asyncio.create_task(_edit(service, before))
            async with asyncio.timeout(5):
                await write_entered.wait()
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done()
            assert await hass.async_add_executor_job(path.read_bytes) == original_bytes

            competing = asyncio.create_task(_edit(service, before, "light.first"))
            await asyncio.wait({competing}, timeout=0.05)
            assert not competing.done()
            write_release.set()
            async with asyncio.timeout(5):
                await write_settled.wait()
                await read_entered.wait()

            # Independent physical bytes prove replacement succeeded after the
            # caller was cancelled, before the confirmation read is faulted.
            committed = json.loads(await hass.async_add_executor_job(path.read_bytes))[
                "data"
            ]
            assert committed["pins"] == ["light.second"]
            assert committed["edit_revision"] == before["edit_revision"] + 1
            assert await service.async_get_document("lovelace") == before
            assert not competing.done()
            read_release.set()
            async with asyncio.timeout(5):
                outcomes = await asyncio.gather(
                    first, competing, return_exceptions=True
                )
        finally:
            write_release.set()
            read_release.set()
            async with asyncio.timeout(5):
                await asyncio.gather(
                    *(task for task in (first, competing) if task is not None),
                    return_exceptions=True,
                )

    live = await service.async_get_document("lovelace")
    durable = await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace")
    ).async_load()
    reader = documents.EntityFilterDocuments(hass)
    await reader.async_load()
    restored = await reader.async_get_document("lovelace")
    print(
        "UNCERTAIN_WRITE_OBSERVATIONS "
        + json.dumps(
            {
                "committed_before_read_fault": committed,
                "caller_outcome": type(outcomes[0]).__name__,
                "caller_error": getattr(outcomes[0], "code", None),
                "competing_outcome": outcomes[1]
                if isinstance(outcomes[1], dict)
                else {
                    "error": type(outcomes[1]).__name__,
                    "code": getattr(outcomes[1], "code", None),
                },
                "live": live,
                "fresh_store": durable,
                "loaded_service": restored,
            },
            sort_keys=True,
        )
    )
    assert read_failed
    assert durable["pins"] == ["light.second"]
    assert durable["edit_revision"] == before["edit_revision"] + 1
    assert durable["manual_entries"]["light.second"]["actor"] == "independent-admin"
    assert isinstance(outcomes[1], entity_filter_seed_schema.ManualEditError)
    assert outcomes[1].code in {"conflict", "storage_error"}
    assert live == durable
    # Loading a new owner retains the durable facts as last-good until refresh.
    assert durable["analysis_available"] is True
    assert restored is not None
    assert restored["analysis_available"] is False
    assert restored == {**durable, "analysis_available": False}


async def test_persistent_confirmation_failure_fences_writers_until_validated_reload(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unreadable committed intent survives stale writers and failed replacement."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    write_entered, write_settled, read_entered = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    write_release, read_release = threading.Event(), threading.Event()
    controls = {"fail": True, "count": 0}

    def unreadable_confirmation(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == str(path) and controls["fail"]:
            controls["count"] += 1
            if controls["count"] == 1:
                hass.loop.call_soon_threadsafe(read_entered.set)
                assert read_release.wait(8), "confirmation reader was not released"
            raise PermissionError("controlled persistent confirmation read failure")
        return builtins.open(filename, *args, **kwargs)

    async def physical() -> bytes:
        return await hass.async_add_executor_job(path.read_bytes)

    first: asyncio.Task[Any] | None = None
    competing: asyncio.Task[Any] | None = None
    with monkeypatch.context() as patch:
        _pause_replacement(
            patch,
            hass,
            str(path),
            lambda data: (
                data.get("pins") == ["light.second"]
                and data.get("edit_revision") == before["edit_revision"] + 1
            ),
            write_entered,
            write_release,
            write_settled,
        )
        patch.setattr(storage.json_util, "open", unreadable_confirmation, raising=False)
        try:
            first = asyncio.create_task(_edit(service, before))
            async with asyncio.timeout(5):
                await write_entered.wait()
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done()
            competing = asyncio.create_task(_edit(service, before, "light.first"))
            await asyncio.wait({competing}, timeout=0.05)
            assert not competing.done()
            write_release.set()
            async with asyncio.timeout(5):
                await write_settled.wait()
                await read_entered.wait()
            committed_bytes = await physical()
            committed = json.loads(committed_bytes)["data"]
            assert committed["pins"] == ["light.second"]
            assert committed["edit_revision"] == before["edit_revision"] + 1
            assert not competing.done()
            read_release.set()
            async with asyncio.timeout(5):
                first_result, competing_result = await asyncio.gather(
                    first, competing, return_exceptions=True
                )
        finally:
            write_release.set()
            read_release.set()
            async with asyncio.timeout(5):
                await asyncio.gather(
                    *(task for task in (first, competing) if task is not None),
                    return_exceptions=True,
                )
        after_competitor = await physical()
        refresh_result = await _outcome(service.async_refresh())
        after_refresh = await physical()
        failed_replacement = documents.EntityFilterDocuments(hass)
        replacement_result = await _outcome(failed_replacement.async_load())
        after_replacement = await physical()
        old_retry_result = await _outcome(_edit(service, before, "light.first"))
        after_old_retry = await physical()

        controls["fail"] = False
        index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
        index_path = Path(index.path)
        index_bytes = await hass.async_add_executor_job(index_path.read_bytes)
        try:
            await index.async_remove()
            missing_index_replacement = documents.EntityFilterDocuments(hass)
            missing_index_result = await _outcome(
                missing_index_replacement.async_load()
            )
            old_after_missing_index = await _outcome(
                _edit(service, before, "light.first")
            )
        finally:
            await hass.async_add_executor_job(index_path.write_bytes, index_bytes)
        recovered = documents.EntityFilterDocuments(hass)
        await recovered.async_load()
        # Install the loaded replacement at the same binding production setup
        # uses, so subsequent writes attribute any new uncertainty to its owner.
        hass.data[documents.DOMAIN][documents.DATA_DOCUMENTS] = recovered
        recovered_document = await recovered.async_get_document("lovelace")
        old_after_recovery = await _outcome(_edit(service, before, "light.first"))
        recovered_stale = await _outcome(_edit(recovered, before, "light.first"))
        next_edit = await _outcome(_edit(recovered, recovered_document, "light.first"))
        final = await recovered.async_get_document("lovelace")
        final_disk = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace")
        ).async_load()

    print(
        "PERSISTENT_WRITE_OBSERVATIONS "
        + json.dumps(
            {
                "fault_reads": controls["count"],
                "first": _describe(first_result),
                "competitor": _describe(competing_result),
                "refresh": _describe(refresh_result),
                "replacement": _describe(replacement_result),
                "old_retry": _describe(old_retry_result),
                "unchanged_after_competitor": after_competitor == committed_bytes,
                "unchanged_after_refresh": after_refresh == committed_bytes,
                "unchanged_after_replacement": after_replacement == committed_bytes,
                "unchanged_after_old_retry": after_old_retry == committed_bytes,
                "missing_index": _describe(missing_index_result),
                "old_after_missing_index": _describe(old_after_missing_index),
                "recovered": recovered_document,
                "old_after_recovery": _describe(old_after_recovery),
                "recovered_stale": _describe(recovered_stale),
                "next_edit": _describe(next_edit),
                "final": final,
                "final_disk": final_disk,
            },
            sort_keys=True,
        )
    )
    assert controls["count"] >= 2
    assert isinstance(competing_result, entity_filter_seed_schema.ManualEditError)
    assert competing_result.code == "storage_error"
    assert isinstance(refresh_result, (OSError, HomeAssistantError))
    assert isinstance(replacement_result, (OSError, HomeAssistantError))
    assert isinstance(old_retry_result, entity_filter_seed_schema.ManualEditError)
    assert old_retry_result.code == "storage_error"
    assert (
        after_competitor
        == after_refresh
        == after_replacement
        == after_old_retry
        == committed_bytes
    )
    assert committed["analysis_available"] is True
    assert recovered_document is not None
    assert recovered_document["analysis_available"] is False
    assert recovered_document == {**committed, "analysis_available": False}
    assert isinstance(missing_index_result, OSError)
    assert isinstance(
        old_after_missing_index, entity_filter_seed_schema.ManualEditError
    )
    assert old_after_missing_index.code == "storage_error"
    assert isinstance(old_after_recovery, entity_filter_seed_schema.ManualEditError)
    assert old_after_recovery.code in {"storage_error", "conflict"}
    assert isinstance(recovered_stale, entity_filter_seed_schema.ManualEditError)
    assert recovered_stale.code == "conflict"
    assert isinstance(next_edit, dict) and next_edit["changed"]
    assert next_edit["edit_revision"] == committed["edit_revision"] + 1
    assert final == final_disk
    assert final["pins"] == ["light.first", "light.second"]
    assert (
        final["manual_entries"]["light.second"]
        == committed["manual_entries"]["light.second"]
    )


@pytest.mark.parametrize("pending", ["archive", "index"])
async def test_uncertain_retirement_key_blocks_other_writes_until_reload(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    pending: str,
) -> None:
    """An unreadable archive/index commit cannot be bypassed by another writer."""
    client, owner, entity_id = await _setup(hass, hass_ws_client, monkeypatch)
    dashboard = "dashboard-uncertain-retirement"
    created = await _named_dashboard(hass, client, owner, dashboard, entity_id)
    await _named_edit(client, dashboard, entity_id, "pinned")
    before = await owner.async_get_document(dashboard)
    default = await owner.async_get_document("lovelace")
    active = Store[dict[str, Any]](hass, 1, documents.storage_key(dashboard))
    archive = Store[dict[str, Any]](
        hass, 1, f"{active.key}.retired.{before['incarnation']}"
    )
    index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    target = Path(archive.path if pending == "archive" else index.path)
    active_path = Path(active.path)
    default_path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    active_bytes = await hass.async_add_executor_job(active_path.read_bytes)
    default_bytes = await hass.async_add_executor_job(default_path.read_bytes)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    controls = {"fail": True, "count": 0}

    def unreadable_pending_key(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == str(target) and controls["fail"]:
            controls["count"] += 1
            raise PermissionError("controlled pending-key confirmation read failure")
        return builtins.open(filename, *args, **kwargs)

    async def another_manual() -> Any:
        async def authorized() -> bool:
            return True

        return await owner.manual.async_set_manual_mode(
            "lovelace",
            "sensor.destination",
            "pinned",
            incarnation=default["incarnation"],
            edit_revision=default["edit_revision"],
            actor_id="pending-key-admin",
            authorize=authorized,
        )

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable_pending_key, raising=False)
        first_result = await _outcome(owner.async_refresh())
        pending_bytes = await hass.async_add_executor_job(target.read_bytes)
        after_first_active = await hass.async_add_executor_job(active_path.read_bytes)
        unrelated_result = await _outcome(another_manual())
        after_unrelated = await hass.async_add_executor_job(default_path.read_bytes)
        retry_result = await _outcome(owner.async_refresh())
        after_retry_target = await hass.async_add_executor_job(target.read_bytes)
        after_retry_active = await hass.async_add_executor_job(active_path.read_bytes)
        failed_replacement = documents.EntityFilterDocuments(hass)
        replacement_result = await _outcome(failed_replacement.async_load())
        second_manual_result = await _outcome(another_manual())
        after_failed_replacement = await hass.async_add_executor_job(
            default_path.read_bytes
        )
        controls["fail"] = False
        recovered = documents.EntityFilterDocuments(hass)
        await recovered.async_load()
        hass.data[documents.DOMAIN][documents.DATA_DOCUMENTS] = recovered
        await recovered.async_refresh()
        recovered_index = await index.async_load()
        recovered_archive = await archive.async_load()
        recovered_active = await active.async_load()

    print(
        "PENDING_KEY_OBSERVATIONS "
        + json.dumps(
            {
                "pending": pending,
                "fault_reads": controls["count"],
                "first": _describe(first_result),
                "unrelated": _describe(unrelated_result),
                "retry": _describe(retry_result),
                "replacement": _describe(replacement_result),
                "second_manual": _describe(second_manual_result),
                "active_conserved": active_bytes
                == after_first_active
                == after_retry_active,
                "default_conserved": default_bytes
                == after_unrelated
                == after_failed_replacement,
                "pending_conserved": pending_bytes == after_retry_target,
                "recovered_index": recovered_index,
                "recovered_archive": recovered_archive,
                "recovered_active": recovered_active,
            },
            sort_keys=True,
        )
    )
    assert controls["count"] >= 2
    assert isinstance(first_result, (OSError, HomeAssistantError))
    assert isinstance(unrelated_result, entity_filter_seed_schema.ManualEditError)
    assert unrelated_result.code == "storage_error"
    assert isinstance(retry_result, (OSError, HomeAssistantError))
    assert isinstance(replacement_result, (OSError, HomeAssistantError))
    assert isinstance(second_manual_result, entity_filter_seed_schema.ManualEditError)
    assert second_manual_result.code == "storage_error"
    assert active_bytes == after_first_active == after_retry_active
    assert default_bytes == after_unrelated == after_failed_replacement
    assert pending_bytes == after_retry_target
    assert recovered_active is None
    assert (
        sum(row["storage_key"] == archive.key for row in recovered_index["retired"])
        == 1
    )
    for field in ("incarnation", "pins", "manual_entries", "edit_revision"):
        assert recovered_archive[field] == before[field]


async def test_newly_committed_unindexed_document_is_recovered_and_discoverable(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A first file commit remains discoverable after its confirmation fails."""
    client, owner, entity_id = await _setup(hass, hass_ws_client, monkeypatch)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    dashboard = "dashboard-unindexed-confirmation"
    await _dashboard(
        client,
        "create",
        url_path=dashboard,
        title=dashboard,
        mode="storage",
        require_admin=False,
        show_in_sidebar=True,
    )
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[dashboard]
        .async_save(
            {"views": [{"cards": [{"type": "entities", "entities": [entity_id]}]}]}
        )
    )
    await owner.async_set_panel_scope(dashboard, dashboard, None)
    await hass.async_block_till_done()
    index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    before_index = await index.async_load()
    assert dashboard not in before_index["dashboards"]
    assert await owner.async_get_document(dashboard) is None
    path = Path(hass.config.path(".storage", documents.storage_key(dashboard)))
    controls = {"fail": True, "count": 0}

    def unreadable_new_document(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == str(path) and controls["fail"]:
            controls["count"] += 1
            raise PermissionError("controlled first-document confirmation failure")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable_new_document, raising=False)
        refresh_result = await _outcome(owner.async_refresh())
        committed = json.loads(await hass.async_add_executor_job(path.read_bytes))[
            "data"
        ]
        after_failed_confirmation = await index.async_load()
        assert committed["dashboard"] == dashboard
        assert entity_id in committed["static"]
        assert dashboard not in after_failed_confirmation["dashboards"]
        controls["fail"] = False
        recovered = documents.EntityFilterDocuments(hass)
        await recovered.async_load()
        adopted = await recovered.async_get_document(dashboard)
        print(
            "UNINDEXED_DOCUMENT_ADOPTION "
            + json.dumps(
                {
                    "fault_reads": controls["count"],
                    "refresh": _describe(refresh_result),
                    "committed": committed,
                    "index_before_recovery": after_failed_confirmation,
                    "adopted": adopted,
                },
                sort_keys=True,
            )
        )
        # These assertions precede retry-count/API checks so the baseline
        # failure still demonstrates lost discovery, not a retry difference.
        # A replacement retains every durable fact but requires fresh analysis.
        assert adopted is not None
        assert committed["analysis_available"] is True
        assert adopted["analysis_available"] is False
        assert adopted == {**committed, "analysis_available": False}
        hass.data[documents.DOMAIN][documents.DATA_DOCUMENTS] = recovered
        # The scope was also newer than the old durable index. Reattach through
        # its public operation before the normal refresh publishes both rows.
        await recovered.async_set_panel_scope(dashboard, dashboard, None)
        await recovered.async_refresh()
        durable_index = await index.async_load()
        durable = await Store[dict[str, Any]](
            hass, 1, documents.storage_key(dashboard)
        ).async_load()
        next_reader = documents.EntityFilterDocuments(hass)
        await next_reader.async_load()
        rediscovered = await next_reader.async_get_document(dashboard)
        final_live = await recovered.async_get_document(dashboard)

    print(
        "UNINDEXED_DOCUMENT_OBSERVATIONS "
        + json.dumps(
            {
                "durable_index": durable_index,
                "durable": durable,
                "rediscovered": rediscovered,
                "final_live": final_live,
            },
            sort_keys=True,
        )
    )
    assert controls["count"] >= 2
    assert isinstance(refresh_result, (OSError, HomeAssistantError))
    assert durable_index["dashboards"].count(dashboard) == 1
    assert durable_index["panels"][dashboard]["home"] == dashboard
    assert durable == final_live
    assert durable["analysis_available"] is True
    assert rediscovered is not None
    assert rediscovered["analysis_available"] is False
    assert rediscovered == {**durable, "analysis_available": False}
    assert durable["incarnation"] == committed["incarnation"]
    assert durable["static"] == committed["static"]
