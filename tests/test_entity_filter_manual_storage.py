"""Authoritative manual edits through actual Core disk IO and cancellation."""

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service

from .patch_bindings import set_everywhere


async def _authorized() -> bool:
    return True


async def _edit(
    service: Any, document: dict[str, Any], entity_id: str = "light.second"
) -> dict[str, Any]:
    return await service.manual.async_set_manual_mode(
        "lovelace",
        entity_id,
        "pinned",
        incarnation=document["incarnation"],
        edit_revision=document.get("edit_revision", 0),
        actor_id="independent-admin",
        authorize=_authorized,
    )


async def _bytes(hass: HomeAssistant, path: Path) -> bytes:
    return await hass.async_add_executor_job(path.read_bytes)


@pytest.mark.parametrize("fault", ["write", "stopping", "final_write", "read_only"])
async def test_manual_real_store_failure_preserves_disk_and_live_document(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    """Failed or skipped actual IO never publishes or defers the refused edit."""
    original = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    original_bytes = await _bytes(hass, path)
    original_state = hass.state
    with monkeypatch.context() as patch:
        if fault == "write":

            def failed_write(*args: Any, **kwargs: Any) -> None:
                raise WriteError("independent controlled disk failure")

            patch.setattr(storage, "write_utf8_file_atomic", failed_write)
        elif fault == "read_only":

            class ReadOnlyManualStore(documents._ManualStore):
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    super().__init__(*args, **kwargs)
                    self.make_read_only()

            set_everywhere(patch, documents, "_ManualStore", ReadOnlyManualStore)
        else:
            hass.set_state(getattr(CoreState, fault))
        try:
            with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
                await _edit(service, original)
            assert refused.value.code == "storage_error"
            assert await service.async_get_document("lovelace") == original
            assert await _bytes(hass, path) == original_bytes
            # Refused stopping writes must not be queued for a later final-write.
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            assert await _bytes(hass, path) == original_bytes
        finally:
            hass.set_state(original_state)
    accepted = await _edit(service, original)
    assert accepted["changed"] and accepted["edit_revision"] == 1
    live = await service.async_get_document("lovelace")
    durable = await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace")
    ).async_load()
    assert live == durable
    assert live["pins"] == ["light.second"]


async def test_cancelled_manual_edit_keeps_lock_until_disk_and_live_agree(
    hass: HomeAssistant,
    service: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated cancel cannot release a submitted write or strand durable intent."""
    original = await service.async_get_document("lovelace")
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    original_bytes = await _bytes(hass, path)
    entered, release = threading.Event(), threading.Event()
    write = storage.write_utf8_file_atomic

    def suspended_write(*args: Any, **kwargs: Any) -> None:
        entered.set()
        if not release.wait(5):
            raise OSError("independent writer release timeout")
        write(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "write_utf8_file_atomic", suspended_write)
        first = asyncio.create_task(_edit(service, original))
        competing: asyncio.Task[dict[str, Any]] | None = None
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            first.cancel()
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done()
            assert await service.async_get_document("lovelace") == original
            assert await _bytes(hass, path) == original_bytes

            competing = asyncio.create_task(_edit(service, original, "light.first"))
            await asyncio.sleep(0.02)
            assert not competing.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(first, 2)
            with pytest.raises(entity_filter_seed_schema.ManualEditError) as refused:
                await asyncio.wait_for(competing, 2)
            assert refused.value.code == "conflict"
            live = await service.async_get_document("lovelace")
            durable = await Store[dict[str, Any]](
                hass, 1, documents.storage_key("lovelace")
            ).async_load()
            assert live == durable
            assert live["pins"] == ["light.second"]
            assert live["edit_revision"] == original["edit_revision"] + 1
            assert (
                live["manual_entries"]["light.second"]["actor"] == "independent-admin"
            )
        finally:
            release.set()
            tasks = [first] + ([competing] if competing is not None else [])
            await asyncio.gather(*tasks, return_exceptions=True)
