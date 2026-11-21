"""Registry renames conserve independent pin owners across native withdrawals."""

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from tests import test_entity_filter_seed as seed
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_transport import WsClientFactory

entry = seed.entry
hass_storage = seed.hass_storage
peer = seed.peer


async def _reload(peer: ShadowPeer, user: Any, other: ShadowPeer | None = None) -> None:
    """Reload confirmed Store state, including the registry alias listeners."""
    replacement = await seed._replacement(peer.service.hass, peer.service)
    peer.service = replacement
    await replacement.async_start()
    peers = (peer,) if other is None else (peer, other)
    for native in peers:
        native.service = replacement
        await replacement.async_set_panel_scope(
            native.entry.entry_id, "lovelace", user.id
        )
    await replacement.async_refresh()


async def _confirmed(peer: ShadowPeer) -> dict[str, Any]:
    current = await peer.service.async_get_document("lovelace")
    assert current is not None
    assert current == await seed._disk(peer.service.hass)
    return current


async def _rename(peer: ShadowPeer, old: str, new: str) -> None:
    hass = peer.service.hass
    er.async_get(hass).async_update_entity(old, new_entity_id=new)
    hass.states.async_remove(old)
    hass.states.async_set(new, "1")
    await _settle(hass)


async def test_renamed_central_pin_survives_collision_with_withdrawn_native_pin(
    peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    hass = peer.service.hass
    await seed._ready(hass, peer, hass_read_only_user)
    original = er.async_get(hass).async_get_or_create(
        "sensor", "seed", "central-pin-rename", suggested_object_id="central_old"
    )
    old, new = original.entity_id, "sensor.native_destination"
    hass.states.async_set(old, "1")
    await _settle(hass)

    # This supported legacy central pin predates attributed manual entries.
    legacy = await _confirmed(peer)
    peer.service.async_stop()
    await hass.async_block_till_done()
    legacy["pins"] = [old]
    legacy["effective"] = sorted([*legacy["static"], old])
    assert legacy["manual_entries"] == {} and legacy["seeded"] == []
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
    await _reload(peer, hass_read_only_user)
    await seed._seed(
        hass,
        peer,
        seed._panel(
            hass,
            peer,
            stream="held",
            subscribed=(),
            manual=(documents.SeedManualIntent(new, True, False),),
        ),
    )
    before = await _confirmed(peer)
    assert before["pins"] == sorted([old, new])
    assert before["seeded"][0]["imported_pins"] == [new]
    raw_manual = deepcopy(before["seeded"][0]["manual"])

    await _rename(peer, old, new)
    renamed = await _confirmed(peer)
    assert renamed["pins"] == [new]
    assert renamed["seeded"][0]["manual"] == raw_manual
    assert all(new not in row["imported_pins"] for row in renamed["seeded"])
    await _reload(peer, hass_read_only_user)
    await seed._seed(
        hass,
        peer,
        seed._panel(hass, peer, stream="held", subscribed=(), custody_hash="b" * 64),
    )
    after = await _confirmed(peer)
    assert after["pins"] == [new]
    assert after["manual_entries"] == {}
    assert after["seeded"][0]["manual"] == []
    assert all(new not in row["imported_pins"] for row in after["seeded"])
    await _reload(peer, hass_read_only_user)
    assert (await _confirmed(peer))["pins"] == [new]


@pytest.mark.parametrize("later_registry_change", ["none", "roundtrip", "reuse"])
async def test_legacy_peer_pin_alias_survives_until_both_native_owners_withdraw(
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    later_registry_change: str,
) -> None:
    hass = peer.service.hass
    await seed._ready(hass, peer, hass_read_only_user)
    original = er.async_get(hass).async_get_or_create(
        "sensor", "seed", "shared-pin-rename", suggested_object_id="shared_old"
    )
    old, new, unrelated = original.entity_id, "sensor.shared_new", "sensor.legacy_pin"
    hass.states.async_set(old, "1")
    await _settle(hass)
    other = await seed._other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        manual = (documents.SeedManualIntent(old, True, False),)
        for native in (peer, other):
            await seed._seed(
                hass,
                native,
                seed._panel(hass, native, stream="held", subscribed=(), manual=manual),
            )
        legacy = await _confirmed(peer)
        first = next(
            row for row in legacy["seeded"] if row["entry_id"] == peer.entry.entry_id
        )
        second = next(
            row for row in legacy["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        assert first["imported_pins"] == [old]
        raw_manual = deepcopy(second["manual"])
        # The old format could record only A as the importer while saving B's
        # raw manual intent. B has to confirm its current pin before A leaves.
        for row in legacy["seeded"]:
            row.pop("pin_ownership_version", None)
        second["imported_pins"] = []
        legacy["pins"] = sorted([old, unrelated])
        legacy["effective"] = sorted([*legacy["static"], *legacy["pins"]])
        peer.service.async_stop()
        await hass.async_block_till_done()
        await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
        await _reload(peer, hass_read_only_user, other)

        await _rename(peer, old, new)
        if later_registry_change == "roundtrip":
            await _rename(peer, new, old)
            await _rename(peer, old, new)
        elif later_registry_change == "reuse":
            replacement = er.async_get(hass).async_get_or_create(
                "sensor",
                "seed",
                "different-real-entity-at-old-name",
                suggested_object_id=old.split(".", 1)[1],
            )
            assert replacement.entity_id == old
            hass.states.async_set(old, "different entity")
            await _settle(hass)
        renamed = await _confirmed(peer)
        assert renamed["pins"] == sorted([new, unrelated])
        if later_registry_change == "reuse":
            assert old not in renamed["renames"]
        second = next(
            row for row in renamed["seeded"] if row["entry_id"] == other.entry.entry_id
        )
        assert second["manual"] == raw_manual
        await _reload(peer, hass_read_only_user, other)
        before_withdrawal = await _confirmed(peer)
        assert before_withdrawal["seeded"] == renamed["seeded"]
        withdrawal = seed._panel(
            hass, peer, stream="held", subscribed=(), custody_hash="c" * 64
        )
        with pytest.raises(documents.LegacyPinOwnershipError) as held:
            await seed._seed(hass, peer, withdrawal)
        assert held.value.owner_entry_ids == (other.entry.entry_id,)
        assert await _confirmed(peer) == before_withdrawal

        # B's fresh receipt names the surviving entity, including when OLD
        # now identifies a different entity in the registry.
        await seed._seed(
            hass,
            other,
            seed._panel(
                hass,
                other,
                stream="held",
                subscribed=(),
                custody_hash="b" * 64,
                manual=(documents.SeedManualIntent(new, True, False),),
            ),
        )
        await seed._seed(hass, peer, withdrawal)
        after_first = await _confirmed(peer)
        assert after_first["pins"] == sorted([new, unrelated])
        second = next(
            row
            for row in after_first["seeded"]
            if row["entry_id"] == other.entry.entry_id
        )
        assert second["manual"] == [
            {"entity_id": new, "pinned": True, "excluded": False}
        ]
        assert second["imported_pins"] == [new]

        await seed._seed(
            hass,
            other,
            seed._panel(
                hass, other, stream="held", subscribed=(), custody_hash="d" * 64
            ),
        )
        after_both = await _confirmed(peer)
        assert after_both["pins"] == [unrelated]
        assert after_both["manual_entries"] == {}
        assert all(row["imported_pins"] == [] for row in after_both["seeded"])
        await _reload(peer, hass_read_only_user, other)
        assert (await _confirmed(peer))["pins"] == [unrelated]
    finally:
        await other.panel.client.close()


async def test_central_collision_clears_older_alias_import_before_withdrawal(
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    hass = peer.service.hass
    await seed._ready(hass, peer, hass_read_only_user)
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "sensor", "seed", "earlier-pin-alias", suggested_object_id="earlier_pin_alias"
    )
    alias, new = original.entity_id, "sensor.alias_collision_destination"
    hass.states.async_set(alias, "1")
    await _settle(hass)
    other = await seed._other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        await seed._seed(
            hass,
            peer,
            seed._panel(
                hass,
                peer,
                stream="held",
                subscribed=(),
                manual=(documents.SeedManualIntent(alias, True, False),),
            ),
        )
        await _rename(peer, alias, new)
        # An old native snapshot may legitimately retain a now-orphan spelling.
        await seed._seed(
            hass,
            other,
            seed._panel(
                hass,
                other,
                stream="held",
                subscribed=(),
                manual=(documents.SeedManualIntent(alias, True, False),),
            ),
        )
        registry.async_remove(new)
        hass.states.async_remove(new)
        central = registry.async_get_or_create(
            "sensor", "seed", "independent-central", suggested_object_id="central_pin"
        )
        old = central.entity_id
        hass.states.async_set(old, "1")
        await _settle(hass)
        legacy = await _confirmed(peer)
        assert legacy["renames"][alias] == new
        peer.service.async_stop()
        await hass.async_block_till_done()
        # Older saved seeds could retain alias ownership. Construct that stored
        # migration input explicitly; fresh imports now record the destination.
        for row in legacy["seeded"]:
            row.pop("pin_ownership_version", None)
            if row["entry_id"] == other.entry.entry_id:
                assert row["manual"][0]["entity_id"] == alias
                row["imported_pins"] = [alias]
        assert any(alias in row["imported_pins"] for row in legacy["seeded"])
        legacy["pins"] = sorted({*legacy["pins"], old})
        legacy["effective"] = sorted({*legacy["static"], *legacy["pins"]})
        await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
        await _reload(peer, hass_read_only_user, other)

        await _rename(peer, old, new)
        merged = await _confirmed(peer)
        assert new in merged["pins"]
        assert all(
            merged["renames"].get(entity_id, entity_id) != new
            for row in merged["seeded"]
            for entity_id in row["imported_pins"]
        )
        for index, native in enumerate((peer, other)):
            await seed._seed(
                hass,
                native,
                seed._panel(
                    hass,
                    native,
                    stream="held",
                    subscribed=(),
                    custody_hash=str(index + 5) * 64,
                ),
            )
            assert new in (await _confirmed(peer))["pins"]
        await _reload(peer, hass_read_only_user, other)
        assert new in (await _confirmed(peer))["pins"]
    finally:
        await other.panel.client.close()
