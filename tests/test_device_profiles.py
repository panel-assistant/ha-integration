"""Profiles stay byte-exact in HA and reach panels through the authenticated relay."""

# ruff: noqa: F811 -- imported pytest fixtures are also test arguments.

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components import panel_assistant
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_library import ProfileLibrary, _profile

from .test_device_profile_parity import PROFILES
from .test_embed import (  # noqa: F401 (shared native session fixtures)
    HELLO,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    entry,
    live,
    panel,
    session_panels,
)

FRONTEND_TEXT = json.loads(
    Path(panel_assistant.__file__)
    .with_name("frontend")
    .joinpath("src/translations/en.json")
    .read_text(encoding="utf-8")
)["profiles"]
YAML = (
    "# Retain comments, Unicode and line endings: café\r\n"
    "schema: 2\r\nid: owner-test\r\nversion: 1.0.0\r\n"
    "display_name: Owner panel\r\nmatch:\r\n  any: []\r\nhardware: {}\r\n"
)


async def test_bundled_profiles_match_restored_revisions(hass: HomeAssistant) -> None:
    """Discovery must see the same bytes and metadata as recovery for every file."""
    library = ProfileLibrary(hass)
    await library.async_load()

    def restored() -> list[dict[str, Any]]:
        return [
            _profile(path.read_bytes().decode("utf-8"), "stock")
            for path in sorted(PROFILES.glob("*.yaml"))
        ]

    assert library.discovery_documents() == await hass.async_add_executor_job(restored)


def _ref(document: str = YAML) -> dict[str, str]:
    return {
        "id": "owner-test",
        "revision": hashlib.sha256(document.encode()).hexdigest(),
    }


async def _request(client: Any, action: str, **fields: Any) -> dict[str, Any]:
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/profiles", "action": action, **fields}
    )
    return await client.receive_json()


async def _ok(client: Any, action: str, **fields: Any) -> dict[str, Any]:
    reply = await _request(client, action, **fields)
    assert reply["success"], reply
    return reply["result"]


@pytest.fixture
async def library(hass: HomeAssistant) -> None:
    from custom_components.panel_assistant.device_profiles import (
        async_setup_device_profiles,
    )

    assert await async_setup_component(hass, "http", {})
    await async_setup_device_profiles(hass)


@pytest.fixture
async def admin(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, library: None
) -> Any:
    return await hass_ws_client(hass)


async def _save(client: Any, document: str = YAML) -> dict[str, Any]:
    generation = (await _ok(client, "list"))["generation"]
    return await _ok(client, "save", yaml=document, expected_generation=generation)


@pytest.mark.parametrize(
    "action",
    [
        "list",
        "get",
        "save",
        "panel",
        "report",
        "capture",
        "preview",
        "schema",
        "validate",
        "deliver",
        "activate",
    ],
)
async def test_library_requires_administrator(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    library: None,
    action: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _request(client, action, yaml=YAML, expected_generation=0)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "unauthorized"


async def test_save_keeps_exact_bytes_and_old_revision(admin: Any) -> None:
    first = await _save(admin)
    assert first["profile"]["ref"] == _ref()
    assert first["profile"]["source"] == "custom"
    second_yaml = YAML + "# second immutable revision\r\n"
    second = await _save(admin, second_yaml)
    assert second["profile"]["ref"] == _ref(second_yaml)
    assert second["profile"]["key"] != first["profile"]["key"]
    for saved, document in ((first, YAML), (second, second_yaml)):
        found = await _ok(admin, "get", key=saved["profile"]["key"])
        assert found["profile"]["yaml"] == document


async def test_saving_stock_bytes_creates_custom_revision_without_replacing_stock(
    admin: Any,
) -> None:
    before = await _ok(admin, "list")
    stock = next(
        profile for profile in before["profiles"] if profile["source"] == "stock"
    )
    original = (await _ok(admin, "get", key=stock["key"]))["profile"]
    saved = await _save(admin, original["yaml"])
    assert saved["profile"]["source"] == "custom"
    assert saved["profile"]["ref"] == original["ref"]
    assert saved["profile"]["key"] != original["key"]
    assert (await _ok(admin, "get", key=stock["key"]))["profile"] == original


async def test_save_persists_before_reporting_success(
    hass: HomeAssistant, admin: Any
) -> None:
    saved = await _save(admin)
    stored = await Store(hass, 1, "panel_assistant.device_profiles").async_load()
    assert stored is not None
    # Verify persistence through a new instance, rather than the first library's cache.
    from custom_components.panel_assistant.device_profiles import ProfileLibrary

    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.generation == saved["generation"]
    found = restored.get(saved["profile"]["key"])
    assert found["yaml"] == YAML
    assert found["ref"] == _ref()


async def test_failed_storage_write_does_not_publish_revision(
    admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _ok(admin, "list")
    write = Store._async_write_data

    async def unavailable(self: Any, data: Any) -> None:
        if self.key == "panel_assistant.device_profiles":
            raise WriteError("disk unavailable")
        await write(self, data)

    # HA's test fixture replaces this write boundary with an in-memory store;
    # raise the same error its real filesystem writer raises, preserving the
    # production Store error handling and library readback.
    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", unavailable)
        reply = await _request(
            admin, "save", yaml=YAML, expected_generation=before["generation"]
        )
    assert not reply["success"], reply
    assert await _ok(admin, "list") == before


async def test_stale_save_does_not_change_library(admin: Any) -> None:
    before = await _ok(admin, "list")
    await _save(admin)
    after = await _ok(admin, "list")
    refused = await _request(
        admin, "save", yaml=YAML + "# stale\n", expected_generation=before["generation"]
    )
    assert not refused["success"], refused
    assert refused["error"]["code"] == "profile_conflict"
    assert await _ok(admin, "list") == after


async def test_concurrent_saves_admit_only_one_generation(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, admin: Any
) -> None:
    other = await hass_ws_client(hass)
    before = await _ok(admin, "list")
    replies = await asyncio.gather(
        _request(admin, "save", yaml=YAML, expected_generation=before["generation"]),
        _request(
            other,
            "save",
            yaml=YAML + "# competing browser\n",
            expected_generation=before["generation"],
        ),
    )
    assert sum(reply["success"] for reply in replies) == 1, replies
    loser = next(reply for reply in replies if not reply["success"])
    assert loser["error"]["code"] == "profile_conflict"
    after = await _ok(admin, "list")
    assert after["generation"] == before["generation"] + 1
    assert len(after["profiles"]) == len(before["profiles"]) + 1


@pytest.mark.parametrize(
    "document",
    [
        YAML + "id: duplicate\n",
        YAML + "extra: &anchor [one]\nother: *anchor\n",
        YAML + "---\nschema: 2\nid: another\n",
        YAML + "extra: " + "[" * 22 + "0" + "]" * 22 + "\n",
        YAML + "#" * (128 * 1024),
        YAML.replace("schema: 2", "schema: 1"),
        YAML.replace("id: owner-test", "id: owner..test"),
        YAML.replace("id: owner-test", "id: owner-test-"),
        YAML.replace("id: owner-test", "id: owner-test."),
    ],
    ids=[
        "duplicate-key",
        "alias",
        "multiple-documents",
        "depth",
        "size",
        "schema",
        "id-double-dot",
        "id-trailing-dash",
        "id-trailing-dot",
    ],
)
async def test_invalid_save_leaves_library_unchanged(admin: Any, document: str) -> None:
    before = await _ok(admin, "list")
    reply = await _request(
        admin, "save", yaml=document, expected_generation=before["generation"]
    )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_invalid"
    assert await _ok(admin, "list") == before


@pytest.mark.parametrize(
    ("document", "advice"),
    [
        ("", "cannot be empty"),
        ("# only a comment\n", "Paste the whole profile"),
        (YAML.replace("schema: 2\r\n", ""), 'the line "schema: 2"'),
        (YAML.replace("version: 1.0.0", "version: 1.0"), "in quotes"),
        (YAML.replace("version: 1.0.0", "version: 2026-11-01"), "in quotes"),
    ],
    ids=["empty", "not-a-profile", "no-schema", "number", "date"],
)
async def test_refused_save_says_what_to_correct(
    admin: Any, document: str, advice: str
) -> None:
    generation = (await _ok(admin, "list"))["generation"]
    reply = await _request(admin, "save", yaml=document, expected_generation=generation)
    assert reply["error"]["code"] == "profile_invalid"
    assert advice in reply["error"]["message"]


@pytest.mark.parametrize(
    ("documents", "extra"),
    [
        ([YAML + f"# revision {index}\n" for index in range(16)], YAML),
        (
            [YAML.replace("owner-test", f"owner-{index}") for index in range(128)],
            YAML,
        ),
        (
            [
                YAML.replace("owner-test", f"owner-{index}")
                + "#" * (127 * 1024 - len(YAML.encode()))
                for index in range(32)
            ],
            YAML + "#" * (127 * 1024 - len(YAML.encode()) + 1),
        ),
    ],
    ids=["per-id", "revision-count", "total-bytes"],
)
async def test_save_and_reload_above_former_library_limits(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    documents: list[str],
    extra: str,
) -> None:
    from custom_components.panel_assistant.device_profiles import (
        async_setup_device_profiles,
    )
    from custom_components.panel_assistant.runtime import DATA_PROFILES

    assert await async_setup_component(hass, "http", {})
    await Store(hass, 1, "panel_assistant.device_profiles").async_save(
        {"generation": 9, "profiles": documents}
    )
    await async_setup_device_profiles(hass)
    admin = await hass_ws_client(hass)
    saved = await _save(admin, extra)
    assert saved["generation"] == 10

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    after = await _ok(admin, "list")
    assert after["generation"] == 10
    assert after["writable"]
    custom = [item for item in after["profiles"] if item["source"] == "custom"]
    assert {item["ref"]["revision"] for item in custom} == {
        hashlib.sha256(document.encode()).hexdigest()
        for document in [*documents, extra]
    }
    found = await _ok(admin, "get", key=saved["profile"]["key"])
    assert found["profile"]["yaml"] == extra


async def test_stored_double_dot_profile_keeps_library_loadable(
    hass: HomeAssistant, hass_ws_client: WsClientFactory
) -> None:
    from custom_components.panel_assistant.device_profiles import (
        async_setup_device_profiles,
    )

    legacy = YAML.replace("id: owner-test", "id: legacy..profile")
    ordinary = YAML.replace("id: owner-test", "id: ordinary.profile")
    assert await async_setup_component(hass, "http", {})
    await Store(hass, 1, "panel_assistant.device_profiles").async_save(
        {"generation": 4, "profiles": [legacy, ordinary]}
    )
    await async_setup_device_profiles(hass)
    admin = await hass_ws_client(hass)
    listed = await _ok(admin, "list")
    assert listed["generation"] == 4
    assert listed["writable"]
    ids = {i["ref"]["id"] for i in listed["profiles"] if i["source"] == "custom"}
    assert ids == {"legacy..profile", "ordinary.profile"}
    saved = await _save(admin, YAML)
    assert saved["generation"] == 5


async def test_capture_and_delivery_use_real_user_origin_without_selecting(
    hass: HomeAssistant,
    admin: Any,
    hass_admin_user: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    async def export(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, YAML.encode())},
        }

    async def preview(event: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "preview_token": "one-use-byte-bound",
            "content_sha256": _ref()["revision"],
            "compatible": True,
            "summary": {"ref": _ref(), "matches_this_device": True},
            "issues": [],
        }
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(payload).encode())},
        }

    async def imported(event: dict[str, Any]) -> dict[str, Any]:
        payload = {"ok": True, "imported_ref": _ref()}
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(payload).encode())},
        }

    live.answers.update(
        {
            "profiles.revision": export,
            "profiles.preview": preview,
            "profiles.import": imported,
        }
    )
    generation = (await _ok(admin, "list"))["generation"]
    captured = await _ok(
        admin,
        "capture",
        entry_id=entry.entry_id,
        ref=_ref(),
        expected_generation=generation,
    )
    key = captured["profile"]["key"]
    assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML
    delivered = await _ok(admin, "deliver", entry_id=entry.entry_id, key=key)
    assert delivered["outcome"] == "applied", delivered
    events = [e for e in live.events if e.get("op", "").startswith("profiles")]
    assert [e["op"] for e in events] == [
        "profiles.revision",
        "profiles.preview",
        "profiles.import",
    ]
    assert events[1]["args"]["body"] == YAML
    assert events[2]["args"]["body"] == YAML
    assert events[2]["args"]["preview_token"] == "one-use-byte-bound"
    assert all(e["origin"]["user"] == hass_admin_user.id for e in events)
    assert len({e["origin"]["connection"] for e in events}) == 1


async def test_activation_passes_explicit_confirmation_and_catalog_cas(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    saved = await _save(admin)

    async def selected(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    live.answers["profiles.select"] = selected
    reply = await _ok(
        admin,
        "activate",
        entry_id=entry.entry_id,
        key=saved["profile"]["key"],
        expected_catalog_revision=7,
        confirm=True,
    )
    assert reply["outcome"] == "applied"
    event = await live.event("profiles.select")
    assert event["args"]["ref"] == _ref()
    assert event["args"]["confirm"] is True
    assert event["args"]["expected_catalog_revision"] == 7


async def test_activation_without_confirmation_never_reaches_panel(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    saved = await _save(admin)
    reply = await _request(
        admin,
        "activate",
        entry_id=entry.entry_id,
        key=saved["profile"]["key"],
        expected_catalog_revision=7,
        confirm=False,
    )
    assert not reply["success"], reply
    assert not [e for e in live.events if e.get("op") == "profiles.select"]


async def test_unknown_and_offline_panels_are_rejected_before_dispatch(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry
) -> None:
    foreign = MockConfigEntry(domain="other", title="Not a panel")
    foreign.add_to_hass(hass)
    unloaded = MockConfigEntry(domain=DOMAIN, title="Not loaded")
    unloaded.add_to_hass(hass)
    for entry_id in (
        "not-a-panel",
        foreign.entry_id,
        unloaded.entry_id,
        entry.entry_id,
    ):
        reply = await _request(admin, "panel", entry_id=entry_id)
        assert not reply["success"], reply
        assert reply["error"]["code"] == "profile_unavailable"


async def test_panel_catalog_preserves_selected_and_applied_distinction(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    catalog = {
        "catalog_revision": "after-select",
        "selection": {"mode": "pinned", "ref": _ref()},
        "active": {"ref": {"id": "generic", "revision": "a" * 64}},
        "activation": {"state": "pending", "desired": _ref()},
        "profiles": [],
    }

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(catalog).encode())},
        }

    live.answers["profiles"] = answer
    result = await _ok(admin, "panel", entry_id=entry.entry_id)
    assert result["catalog"] == catalog


@pytest.mark.parametrize("opt_in", [None, False, True])
async def test_panel_catalog_requests_match_evidence_only_with_explicit_opt_in(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, opt_in: bool | None
) -> None:
    expected_args = {"include_matched_rule": "1"} if opt_in else {}
    rule = {
        "priority": 4,
        "predicates": [
            {
                "field": "device",
                "op": "contains",
                "value": "panel",
                "actual": "nspanel_86p",
            }
        ],
    }
    row = {"ref": _ref(), "origin": "bundled", "matches_this_device": True}
    calls: list[dict[str, Any]] = []

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        args = {
            key: value for key, value in event["args"].items() if key != "blob_token"
        }
        calls.append(args)
        profile = (
            {**row, "matched_rule": rule}
            if args == {"include_matched_rule": "1"}
            else row
        )
        data = json.dumps({"catalog_revision": 7, "profiles": [profile]}).encode()
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, data)},
        }

    live.answers["profiles"] = answer
    fields = {} if opt_in is None else {"include_matched_rule": opt_in}
    result = await _ok(admin, "panel", entry_id=entry.entry_id, **fields)
    assert result["catalog"]["profiles"] == (
        [{**row, "matched_rule": rule}] if opt_in else [row]
    )
    desired = await _ok(admin, "desired", entry_id=entry.entry_id, **fields)
    assert desired["catalog"]["profiles"] == [row]
    assert calls == [expected_args, {}]


async def test_report_returns_only_the_panel_hardware_facts(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    facts = {
        "model": "Echo Show 5 (2nd Generation)",
        "device": "cronos",
        "product_version": "1.2",
        "lineage_device": "cronos",
        "system_device": "cronos",
    }
    report = {
        "generated_at_epoch_ms": 1,
        "facts": {**facts, "serial": "redacted"},
        "items": [],
        "issues": [],
    }

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(report).encode())},
        }

    live.answers["profiles.report"] = answer
    assert await _ok(admin, "report", entry_id=entry.entry_id) == {"facts": facts}

    # Older panels that do not report lineage_device / system_device still return
    # those keys as None alongside the base identity fields.
    base_facts = {"model": "NSPanel", "device": "nspanel_86p", "product_version": "1.2"}
    base_report = {
        "generated_at_epoch_ms": 2,
        "facts": base_facts,
        "items": [],
        "issues": [],
    }

    async def base_answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "blob": await live.upload(event, json.dumps(base_report).encode())
            },
        }

    live.answers["profiles.report"] = base_answer
    assert await _ok(admin, "report", entry_id=entry.entry_id) == {
        "facts": {**base_facts, "lineage_device": None, "system_device": None}
    }

    # The app answers its 404 passive-report-unavailable, and an older app the
    # unknown op, alike (OpRoutes.manageReplyFor).
    async def unavailable(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "refused", "code": "unknown_command", "status": 404}

    live.answers["profiles.report"] = unavailable
    assert await _ok(admin, "report", entry_id=entry.entry_id) == {"facts": None}


async def test_malformed_json_catalog_blob_is_rejected(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, b'{"broken":')},
        }

    live.answers["profiles"] = answer
    reply = await _request(admin, "panel", entry_id=entry.entry_id)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_unavailable"


async def test_refused_preview_prevents_delivery(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    saved = await _save(admin)

    async def refuse(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "refused", "code": "not_commandable"}

    live.answers["profiles.preview"] = refuse
    result = await _ok(
        admin, "deliver", entry_id=entry.entry_id, key=saved["profile"]["key"]
    )
    assert result["outcome"] == "refused"
    assert result["code"] == "not_commandable"
    assert not [e for e in live.events if e.get("op") == "profiles.import"]


async def test_preview_for_different_bytes_prevents_delivery(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    saved = await _save(admin)

    async def wrong_bytes(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "preview_token": "token-for-other-bytes",
                "compatible": True,
                "content_sha256": "e" * 64,
            },
        }

    live.answers["profiles.preview"] = wrong_bytes
    result = await _ok(
        admin, "deliver", entry_id=entry.entry_id, key=saved["profile"]["key"]
    )
    assert result["outcome"] != "applied", result
    assert not [e for e in live.events if e.get("op") == "profiles.import"]


async def test_capture_rejects_bytes_that_do_not_match_requested_revision(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    async def wrong_revision(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "blob": await live.upload(event, (YAML + "# changed\n").encode())
            },
        }

    live.answers["profiles.revision"] = wrong_revision
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "capture",
        entry_id=entry.entry_id,
        ref=_ref(),
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert await _ok(admin, "list") == before


@pytest.mark.parametrize(
    "import_result",
    [
        {"ok": True, "imported_ref": {"id": "owner-test", "revision": "f" * 64}},
        {"ok": True},
        {"ok": False},
        "malformed",
    ],
    ids=["wrong-revision", "missing-ref", "not-ok", "malformed"],
)
async def test_delivery_does_not_report_success_without_exact_import_acknowledgement(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, import_result: Any
) -> None:
    saved = await _save(admin)

    async def preview(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "preview_token": "one-use-token",
                "content_sha256": _ref()["revision"],
                "compatible": True,
                "summary": {"ref": _ref(), "matches_this_device": True},
                "issues": [],
            },
        }

    async def wrong_import(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": import_result}

    live.answers.update({"profiles.preview": preview, "profiles.import": wrong_import})
    reply = await _request(
        admin, "deliver", entry_id=entry.entry_id, key=saved["profile"]["key"]
    )
    assert not reply["success"] or reply["result"]["outcome"] != "applied", reply
    assert not [e for e in live.events if e.get("op") == "profiles.select"]


async def test_schema_relays_the_panel_field_list(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    schema = {
        "schema": 2,
        "max_bytes": 131072,
        "fields": [
            {
                "path": "display_name",
                "type": "string",
                "required": True,
                "enum_values": [],
                "description": "Name shown to people.",
            }
        ],
    }

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(schema).encode())},
        }

    live.answers["profiles.schema"] = answer
    assert await _ok(admin, "schema", entry_id=entry.entry_id) == schema
    sent = [e["args"] for e in live.events if e.get("op") == "profiles.schema"]
    assert [set(args) - {"blob_token"} for args in sent] == [set()]


async def test_schema_refused_by_panel_is_unavailable(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    async def refuse(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "refused", "code": "not_commandable"}

    live.answers["profiles.schema"] = refuse
    reply = await _request(admin, "schema", entry_id=entry.entry_id)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_unavailable"


async def test_validate_previews_unsaved_text_without_saving(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    draft = YAML + "unknown_key: 1\r\n"
    preview = {
        "preview_token": None,
        "compatible": False,
        "issues": [
            {"severity": "error", "path": "unknown_key", "message": "Unknown field."}
        ],
    }

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, json.dumps(preview).encode())},
        }

    live.answers["profiles.preview"] = answer
    before = await _ok(admin, "list")
    result = await _ok(admin, "validate", entry_id=entry.entry_id, yaml=draft)
    assert result == {"outcome": "applied", "result": preview}
    sent = [e["args"] for e in live.events if e.get("op") == "profiles.preview"]
    assert [args["body"] for args in sent] == [draft]
    assert await _ok(admin, "list") == before


async def test_validate_returns_a_refused_frame(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    async def refuse(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "refused", "code": "not_commandable"}

    live.answers["profiles.preview"] = refuse
    result = await _ok(admin, "validate", entry_id=entry.entry_id, yaml=YAML)
    assert result == {"outcome": "refused", "code": "not_commandable"}


@pytest.mark.parametrize("document", ["", "#" * (128 * 1024 + 1)])
async def test_validate_bounds_text_before_relaying(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, document: str
) -> None:
    reply = await _request(admin, "validate", entry_id=entry.entry_id, yaml=document)
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_invalid"
    assert not [e for e in live.events if e.get("op") == "profiles.preview"]


@pytest.mark.parametrize(
    ("action", "op", "extra"),
    [
        ("select_auto", "profiles.select", {"auto": True}),
        ("rollback", "profiles.rollback", {}),
    ],
)
async def test_recovery_refuses_a_central_override_and_preserves_catalog_cas(
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    action: str,
    op: str,
    extra: dict[str, Any],
) -> None:
    saved = await _save(admin)
    catalog = {
        "catalog_revision": 7,
        "profiles": [
            {
                "ref": _ref(),
                "origin": "bundled",
                "compatible": True,
                "matches_this_device": True,
            }
        ],
        "selection": {"mode": "pinned", "ref": _ref(YAML + "# other")},
        "automatic_ref": _ref(),
        "rollback_ref": _ref(),
        "rollback_auto": False,
        "active": None,
        "activation": {"state": "active"},
    }

    async def read_catalog(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def recover(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    live.answers["profiles"] = read_catalog
    live.answers[op] = recover
    fields = {
        "entry_id": entry.entry_id,
        "expected_catalog_revision": 7,
        "confirm": True,
    }
    assigned = await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=saved["profile"]["key"],
        expected_generation=saved["generation"],
    )
    blocked = await _request(
        admin, action, **fields, expected_generation=assigned["generation"]
    )
    assert blocked["success"] is False
    # The refusal and the page's own note about it are one sentence.
    assert blocked["error"]["message"] == FRONTEND_TEXT["centralRecoveryManaged"]
    assert not [event for event in live.events if event.get("op") == op]

    cleared = await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        expected_generation=assigned["generation"],
    )
    stale_assignment = await _request(
        admin, action, **fields, expected_generation=assigned["generation"]
    )
    assert stale_assignment["error"]["code"] == "profile_conflict"
    catalog["catalog_revision"] = 8
    stale_catalog = await _request(
        admin, action, **fields, expected_generation=cleared["generation"]
    )
    assert stale_catalog["error"]["code"] == "profile_conflict"
    assert not [event for event in live.events if event.get("op") == op]

    result = await _ok(
        admin,
        action,
        **{**fields, "expected_catalog_revision": 8},
        expected_generation=cleared["generation"],
    )
    assert result["result"]["ok"] is True
    event = await live.event(op)
    assert event["args"]["expected_catalog_revision"] == 8
    assert event["args"]["confirm"] is True
    assert {key: event["args"][key] for key in extra} == extra


@pytest.mark.parametrize(
    ("managed", "advertises_auto", "generic_revisions", "blocked"),
    [
        pytest.param(True, True, "native", False, id="managed-native-only"),
        pytest.param(False, True, "native", False, id="legacy-native-only"),
        pytest.param(False, False, "native", False, id="legacy-catalogue"),
        pytest.param(True, True, "both", True, id="managed-can-replace"),
        pytest.param(True, True, "supplied", False, id="same-bytes"),
    ],
)
async def test_generic_auto_recovery_respects_convergence_eligibility(
    admin: Any,
    entry: MockConfigEntry,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    managed: bool,
    advertises_auto: bool,
    generic_revisions: str,
    blocked: bool,
) -> None:
    hello = {**HELLO, "managed_profiles": {"version": 1}} if managed else HELLO
    live = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        hello,
    )
    listing = await _ok(admin, "list")
    supplied = next(
        profile["ref"]
        for profile in listing["profiles"]
        if profile["ref"]["id"] == "generic"
    )
    automatic = (
        supplied
        if generic_revisions == "supplied"
        else {
            **supplied,
            "revision": "3" * 64,
        }
    )
    imported = {
        "ref": _ref(),
        "origin": "imported",
        "compatible": True,
        "matches_this_device": True,
    }
    generic_profiles = [
        {"ref": ref, "origin": "bundled", "compatible": True}
        for ref in (
            (automatic, supplied) if generic_revisions == "both" else (automatic,)
        )
    ]
    catalog = {
        "catalog_revision": 7,
        "profiles": [*generic_profiles, imported],
        "selection": {"mode": "pinned", "ref": imported["ref"]},
        "rollback_ref": None,
        "rollback_auto": True,
        "active": imported,
        "activation": {"state": "active"},
    }
    if advertises_auto:
        catalog["automatic_ref"] = automatic

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def recover(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    live.answers.update(
        {"profiles": inspect, "profiles.select": recover, "profiles.rollback": recover}
    )
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["state"] == "unassigned"
    assert desired["recovery"] == {
        "select_auto": not blocked,
        "rollback": not blocked,
        "managed": blocked,
    }
    for action, op in (
        ("select_auto", "profiles.select"),
        ("rollback", "profiles.rollback"),
    ):
        reply = await _request(
            admin,
            action,
            entry_id=entry.entry_id,
            expected_catalog_revision=7,
            expected_generation=listing["generation"],
            confirm=True,
        )
        if blocked:
            assert reply["error"]["code"] == "profile_invalid"
            assert not [event for event in live.events if event.get("op") == op]
            continue
        assert reply["result"]["result"]["restart_required"] is True
        event = await live.event(op)
        expected = {"expected_catalog_revision": 7, "confirm": True}
        if action == "select_auto":
            expected["auto"] = True
        assert {
            key: value for key, value in event["args"].items() if key != "blob_token"
        } == expected


@pytest.mark.parametrize(
    "legacy", [False, True], ids=["managed-session", "legacy-session"]
)
@pytest.mark.parametrize(
    "rollback_auto", [True, False], ids=["auto-rollback", "pinned-rollback"]
)
async def test_recovery_for_overlapping_unassigned_panel(
    admin: Any,
    entry: MockConfigEntry,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    legacy: bool,
    rollback_auto: bool,
) -> None:
    hello = HELLO if legacy else {**HELLO, "managed_profiles": {"version": 1}}
    live = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        hello,
    )
    listing = await _ok(admin, "list")
    gen2 = "meta-portal-10-gen2"
    stock = {
        profile["ref"]["id"]: profile["ref"]
        for profile in listing["profiles"]
        if profile["source"] == "stock"
    }
    native_ref = {**stock[gen2], "revision": "3" * 64} if legacy else stock[gen2]
    imported = {
        "ref": _ref(),
        "origin": "imported",
        "compatible": True,
        "matches_this_device": True,
    }
    last_good = {**imported, "ref": _ref(YAML + "# last known good")}
    catalog = {
        "catalog_revision": 7,
        "profiles": [
            {
                "ref": ref,
                "origin": "bundled",
                "compatible": True,
                "matches_this_device": True,
            }
            for ref in (stock["meta-portal"], native_ref)
        ]
        + [imported, last_good],
        "selection": {"mode": "pinned", "ref": imported["ref"]},
        "rollback_ref": None if rollback_auto else last_good["ref"],
        "rollback_auto": rollback_auto,
        "active": imported,
        "activation": {"state": "active"},
    }
    if not legacy:
        catalog["automatic_ref"] = native_ref

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def recover(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    live.answers.update(
        {"profiles": inspect, "profiles.select": recover, "profiles.rollback": recover}
    )
    operations = {"select_auto": "profiles.select", "rollback": "profiles.rollback"}
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["state"] == "ambiguous"
    assert desired["recovery"] == {
        "select_auto": True,
        "rollback": True,
        "managed": False,
    }
    fields = {
        "entry_id": entry.entry_id,
        "expected_catalog_revision": 7,
        "confirm": True,
    }
    for action, op in operations.items():
        result = await _ok(
            admin, action, **fields, expected_generation=listing["generation"]
        )
        assert result["result"]["ok"] is True
        event = await live.event(op)
        assert event["args"]["expected_catalog_revision"] == 7
        assert event["args"]["confirm"] is True
        if action == "select_auto":
            assert event["args"]["auto"] is True
            assert "ref" not in event["args"]

    catalog["automatic_ref"] = None
    unavailable = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert unavailable["recovery"] == {
        "select_auto": False,
        "rollback": not rollback_auto,
        "managed": False,
    }
    if legacy:
        del catalog["automatic_ref"]
    else:
        catalog["automatic_ref"] = native_ref

    retained_pin_case = not legacy and not rollback_auto
    if retained_pin_case:
        library = await async_get_profile_library(hass)
        native_auto = next(p for p in catalog["profiles"] if p["ref"] == native_ref)
        observation = {**catalog, "selection": {"mode": "auto"}, "active": native_auto}
        intent = await library.async_follow_intent(entry.entry_id, observation)
        assert intent is not None and intent["ref"] == native_ref
        desired = await _ok(admin, "desired", entry_id=entry.entry_id)
        assert desired["convergence"]["desired_ref"] == native_ref
        assert desired["recovery"] == {
            "select_auto": True,
            "rollback": True,
            "managed": False,
        }
        result = await _ok(
            admin, "rollback", **fields, expected_generation=listing["generation"]
        )
        assert result["result"]["restart_required"] is True
        post_rollback = {
            **catalog,
            "catalog_revision": 8,
            "selection": {"mode": "pinned", "ref": last_good["ref"]},
            "active": last_good,
        }
        assert await library.async_follow_intent(entry.entry_id, post_rollback) is None

    saved = await _save(admin)
    assigned = await _ok(
        admin,
        "assign",
        scope="type",
        target=gen2,
        key=saved["profile"]["key"],
        expected_generation=saved["generation"],
    )
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["recovery"] == {
        "select_auto": False,
        "rollback": False,
        "managed": True,
    }
    for action, op in operations.items():
        refused = await _request(
            admin, action, **fields, expected_generation=assigned["generation"]
        )
        assert refused["error"]["code"] == "profile_invalid"
        expected_count = 2 if retained_pin_case and action == "rollback" else 1
        assert sum(event.get("op") == op for event in live.events) == expected_count


@pytest.mark.parametrize(
    "supplied_present", [False, True], ids=["native-generic-only", "supplied-present"]
)
async def test_pinned_rollback_checks_retained_generic_eligibility(
    admin: Any,
    entry: MockConfigEntry,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    supplied_present: bool,
) -> None:
    live = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
        {**HELLO, "managed_profiles": {"version": 1}},
    )
    listing = await _ok(admin, "list")
    supplied_ref = next(
        profile["ref"]
        for profile in listing["profiles"]
        if profile["ref"]["id"] == "generic"
    )
    supplied = {"ref": supplied_ref, "origin": "bundled", "compatible": True}
    library = await async_get_profile_library(hass)
    activation = {"state": "active"}
    intent = await library.async_follow_intent(
        entry.entry_id,
        {
            "catalog_revision": 6,
            "profiles": [supplied],
            "selection": {"mode": "auto"},
            "automatic_ref": supplied_ref,
            "active": supplied,
            "activation": activation,
        },
    )
    assert intent is not None and intent["ref"] == supplied_ref

    automatic = {**supplied, "ref": {**supplied_ref, "revision": "3" * 64}}
    current = {
        "ref": _ref(),
        "origin": "imported",
        "compatible": True,
        "matches_this_device": True,
    }
    last_good = {**current, "ref": _ref(YAML + "# proven")}
    profiles = [automatic, current, last_good]
    if supplied_present:
        profiles.append(supplied)
    catalog = {
        "catalog_revision": 7,
        "profiles": profiles,
        "selection": {"mode": "pinned", "ref": current["ref"]},
        "automatic_ref": automatic["ref"],
        "rollback_ref": last_good["ref"],
        "rollback_auto": False,
        "active": current,
        "activation": activation,
    }

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def recover(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    live.answers.update({"profiles": inspect, "profiles.rollback": recover})
    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    assert desired["state"] == "unassigned"
    assert desired["convergence"]["desired_ref"] == supplied_ref
    assert desired["recovery"]["rollback"] is True
    result = await _ok(
        admin,
        "rollback",
        entry_id=entry.entry_id,
        expected_catalog_revision=7,
        expected_generation=listing["generation"],
        confirm=True,
    )
    assert result["result"]["restart_required"] is True
    event = await live.event("profiles.rollback")
    assert {
        key: value for key, value in event["args"].items() if key != "blob_token"
    } == {"expected_catalog_revision": 7, "confirm": True}
    post_rollback = {
        **catalog,
        "catalog_revision": 8,
        "selection": {"mode": "pinned", "ref": last_good["ref"]},
        "active": last_good,
    }
    assert await library.async_follow_intent(entry.entry_id, post_rollback) is None


@pytest.mark.parametrize(
    "target",
    [
        "matching-bytes",
        "retained-stock",
        "different-bytes",
        "all-possible-overrides",
        "newer-native-with-retained-stock",
        "explicit-null",
        "known-override",
        "central-assignment",
        "session-replacement",
    ],
)
async def test_managed_v1_recovery_without_native_auto_ref(
    admin: Any,
    entry: MockConfigEntry,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    target: str,
) -> None:
    connect_args = (
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
    )
    managed_hello = {
        **HELLO,
        "app": {"version": "1.1.0", "version_code": 93280},
        "managed_profiles": {"version": 1},
    }
    swapping = target == "session-replacement"
    live = await _connect_panel(*connect_args, HELLO if swapping else managed_hello)
    listing = await _ok(admin, "list")
    supplied_ref = next(
        profile["ref"]
        for profile in listing["profiles"]
        if profile["ref"]["id"] == "meta-portal-10-gen2"
    )
    current = {
        "ref": supplied_ref,
        "content_version": "1.0.5",
        "origin": "bundled",
        "compatible": True,
        "matches_this_device": True,
    }
    # Portal Gen2 stock bytes before the v2697 panel's bundled revision.
    older_revision = "b844441c8420647cae370b1e107c721eb1e99ca6dfc27ee0faa026775d44bd6b"
    old = {
        **current,
        "content_version": "1.0.3",
        "ref": {**supplied_ref, "revision": older_revision},
    }
    newer = {
        **current,
        "content_version": "1.0.6",
        "ref": {**supplied_ref, "revision": "4" * 64},
    }
    bundled = [current]
    if target in {
        "retained-stock",
        "known-override",
        "central-assignment",
        "session-replacement",
    }:
        bundled.append(old)
    elif target == "newer-native-with-retained-stock":
        bundled.append(newer)
    elif target == "different-bytes":
        bundled = [old]
    elif target == "all-possible-overrides":
        bundled = [old, newer]
    imported = {
        "ref": _ref(),
        "origin": "imported",
        "compatible": True,
        "matches_this_device": True,
    }
    catalog = {
        "catalog_revision": 7,
        "profiles": [*bundled, imported],
        "selection": {"mode": "pinned", "ref": imported["ref"]},
        "rollback_ref": None,
        "rollback_auto": True,
        "active": imported,
        "activation": {"state": "active"},
    }
    if target == "explicit-null":
        catalog["automatic_ref"] = None
    elif target == "known-override":
        catalog["automatic_ref"] = old["ref"]

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def recover(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"ok": True, "restart_required": True}}

    answers = {
        "profiles": inspect,
        "profiles.select": recover,
        "profiles.rollback": recover,
    }
    live.answers.update(answers)
    generation = listing["generation"]
    if target == "central-assignment":
        saved = await _save(admin)
        assigned = await _ok(
            admin,
            "assign",
            scope="panel",
            target=entry.entry_id,
            key=saved["profile"]["key"],
            expected_generation=saved["generation"],
        )
        generation = assigned["generation"]

    operations = (("select_auto", "profiles.select"), ("rollback", "profiles.rollback"))
    fields = {
        "entry_id": entry.entry_id,
        "expected_catalog_revision": 7,
        "expected_generation": generation,
        "confirm": True,
    }
    if swapping:
        before = await _ok(admin, "desired", entry_id=entry.entry_id)
        assert before["recovery"] == {
            "select_auto": True,
            "rollback": True,
            "managed": False,
        }
        assert (
            before["catalog"]["catalog_revision"] == fields["expected_catalog_revision"]
        )
        assert before["generation"] == fields["expected_generation"]
        replacement = await _connect_panel(*connect_args, managed_hello)
        assert replacement.token != live.token
        live = replacement
        live.answers.update(answers)
        for action, op in operations:
            for acknowledgement in ({}, {"acknowledge_automatic_uncertainty": False}):
                reply = await _request(admin, action, **fields, **acknowledgement)
                assert reply["success"] is False
                assert reply["error"]["code"] == "profile_conflict"
                assert not [event for event in live.events if event.get("op") == op]

    desired = await _ok(admin, "desired", entry_id=entry.entry_id)
    # A newer bundled revision on Auto is left alone, so it never overrides.
    uncertain = target in {
        "retained-stock",
        "all-possible-overrides",
        "session-replacement",
    }
    available = (
        target in {"matching-bytes", "newer-native-with-retained-stock"} or uncertain
    )
    expected_recovery = {
        "select_auto": available,
        "rollback": available,
        "managed": not available and target != "explicit-null",
    }
    if uncertain:
        expected_recovery["automatic_uncertain"] = True
    assert desired["recovery"] == expected_recovery
    acknowledgement = {"acknowledge_automatic_uncertainty": True} if uncertain else {}
    for action, op in operations:
        reply = await _request(admin, action, **fields, **acknowledgement)
        if not available:
            assert reply["error"]["code"] == "profile_invalid"
            assert not [event for event in live.events if event.get("op") == op]
            continue
        assert reply["result"]["result"]["restart_required"] is True
        event = await live.event(op)
        expected = {"expected_catalog_revision": 7, "confirm": True}
        if action == "select_auto":
            expected["auto"] = True
        assert {
            key: value for key, value in event["args"].items() if key != "blob_token"
        } == expected
