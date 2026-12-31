"""Recover historical pins through real Core retirement and confirmed Store IO."""

import asyncio
import builtins
import copy
import threading
from dataclasses import dataclass
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_document_schema as schema
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import (
    entity_filter_retirement,
    entity_filter_seed_schema,
)
from custom_components.panel_assistant.const import DOMAIN
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import WsFactory, _setup
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_manual_rework import (
    _fail_file_write,
    _named_dashboard,
    _named_edit,
    _pause_replacement,
)

PATH = "dashboard-retired"
PINS = ["sensor.adopt_new", "sensor.already", "sensor.excluded", "sensor.dormant"]


async def _yes() -> bool:
    return True


@dataclass
class Retired:
    hass: HomeAssistant
    client: Any
    service: Any
    archive: dict[str, Any]
    current: dict[str, Any]
    created: dict[str, Any]

    async def adopt(self, **changes: Any) -> dict[str, Any]:
        args = {
            "retired_snapshot": entity_filter_retirement.retired_snapshot(self.archive),
            "incarnation": self.current["incarnation"],
            "edit_revision": self.current["edit_revision"],
            "actor_id": "adopting-admin",
            "authorize": _yes,
        } | changes
        return await self.service.retirement.async_adopt_retired_pins(
            PATH, self.archive["incarnation"], **args
        )

    async def disk(self) -> dict[str, Any]:
        return await Store[dict[str, Any]](
            self.hass, 1, documents.storage_key(PATH), read_only=True
        ).async_load()

    async def source(self) -> dict[str, Any]:
        async with self.service.lock:
            return await self.service.retirement.async_get_retired(
                PATH, self.archive["incarnation"]
            )


@pytest.fixture
async def retired(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> Retired:
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    created = await _named_dashboard(hass, client, service, PATH, original)
    await service.async_refresh()
    for entity_id in [*PINS, "sensor.old_exclusion"]:
        hass.states.async_set(entity_id, "1")
    await service.async_refresh()
    for entity_id in PINS:
        await _named_edit(client, PATH, entity_id, "pinned")
    await _named_edit(client, PATH, "sensor.old_exclusion", "excluded")
    config = {
        "views": [
            {
                "cards": [
                    {"type": "entity", "entity": original},
                    {"type": "custom:unknown"},
                ]
            }
        ]
    }
    await hass.data[LOVELACE_DATA].dashboards[PATH].async_save(config)
    await service.async_refresh()
    before = await service.async_get_document(PATH)
    finding = service.manual.finding_rows(before)[0]
    await service.manual.async_set_finding_action(
        PATH,
        finding["id"],
        "acknowledge",
        incarnation=before["incarnation"],
        edit_revision=before["edit_revision"],
        actor_id="old-finding-admin",
        authorize=_yes,
    )
    before = await service.async_get_document(PATH)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await service.async_refresh()
    async with service.lock:
        archive = await service.retirement.async_get_retired(
            PATH, before["incarnation"]
        )
    created = await _named_dashboard(hass, client, service, PATH, original)
    await service.async_refresh()
    await _named_edit(client, PATH, "sensor.already", "pinned")
    await _named_edit(client, PATH, "sensor.excluded", "excluded")
    await _named_edit(client, PATH, "sensor.adopt_new", "pinned")
    await _named_edit(client, PATH, "sensor.adopt_new", "automatic")
    hass.states.async_remove("sensor.dormant")
    await service.async_refresh()
    return Retired(
        hass, client, service, archive, await service.async_get_document(PATH), created
    )


async def test_adoption_keeps_exclusions_decisions_and_source_isolated(
    retired: Retired,
) -> None:
    hints: list[bool] = []
    remove = retired.service.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    try:
        result = await retired.adopt()
        current = await retired.service.async_get_document(PATH)
        assert result == {
            "dashboard": PATH,
            "incarnation": current["incarnation"],
            "retired_incarnation": retired.archive["incarnation"],
            "changed": True,
            "edit_revision": retired.current["edit_revision"] + 1,
            "revision": retired.current["revision"] + 1,
            "added": 2,
            "already_pinned": 1,
            "skipped_excluded": 1,
        }
        assert current == await retired.disk()
        assert current["pins"] == [
            "sensor.adopt_new",
            "sensor.already",
            "sensor.dormant",
        ]
        assert current["exclusions"] == ["sensor.excluded"]
        for key in ("sensor.already", "sensor.excluded"):
            assert (
                current["manual_entries"][key] == retired.current["manual_entries"][key]
            )
        for key in ("sensor.adopt_new", "sensor.dormant"):
            assert current["manual_entries"][key]["mode"] == "pinned"
            assert current["manual_entries"][key]["actor"] == "adopting-admin"
            assert (
                current["manual_entries"][key] != retired.archive["manual_entries"][key]
            )
        assert retired.archive["finding_acknowledgements"]
        changed_fields = {
            "pins",
            "manual_entries",
            "edit_revision",
            "effective",
            "revision",
            "last_change",
        }
        assert {k: v for k, v in current.items() if k not in changed_fields} == {
            k: v for k, v in retired.current.items() if k not in changed_fields
        }
        assert await retired.source() == retired.archive
        assert hints == [True]
        again = await retired.adopt(edit_revision=current["edit_revision"])
        assert not again["changed"] and again["added"] == 0
        assert again["already_pinned"] == 3 and again["skipped_excluded"] == 1
        assert await retired.disk() == current and hints == [True]
    finally:
        remove()


async def test_retired_reads_copy_only_and_archive_snapshot_covers_hidden_state(
    retired: Retired,
) -> None:
    before_index = await Store[Any](retired.hass, 1, documents.INDEX_KEY).async_load()
    async with retired.service.lock:
        rows = await retired.service.retirement.async_list_retired()
        assert rows == [
            {
                k: retired.archive[k]
                for k in ("dashboard", "identity", "incarnation", "retired_at")
            }
        ]
        rows[0]["identity"] = "changed-copy"
        archive = await retired.service.retirement.async_get_retired(
            PATH, retired.archive["incarnation"]
        )
    archive["finding_acknowledgements"].clear()
    assert entity_filter_retirement.retired_snapshot(
        archive
    ) != entity_filter_retirement.retired_snapshot(retired.archive)
    assert await retired.source() == retired.archive
    assert (
        await Store[Any](retired.hass, 1, documents.INDEX_KEY).async_load()
        == before_index
    )
    assert await retired.disk() == retired.current


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"retired_snapshot": "0" * 64}, "snapshot_changed"),
        ({"incarnation": "old"}, "stale_incarnation"),
        ({"edit_revision": 0}, "conflict"),
        ({"edit_revision": True}, "invalid_edit"),
    ],
)
async def test_stale_adoption_never_changes_current_or_archive(
    retired: Retired, changes: dict[str, Any], code: str
) -> None:
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match=code):
        await retired.adopt(**changes)
    assert await retired.disk() == retired.current
    assert await retired.source() == retired.archive


@pytest.mark.parametrize("fault", ["locator", "missing", "identity", "timestamp"])
async def test_untrusted_retired_storage_refuses_without_following_foreign_keys(
    retired: Retired, fault: str
) -> None:
    archive_store = Store[Any](
        retired.hass, 1, retired.service.retirement.retired[0]["storage_key"]
    )
    if fault == "locator":
        retired.service.retirement.retired[0]["storage_key"] = documents.storage_key(
            PATH
        )
    elif fault == "missing":
        await archive_store.async_remove()
    else:
        archive = copy.deepcopy(retired.archive)
        archive["identity" if fault == "identity" else "retired_at"] = "corrupt"
        await archive_store.async_save(archive)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="retired_not_found" if fault == "missing" else "invalid_document",
    ):
        await retired.adopt()
    assert await retired.disk() == retired.current


async def test_retry_archive_timestamp_does_not_require_locator_timestamp_equality(
    retired: Retired,
) -> None:
    archive = copy.deepcopy(retired.archive)
    archive["retired_at"] = "2026-11-15T01:02:03+00:00"
    await Store[Any](
        retired.hass, 1, retired.service.retirement.retired[0]["storage_key"]
    ).async_save(archive)
    assert (
        await retired.adopt(
            retired_snapshot=entity_filter_retirement.retired_snapshot(archive)
        )
    )["added"] == 2


@pytest.mark.parametrize("change", ["revoke", "recreate"])
async def test_final_authorization_wait_cannot_commit_revoked_or_recreated_target(
    retired: Retired, change: str
) -> None:
    async def authorize() -> bool:
        if change == "recreate":
            await _dashboard(
                retired.client, "delete", dashboard_id=retired.created["id"]
            )
            await _dashboard(
                retired.client,
                "create",
                url_path=PATH,
                title=PATH,
                mode="storage",
                require_admin=False,
                show_in_sidebar=True,
            )
        return change != "revoke"

    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="unauthorized" if change == "revoke" else "stale_incarnation",
    ):
        await retired.adopt(authorize=authorize)
    assert await retired.disk() == retired.current
    assert await retired.source() == retired.archive


async def test_swallowed_store_failure_preserves_old_state_then_retries(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    hints: list[bool] = []
    remove = retired.service.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    try:
        with monkeypatch.context() as patch:
            _fail_file_write(
                patch, Store[Any](retired.hass, 1, documents.storage_key(PATH)).path
            )
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="storage_error"
            ):
                await retired.adopt()
        assert await retired.disk() == retired.current and hints == []
        assert (await retired.adopt())["added"] == 2 and hints == [True]
    finally:
        remove()


async def test_double_cancel_retains_write_custody_and_confirmed_publication(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = asyncio.Event(), threading.Event()
    hints: list[bool] = []
    remove = retired.service.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    path = Store[Any](retired.hass, 1, documents.storage_key(PATH)).path
    with monkeypatch.context() as patch:
        _pause_replacement(
            patch,
            retired.hass,
            path,
            lambda data: data["edit_revision"] == retired.current["edit_revision"] + 1,
            entered,
            release,
        )
        task = asyncio.create_task(retired.adopt())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done() and hints == []
            assert await retired.service.async_get_document(PATH) == retired.current
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            remove()
    current = await retired.service.async_get_document(PATH)
    assert current == await retired.disk() and "sensor.dormant" in current["pins"]
    assert hints == [True] and await retired.source() == retired.archive
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="conflict"):
        await retired.adopt()


async def test_unconfirmed_adoption_quarantines_until_validated_replacement(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = Store[Any](retired.hass, 1, documents.storage_key(PATH)).path

    def unreadable(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == path:
            raise PermissionError("controlled readback failure")
        return builtins.open(filename, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.json_util, "open", unreadable, raising=False)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await retired.adopt()
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="storage_error"
        ):
            await retired.adopt()
    assert await retired.service.async_get_document(PATH) == retired.current
    disk = await retired.disk()
    assert disk["edit_revision"] == retired.current["edit_revision"] + 1
    replacement = documents.EntityFilterDocuments(retired.hass)
    await replacement.async_load()
    retired.hass.data[DOMAIN][documents.DATA_DOCUMENTS] = replacement
    assert await replacement.async_get_document(PATH) == {
        **disk,
        "analysis_available": False,
    }
    retired.service = replacement
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="conflict"):
        await retired.adopt()


async def test_result_limit_refuses_whole_batch(
    retired: Retired, monkeypatch: pytest.MonkeyPatch
) -> None:
    for entity_id in ("sensor.extra_one", "sensor.extra_two"):
        retired.hass.states.async_set(entity_id, "1")
        await _named_edit(retired.client, PATH, entity_id, "pinned")
    retired.current = await retired.service.async_get_document(PATH)
    with monkeypatch.context() as patch:
        # Both input documents fit; their combined effective set does not.
        patch.setattr(documents, "MAX_ENTITY_IDS", 5)
        patch.setattr(schema, "MAX_ENTITY_IDS", 5)
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="result_limit"
        ):
            await retired.adopt()
    assert await retired.disk() == retired.current
    assert (await retired.adopt())["added"] == 2


async def test_pin_already_in_static_changes_only_edit_counter(
    retired: Retired,
) -> None:
    retired.hass.states.async_set("sensor.dormant", "1")
    await (
        retired.hass.data[LOVELACE_DATA]
        .dashboards[PATH]
        .async_save({"views": [{"cards": [{"type": "entities", "entities": PINS}]}]})
    )
    await retired.service.async_refresh()
    retired.current = await retired.service.async_get_document(PATH)
    assert "sensor.adopt_new" in retired.current["static"]
    assert "sensor.dormant" in retired.current["static"]
    result = await retired.adopt()
    current = await retired.service.async_get_document(PATH)
    assert result["added"] == 2
    assert current["edit_revision"] == retired.current["edit_revision"] + 1
    assert current["revision"] == retired.current["revision"]
    assert current["effective"] == retired.current["effective"]
    assert current["last_change"] == retired.current["last_change"]


async def test_incomplete_retirement_cannot_reimport_its_own_archive(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    created = await _named_dashboard(hass, client, service, PATH, original)
    await _named_edit(client, PATH, original, "pinned")
    before = await service.async_get_document(PATH)
    active = Store[Any](hass, 1, documents.storage_key(PATH))
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    unlink = storage.os.unlink

    def refuse_active(path: Any, *args: Any, **kwargs: Any) -> None:
        if str(path) == active.path:
            raise PermissionError("controlled active removal failure")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "unlink", refuse_active)
        with pytest.raises(OSError):
            await service.async_refresh()
    async with service.lock:
        archive = await service.retirement.async_get_retired(
            PATH, before["incarnation"]
        )
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="retirement_pending"
    ):
        await service.retirement.async_adopt_retired_pins(
            PATH,
            before["incarnation"],
            retired_snapshot=entity_filter_retirement.retired_snapshot(archive),
            incarnation=before["incarnation"],
            edit_revision=before["edit_revision"],
            actor_id="current-admin",
            authorize=_yes,
        )
    assert await service.async_get_document(PATH) == before == await active.async_load()
