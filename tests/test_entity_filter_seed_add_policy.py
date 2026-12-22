"""Preserve per-panel legacy add policy under the actual seed Store transaction."""

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_seed import (
    _disk,
    _edit,
    _other_peer,
    _panel,
    _ready,
    _replacement,
    _seed,
)
from tests.test_entity_filter_seed import entry as entry
from tests.test_entity_filter_seed import hass_storage as hass_storage
from tests.test_entity_filter_seed import peer as peer
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_transport import WsClientFactory


async def test_two_panels_keep_opposite_settings_and_exact_filtered_baselines(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    other = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        local = _panel(
            hass,
            peer,
            auto_static=True,
            auto_runtime=False,
            subscribed=("sensor.legacy_only", "light.first"),
            manual=(documents.SeedManualIntent("sensor.orphan", True, False),),
        )
        sibling = _panel(
            hass,
            other,
            auto_static=False,
            auto_runtime=True,
            subscribed=("sensor.peer_only",),
        )
        assert (await _seed(hass, peer, local))["changed"]
        assert (await _seed(hass, other, sibling))["changed"]
        assert not (await _seed(hass, other, sibling))["changed"]
        snapshot = await _disk(hass)
        policies = {r["entry_id"]: r["add_policy"] for r in snapshot["seeded"]}
        assert policies == {
            peer.entry.entry_id: {
                "auto_static": True,
                "auto_runtime": False,
                "baseline": ["light.first", "sensor.legacy_only"],
            },
            other.entry.entry_id: {
                "auto_static": False,
                "auto_runtime": True,
                "baseline": ["sensor.peer_only"],
            },
        }
        assert snapshot["pins"] == ["sensor.orphan"]
        assert "sensor.orphan" not in snapshot["manual_entries"]
        assert all(
            row == {"last_day": snapshot["report_day"]}
            for row in snapshot["observed"].values()
        )
        # A change to the two switches alone must update durable intent.
        changed = await _seed(hass, peer, replace(local, auto_static=False))
        assert changed["changed"]
        snapshot = await _disk(hass)
        policies[peer.entry.entry_id]["auto_static"] = False
        replacement = await _replacement(hass, peer.service)
        after = await replacement.async_get_document("lovelace")
        assert {r["entry_id"]: r["add_policy"] for r in after["seeded"]} == policies
    finally:
        await other.panel.client.close()


async def test_absent_pair_legacy_compatibility_and_invalid_reseed_leave_disk_intact(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    legacy = _panel(hass, peer)
    await _seed(hass, peer, legacy)
    assert "add_policy" not in (await _disk(hass))["seeded"][0]
    known = replace(legacy, auto_static=False, auto_runtime=True)
    assert (await _seed(hass, peer, known))["changed"]
    before = await _disk(hass)
    for snapshot in (
        legacy,
        replace(known, auto_static=None),
        replace(known, auto_static=1),
    ):
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="invalid_seed"
        ):
            await _seed(hass, peer, snapshot)
    assert await _disk(hass) == before


async def test_held_target_preserves_confirmed_baseline_after_rename_and_explicit_unpin(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "sensor", "test", "local-pin", suggested_object_id="old_local"
    )
    local = _panel(
        hass,
        peer,
        auto_static=False,
        auto_runtime=True,
        subscribed=(entry.entity_id,),
        manual=(documents.SeedManualIntent(entry.entity_id, True, False),),
    )
    await _seed(hass, peer, local)
    registry.async_update_entity(entry.entity_id, new_entity_id="sensor.new_local")
    await _settle(hass)
    assert (await _disk(hass))["seeded"][0]["add_policy"]["baseline"] == [
        "sensor.new_local"
    ]
    await _edit(peer.service, "sensor.new_local", "automatic")
    await _seed(
        hass, peer, replace(local, stream="unfiltered", subscribed=(), manual=())
    )
    after = await _disk(hass)
    assert after["seeded"][0]["add_policy"] == {
        "auto_static": False,
        "auto_runtime": True,
        "baseline": ["sensor.new_local"],
    }
    assert "sensor.new_local" not in after["pins"]
    assert after["manual_entries"]["sensor.new_local"]["mode"] == "automatic"


async def test_server_owned_reseed_keeps_original_policy_baseline(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    local = _panel(hass, peer, auto_static=False, auto_runtime=True)
    await _seed(hass, peer, local)
    original = (await _disk(hass))["seeded"][0]["add_policy"]
    echoed = replace(
        local,
        authority="server",
        subscribed=("sensor.served_only",),
        auto_static=None,
        auto_runtime=None,
    )
    assert (await _seed(hass, peer, echoed))["changed"]
    assert (await _disk(hass))["seeded"][0]["add_policy"] == original


async def test_restore_without_prior_policy_conserves_current_served_baseline(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    # The restored owner has no original local history. Its only continuity
    # evidence is the actual filtered set of the server-owned panel.
    recovered = _panel(
        hass,
        peer,
        authority="server",
        auto_static=True,
        auto_runtime=False,
        subscribed=("sensor.still_served",),
    )
    await _seed(hass, peer, recovered)
    assert (await _disk(hass))["seeded"][0]["add_policy"] == {
        "auto_static": True,
        "auto_runtime": False,
        "baseline": ["sensor.still_served"],
    }
