"""Dormant diagnostic plans through real Core documents, auth and sessions."""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_delivery_plan as planner
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_observations import Core, _report, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED
from tests.test_transport import HELLO, WsClientFactory, _send
from tests.test_transport import entry as entry


def _unavailable(plan: Any) -> None:
    assert plan.status == "unavailable"
    assert plan.reason
    assert plan.entity_ids == ()
    assert plan.filter_hash is None


def _storage_bytes(directory: str) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in Path(directory).iterdir()}


async def _second_dashboard(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_ws_client: WsClientFactory,
    *,
    admin_only: bool = False,
) -> dict[str, Any]:
    admin = await hass_ws_client(hass)
    response = await _send(
        admin,
        {
            "type": "lovelace/dashboards/create",
            "url_path": "second-dashboard",
            "title": "Second",
            "mode": "storage",
            "require_admin": admin_only,
            "show_in_sidebar": True,
        },
    )
    assert response["success"], response
    hass.states.async_set("sensor.temperature", "20")
    hass.states.async_set("light.alpha", "off")
    await _save(hass, _config("sensor.temperature", "light.alpha"), "second-dashboard")
    await peer.service.async_report_dashboard(peer.entry.entry_id, "second-dashboard")
    await _settle(hass)
    await admin.close()
    return response["result"]


async def test_two_scopes_use_panel_user_and_return_frozen_read_only_plan(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
) -> None:
    """The caller gets only its user's readable union, without any write or command."""
    await _second_dashboard(hass, peer, hass_ws_client)
    await _save(hass, _config("light.alpha", "light.second"))
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"light.alpha": True, "sensor.temperature": True}}}
    )
    await _settle(hass)
    scope = ("lovelace", "second-dashboard")
    before = {key: await peer.service.async_get_document(key) for key in scope}
    stored = {
        key: await Store(hass, 1, documents.storage_key(key)).async_load()
        for key in scope
    }
    paths = await hass.async_add_executor_job(
        _storage_bytes, hass.config.path(".storage")
    )
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    status, counts = deepcopy(session.filter_status), dict(session.command_counts)
    plan = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    assert plan.status == "diagnostic"
    assert plan.entry_id == peer.entry.entry_id
    assert plan.user_id == hass_read_only_user.id
    assert plan.scope == scope
    assert plan.entity_ids == ("light.alpha", "sensor.temperature")
    assert plan.filter_hash == "b5b1192fb0c1e55e"
    assert isinstance(plan.documents, tuple)
    assert tuple(fence.dashboard for fence in plan.documents) == scope
    for fence in plan.documents:
        doc = before[fence.dashboard]
        assert doc is not None
        for name in (
            "identity",
            "incarnation",
            "revision",
            "source_revision",
            "audit_generation",
        ):
            assert getattr(fence, name) == doc[name]
        binding = doc.get("source_binding") or {}
        assert fence.source_version == binding.get("version")
        assert fence.source_hash == binding.get("hash")
        with pytest.raises(FrozenInstanceError):
            fence.revision = -1
    with pytest.raises(FrozenInstanceError):
        plan.entity_ids = ()
    assert {key: await peer.service.async_get_document(key) for key in scope} == before
    assert {
        key: await Store(hass, 1, documents.storage_key(key)).async_load()
        for key in scope
    } == stored
    assert (
        await hass.async_add_executor_job(_storage_bytes, hass.config.path(".storage"))
        == paths
    )
    assert session.filter_status == status
    assert session.command_counts == counts
    # Returned snapshots do not change when the actual source publishes a new set.
    snapshot = deepcopy(plan)
    await _save(hass, _config("light.second"))
    await _settle(hass)
    assert plan == snapshot


async def test_empty_permission_projection_has_filtered_empty_hash(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {}}})
    plan = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    assert plan.status == "diagnostic"
    assert plan.entity_ids == ()
    assert plan.filter_hash == "e3b0c44298fc1c14"


@pytest.mark.parametrize("failure", ["adapter", "index", "analysis"])
async def test_last_good_does_not_become_a_usable_plan_on_read_failure(
    hass: HomeAssistant, peer: ShadowPeer, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    good = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    assert good.status == "diagnostic" and good.entity_ids == ("light.first",)
    if failure == "adapter":
        monkeypatch.setattr(hass.data[LOVELACE_DATA], "dashboards", [])
        await peer.service.async_refresh()
    elif failure == "analysis":
        await _save(hass, {"views": "not a valid dashboard"})
        await _settle(hass)
    else:
        # An invalid physical index cannot authorize retained document Stores.
        peer.service.async_stop()
        await Store(hass, 1, documents.INDEX_KEY).async_save({"dashboards": "invalid"})
        hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
        current = await documents.async_setup_filter_documents(hass)
        assert current.diagnostics()["unavailable"]["index"] == "invalid_document"
    _unavailable(await planner.async_plan_panel_filter(hass, peer.entry.entry_id))


@pytest.mark.parametrize(
    "change",
    [
        "permissions",
        "permissions_final",
        "deactivated",
        "binding",
        "closed",
        "replacement",
        "replacement_same_token",
        "source",
        "source_only",
        "source_before_refresh",
        "audit_generation",
        "recreated",
        "deleted_before_refresh",
        "recreated_published",
        "scope",
        "service",
    ],
)
async def test_authentication_await_rechecks_published_snapshot_boundaries(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Auth and published owner fences are coherent across authentication awaits."""
    second = None
    baseline = None
    if change in {"recreated", "deleted_before_refresh", "recreated_published"}:
        second = await _second_dashboard(hass, peer, hass_ws_client)
        baseline = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    elif change == "source_before_refresh":
        baseline = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held(user_id: str) -> Any:
        nonlocal calls
        if user_id == hass_read_only_user.id:
            calls += 1
            if calls == (3 if change == "permissions_final" else 2):
                entered.set()
                await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    call = asyncio.create_task(
        planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if change.startswith("permissions"):
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {"light.second": True}}}
            )
        elif change == "deactivated":
            # Exercise the real auth user's inactive flag without Core's
            # independent token-revocation/socket teardown side effects.
            hass_read_only_user.is_active = False
        elif change == "binding":
            hass.config_entries.async_update_entry(
                peer.entry,
                data={**peer.entry.data, CONF_TRANSPORT_USER_ID: "another-user"},
            )
        elif change == "closed":
            await peer.panel.client.close()
            await asyncio.sleep(0)
        elif change.startswith("replacement"):
            client = await hass_ws_client(hass, hass_read_only_access_token)
            if change == "replacement_same_token":
                session = async_get_sessions(hass).get(peer.entry.entry_id)
                assert session is not None
                monkeypatch.setattr(
                    "custom_components.panel_assistant.transport.secrets.token_urlsafe",
                    lambda _: session.token,
                )
            hello = await _send(client, {**HELLO, "capabilities": MANAGED})
            assert hello["success"], hello
        elif change == "source":
            await _save(hass, _config("light.second"))
            await _settle(hass)
        elif change == "source_only":
            await _save(
                hass, {**_config("light.first", "light.second"), "title": "New title"}
            )
            await _settle(hass)
        elif change == "source_before_refresh":
            monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
            await _save(hass, _config("light.second"))
        elif change == "audit_generation":
            before = await peer.service.async_get_document("lovelace")
            peer.service.schedule("resources")
            await _settle(hass)
            after = await peer.service.async_get_document("lovelace")
            assert before is not None and after is not None
            assert after["audit_generation"] > before["audit_generation"]
            assert (
                after["revision"],
                after["source_revision"],
                after["effective"],
            ) == (
                before["revision"],
                before["source_revision"],
                before["effective"],
            )
        elif change in {"recreated", "deleted_before_refresh", "recreated_published"}:
            assert second is not None
            if change != "recreated_published":
                monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
            admin = await hass_ws_client(hass)
            response = await _send(
                admin,
                {"type": "lovelace/dashboards/delete", "dashboard_id": second["id"]},
            )
            assert response["success"], response
            if change == "recreated_published":
                await _settle(hass)
            if change != "deleted_before_refresh":
                response = await _send(
                    admin,
                    {
                        "type": "lovelace/dashboards/create",
                        "url_path": "second-dashboard",
                        "title": "Replacement",
                        "mode": "storage",
                        "require_admin": False,
                        "show_in_sidebar": True,
                    },
                )
                assert response["success"], response
            if change == "recreated_published":
                await _save(
                    hass,
                    _config("sensor.temperature", "light.alpha"),
                    "second-dashboard",
                )
                await peer.service.async_report_dashboard(
                    peer.entry.entry_id, "second-dashboard"
                )
                await _settle(hass)
                current = await peer.service.async_get_document("second-dashboard")
                assert baseline is not None and current is not None
                assert current["incarnation"] != baseline.documents[1].incarnation
            await admin.close()
        elif change == "scope":
            await peer.service.async_remove_panel(peer.entry.entry_id)
            await _settle(hass)
        else:
            peer.service.async_stop()
            hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
            await documents.async_setup_filter_documents(hass)
        release.set()
        result = await asyncio.wait_for(call, 5)
        if change in {"recreated", "source_before_refresh"}:
            # Core reuses the same registry id before the owner publishes its
            # deletion epoch. A diagnostic plan is not live-source readiness.
            assert result == baseline
            assert result.status == "diagnostic"
        else:
            _unavailable(result)
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        if change == "deactivated":
            hass_read_only_user.is_active = True


async def test_published_source_refresh_is_usable_on_the_next_call(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    before = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    await _save(hass, _config("light.second"))
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"light.second": True}}}
    )
    await _settle(hass)
    after = await planner.async_plan_panel_filter(hass, peer.entry.entry_id)
    assert before.entity_ids == ("light.first",)
    assert after.status == "diagnostic"
    assert after.entity_ids == ("light.second",)
    assert after.filter_hash != before.filter_hash
    assert after.documents != before.documents


async def test_raw_observations_never_expand_the_projected_effective_set(
    hass: HomeAssistant,
    core: Core,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hass.states.async_set("sensor.raw_only", "1")
    hass_read_only_user.mock_policy({"entities": True})
    await core.service.async_set_panel_scope(entry.entry_id, "lovelace", None)
    await _settle(hass)
    result = await _report(core.admin, read=["sensor.raw_only"])
    assert result["accepted"] == 1
    saved = await _wait_saved(hass, "lovelace", {"sensor.raw_only"})
    assert "sensor.raw_only" not in saved["effective"]
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, {**HELLO, "capabilities": MANAGED})
    assert hello["success"], hello
    before = await core.service.async_get_document("lovelace")
    plan = await planner.async_plan_panel_filter(hass, entry.entry_id)
    assert plan.status == "diagnostic"
    assert plan.entity_ids == ("light.static",)
    assert await core.service.async_get_document("lovelace") == before
    # Raw-only traffic during an authentication await cannot starve a stable plan.
    original = hass.auth.async_get_user
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def held(user_id: str) -> Any:
        nonlocal calls
        if user_id == hass_read_only_user.id:
            calls += 1
            if calls == 2:
                entered.set()
                await release.wait()
        return await original(user_id)

    monkeypatch.setattr(hass.auth, "async_get_user", held)
    call = asyncio.create_task(planner.async_plan_panel_filter(hass, entry.entry_id))
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        hass.states.async_set("sensor.other_raw", "2")
        result = await _report(core.admin, read=["sensor.other_raw"])
        assert result["accepted"] == 1
        await _wait_saved(hass, "lovelace", {"sensor.other_raw"})
        release.set()
        assert await asyncio.wait_for(call, 5) == plan
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)


async def test_admin_only_dashboard_is_not_a_plan_for_the_panel_user(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_ws_client: WsClientFactory,
) -> None:
    await _second_dashboard(hass, peer, hass_ws_client, admin_only=True)
    _unavailable(await planner.async_plan_panel_filter(hass, peer.entry.entry_id))
