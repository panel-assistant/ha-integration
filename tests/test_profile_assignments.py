"""Central assignments remain inert until a live administrator delivers them."""

# ruff: noqa: F811 -- shared pytest fixtures are also arguments.

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.profile_convergence import (
    async_get_profile_convergence,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary

from .test_device_profiles import (  # noqa: F401
    YAML,
    _ok,
    _ref,
    _request,
    _save,
    admin,
    library,
)
from .test_embed import (  # noqa: F401
    SessionPanel,
    WsClientFactory,
    entry,
    live,
    panel,
    session_panels,
)


async def _assign(admin: Any, scope: str, target: str, key: str | None) -> Any:
    before = await _ok(admin, "list")
    return await _ok(
        admin,
        "assign",
        scope=scope,
        target=target,
        key=key,
        expected_generation=before["generation"],
    )


async def _stock(admin: Any) -> dict[str, Any]:
    view = await _ok(admin, "list")
    return next(
        p
        for p in view["profiles"]
        if p["source"] == "stock" and p["ref"]["id"] != "generic"
    )


def _catalog(*profiles: dict[str, Any]) -> dict[str, Any]:
    return {
        "catalog_revision": 7,
        "profiles": list(profiles),
        "selection": {"mode": "auto"},
        "active": None,
    }


def _summary(profile: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "ref": profile["ref"],
        "origin": "bundled",
        "compatible": True,
        "matches_this_device": True,
        **fields,
    }


def _answers(live: SessionPanel, catalog: dict[str, Any]) -> None:
    async def answer(event: Any) -> Any:
        return {"outcome": "applied", "result": catalog}

    live.answers["profiles"] = answer


async def test_type_and_panel_assignments_persist_without_panel_mutations(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    stock = await _stock(admin)
    saved = await _save(admin)
    await _assign(admin, "type", stock["ref"]["id"], stock["key"])
    view = await _assign(admin, "panel", entry.entry_id, saved["profile"]["key"])
    assert len(view["assignments"]) == 2
    assert not [
        e
        for e in live.events
        if e.get("op")
        in {"profiles.managed_apply", "profiles.import", "profiles.select"}
    ]
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["assignments"] == view["assignments"]
    _answers(live, _catalog(_summary(stock)))
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["assignment"]["scope"] == "panel"
    assert desired["profile"]["ref"] == _ref()
    await _assign(admin, "panel", entry.entry_id, None)
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["assignment"]["scope"] == "type"
    assert desired["profile"]["ref"] == stock["ref"]


async def test_view_marks_supplied_profiles_only_their_own_board_may_use(
    hass: HomeAssistant,
) -> None:
    """The panel app refuses these on other hardware, so no menu may offer them."""
    library = ProfileLibrary(hass)
    await library.async_load()
    marked = {
        p["ref"]["id"] for p in library.view()["profiles"] if p["own_board_only"]
    }
    assert {"nspanel-pro-gen2", "s9e", "zx-smt156"} <= marked
    assert not {"nspanel-pro", "generic"} & marked


async def test_assigned_stock_bytes_survive_supplied_catalogue_replacement(
    hass: HomeAssistant, admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    stock = await _stock(admin)
    original = (await _ok(admin, "get", key=stock["key"]))["profile"]
    await _assign(admin, "type", stock["ref"]["id"], stock["key"])
    monkeypatch.setattr(
        "custom_components.panel_assistant.profile_library._stock", lambda: []
    )
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.get(stock["key"])["yaml"] == original["yaml"]
    assert restored.view()["assignments"][0]["key"] == stock["key"]


async def test_stale_assignment_and_assigned_revision_delete_leave_state_intact(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry
) -> None:
    # Keep independent convergence observations out of this transaction check.
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    saved = await _save(admin)
    await _assign(admin, "panel", entry.entry_id, saved["profile"]["key"])
    await hass.async_block_till_done(wait_background_tasks=True)
    before = await _ok(admin, "list")
    stale = await _request(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=None,
        expected_generation=before["generation"] - 1,
    )
    assert stale["error"]["code"] == "profile_conflict"
    deleted = await _request(
        admin,
        "delete",
        key=saved["profile"]["key"],
        expected_generation=before["generation"],
    )
    assert not deleted["success"]
    assert await _ok(admin, "list") == before
    await _assign(admin, "panel", entry.entry_id, None)
    generation = (await _ok(admin, "list"))["generation"]
    after = await _ok(
        admin, "delete", key=saved["profile"]["key"], expected_generation=generation
    )
    assert not any(p["key"] == saved["profile"]["key"] for p in after["profiles"])


async def test_ambiguous_type_matches_do_not_deliver_or_select(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    stocks = [
        p for p in (await _ok(admin, "list"))["profiles"] if p["source"] == "stock"
    ][:2]
    for stock in stocks:
        await _assign(admin, "type", stock["ref"]["id"], stock["key"])
    _answers(live, _catalog(*[_summary(p) for p in stocks]))
    generation = (await _ok(admin, "list"))["generation"]
    reply = await _ok(
        admin, "reconcile", entry_ids=[entry.entry_id], expected_generation=generation
    )
    assert reply["results"][0]["state"] == "ambiguous"
    assert [e for e in live.events if e.get("op") == "profiles"]
    assert not [e for e in live.events if e.get("op", "").startswith("profiles.")]


async def test_existing_exact_bundled_assignment_is_observed_without_import(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    stock = await _stock(admin)
    await _assign(admin, "panel", entry.entry_id, stock["key"])
    _answers(live, _catalog(_summary(stock)))
    generation = (await _ok(admin, "list"))["generation"]
    reply = await _ok(
        admin, "reconcile", entry_ids=[entry.entry_id], expected_generation=generation
    )
    delivered = reply["results"][0]
    assert delivered["state"] == "delivered"
    assert delivered["origin"] == "bundled"
    assert delivered["existing"] is True
    assert [e for e in live.events if e.get("op") == "profiles"]
    assert not [e for e in live.events if e.get("op", "").startswith("profiles.")]


async def test_live_admin_delivery_uses_exact_saved_bytes_and_never_selects(
    admin: Any, hass_admin_user: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    saved = await _save(admin)
    await _assign(admin, "panel", entry.entry_id, saved["profile"]["key"])
    _answers(live, _catalog())

    async def preview(event: Any) -> Any:
        return {
            "outcome": "applied",
            "result": {
                "compatible": True,
                "preview_token": "exact",
                "content_sha256": _ref()["revision"],
            },
        }

    async def imported(event: Any) -> Any:
        return {"outcome": "applied", "result": {"ok": True, "imported_ref": _ref()}}

    live.answers.update({"profiles.preview": preview, "profiles.import": imported})
    generation = (await _ok(admin, "list"))["generation"]
    reply = await _ok(
        admin, "reconcile", entry_ids=[entry.entry_id], expected_generation=generation
    )
    assert reply["results"][0]["state"] == "delivered"
    assert [e for e in live.events if e.get("op") == "profiles"]
    events = [e for e in live.events if e.get("op", "").startswith("profiles.")]
    assert [e["op"] for e in events] == ["profiles.preview", "profiles.import"]
    assert events[-1]["args"]["body"] == YAML
    assert events[-1]["args"]["preview_token"] == "exact"
    assert all(e["origin"]["user"] == hass_admin_user.id for e in events)
    assert (await _ok(admin, "list"))["generation"] == generation


async def test_offline_assignment_remains_pending_without_background_authority(
    admin: Any, entry: MockConfigEntry
) -> None:
    saved = await _save(admin)
    await _assign(admin, "panel", entry.entry_id, saved["profile"]["key"])
    before = await _ok(admin, "list")
    reply = await _ok(
        admin,
        "reconcile",
        entry_ids=[entry.entry_id],
        expected_generation=before["generation"],
    )
    assert reply["results"] == [
        {"entry_id": entry.entry_id, "state": "pending", "reason": "offline"}
    ]
    assert await _ok(admin, "list") == before


async def test_unreadable_store_is_explicit_and_cannot_be_overwritten(
    hass: HomeAssistant,
) -> None:
    await Store(hass, 1, "panel_assistant.device_profiles").async_save(
        {"generation": 10, "profiles": ["broken"]}
    )
    restored = ProfileLibrary(hass)
    await restored.async_load()
    view = restored.view()
    assert view["storage_status"] == "unreadable"
    assert view["writable"] is False
    with pytest.raises(ValueError, match="could not be read"):
        await restored.async_save(YAML, 0)
    assert (await Store(hass, 1, "panel_assistant.device_profiles").async_load())[
        "generation"
    ] == 10


@pytest.mark.parametrize(
    "action",
    [
        "assign",
        "reconcile",
        "migrate",
        "migration",
        "delete",
        "recovery",
        "select_auto",
        "rollback",
        "panel_delete",
    ],
)
async def test_new_operations_require_administrator(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    library: None,
    action: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _request(client, action)
    assert reply["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    ("action", "op", "extra"),
    [
        ("select_auto", "profiles.select", {"auto": True}),
        ("rollback", "profiles.rollback", {}),
        ("panel_delete", "profiles.delete", {"ref": _ref()}),
    ],
)
async def test_recovery_mutations_need_confirmation_and_fresh_catalogue_cas(
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    action: str,
    op: str,
    extra: dict[str, Any],
) -> None:
    async def answer(event: Any) -> Any:
        return {"outcome": "applied", "result": {"ok": True}}

    live.answers[op] = answer
    refused = await _request(
        admin, action, entry_id=entry.entry_id, ref=_ref(), expected_catalog_revision=7
    )
    assert not refused["success"]
    assert not [e for e in live.events if e.get("op") == op]
    result = await _ok(
        admin,
        action,
        entry_id=entry.entry_id,
        ref=_ref(),
        expected_catalog_revision=7,
        confirm=True,
    )
    assert result["outcome"] == "applied"
    event = await live.event(op)
    assert event["args"]["expected_catalog_revision"] == 7
    assert event["args"]["confirm"] is True
    for key, value in extra.items():
        assert event["args"][key] == value


async def test_missing_library_data_never_overwrites_an_existing_store_file(
    hass: HomeAssistant,
) -> None:
    restored = ProfileLibrary(hass)
    path = Path(restored.store.path)

    def corrupt() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{broken json", encoding="utf-8")

    await hass.async_add_executor_job(corrupt)
    await restored.async_load()
    assert restored.view()["storage_status"] == "unreadable"
    with pytest.raises(ValueError, match="could not be read"):
        await restored.async_save(YAML, 0)

    def preserved() -> list[str]:
        copies = (
            [path]
            if path.exists()
            else list(path.parent.glob(path.name + ".corrupt.*"))
        )
        return [copy.read_text() for copy in copies]

    assert await hass.async_add_executor_job(preserved) == ["{broken json"]
