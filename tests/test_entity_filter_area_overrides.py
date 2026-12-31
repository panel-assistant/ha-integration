"""A fixed Area card can display sensors assigned to a different area."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_documents import _save, _settle
from tests.test_entity_filter_handover import _ORPHAN, HandoverPeer, _document_and_store

entry = first.entry
forced_socket_cleanup = first.forced_socket_cleanup
hass_storage = first.hass_storage
peer = first.peer
runtime_owner = first.runtime_owner
transport_entry = first.transport_entry
first_set_peer = first.first_set_peer

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


@pytest.fixture
async def study_id(hass: HomeAssistant, case: str) -> str:
    """Set up the rooms before the panel connects and starts receiving events."""
    areas = ar.async_get(hass)
    study = areas.async_create("Study")
    utility = areas.async_create("Utility")
    entities = er.async_get(hass)
    for name, device_class in (
        ("local", "temperature"),
        ("remote", "temperature"),
        ("humidity", "humidity"),
        ("unrelated", "temperature"),
    ):
        sensor = entities.async_get_or_create(
            "sensor", "test", name, suggested_object_id=name
        )
        assert sensor.entity_id == f"sensor.{name}"
        entities.async_update_entity(
            sensor.entity_id, area_id=study.id if name == "local" else utility.id
        )
        hass.states.async_set(sensor.entity_id, "20", {"device_class": device_class})
    areas.async_update(
        study.id,
        temperature_entity_id="sensor.remote",
        humidity_entity_id="sensor.humidity",
    )
    if case == "removed":
        hass.states.async_remove("sensor.remote")
        entities.async_remove("sensor.remote")
    await _settle(hass)
    return study.id


@pytest.mark.parametrize("case", ["card", "denied", "removed", "selector"])
async def test_first_offer_for_area_with_external_sensors(
    study_id: str, first_set_peer: HandoverPeer, hass_read_only_user: Any, case: str
) -> None:
    peer = first_set_peer
    hass = peer.hass
    card: dict[str, Any] = {"type": "area", "area": study_id}
    expected = {"sensor.local"}
    if case == "selector":
        card = {
            "type": "custom:auto-entities",
            "card": {"type": "entities"},
            "filter": {"include": [{"area": study_id}]},
        }
    else:
        expected.add("sensor.humidity")
        if case != "removed":
            expected.add("sensor.remote")
    await _save(hass, {"views": [{"path": "room", "cards": [card]}]})
    await _settle(hass)
    policy = {
        _ORPHAN: True,
        "sensor.local": True,
        "sensor.humidity": True,
        "sensor.remote": case != "denied",
        "sensor.unrelated": True,
    }
    hass_read_only_user.mock_policy({"entities": {"entity_ids": policy}})
    await first._first_native_status(peer, "held")

    offers = await first._select_and_settle(peer)
    wanted = sorted(entity for entity in expected | {_ORPHAN} if policy[entity])
    assert [offer["entity_ids"] for offer in offers] == [wanted]
    assert offers[0]["hash"] == filter_hash(wanted)
    document, stored = await _document_and_store(peer)
    assert document == stored
    assert stored["static"] == sorted(expected)
