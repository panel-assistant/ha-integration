"""A first union cannot inherit withdrawn intent from a linked dashboard."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant.entity_filter_documents import storage_key
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_first_set_mixed_owner as mixed
from tests import test_entity_filter_first_set_rework as rework
from tests.test_entity_filter_delivery_plan import _second_dashboard
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_handover import HandoverPeer, _unicode_config
from tests.test_entity_filter_seed import _other_peer, _replacement, _yes
from tests.test_entity_filter_transport import _report
from tests.test_transport import WsClientFactory, _send

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)

_PIN = "sensor.linked_manual"
_KEEP = "sensor.linked_unresolved"
_HOME = "sensor.linked_home_pin"
_DENIED = "sensor.linked_other_incarnation"


async def _snapshots(peer: HandoverPeer) -> dict[str, Any]:
    result = {}
    for dashboard in ("lovelace", "second-dashboard"):
        document = await peer.service.async_get_document(dashboard)
        assert (
            document == await Store(peer.hass, 1, storage_key(dashboard)).async_load()
        )
        result[dashboard] = document
    return result


async def _filtered(owner: HandoverPeer) -> dict[str, Any]:
    evidence = deepcopy(owner.evidence)
    prepared = await owner.finish(owner.start())
    assert prepared.status == "prepared" and prepared.plan is not None, prepared
    current = (await _snapshots(owner))["second-dashboard"]
    assert prepared.plan.entity_ids == tuple(current["effective"])
    assert prepared.plan.filter_hash == filter_hash(current["effective"])
    assert owner.evidence == evidence
    return current


@pytest.mark.parametrize(
    "intent",
    ["withdrawn", "live", "central", "unresolved-partial", "denied-live", "home-pin"],
)
async def test_first_union_uses_current_linked_pin_ownership(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    intent: str,
) -> None:
    target = first_set_peer
    hass = target.hass
    user = hass_read_only_user
    user.mock_policy({"entities": True})
    native = await _other_peer(
        hass, target.native, user, hass_ws_client, hass_read_only_access_token
    )
    owner = HandoverPeer(native, await instance_id.async_get(hass))
    try:
        await _second_dashboard(hass, target.native, hass_ws_client)
        await _save(hass, _config("light.first", navigation="/second-dashboard/room"))
        await _save(hass, _unicode_config(), "second-dashboard")
        for entity_id in (_PIN, _KEEP):
            hass.states.async_set(entity_id, "on")
        if intent == "home-pin":
            entry = er.async_get(hass).async_get_or_create(
                "sensor", "seed", "linked-home-origin", suggested_object_id=_HOME[7:]
            )
            assert entry.entity_id == _HOME
            hass.states.async_set(_HOME, "on")
        owner.home = owner.evidence["path"] = "/second-dashboard"
        custody = owner.evidence["custody"]
        for value in custody["raw_settings"].values():
            value["value_text"] = value["value_text"].replace("/lovelace", owner.home)
        for ignored in custody["ignored"]:
            ignored["path"] = owner.home
        await owner.service.async_set_panel_scope(
            owner.entry.entry_id, owner.home, user.id
        )
        await _settle(hass)
        assert owner.service.diagnostics()["scopes"][target.entry.entry_id] == [
            "lovelace",
            "second-dashboard",
        ]
        session = async_get_sessions(hass).get(owner.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        report = await _send(
            owner.panel.client,
            _report(
                owner.panel.token, dashboard="second-dashboard", applied=owner.applied
            ),
        )
        assert report["success"], report
        if intent == "central":
            document = (await _snapshots(owner))["second-dashboard"]
            await owner.service.async_set_manual_mode(
                "second-dashboard",
                _PIN,
                "pinned",
                incarnation=document["incarnation"],
                edit_revision=document["edit_revision"],
                actor_id="central-admin",
                authorize=_yes,
            )
        initial = [_PIN, _KEEP] if intent == "unresolved-partial" else [_PIN]
        if intent == "home-pin":
            initial.append(_HOME)
        mixed._fresh_manual(owner, sorted(initial))
        current = await _filtered(owner)
        assert current["pins"] == sorted(initial)
        if intent == "home-pin":
            er.async_get(hass).async_update_entity(_HOME, new_entity_id=_DENIED)
            hass.states.async_remove(_HOME)
            hass.states.async_set(_DENIED, "on")
            await _settle(hass)
            current = (await _snapshots(owner))["second-dashboard"]
            initial = [_PIN, _DENIED]
            assert current["pins"] == sorted(initial)
            assert current["renames"][_HOME] == _DENIED
        if intent in {"withdrawn", "central", "unresolved-partial", "home-pin"}:
            mixed._fresh_manual(
                owner, [_KEEP] if intent == "unresolved-partial" else []
            )
            current = await _filtered(owner)
        assert current["pins"] == sorted(initial)
        assert await _filtered(owner) == current
        row = deepcopy(current["seeded"][0])
        central = deepcopy(current["manual_entries"])
        raw_owner = deepcopy(owner.evidence)
        before = await _snapshots(target)
        if intent in {"denied-live", "home-pin"}:
            user.mock_policy(
                {
                    "entities": {
                        "entity_ids": {
                            "light.first": True,
                            _HOME: True,
                            _PIN: False if intent == "denied-live" else True,
                            _DENIED: False,
                        }
                    }
                }
            )
        await owner.panel.client.close()
        await hass.async_block_till_done()
        mixed._fresh_manual(target, [_HOME] if intent == "home-pin" else [])
        await first._first_native_status(target, "held")
        raw_target = deepcopy(target.evidence)
        offers = await rework._selected_offers(target)
        after = await _snapshots(target)
        assert target.evidence == raw_target and owner.evidence == raw_owner
        linked = after["second-dashboard"]
        assert linked["manual_entries"] == central
        if intent == "unresolved-partial":
            assert offers == [] and linked == before["second-dashboard"]
            assert after["lovelace"]["pins"] == before["lovelace"]["pins"] == []
            assert (
                after["lovelace"]["manual_entries"]
                == before["lovelace"]["manual_entries"]
            )
        else:
            retained = intent in {"live", "central", "denied-live"}
            assert linked["pins"] == ([_PIN] if retained else [])
            expected = ["light.first"]
            if intent in {"live", "central"}:
                expected.append(_PIN)
            elif intent == "home-pin":
                expected.append(_HOME)
                assert after["lovelace"]["pins"] == [_HOME]
                assert after["lovelace"]["seeded"][0]["imported_pins"] == [_HOME]
                assert all(
                    row["entry_id"] != target.entry.entry_id for row in linked["seeded"]
                )
            receipt = first._first_set_receipt(target)
            assert offers == [
                {
                    "hash": filter_hash(expected),
                    "entity_ids": expected,
                    "first_set_target": {
                        "instance": target.evidence["instance"],
                        "path": target.evidence["path"],
                        "custody_hash": receipt["custody_cohort"]["sha256"],
                    },
                }
            ]
            settled_row = linked["seeded"][0]
            if intent in {"live", "denied-live"}:
                assert settled_row == row
            else:
                assert settled_row == {**row, "imported_pins": []}
        await target.panel.client.close()
        await hass.async_block_till_done()
        replacement = await _replacement(hass, target.service)
        for dashboard, document in after.items():
            assert await replacement.async_get_document(dashboard) == {
                **document,
                "analysis_available": False,
            }
    finally:
        await owner.panel.client.close()
