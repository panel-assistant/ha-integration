"""Migrate panel revisions through authenticated administrator WS requests."""

# ruff: noqa: F811 -- imported pytest fixtures are also test arguments.

import asyncio
import hashlib
from copy import deepcopy
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence

from .test_device_profiles import (  # noqa: F401
    YAML,
    _ok,
    _request,
    admin,
    library,
)
from .test_embed import (  # noqa: F401
    HEALTH,
    HELLO,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    _load_entry,
    entry,
    live,
    panel,
    session_panels,
)
from .test_profile_convergence import NativeProfiles
from .test_profile_convergence import live as managed_live  # noqa: F401
from .test_profile_convergence import native as native


def _ref(document: str = YAML, profile_id: str = "owner-test") -> dict[str, str]:
    return {"id": profile_id, "revision": hashlib.sha256(document.encode()).hexdigest()}


def _summary(document: str = YAML, **fields: Any) -> dict[str, Any]:
    return {
        "ref": _ref(document),
        "origin": "imported",
        "schema": 2,
        "compatible": True,
        "selected": False,
        "active": False,
        **fields,
    }


def _catalog(*summaries: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "catalog_revision": 7,
        "selection": {"mode": "auto"},
        "active": None,
        "activation": {
            "state": "active",
            "generation": 3,
            "previous": None,
            "desired": None,
            "message": None,
        },
        "rollback_ref": None,
        "rollback_auto": True,
        "issues": [],
        "profiles": list(summaries),
        **fields,
    }


def _answer(
    live: SessionPanel,
    catalog: dict[str, Any],
    documents: dict[str, str],
) -> None:
    async def listed(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(catalog)}

    async def exported(event: dict[str, Any]) -> dict[str, Any]:
        document = documents.get(event["args"]["revision"])
        if document is None:
            return {"outcome": "failed", "code": "failed", "status": 404}
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, document.encode())},
        }

    live.answers.update({"profiles": listed, "profiles.revision": exported})


async def _migrate(admin: Any, entry: MockConfigEntry) -> dict[str, Any]:
    generation = (await _ok(admin, "list"))["generation"]
    return await _ok(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=generation,
    )


def _assert_read_only(live: SessionPanel) -> None:
    assert all(
        event.get("op") in {"profiles", "profiles.revision"} for event in live.events
    )


@pytest.mark.parametrize("peer_auto", [False, True], ids=["custom-pin", "auto"])
async def test_capture_assigns_only_the_captured_panel(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    managed_live: SessionPanel,
    native: NativeProfiles,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    peer_auto: bool,
) -> None:
    profiles = await async_get_profile_library(hass)
    stock_ref = next(
        p["ref"] for p in profiles.view()["profiles"] if p["ref"]["id"] == "nspanel-pro"
    )
    bundled = _summary(ref=stock_ref, origin="bundled", matches_this_device=True)

    def serve_inventory(
        session: SessionPanel, endpoint: NativeProfiles, brightness: int | None
    ) -> None:
        endpoint.serve(session)
        if brightness is None:
            endpoint.status = _catalog(bundled, active=bundled)
        else:
            body = YAML + f"setting_defaults:\n  brightness: {brightness}\n"
            local = _summary(
                body,
                active=True,
                selected=True,
                effective_configuration={"version": 1, "sha256": f"{brightness:064x}"},
            )
            endpoint.status = _catalog(
                bundled,
                local,
                active=local,
                selection={"mode": "pinned", "ref": local["ref"]},
            )
            _answer(session, endpoint.status, {local["ref"]["revision"]: body})

    serve_inventory(managed_live, native, 30)
    captured = await _migrate(admin, entry)
    assert captured["migration"]["complete"]
    captured_ref = captured["migration"]["snapshot"]["active"]["ref"]

    peer_did = "e" * 64
    peer = MockConfigEntry(
        domain=DOMAIN, title="Same-model peer", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    peer.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(HEALTH, panel_id="peer", discovery_id=peer_did)),
    ):
        await _load_entry(hass, peer)
    peer_session = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        peer,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"did": peer_did, "managed_profiles": {"version": 1}},
    )
    peer_native = NativeProfiles()
    serve_inventory(peer_session, peer_native, None if peer_auto else 80)
    peer_ref = peer_native.status["active"]["ref"]

    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert profiles.convergence(entry.entry_id)["desired_ref"] == captured_ref
        assert peer_native.status_entered.is_set()
        assert [request["body"] for request in peer_native.applies] == []
        status = profiles.convergence(peer.entry_id)
        if peer_auto:
            assert status["state"] == "current"
            assert status["source"] == "supplied"
            assert status["desired_ref"] == peer_ref
        else:
            assert status["state"] == "unassigned"
            captured_peer = await _migrate(admin, peer)
            assert captured_peer["migration"]["complete"]
            await hass.async_block_till_done(wait_background_tasks=True)
            assert profiles.convergence(peer.entry_id)["desired_ref"] == peer_ref
            assert profiles.convergence(entry.entry_id)["desired_ref"] == captured_ref
    finally:
        unsubscribe()
        await worker.async_stop()


@pytest.mark.parametrize("fingerprint", [None, {"version": 1, "sha256": "b" * 64}])
async def test_inventory_preserves_native_comparison_and_exact_bytes(
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
    fingerprint: dict[str, Any] | None,
) -> None:
    from custom_components.panel_assistant import device_profiles

    catalog = _catalog(_summary(effective_configuration=fingerprint))
    _answer(live, catalog, {_ref()["revision"]: YAML})
    inventory: dict[str, Any] = {}
    inventory_reader = device_profiles.async_inventory

    async def captured(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = await inventory_reader(*args, **kwargs)
        inventory.update(deepcopy(result))
        return result

    # Capture the inventory callback's output, retaining the real administrator
    # WS route, relay, export bytes and durable migration caller.
    monkeypatch.setattr(device_profiles, "async_inventory", captured)
    await _migrate(admin, entry)
    assert inventory["documents"] == [
        {
            "ref": _ref(),
            "yaml": YAML,
            "origin": "imported",
            "schema": 2,
            "compatible": True,
            **({"effective_configuration": fingerprint} if fingerprint else {}),
        }
    ]
    assert inventory["snapshot"] == {**catalog, "entry_id": entry.entry_id}
    assert [event["op"] for event in live.events] == [
        "profiles",
        "profiles.revision",
        "profiles",
    ]


async def test_migration_retains_every_imported_revision_and_recovery_identity(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    second = YAML + "# immutable older revision\r\n"
    inert = YAML + "# inert revision never selected on this panel\r\n"
    stock = YAML.replace("owner-test", "bundled-retained")
    bundled = _summary(
        stock,
        ref=_ref(stock, "bundled-retained"),
        origin="bundled",
        active=True,
    )
    catalog = _catalog(
        _summary(),
        _summary(second, selected=True),
        _summary(inert),
        bundled,
        selection={"mode": "pinned", "ref": _ref(second)},
        active=bundled,
        rollback_ref=_ref(),
        rollback_auto=False,
        activation={
            "state": "pending",
            "generation": 8,
            "previous": {"mode": "auto"},
            "desired": {"mode": "pinned", "ref": _ref(second)},
            "message": "Restart pending",
        },
    )
    documents = {
        _ref()["revision"]: YAML,
        _ref(second)["revision"]: second,
        _ref(inert)["revision"]: inert,
        bundled["ref"]["revision"]: stock,
    }
    _answer(live, catalog, documents)
    result = await _migrate(admin, entry)
    assert result["migration"]["snapshot"] == {**catalog, "entry_id": entry.entry_id}
    assert result["migration"]["complete"] is True
    assert (await _ok(admin, "migration", entry_id=entry.entry_id))[
        "migration"
    ] == result["migration"]
    revisions = (await _ok(admin, "list"))["profiles"]
    for document in documents.values():
        matching = [
            profile
            for profile in revisions
            if profile["ref"]["revision"]
            == hashlib.sha256(document.encode()).hexdigest()
        ]
        assert len(matching) == 1, (document, revisions)
        profile = matching[0]
        assert (await _ok(admin, "get", key=profile["key"]))["profile"][
            "yaml"
        ] == document
    # Every read uses the administrator's one live authority and no write route.
    _assert_read_only(live)
    exports = [event for event in live.events if event["op"] == "profiles.revision"]
    assert {event["args"]["revision"] for event in exports} == set(documents)
    assert len(exports) == len(documents)
    assert len({event["origin"]["connection"] for event in live.events}) == 1


@pytest.mark.parametrize(
    "change", ["revision", "activation", "effective_configuration"]
)
async def test_changed_catalogue_cannot_publish_a_mixed_migration(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, change: str
) -> None:
    catalog = _catalog(_summary())
    _answer(live, catalog, {_ref()["revision"]: YAML})
    export = live.answers["profiles.revision"]

    async def changed(event: dict[str, Any]) -> dict[str, Any]:
        reply = await export(event)
        if change == "revision":
            catalog["catalog_revision"] += 1
        elif change == "activation":
            catalog["activation"]["state"] = "pending"
        else:
            catalog["profiles"][0]["effective_configuration"] = {
                "version": 1,
                "sha256": "c" * 64,
            }
        return reply

    live.answers["profiles.revision"] = changed
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_unavailable"
    assert await _ok(admin, "list") == before
    _assert_read_only(live)


async def test_wrong_export_hash_leaves_library_unchanged(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    _answer(live, _catalog(_summary()), {_ref()["revision"]: YAML + "# wrong bytes\n"})
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_invalid"
    assert await _ok(admin, "list") == before
    _assert_read_only(live)


@pytest.mark.parametrize(
    "fields",
    [
        {"catalog_revision": True},
        {"catalog_revision": -1},
        {"selection": {"mode": "unknown"}},
        {"profiles": [_summary(origin="unknown")]},
        {"profiles": [_summary(), _summary()]},
        {"profiles": [_summary(ref={"id": "../bad", "revision": "a" * 64})]},
        {"profiles": [_summary(compatible="true")]},
        {
            "profiles": [
                _summary(effective_configuration={"version": True, "sha256": "a" * 64})
            ]
        },
        {
            "profiles": [
                _summary(effective_configuration={"version": 2, "sha256": "a" * 64})
            ]
        },
        {
            "profiles": [
                _summary(effective_configuration={"version": 1, "sha256": "A" * 64})
            ]
        },
        {
            "profiles": [
                _summary(effective_configuration={"version": 1, "sha256": "a" * 63})
            ]
        },
        {
            "profiles": [
                _summary(
                    effective_configuration={
                        "version": 1,
                        "sha256": "a" * 64,
                        "extra": True,
                    }
                )
            ]
        },
        {
            "profiles": [
                _summary(
                    compatible=False,
                    effective_configuration={"version": 1, "sha256": "a" * 64},
                )
            ]
        },
        {
            "profiles": [
                _summary(
                    schema=1, effective_configuration={"version": 1, "sha256": "a" * 64}
                )
            ]
        },
        {"active": _summary(origin="unknown")},
        {"active": _summary(schema="2")},
        {"active": _summary(effective_configuration={"version": 1, "sha256": "bad"})},
        {"rollback_ref": _ref(), "rollback_auto": True},
        {"activation": {"state": "unknown"}},
        {"issues": "unstructured"},
    ],
)
async def test_malformed_catalogue_is_rejected_before_following_export_refs(
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    fields: dict[str, Any],
) -> None:
    _answer(live, _catalog(_summary(), **fields), {_ref()["revision"]: YAML})
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert await _ok(admin, "list") == before
    assert [event["op"] for event in live.events] == ["profiles"]


async def test_panel_session_replacement_cannot_finish_previous_inventory(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
) -> None:
    _answer(live, _catalog(_summary()), {_ref()["revision"]: YAML})
    arrived = asyncio.Event()
    release = asyncio.Event()

    async def delayed(event: dict[str, Any]) -> dict[str, Any]:
        arrived.set()
        await release.wait()
        return {"outcome": "applied"}

    live.answers["profiles.revision"] = delayed
    before = await _ok(admin, "list")
    request = asyncio.create_task(
        _request(
            admin,
            "migrate",
            entry_id=entry.entry_id,
            expected_generation=before["generation"],
        )
    )
    await arrived.wait()
    replacement = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        entry,
        hass_read_only_user.id,
        hass_read_only_access_token,
    )
    release.set()
    reply = await request
    assert not reply["success"], reply
    assert await _ok(admin, "list") == before
    assert not replacement.events


@pytest.mark.parametrize("kind", ["legacy", "invalid", "wrong-id"])
async def test_inert_recovery_imports_remain_exact_and_durable(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    kind: str,
) -> None:
    document = {
        "legacy": YAML.replace("schema: 2", "schema: 1"),
        "invalid": "# owner recovery bytes\r\nnot: [valid\r\n",
        "wrong-id": YAML.replace("id: owner-test", "id: other-panel"),
    }[kind]
    reference = _ref(document)
    summary = _summary(
        document,
        schema=1 if kind == "legacy" else 0 if kind == "invalid" else 2,
        compatible=False,
    )
    catalog = _catalog(_summary(), summary)
    _answer(live, catalog, {_ref()["revision"]: YAML, reference["revision"]: document})
    result = await _migrate(admin, entry)
    assert result["migration"]["complete"] is False
    listed = await _ok(admin, "list")
    assert any(profile["ref"] == _ref() for profile in listed["profiles"])
    assert not any(profile["ref"] == reference for profile in listed["profiles"])
    recovery = next(
        profile for profile in listed["recovery"] if profile["ref"] == reference
    )
    assert recovery["origin"] == "imported"
    assert recovery["reason"]
    captured = await _ok(admin, "recovery", ref=reference)
    assert captured["yaml"] == document
    assert captured["ref"] == reference
    # A new library reads the same persisted bytes after the process restarts.
    stored = await Store(hass, 1, "panel_assistant.device_profiles").async_load()
    assert stored is not None
    assert (
        next(p for p in stored["recovery"] if p["ref"] == reference)["yaml"] == document
    )
    from custom_components.panel_assistant.device_profiles import ProfileLibrary

    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["recovery"] == listed["recovery"]
    assert restored.view()["migrations"] == listed["migrations"]
    _assert_read_only(live)


async def test_identical_opaque_bytes_keep_each_native_recovery_identity(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    document = "# shared opaque recovery bytes\r\nnot: [valid\r\n"
    references = [_ref(document, profile_id) for profile_id in ("first", "second")]
    _answer(
        live,
        _catalog(
            *(
                _summary(document, ref=ref, schema=0, compatible=False)
                for ref in references
            )
        ),
        {references[0]["revision"]: document},
    )
    result = await _migrate(admin, entry)
    assert result["migration"]["recovery_refs"] == references
    for reference in references:
        captured = await _ok(admin, "recovery", ref=reference)
        assert captured["ref"] == reference
        assert captured["yaml"] == document
    stored = await Store(hass, 1, "panel_assistant.device_profiles").async_load()
    assert stored is not None
    assert [item["ref"] for item in stored["recovery"]] == references
    # Repeating an unchanged capture preserves its generation and both identities.
    assert await _migrate(admin, entry) == result
    _assert_read_only(live)


async def test_changed_activation_metadata_is_saved_once_with_unchanged_bytes(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    catalog = _catalog(_summary())
    _answer(live, catalog, {_ref()["revision"]: YAML})
    first = await _migrate(admin, entry)
    assert await _migrate(admin, entry) == first
    catalog["activation"]["generation"] += 1
    catalog["activation"]["message"] = "Activation health changed"
    updated = await _migrate(admin, entry)
    assert updated["generation"] == first["generation"] + 1
    assert updated["migration"]["keys"] == first["migration"]["keys"]
    assert updated["migration"]["snapshot"] == {**catalog, "entry_id": entry.entry_id}
    assert await _migrate(admin, entry) == updated
    stored = await Store(hass, 1, "panel_assistant.device_profiles").async_load()
    assert stored is not None
    assert stored["migrations"][entry.entry_id] == updated["migration"]
    assert len(stored["profiles"]) == 1
    _assert_read_only(live)


@pytest.mark.parametrize("action", ["migrate", "migration", "recovery"])
async def test_migration_requires_administrator_authority(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    library: None,
    action: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _request(
        client, action, entry_id="unknown", ref=_ref(), expected_generation=0
    )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "unauthorized"


async def test_offline_inventory_does_not_claim_a_migration(
    admin: Any, entry: MockConfigEntry
) -> None:
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_unavailable"
    assert await _ok(admin, "list") == before


async def test_failed_migration_storage_write_publishes_no_partial_receipt_or_bytes(
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    legacy = YAML.replace("schema: 2", "schema: 1")
    _answer(
        live,
        _catalog(_summary(), _summary(legacy, schema=1, compatible=False)),
        {_ref()["revision"]: YAML, _ref(legacy)["revision"]: legacy},
    )
    before = await _ok(admin, "list")
    write = Store._async_write_data

    async def unavailable(self: Any, data: Any) -> None:
        if self.key == "panel_assistant.device_profiles":
            raise WriteError("disk unavailable")
        await write(self, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", unavailable)
        reply = await _request(
            admin,
            "migrate",
            entry_id=entry.entry_id,
            expected_generation=before["generation"],
        )
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_unavailable"
    assert await _ok(admin, "list") == before
    assert (await _ok(admin, "migration", entry_id=entry.entry_id))["migration"] is None
    _assert_read_only(live)


async def test_concurrent_library_save_during_capture_refuses_stale_migration(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
) -> None:
    _answer(live, _catalog(_summary()), {_ref()["revision"]: YAML})
    arrived = asyncio.Event()
    release = asyncio.Event()
    export = live.answers["profiles.revision"]

    async def delayed(event: dict[str, Any]) -> dict[str, Any]:
        arrived.set()
        await release.wait()
        return await export(event)

    live.answers["profiles.revision"] = delayed
    before = await _ok(admin, "list")
    request = asyncio.create_task(
        _request(
            admin,
            "migrate",
            entry_id=entry.entry_id,
            expected_generation=before["generation"],
        )
    )
    await arrived.wait()
    other = await hass_ws_client(hass)
    saved_yaml = YAML + "# another browser saved\n"
    saved_key = (
        await _ok(
            other,
            "save",
            yaml=saved_yaml,
            expected_generation=before["generation"],
        )
    )["profile"]["key"]
    saved = await _ok(other, "list")
    during_capture = next(
        profile for profile in saved["profiles"] if profile["key"] == saved_key
    )
    release.set()
    reply = await request
    assert not reply["success"], reply
    assert reply["error"]["code"] == "profile_conflict"
    assert during_capture["can_delete"] is False
    during_capture["can_delete"] = True
    assert await _ok(admin, "list") == saved
    assert (await _ok(admin, "get", key=saved_key))["profile"]["yaml"] == saved_yaml
    assert (await _ok(admin, "migration", entry_id=entry.entry_id))["migration"] is None
    _assert_read_only(live)


async def test_unexportable_recovery_ref_stays_on_panel(
    admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    missing = {"id": "retained-bundled", "revision": "a" * 64}
    catalog = _catalog(
        _summary(),
        selection={"mode": "pinned", "ref": missing},
        issues=[
            {
                "severity": "error",
                "path": "catalog[local-file]",
                "message": "A local imported file could not be read.",
            }
        ],
    )
    _answer(live, catalog, {_ref()["revision"]: YAML})
    result = await _migrate(admin, entry)
    receipt = result["migration"]
    assert receipt["complete"] is False
    assert receipt["snapshot"]["selection"] == catalog["selection"]
    assert any(item.get("ref") == missing for item in receipt["retained_local"])
    assert any(
        item.get("reason") == "catalogue_reports_errors"
        for item in receipt["retained_local"]
    )
    _assert_read_only(live)


@pytest.mark.parametrize("quota", ["count", "document"])
async def test_inventory_over_quota_never_partially_saves(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, quota: str
) -> None:
    if quota == "count":
        documents = [
            YAML.replace("owner-test", f"owner-{number}") for number in range(129)
        ]
        summaries = [
            _summary(document, ref=_ref(document, f"owner-{number}"))
            for number, document in enumerate(documents)
        ]
    else:
        documents = [YAML + "#" * (128 * 1024)]
        summaries = [_summary(documents[0])]
    _answer(
        live,
        _catalog(*summaries),
        {
            hashlib.sha256(document.encode()).hexdigest(): document
            for document in documents
        },
    )
    before = await _ok(admin, "list")
    reply = await _request(
        admin,
        "migrate",
        entry_id=entry.entry_id,
        expected_generation=before["generation"],
    )
    assert not reply["success"], reply
    assert await _ok(admin, "list") == before
    _assert_read_only(live)
