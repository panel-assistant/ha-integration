"""Shadow diagnostics through Core documents, permissions and manage delivery."""

import asyncio
import copy
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.auth.models import Group
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_shadow as shadow
from custom_components.panel_assistant import transport_sessions
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.transport_sessions import (
    CommandOutcome,
    PanelSession,
)
from tests.test_entity_filter_documents import (
    _config,
    _create_dashboard,
    _save,
    _settle,
)
from tests.test_entity_filter_documents import service as service

from .patch_bindings import set_everywhere


def _row(entity_id: str, **flags: bool) -> dict[str, Any]:
    return {
        "entity_id": entity_id,
        "static": False,
        "pinned": False,
        "excluded": False,
        **flags,
    }


class Panel:
    """Existing app operation replies, below the production manage envelope."""

    def __init__(self) -> None:
        self.applied = [_row("light.first", static=True)]
        self.catalogue = [
            _row("light.first", static=True, pinned=True),
            _row("light.second", static=True, excluded=True),
        ]
        self.mode = "filtered"
        self.reported_hash = shadow.filter_hash(["light.first"])
        self.calls: list[dict[str, Any]] = []
        self.change: Callable[[dict[str, Any]], None] = lambda _request: None
        self.issues = [
            {"type": "unbounded_selector", "view_path": "room", "ignored": True}
        ]

    async def deliver(
        self,
        _hass: Any,
        _session: Any,
        _label: str,
        fields: dict[str, Any],
        _wait: float,
        **_kwargs: Any,
    ) -> CommandOutcome:
        self.calls.append(copy.deepcopy(fields))
        self.change(fields)
        op = fields["op"]
        if op == "dashboard.entity_filter":
            result = {
                "enabled": self.mode == "filtered",
                "entity_count": len(self.applied),
                "filter_hash": self.reported_hash,
                "runtime": {
                    "active": self.mode == "filtered",
                    "filterHash": self.reported_hash,
                    "entityCount": len(self.applied),
                },
                "learning": {
                    "renderer_hold": "learning",
                    "renderer_hold_released": self.mode == "unfiltered",
                    "stream_mode": self.mode,
                    "stream_filter_hash": self.reported_hash
                    if self.mode == "filtered"
                    else "",
                },
            }
        elif op == "dashboard.entities":
            args = fields["args"]
            assert args["filter"] in {"subscribed", "all"}
            rows = self.applied if args["filter"] == "subscribed" else self.catalogue
            offset = args["offset"]
            # A server may return fewer rows than the requested limit.
            result = {
                "items": rows[offset : offset + 1],
                "total": len(rows),
                "limit": 1,
                "offset": offset,
                "stream_mode": self.mode,
            }
        else:
            assert op == "dashboard.entities.issues", "shadow must only read"
            result = {"items": self.issues}
        return CommandOutcome("applied", None, result)


@pytest.fixture
async def panel(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> Any:
    user = await hass.auth.async_create_user("Shadow user")
    user.is_owner = False
    user.groups = [
        Group(
            name="Limited", policy={"entities": {"entity_ids": {"light.first": True}}}
        )
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="test-panel",
        title="Panel",
        data={CONF_TRANSPORT_USER_ID: user.id, "address": "192.0.2.10"},
    )
    entry.add_to_hass(hass)
    session = PanelSession(
        entry_id=entry.entry_id,
        did="test-panel",
        token="test-session",
        connection=SimpleNamespace(),
        subscription_id=1,
        user_id=user.id,
        app_version="1.1.0-rc",
        app_version_code=1,
        contract_digest="test",
        capabilities=frozenset({"management"}),
        descriptors={},
        opened_at=dt_util.utcnow(),
    )

    class Sessions(dict):
        def latest(self, entry_id: str) -> Any:
            return self.get(entry_id)

    sessions = Sessions({entry.entry_id: session})
    set_everywhere(
        monkeypatch, transport_sessions, "async_get_sessions", lambda _hass: sessions
    )
    monkeypatch.setattr(shadow, "async_get_sessions", lambda _hass: sessions)
    panel = Panel()
    monkeypatch.setattr(transport_sessions, "async_deliver", panel.deliver)
    return panel, entry, session, sessions, user


def test_shared_panel_hash_vector_and_empty_stream() -> None:
    """The published protocol vector pins canonical bytes, not a second algorithm."""
    assert (
        shadow.filter_hash(["sensor.temperature", " light.alpha ", "light.alpha"])
        == "b5b1192fb0c1e55e"
    )
    assert shadow.filter_hash([]) == "e3b0c44298fc1c14"
    assert shadow.filter_hash(["light.alpha"], filtered=False) == ""
    with pytest.raises(ValueError, match="invalid_entity_ids"):
        shadow.filter_hash(["light.bad-name"])


async def test_diagnostics_reads_all_pages_and_projects_real_core_permissions(
    hass: HomeAssistant,
    service: Any,
    panel: Any,
) -> None:
    app, entry, _session, _sessions, _user = panel
    await _save(hass, _config("light.first", "light.second"))
    await _settle(hass)
    before = await service.async_get_document("lovelace")

    result = await async_get_config_entry_diagnostics(hass, entry)

    report = result["entity_filter_shadow"]
    assert report["status"] == "complete"
    comparison = report["comparison"]
    assert comparison["would_send"] == ["light.first"]
    assert comparison["applied"] == ["light.first"]
    assert comparison["hash"]["status"] == "pass"
    assert comparison["static_shortfall"] == []
    assert comparison["manual_import"] == {
        "status": "incomplete",
        "reason": "catalogue_and_current_issues_only",
        "action": "proposed_only",
        "pins": ["light.first"],
        "exclusions": ["light.second"],
        "acknowledged_findings": [("unbounded_selector", "room")],
    }
    assert comparison["size"]["would_send"]["entities"] == 1
    assert comparison["size"]["would_send"]["observed_first_snapshot_bytes"] is None
    assert comparison["size"]["would_send"]["state_json_estimate_bytes"] > 0
    assert comparison["window_acceptance"] == "not_measured"
    assert [
        call["args"]["offset"]
        for call in app.calls
        if call["op"] == "dashboard.entities" and call["args"]["filter"] == "all"
    ] == [0, 1]
    assert await service.async_get_document("lovelace") == before
    assert result["entry"]["address"] == "**REDACTED**"


async def test_scope_union_is_not_seeded_from_applied_and_classifies_shortfalls(
    hass: HomeAssistant,
    service: Any,
    panel: Any,
) -> None:
    app, entry, _session, _sessions, user = panel
    user.groups = [Group(name="All", policy={"entities": True})]
    hass.states.async_set("light.unexplained", "off")
    app.applied = [
        _row("light.first"),
        _row("light.gone"),
        _row("light.unexplained"),
    ]
    app.reported_hash = shadow.filter_hash(row["entity_id"] for row in app.applied)
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    comparison = report["comparison"]
    assert comparison["would_send"] == ["light.first"]
    assert comparison["shortfalls"]["no_longer_exists"] == ["light.gone"]
    assert comparison["shortfalls"]["unexplained"] == ["light.unexplained"]
    assert comparison["static_shortfall"] == ["light.second"]
    app.reported_hash = "0000000000000000"
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert report["comparison"]["hash"]["status"] == "fail"


async def test_transitive_scope_union_uses_registered_core_dashboards(
    hass: HomeAssistant, service: Any, panel: Any, hass_ws_client: Any
) -> None:
    app, entry, _session, _sessions, user = panel
    user.groups = [Group(name="All", policy={"entities": True})]
    client = await hass_ws_client(hass)
    await _create_dashboard(hass, client, "dashboard-next", "light.second")
    await _save(hass, _config("light.first", navigation="/dashboard-next/room"))
    await _settle(hass)
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert report["comparison"]["scope"] == ["lovelace", "dashboard-next"]
    assert report["comparison"]["would_send"] == ["light.first", "light.second"]
    assert app.applied == [_row("light.first", static=True)]


async def test_complete_empty_document_is_distinct_from_missing_document(
    hass: HomeAssistant, service: Any, panel: Any
) -> None:
    app, entry, *_ = panel
    await _save(hass, _config())
    await _settle(hass)
    app.applied = []
    app.catalogue = []
    app.reported_hash = shadow.filter_hash([])
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert report["status"] == "complete"
    assert report["comparison"]["would_send"] == []
    assert report["comparison"]["hash"]["status"] == "pass"
    service.documents.pop("lovelace")
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert report["status"] == "unavailable"
    assert report["comparison"] is None


@pytest.mark.parametrize("mode", ["unfiltered", "held"])
async def test_unfiltered_and_held_are_not_empty_filtered_success(
    hass: HomeAssistant,
    panel: Any,
    mode: str,
) -> None:
    app, entry, *_ = panel
    app.mode = mode
    report = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert report["status"] == "complete"
    comparison = report["comparison"]
    assert comparison["stream_mode"] == mode
    assert comparison["hash"]["computed"] == ""
    assert comparison["hash"]["status"] == "not_applicable"
    assert comparison["unfiltered_reason"]["learning"]["renderer_hold"] == "learning"


@pytest.mark.parametrize(
    "change",
    [
        "session",
        "binding",
        "entry_removed",
        "permission",
        "user",
        "incarnation",
        "source_revision",
        "audit_generation",
        "availability",
        "partial",
        "refusal",
        "invalid_runtime",
        "invalid_active",
        "invalid_count",
        "invalid_page",
        "same_hash_stream_change",
    ],
)
async def test_interrupted_evidence_never_becomes_empty_or_complete(
    hass: HomeAssistant,
    service: Any,
    panel: Any,
    change: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, entry, _session, sessions, user = panel

    def interrupt(fields: dict[str, Any]) -> None:
        if fields["op"] != "dashboard.entities.issues":
            return
        if change == "session":
            sessions.clear()
        elif change == "binding":
            hass.config_entries.async_update_entry(entry, data={})
        elif change == "entry_removed":
            monkeypatch.setattr(
                hass.config_entries, "async_get_entry", lambda _id: None
            )
        elif change == "permission":
            user.groups = [Group(name="None", policy={})]
        elif change == "user":
            user.is_active = False
        elif change in {"incarnation", "source_revision", "audit_generation"}:
            service.documents["lovelace"][change] = "changed"
        elif change == "availability":
            service.unavailable["lovelace"] = "analysis_unavailable"
        elif change == "refusal":
            raise HomeAssistantError("read refused")

    app.change = interrupt
    if change in {
        "partial",
        "invalid_runtime",
        "invalid_active",
        "invalid_count",
        "invalid_page",
        "same_hash_stream_change",
    }:
        deliver = app.deliver

        async def partial(*args: Any, **kwargs: Any) -> Any:
            outcome = await deliver(*args, **kwargs)
            if change == "partial" and args[3]["op"] == "dashboard.entities":
                outcome.result["items"] = []
            elif change == "invalid_page" and args[3]["op"] == "dashboard.entities":
                outcome.result["stream_mode"] = []
            elif (
                change == "invalid_runtime"
                and args[3]["op"] == "dashboard.entity_filter"
            ):
                outcome.result["runtime"] = ["malformed"]
            elif (
                change == "invalid_active"
                and args[3]["op"] == "dashboard.entity_filter"
            ):
                outcome.result["runtime"]["active"] = "false"
            elif (
                change == "invalid_count" and args[3]["op"] == "dashboard.entity_filter"
            ):
                outcome.result["runtime"]["entityCount"] = True
            elif (
                change == "same_hash_stream_change"
                and args[3]["op"] == "dashboard.entity_filter"
                and sum(call["op"] == "dashboard.entity_filter" for call in app.calls)
                > 1
            ):
                # Only the stream identity changes; configured/telemetry stay equal.
                outcome.result["learning"]["stream_mode"] = "unfiltered"
            return outcome

        monkeypatch.setattr(transport_sessions, "async_deliver", partial)
    result = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert result["status"] == "unavailable"
    assert result["comparison"] is None


async def test_collection_timeout_is_bounded_and_caller_cancellation_propagates(
    hass: HomeAssistant,
    panel: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _app, entry, *_ = panel

    async def never_answers(*_args: Any, **_kwargs: Any) -> Any:
        await asyncio.Future()

    monkeypatch.setattr(transport_sessions, "async_deliver", never_answers)
    monkeypatch.setattr(shadow, "COLLECTION_TIMEOUT", 0.01)
    result = await shadow.async_collect_shadow(hass, entry.entry_id)
    assert {key: result[key] for key in ("status", "reason", "comparison")} == {
        "status": "unavailable",
        "reason": "collection_timeout",
        "comparison": None,
    }
    assert result["collection"]["stage"] == "filter_before"
    assert result["collection"]["remaining_ms"] == 0
    task = asyncio.create_task(shadow.async_collect_shadow(hass, entry.entry_id))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
