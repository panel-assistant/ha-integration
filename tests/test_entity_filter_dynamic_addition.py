"""Later dynamic membership through the normal filtered-session runtime."""

from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_delivery_plan import _second_dashboard
from tests.test_entity_filter_documents import _save, _wait_static
from tests.test_entity_filter_dynamic_first_set import (
    _CENTRAL,
    _FIRST,
    _PIN,
    _dynamic_config,
)
from tests.test_entity_filter_handover import HandoverPeer, _seal_evidence
from tests.test_entity_filter_handover_delivery import _quiet
from tests.test_entity_filter_observations import _wait_saved
from tests.test_entity_filter_publication import PublicationClock
from tests.test_entity_filter_runtime import _offer
from tests.test_entity_filter_seed import _yes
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

_DASHBOARD = "second-dashboard"
_NEW = "media_player.newly_eligible"
_DENIED = "media_player.denied_muted"
_DECOY = "media_player.registry_decoy"


def _register(registry: er.EntityRegistry, entity_id: str) -> None:
    domain, name = entity_id.split(".", 1)
    row = registry.async_get_or_create(domain, "test", name, suggested_object_id=name)
    assert row.entity_id == entity_id


@pytest.mark.parametrize(
    "existing", [False, True], ids=["new-state", "attribute-change"]
)
async def test_filtered_panel_receives_newly_eligible_dynamic_member(
    first_set_peer: HandoverPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    runtime_owner: tuple[Any, PublicationClock],
    existing: bool,
) -> None:
    panel = first_set_peer
    hass = panel.hass
    _, clock = runtime_owner
    registry = er.async_get(hass)
    _register(registry, _DECOY)
    assert hass.states.get(_DECOY) is None
    if existing:
        _register(registry, _NEW)
        hass.states.async_set(_NEW, "idle", {"is_volume_muted": False})
    hass.states.async_set(_FIRST, "idle", {"is_volume_muted": True})
    hass.states.async_set(_DENIED, "idle", {"is_volume_muted": True})
    hass.states.async_set(_CENTRAL, "off")
    readable = (_FIRST, _NEW, _CENTRAL, _PIN, _DECOY)
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(readable, True)}}
    )

    await _second_dashboard(hass, panel.native, hass_ws_client)
    panel.home = panel.evidence["path"] = f"/{_DASHBOARD}"
    custody = panel.evidence["custody"]
    for value in custody["raw_settings"].values():
        value["value_text"] = value["value_text"].replace("/lovelace", panel.home)
    for row in custody["manual"] + custody["ignored"]:
        row["path"] = panel.home
    _seal_evidence(panel.evidence)
    await panel.service.async_set_panel_scope(
        panel.entry.entry_id, panel.home, hass_read_only_user.id
    )
    await _save(hass, _dynamic_config(), _DASHBOARD)
    initial_static = sorted((_FIRST, _DENIED))
    document = await _wait_static(hass, panel.service, _DASHBOARD, initial_static)
    await panel.service.manual.async_set_manual_mode(
        _DASHBOARD,
        _CENTRAL,
        "pinned",
        incarnation=document["incarnation"],
        edit_revision=document["edit_revision"],
        actor_id="central-admin",
        authorize=_yes,
    )

    first._configure_first_set(panel, "held")
    [initial] = await first._select_and_settle(panel)
    initial_ids = sorted((_FIRST, _CENTRAL, _PIN))
    assert initial["entity_ids"] == initial_ids
    assert initial["hash"] == filter_hash(initial_ids)
    assert initial["first_set_target"]["path"] == panel.home
    report = await _send(
        panel.panel.client,
        _report(
            panel.panel.token,
            dashboard=_DASHBOARD,
            view="room",
            applied={
                "hash": initial["hash"],
                "count": len(initial["entity_ids"]),
                "authority": "server",
                "stream": "filtered",
                "pending": None,
            },
            read=[_DECOY, _DENIED, _NEW],
            complete=True,
        ),
    )
    diagnostic_ids = {_DECOY, _NEW} if existing else {_DECOY}
    assert report["success"], report
    assert report["result"]["accepted"] == len(diagnostic_ids)
    assert report["result"]["audit"]["status"] == "incomplete"
    assert "consumption" not in report["result"]

    before = await _wait_saved(hass, _DASHBOARD, diagnostic_ids)
    assert before == await panel.service.async_get_document(_DASHBOARD)
    assert before["static"] == initial_static
    assert before["effective"] == sorted([*initial_ids, _DENIED])
    assert [row["entry_id"] for row in before["seeded"]] == [panel.entry.entry_id]
    assert before["pins"] == sorted((_CENTRAL, _PIN))
    assert before["manual_entries"].keys() == {_CENTRAL}
    assert before["manual_entries"][_CENTRAL]["actor"] == "central-admin"
    assert before["state_selectors"] and before["findings"] == []
    assert before["observed"] == before["audits"] == {}
    assert set(before["raw_observations"]["ids"]) == diagnostic_ids
    await hass.async_block_till_done()
    await _quiet(panel.panel.client)

    state = hass.states.get(_NEW)
    if existing:
        assert registry.async_get(_NEW) is not None
        assert state is not None and state.attributes["is_volume_muted"] is False
    else:
        assert registry.async_get(_NEW) is None and state is None
        _register(registry, _NEW)
    hass.states.async_set(_NEW, "idle", {"is_volume_muted": True})
    expected_static = sorted([*initial_static, _NEW])
    after = await _wait_static(hass, panel.service, _DASHBOARD, expected_static)
    await hass.async_block_till_done()
    clock.advance(19)
    await _quiet(panel.panel.client)
    clock.advance(1)
    await _offer(panel, tuple(sorted([*initial_ids, _NEW])))

    saved = await Store(
        hass, 1, documents.storage_key(_DASHBOARD), read_only=True
    ).async_load()
    assert saved == await panel.service.async_get_document(_DASHBOARD) == after
    assert after["effective"] == sorted([*before["effective"], _NEW])
    assert after["revision"] > before["revision"]
    assert after["audit_generation"] > before["audit_generation"]
    for field in (
        "identity",
        "incarnation",
        "source_binding",
        "source_hash",
        "source_revision",
        "manual_entries",
        "pins",
        "seeded",
        "report_day",
        "observed",
        "audits",
        "raw_observations",
    ):
        assert after[field] == before[field], field
