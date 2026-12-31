"""Dormant handover seed transactions through real Core sessions and Store IO."""

import asyncio
import json
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_document_schema as schema
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import (
    entity_filter_seed_schema,
    entity_filter_seeds,
)
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_findings import _action, _broad
from tests.test_entity_filter_manual_rework import _fail_file_write, _pause_replacement
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_management import MANAGED, Panel
from tests.test_transport import HEALTH, HELLO, OTHER_DID, WsClientFactory, _send
from tests.test_transport import entry as entry


async def _yes() -> bool:
    return True


async def _ready(hass: HomeAssistant, peer: ShadowPeer, user: Any) -> None:
    user.mock_policy({"entities": True})
    await peer.service.async_set_panel_scope(peer.entry.entry_id, "lovelace", user.id)
    await _save(hass, _config("light.first"))
    await _settle(hass)
    await peer.service.async_refresh()


def _panel(hass: HomeAssistant, peer: ShadowPeer, **changes: Any) -> Any:
    session = async_get_sessions(hass).get(peer.entry.entry_id)
    assert session is not None
    return entity_filter_seed_schema.SeedPanelSnapshot(
        entry_id=peer.entry.entry_id,
        session=session,
        token=session.token,
        connection=session.connection,
        user_id=session.user_id,
        home_dashboard="lovelace",
        custody_hash=changes.pop("custody_hash", "a" * 64),
        authority=changes.pop("authority", "panel"),
        stream=changes.pop("stream", "filtered"),
        filtering_enabled=changes.pop("filtering_enabled", True),
        automatic=changes.pop("automatic", True),
        subscribed=changes.pop("subscribed", ("sensor.learned",)),
        manual=changes.pop("manual", ()),
        acknowledgements=changes.pop("acknowledgements", ()),
        history=changes.pop("history", "unknown"),
        **changes,
    )


async def _arguments(service: Any, inventory: Any, **changes: Any) -> dict[str, Any]:
    current = await service.async_get_document("lovelace")
    async with service.lock:
        fence = service.capture_published_read_fence(("lovelace",))
    assert fence is not None, service.diagnostics()
    return {
        "incarnation": current["incarnation"],
        "edit_revision": current["edit_revision"],
        "published_fence": fence,
        "authorize": _yes,
    } | changes


async def _seed(
    hass: HomeAssistant, peer: ShadowPeer, snapshot: Any, **changes: Any
) -> Any:
    inventory = entity_filter_seed_schema.SeedInventory((snapshot,))
    args = await _arguments(peer.service, inventory, **changes)
    return await peer.service.seeds.async_seed_panel(
        "lovelace", peer.entry.entry_id, inventory, **args
    )


async def _disk(hass: HomeAssistant) -> Any:
    return await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace"), read_only=True
    ).async_load()


async def _replacement(hass: HomeAssistant, service: Any) -> Any:
    service.async_stop()
    await hass.async_block_till_done()
    replacement = documents.EntityFilterDocuments(hass)
    await replacement.async_load()
    hass.data[DOMAIN][documents.DATA_DOCUMENTS] = replacement
    return replacement


async def _edit(service: Any, entity_id: str, mode: str) -> dict[str, Any]:
    current = await service.async_get_document("lovelace")
    kwargs: dict[str, Any] = {}
    if mode == "excluded":
        async with service.lock:
            proof = service.manual.manual_exclusion_confirmation(current, entity_id)
        if proof is not None:
            kwargs["exclusion_confirmation"] = proof
    return await service.manual.async_set_manual_mode(
        "lovelace",
        entity_id,
        mode,
        incarnation=current["incarnation"],
        edit_revision=current["edit_revision"],
        actor_id="central-admin",
        authorize=_yes,
        **kwargs,
    )


async def _other_peer(
    hass: HomeAssistant,
    peer: ShadowPeer,
    user: Any,
    clients: WsClientFactory,
    token: str,
) -> ShadowPeer:
    """Accept a second real Core socket for an independently bound panel entry."""
    twin = MockConfigEntry(
        domain=DOMAIN,
        title="other panel",
        unique_id=OTHER_DID,
        data={
            "address": "other-panel.local",
            "installation_identity": True,
            CONF_TRANSPORT_USER_ID: user.id,
        },
    )
    twin.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(HEALTH, discovery_id=OTHER_DID)),
    ):
        assert await hass.config_entries.async_setup(twin.entry_id)
        await hass.async_block_till_done()
    client = await clients(hass, token)
    hello = await _send(client, {**HELLO, "did": OTHER_DID, "capabilities": MANAGED})
    assert hello["success"], hello
    await peer.service.async_set_panel_scope(twin.entry_id, "lovelace", user.id)
    await _settle(hass)
    return ShadowPeer(Panel(client, hello), twin, peer.service)


async def test_filtered_baseline_orphan_intent_and_noop_retry_survive_actual_reload(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    before = await peer.service.async_get_document("lovelace")
    snapshot = _panel(
        hass,
        peer,
        manual=(documents.SeedManualIntent("sensor.orphan", True, False),),
    )
    assert hass.states.get("sensor.orphan") is None
    hints = []
    remove = peer.service.async_subscribe_documents(
        lambda: hints.append(True), lambda: None
    )
    try:
        inventory = entity_filter_seed_schema.SeedInventory((snapshot,))
        original_args = await _arguments(peer.service, inventory)
        result = await peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **original_args
        )
        after = await peer.service.async_get_document("lovelace")
        assert result["changed"] is True and result["seeded"] is True
        assert result["added_observed"] == result["added_pins"] == 1
        assert after["observed"] == {
            "sensor.learned": {"last_day": before["report_day"]}
        }
        assert after["pins"] == ["sensor.orphan"]
        assert "sensor.orphan" not in after["manual_entries"]
        assert after["effective"] == ["light.first", "sensor.learned", "sensor.orphan"]
        assert after["edit_revision"] == before["edit_revision"] + 1
        assert after["revision"] == before["revision"] + 1
        for field in (
            "report_day",
            "audit_generation",
            "audits",
            "source_binding",
            "source_hash",
            "source_revision",
            "raw_observations",
        ):
            assert after.get(field) == before.get(field), field
        assert after == await _disk(hass)
        # A raw session token is never persisted as historical edit attribution.
        assert snapshot.token not in json.dumps(after)
        assert hints == [True]
        path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
        durable_bytes = await hass.async_add_executor_job(path.read_bytes)
        with pytest.raises(entity_filter_seed_schema.ManualEditError, match="conflict"):
            await peer.service.seeds.async_seed_panel(
                "lovelace", peer.entry.entry_id, inventory, **original_args
            )
        saves = []
        public_save = Store.async_save

        async def record_save(store: Any, data: Any) -> None:
            saves.append(store.key)
            await public_save(store, data)

        monkeypatch.setattr(Store, "async_save", record_save)
        retry = await _seed(hass, peer, snapshot)
        assert retry["changed"] is False
        assert saves == []
        assert await peer.service.async_get_document("lovelace") == after
        assert await hass.async_add_executor_job(path.read_bytes) == durable_bytes
        assert hints == [True]
    finally:
        remove()
    restored = await _replacement(hass, peer.service)
    current = await restored.async_get_document("lovelace")
    for field in (
        "pins",
        "exclusions",
        "manual_entries",
        "observed",
        "seeded",
        "edit_revision",
        "report_day",
    ):
        assert current[field] == after[field]


async def test_existing_central_automatic_pin_and_exclude_win_without_attribution_loss(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    # Establish explicit Automatic through a genuine prior attributed edit.
    await _edit(peer.service, "light.second", "pinned")
    await _edit(peer.service, "light.second", "automatic")
    await _edit(peer.service, "light.first", "excluded")
    hass.states.async_set("sensor.central_pin", "1")
    await _settle(hass)
    await _edit(peer.service, "sensor.central_pin", "pinned")
    before = await peer.service.async_get_document("lovelace")
    snapshot = _panel(
        hass,
        peer,
        manual=(
            documents.SeedManualIntent("light.second", True, False),
            documents.SeedManualIntent("light.first", True, False),
            documents.SeedManualIntent("sensor.central_pin", False, True),
        ),
        history="never_served",
    )
    await _seed(hass, peer, snapshot)
    after = await peer.service.async_get_document("lovelace")
    assert after["pins"] == before["pins"] == ["sensor.central_pin"]
    assert after["exclusions"] == before["exclusions"] == ["light.first"]
    assert after["manual_entries"] == before["manual_entries"]
    assert "light.second" not in after["pins"]
    assert after == await _disk(hass)


@pytest.mark.parametrize("history", ["unknown", "previously_served", "never_served"])
async def test_imported_exclusion_history_and_both_flags_remain_explicit(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any, history: str
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    snapshot = _panel(
        hass,
        peer,
        history=history,
        manual=(
            documents.SeedManualIntent("sensor.exclude", False, True),
            documents.SeedManualIntent("sensor.both", True, True),
        ),
    )
    await _seed(hass, peer, snapshot)
    first = await peer.service.async_get_document("lovelace")
    assert first["pins"] == ["sensor.both"]
    assert "sensor.both" in first["inactive_exclusions"]
    assert "sensor.both" not in first["exclusions"]
    assert first["manual_entries"] == {}
    assert first["exclusions"] == (
        ["sensor.exclude"] if history == "never_served" else []
    )
    assert ("sensor.exclude" in first["inactive_exclusions"]) is (
        history != "never_served"
    )
    if history != "never_served":
        assert first["inactive_exclusions"]["sensor.exclude"]["reason"] == (
            "previously_served"
            if history == "previously_served"
            else "unverified_import"
        )
    # A genuinely new native cohort is a reseed, never new never-served evidence.
    await _seed(hass, peer, replace(snapshot, custody_hash="b" * 64))
    after = await peer.service.async_get_document("lovelace")
    assert "sensor.exclude" in after["inactive_exclusions"]
    assert "sensor.exclude" not in after["exclusions"]
    assert after["inactive_exclusions"]["sensor.exclude"]["reason"] == (
        "previously_served" if history == "previously_served" else "unverified_import"
    )
    assert len(after["seeded"]) == 1
    assert after == await _disk(hass)


async def test_imported_group_ack_is_unknown_attributed_and_restore_does_not_resurrect(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    await _save(
        hass,
        {
            "views": [
                {
                    "path": "room",
                    "cards": [{"type": "custom:seed-unknown", "entity": "light.first"}],
                }
            ]
        },
    )
    await _settle(hass)
    before = await peer.service.async_get_document("lovelace")
    async with peer.service.lock:
        rows = peer.service.manual.finding_rows(before)
    finding = next(row for row in rows if row["type"] == "runtime_coverage")
    snapshot = _panel(
        hass,
        peer,
        acknowledgements=(
            documents.SeedFindingGroup(finding["type"], finding["view"]),
        ),
    )
    await _seed(hass, peer, snapshot)
    seeded = await peer.service.async_get_document("lovelace")
    async with peer.service.lock:
        row = next(
            r
            for r in peer.service.manual.finding_rows(seeded)
            if r["id"] == finding["id"]
        )
    assert row["acknowledged"] is True and row["accepted"] is False
    assert row["acknowledgement"] == {"actor": None, "at": None}
    assert seeded["finding_acknowledgements"] == {}
    await peer.service.manual.async_set_finding_action(
        "lovelace",
        row["id"],
        "restore",
        incarnation=seeded["incarnation"],
        edit_revision=seeded["edit_revision"],
        actor_id="restoring-admin",
        authorize=_yes,
    )
    await _seed(hass, peer, replace(snapshot, custody_hash="b" * 64))
    after = await peer.service.async_get_document("lovelace")
    async with peer.service.lock:
        row = next(
            r
            for r in peer.service.manual.finding_rows(after)
            if r["id"] == finding["id"]
        )
    assert row["acknowledged"] is False
    assert after["static"] == before["static"]
    assert after == await _disk(hass)


@pytest.mark.parametrize(
    "changes",
    [
        {"stream": "unfiltered"},
        {"stream": "held"},
        {"automatic": False},
        {"filtering_enabled": False},
        {"authority": "manual"},
    ],
)
async def test_uncommandable_target_never_seeds_manual_or_baseline(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    changes: dict[str, Any],
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    before = await peer.service.async_get_document("lovelace")
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="not_commandable"
    ):
        await _seed(
            hass,
            peer,
            _panel(
                hass,
                peer,
                manual=(documents.SeedManualIntent("sensor.orphan", True, False),),
                **changes,
            ),
        )
    assert (
        await peer.service.async_get_document("lovelace") == before == await _disk(hass)
    )


@pytest.mark.parametrize("part", ["subscribed", "manual"])
async def test_denied_ids_refuse_whole_transaction_including_orphan_flags(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any, part: str
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {"light.first": True}}})
    snapshot = _panel(
        hass,
        peer,
        subscribed=("light.first",)
        if part == "manual"
        else ("light.first", "sensor.denied"),
        manual=(documents.SeedManualIntent("sensor.denied", True, False),)
        if part == "manual"
        else (),
    )
    before = await peer.service.async_get_document("lovelace")
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="unauthorized"):
        await _seed(hass, peer, snapshot)
    assert (
        await peer.service.async_get_document("lovelace") == before == await _disk(hass)
    )


@pytest.mark.parametrize(
    "change",
    [
        "permission",
        "entry_binding",
        "source",
        "home",
        "closed",
        "replacement",
        "denied",
        "edit_counter",
        "membership_added",
        "missing_peer_removed",
    ],
)
async def test_final_authorization_rechecks_actual_custody_before_any_seed_publication(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    if change == "missing_peer_removed":
        await peer.service.async_set_panel_scope("unavailable-peer", "lovelace", None)
        await _settle(hass)
    snapshot = _panel(hass, peer)
    inventory = entity_filter_seed_schema.SeedInventory((snapshot,))
    entered, release = asyncio.Event(), asyncio.Event()

    async def held() -> bool:
        entered.set()
        await release.wait()
        return change != "denied"

    args = await _arguments(peer.service, inventory, authorize=held)
    call = asyncio.create_task(
        peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
    )
    removal = None
    successor = None
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        if change == "permission":
            hass_read_only_user.mock_policy(
                {"entities": {"entity_ids": {"light.first": True}}}
            )
        elif change == "entry_binding":
            hass.config_entries.async_update_entry(
                peer.entry,
                data={**peer.entry.data, CONF_TRANSPORT_USER_ID: "other-user"},
            )
        elif change == "source":
            monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
            await _save(hass, _config("light.second"))
            await hass.async_block_till_done()
        elif change == "home":
            peer.service.panels[peer.entry.entry_id]["home"] = "another-dashboard"
        elif change == "closed":
            await peer.panel.client.close()
            await asyncio.sleep(0)
        elif change == "replacement":
            successor = await hass_ws_client(hass, hass_read_only_access_token)
            hello = await _send(successor, {**HELLO, "capabilities": MANAGED})
            assert hello["success"], hello
        elif change == "edit_counter":
            # Corruption exercises this transaction's final counter fence.
            peer.service.documents["lovelace"]["edit_revision"] += 1
        elif change == "membership_added":
            await peer.service.async_set_panel_scope("new-peer", "lovelace", None)
        elif change == "missing_peer_removed":
            # Removal revokes membership immediately, then serializes its
            # index write behind the seed transaction held by this test.
            removal = asyncio.create_task(
                peer.service.async_remove_panel("unavailable-peer"), eager_start=True
            )
            assert "unavailable-peer" not in peer.service.panels
        expected = await peer.service.async_get_document("lovelace")
        release.set()
        with pytest.raises(entity_filter_seed_schema.ManualEditError):
            await asyncio.wait_for(call, 5)
        after = await peer.service.async_get_document("lovelace")
        assert after == expected and after["seeded"] == []
        assert (await _disk(hass))["seeded"] == []
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        if removal is not None:
            await asyncio.wait_for(removal, 5)
        if successor is not None:
            await successor.close()


async def test_final_authentication_await_cannot_outlive_native_custody_authorization(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    native_current = True
    authorized = []
    entered, release = asyncio.Event(), asyncio.Event()
    original_auth = hass.auth.async_get_user
    lookups = 0

    async def held_auth(user_id: str) -> Any:
        nonlocal lookups
        if user_id == hass_read_only_user.id:
            lookups += 1
            if lookups == 2:
                entered.set()
                await release.wait()
        return await original_auth(user_id)

    async def authorize_native() -> bool:
        authorized.append(native_current)
        return native_current

    snapshot = _panel(hass, peer)
    inventory = entity_filter_seed_schema.SeedInventory((snapshot,))
    args = await _arguments(peer.service, inventory, authorize=authorize_native)
    before = await peer.service.async_get_document("lovelace")
    monkeypatch.setattr(hass.auth, "async_get_user", held_auth)
    call = asyncio.create_task(
        peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        # The actual authentication read yielded while the caller's capture changed.
        native_current = False
        release.set()
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="unauthorized"
        ):
            await asyncio.wait_for(call, 5)
        assert authorized and authorized[-1] is False
        assert await peer.service.async_get_document("lovelace") == before
        assert await _disk(hass) == before
    finally:
        release.set()
        if not call.done():
            call.cancel()
        await asyncio.gather(call, return_exceptions=True)


@pytest.mark.parametrize("history", ["unknown", "never_served"])
async def test_missing_relevant_peer_is_not_empty_exclusion_evidence(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any, history: str
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    await peer.service.async_set_panel_scope("unavailable-peer", "lovelace", None)
    await _settle(hass)
    before = await peer.service.async_get_document("lovelace")
    result = await _seed(
        hass,
        peer,
        _panel(
            hass,
            peer,
            history=history,
            manual=(
                documents.SeedManualIntent("sensor.orphan", True, False),
                documents.SeedManualIntent("sensor.exclude", False, True),
            ),
        ),
    )
    after = await peer.service.async_get_document("lovelace")
    assert result["added_observed"] == result["added_pins"] == 1
    assert after["observed"] == {"sensor.learned": {"last_day": before["report_day"]}}
    assert after["pins"] == ["sensor.orphan"]
    assert after["exclusions"] == []
    assert after["inactive_exclusions"]["sensor.exclude"]["reason"] == "panel_conflict"
    assert after["manual_entries"] == {}
    assert after == await _disk(hass)
    restored = await _replacement(hass, peer.service)
    current = await restored.async_get_document("lovelace")
    for field in ("observed", "pins", "exclusions", "inactive_exclusions", "seeded"):
        assert current[field] == after[field]


async def test_matching_central_acceptance_precedes_imported_group_acknowledgement(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    before, finding = await _broad(hass, peer.service)
    await _action(peer.service, before, finding, "accept")
    await peer.service.async_refresh()
    accepted = await peer.service.async_get_document("lovelace")
    await _seed(
        hass,
        peer,
        _panel(
            hass,
            peer,
            acknowledgements=(
                documents.SeedFindingGroup(finding["type"], finding["view"]),
            ),
        ),
    )
    after = await peer.service.async_get_document("lovelace")
    assert after["finding_acceptances"] == accepted["finding_acceptances"]
    assert after.get("imported_finding_acknowledgements", {}) == {}
    async with peer.service.lock:
        row = next(
            r
            for r in peer.service.manual.finding_rows(after)
            if r["id"] == finding["id"]
        )
    assert row["accepted"] is True and row["acknowledged"] is False
    assert row["acceptance"]["actor"] == "finding-admin"
    assert after == await _disk(hass)
    restored = await _replacement(hass, peer.service)
    current = await restored.async_get_document("lovelace")
    assert current["finding_acceptances"] == accepted["finding_acceptances"]
    assert current.get("imported_finding_acknowledgements", {}) == {}


async def test_central_restore_survives_seed_cohort_that_forgot_group_provenance(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    before, finding = await _broad(hass, peer.service)
    # A Restore with no decision or imported history remains a write-free no-op.
    path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
    durable_bytes = await hass.async_add_executor_job(path.read_bytes)
    noop = await _action(peer.service, before, finding, "restore")
    assert noop["changed"] is False
    assert await peer.service.async_get_document("lovelace") == before
    assert await hass.async_add_executor_job(path.read_bytes) == durable_bytes
    await _action(peer.service, before, finding, "acknowledge")
    await peer.service.async_refresh()
    snapshot = _panel(
        hass,
        peer,
        acknowledgements=(
            documents.SeedFindingGroup(finding["type"], finding["view"]),
        ),
    )
    await _seed(hass, peer, snapshot)
    await _seed(
        hass,
        peer,
        replace(snapshot, custody_hash="b" * 64, acknowledgements=()),
    )
    current = await peer.service.async_get_document("lovelace")
    assert current["seeded"][0]["acknowledgements"] == []
    await _action(peer.service, current, finding, "restore")
    await peer.service.async_refresh()
    await _seed(hass, peer, replace(snapshot, custody_hash="c" * 64))
    after = await peer.service.async_get_document("lovelace")
    async with peer.service.lock:
        row = next(
            r
            for r in peer.service.manual.finding_rows(after)
            if r["id"] == finding["id"]
        )
    assert row["acknowledged"] is False and row["accepted"] is False
    assert after.get("imported_finding_acknowledgements", {}) == {}
    assert after == await _disk(hass)
    restored = await _replacement(hass, peer.service)
    current = await restored.async_get_document("lovelace")
    async with restored.lock:
        row = next(
            r for r in restored.manual.finding_rows(current) if r["id"] == finding["id"]
        )
    assert row["acknowledged"] is False and row["accepted"] is False


@pytest.mark.parametrize("coverage", ["complete", "target_only", "offline", "stale"])
async def test_partial_peers_keep_baseline_and_pins_but_never_active_exclusions(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    coverage: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        target = _panel(
            hass,
            peer,
            history="never_served",
            manual=(
                documents.SeedManualIntent("sensor.orphan", True, False),
                documents.SeedManualIntent("sensor.exclude", False, True),
            ),
        )
        other = _panel(hass, second, subscribed=("sensor.other_only",))
        if coverage in {"offline", "stale"}:
            await second.panel.client.close()
            await hass.async_block_till_done()
        inventory = entity_filter_seed_schema.SeedInventory(
            (target, other) if coverage in {"complete", "stale"} else (target,)
        )
        before = await peer.service.async_get_document("lovelace")
        args = await _arguments(peer.service, inventory)
        if coverage == "stale":
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="inventory_changed"
            ):
                await peer.service.seeds.async_seed_panel(
                    "lovelace", peer.entry.entry_id, inventory, **args
                )
            assert await peer.service.async_get_document("lovelace") == before
            assert await _disk(hass) == before
            return
        result = await peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
        after = await peer.service.async_get_document("lovelace")
        assert result["added_observed"] == result["added_pins"] == 1
        assert set(after["observed"]) == {"sensor.learned"}
        assert after["pins"] == ["sensor.orphan"]
        assert after["exclusions"] == (
            ["sensor.exclude"] if coverage == "complete" else []
        )
        assert ("sensor.exclude" in after["inactive_exclusions"]) is (
            coverage != "complete"
        )
        assert after["manual_entries"] == {}
        assert after == await _disk(hass)
        restored = await _replacement(hass, peer.service)
        current = await restored.async_get_document("lovelace")
        for field in (
            "observed",
            "pins",
            "exclusions",
            "inactive_exclusions",
            "seeded",
        ):
            assert current[field] == after[field]
    finally:
        await second.panel.client.close()


@pytest.mark.parametrize("error", [OSError, HomeAssistantError])
@pytest.mark.parametrize("supplied", [False, True])
async def test_unreadable_peer_default_home_is_incomplete_and_never_authenticated(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    error: type[Exception],
    supplied: bool,
) -> None:
    from homeassistant.components.frontend import storage

    await _ready(hass, peer, hass_read_only_user)
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        await peer.service.async_set_panel_scope(
            second.entry.entry_id, "", hass_read_only_user.id
        )
        await _settle(hass)
        target = _panel(
            hass,
            peer,
            history="never_served",
            manual=(
                documents.SeedManualIntent("sensor.orphan", True, False),
                documents.SeedManualIntent("sensor.exclude", False, True),
            ),
        )
        other = _panel(hass, second, subscribed=())
        inventory = entity_filter_seed_schema.SeedInventory(
            (target, other) if supplied else (target,)
        )
        args = await _arguments(peer.service, inventory)
        before = await peer.service.async_get_document("lovelace")
        monkeypatch.setattr(
            storage, "async_system_store", AsyncMock(side_effect=error("unreadable"))
        )
        if supplied:
            with pytest.raises(
                entity_filter_seed_schema.ManualEditError, match="inventory_changed"
            ):
                await peer.service.seeds.async_seed_panel(
                    "lovelace", peer.entry.entry_id, inventory, **args
                )
            assert await peer.service.async_get_document("lovelace") == before
            assert await _disk(hass) == before
            return
        await peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
        after = await peer.service.async_get_document("lovelace")
        assert set(after["observed"]) == {"sensor.learned"}
        assert after["pins"] == ["sensor.orphan"] and after["exclusions"] == []
        assert "sensor.exclude" in after["inactive_exclusions"]
        assert after == await _disk(hass)
        restored = await _replacement(hass, peer.service)
        current = await restored.async_get_document("lovelace")
        for field in ("pins", "observed", "inactive_exclusions", "seeded"):
            assert current[field] == after[field]
    finally:
        await second.panel.client.close()


@pytest.mark.parametrize("change", ["omitted", "subscribed"])
async def test_peer_only_change_demotes_earlier_exclusion_and_identical_retry_is_noop(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        target = _panel(
            hass,
            peer,
            history="never_served",
            manual=(documents.SeedManualIntent("sensor.exclude", False, True),),
        )
        other = _panel(hass, second, subscribed=())
        original = entity_filter_seed_schema.SeedInventory((target, other))
        await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            original,
            **await _arguments(peer.service, original),
        )
        before = await peer.service.async_get_document("lovelace")
        assert before["exclusions"] == ["sensor.exclude"]
        # The target native capture is identical; only peer coverage/data changes.
        later = entity_filter_seed_schema.SeedInventory(
            (target,)
            if change == "omitted"
            else (target, replace(other, subscribed=("sensor.exclude",)))
        )
        result = await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            later,
            **await _arguments(peer.service, later),
        )
        after = await peer.service.async_get_document("lovelace")
        assert result["changed"] is True
        assert after["exclusions"] == []
        assert (
            after["inactive_exclusions"]["sensor.exclude"]["reason"] == "panel_conflict"
        )
        assert after["seeded"][0]["manual"] == before["seeded"][0]["manual"]
        assert after["manual_entries"] == {}
        assert after == await _disk(hass)
        path = Path(hass.config.path(".storage", documents.storage_key("lovelace")))
        durable_bytes = await hass.async_add_executor_job(path.read_bytes)
        saves = []
        public_save = Store.async_save

        async def record_save(store: Any, data: Any) -> None:
            saves.append(store.key)
            await public_save(store, data)

        monkeypatch.setattr(Store, "async_save", record_save)
        retry = await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            later,
            **await _arguments(peer.service, later),
        )
        assert retry["changed"] is False and saves == []
        assert await peer.service.async_get_document("lovelace") == after
        assert await hass.async_add_executor_job(path.read_bytes) == durable_bytes
        restored = await _replacement(hass, peer.service)
        current = await restored.async_get_document("lovelace")
        for field in ("exclusions", "inactive_exclusions", "seeded", "edit_revision"):
            assert current[field] == after[field]
    finally:
        await second.panel.client.close()


@pytest.mark.parametrize("other", ["running", "pinned", "unfiltered", "held"])
async def test_complete_peer_custody_blocks_unsafe_imported_exclusion(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    other: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        target = _panel(
            hass,
            peer,
            history="never_served",
            manual=(documents.SeedManualIntent("sensor.exclude", False, True),),
        )
        contradiction = _panel(
            hass,
            second,
            subscribed=("sensor.exclude",) if other == "running" else (),
            manual=(documents.SeedManualIntent("sensor.exclude", True, False),)
            if other == "pinned"
            else (),
            stream=other if other in {"unfiltered", "held"} else "filtered",
        )
        inventory = entity_filter_seed_schema.SeedInventory((target, contradiction))
        args = await _arguments(peer.service, inventory)
        await peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
        current = await peer.service.async_get_document("lovelace")
        assert current["exclusions"] == []
        assert (
            current["inactive_exclusions"]["sensor.exclude"]["reason"]
            == "panel_conflict"
        )
        # The other panel proves a conflict; its subscribed rows are not our baseline.
        assert set(current["observed"]) == {"sensor.learned"}
        assert "sensor.exclude" not in current["pins"]
        assert current == await _disk(hass)
    finally:
        await second.panel.client.close()


async def test_legacy_central_rename_into_imported_orphan_keeps_central_exclusion(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "sensor", "seed", "central-rename", suggested_object_id="central_old"
    )
    old, new = original.entity_id, "sensor.imported_orphan"
    hass.states.async_set(old, "1")
    await _settle(hass)
    # Persist the real legacy central shape, which predates actor/time metadata.
    legacy = await peer.service.async_get_document("lovelace")
    peer.service.async_stop()
    await hass.async_block_till_done()
    legacy["exclusions"] = [old]
    assert legacy["manual_entries"] == {}
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(legacy)
    peer.service = await _replacement(hass, peer.service)
    await peer.service.async_start()
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, "lovelace", hass_read_only_user.id
    )
    await peer.service.async_refresh()
    snapshot = _panel(
        hass,
        peer,
        history="never_served",
        manual=(documents.SeedManualIntent(new, False, True),),
    )
    await _seed(hass, peer, snapshot)
    assert set((await peer.service.async_get_document("lovelace"))["exclusions"]) == {
        old,
        new,
    }
    registry.async_update_entity(old, new_entity_id=new)
    hass.states.async_remove(old)
    hass.states.async_set(new, "1")
    await _settle(hass)
    assert (await peer.service.async_get_document("lovelace"))["exclusions"] == [new]
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        inventory = entity_filter_seed_schema.SeedInventory(
            (
                replace(snapshot, custody_hash="b" * 64),
                _panel(hass, second, subscribed=(new,)),
            )
        )
        await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            inventory,
            **await _arguments(peer.service, inventory),
        )
        after = await peer.service.async_get_document("lovelace")
        assert after["exclusions"] == [new]
        assert new not in after["inactive_exclusions"]
        assert after["manual_entries"] == {}
        assert after == await _disk(hass)
        restored = await _replacement(hass, peer.service)
        current = await restored.async_get_document("lovelace")
        for field in ("exclusions", "inactive_exclusions", "manual_entries", "seeded"):
            assert current[field] == after[field]
    finally:
        await second.panel.client.close()


async def test_renamed_imported_exclusion_is_demoted_on_later_peer_conflict(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "sensor", "seed", "renamed-import", suggested_object_id="renamed_old"
    )
    old, new = original.entity_id, "sensor.renamed_new"
    hass.states.async_set(old, "1")
    await _settle(hass)
    first = _panel(
        hass,
        peer,
        history="never_served",
        manual=(documents.SeedManualIntent(old, False, True),),
    )
    await _seed(hass, peer, first)
    assert (await peer.service.async_get_document("lovelace"))["exclusions"] == [old]
    registry.async_update_entity(old, new_entity_id=new)
    hass.states.async_remove(old)
    hass.states.async_set(new, "1")
    await _settle(hass)
    renamed = await peer.service.async_get_document("lovelace")
    assert renamed["exclusions"] == [new]
    assert renamed["manual_entries"] == {}
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        target = replace(
            first,
            custody_hash="b" * 64,
            manual=(documents.SeedManualIntent(new, False, True),),
        )
        other = _panel(hass, second, subscribed=(new,))
        inventory = entity_filter_seed_schema.SeedInventory((target, other))
        await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            inventory,
            **await _arguments(peer.service, inventory),
        )
        after = await peer.service.async_get_document("lovelace")
        assert after["exclusions"] == []
        assert after["inactive_exclusions"][new]["reason"] == "panel_conflict"
        assert new not in after["manual_entries"]
        assert after == await _disk(hass)
        restored = await _replacement(hass, peer.service)
        loaded = await restored.async_get_document("lovelace")
        for field in ("seeded", "exclusions", "inactive_exclusions", "observed"):
            assert loaded[field] == after[field]
    finally:
        await second.panel.client.close()


async def test_later_target_baseline_demotes_an_earlier_peer_imported_exclusion(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    second = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    try:
        original = _panel(
            hass,
            peer,
            history="never_served",
            manual=(documents.SeedManualIntent("sensor.shared", False, True),),
        )
        other = _panel(hass, second, subscribed=())
        initial = entity_filter_seed_schema.SeedInventory((original, other))
        await peer.service.seeds.async_seed_panel(
            "lovelace",
            peer.entry.entry_id,
            initial,
            **await _arguments(peer.service, initial),
        )
        assert (await peer.service.async_get_document("lovelace"))["exclusions"] == [
            "sensor.shared"
        ]
        later = entity_filter_seed_schema.SeedInventory(
            (
                original,
                replace(other, custody_hash="b" * 64, subscribed=("sensor.shared",)),
            )
        )
        await peer.service.seeds.async_seed_panel(
            "lovelace",
            second.entry.entry_id,
            later,
            **await _arguments(peer.service, later),
        )
        after = await peer.service.async_get_document("lovelace")
        assert after["exclusions"] == []
        assert (
            after["inactive_exclusions"]["sensor.shared"]["reason"] == "panel_conflict"
        )
        assert "sensor.shared" in after["effective"]
        assert after == await _disk(hass)
        restored = await _replacement(hass, peer.service)
        loaded = await restored.async_get_document("lovelace")
        for field in ("seeded", "exclusions", "inactive_exclusions", "observed"):
            assert loaded[field] == after[field]
    finally:
        await second.panel.client.close()


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("duplicate_ids", "invalid_seed"),
        ("duplicate_manual", "invalid_seed"),
        ("duplicate_panels", "invalid_seed"),
        ("bad_digest", "invalid_seed"),
        ("bool_flag", "invalid_seed"),
        ("stale_incarnation", "stale_incarnation"),
        ("stale_counter", "conflict"),
    ],
)
async def test_malformed_or_stale_seed_refuses_without_document_mutation(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    case: str,
    code: str,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    panel = _panel(hass, peer)
    if case == "duplicate_ids":
        panel = replace(panel, subscribed=("sensor.learned", "sensor.learned"))
    elif case == "duplicate_manual":
        intent = documents.SeedManualIntent("sensor.orphan", True, False)
        panel = replace(panel, manual=(intent, intent))
    elif case == "bad_digest":
        panel = replace(panel, custody_hash="not-a-native-input-digest")
    elif case == "bool_flag":
        panel = replace(panel, filtering_enabled=1)
    inventory = entity_filter_seed_schema.SeedInventory(
        (panel, panel) if case == "duplicate_panels" else (panel,)
    )
    args = await _arguments(peer.service, inventory)
    if case == "stale_incarnation":
        args["incarnation"] = "0" * 32
    elif case == "stale_counter":
        args["edit_revision"] += 1
    before = await peer.service.async_get_document("lovelace")
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match=code):
        await peer.service.seeds.async_seed_panel(
            "lovelace", peer.entry.entry_id, inventory, **args
        )
    assert await peer.service.async_get_document("lovelace") == before
    assert await _disk(hass) == before


async def test_legacy_seed_marker_and_existing_observation_age_survive_reseed(
    hass: HomeAssistant, peer: ShadowPeer, hass_read_only_user: Any
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    current = await peer.service.async_get_document("lovelace")
    peer.service.async_stop()
    await hass.async_block_till_done()
    # A persisted legacy seed proves prior import, not a completed handover.
    current["seeded"] = [peer.entry.entry_id]
    current["report_day"] = 4
    current["observed"] = {"sensor.existing": {"last_day": 1}}
    current["effective"] = sorted([*current["static"], "sensor.existing"])
    await Store(hass, 1, documents.storage_key("lovelace")).async_save(current)
    peer.service = await _replacement(hass, peer.service)
    await peer.service.async_set_panel_scope(
        peer.entry.entry_id, "lovelace", hass_read_only_user.id
    )
    await peer.service.async_refresh()
    before = await peer.service.async_get_document("lovelace")
    await _seed(
        hass,
        peer,
        _panel(
            hass,
            peer,
            history="never_served",
            subscribed=("sensor.existing", "sensor.learned"),
            manual=(documents.SeedManualIntent("sensor.exclude", False, True),),
        ),
    )
    after = await peer.service.async_get_document("lovelace")
    assert after["report_day"] == before["report_day"] == 4
    assert after["observed"] == {
        "sensor.existing": {"last_day": 1},
        "sensor.learned": {"last_day": 4},
    }
    assert after["exclusions"] == []
    assert (
        after["inactive_exclusions"]["sensor.exclude"]["reason"] == "unverified_import"
    )
    assert after == await _disk(hass)


async def test_new_accepted_connection_with_reused_token_is_a_reseed_not_a_retry(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    first = _panel(
        hass,
        peer,
        history="never_served",
        manual=(documents.SeedManualIntent("sensor.exclude", False, True),),
    )
    await _seed(hass, peer, first)
    before = await peer.service.async_get_document("lovelace")
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport.secrets.token_urlsafe",
        lambda _: first.token,
    )
    client = await hass_ws_client(hass, hass_read_only_access_token)
    try:
        hello = await _send(client, {**HELLO, "capabilities": MANAGED})
        assert hello["success"], hello
        snapshot = _panel(
            hass,
            peer,
            history="never_served",
            manual=first.manual,
        )
        assert snapshot.token == first.token
        assert snapshot.session is not first.session
        assert snapshot.connection is not first.connection
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="inventory_changed"
        ):
            await _seed(hass, peer, first)
        result = await _seed(hass, peer, snapshot)
        after = await peer.service.async_get_document("lovelace")
        assert result["changed"] is True
        assert after["edit_revision"] == before["edit_revision"] + 1
        assert after["exclusions"] == []
        assert "sensor.exclude" in after["inactive_exclusions"]
        assert after["observed"] == before["observed"]
        assert after == await _disk(hass)
    finally:
        await client.close()


async def test_aggregate_input_limit_refuses_before_any_store_call(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    monkeypatch.setattr(entity_filter_seeds, "MAX_ENTITY_IDS", 2)
    monkeypatch.setattr(schema, "MAX_ENTITY_IDS", 2)
    before = await peer.service.async_get_document("lovelace")
    snapshot = _panel(
        hass,
        peer,
        manual=(
            documents.SeedManualIntent("sensor.one", True, False),
            documents.SeedManualIntent("sensor.two", True, False),
        ),
    )
    saves = []
    public_save = Store.async_save

    async def record_save(store: Any, data: Any) -> None:
        saves.append(store.key)
        await public_save(store, data)

    monkeypatch.setattr(Store, "async_save", record_save)
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="result_limit"):
        await _seed(hass, peer, snapshot)
    assert saves == []
    assert await peer.service.async_get_document("lovelace") == before
    assert await _disk(hass) == before


async def test_real_document_write_failure_publishes_no_seed_or_intent(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    before = await peer.service.async_get_document("lovelace")
    _fail_file_write(
        monkeypatch, hass.config.path(".storage", documents.storage_key("lovelace"))
    )
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="storage_error"
    ):
        await _seed(
            hass,
            peer,
            _panel(
                hass,
                peer,
                manual=(documents.SeedManualIntent("sensor.orphan", True, False),),
            ),
        )
    assert (
        await peer.service.async_get_document("lovelace") == before == await _disk(hass)
    )


async def test_double_cancel_keeps_replacement_custody_and_publishes_confirmed_seed(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _ready(hass, peer, hass_read_only_user)
    entered, settled = asyncio.Event(), asyncio.Event()
    release = threading.Event()
    _pause_replacement(
        monkeypatch,
        hass,
        hass.config.path(".storage", documents.storage_key("lovelace")),
        lambda row: bool(row.get("seeded")),
        entered,
        release,
        settled,
    )
    call = asyncio.create_task(
        _seed(
            hass,
            peer,
            _panel(
                hass,
                peer,
                manual=(documents.SeedManualIntent("sensor.orphan", True, False),),
            ),
        )
    )
    waited = False
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        call.cancel()
        await asyncio.sleep(0)
        call.cancel()
        await asyncio.wait({call}, timeout=0.05)
        waited = not call.done()
    finally:
        release.set()
        async with asyncio.timeout(5):
            await settled.wait()
        await asyncio.gather(call, return_exceptions=True)
    assert waited and call.cancelled()
    after = await peer.service.async_get_document("lovelace")
    assert after["seeded"] and after["pins"] == ["sensor.orphan"]
    assert set(after["observed"]) == {"sensor.learned"}
    assert after == await _disk(hass)
    restored = await _replacement(hass, peer.service)
    loaded = await restored.async_get_document("lovelace")
    assert loaded["seeded"] == after["seeded"] and loaded["pins"] == after["pins"]
