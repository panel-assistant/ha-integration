"""Follower progress stays in memory; everything a crash could lose is on disk."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

import asyncio
from collections.abc import Awaitable, Callable
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_library
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.profile_library import ProfileLibrary, _profile
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    signal_session_changed,
)

from .test_device_profiles import library
from .test_embed import HELLO, WsClientFactory, _connect_panel
from .test_entity_filter_documents import hass_storage
from .test_profile_catalog_storage import written
from .test_profile_convergence import (
    BODY,
    NativeProfiles,
    SessionPanel,
    _settle,
    entry,
    live,
    native,
    panel,
    session_panels,
)
from .test_profile_supplied_updates import catalog, stop_setup_worker, supplied

type Written = list[dict[str, Any]]


@pytest.fixture
async def profiles(
    hass: HomeAssistant, library: None, live: SessionPanel
) -> ProfileLibrary:
    await stop_setup_worker(hass)
    return await async_get_profile_library(hass)


@pytest.fixture
def reconnect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    entry: MockConfigEntry,
) -> Callable[[], Awaitable[SessionPanel]]:
    async def connect() -> SessionPanel:
        return await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {
                **HELLO,
                "app": {**HELLO["app"], "version": "1.1.0-rc1", "version_code": 93280},
                "managed_profiles": {"version": 1},
            },
        )

    return connect


async def _disconnect(
    hass: HomeAssistant, entry: MockConfigEntry, live: SessionPanel
) -> None:
    ended = asyncio.Event()

    @callback
    def changed() -> None:
        if async_get_sessions(hass).get(entry.entry_id) is None:
            ended.set()

    unsubscribe = async_dispatcher_connect(
        hass, signal_session_changed(entry.entry_id), changed
    )
    await live.ws.close()
    await asyncio.wait_for(ended.wait(), 5)
    unsubscribe()
    await _settle(hass)


async def _crash(hass: HomeAssistant) -> ProfileLibrary:
    """Start again from the last written bytes alone."""
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"]
    return restored


async def _assign(profiles: ProfileLibrary, entry: MockConfigEntry) -> None:
    saved = await profiles.async_save(BODY, profiles.generation)
    await profiles.async_assign(
        "panel", entry.entry_id, saved["profile"]["key"], profiles.generation
    )


async def test_reconnecting_supplied_follower_does_not_write_the_library(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    reconnect: Callable[[], Awaitable[SessionPanel]],
    written: Written,
) -> None:
    native.status = catalog(supplied(profiles))
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await _settle(hass)
        assert profiles.convergence(entry.entry_id)["state"] == "current"
        assert written
        written.clear()
        for _ in range(3):
            await _disconnect(hass, entry, live)
            assert profiles.convergence(entry.entry_id)["state"] == "offline"
            live = await reconnect()
            native.serve(live)
            await _settle(hass)
            assert profiles.convergence(entry.entry_id)["state"] == "current"
        await _disconnect(hass, entry, live)
        assert written == []
        await worker.async_stop()

        # The stored word is stale; the first pass after a start corrects it.
        restored = await _crash(hass)
        worker = ProfileConvergence(hass, restored)
        await worker.async_start()
        await _settle(hass)
        assert restored.convergence(entry.entry_id)["state"] == "offline"
        native.serve(await reconnect())
        await _settle(hass)
        assert restored.convergence(entry.entry_id)["state"] == "current"
        assert native.applies == []
        assert written == []
    finally:
        await worker.async_stop()


async def test_unchanged_document_is_not_written_and_next_save_carries_progress(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    written: Written,
) -> None:
    stock = supplied(profiles)
    intent = await profiles.async_follow_intent(entry.entry_id, catalog(stock))
    assert intent is not None

    async def report(state: str) -> None:
        assert await profiles.async_follow_result(
            entry.entry_id,
            intent["intent_id"],
            {"state": state, "desired_ref": stock["ref"], "applied_ref": stock["ref"]},
        )

    await report("current")
    written.clear()
    await report("offline")
    await report("current")
    assert written == []
    await report("offline")
    await profiles.async_save(BODY, profiles.generation)
    assert len(written) == 1
    assert (await _crash(hass)).convergence(entry.entry_id)["state"] == "offline"


async def test_each_dispatch_is_on_disk_before_the_panel_is_asked(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    written: Written,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the token is new: no catalogue floor or running revision joins it."""
    old = supplied(profiles)
    native.status = catalog(old)
    enrolling = ProfileConvergence(hass, profiles)
    await enrolling.async_start()
    await _settle(hass)
    await enrolling.async_stop()
    assert profiles.convergence(entry.entry_id)["applied_ref"] == old["ref"]
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    stored: list[dict[str, Any]] = []

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        stored.append(written[-1]["managed"]["intents"][entry.entry_id])
        refusal = await native.apply(event)
        if native.receipt is None:
            return refusal
        native.receipt["ref"] = newer["ref"]
        return native.result()

    live.answers["profiles.managed_apply"] = apply
    native.apply_error = "profile-busy"
    updated = await _crash(hass)
    worker = ProfileConvergence(hass, updated)
    try:
        await worker.async_start()
        await _settle(hass)
        assert updated.convergence(entry.entry_id)["state"] == "error"
        worker.changed()
        await _settle(hass)
        await worker.async_stop()

        # A crash after the refused attempt sends the same token once more.
        native.apply_error = None
        restored = await _crash(hass)
        worker = ProfileConvergence(hass, restored)
        await worker.async_start()
        await _settle(hass)
        assert restored.convergence(entry.entry_id)["state"] == "applying"
        assert len(stored) == len(native.applies) == 3
        for on_disk, sent in zip(stored, native.applies, strict=True):
            assert on_disk["dispatched_intent"] == {
                "intent_id": sent["intent_id"],
                "sequence": sent["sequence"],
                "ref": newer["ref"],
            }
        assert len({sent["sequence"] for sent in native.applies}) == 1
    finally:
        await worker.async_stop()


@pytest.mark.parametrize(
    "state", ["offline", "unsupported", "error", "pending", "applying"]
)
@pytest.mark.parametrize("was_applied", [False, True])
async def test_crash_after_unsaved_progress_recovers_without_a_second_apply(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    written: Written,
    state: str,
    was_applied: bool,
) -> None:
    await _assign(profiles, entry)
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await _settle(hass)
        if was_applied:
            native.healthy()
            worker.changed()
            await _settle(hass)
            assert profiles.convergence(entry.entry_id)["state"] == "applied"
        await worker.async_stop()
        intent = await profiles.async_follow_intent(entry.entry_id, None)
        assert intent is not None
        written.clear()
        await profiles.async_follow_result(
            entry.entry_id,
            intent["intent_id"],
            {
                "state": state,
                "sequence": intent["sequence"],
                "desired_ref": intent["ref"],
                "applied_ref": intent["applied_ref"],
            },
        )
        assert profiles.convergence(entry.entry_id)["state"] == state
        assert written == []

        restored = await _crash(hass)
        native.healthy()
        worker = ProfileConvergence(hass, restored)
        await worker.async_start()
        await _settle(hass)
        status = restored.convergence(entry.entry_id)
        assert status["state"] == "applied"
        assert status["applied_ref"] == intent["ref"]
        assert len(native.applies) == 1
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("state", ["applied", "rolled_back", "rejected"])
async def test_settled_result_is_on_disk_at_once(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    native: NativeProfiles,
    written: Written,
    state: str,
) -> None:
    await _assign(profiles, entry)
    if state == "rejected":
        native.apply_error = "profile-incompatible"
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await _settle(hass)
        if state != "rejected":
            native.healthy() if state == "applied" else native.rollback()
            worker.changed()
            await _settle(hass)
        assert written[-1]["managed"]["intents"][entry.entry_id]["state"] == state
        await worker.async_stop()

        restored = await _crash(hass)
        worker = ProfileConvergence(hass, restored)
        await worker.async_start()
        await _settle(hass)
        assert restored.convergence(entry.entry_id)["state"] == state
        assert len(native.applies) == 1
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("settled", ["rejected", "rolled_back"])
async def test_leaving_a_settled_result_is_on_disk_at_once(
    hass: HomeAssistant, profiles: ProfileLibrary, entry: MockConfigEntry, settled: str
) -> None:
    """A stale stored refusal would keep a later start from sending the profile."""
    stock = supplied(profiles)
    intent = await profiles.async_follow_intent(entry.entry_id, catalog(stock))
    assert intent is not None
    for state in (settled, "current"):
        await profiles.async_follow_result(
            entry.entry_id,
            intent["intent_id"],
            {"state": state, "desired_ref": stock["ref"], "applied_ref": stock["ref"]},
        )
        stored = await _crash(hass)
        assert stored.convergence(entry.entry_id)["state"] == state


async def test_progress_after_an_unverified_write_restores_the_accepted_document(
    hass: HomeAssistant,
    profiles: ProfileLibrary,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refused edit reached the file, so only another write can undo it."""
    stock = supplied(profiles)
    intent = await profiles.async_follow_intent(entry.entry_id, catalog(stock))
    assert intent is not None
    load = Store.async_load

    async def unreadable(self: Any) -> Any:
        if self.key == f"{DOMAIN}.device_profiles":
            raise HomeAssistantError("controlled readback failure")
        return await load(self)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "async_load", unreadable)
        with pytest.raises(HomeAssistantError):
            await profiles.async_save(BODY, profiles.generation)
    assert len((await _crash(hass)).view()["profiles"]) > len(
        profiles.view()["profiles"]
    )
    await profiles.async_follow_result(
        entry.entry_id,
        intent["intent_id"],
        {"state": "offline", "desired_ref": stock["ref"], "applied_ref": None},
    )
    restored = await _crash(hass)
    assert restored.generation == profiles.generation
    assert restored.view()["profiles"] == profiles.view()["profiles"]
