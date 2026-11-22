"""Mounted card evidence through native hello, Core WebSocket and Store callers.

The panel answers management requests with the existing simulated native peer.
Core resolves the dashboard and registry and publishes the first filter itself.
"""

from collections.abc import AsyncGenerator
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_transport import (
    async_setup_native_filter_transport,
)
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_handover import HandoverPeer, _document_and_store
from tests.test_entity_filter_observations import _binding, _wait_saved
from tests.test_entity_filter_seed import _edit, _replacement
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_transport import _context, _report
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory, _receive, _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_POLICY = "mounted_auto_entities_v1"
_LIBRARY = "b7327b2fcd39f1fb859b60b53c869760d1d762ab4d4e4617b748971f528bd407"
_DEVICE = "Mixed target device"
_MOUNTED = "sensor.mixed_mounted"
_SECOND = "sensor.mixed_second"
_COHORT = [_MOUNTED, _SECOND]
_NOISE = [f"sensor.mixed_registry_{index}" for index in range(6)]
_DENIED_PRESENT = "sensor.mixed_denied_present"
_DENIED_MISSING = "sensor.mixed_denied_missing"
_STATIC = ["light.first", "light.second", _DENIED_MISSING, _DENIED_PRESENT]
_PIN = "sensor.manual_orphan"


def _config() -> dict[str, Any]:
    return {
        "views": [
            {
                "path": "room",
                "cards": [
                    {
                        "type": "custom:auto-entities",
                        "card_param": "cards",
                        "card": {"type": "grid"},
                        "filter": {
                            "include": [
                                {"device": _DEVICE, "options": {"type": "entity"}}
                            ]
                        },
                    },
                    *({"type": "entity", "entity": entity_id} for entity_id in _STATIC),
                ],
            },
            {"path": "other", "cards": []},
        ]
    }


@dataclass
class MixedLoad:
    panel: HandoverPeer
    device_id: str
    config: dict[str, Any]


@pytest.fixture
async def mixed_load(
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> AsyncGenerator[MixedLoad]:
    hass = peer.service.hass
    config_entry = MockConfigEntry(domain="test")
    config_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={("test", "mixed-load")},
        name=_DEVICE,
    )
    registry = er.async_get(hass)
    for entity_id in (*_COHORT, *_NOISE, _DENIED_PRESENT, _DENIED_MISSING):
        registered = registry.async_get_or_create(
            "sensor",
            "test",
            entity_id,
            suggested_object_id=entity_id[7:],
            device_id=device.id if entity_id in (*_COHORT, *_NOISE) else None,
        )
        assert registered.entity_id == entity_id
    for entity_id in (*_COHORT, _DENIED_PRESENT):
        hass.states.async_set(entity_id, "70001")
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": dict.fromkeys(
                    [*_COHORT, *_NOISE, *_STATIC[:2], _PIN], True
                )
            }
        }
    )
    panel = HandoverPeer(peer, await instance_id.async_get(hass))
    await panel.service.async_set_panel_scope(
        panel.entry.entry_id, panel.home, hass_read_only_user.id
    )
    config = _config()
    await _save(hass, config)
    await _settle(hass)
    await _edit(panel.service, "light.second", "excluded")
    await panel.service.async_refresh()
    assert (
        hass.states.get(_MOUNTED) is not None
        and hass.states.get(_DENIED_PRESENT) is not None
    )
    assert all(
        hass.states.get(entity_id) is None
        for entity_id in [*_NOISE, _DENIED_MISSING, _PIN]
    )

    await peer.panel.client.close()
    await hass.async_block_till_done()
    selected = frozenset({panel.entry.entry_id})
    async_setup_native_filter_transport(hass, entry_ids=selected)
    async_select_filter_runtime(hass, entry_ids=selected)
    panel.panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "entity_filter"]
    )
    try:
        assert "entity_filter" in panel.panel.result["capabilities"]
        first._configure_first_set(panel, "unfiltered")
        await panel.service.async_refresh()
        assert await first._select_and_settle(panel) == []
        yield MixedLoad(panel, device.id, config)
    finally:
        await panel.panel.client.close()


async def _begin(
    panel: HandoverPeer, nonce: str = "render_1", view: str = "room"
) -> dict[str, Any]:
    response = await _send(
        panel.panel.client, _context(panel.panel.token, render_nonce=nonce, view=view)
    )
    assert response["success"], response
    loaded = await _send(panel.panel.client, {"type": "lovelace/config"})
    assert loaded["success"], loaded
    identity = source_identity(loaded["result"])
    assert identity is not None
    context = response["result"]
    assert context["source"]["version"] == identity.version
    assert context["source"]["hash"] == identity.hash
    assert context["audit_eligible"] is False
    return context


async def _observe(panel: HandoverPeer, **changes: Any) -> dict[str, Any]:
    response = await _send(
        panel.panel.client, _report(panel.panel.token, applied=panel.applied, **changes)
    )
    assert response["success"], response
    result = response["result"]
    assert result["audit"]["status"] == "incomplete", result
    return result


def _consumption(generation: int) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "policy": _POLICY,
        "slot": "/views/0/cards/0",
        "generation": generation,
        "library": _LIBRARY,
    }


def _binding_for(
    context: dict[str, Any], generation: int, **lifecycle: Any
) -> dict[str, Any]:
    return _binding(
        context, render_nonce=f"render_{generation}", quiet_ms=0, **lifecycle
    )


def _offer(panel: HandoverPeer, consumption: str) -> dict[str, Any]:
    entity_ids = sorted(["light.first", *_COHORT, _PIN])
    return {
        "hash": filter_hash(entity_ids),
        "entity_ids": entity_ids,
        "first_set_target": {
            "instance": panel.evidence["instance"],
            "path": panel.evidence["path"],
            "custody_hash": first._first_set_receipt(panel)["custody_cohort"]["sha256"],
        },
        "consumption": consumption,
    }


async def test_only_the_complete_mounted_cohort_unlocks_first_offer(
    mixed_load: MixedLoad,
) -> None:
    panel = mixed_load.panel
    before, disk = await _document_and_store(panel)
    assert before == disk and before["static"] == _STATIC
    assert before["findings"] and before["observed"] == before["audits"] == {}
    assert before["exclusions"] == ["light.second"] and before["pins"] == []
    native_custody = deepcopy(panel.evidence)
    context = await _begin(panel)

    raw = await _observe(panel, read=_COHORT, **_binding_for(context, 1))
    assert raw["accepted"] == len(_COHORT) and "consumption" not in raw
    assert await first._select_and_settle(panel) == []
    diagnostics = await _observe(
        panel, read=[*_NOISE, _DENIED_PRESENT], missing=[_DENIED_MISSING]
    )
    assert diagnostics["accepted"] == len(_NOISE)
    assert await first._select_and_settle(panel) == []
    saved = await _wait_saved(panel.hass, "lovelace", {*_COHORT, *_NOISE})
    assert set(saved["raw_observations"]["ids"]) == {*_COHORT, *_NOISE}
    assert saved["raw_observations"]["dropped"]["denied"] == 2
    for field in (
        "observed",
        "audits",
        "audit_generation",
        "report_day",
        "effective",
        "findings",
    ):
        assert saved[field] == before[field]

    assert (await _observe(panel))["accepted"] == 0
    assert await first._select_and_settle(panel) == []
    assert context.get("read_policy") == _POLICY

    partial = _consumption(1)
    refused = await _observe(
        panel, read=[_MOUNTED], consumption=partial, **_binding_for(context, 1)
    )
    assert refused["consumption"] == {"id": partial["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    still_held, _ = await _document_and_store(panel)
    assert (
        still_held["observed"] == {}
        and still_held["report_day"] == before["report_day"]
    )

    context = await _begin(panel, "render_2")
    assert context["read_policy"] == _POLICY
    witness = _consumption(2)
    qualified = await _observe(
        panel, read=_COHORT, consumption=witness, **_binding_for(context, 2)
    )
    assert qualified["consumption"] == {"id": witness["id"], "accepted": True}
    confirmed, disk = await _document_and_store(panel)
    expected = {
        entity_id: {"last_day": before["report_day"], "unfiltered": True}
        for entity_id in _COHORT
    }
    assert confirmed["observed"] == disk["observed"] == expected
    assert set(_COHORT) <= set(confirmed["effective"])
    assert await first._select_and_settle(panel) == [_offer(panel, witness["id"])]

    after, disk = await _document_and_store(panel)
    assert after == disk and after["observed"] == expected
    assert after["pins"] == [_PIN] and panel.evidence == native_custody
    assert set(after["effective"]) == {
        "light.first",
        *_COHORT,
        _PIN,
        _DENIED_MISSING,
        _DENIED_PRESENT,
    }
    for field in (
        "static",
        "exclusions",
        "audits",
        "audit_generation",
        "report_day",
        "findings",
    ):
        assert after[field] == before[field]
    assert set(after["raw_observations"]["ids"]) == set(
        saved["raw_observations"]["ids"]
    )
    assert after["raw_observations"]["dropped"] == saved["raw_observations"]["dropped"]
    assert all(
        after["raw_observations"]["ids"][entity_id]
        == saved["raw_observations"]["ids"][entity_id]
        for entity_id in _NOISE
    )

    await panel.panel.client.close()
    await panel.hass.async_block_till_done()
    replacement = await _replacement(panel.hass, panel.service)
    assert await replacement.async_get_document("lovelace") == {
        **after,
        "analysis_available": False,
    }


@pytest.mark.parametrize(
    "change",
    [
        "device_name",
        "device_override",
        "source",
        "permission",
        "loss",
        "navigation",
        "context",
    ],
)
async def test_invalidated_card_evidence_stays_held_until_fresh_render(
    mixed_load: MixedLoad,
    hass_read_only_user: Any,
    change: str,
) -> None:
    panel = mixed_load.panel
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    registry = dr.async_get(panel.hass)
    changes: dict[str, Any] = {}
    if change in {"device_name", "device_override"}:
        name_field = "name" if change == "device_name" else "name_by_user"
        registry.async_update_device(
            mixed_load.device_id, **{name_field: "Renamed device"}
        )
        await panel.service.async_refresh()
    elif change == "source":
        modified = deepcopy(mixed_load.config)
        modified["views"][0]["cards"][1]["name"] = "Edited static card"
        await _save(panel.hass, modified)
        await panel.service.async_refresh()
    elif change == "permission":
        hass_read_only_user.mock_policy({"entities": {"entity_ids": {_MOUNTED: True}}})
    elif change == "loss":
        changes["dropped"] = 1
    elif change == "navigation":
        away = await _begin(panel, "render_away", "other")
        assert "read_policy" not in away
        changes["view"] = "other"
    else:
        assert (await _begin(panel, "superseding_render"))["context"] != context[
            "context"
        ]

    assert await first._select_and_settle(panel) == []
    rejected = _consumption(1)
    result = await _observe(
        panel, read=_COHORT, consumption=rejected, **_binding_for(context, 1), **changes
    )
    assert result["consumption"] == {"id": rejected["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    before, _ = await _document_and_store(panel)
    assert before["observed"] == before["audits"] == {} and before["seeded"] == []

    if change in {"device_name", "device_override"}:
        registry.async_update_device(
            mixed_load.device_id, name=_DEVICE, name_by_user=None
        )
        await panel.service.async_refresh()
        assert await first._select_and_settle(panel) == []
    elif change == "permission":
        hass_read_only_user.mock_policy(
            {
                "entities": {
                    "entity_ids": dict.fromkeys([*_COHORT, "light.first", _PIN], True)
                }
            }
        )
    fresh = await _begin(panel, "render_2")
    assert fresh["read_policy"] == _POLICY and fresh["context"] != context["context"]
    recovered = _consumption(2)
    result = await _observe(
        panel, read=_COHORT, consumption=recovered, **_binding_for(fresh, 2)
    )
    assert result["consumption"] == {"id": recovered["id"], "accepted": True}
    assert await first._select_and_settle(panel) == [_offer(panel, recovered["id"])]


async def test_replaced_session_cannot_use_the_old_card_lease(
    mixed_load: MixedLoad,
    hass_admin_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = mixed_load.panel
    context = await _begin(panel)
    assert context["read_policy"] == _POLICY
    witness = _consumption(1)
    report = dict(read=_COHORT, consumption=witness, **_binding_for(context, 1))
    refresh_token = await panel.hass.auth.async_create_refresh_token(
        hass_admin_user, "http://client/"
    )
    foreign = await hass_ws_client(
        panel.hass, panel.hass.auth.async_create_access_token(refresh_token)
    )
    try:
        wrong_user = await _send(
            foreign, _report(panel.panel.token, applied=panel.applied, **report)
        )
        assert wrong_user["error"]["code"] == "session_unknown"
    finally:
        await foreign.close()
    assert await first._select_and_settle(panel) == []

    previous = panel.panel
    panel.panel = await _connect(
        panel.hass,
        hass_ws_client,
        hass_read_only_access_token,
        [*MANAGED, "entity_filter"],
    )
    try:
        assert (await _receive(previous.client))["event"]["kind"] == "session_closed"
        assert await first._select_and_settle(panel) == []
        wrong_session = await _send(
            previous.client, _report(previous.token, applied=panel.applied, **report)
        )
        assert wrong_session["error"]["code"] == "session_unknown"
        result = await _observe(panel, **report)
        assert result["consumption"] == {"id": witness["id"], "accepted": False}
        assert await first._select_and_settle(panel) == []
        document, _ = await _document_and_store(panel)
        assert document["observed"] == {} and document["seeded"] == []

        fresh = await _begin(panel, "render_2")
        assert (
            fresh["read_policy"] == _POLICY and fresh["context"] != context["context"]
        )
        recovered = _consumption(2)
        result = await _observe(
            panel, read=_COHORT, consumption=recovered, **_binding_for(fresh, 2)
        )
        assert result["consumption"] == {"id": recovered["id"], "accepted": True}
        assert await first._select_and_settle(panel) == [_offer(panel, recovered["id"])]
    finally:
        await previous.client.close()


@pytest.mark.parametrize("scope", ["additional_finding", "wildcard_device"])
async def test_card_outside_the_exact_scope_stays_held(
    mixed_load: MixedLoad, scope: str
) -> None:
    panel = mixed_load.panel
    modified = deepcopy(mixed_load.config)
    expected_findings = {"unbounded_selector"}
    if scope == "additional_finding":
        modified["views"][1]["cards"].append(
            {
                "type": "custom:auto-entities",
                "filter": {"template": "{{ states | list }}"},
            }
        )
        expected_findings.add("template_all_states")
    else:
        modified["views"][0]["cards"][0]["filter"]["include"][0]["device"] = (
            "Mixed target*"
        )
    await _save(panel.hass, modified)
    await panel.service.async_refresh()
    assert await first._select_and_settle(panel) == []
    context = await _begin(panel)
    assert "read_policy" not in context
    witness = _consumption(1)
    refused = await _observe(
        panel, read=_COHORT, consumption=witness, **_binding_for(context, 1)
    )
    assert refused["consumption"] == {"id": witness["id"], "accepted": False}
    assert await first._select_and_settle(panel) == []
    document, _ = await _document_and_store(panel)
    assert {row["type"] for row in document["findings"]} == expected_findings
    assert document["audits"] == document["observed"] == {} and document["seeded"] == []
