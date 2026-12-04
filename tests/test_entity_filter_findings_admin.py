"""Authoritative finding choices through actual Core WebSocket callers and disk."""

import asyncio
import copy
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_READ_ONLY
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from custom_components.panel_assistant.entity_filter_documents import (
    async_setup_filter_documents,
)
from tests.test_entity_filter_documents import hass_storage as hass_storage

WsFactory = Callable[..., Awaitable[Any]]
_PREFIX = "panel_assistant/entity_filter/document/"


def _config(*, title: str = "Original") -> dict[str, Any]:
    return {
        "title": title,
        "views": [
            {
                "path": "room",
                "cards": [
                    {"type": "entity", "entity": "binary_sensor.literal"},
                    *[
                        {
                            "type": "custom:auto-entities",
                            "filter": {"include": [{"domain": domain}]},
                        }
                        for domain in ("light", "sensor")
                    ],
                    {"type": "custom:unknown"},
                ],
            }
        ],
    }


async def _request(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": _PREFIX + command, **payload})
    async with asyncio.timeout(5):
        return await client.receive_json()


async def _success(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    response = await _request(client, command, **payload)
    assert response["success"], response
    return response["result"]


async def _get(client: Any) -> dict[str, Any]:
    return await _success(client, "get", dashboard="lovelace")


def _broad(current: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row for row in current["findings"]["items"] if row["type"] == "broad_selector"
    ]


def _payload(
    current: dict[str, Any], finding: dict[str, Any], action: str, **changes: Any
) -> dict[str, Any]:
    return {
        "dashboard": "lovelace",
        "finding_id": finding["id"],
        "action": action,
        "incarnation": current["document"]["incarnation"],
        "edit_revision": current["document"]["edit_revision"],
        **changes,
    }


@pytest.fixture
async def finding_admin(
    hass: HomeAssistant, hass_ws_client: WsFactory, monkeypatch: pytest.MonkeyPatch
) -> Any:
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    for domain in ("light", "sensor"):
        for number in range(251):
            hass.states.async_set(f"{domain}.member_{number}", "off")
    hass.states.async_set("binary_sensor.literal", "off")
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(_config())
    await async_setup_filter_documents(hass)
    await async_setup_filter_admin(hass)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    async with asyncio.timeout(5):
        while True:
            document = await service.async_get_document("lovelace")
            if document is not None and document["analysis_available"]:
                break
            await asyncio.sleep(0.01)
    return await hass_ws_client(hass)


async def test_actual_get_and_acknowledgement_are_stable_grouped_and_attributed(
    hass: HomeAssistant, finding_admin: Any, hass_admin_user: Any
) -> None:
    """Two source instances share type/view acknowledgement without adding IDs."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    current = await _get(finding_admin)
    broad = _broad(current)
    assert len(broad) == 2 and len({row["id"] for row in broad}) == 2
    assert all(len(row["id"]) == 64 for row in broad)
    assert all(not row["acknowledged"] and not row["accepted"] for row in broad)
    assert all(len(row["acceptance_confirmation"]) == 64 for row in broad)
    result = await _success(
        finding_admin, "set_finding", **_payload(current, broad[0], "acknowledge")
    )
    assert result["stored"] is True and result["serving"] is False
    assert result["changed"] is True
    assert result["edit_revision"] == before["edit_revision"] + 1
    assert result["revision"] == before["revision"]
    acknowledged = await _get(finding_admin)
    assert all(row["acknowledged"] for row in _broad(acknowledged))
    assert not any(row["accepted"] for row in _broad(acknowledged))
    saved = await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace"), read_only=True
    ).async_load()
    assert saved == await service.async_get_document("lovelace")
    assert hass_admin_user.id in str(saved)
    # A no-op from the same group preserves the complete attributed snapshot.
    unchanged = await _success(
        finding_admin,
        "set_finding",
        **_payload(acknowledged, _broad(acknowledged)[1], "acknowledge"),
    )
    assert unchanged["changed"] is False
    assert await service.async_get_document("lovelace") == saved
    stale = await _request(
        finding_admin, "set_finding", **_payload(current, broad[0], "restore")
    )
    assert stale["error"]["code"] == "conflict"
    for field in (
        "static",
        "effective",
        "observed",
        "report_day",
        "audits",
        "seeded",
        "source_binding",
        "audit_generation",
    ):
        assert saved[field] == before[field]


async def test_actual_accept_and_restore_change_only_reviewed_static_membership(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """One reviewed selector joins static; restore conserves unrelated choices."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = await service.async_get_document("lovelace")
    current = await _get(finding_admin)
    selected = _broad(current)[0]
    refused = await _request(
        finding_admin, "set_finding", **_payload(current, selected, "accept")
    )
    assert refused["error"]["code"] == "acceptance_confirmation_required"
    result = await _success(
        finding_admin,
        "set_finding",
        **_payload(
            current,
            selected,
            "accept",
            acceptance_confirmation=selected["acceptance_confirmation"],
        ),
    )
    assert result["changed"] is True and result["revision"] == before["revision"] + 1
    accepted = await _get(finding_admin)
    states = await service.async_get_document("lovelace")
    assert len(states["static"]) == 252
    assert "binary_sensor.literal" in states["static"]
    assert sum(row["accepted"] for row in _broad(accepted)) == 1
    assert all(
        states[key] == before[key]
        for key in (
            "observed",
            "pins",
            "exclusions",
            "report_day",
            "audits",
            "seeded",
            "source_binding",
            "audit_generation",
        )
    )
    await _success(
        finding_admin, "set_finding", **_payload(accepted, selected, "acknowledge")
    )
    acknowledged = await _get(finding_admin)
    assert next(row for row in _broad(acknowledged) if row["id"] == selected["id"])[
        "accepted"
    ]
    await _success(
        finding_admin, "set_finding", **_payload(acknowledged, selected, "restore")
    )
    restored = await _get(finding_admin)
    assert not any(row["accepted"] or row["acknowledged"] for row in _broad(restored))
    restored_document = await service.async_get_document("lovelace")
    assert restored_document["static"] == before["static"]
    saved = await Store[dict[str, Any]](
        hass, 1, documents.storage_key("lovelace"), read_only=True
    ).async_load()
    assert saved == restored_document
    service.async_stop()
    replacement = documents.EntityFilterDocuments(hass)
    await replacement.async_load()
    assert await replacement.async_get_document("lovelace") == {
        **restored_document,
        "analysis_available": False,
    }
    replacement.async_stop()


@pytest.mark.parametrize(
    "changes",
    [
        {"finding_id": "short"},
        {"action": "publish"},
        {"edit_revision": True},
        {"edit_revision": -1},
        {"acceptance_confirmation": "not-a-token"},
        {"actor_id": "forged-admin"},
        {"entities": ["sensor.forged"]},
    ],
)
async def test_finding_wire_schema_rejects_forged_or_malformed_actions_before_work(
    hass: HomeAssistant, finding_admin: Any, changes: dict[str, Any]
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    before = copy.deepcopy(service.documents)
    response = await _request(
        finding_admin,
        "set_finding",
        **(_payload(current, _broad(current)[0], "acknowledge") | changes),
    )
    assert response["error"]["code"] == "invalid_format"
    assert service.documents == before


async def test_readonly_user_cannot_acknowledge_findings(
    hass: HomeAssistant,
    finding_admin: Any,
    hass_ws_client: WsFactory,
    hass_read_only_access_token: str,
) -> None:
    current = await _get(finding_admin)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    before = copy.deepcopy(service.documents)
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _request(
        readonly, "set_finding", **_payload(current, _broad(current)[0], "acknowledge")
    )
    assert response["error"]["code"] == "unauthorized"
    assert service.documents == before


async def test_revocation_during_owner_wait_never_commits_a_finding_choice(
    hass: HomeAssistant, finding_admin: Any, hass_admin_user: Any
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    before = copy.deepcopy(service.documents)
    await service.lock.acquire()
    try:
        await finding_admin.send_json_auto_id(
            {
                "type": _PREFIX + "set_finding",
                **_payload(current, _broad(current)[0], "acknowledge"),
            }
        )
        await finding_admin.send_json_auto_id({"type": "ping"})
        assert (await finding_admin.receive_json())["type"] == "pong"
        await hass.auth.async_update_user(
            hass_admin_user, group_ids=[GROUP_ID_READ_ONLY]
        )
    finally:
        service.lock.release()
    response = await finding_admin.receive_json()
    assert response["error"]["code"] == "unauthorized"
    assert service.documents == before


async def test_confirmed_finding_choice_invalidates_existing_subscription(
    finding_admin: Any, hass: HomeAssistant, hass_ws_client: WsFactory
) -> None:
    listener = await hass_ws_client(hass)
    admitted = await _success(listener, "subscribe")
    assert admitted == {"read_only": True, "serving": False}
    assert (await listener.receive_json())["event"] == {"type": "invalidate"}
    current = await _get(finding_admin)
    await _success(
        finding_admin,
        "set_finding",
        **_payload(current, _broad(current)[0], "acknowledge"),
    )
    async with asyncio.timeout(5):
        assert (await listener.receive_json())["event"] == {"type": "invalidate"}


async def test_source_change_preserves_group_ack_but_never_reuses_selector_approval(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """A new saved source keeps type/view review and requires a new accept proof."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    selected = _broad(current)[0]
    old_token = selected["acceptance_confirmation"]
    await _success(
        finding_admin,
        "set_finding",
        **_payload(current, selected, "accept", acceptance_confirmation=old_token),
    )
    accepted = await _get(finding_admin)
    await _success(
        finding_admin, "set_finding", **_payload(accepted, selected, "acknowledge")
    )
    before = await service.async_get_document("lovelace")
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(_config(title="Saved replacement"))
    )
    await service.async_refresh()
    changed = await _get(finding_admin)
    changed_finding = next(
        row for row in _broad(changed) if row["id"] == selected["id"]
    )
    assert changed_finding["acknowledged"] is True
    assert changed_finding["accepted"] is False
    assert changed_finding["acceptance_stale"] is True
    assert changed_finding["acceptance_confirmation"] != old_token
    changed_document = await service.async_get_document("lovelace")
    assert changed_document["static"] == ["binary_sensor.literal"]
    assert changed_document["edit_revision"] == before["edit_revision"]
    refused = await _request(
        finding_admin,
        "set_finding",
        **_payload(
            changed, changed_finding, "accept", acceptance_confirmation=old_token
        ),
    )
    assert refused["error"]["code"] == "acceptance_confirmation_required"
    assert await service.async_get_document("lovelace") == changed_document


@pytest.mark.parametrize("case", ["unknown", "unsupported"])
async def test_unknown_or_unbounded_findings_cannot_be_accepted(
    hass: HomeAssistant, finding_admin: Any, case: str
) -> None:
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    selected = (
        {"id": "0" * 64}
        if case == "unknown"
        else next(
            row
            for row in current["findings"]["items"]
            if row["type"] != "broad_selector"
        )
    )
    before = await service.async_get_document("lovelace")
    refused = await _request(
        finding_admin,
        "set_finding",
        **_payload(current, selected, "accept", acceptance_confirmation="0" * 64),
    )
    assert refused["error"]["code"] == (
        "finding_not_found" if case == "unknown" else "finding_not_acceptable"
    )
    assert await service.async_get_document("lovelace") == before


async def test_removed_source_finding_remains_restorable_without_inheriting_static(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """An attributed inactive approval is discoverable until explicitly restored."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    selected = _broad(current)[0]
    assert selected["present"] is True
    await _success(
        finding_admin,
        "set_finding",
        **_payload(
            current,
            selected,
            "accept",
            acceptance_confirmation=selected["acceptance_confirmation"],
        ),
    )
    literal_source = {
        "views": [
            {
                "path": "room",
                "cards": [{"type": "entity", "entity": "binary_sensor.literal"}],
            }
        ]
    }
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(literal_source)
    await service.async_refresh()
    current = await _get(finding_admin)
    retained = next(
        row for row in current["findings"]["items"] if row["id"] == selected["id"]
    )
    assert retained["present"] is False
    assert retained["accepted"] is False and retained["acceptance_stale"] is True
    assert not retained.get("acceptance_confirmation")
    before = await service.async_get_document("lovelace")
    assert before["static"] == ["binary_sensor.literal"]
    result = await _success(
        finding_admin, "set_finding", **_payload(current, retained, "restore")
    )
    assert result["changed"] is True
    assert result["edit_revision"] == before["edit_revision"] + 1
    assert result["revision"] == before["revision"]
    restored = await _get(finding_admin)
    assert selected["id"] not in {row["id"] for row in restored["findings"]["items"]}
    assert (await service.async_get_document("lovelace"))["static"] == before["static"]


async def _sets(client: Any, **cards: int) -> dict[str, Any]:
    return await _success(
        client, "get", dashboard="lovelace", finding_sets=True, finding_cards=cards
    )


def _set(current: dict[str, Any], key: str) -> dict[str, Any] | None:
    return next(
        (row for row in current["finding_sets"]["sets"] if row["set"] == key), None
    )


def _set_payload(current: dict[str, Any], key: str, action: str) -> dict[str, Any]:
    return {
        "dashboard": "lovelace",
        "finding_set": key,
        "action": action,
        "incarnation": current["document"]["incarnation"],
        "edit_revision": current["document"]["edit_revision"],
    }


async def test_set_dismiss_covers_every_view_in_one_write_and_keeps_include_all(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """Dismiss acknowledges each (type, view) group; Show again keeps acceptances."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    config = _config()
    config["views"].append({**copy.deepcopy(config["views"][0]), "path": "second"})
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(config)
    await service.async_refresh()
    current = await _sets(finding_admin, broad=0)
    broad = _set(current, "broad")
    assert current["finding_sets"]["learned"] == 2
    assert broad is not None and broad["findings"] == 4
    assert broad["dismissed"] is False
    assert broad["cards_total"] == 4
    assert sorted(
        (card["view"], len(card["findings"])) for card in broad["cards"]["items"]
    ) == [
        ("room", 1),
        ("room", 1),
        ("second", 1),
        ("second", 1),
    ]
    selected = _broad(current)[0]
    await _success(
        finding_admin,
        "set_finding",
        **_payload(
            current,
            selected,
            "accept",
            acceptance_confirmation=selected["acceptance_confirmation"],
        ),
    )
    accepted = await _get(finding_admin)
    before = await service.async_get_document("lovelace")
    result = await _success(
        finding_admin,
        "set_finding_set",
        **_set_payload(accepted, "broad", "dismiss_set"),
    )
    assert result["changed"] is True and result["finding_set"] == "broad"
    assert result["edit_revision"] == before["edit_revision"] + 1
    dismissed = await _sets(finding_admin)
    assert _set(dismissed, "broad")["dismissed"] is True
    assert {
        row["view"]
        for row in (await service.async_get_document("lovelace"))[
            "finding_acknowledgements"
        ].values()
    } == {"room", "second"}
    assert sum(row["accepted"] for row in _broad(dismissed)) == 1
    shown = await _success(
        finding_admin, "set_finding_set", **_set_payload(dismissed, "broad", "show_set")
    )
    assert shown["changed"] is True
    again = await _sets(finding_admin)
    assert _set(again, "broad")["dismissed"] is False
    assert sum(row["accepted"] for row in _broad(again)) == 1
    assert len((await service.async_get_document("lovelace"))["static"]) == 252


async def test_set_actions_refuse_empty_sets_and_unknown_keys(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """A set with nothing in it changes nothing; learned is not a set."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    before = await service.async_get_document("lovelace")
    for key in ("dashboard", "template"):
        empty = await _request(
            finding_admin,
            "set_finding_set",
            **_set_payload(current, key, "dismiss_set"),
        )
        assert empty["error"]["code"] == "finding_not_found"
    empty = await _request(
        finding_admin,
        "set_finding_set",
        **_set_payload(current, "template", "dismiss_set"),
    )
    assert empty["error"]["code"] == "finding_not_found"
    malformed = await _request(
        finding_admin,
        "set_finding_set",
        **_set_payload(current, "learned", "dismiss_set"),
    )
    assert malformed["success"] is False
    assert await service.async_get_document("lovelace") == before


async def test_read_sends_sets_only_on_request_with_bounded_card_pages(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """Existing callers get no sets; a set's cards come one bounded page at a time."""
    plain = await _get(finding_admin)
    assert "finding_sets" not in plain
    summary = await _sets(finding_admin)
    broad = _set(summary, "broad")
    assert broad is not None and broad["cards"] is None and broad["cards_total"] == 2
    paged = _set(await _sets(finding_admin, broad=1), "broad")
    assert paged is not None and paged["cards"]["total"] == 2
    assert len(paged["cards"]["items"]) == 1 and paged["cards"]["next_offset"] is None
    refused = await _request(
        finding_admin,
        "get",
        dashboard="lovelace",
        finding_sets=True,
        finding_cards={"learned": 0},
    )
    assert refused["success"] is False


async def test_retained_acceptance_stays_listed_for_undo_after_its_card_goes(
    hass: HomeAssistant, finding_admin: Any
) -> None:
    """A removed source's approval is still a row in its set until restored."""
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    current = await _get(finding_admin)
    selected = _broad(current)[0]
    await _success(
        finding_admin,
        "set_finding",
        **_payload(
            current,
            selected,
            "accept",
            acceptance_confirmation=selected["acceptance_confirmation"],
        ),
    )
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save({"views": [{"path": "room", "cards": []}]})
    )
    await service.async_refresh()
    broad = _set(await _sets(finding_admin, broad=0), "broad")
    assert broad is not None and broad["findings"] == 0 and broad["dismissed"] is False
    rows = [row for card in broad["cards"]["items"] for row in card["findings"]]
    assert [(row["id"], row["present"], row["acceptance_stale"]) for row in rows] == [
        (selected["id"], False, True)
    ]
