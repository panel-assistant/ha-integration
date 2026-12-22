"""Profile follow-up review regressions through the administrator interface."""

# ruff: noqa: F811 -- shared fixtures are also test arguments.

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.runtime import DATA_PROFILES

from .test_device_profiles import (  # noqa: F401
    YAML,
    _ok,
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
from .test_profile_migration import _answer, _catalog, _ref, _summary


async def test_existing_incompatible_revision_cannot_report_successful_delivery(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    stock = next(
        profile
        for profile in (await _ok(admin, "list"))["profiles"]
        if profile["source"] == "stock"
    )

    async def catalog(event: Any) -> Any:
        return {
            "outcome": "applied",
            "result": {
                "catalog_revision": 7,
                "profiles": [
                    {
                        "ref": stock["ref"],
                        "origin": "bundled",
                        "compatible": False,
                        "issues": [
                            {
                                "severity": "error",
                                "path": "requires.drivers",
                                "message": "A required driver is unavailable.",
                            }
                        ],
                    }
                ],
            },
        }

    live.answers["profiles"] = catalog
    reply = await _request(admin, "deliver", entry_id=entry.entry_id, key=stock["key"])
    assert not reply["success"] or reply["result"]["outcome"] != "applied", reply
    assert [event["op"] for event in live.events] == ["profiles"]


async def test_malformed_saved_migration_receipt_is_readonly_and_preserved(
    hass: HomeAssistant, admin: Any
) -> None:
    malformed = {
        "generation": 8,
        "profiles": [YAML],
        "retained": [],
        "recovery": [],
        "assignments": [],
        "migrations": {"existing-panel": 1},
    }
    store = Store(hass, 1, "panel_assistant.device_profiles")
    await store.async_save(malformed)
    restored = ProfileLibrary(hass)
    await restored.async_load()
    hass.data[DOMAIN][DATA_PROFILES] = restored
    view = await _ok(admin, "list")
    assert view["storage_status"] == "unreadable", view
    assert view["writable"] is False
    reply = await _request(
        admin,
        "save",
        yaml=YAML + "# new revision\n",
        expected_generation=view["generation"],
    )
    assert not reply["success"], reply
    assert await store.async_load() == malformed


async def test_full_native_import_inventory_can_retain_critical_bundled_revision(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    view = await _ok(admin, "list")
    stock = next(p for p in view["profiles"] if p["source"] == "stock")
    original = (await _ok(admin, "get", key=stock["key"]))["profile"]
    summaries = []
    documents = {}
    for index in range(128):
        profile_id = f"owner-{index}"
        document = YAML.replace("owner-test", profile_id)
        reference = _ref(document, profile_id)
        summaries.append(_summary(document, ref=reference))
        documents[reference["revision"]] = document
    bundled = _summary(original["yaml"], ref=stock["ref"], origin="bundled")
    documents[stock["ref"]["revision"]] = original["yaml"]
    _answer(live, _catalog(*summaries, bundled, active=bundled), documents)
    migrated = await _ok(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=view["generation"],
    )
    assert migrated["migration"]["complete"] is True
    listed = await _ok(admin, "list")
    assert sum(p["source"] == "custom" for p in listed["profiles"]) == 128
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"] is True
    assert restored.get(stock["key"])["yaml"] == original["yaml"]
    assert all(
        event["op"] in {"profiles", "profiles.revision"} for event in live.events
    )


async def _assigned_delivery(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> tuple[int, str]:
    saved = await _save(admin)
    assigned = await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=saved["profile"]["key"],
        expected_generation=saved["generation"],
    )
    _answer(live, _catalog(), {})

    async def preview(event: Any) -> Any:
        return {
            "outcome": "applied",
            "result": {
                "compatible": True,
                "preview_token": "exact-byte-preview",
                "content_sha256": _ref()["revision"],
            },
        }

    async def imported(event: Any) -> Any:
        return {"outcome": "applied", "result": {"ok": True, "imported_ref": _ref()}}

    live.answers.update({"profiles.preview": preview, "profiles.import": imported})
    return assigned["generation"], saved["profile"]["key"]


async def test_bulk_assignment_change_preserves_prior_delivered_receipt(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    generation, _ = await _assigned_delivery(admin, entry, live)
    second = MockConfigEntry(domain=DOMAIN, title="Other panel")
    second.add_to_hass(hass)
    other = await hass_ws_client(hass)
    imported = live.answers["profiles.import"]

    async def changed_after_import(event: Any) -> Any:
        result = await imported(event)
        await _ok(
            other,
            "assign",
            scope="panel",
            target=entry.entry_id,
            key=None,
            expected_generation=generation,
        )
        return result

    live.answers["profiles.import"] = changed_after_import
    result = await _ok(
        admin,
        "reconcile",
        entry_ids=[entry.entry_id, second.entry_id],
        expected_generation=generation,
    )
    assert result["results"][0]["state"] == "delivered"
    assert result["results"][0]["ref"] == _ref()
    assert result["results"][1] == {
        "entry_id": second.entry_id,
        "state": "pending",
        "reason": "assignment_changed",
    }
    assert result["generation"] == generation + 1
    assert [event["op"] for event in live.events] == [
        "profiles",
        "profiles.preview",
        "profiles.import",
    ]


async def test_assignment_change_during_preview_stops_before_import(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    generation, _ = await _assigned_delivery(admin, entry, live)
    other = await hass_ws_client(hass)
    preview = live.answers["profiles.preview"]

    async def changed_during_preview(event: Any) -> Any:
        result = await preview(event)
        await _ok(
            other,
            "assign",
            scope="panel",
            target=entry.entry_id,
            key=None,
            expected_generation=generation,
        )
        return result

    live.answers["profiles.preview"] = changed_during_preview
    result = await _ok(
        admin,
        "reconcile",
        entry_ids=[entry.entry_id],
        expected_generation=generation,
    )
    assert result["results"] == [
        {
            "entry_id": entry.entry_id,
            "state": "pending",
            "reason": "assignment_changed",
        }
    ]
    assert [event["op"] for event in live.events] == ["profiles", "profiles.preview"]


async def test_explicit_generic_type_default_resolves_for_native_fallback(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    before = await _ok(admin, "list")
    generic = next(
        p
        for p in before["profiles"]
        if p["source"] == "stock" and p["ref"]["id"] == "generic"
    )
    await _ok(
        admin,
        "assign",
        scope="type",
        target="generic",
        key=generic["key"],
        expected_generation=before["generation"],
    )
    _answer(
        live,
        _catalog(
            {
                "ref": generic["ref"],
                "origin": "bundled",
                "schema": 2,
                "compatible": True,
                "matches_this_device": False,
            }
        ),
        {},
    )
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["state"] == "assigned", desired
    assert desired["assignment"]["target"] == "generic"
    assert desired["profile"]["ref"] == generic["ref"]
    assert all(event["op"] == "profiles" for event in live.events)


async def test_panel_override_resolves_ambiguous_types_with_one_type_default(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    before = await _ok(admin, "list")
    stocks = [
        p
        for p in before["profiles"]
        if p["source"] == "stock" and p["ref"]["id"] != "generic"
    ][:2]
    assigned = await _ok(
        admin,
        "assign",
        scope="type",
        target=stocks[0]["ref"]["id"],
        key=stocks[0]["key"],
        expected_generation=before["generation"],
    )
    _answer(
        live,
        _catalog(
            *[
                {
                    "ref": stock["ref"],
                    "origin": "bundled",
                    "schema": 2,
                    "compatible": True,
                    "matches_this_device": True,
                }
                for stock in stocks
            ]
        ),
        {},
    )
    unresolved = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert unresolved["state"] == "ambiguous", unresolved
    await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=stocks[1]["key"],
        expected_generation=assigned["generation"],
    )
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["state"] == "assigned", desired
    assert desired["assignment"]["scope"] == "panel"
    assert desired["profile"]["ref"] == stocks[1]["ref"]
    assert all(event["op"] == "profiles" for event in live.events)
