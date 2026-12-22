"""Many manual choices land as one confirmed edit through the single-ID rules."""

import asyncio
import copy
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_analyzer import MAX_ENTITY_IDS
from tests.test_entity_filter_admin import WsFactory, _request, _success
from tests.test_entity_filter_admin import admin as admin
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_inactive_exclusion import HISTORICAL, _persist_history


async def _yes() -> bool:
    return True


async def _bulk(
    client: Any, *, current: dict[str, Any] | None = None, **payload: Any
) -> dict[str, Any]:
    current = current or await _success(client, "get", dashboard="lovelace")
    return await _request(
        client,
        "set_modes",
        **(
            {
                "dashboard": "lovelace",
                "incarnation": current["document"]["incarnation"],
                "edit_revision": current["document"]["edit_revision"],
            }
            | payload
        ),
    )


async def _owner_bulk(
    owner: Any, entity_ids: list[str], mode: str, **changes: Any
) -> dict[str, Any]:
    current = await owner.async_get_document("lovelace")
    return await owner.manual.async_set_manual_modes(
        "lovelace",
        entity_ids,
        mode,
        **(
            {
                "incarnation": current["incarnation"],
                "edit_revision": current["edit_revision"],
                "actor_id": "bulk-admin",
                "authorize": _yes,
            }
            | changes
        ),
    )


def _registered(hass: HomeAssistant, *names: str) -> list[str]:
    """Registry-only entities: known to Core, absent from every dashboard."""
    registry = er.async_get(hass)
    return [
        registry.async_get_or_create(
            "sensor", "bulk", name, suggested_object_id=name
        ).entity_id
        for name in names
    ]


@contextmanager
def _count_writes(
    monkeypatch: pytest.MonkeyPatch, owner: Any
) -> Iterator[dict[str, int]]:
    """Count confirmed document writes and publications for one owner."""
    counts = {"writes": 0, "notifications": 0}
    original = Store._async_write_data

    async def counted(self: Any, data: Any) -> None:
        if self.key == documents.storage_key("lovelace"):
            counts["writes"] += 1
        await original(self, data)

    def notified() -> None:
        counts["notifications"] += 1

    # A scoped patch, so the Core storage mock is restored before Core teardown.
    with monkeypatch.context() as patch:
        patch.setattr(Store, "_async_write_data", counted)
        unsubscribe = owner.async_subscribe_documents(notified, lambda: None)
        try:
            yield counts
        finally:
            unsubscribe()


async def test_bulk_edit_requires_a_current_administrator(
    hass: HomeAssistant,
    admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _bulk(
        readonly, current=current, entity_ids=["light.first"], mode="pinned"
    )
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


async def test_bulk_edit_rechecks_administrator_after_waiting_for_owner_lock(
    hass: HomeAssistant, admin: Any, hass_admin_user: Any
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    await service.lock.acquire()
    try:
        await admin.send_json_auto_id(
            {
                "type": "panel_assistant/entity_filter/document/set_modes",
                "dashboard": "lovelace",
                "entity_ids": ["light.first", "sensor.second"],
                "mode": "pinned",
                "incarnation": current["document"]["incarnation"],
                "edit_revision": current["document"]["edit_revision"],
            }
        )
        await admin.send_json_auto_id({"type": "ping"})
        assert (await admin.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    response = await admin.receive_json()
    assert response["error"]["code"] == "unauthorized"
    assert await service.async_get_document("lovelace") == before


async def test_stale_edit_revision_is_a_conflict_and_stores_nothing(
    hass: HomeAssistant, admin: Any
) -> None:
    stale = await _success(admin, "get", dashboard="lovelace")
    first = await _bulk(admin, current=stale, entity_ids=["light.first"], mode="pinned")
    assert first["success"], first
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    response = await _bulk(
        admin, current=stale, entity_ids=["sensor.second"], mode="pinned"
    )
    assert response["error"]["code"] == "conflict"
    assert await service.async_get_document("lovelace") == before
    assert await Store(hass, 1, documents.storage_key("lovelace")).async_load() == (
        before
    )


async def test_a_selection_stores_its_entities_and_leaves_out_other_names(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = _registered(hass, "kept_a", "kept_b")
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    for mode, field in (("pinned", "pins"), ("excluded", "exclusions")):
        with _count_writes(monkeypatch, service) as counts:
            reply = await _bulk(
                admin, entity_ids=[*known, "frame.jpeg", "light.toggle"], mode=mode
            )
        assert reply["success"], reply
        assert reply["result"]["requested"] == 4
        assert reply["result"]["changed"] == 2
        assert reply["result"]["skipped"] == 2
        stored = await service.async_get_document("lovelace")
        assert set(known) <= set(stored[field])
        assert not {"frame.jpeg", "light.toggle"} & (
            set(stored["pins"]) | set(stored["exclusions"])
        )
        assert counts == {"writes": 1, "notifications": 1}


async def test_a_selection_of_only_other_names_stores_nothing(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    with _count_writes(monkeypatch, service) as counts:
        reply = await _bulk(admin, entity_ids=["frame.jpeg"], mode="pinned")
    assert reply["result"]["changed"] == 0
    assert reply["result"]["skipped"] == 1
    assert reply["result"]["edit_revision"] == before["edit_revision"]
    assert await service.async_get_document("lovelace") == before
    assert counts == {"writes": 0, "notifications": 0}


async def test_one_row_choice_still_refuses_a_name_that_is_not_an_entity(
    hass: HomeAssistant, admin: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    current = await _success(admin, "get", dashboard="lovelace")
    reply = await _request(
        admin,
        "set_mode",
        dashboard="lovelace",
        incarnation=current["document"]["incarnation"],
        edit_revision=current["document"]["edit_revision"],
        entity_id="frame.jpeg",
        mode="pinned",
    )
    assert reply["error"]["code"] == "unknown_entity"
    assert await service.async_get_document("lovelace") == before


async def test_unknown_id_after_authorization_refuses_the_whole_edit(
    hass: HomeAssistant, service: Any
) -> None:
    known = _registered(hass, "late_a", "late_b")
    before = await service.async_get_document("lovelace")

    async def remove_last() -> bool:
        er.async_get(hass).async_remove(known[-1])
        return True

    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="unknown_entity"
    ):
        await _owner_bulk(service, known, "pinned", authorize=remove_last)
    assert await service.async_get_document("lovelace") == before


async def test_many_changes_are_one_write_one_bump_and_one_notification(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = _registered(hass, "many_a", "many_b")
    original = await service.async_get_document("lovelace")
    assert "light.second" not in original["effective"]
    with _count_writes(monkeypatch, service) as counts:
        result = await _owner_bulk(service, ["light.second", *known], "pinned")
    assert result == {
        "dashboard": "lovelace",
        "incarnation": original["incarnation"],
        "edit_revision": original["edit_revision"] + 1,
        "revision": original["revision"] + 1,
        "mode": "pinned",
        "requested": 3,
        "skipped": 0,
        "changed": 3,
    }
    assert counts == {"writes": 1, "notifications": 1}
    saved = await service.async_get_document("lovelace")
    assert saved["pins"] == sorted(["light.second", *known])
    stamps = [saved["manual_entries"][i] for i in ["light.second", *known]]
    assert len({(row["actor"], row["at"]) for row in stamps}) == 1
    assert stamps[0]["actor"] == "bulk-admin"
    assert saved["last_change"] == {
        "reasons": ["manual_edit"],
        "added": sorted(["light.second", *known]),
        "removed": [],
        "at": stamps[0]["at"],
    }
    assert await Store(hass, 1, documents.storage_key("lovelace")).async_load() == (
        saved
    )


async def test_ids_already_in_the_mode_are_left_untouched(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _owner_bulk(service, ["light.first"], "pinned", actor_id="earlier-admin")
    earlier = await service.async_get_document("lovelace")
    stamp = earlier["manual_entries"]["light.first"]
    with _count_writes(monkeypatch, service) as counts:
        result = await _owner_bulk(service, ["light.first", "light.second"], "pinned")
        assert (result["requested"], result["changed"]) == (2, 1)
        assert result["edit_revision"] == earlier["edit_revision"] + 1
        saved = await service.async_get_document("lovelace")
        assert saved["manual_entries"]["light.first"] == stamp
        assert saved["manual_entries"]["light.second"]["actor"] == "bulk-admin"
        unchanged = await _owner_bulk(
            service, ["light.first", "light.second"], "pinned"
        )
    assert (unchanged["requested"], unchanged["changed"]) == (2, 0)
    assert unchanged["edit_revision"] == saved["edit_revision"]
    assert counts == {"writes": 1, "notifications": 1}
    assert await service.async_get_document("lovelace") == saved


async def test_static_exclusion_needs_every_named_token(
    hass: HomeAssistant, admin: Any
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    tokens = {
        row["entity_id"]: row["exclusion_confirmation"]
        for row in current["entities"]["items"]
        if row.get("exclusion_confirmation")
    }
    assert set(tokens) == {"light.first", "sensor.second"}
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    for partial in (
        {"light.first": tokens["light.first"]},
        {"light.first": tokens["light.first"], "sensor.second": tokens["light.first"]},
    ):
        refused = await _bulk(
            admin,
            current=current,
            entity_ids=["light.first", "sensor.second"],
            mode="excluded",
            exclusion_confirmations=partial,
        )
        assert refused["error"]["code"] == "exclusion_confirmation_required"
        assert await service.async_get_document("lovelace") == before
    accepted = await _bulk(
        admin,
        current=current,
        entity_ids=["light.first", "sensor.second"],
        mode="excluded",
        exclusion_confirmations=tokens,
    )
    assert accepted["success"], accepted
    result = accepted["result"]
    assert result["stored"] is True and result["serving"] is False
    assert (result["mode"], result["requested"], result["changed"]) == (
        "excluded",
        2,
        2,
    )
    assert result["edit_revision"] == current["document"]["edit_revision"] + 1
    saved = await service.async_get_document("lovelace")
    assert saved["exclusions"] == ["light.first", "sensor.second"]


async def test_named_static_id_needs_its_token_even_when_already_excluded(
    service: Any,
) -> None:
    """set_mode needs the token for an excluded static ID, and so does bulk."""
    current = await service.async_get_document("lovelace")
    async with service.lock:
        token = service.manual.manual_exclusion_confirmation(current, "light.first")
    await _owner_bulk(
        service,
        ["light.first"],
        "excluded",
        exclusion_confirmations={"light.first": token},
    )
    before = await service.async_get_document("lovelace")
    for edit in (
        lambda: service.manual.async_set_manual_mode(
            "lovelace",
            "light.first",
            "excluded",
            incarnation=before["incarnation"],
            edit_revision=before["edit_revision"],
            actor_id="bulk-admin",
            authorize=_yes,
        ),
        lambda: _owner_bulk(service, ["light.first", "light.second"], "excluded"),
    ):
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError,
            match="exclusion_confirmation_required",
        ):
            await edit()
    assert await service.async_get_document("lovelace") == before


async def test_bulk_exclusion_never_activates_dormant_intent(
    hass: HomeAssistant, service: Any
) -> None:
    restored = await _persist_history(hass, service, {"light.second": HISTORICAL})
    before = await restored.async_get_document("lovelace")
    assert before["inactive_exclusions"] == {"light.second": HISTORICAL}
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="inactive_confirmation_required",
    ):
        await _owner_bulk(restored, ["light.second"], "excluded")
    assert await restored.async_get_document("lovelace") == before
    pinned = await _owner_bulk(restored, ["light.second"], "pinned")
    assert pinned["changed"] == 1
    saved = await restored.async_get_document("lovelace")
    assert saved["inactive_exclusions"] == {"light.second": HISTORICAL}


@pytest.mark.parametrize(
    "payload",
    [
        {"mode": "pinned"},
        {"mode": "pinned", "entity_ids": []},
        {"mode": "pinned", "entity_ids": ["light.first", "light.first"]},
        {"mode": "pinned", "entity_ids": ["Light.first"]},
        {"mode": "manual", "entity_ids": ["light.first"]},
        {
            "mode": "excluded",
            "entity_ids": ["light.first"],
            "exclusion_confirmations": {"light.first": "A" * 64},
        },
        {"mode": "pinned", "entity_ids": ["light.first"], "actor_id": "client"},
    ],
)
async def test_bulk_schema_refuses_missing_or_malformed_targets(
    hass: HomeAssistant, admin: Any, payload: dict[str, Any]
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    response = await _bulk(admin, **payload)
    assert response["error"]["code"] == "invalid_format"
    assert await service.async_get_document("lovelace") == before


async def test_id_count_is_bounded_by_the_document_entity_limit(
    hass: HomeAssistant, admin: Any
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    ids = [f"sensor.x{n}" for n in range(MAX_ENTITY_IDS + 1)]
    over = await _bulk(admin, current=current, entity_ids=ids, mode="pinned")
    assert over["error"]["code"] == "invalid_format"
    # At the bound the schema admits the request; none of these names is an entity.
    at = await _bulk(admin, current=current, entity_ids=ids[:-1], mode="pinned")
    assert at["result"]["skipped"] == MAX_ENTITY_IDS
    assert at["result"]["changed"] == 0
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    with pytest.raises(entity_filter_seed_schema.ManualEditError, match="invalid_edit"):
        await _owner_bulk(service, ids, "pinned")


async def test_reply_counts_respect_the_response_limit(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    monkeypatch.setattr(admin_api, "MAX_RESPONSE_BYTES", 64)
    response = await _bulk(
        admin, current=current, entity_ids=["light.first"], mode="pinned"
    )
    assert response["success"] is False
    assert response["error"]["code"] == "result_limit"


async def test_concurrent_bulk_edits_at_one_revision_commit_once(
    hass: HomeAssistant, admin: Any, hass_ws_client: WsFactory
) -> None:
    other = await hass_ws_client(hass)
    current = await _success(admin, "get", dashboard="lovelace")
    results = await asyncio.gather(
        _bulk(admin, current=current, entity_ids=["light.first"], mode="pinned"),
        _bulk(other, current=current, entity_ids=["sensor.second"], mode="pinned"),
    )
    assert sorted(r["success"] for r in results) == [False, True]
    loser = next(r for r in results if not r["success"])
    assert loser["error"]["code"] == "conflict"
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    saved = copy.deepcopy(await service.async_get_document("lovelace"))
    assert len(saved["pins"]) == 1
    assert saved["edit_revision"] == current["document"]["edit_revision"] + 1


async def test_tokens_gathered_page_by_page_still_exclude_after_another_edit(
    hass: HomeAssistant, admin: Any
) -> None:
    """Ticks kept across pages carry each page's token past an unrelated edit."""
    first = await _success(admin, "get", dashboard="lovelace", limit=1)
    tokens: dict[str, str] = {}
    offset = 0
    while len(tokens) < 2:
        page = await _success(
            admin, "get", dashboard="lovelace", limit=1, offset=offset
        )
        row = page["entities"]["items"][0]
        if row["static"]:
            tokens[row["entity_id"]] = row["exclusion_confirmation"]
        offset += 1

    edited = await _request(
        admin,
        "set_mode",
        dashboard="lovelace",
        entity_id=_registered(hass, "between")[0],
        mode="pinned",
        incarnation=first["document"]["incarnation"],
        edit_revision=first["document"]["edit_revision"],
    )
    assert edited["success"] is True

    stored = await _bulk(
        admin,
        mode="excluded",
        entity_ids=sorted(tokens),
        exclusion_confirmations=tokens,
    )

    assert stored["success"] is True
    assert stored["result"]["changed"] == 2
    one, two = sorted(tokens)
    swapped = {one: tokens[two], two: tokens[one]}
    assert swapped != tokens
    cleared = await _bulk(
        admin,
        mode="automatic",
        entity_ids=sorted(tokens),
    )
    assert cleared["success"] is True
    wrong = await _bulk(
        admin,
        mode="excluded",
        entity_ids=sorted(tokens),
        exclusion_confirmations=swapped,
    )
    assert wrong["error"]["code"] == "exclusion_confirmation_required"
