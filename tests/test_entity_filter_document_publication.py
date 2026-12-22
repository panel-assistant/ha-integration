"""Document invalidation follows confirmed production publications and custody."""

import asyncio
import builtins
import copy
import threading
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import _config
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_storage import _edit
from tests.test_entity_filter_observations import _PROMOTED_FIELDS, Core, _report
from tests.test_entity_filter_observations import core as core


@pytest.mark.parametrize("cancel_caller", [False, True])
async def test_manual_invalidation_waits_for_confirmed_write_even_if_caller_lost(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    cancel_caller: bool,
) -> None:
    """Another reader hears a durable edit only after its fresh readback settles."""
    before = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    entered, release = asyncio.Event(), threading.Event()
    notifications: list[str] = []
    unsubscribe = service.async_subscribe_documents(
        lambda: notifications.append("changed"), lambda: notifications.append("stopped")
    )

    def held_read(filename: Any, *args: Any, **kwargs: Any) -> Any:
        if str(filename) == str(path):
            hass.loop.call_soon_threadsafe(entered.set)
            assert release.wait(5), "confirmation read was not released"
        return builtins.open(filename, *args, **kwargs)

    task: asyncio.Task[Any] | None = None
    try:
        with monkeypatch.context() as patch:
            patch.setattr(storage.json_util, "open", held_read, raising=False)
            task = asyncio.create_task(_edit(service, before))
            try:
                async with asyncio.timeout(5):
                    await entered.wait()
                # The underlying atomic writer has returned; confirmation has not.
                assert notifications == []
                assert await service.async_get_document("lovelace") == before
                if cancel_caller:
                    task.cancel()
                    await asyncio.sleep(0)
                    task.cancel()
                    await asyncio.sleep(0)
                    assert not task.done()
                release.set()
                if cancel_caller:
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(task, 5)
                else:
                    assert (await asyncio.wait_for(task, 5))["changed"] is True
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
        assert notifications == ["changed"]
        live = await service.async_get_document("lovelace")
        saved = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert live == saved
        assert live["pins"] == ["light.second"]
        assert live["edit_revision"] == before["edit_revision"] + 1
        # An accepted unchanged manual choice is not a second publication.
        assert (await _edit(service, live))["changed"] is False
        assert notifications == ["changed"]
    finally:
        release.set()
        unsubscribe()


@pytest.mark.parametrize("fault", ["write", "confirmation"])
async def test_refused_or_unknown_manual_write_never_announces_success(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """Actual disk/read errors cannot turn unconfirmed intent into a notification."""
    before = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    notifications: list[str] = []
    unsubscribe = service.async_subscribe_documents(
        lambda: notifications.append("changed"), lambda: notifications.append("stopped")
    )
    try:
        with monkeypatch.context() as patch:
            if fault == "write":

                def refused_write(*args: Any, **kwargs: Any) -> None:
                    raise WriteError("controlled physical write refusal")

                patch.setattr(storage, "write_utf8_file_atomic", refused_write)
            else:

                def refused_read(filename: Any, *args: Any, **kwargs: Any) -> Any:
                    if str(filename) == str(path):
                        raise PermissionError("controlled confirmation read refusal")
                    return builtins.open(filename, *args, **kwargs)

                patch.setattr(storage.json_util, "open", refused_read, raising=False)
            with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
                await _edit(service, before)
            assert refused.value.code == "storage_error"
            assert notifications == []
            assert await service.async_get_document("lovelace") == before
        if fault == "write":
            assert (await _edit(service, before))["changed"] is True
            assert notifications == ["changed"]
        else:
            # Unknown disk outcome stays fenced; retry cannot announce or overwrite.
            with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
                await _edit(service, before)
            assert refused.value.code == "storage_error"
            assert notifications == []
    finally:
        unsubscribe()


async def test_core_source_refresh_waits_for_final_index_confirmation(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Core source save is input; completed document/index publication is the hint."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    changes: list[str] = []
    unsubscribe = service.async_subscribe_documents(
        lambda: changes.append("changed"), lambda: changes.append("stopped")
    )
    entered, release = asyncio.Event(), asyncio.Event()
    original = Store._async_write_data

    async def held_index(self: Any, data: Any) -> None:
        if self.key == documents.INDEX_KEY:
            entered.set()
            await release.wait()
        await original(self, data)

    task: asyncio.Task[None] | None = None
    try:
        # Only changed index bytes need confirmation.
        await service.async_report_browser("lovelace")
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(_config("light.second"))
        )
        assert changes == []
        with monkeypatch.context() as patch:
            patch.setattr(Store, "_async_write_data", held_index)
            task = asyncio.create_task(service.async_refresh())
            try:
                async with asyncio.timeout(5):
                    await entered.wait()
                assert changes == []
                release.set()
                await asyncio.wait_for(task, 5)
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
        assert changes == ["changed"]
        live = await service.async_get_document("lovelace")
        saved = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert saved == live
        assert saved["static"] == ["light.second"]
    finally:
        release.set()
        unsubscribe()


async def test_raw_report_is_silent_until_completed_flush_and_stays_diagnostic_only(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An admitted report does not announce persisted data before the owner flush."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    core.hass.states.async_set("sensor.raw_only", "1")
    before = await core.service.async_get_document("lovelace")
    promoted = {key: copy.deepcopy(before[key]) for key in _PROMOTED_FIELDS}
    changes: list[str] = []
    unsubscribe = core.service.async_subscribe_documents(
        lambda: changes.append("changed"), lambda: changes.append("stopped")
    )
    try:
        report = await _report(core.admin, read=["sensor.raw_only"])
        assert report["accepted"] == 1
        assert changes == []
        saved = await Store[dict[str, Any]](
            core.hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert "sensor.raw_only" not in saved.get("raw_observations", {}).get("ids", {})
        await core.service.async_refresh()
        assert changes == ["changed"]
        saved = await Store[dict[str, Any]](
            core.hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert "sensor.raw_only" in saved["raw_observations"]["ids"]
        assert {key: saved[key] for key in _PROMOTED_FIELDS} == promoted
    finally:
        unsubscribe()


async def test_listener_capacity_unsubscribe_and_stop_are_bounded(service: Any) -> None:
    """Listeners have a fixed bound and stop/unsubscribe are idempotent."""
    changed: list[int] = []
    stopped: list[int] = []
    unsubscribers = [
        service.async_subscribe_documents(
            lambda index=index: changed.append(index),
            lambda index=index: stopped.append(index),
        )
        for index in range(128)
    ]
    with pytest.raises(ValueError):
        service.async_subscribe_documents(lambda: None, lambda: None)
    unsubscribers[0]()
    unsubscribers[0]()
    extra = service.async_subscribe_documents(
        lambda: changed.append(128), lambda: stopped.append(128)
    )
    service.async_stop()
    service.async_stop()
    assert changed == []
    assert set(stopped) == set(range(1, 129))
    assert len(stopped) == 128
    for unsubscribe in [*unsubscribers, extra]:
        unsubscribe()
    with pytest.raises(ValueError):
        service.async_subscribe_documents(lambda: None, lambda: None)


async def test_real_index_refusal_is_silent_until_plain_refresh_restores_discovery(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new index member cannot be advertised before the actual index is readable."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    changes: list[str] = []
    unsubscribe = service.async_subscribe_documents(
        lambda: changes.append("changed"), lambda: changes.append("stopped")
    )
    original = Store._async_write_data
    attempts = 0

    async def refuse_index(self: Any, data: Any) -> None:
        nonlocal attempts
        if self.key == documents.INDEX_KEY:
            attempts += 1
            raise WriteError("controlled final index write refusal")
        await original(self, data)

    try:
        # This genuinely changes index bytes. An identical old index would be
        # valid readable confirmation despite Core swallowing a WriteError.
        await service.async_report_browser("lovelace")
        await (
            hass.data[LOVELACE_DATA]
            .dashboards[None]
            .async_save(_config("light.second"))
        )
        assert changes == []
        with monkeypatch.context() as patch:
            patch.setattr(Store, "_async_write_data", refuse_index)
            with pytest.raises(OSError):
                await service.async_refresh()
        assert attempts == 1
        assert changes == []
        saved_index = await Store[dict[str, Any]](
            hass, 1, documents.INDEX_KEY, read_only=True
        ).async_load()
        assert "lovelace" not in saved_index["browsers"]
        await service.async_refresh()
        assert changes == ["changed"]
        saved_index = await Store[dict[str, Any]](
            hass, 1, documents.INDEX_KEY, read_only=True
        ).async_load()
        assert "lovelace" in saved_index["browsers"]
        saved = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert saved == await service.async_get_document("lovelace")
        assert saved["static"] == ["light.second"]
    finally:
        unsubscribe()


async def test_throwing_listener_cannot_refuse_a_confirmed_manual_edit(
    hass: HomeAssistant, service: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A callback fault cannot change the writer's result or starve other readers."""
    before = await service.async_get_document("lovelace")
    changes: list[str] = []

    def broken() -> None:
        raise RuntimeError("controlled invalidation listener failure")

    first = service.async_subscribe_documents(broken, lambda: None)
    second = service.async_subscribe_documents(
        lambda: changes.append("changed"), lambda: None
    )
    try:
        result = await _edit(service, before)
        assert result["changed"] is True
        assert changes == ["changed"]
        saved = await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert saved == await service.async_get_document("lovelace")
        assert saved["pins"] == ["light.second"]
        assert "Filter document invalidation listener failed" in caplog.text
    finally:
        first()
        second()
