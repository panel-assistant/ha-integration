"""First served sets through the selected runtime and authenticated panel session."""

import asyncio
from collections.abc import Awaitable, Callable
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.components import frontend, websocket_api
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.entity_filter_transport import ws_filter_report
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    session_manages,
)
from tests import test_entity_filter_runtime as callers
from tests.test_entity_filter_documents import (
    _config,
    _create_dashboard,
    _save,
    _settle,
)
from tests.test_entity_filter_handover import (
    HandoverPeer,
    _canonical,
    _digest,
    _document_and_store,
)
from tests.test_entity_filter_handover_delivery import _pause_payload, _quiet
from tests.test_entity_filter_seed import _yes
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_management import HEALTH_LINE, STATUS_BODY
from tests.test_transport import WsClientFactory

entry = callers.entry
forced_socket_cleanup = callers.forced_socket_cleanup
hass_storage = callers.hass_storage
peer = callers.peer
runtime_owner = callers.runtime_owner
transport_entry = callers.transport_entry

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)
_FIRST_SET = ("light.first", "sensor.manual_orphan")


@pytest.fixture
async def first_set_peer(peer: ShadowPeer, hass_read_only_user: Any) -> HandoverPeer:
    """Use the existing native peer without reporting a prior filtered set."""
    hass = peer.service.hass
    result = HandoverPeer(peer, await instance_id.async_get(hass))
    readable = ("light.first", "light.second", "sensor.manual_orphan")
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(readable, True)}}
    )
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, result.home, hass_read_only_user.id
    )
    await _save(hass, _config("light.first"))
    await _settle(hass)
    websocket_api.async_register_command(hass, ws_filter_report)
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None and session.filter_status is None
    assert "entity_filter" not in session.capabilities
    session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
    return result


def _configure_first_set(peer: HandoverPeer, stream: str) -> None:
    held = stream == "held"
    peer.status.update(enabled=False, entity_count=0, filter_hash=filter_hash(()))
    peer.status["runtime"].update(active=False, entityCount=0, filterHash="")
    peer.status["learning"].update(
        applied=False,
        activation_required=True,
        active_count=0,
        stream_mode=stream,
        stream_filter_hash="",
        stream_entity_count=0 if held else len(peer.subscribed),
        renderer_hold_released=not held,
    )
    custody = peer.evidence["custody"]
    raw = custody["raw_settings"]
    for key in ("filter_ids", "filter_instance", "applied_instance"):
        raw[f"dashboard_entity_{key}"] = None
    for key, value in (
        ("filter_enabled", "0"),
        ("learning_applied", "0"),
        ("initial_activation_pending", "1"),
    ):
        raw[f"dashboard_entity_{key}"]["value_text"] = value
    custody["encoded_owner_match"].update(filter_target=False, applied_target=False)
    peer.applied.update(hash="", count=0, stream=stream)


async def _first_native_status(peer: HandoverPeer, stream: str) -> None:
    _configure_first_set(peer, stream)
    await peer.report_applied()


def _first_set_receipt(peer: HandoverPeer) -> dict[str, Any]:
    learning = peer.status["learning"]
    if not learning["requested_enabled"]:
        return {"available": False, "reason": "first_set_unavailable"}
    evidence = peer.evidence
    custody = deepcopy(evidence["custody"])
    applied = custody["raw_settings"]["dashboard_entity_learning_applied"]
    if (
        applied is not None
        and applied["value_text"] == "1"
        and custody["encoded_owner_match"]["applied_target"]
    ):
        return {"available": False, "reason": "first_set_unavailable"}
    payload = {
        "available": True,
        "instance": evidence["instance"],
        "path": evidence["path"],
        "authority": "panel",
        "pending": None,
        "stream": learning["stream_mode"],
    }
    cohort = {
        "algorithm": "native-dashboard-first-set-v1",
        "sha256": _digest("native-dashboard-first-set-v1\n" + _canonical(payload)),
    }
    return {
        **payload,
        "cohort": cohort,
        "custody": custody,
        "custody_cohort": {
            "algorithm": "native-dashboard-custody-v1",
            "sha256": _digest(
                "native-dashboard-custody-v1\n"
                + _canonical({"cohort": cohort, "custody": custody})
            ),
        },
    }


def _expected_offer(peer: HandoverPeer) -> dict[str, Any]:
    return {
        "hash": filter_hash(_FIRST_SET),
        "entity_ids": list(_FIRST_SET),
        "first_set_target": {
            "instance": peer.evidence["instance"],
            "path": peer.evidence["path"],
            "custody_hash": _first_set_receipt(peer)["custody_cohort"]["sha256"],
        },
    }


async def _select_and_settle(
    peer: HandoverPeer,
    *,
    before_reply: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> list[dict[str, Any]]:
    """Serve native reads until the selected Core publisher settles."""
    async_select_filter_runtime(peer.hass, entry_ids=frozenset({peer.entry.entry_id}))
    settling = asyncio.create_task(peer.hass.async_block_till_done())
    peer.native.calls.append(settling)
    offers = []
    async with asyncio.timeout(8):
        while not settling.done():
            request = asyncio.create_task(peer.panel.manage())
            try:
                ready, _ = await asyncio.wait(
                    (settling, request), return_when=asyncio.FIRST_COMPLETED
                )
                if request not in ready:
                    break
                event = request.result()
                if event["op"] == "snapshot":
                    result = {"health": HEALTH_LINE, "status": STATUS_BODY}
                elif event["op"] == "entity_filter.apply":
                    offers.append(event["args"])
                    result = {"pending": False}
                else:
                    peer.requests.append(event)
                    assert event["op"] not in {
                        "dashboard.entities",
                        "dashboard.entity_filter",
                    }, event
                    if event["op"] == "dashboard.entities.evidence":
                        assert event["args"] == {"first_set": True}
                        result = _first_set_receipt(peer)
                    else:
                        result = peer.result(event)
                    if before_reply is not None:
                        await before_reply(event)
                await peer.answer(event, result)
            finally:
                if not request.done():
                    request.cancel()
                await asyncio.gather(request, return_exceptions=True)
        await settling
    await _quiet(peer.panel.client)
    return offers


@pytest.mark.parametrize("stream", ["held", "unfiltered"])
async def test_selected_runtime_serves_first_static_set_with_manual_pin(
    first_set_peer: HandoverPeer, stream: str
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, stream)
    assert peer.hass.states.get("sensor.manual_orphan") is None
    before, _ = await _document_and_store(peer)
    assert before["seeded"] == [] and before["observed"] == {}

    assert await _select_and_settle(peer) == [_expected_offer(peer)]
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert document["pins"] == ["sensor.manual_orphan"]
    assert document["observed"] == {}
    assert "dashboard.entities.evidence" in {event["op"] for event in peer.requests}


async def test_selected_runtime_projects_first_static_set_to_panel_read_permissions(
    first_set_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, "unfiltered")
    await _save(peer.hass, _config("light.first", "light.second"))
    await _settle(peer.hass)
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(_FIRST_SET, True)}}
    )
    before, _ = await _document_and_store(peer)
    assert before["static"] == ["light.first", "light.second"]

    assert await _select_and_settle(peer) == [_expected_offer(peer)]
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert document["static"] == before["static"]


@pytest.mark.parametrize("choice", ["disabled", "manual"])
async def test_selected_runtime_respects_native_choice_before_first_set(
    first_set_peer: HandoverPeer, choice: str
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, "unfiltered")
    peer.status["learning"].update(mode="manual", requested_enabled=False)
    if choice == "manual":
        await peer.report_applied(authority="manual")
    before = await _document_and_store(peer)

    assert await _select_and_settle(peer) == []
    assert await _document_and_store(peer) == before
    if choice == "disabled":
        assert peer.requests


def _render_dependent_config() -> dict[str, Any]:
    config = _config("light.first")
    config["views"][0]["cards"].append(
        {"type": "custom:auto-entities", "filter": {"template": "{{ states | list }}"}}
    )
    return config


@pytest.mark.parametrize("linked", [False, True])
async def test_generated_home_cannot_authorize_a_partial_first_set(
    first_set_peer: HandoverPeer, hass_read_only_user: Any, linked: bool
) -> None:
    """The built-in Home page has no saved Lovelace configuration."""
    peer = first_set_peer
    _configure_first_set(peer, "held")
    if not frontend.async_panel_exists(peer.hass, "home"):
        frontend.async_register_built_in_panel(peer.hass, "home")
    if linked:
        await _save(peer.hass, _config("light.first", navigation="/home"))
    else:
        await peer.service.async_set_panel_scope(
            peer.entry.entry_id, "/home", hass_read_only_user.id
        )
    await _settle(peer.hass)
    scope = peer.service.diagnostics()["scopes"][peer.entry.entry_id]
    assert set(scope) == ({"lovelace", "home"} if linked else {"home"})
    home = await peer.service.async_get_document("home")
    assert [item["type"] for item in home["findings"]] == ["runtime_coverage"]
    assert (await peer.finish(peer.start())).reason == "first_set_audit_required"
    assert await _select_and_settle(peer) == []


@pytest.mark.parametrize("dashboard", ["lovelace", "dashboard-areas"])
async def test_saved_areas_pin_cannot_authorize_a_partial_first_set(
    first_set_peer: HandoverPeer, hass_ws_client: WsClientFactory, dashboard: str
) -> None:
    """A pin cannot prove coverage of generated cards, even behind a link."""
    peer = first_set_peer
    areas = {"strategy": {"type": "areas"}}
    if dashboard == "lovelace":
        await _save(peer.hass, areas)
    else:
        admin = await hass_ws_client(peer.hass)
        await _create_dashboard(peer.hass, admin, dashboard, "light.second")
        await admin.close()
        await _save(peer.hass, areas, dashboard)
        await _save(peer.hass, _config("light.first", navigation=f"/{dashboard}"))
    await _settle(peer.hass)
    document = await peer.service.async_get_document(dashboard)
    await peer.service.manual.async_set_manual_mode(
        dashboard,
        "light.second",
        "pinned",
        incarnation=document["incarnation"],
        edit_revision=document["edit_revision"],
        actor_id="central-admin",
        authorize=_yes,
    )
    await _first_native_status(peer, "unfiltered")
    await _settle(peer.hass)
    before = await peer.service.async_get_document(dashboard)
    assert before["effective"] == ["light.second"]
    assert [row["type"] for row in before["findings"]] == ["runtime_coverage"]
    prepared = await peer.finish(peer.start())
    assert prepared.reason == "first_set_audit_required"
    assert await _select_and_settle(peer) == []
    assert await peer.service.async_get_document(dashboard) == before


async def test_selected_runtime_refuses_render_dependent_first_set_without_audit(
    first_set_peer: HandoverPeer,
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, "unfiltered")
    await _save(peer.hass, _render_dependent_config())
    await _settle(peer.hass)
    before = await _document_and_store(peer)
    assert before[0]["static"] == ["light.first"]
    assert [finding["type"] for finding in before[0]["findings"]] == [
        "template_all_states"
    ]
    assert before[0]["audits"] == {}

    assert await _select_and_settle(peer) == []
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize(
    "change", ["prior_applied", "foreign_instance", "current_status", "manual_custody"]
)
async def test_selected_runtime_requires_current_first_set_custody(
    first_set_peer: HandoverPeer, change: str
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, "held")
    custody = peer.evidence["custody"]
    raw = custody["raw_settings"]
    if change == "prior_applied":
        raw["dashboard_entity_learning_applied"]["value_text"] = "1"
        raw["dashboard_entity_applied_instance"] = dict(
            raw["dashboard_entity_override_instance"]
        )
        custody["encoded_owner_match"]["applied_target"] = True
    elif change == "foreign_instance":
        raw["dashboard_entity_instance_uuid"]["value_text"] = "0" * 32
    before = await _document_and_store(peer)
    changed = False

    async def change_native_evidence(event: dict[str, Any]) -> None:
        nonlocal changed
        if changed or event["op"] != "dashboard.entities.evidence":
            return
        if change == "current_status":
            changed = True
            await peer.report_applied(authority="manual")
        elif change == "manual_custody":
            changed = True
            custody["manual"].clear()
            raw["dashboard_entity_overrides"]["value_text"] = ""

    assert await _select_and_settle(peer, before_reply=change_native_evidence) == []
    assert await _document_and_store(peer) == before
    assert "dashboard.entities.evidence" in {event["op"] for event in peer.requests}
    assert changed is (change in {"current_status", "manual_custody"})


async def test_selected_runtime_rechecks_first_set_pin_read_after_payload_preparation(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = first_set_peer
    await _first_native_status(peer, "held")
    ready, resume = _pause_payload(peer, monkeypatch)

    async def revoke_pin_read() -> None:
        await ready.wait()
        try:
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {"light.first": True}}}
            )
        finally:
            resume.set()

    async with asyncio.TaskGroup() as tasks:
        revoke = tasks.create_task(revoke_pin_read())
        try:
            assert await _select_and_settle(peer) == []
            assert ready.is_set(), "first-set payload never reached final authorization"
            assert resume.is_set()
        finally:
            revoke.cancel()
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert document["pins"] == ["sensor.manual_orphan"]


@pytest.mark.parametrize("stream", ["held", "unfiltered"])
async def test_selected_runtime_bootstraps_without_native_report_or_scan(
    first_set_peer: HandoverPeer, stream: str
) -> None:
    peer = first_set_peer
    _configure_first_set(peer, stream)
    peer.status["learning"].update(last_sync_at=0, stream_entity_count=0)
    peer.evidence = {
        field: peer.evidence[field] for field in ("instance", "path", "custody")
    }
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None and session.filter_status is None

    assert await _select_and_settle(peer) == [_expected_offer(peer)]
    assert session.filter_status is None
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert document["pins"] == ["sensor.manual_orphan"]
    assert document["observed"] == {}
    assert "dashboard.entities.evidence" in {event["op"] for event in peer.requests}


async def test_selected_runtime_refuses_cold_first_set_without_filter_capability(
    first_set_peer: HandoverPeer,
) -> None:
    peer = first_set_peer
    _configure_first_set(peer, "held")
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None and session.filter_status is None
    session.capabilities -= {"entity_filter"}
    assert session_manages(session)
    before = await _document_and_store(peer)

    assert await _select_and_settle(peer) == []
    assert [event["op"] for event in peer.requests] == []
    assert await _document_and_store(peer) == before


async def test_selected_runtime_refuses_first_set_after_render_dependency_appears(
    first_set_peer: HandoverPeer,
) -> None:
    peer = first_set_peer
    _configure_first_set(peer, "held")
    changed = False

    async def make_render_dependent(event: dict[str, Any]) -> None:
        nonlocal changed
        if changed or event["op"] != "dashboard.entities.evidence":
            return
        changed = True
        await _save(peer.hass, _render_dependent_config())
        await peer.service.async_refresh()

    assert await _select_and_settle(peer, before_reply=make_render_dependent) == []
    assert changed
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert [finding["type"] for finding in document["findings"]] == [
        "template_all_states"
    ]
    assert document["seeded"] == []
