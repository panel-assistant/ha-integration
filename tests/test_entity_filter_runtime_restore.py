"""Rejoining filtered panels against two possible restored owner snapshots."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.entity_filter_shadow import filter_hash
from tests import test_entity_filter_default_enrollment as enrollment
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_handover import _ORPHAN, _document_and_store
from tests.test_entity_filter_reconciliation import _BASELINE
from tests.test_entity_filter_runtime import _edit
from tests.test_transport import WsClientFactory

entry = enrollment.entry
forced_socket_cleanup = enrollment.forced_socket_cleanup
hass_storage = enrollment.hass_storage
ready = enrollment.ready
runtime_owner = enrollment.runtime_owner
transport_entry = enrollment.transport_entry
yaml = enrollment.yaml

pytestmark = [
    pytest.mark.parametrize("runtime_owner", [False], indirect=True),
    pytest.mark.parametrize("yaml", [None], indirect=True),
]


async def test_server_panel_recovers_a_missing_seed_from_its_filtered_stream(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    peer = await enrollment._panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, enrollment._OFFERS
    )
    peer.auto_static = False
    await enrollment._settled(peer)
    before, _ = await _document_and_store(peer)
    assert not before["seeded"]
    await peer.report_applied(authority="server")
    offers = await enrollment._drive(peer, expect_offer=peer, clock=runtime_owner[1])
    assert [offer["entity_ids"] for offer in offers[id(peer)]] == [list(_BASELINE)]

    current, stored = await _document_and_store(peer)
    assert current == stored
    assert stored["pins"] == [_ORPHAN]
    assert "sensor.exclude" in stored["inactive_exclusions"]
    assert "sensor.exclude" not in stored["exclusions"]
    (seed,) = stored["seeded"]
    assert seed["add_policy"] == {
        "auto_static": False,
        "auto_runtime": True,
        "baseline": ["light.first", "light.second"],
    }


async def test_rejoining_panel_gets_the_restored_cards_and_owner_choices(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
) -> None:
    peer = await enrollment._served(
        hass,
        entry,
        hass_ws_client,
        hass_read_only_access_token,
        runtime_owner,
        auto_runtime=False,
    )
    await peer.panel.client.close()
    await hass.async_block_till_done()
    # Build the restored snapshot through the normal dashboard and owner writes.
    # The rejoining panel still serves light.second and lacks the new card and pin.
    await _edit(peer, "light.second", "excluded")
    await _edit(peer, "light.computed", "pinned")
    await _save(hass, _config("light.first", "light.needed"))
    await _settle(hass)
    _, restored = await _document_and_store(peer)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    again = await enrollment._panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, enrollment._OFFERS
    )
    await enrollment._settled(again)
    await again.report_applied(
        authority="server", hash=filter_hash(_BASELINE), count=len(_BASELINE)
    )
    offers = await enrollment._drive(again, expect_offer=again, clock=runtime_owner[1])
    assert [offer["entity_ids"] for offer in offers[id(again)]] == [
        ["light.computed", "light.first", "light.needed", _ORPHAN]
    ]
    current, stored = await _document_and_store(again)
    assert current == stored
    assert stored["seeded"] == restored["seeded"]
    assert stored["seeded"][0]["add_policy"]["auto_runtime"] is False
    assert stored["exclusions"] == ["light.second"]
