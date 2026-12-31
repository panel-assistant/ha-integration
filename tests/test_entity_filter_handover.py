"""Dormant handover through authenticated Core management and real Stores.

The remote native peer is simulated. The existing diagnostic report handler is
registered and granted only in this fixture to supply actual session status.
"""

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from copy import deepcopy
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_handover as handover
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID
from custom_components.panel_assistant.entity_filter_delivery_plan import (
    async_plan_panel_filter,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.entity_filter_transport import ws_filter_report
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_entity_filter_transport import _report
from tests.test_management import HEALTH_LINE, MANAGED, STATUS_BODY
from tests.test_transport import WsClientFactory, _open, _send
from tests.test_transport import entry as entry

_ORPHAN = "sensor.manual_orphan"
_PATH = "/lovelace"
_HOME = "/lovelace"
_ORIGIN = "http://homeassistant.local:8123"
_RAW_TYPES = {
    "dashboard_entity_instance": "string",
    "dashboard_entity_instance_origin": "string",
    "dashboard_entity_instance_uuid": "string",
    "dashboard_entity_dashboard_path": "string",
    "dashboard_entity_filter_ids": "string",
    "dashboard_entity_filter_enabled": "boolean",
    "dashboard_entity_filter_instance": "string",
    "dashboard_entity_learning_applied": "boolean",
    "dashboard_entity_applied_instance": "string",
    "dashboard_entity_overrides": "string",
    "dashboard_entity_override_instance": "string",
    "dashboard_entity_initial_activation_pending": "boolean",
}


def _canonical(value: Any) -> str:
    """Match sorted native JSONObject output, including escaped slashes."""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).replace("/", "\\/")


def _digest(value: Any) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _seal_evidence(evidence: dict[str, Any]) -> None:
    """Recompute a genuine changed peer cohort, independently of the decoder."""
    legacy = {
        key: value
        for key, value in evidence.items()
        if key not in {"cohort", "custody", "custody_cohort"}
    }
    evidence["cohort"] = {
        "algorithm": "native-dashboard-evidence-v1",
        "sha256": _digest("native-dashboard-evidence-v1\n" + _canonical(legacy)),
    }
    evidence["custody_cohort"] = {
        "algorithm": "native-dashboard-custody-v1",
        "sha256": _digest(
            "native-dashboard-custody-v1\n"
            + _canonical({"cohort": evidence["cohort"], "custody": evidence["custody"]})
        ),
    }


def _unicode_config() -> dict[str, Any]:
    return {**_config("light.first"), "title": "Café / 北 🌈 \u0085 \u2028 \u2029"}


def _evidence(ha_uuid: str) -> dict[str, Any]:
    source = _canonical(_unicode_config())
    instance = _digest("ha-instance:" + ha_uuid.lower())[:16]
    target = f"{len(instance)}:{instance}/lovelace"
    values = {
        "dashboard_entity_instance": instance,
        "dashboard_entity_instance_origin": _ORIGIN,
        "dashboard_entity_instance_uuid": ha_uuid,
        "dashboard_entity_dashboard_path": _PATH,
        "dashboard_entity_filter_ids": "light.first\nlight.second",
        "dashboard_entity_filter_enabled": "1",
        "dashboard_entity_filter_instance": target,
        "dashboard_entity_learning_applied": "1",
        "dashboard_entity_applied_instance": target,
        "dashboard_entity_overrides": "+sensor.manual_orphan",
        "dashboard_entity_override_instance": target,
        "dashboard_entity_initial_activation_pending": "0",
    }
    result: dict[str, Any] = {
        "available": True,
        "instance": instance,
        "path": _PATH,
        "source_json": source,
        "source_utf8_sha256": _digest(source),
        "native_config_hash": {
            "algorithm": (
                "DashboardConfigurationLint.revision/"
                "EntityLearningProtocol.canonical+SHA-256-first-8-bytes"
            ),
            "value": _digest(source)[:16],
        },
        "analyzer_policy_version": 1,
        "sync_generation": 5,
        "last_sync_at": 1700000000,
        "static_ids": ["light.first"],
        "custody": {
            "intent_scope": "ha_instance",
            "raw_settings": {
                key: {
                    "value_type": _RAW_TYPES[key],
                    "value_text": value,
                    "updated_at": 1700000000,
                }
                for key, value in values.items()
            },
            "encoded_owner_match": {
                "override_instance": True,
                "filter_target": True,
                "applied_target": True,
            },
            "manual": [
                {
                    "path": _PATH,
                    "entity_id": _ORPHAN,
                    "pinned": True,
                    "excluded": False,
                }
            ],
            "ignored": [
                {
                    "path": _PATH,
                    "fingerprint": "0123456789abcdef",
                    "ignored_at": 1700000000,
                }
            ],
        },
    }
    _seal_evidence(result)
    return result


class HandoverPeer:
    """The native end answers the actual authenticated management envelope."""

    def __init__(self, native: ShadowPeer, ha_uuid: str) -> None:
        self.native = native
        self.hass = native.service.hass
        self.entry = native.entry
        self.service = native.service
        self.panel = native.panel
        self.requests: list[dict[str, Any]] = []
        self.evidence = _evidence(ha_uuid)
        self.home = _HOME
        self.subscribed = ["light.first", "light.second"]
        self.page_size = 1
        self.status = deepcopy(native.status)
        self.status["learning"].update(
            mode="automatic",
            requested_enabled=True,
            sync_running=False,
            last_sync_at=1700000000,
            stream_entity_count=len(self.subscribed),
        )
        self.applied = {
            "hash": filter_hash(self.subscribed),
            "count": len(self.subscribed),
            "authority": "panel",
            "stream": "filtered",
            "pending": None,
        }

    def start(self) -> asyncio.Task[Any]:
        task = asyncio.create_task(
            handover.async_prepare_panel_handover(self.hass, self.entry.entry_id)
        )
        self.native.calls.append(task)
        return task

    async def report_applied(self, **changes: Any) -> None:
        self.applied.update(changes)
        response = await _send(
            self.panel.client,
            _report(self.panel.token, applied=deepcopy(self.applied)),
        )
        assert response["success"], response
        assert response["result"]["accepted"] == 0

    async def next(self) -> dict[str, Any]:
        while True:
            event = await self.panel.manage()
            if event["op"] == "snapshot":
                reply = await self.panel.answer(
                    event,
                    "applied",
                    result={"health": HEALTH_LINE, "status": STATUS_BODY},
                )
                assert reply["success"], reply
                continue
            assert event["op"] in {
                "config.values",
                "dashboard.entity_filter",
                "dashboard.entities",
                "dashboard.entities.evidence",
            }
            assert event["session"] == self.panel.token
            assert isinstance(event["command_id"], str)
            assert event["deadline_ms"] > 0
            self.requests.append(event)
            return event

    def result(self, event: dict[str, Any]) -> dict[str, Any]:
        match event["op"]:
            case "config.values":
                assert event.get("args", {}) == {}
                return {"settings": {"home_dashboard": self.home}}
            case "dashboard.entity_filter":
                assert event.get("args", {}) == {}
                return deepcopy(self.status)
            case "dashboard.entities.evidence":
                if event["args"] == {"first_set": True}:
                    # This fixture already owns an applied baseline. A missing
                    # or contradictory observation cannot make it a first set.
                    return {"available": False, "reason": "first_set_unavailable"}
                assert event["args"] == {"custody": True}
                return deepcopy(self.evidence)
            case "dashboard.entities":
                args = event["args"]
                assert args == {
                    "filter": "subscribed",
                    "offset": args["offset"],
                    "limit": 500,
                    "sort": "entity_id",
                    "dir": "asc",
                }
                offset = args["offset"]
                ids = self.subscribed[offset : offset + self.page_size]
                return {
                    "items": [{"entity_id": entity_id} for entity_id in ids],
                    "total": len(self.subscribed),
                    "offset": offset,
                    "stream_mode": self.applied["stream"],
                }
        raise AssertionError(event)

    async def answer(self, event: dict[str, Any], result: dict[str, Any]) -> None:
        reply = await self.panel.answer(event, "applied", result=result)
        assert reply["success"], reply

    async def finish(
        self,
        task: asyncio.Task[Any],
        change: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]]
        | None = None,
    ) -> Any:
        async with asyncio.timeout(8):
            while True:
                waiting = asyncio.create_task(self.next())
                try:
                    ready, _ = await asyncio.wait(
                        (task, waiting), return_when=asyncio.FIRST_COMPLETED
                    )
                    if task in ready:
                        return task.result()
                    event = waiting.result()
                    result = self.result(event)
                    if change is not None:
                        await change(event, result)
                    await self.answer(event, result)
                finally:
                    if not waiting.done():
                        waiting.cancel()
                    await asyncio.gather(waiting, return_exceptions=True)


@pytest.fixture
async def handover_peer(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
) -> AsyncGenerator[HandoverPeer]:
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": dict.fromkeys(
                    ["light.first", "light.second", _ORPHAN], True
                )
            }
        }
    )
    await _save(hass, _unicode_config())
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, _HOME, hass_read_only_user.id
    )
    await _settle(hass)
    websocket_api.async_register_command(hass, ws_filter_report)
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    assert "entity_filter" not in session.capabilities
    session.capabilities |= {"entity_filter"}  # Fixture-only dormant adapter grant.
    result = HandoverPeer(peer, await instance_id.async_get(hass))
    await result.report_applied()
    yield result


def _unavailable(result: Any) -> None:
    assert result.status == "unavailable"
    assert result.reason
    assert result.plan is None


async def _document_and_store(peer: HandoverPeer) -> tuple[Any, Any]:
    return (
        await peer.service.async_get_document("lovelace"),
        await Store(peer.hass, 1, documents.storage_key("lovelace")).async_load(),
    )


async def test_current_filtered_panel_seeds_orphan_intent_then_plans_confirmed_union(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    assert peer.hass.states.get(_ORPHAN) is None
    before, _ = await _document_and_store(peer)
    result = await peer.finish(peer.start())
    assert result.status == "prepared" and result.reason is None
    assert result.entry_id == peer.entry.entry_id
    assert result.plan is not None and result.plan.status == "diagnostic"
    assert result.plan.entity_ids == ("light.first", "light.second", _ORPHAN)
    assert result.plan.filter_hash == filter_hash(result.plan.entity_ids)
    with pytest.raises(FrozenInstanceError):
        result.reason = "changed"
    after, stored = await _document_and_store(peer)
    assert stored == after
    assert after["pins"] == [_ORPHAN]
    assert set(after["observed"]) == {"light.first", "light.second"}
    assert after["manual_entries"] == before["manual_entries"]
    for key in ("static", "source_hash", "source_revision", "report_day", "audits"):
        assert after[key] == before[key]
    assert after["edit_revision"] == before["edit_revision"] + 1
    assert peer.requests
    assert all(event["op"] != "entity_filter.apply" for event in peer.requests)


async def test_same_native_session_and_inventory_retry_preserves_confirmed_document(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    first = await peer.finish(peer.start())
    assert first.status == "prepared"
    before = await _document_and_store(peer)
    again = await peer.finish(peer.start())
    assert again.status == "prepared"
    assert again.plan == first.plan
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize("mode", ["off", "manual", "unfiltered", "held"])
async def test_ineligible_target_never_seeds_or_returns_a_plan(
    handover_peer: HandoverPeer, mode: str
) -> None:
    peer = handover_peer
    if mode == "off":
        peer.status["enabled"] = False
    elif mode == "manual":
        peer.status["learning"]["mode"] = "manual"
        peer.status["learning"]["requested_enabled"] = False
        await peer.report_applied(authority="manual")
    else:
        peer.status["learning"]["stream_mode"] = mode
        await peer.report_applied(
            stream=mode,
            hash="" if mode == "unfiltered" else peer.applied["hash"],
            count=0 if mode == "unfiltered" else peer.applied["count"],
        )
    before = await _document_and_store(peer)
    _unavailable(await peer.finish(peer.start()))
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize(
    "fault",
    [
        "partial_page",
        "changed_total",
        "filter_hash",
        "source_digest",
        "custody_digest",
        "cohort_digest",
        "stream_count",
        "custody_missing",
        "owner_mismatch",
        "unknown_manual_id",
    ],
)
async def test_incomplete_or_inconsistent_native_receipt_preserves_all_document_data(
    handover_peer: HandoverPeer, fault: str
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)

    async def corrupt(event: dict[str, Any], result: dict[str, Any]) -> None:
        if event["op"] == "dashboard.entities":
            if fault == "partial_page":
                result["items"] = []
            elif fault == "changed_total" and result["offset"]:
                result["total"] += 1
        elif event["op"] == "dashboard.entity_filter":
            if fault == "filter_hash":
                result["runtime"]["filterHash"] = "f" * 16
            elif fault == "stream_count":
                result["learning"]["stream_entity_count"] += 1
        elif event["op"] == "dashboard.entities.evidence":
            if fault == "source_digest":
                result["source_utf8_sha256"] = "f" * 64
                _seal_evidence(result)
            elif fault == "custody_digest":
                result["custody_cohort"]["sha256"] = "f" * 64
            elif fault == "cohort_digest":
                result["cohort"]["sha256"] = "f" * 64
            elif fault == "custody_missing":
                result.pop("custody")
            elif fault == "owner_mismatch":
                result["custody"]["encoded_owner_match"]["override_instance"] = False
                _seal_evidence(result)
            elif fault == "unknown_manual_id":
                result["custody"]["manual"][0]["entity_id"] = "INVALID"
                _seal_evidence(result)

    _unavailable(await peer.finish(peer.start(), corrupt))
    assert await _document_and_store(peer) == before


async def test_denied_orphan_manual_intent_refuses_whole_seed_without_silent_loss(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"light.first": True, "light.second": True}}}
    )
    before = await _document_and_store(peer)
    result = await peer.finish(peer.start())
    _unavailable(result)
    assert result.reason == "unauthorized"
    assert await _document_and_store(peer) == before


async def test_absent_authenticated_native_status_cannot_invent_panel_authority(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    session.filter_status = None
    before = await _document_and_store(peer)
    _unavailable(await peer.finish(peer.start()))
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize("change", ["binding", "scope", "source", "published_fence"])
async def test_changes_while_actual_native_read_is_inflight_never_seed_old_capture(
    handover_peer: HandoverPeer,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    peer = handover_peer
    original = await _document_and_store(peer)
    changed = False

    async def invalidate(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal changed
        if changed or event["op"] != "dashboard.entities.evidence":
            return
        changed = True
        if change == "binding":
            peer.hass.config_entries.async_update_entry(
                peer.entry,
                data={**peer.entry.data, CONF_TRANSPORT_USER_ID: "another-user"},
            )
        elif change == "scope":
            await peer.service.async_remove_panel(peer.entry.entry_id)
        elif change == "source":
            monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
            await _save(peer.hass, _config("light.second"))
        else:
            peer.service.schedule("resources")

    _unavailable(await peer.finish(peer.start(), invalidate))
    assert changed
    current, stored = await _document_and_store(peer)
    for before, after in zip(original, (current, stored), strict=True):
        for key in ("observed", "pins", "seeded", "manual_entries", "edit_revision"):
            assert after[key] == before[key]


async def test_cancellation_of_actual_native_request_propagates_without_seed(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    task = peer.start()
    event = await peer.next()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _document_and_store(peer) == before
    await peer.answer(event, peer.result(event))
    assert await _document_and_store(peer) == before


async def test_refused_management_read_cannot_become_an_empty_seed(
    handover_peer: HandoverPeer,
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    task = peer.start()
    event = await peer.next()
    reply = await peer.panel.answer(event, "refused", code="not_commandable")
    assert reply["success"], reply
    _unavailable(await task)
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize(
    "fault", ["missing_authority", "invalid_authority", "boolean_count", "extra_status"]
)
async def test_malformed_authenticated_applied_snapshot_cannot_seed(
    handover_peer: HandoverPeer, fault: str
) -> None:
    peer = handover_peer
    session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    assert session is not None
    # Simulate corrupted retained runtime state. Admission must remain strict even
    # though the real WS report validator already rejects these malformed inputs.
    if fault == "missing_authority":
        session.filter_status["applied"].pop("authority")
    elif fault == "invalid_authority":
        session.filter_status["applied"]["authority"] = "invented"
    elif fault == "boolean_count":
        session.filter_status["applied"]["count"] = True
    else:
        session.filter_status["extra"] = "not native status"
    before = await _document_and_store(peer)
    _unavailable(await peer.finish(peer.start()))
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize(
    "raw_ids",
    [
        "light.first\nlight.second\nsensor.baseline_orphan",
        " sensor.baseline_orphan \r\n\nlight.second\n light.first\nlight.second\n",
    ],
)
async def test_native_baseline_normalization_conserves_catalogue_orphan(
    handover_peer: HandoverPeer, hass_read_only_user: Any, raw_ids: str
) -> None:
    peer = handover_peer
    ids = ("light.first", "light.second", "sensor.baseline_orphan")
    hass_read_only_user.mock_policy({"entities": True})
    digest = filter_hash(ids)
    peer.status.update(filter_hash=digest, entity_count=len(ids))
    peer.status["runtime"].update(filterHash=digest, entityCount=len(ids))
    peer.status["learning"].update(
        stream_filter_hash=digest, stream_entity_count=len(ids)
    )
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_filter_ids"][
        "value_text"
    ] = raw_ids
    _seal_evidence(peer.evidence)
    await peer.report_applied(hash=digest, count=len(ids))
    assert "sensor.baseline_orphan" not in peer.subscribed
    result = await peer.finish(peer.start())
    assert result.status == "prepared", result
    current, stored = await _document_and_store(peer)
    assert stored == current
    assert set(current["observed"]) == set(ids)
    assert set(result.plan.entity_ids) == {*ids, _ORPHAN}
    assert result.plan == await async_plan_panel_filter(
        peer.hass, peer.entry.entry_id, require_published_readiness=True
    )


async def test_offline_peer_allows_baseline_and_pins_with_inactive_exclusions(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    from tests.test_entity_filter_seed import _other_peer

    peer = handover_peer
    hass_read_only_user.mock_policy({"entities": True})
    second = await _other_peer(
        peer.hass,
        peer.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    await second.panel.client.close()
    await peer.hass.async_block_till_done()
    assert async_get_sessions(peer.hass).get(second.entry.entry_id) is None
    # Manual rows are instance-wide and preserve both flags, even on another path.
    peer.evidence["custody"]["manual"].extend(
        [
            {
                "path": "/lovelace/other",
                "entity_id": "sensor.both",
                "pinned": True,
                "excluded": True,
            },
            {
                "path": "/lovelace/other",
                "entity_id": "sensor.exclude",
                "pinned": False,
                "excluded": True,
            },
        ]
    )
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
        "value_text"
    ] = "+sensor.manual_orphan\n-sensor.exclude"
    _seal_evidence(peer.evidence)
    before, _ = await _document_and_store(peer)
    result = await peer.finish(peer.start())
    assert result.status == "prepared", result
    current, stored = await _document_and_store(peer)
    assert current == stored
    assert set(current["observed"]) == set(peer.subscribed)
    assert current["pins"] == ["sensor.both", _ORPHAN]
    assert current["exclusions"] == []
    assert set(current["inactive_exclusions"]) == {"sensor.both", "sensor.exclude"}
    assert current["manual_entries"] == before["manual_entries"] == {}
    assert current["finding_acknowledgements"] == before["finding_acknowledgements"]
    assert current["imported_finding_acknowledgements"] == {}
    (record,) = current["seeded"]
    assert record["history"] == "unknown"
    assert record["acknowledgements"] == []
    assert record["manual"] == [
        {"entity_id": "sensor.both", "pinned": True, "excluded": True},
        {"entity_id": "sensor.exclude", "pinned": False, "excluded": True},
        {"entity_id": _ORPHAN, "pinned": True, "excluded": False},
    ]
    assert "actor_id" not in record
    assert set(result.plan.entity_ids) == {
        "light.first",
        "light.second",
        "sensor.both",
        _ORPHAN,
    }


async def test_actual_replacement_session_during_native_read_refuses_old_capture(
    handover_peer: HandoverPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    original = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    task = peer.start()
    event = await peer.next()
    replacement = await hass_ws_client(peer.hass, hass_read_only_access_token)
    try:
        token = await _open(replacement, capabilities=MANAGED)
        current = async_get_sessions(peer.hass).get(peer.entry.entry_id)
        assert current is not original and current.token == token
        async with asyncio.timeout(5):
            _unavailable(await task)
        assert await _document_and_store(peer) == before
        # Drain the real superseded-session event before the late reply result.
        closed = await peer.panel.client.receive_json()
        assert closed["event"] == {"kind": "session_closed", "reason": "superseded"}
        # A genuine late result from the superseded connection cannot seed.
        reply = await peer.panel.answer(event, "applied", result=peer.result(event))
        assert not reply["success"] and reply["error"]["code"] == "session_unknown"
        assert await _document_and_store(peer) == before
    finally:
        await replacement.close()


@pytest.mark.parametrize(
    "change", ["native_home", "native_manual", "native_status", "permission", "owner"]
)
async def test_final_authorization_rechecks_native_custody_and_permissions(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    seed = peer.service.seeds.async_seed_panel
    changed = False

    async def delayed_seed(*args: Any, **kwargs: Any) -> Any:
        authorize = kwargs["authorize"]

        async def at_final_authorization() -> bool:
            nonlocal changed
            changed = True
            if change == "native_home":
                peer.home = "/another-dashboard"
            elif change == "native_manual":
                peer.evidence["custody"]["manual"][0]["excluded"] = True
                _seal_evidence(peer.evidence)
            elif change == "native_status":
                peer.status["learning"]["mode"] = "manual"
            elif change == "permission":
                hass_read_only_user.mock_policy(
                    {"entities": {"entity_ids": {"light.first": True}}}
                )
            else:
                peer.hass.config_entries.async_update_entry(
                    peer.entry,
                    data={**peer.entry.data, CONF_TRANSPORT_USER_ID: "successor"},
                )
            return await authorize()

        return await seed(*args, **{**kwargs, "authorize": at_final_authorization})

    # Delay the real owner's authorization callback without replacing the owner
    # transaction: all session admission, permissions and Store writes remain real.
    monkeypatch.setattr(peer.service.seeds, "async_seed_panel", delayed_seed)
    _unavailable(await peer.finish(peer.start()))
    assert changed
    assert await _document_and_store(peer) == before


async def test_successor_after_confirmed_seed_cannot_receive_prepared_plan(
    handover_peer: HandoverPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = handover_peer
    seed = peer.service.seeds.async_seed_panel
    replacement = await hass_ws_client(peer.hass, hass_read_only_access_token)
    confirmed = False

    async def replace_after_save(*args: Any, **kwargs: Any) -> Any:
        nonlocal confirmed
        result = await seed(*args, **kwargs)
        current, stored = await _document_and_store(peer)
        assert current == stored and current["seeded"]
        confirmed = True
        await _open(replacement, capabilities=MANAGED)
        return result

    monkeypatch.setattr(peer.service.seeds, "async_seed_panel", replace_after_save)
    try:
        _unavailable(await peer.finish(peer.start()))
        assert confirmed
        current, stored = await _document_and_store(peer)
        assert current == stored and current["pins"] == [_ORPHAN]
    finally:
        await replacement.close()


async def test_native_import_preserves_existing_central_manual_decisions(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer

    async def authorized() -> bool:
        return True

    peer.hass.states.async_set(_ORPHAN, "off")
    for entity_id, mode in (
        ("light.second", "pinned"),
        (_ORPHAN, "pinned"),
        (_ORPHAN, "automatic"),
    ):
        current = await peer.service.async_get_document("lovelace")
        await peer.service.manual.async_set_manual_mode(
            "lovelace",
            entity_id,
            mode,
            incarnation=current["incarnation"],
            edit_revision=current["edit_revision"],
            actor_id=hass_read_only_user.id,
            authorize=authorized,
        )
    before, _ = await _document_and_store(peer)
    result = await peer.finish(peer.start())
    assert result.status == "prepared", result
    after, stored = await _document_and_store(peer)
    assert after == stored
    assert after["manual_entries"] == before["manual_entries"]
    assert after["pins"] == before["pins"] == ["light.second"]
    assert _ORPHAN not in result.plan.entity_ids
    assert result.plan.entity_ids == ("light.first", "light.second")


async def test_native_backup_override_lines_use_trim_and_last_winning_mode(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    hass_read_only_user.mock_policy({"entities": True})
    peer.evidence["custody"]["raw_settings"]["dashboard_entity_overrides"][
        "value_text"
    ] = (
        "+ sensor.manual_orphan \r\n+ sensor.from_map\n"
        "-sensor.from_map\n+ sensor.from_map \n"
        " +sensor.ignored\n"
    )
    _seal_evidence(peer.evidence)
    result = await peer.finish(peer.start())
    assert result.status == "prepared", result
    current, stored = await _document_and_store(peer)
    assert current == stored
    assert current["pins"] == ["sensor.from_map", _ORPHAN]
    assert current["exclusions"] == []
    assert current["inactive_exclusions"] == {}
    assert current["manual_entries"] == {}
    assert set(result.plan.entity_ids) == {
        "light.first",
        "light.second",
        "sensor.from_map",
        _ORPHAN,
    }


async def test_auth_store_removal_during_final_native_read_refuses_stale_user_object(
    handover_peer: HandoverPeer, hass_read_only_user: Any
) -> None:
    peer = handover_peer
    before = await _document_and_store(peer)
    original_session = async_get_sessions(peer.hass).get(peer.entry.entry_id)
    evidence_reads = 0
    removed = False

    async def remove_user(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal evidence_reads, removed
        if event["op"] != "dashboard.entities.evidence":
            return
        evidence_reads += 1
        if evidence_reads != 3:
            return
        # Exercise actual Core storage removal independently of AuthManager's
        # token/session close callbacks. The previously captured User remains
        # active; only a fresh auth lookup can establish it no longer exists.
        await peer.hass.auth._store.async_remove_user(hass_read_only_user)
        assert hass_read_only_user.is_active
        assert await peer.hass.auth.async_get_user(hass_read_only_user.id) is None
        assert (
            async_get_sessions(peer.hass).get(peer.entry.entry_id) is original_session
        )
        removed = True

    _unavailable(await peer.finish(peer.start(), remove_user))
    assert removed
    assert await _document_and_store(peer) == before


@pytest.mark.parametrize("revoked_id", [None, "light.second", "sensor.central_only"])
async def test_final_owner_lock_rechecks_every_planned_entity_without_undoing_seed(
    handover_peer: HandoverPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
    revoked_id: str | None,
) -> None:
    peer = handover_peer
    central_id = "sensor.central_only"
    all_ids = {"light.first", "light.second", _ORPHAN, central_id}
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(all_ids, True)}}
    )
    peer.hass.states.async_set(central_id, "on")
    await _settle(peer.hass)

    async def authorized() -> bool:
        return True

    current = await peer.service.async_get_document("lovelace")
    await peer.service.manual.async_set_manual_mode(
        "lovelace",
        central_id,
        "pinned",
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id=hass_read_only_user.id,
        authorize=authorized,
    )
    before, _ = await _document_and_store(peer)
    real_plan = handover.async_plan_panel_filter
    plan_ready = asyncio.Event()
    confirmed: tuple[Any, Any] | None = None
    owner_held = False

    async def plan_then_hold_owner(*args: Any, **kwargs: Any) -> Any:
        nonlocal confirmed, owner_held
        plan = await real_plan(*args, **kwargs)
        assert plan.status == "diagnostic"
        assert set(plan.entity_ids) == all_ids
        confirmed = await _document_and_store(peer)
        assert confirmed[0] == confirmed[1]
        assert confirmed[0]["seeded"]
        assert confirmed[0]["manual_entries"] == before["manual_entries"]
        assert set(confirmed[0]["observed"]) == set(peer.subscribed)
        assert set(confirmed[0]["pins"]) == {_ORPHAN, central_id}
        # Keep the actual owner lock busy after real planning. Returning from
        # this wrapper lets the public caller wait on its final admission lock.
        await peer.service.lock.acquire()
        owner_held = True
        plan_ready.set()
        return plan

    monkeypatch.setattr(handover, "async_plan_panel_filter", plan_then_hold_owner)
    preparation = peer.start()
    completion = asyncio.create_task(peer.finish(preparation))
    try:
        async with asyncio.timeout(8):
            await plan_ready.wait()
            assert peer.service.lock.locked()
            assert not preparation.done()
            if revoked_id is not None:
                hass_read_only_user.mock_policy(
                    {
                        "entities": {
                            "entity_ids": dict.fromkeys(all_ids - {revoked_id}, True)
                        }
                    }
                )
                assert not hass_read_only_user.permissions.check_entity(
                    revoked_id, "read"
                )
            peer.service.lock.release()
            owner_held = False
            result = await completion
        # Both refusal and success conserve the already confirmed native seed
        # and the pre-existing central pin, including the real on-disk Store.
        assert await _document_and_store(peer) == confirmed
        if revoked_id is None:
            assert result.status == "prepared" and result.reason is None
            assert result.plan is not None
            assert set(result.plan.entity_ids) == all_ids
        else:
            _unavailable(result)
            assert result.reason == "identity_or_permission_changed"
    finally:
        if owner_held:
            peer.service.lock.release()
        if not completion.done():
            completion.cancel()
        await asyncio.gather(completion, return_exceptions=True)
        # Closing the authenticated peer schedules its document refresh; let
        # that production debounce finish before the fixture tears Core down.
        await peer.panel.client.close()
        await _settle(peer.hass)
