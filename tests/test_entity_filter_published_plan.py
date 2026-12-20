"""Opt-in published plans through actual Core documents, users and sessions."""

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_delivery_plan as planner
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_delivery_plan import _storage_bytes, _unavailable
from tests.test_entity_filter_dependency_basis import DependencyCaller, _definitions
from tests.test_entity_filter_dependency_basis import dependency as dependency
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_manual_storage import _edit
from tests.test_entity_filter_observations import Core, _report, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_published_readiness import _save_changed_source
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED
from tests.test_transport import HELLO, WsClientFactory, _send
from tests.test_transport import entry as entry


async def test_published_plan_is_permission_projected_and_read_only(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    """The stronger read remains a diagnostic, with no write or panel request."""
    before = await peer.service.async_get_document("lovelace")
    stored = await Store(hass, 1, documents.storage_key("lovelace")).async_load()
    paths = await hass.async_add_executor_job(
        _storage_bytes, hass.config.path(".storage")
    )
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    counts, status = dict(session.command_counts), deepcopy(session.filter_status)
    diagnostic = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    published = await planner.async_plan_panel_filter(
        hass, peer.entry.entry_id, require_published_readiness=True
    )
    assert published == diagnostic
    assert published.status == "diagnostic"
    assert published.user_id == hass_read_only_user.id
    assert published.scope == ("lovelace",)
    assert published.entity_ids == ("light.first",)
    assert published.filter_hash
    assert await peer.service.async_get_document("lovelace") == before
    assert (
        await Store(hass, 1, documents.storage_key("lovelace")).async_load() == stored
    )
    assert (
        await hass.async_add_executor_job(_storage_bytes, hass.config.path(".storage"))
        == paths
    )
    assert session.command_counts == counts
    assert session.filter_status == status


async def test_pending_saved_source_refuses_until_its_analysis_is_published(
    hass: HomeAssistant, peer: ShadowPeer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Last-good diagnostics survive a queued save, without claiming readiness."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    baseline = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    assert baseline.status == "diagnostic"
    await _save_changed_source(hass, peer.service)
    assert await planner.async_plan_panel_filter(hass, peer.entry.entry_id) == baseline
    _unavailable(
        await planner.async_plan_panel_filter(
            hass, peer.entry.entry_id, require_published_readiness=True
        )
    )
    await peer.service.async_refresh()
    current = await planner.async_plan_panel_filter(
        hass, peer.entry.entry_id, require_published_readiness=True
    )
    assert current.status == "diagnostic"
    assert current.entity_ids == ()  # The new saved source names only a denied ID.
    assert current.documents != baseline.documents


@pytest.mark.parametrize(
    "change",
    ["initial_read", "final_auth_source", "manual", "scope", "session", "permissions"],
)
async def test_await_cannot_replace_the_original_published_plan_fence(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Actual input/lifecycle changes cannot be repaired by sampling a fresh token."""
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    before = await peer.service.async_get_document("lovelace")
    assert before is not None
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0
    if change == "initial_read":
        original_read = peer.service.async_get_document

        async def held_read(dashboard: str) -> Any:
            nonlocal calls
            snapshot = await original_read(dashboard)
            calls += 1
            if calls == 1:
                # This is the real first source-document read, not a fake fence.
                entered.set()
                await release.wait()
            return snapshot

        monkeypatch.setattr(peer.service, "async_get_document", held_read)
    else:
        original_auth = hass.auth.async_get_user

        async def held_auth(user_id: str) -> Any:
            nonlocal calls
            if user_id == hass_read_only_user.id:
                calls += 1
                if calls == (3 if change == "final_auth_source" else 2):
                    entered.set()
                    await release.wait()
            return await original_auth(user_id)

        monkeypatch.setattr(hass.auth, "async_get_user", held_auth)
    call = asyncio.create_task(
        planner.async_plan_panel_filter(
            hass, peer.entry.entry_id, require_published_readiness=True
        )
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if change in {"initial_read", "final_auth_source"}:
            await _save_changed_source(hass, peer.service)
        elif change == "manual":
            changed = await _edit(peer.service, before)
            assert changed["changed"] and changed["edit_revision"] == 1
        elif change == "scope":
            await peer.service.async_remove_panel(peer.entry.entry_id)
            await _settle(hass)
        elif change == "session":
            await peer.panel.client.close()
            await asyncio.sleep(0)
        else:
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {"light.second": True}}}
            )
        release.set()
        _unavailable(await asyncio.wait_for(call, 5))
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)


async def test_raw_only_evidence_during_auth_does_not_invalidate_published_plan(
    hass: HomeAssistant,
    core: Core,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real diagnostic admission/persistence neither starves nor expands the plan."""
    hass.states.async_set("sensor.raw_only", "1")
    hass_read_only_user.mock_policy({"entities": True})
    await core.service.async_set_panel_scope(entry.entry_id, "lovelace", None)
    await _settle(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await _send(client, {**HELLO, "capabilities": MANAGED}))["success"]
    baseline = await planner.async_plan_panel_filter(
        hass, entry.entry_id, require_published_readiness=True
    )
    assert baseline.status == "diagnostic"
    original_auth = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held_auth(user_id: str) -> Any:
        nonlocal calls
        if user_id == hass_read_only_user.id:
            calls += 1
            if calls == 2:
                entered.set()
                await release.wait()
        return await original_auth(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held_auth)
    call = asyncio.create_task(
        planner.async_plan_panel_filter(
            hass, entry.entry_id, require_published_readiness=True
        )
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        assert (await _report(core.admin, read=["sensor.raw_only"]))["accepted"] == 1
        saved = await _wait_saved(hass, "lovelace", {"sensor.raw_only"})
        assert saved["effective"] == ["light.static"]
        release.set()
        assert await asyncio.wait_for(call, 5) == baseline
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        await client.close()


async def test_external_input_change_during_final_auth_refuses_original_plan(
    hass: HomeAssistant,
    dependency: DependencyCaller,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Equal Core source and IDs cannot certify a superseded dependency snapshot."""
    owner = dependency.core.service
    hass_read_only_user.mock_policy({"entities": True})
    await owner.async_set_panel_scope(entry.entry_id, "lovelace", None)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await _send(client, {**HELLO, "capabilities": MANAGED}))["success"]
    await _settle(hass)
    await owner.async_refresh()
    baseline = await planner.async_plan_panel_filter(
        hass, entry.entry_id, require_published_readiness=True
    )
    assert baseline.status == "diagnostic", baseline
    assert baseline.entity_ids == ("light.static",)
    before = await dependency.document()
    original_auth = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held_final_auth(user_id: str) -> Any:
        nonlocal calls
        if user_id == hass_read_only_user.id:
            calls += 1
            if calls == 3:
                entered.set()
                await release.wait()
        return await original_auth(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held_final_auth)
    call = asyncio.create_task(
        planner.async_plan_panel_filter(
            hass, entry.entry_id, require_published_readiness=True
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        previous_context = owner.context_fence("lovelace")
        dependency.replace(_definitions("D"))
        await hass.data[LOVELACE_DATA].resources.async_create_item(
            {"res_type": "module", "url": "/local/planner-dependency.js"}
        )
        assert owner.context_fence("lovelace") != previous_context
        release.set()
        refused = await asyncio.wait_for(call, 5)
        _unavailable(refused)
        assert refused.reason == "published_analysis_changed"
        # The old published fields still match. Refusal depends on the captured
        # owner's input lifetime, which the resource event has invalidated.
        assert await dependency.document() == before
        await owner.async_refresh()
        changed = await dependency.document()
        assert changed["source_hash"] != before["source_hash"]
        assert changed["source_revision"] == before["source_revision"] + 1
        for field in ("source_binding", "static", "effective", "revision"):
            assert changed[field] == before[field], field
        assert changed == await dependency.disk()
        current = await planner.async_plan_panel_filter(
            hass, entry.entry_id, require_published_readiness=True
        )
        assert current.status == "diagnostic"
        assert current.entity_ids == baseline.entity_ids
        assert current.filter_hash == baseline.filter_hash
        assert current.documents != baseline.documents
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        await client.close()
