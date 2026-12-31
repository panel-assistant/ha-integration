"""An entity that appears while a refresh is saving must not lose the analysis."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from tests import test_entity_filter_runtime as runtime
from tests.test_entity_filter_documents import _save, _settle

entry = runtime.entry
forced_socket_cleanup = runtime.forced_socket_cleanup
handover_peer = runtime.handover_peer
hass_storage = runtime.hass_storage
peer = runtime.peer
runtime_owner = runtime.runtime_owner
runtime_peer = runtime.runtime_peer
transport_entry = runtime.transport_entry

_DASHBOARD = {"views": [{"cards": [{"type": "tile", "entity": "light.first"}]}]}


def _count_refreshes(monkeypatch: pytest.MonkeyPatch) -> list[None]:
    real = documents.EntityFilterDocuments._async_refresh_serialized
    runs: list[None] = []

    async def refresh(self: Any, **kwargs: Any) -> None:
        runs.append(None)
        await real(self, **kwargs)

    monkeypatch.setattr(
        documents.EntityFilterDocuments, "_async_refresh_serialized", refresh
    )
    return runs


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while True:
            if done():
                return
            await asyncio.sleep(0.02)


async def _published(service: Any) -> None:
    await _until(lambda: service.capture_published_read_fence(["lovelace"]) is not None)


@pytest.mark.parametrize("appears", ["never", "once", "every_write"])
async def test_an_analysis_returns_after_an_entity_appears_while_saving(
    runtime_peer: Any, monkeypatch: pytest.MonkeyPatch, appears: str
) -> None:
    """The repeat has nothing left to write, so it is not disturbed again."""
    peer, _owner, _clock = runtime_peer
    hass = peer.hass
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await _settle(hass)
    assert service.capture_published_read_fence(["lovelace"]) is not None
    real = documents._ManualStore.async_save
    added = 0

    async def save(self: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal added
        if appears == "every_write" or (appears == "once" and not added):
            added += 1
            hass.states.async_set(f"sensor.unrelated_{added}", "1")
        return await real(self, *args, **kwargs)

    monkeypatch.setattr(documents._ManualStore, "async_save", save)
    runs = _count_refreshes(monkeypatch)
    await _save(hass, _DASHBOARD)
    await _until(lambda: bool(runs))
    await _published(service)
    assert bool(added) is (appears != "never")
    assert "light.first" in service.documents["lovelace"]["static"]
    settled = len(runs)
    assert settled <= 3
    await asyncio.sleep(3 * documents.DEBOUNCE_SECONDS)
    assert len(runs) == settled


async def test_a_steady_stream_of_new_entities_refreshes_no_faster_than_the_debounce(
    runtime_peer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refreshes stay a debounce apart while it lasts, and end once it does."""
    peer, _owner, _clock = runtime_peer
    hass = peer.hass
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await _settle(hass)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.2)
    runs = _count_refreshes(monkeypatch)
    started = hass.loop.time()
    await _save(hass, _DASHBOARD)
    count = 0
    while (elapsed := hass.loop.time() - started) < 2:
        count += 1
        hass.states.async_set(f"sensor.stream_{count}", "1")
        await asyncio.sleep(0)
    assert 1 <= len(runs) <= elapsed / 0.2 + 1
    await _published(service)
    assert "light.first" in service.documents["lovelace"]["static"]
    settled = len(runs)
    await asyncio.sleep(0.6)
    assert len(runs) == settled
