"""The document read carries recorder traffic, ranks it and can order by it."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import entity_filter_admin as admin_api
from tests.test_entity_filter_admin import _request, _success
from tests.test_entity_filter_admin import admin as admin
from tests.test_entity_filter_bulk_modes import _registered


def _figures(changes: int, size: int, *, recorded: bool = True) -> dict[str, Any]:
    return {
        "recorded": recorded,
        "changes_1h": changes,
        "changes_24h": changes * 10,
        "bytes_1h": changes * size,
        "bytes_24h": changes * size * 10,
    }


@pytest.fixture
def traffic(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stand in for the recorder reader; its own tests use a real recorder."""
    state: dict[str, Any] = {"available": True, "asked": [], "by_id": {}}

    async def volume(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, Any]:
        state["asked"].append(list(entity_ids))
        if not state["available"]:
            return {"available": False, "generated_at": None, "entities": {}}
        return {
            "available": True,
            "generated_at": "2026-11-16T10:00:00+00:00",
            "entities": {
                entity_id: state["by_id"].get(entity_id, _figures(0, 0))
                for entity_id in entity_ids
            },
        }

    monkeypatch.setattr(admin_api, "async_entity_volume", volume)
    return state


def _ids(reply: dict[str, Any]) -> list[str]:
    return [row["entity_id"] for row in reply["entities"]["items"]]


async def test_a_plain_read_asks_the_recorder_nothing(
    admin: Any, traffic: dict[str, Any]
) -> None:
    reply = await _success(admin, "get", dashboard="lovelace")

    assert traffic["asked"] == []
    assert "volume" not in reply
    assert all("volume" not in row for row in reply["entities"]["items"])


async def test_rows_carry_traffic_and_its_rank_without_moving_the_snapshot(
    admin: Any, traffic: dict[str, Any]
) -> None:
    plain = await _success(admin, "get", dashboard="lovelace")
    ids = _ids(plain)
    assert len(ids) >= 3
    quiet, busy, unrecorded = ids[0], ids[1], ids[2]
    traffic["by_id"] = {
        busy: _figures(50, 100),
        unrecorded: _figures(0, 0, recorded=False),
    }

    reply = await _success(admin, "get", dashboard="lovelace", volume=True)

    assert traffic["asked"] == [sorted(ids)]
    assert reply["volume"] == {
        "available": True,
        "generated_at": "2026-11-16T10:00:00+00:00",
    }
    rows = {row["entity_id"]: row["volume"] for row in reply["entities"]["items"]}
    recorded = len(ids) - 1
    assert rows[busy] == _figures(50, 100) | {
        f"{key}_rank": (recorded - 1) / recorded
        for key in ("changes_1h", "changes_24h", "bytes_1h", "bytes_24h")
    }
    assert rows[quiet]["changes_24h_rank"] == 0
    assert rows[unrecorded]["recorded"] is False
    assert rows[unrecorded]["bytes_24h_rank"] == 0
    # Traffic moves on its own clock and never invalidates a page fence.
    assert reply["snapshot"] == plain["snapshot"]
    traffic["by_id"][busy] = _figures(60, 100)
    again = await _success(
        admin, "get", dashboard="lovelace", volume=True, snapshot=plain["snapshot"]
    )
    assert again["entities"]["items"][1]["volume"]["changes_1h"] == 60


async def test_a_traffic_sort_orders_the_whole_document_before_paging(
    hass: HomeAssistant, admin: Any, traffic: dict[str, Any]
) -> None:
    current = await _success(admin, "get", dashboard="lovelace")
    pinned = await _request(
        admin,
        "set_mode",
        dashboard="lovelace",
        entity_id=_registered(hass, "extra")[0],
        mode="pinned",
        incarnation=current["document"]["incarnation"],
        edit_revision=current["document"]["edit_revision"],
    )
    assert pinned["success"] is True
    ids = _ids(await _success(admin, "get", dashboard="lovelace"))
    assert len(ids) >= 4
    # An idle recorded entity (ids[1]) sorts above the one the recorder leaves out.
    heavy, light, unrecorded = ids[-1], ids[0], ids[2]
    traffic["by_id"] = {
        heavy: _figures(90, 10),
        light: _figures(5, 1000),
        unrecorded: _figures(0, 0, recorded=False),
    }

    by_changes = await _success(
        admin, "get", dashboard="lovelace", sort="changes", descending=True, limit=2
    )
    assert _ids(by_changes) == [heavy, light]
    assert by_changes["entities"]["total"] == len(ids)
    assert "volume" not in by_changes
    assert all("volume" not in row for row in by_changes["entities"]["items"])

    by_bytes = _ids(
        await _success(
            admin, "get", dashboard="lovelace", sort="bytes", descending=True
        )
    )
    assert by_bytes[:2] == [light, heavy]
    assert by_bytes[-1] == unrecorded
    ascending = _ids(await _success(admin, "get", dashboard="lovelace", sort="bytes"))
    assert ascending == by_bytes[::-1]
    assert _ids(
        await _success(admin, "get", dashboard="lovelace", descending=True)
    ) == sorted(ids, reverse=True)


async def test_a_sorted_page_still_carries_its_static_review_tokens(
    admin: Any, traffic: dict[str, Any]
) -> None:
    plain = await _success(admin, "get", dashboard="lovelace")
    tokens = {
        row["entity_id"]: row["exclusion_confirmation"]
        for row in plain["entities"]["items"]
        if row["static"]
    }
    assert tokens
    last_static = sorted(tokens)[-1]
    traffic["by_id"] = {last_static: _figures(7, 7)}

    reply = await _success(
        admin, "get", dashboard="lovelace", sort="changes", descending=True, limit=1
    )

    assert reply["entities"]["items"][0]["entity_id"] == last_static
    assert (
        reply["entities"]["items"][0]["exclusion_confirmation"] == tokens[last_static]
    )
    assert tokens[last_static] is not None


async def test_without_a_recorder_the_read_says_so_and_keeps_id_order(
    admin: Any, traffic: dict[str, Any]
) -> None:
    traffic["available"] = False
    ids = _ids(await _success(admin, "get", dashboard="lovelace"))

    reply = await _success(
        admin, "get", dashboard="lovelace", volume=True, sort="bytes"
    )

    assert reply["volume"] == {"available": False, "generated_at": None}
    assert all("volume" not in row for row in reply["entities"]["items"])
    assert _ids(reply) == ids


async def test_an_unknown_sort_is_refused(admin: Any, traffic: dict[str, Any]) -> None:
    reply = await _request(admin, "get", dashboard="lovelace", sort="name")

    assert reply["success"] is False
    assert reply["error"]["code"] == "invalid_format"
