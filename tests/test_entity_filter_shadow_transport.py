"""Collection progress through real Core WebSocket management delivery."""

import asyncio
import json
from collections.abc import AsyncGenerator
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_shadow as shadow
from custom_components.panel_assistant.entity_filter_runtime import (
    async_setup_filter_runtime,
)
from custom_components.panel_assistant.runtime import async_get_filter_runtime
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY, Panel
from tests.test_transport import HELLO, WsClientFactory, _send
from tests.test_transport import entry as entry


class ShadowPeer:
    """Answer existing read operations at the remote end of the real transport."""

    def __init__(self, panel: Panel, entry: Any, service: Any) -> None:
        self.panel = panel
        self.entry = entry
        self.service = service
        self.requests: list[dict[str, Any]] = []
        self.calls: list[asyncio.Task[dict[str, Any]]] = []
        self.rows = [
            {"entity_id": entity_id, "static": True, "pinned": False, "excluded": False}
            for entity_id in ("light.first", "light.second")
        ]
        digest = shadow.filter_hash(row["entity_id"] for row in self.rows)
        self.status = {
            "enabled": True,
            "entity_count": 2,
            "filter_hash": digest,
            "runtime": {"active": True, "filterHash": digest, "entityCount": 2},
            "learning": {
                "stream_mode": "filtered",
                "stream_filter_hash": digest,
                "renderer_hold_released": False,
            },
        }

    def start(self, hass: HomeAssistant) -> asyncio.Task[dict[str, Any]]:
        call = asyncio.create_task(
            shadow.async_collect_shadow(hass, self.entry.entry_id)
        )
        self.calls.append(call)
        return call

    async def next(self) -> dict[str, Any]:
        while True:
            event = await self.panel.manage()
            if event["op"] == "snapshot":
                # The ordinary coordinator request on hello is independent of C6.
                await self.panel.answer(
                    event,
                    "applied",
                    result={"health": HEALTH_LINE, "status": STATUS_BODY},
                )
                continue
            assert event["op"] in {
                "dashboard.entity_filter",
                "dashboard.entities",
                "dashboard.entities.issues",
            }
            assert set(event) <= {
                "kind",
                "command_id",
                "session",
                "op",
                "args",
                "deadline_ms",
            }
            if event["op"] == "dashboard.entities":
                assert event["args"] == {
                    "filter": event["args"]["filter"],
                    "offset": event["args"]["offset"],
                    "limit": 500,
                    "sort": "entity_id",
                    "dir": "asc",
                }
            self.requests.append(event)
            return event

    async def answer(self, event: dict[str, Any], bad_page: str | None = None) -> None:
        if event["op"] == "dashboard.entity_filter":
            result = self.status
        elif event["op"] == "dashboard.entities":
            offset = event["args"]["offset"]
            result = {
                "items": self.rows[offset : offset + 1],
                "total": 2,
                "offset": offset,
                "stream_mode": "filtered",
            }
            if bad_page is not None:
                result["items"] = [] if bad_page == "empty" else "malformed"
        else:
            result = {"items": []}
        answer = await self.panel.answer(event, "applied", result=result)
        assert answer["success"], answer


async def inert_filter_runtime(hass: HomeAssistant) -> None:
    """Replace the default runtime, which serves every panel, with one serving none."""
    owner = async_get_filter_runtime(hass)
    if owner is not None and owner._enrolled is None:
        await owner.async_stop()
        async_setup_filter_runtime(hass)


@pytest.fixture
async def peer(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[ShadowPeer]:
    assert await async_setup_component(hass, "lovelace", {})
    # These callers drive collection, handover and delivery by hand.
    await inert_filter_runtime(hass)
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    hass_read_only_user.groups = [
        Group(
            name="Limited", policy={"entities": {"entity_ids": {"light.first": True}}}
        )
    ]
    hass.states.async_set("light.first", "off")
    hass.states.async_set("light.second", "on")
    await _save(hass, _config("light.first", "light.second"))
    service = await documents.async_setup_filter_documents(hass)
    await service.async_set_panel_scope(entry.entry_id, "lovelace", None)
    await _settle(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(client, {**HELLO, "capabilities": MANAGED})
    assert hello["success"], hello
    result = ShadowPeer(Panel(client, hello), entry, service)
    try:
        yield result
    finally:
        for call in result.calls:
            if not call.done():
                call.cancel()
        await asyncio.gather(*result.calls, return_exceptions=True)
        await client.close()


def _progress(report: dict[str, Any]) -> dict[str, Any]:
    progress: dict[str, Any] = report["collection"]
    assert set(progress) == {
        "stage",
        "phase",
        "operation",
        "selector",
        "offset",
        "request_index",
        "completed_requests",
        "completed_pages",
        "elapsed_ms",
        "stage_elapsed_ms",
        "remaining_ms",
    }
    assert 0 <= progress["stage_elapsed_ms"] <= progress["elapsed_ms"]
    assert progress["remaining_ms"] >= 0
    return progress


async def test_complete_progress_preserves_permissions_and_read_sequence(
    hass: HomeAssistant, peer: ShadowPeer
) -> None:
    before = await peer.service.async_get_document("lovelace")
    call = peer.start(hass)
    for _ in range(7):
        await peer.answer(await peer.next())
    report = await call
    assert report["status"] == "complete"
    comparison = report["comparison"]
    assert comparison["would_send"] == ["light.first"]
    assert comparison["applied"] == ["light.first", "light.second"]
    assert comparison["shortfalls"]["permission_denied"] == ["light.second"]
    assert comparison["hash"]["status"] == "pass"
    assert comparison["window_acceptance"] == "not_measured"
    assert await peer.service.async_get_document("lovelace") == before
    assert [
        (e["op"], e.get("args", {}).get("filter"), e.get("args", {}).get("offset"))
        for e in peer.requests
    ] == [
        ("dashboard.entity_filter", None, None),
        ("dashboard.entities", "subscribed", 0),
        ("dashboard.entities", "subscribed", 1),
        ("dashboard.entities", "all", 0),
        ("dashboard.entities", "all", 1),
        ("dashboard.entities.issues", None, None),
        ("dashboard.entity_filter", None, None),
    ]
    progress = _progress(report)
    assert progress["stage"] == "complete"
    assert progress["phase"] == "complete"
    assert progress["operation"] is progress["selector"] is progress["offset"] is None
    assert progress["request_index"] == progress["completed_requests"] == 7
    assert progress["completed_pages"] == {"subscribed": 2, "all": 2}


@pytest.mark.parametrize(
    ("request_index", "stage", "selector", "offset", "pages"),
    [
        (1, "filter_before", None, None, {"subscribed": 0, "all": 0}),
        (3, "subscribed", "subscribed", 1, {"subscribed": 1, "all": 0}),
        (5, "catalogue", "all", 1, {"subscribed": 2, "all": 1}),
    ],
)
async def test_timeout_identifies_wait_and_late_reply_cannot_change_snapshot(
    hass: HomeAssistant,
    peer: ShadowPeer,
    monkeypatch: pytest.MonkeyPatch,
    request_index: int,
    stage: str,
    selector: str | None,
    offset: int | None,
    pages: dict[str, int],
) -> None:
    monkeypatch.setattr(shadow, "COLLECTION_TIMEOUT", 0.3)
    call = peer.start(hass)
    for _ in range(request_index - 1):
        await peer.answer(await peer.next())
    waiting = await peer.next()
    report = await asyncio.wait_for(call, timeout=2)
    assert report["status"] == "unavailable"
    assert report["reason"] == "collection_timeout"
    assert report["comparison"] is None
    progress = _progress(report)
    assert progress["stage"] == stage
    assert progress["phase"] == "awaiting_reply"
    assert progress["operation"] == waiting["op"]
    assert progress["selector"] == selector
    assert progress["offset"] == offset
    assert progress["request_index"] == request_index
    assert progress["completed_requests"] == request_index - 1
    assert progress["completed_pages"] == pages
    assert progress["elapsed_ms"] >= 290
    assert progress["remaining_ms"] == 0
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    assert not session.pending
    assert waiting["command_id"] in session.late
    frozen = deepcopy(report)
    await peer.answer(waiting)
    assert waiting["command_id"] not in session.late
    assert session.recent_outcomes[-1]["late"] is True
    assert report == frozen
    assert len(peer.requests) == request_index


@pytest.mark.parametrize("bad_page", ["empty", "malformed"])
async def test_bad_continuation_reports_validation_without_comparison(
    hass: HomeAssistant, peer: ShadowPeer, bad_page: str
) -> None:
    call = peer.start(hass)
    for _ in range(4):
        await peer.answer(await peer.next())
    await peer.answer(await peer.next(), bad_page)
    report = await call
    assert report["status"] == "unavailable"
    assert report["reason"] == (
        "incomplete_all_pages" if bad_page == "empty" else "invalid_all_page"
    )
    assert report["comparison"] is None
    progress = _progress(report)
    assert progress["stage"] == "catalogue"
    assert progress["phase"] == "validating"
    assert progress["selector"] == "all"
    assert progress["offset"] == 1
    assert progress["request_index"] == progress["completed_requests"] == 5
    assert progress["completed_pages"] == {"subscribed": 2, "all": 1}


async def test_failed_reply_reports_bounded_request_failure(
    hass: HomeAssistant, peer: ShadowPeer
) -> None:
    call = peer.start(hass)
    waiting = await peer.next()
    private_body = "private-peer-result-" + "x" * 8192
    answer = await peer.panel.answer(
        waiting, "failed", code="failed", result={"body": private_body}
    )
    assert answer["success"], answer
    report = await call
    assert report["status"] == "unavailable"
    assert report["reason"] == "panel_read_failed"
    assert report["comparison"] is None
    progress = _progress(report)
    assert progress["stage"] == "filter_before"
    assert progress["phase"] == "request_failed"
    assert progress["operation"] == waiting["op"]
    assert progress["selector"] is progress["offset"] is None
    assert progress["request_index"] == 1
    assert progress["completed_requests"] == 0
    assert progress["completed_pages"] == {"subscribed": 0, "all": 0}
    assert len(json.dumps(progress).encode()) < 1024
    assert private_body not in json.dumps(report)
    frozen = deepcopy(report)
    await peer.answer(waiting)
    assert report == frozen


async def test_source_fence_still_rejects_completed_panel_reads(
    hass: HomeAssistant, peer: ShadowPeer
) -> None:
    call = peer.start(hass)
    for _ in range(5):
        await peer.answer(await peer.next())
    issues = await peer.next()
    assert issues["op"] == "dashboard.entities.issues"
    peer.service.documents["lovelace"]["source_revision"] = "changed"
    await peer.answer(issues)
    await peer.answer(await peer.next())
    report = await call
    assert report["status"] == "unavailable"
    assert report["reason"] == "documents_changed"
    assert report["comparison"] is None
    progress = _progress(report)
    assert progress["stage"] == "documents_after"
    assert progress["phase"] == "validating"
    assert progress["completed_requests"] == 7
    assert progress["completed_pages"] == {"subscribed": 2, "all": 2}


async def test_caller_cancellation_propagates_through_real_delivery(
    hass: HomeAssistant, peer: ShadowPeer
) -> None:
    call = peer.start(hass)
    waiting = await peer.next()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    assert not session.pending
    assert waiting["command_id"] in session.late
    await peer.answer(waiting)
    assert session.recent_outcomes[-1]["late"] is True
    assert len(peer.requests) == 1
