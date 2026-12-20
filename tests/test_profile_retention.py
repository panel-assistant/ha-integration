"""Central edits and owner deletion preserve exact revisions that panels may need."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

import asyncio
import json
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from typing import Any
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    async_setup_device_profiles,
)
from custom_components.panel_assistant.panel_backup import (
    TRIGGER_MANUAL,
    async_get_panel_backups,
)
from custom_components.panel_assistant.profile_convergence import (
    ProfileConvergence,
    async_get_profile_convergence,
)
from custom_components.panel_assistant.profile_library import DATA_PROFILES
from custom_components.panel_assistant.transport_sessions import (
    SIDEBAR_SESSION,
    SIGNAL_SIDEBAR,
    async_get_sessions,
)

from .test_device_profiles import YAML, _ok, _request, _save, admin, library
from .test_embed import (
    HEALTH,
    HELLO,
    SessionPanel,
    WsClientFactory,
    _connect_panel,
    _load_entry,
    _receive,
    _ui,
    entry,
    live,
    panel,
    session_panels,
)
from .test_panel_backup_store import _archive, _entries
from .test_profile_assignments import _assign
from .test_profile_convergence import NativeProfiles, native
from .test_profile_convergence import live as managed_live


def _catalog(revision: int, rollback_ref: dict[str, str] | None) -> dict[str, Any]:
    return {
        "catalog_revision": revision,
        "profiles": [],
        "selection": {"mode": "auto"},
        "active": None,
        "activation": {
            "state": "active",
            "generation": revision,
            "previous": None,
            "desired": None,
        },
        "rollback_ref": rollback_ref,
        "rollback_auto": False,
        "issues": [],
    }


def _can_delete(snapshot: dict[str, Any], key: str) -> bool:
    return next(p["can_delete"] for p in snapshot["profiles"] if p["key"] == key)


async def _assert_rollback_preserved(admin: Any, key: str) -> None:
    before = await _ok(admin, "list")
    blocked = await _request(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    current = await _request(admin, "get", key=key)
    assert not blocked["success"], (_can_delete(before, key), current)
    assert blocked["error"]["code"] == "profile_invalid"
    assert not _can_delete(before, key)
    assert await _ok(admin, "list") == before
    assert current["success"], current
    assert current["result"]["profile"]["yaml"] == YAML


@pytest.mark.parametrize("blob", [False, True], ids=["inline", "blob"])
async def test_matching_rule_evidence_does_not_block_catalog_custody(
    admin: Any, entry: MockConfigEntry, live: SessionPanel, blob: bool
) -> None:
    saved = await _save(admin)
    key, ref = saved["profile"]["key"], saved["profile"]["ref"]
    catalog = _catalog(7, ref)
    row = {
        "ref": {"id": "supplied-test", "revision": "a" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
        "matches_this_device": True,
    }
    rule = {
        "priority": 4,
        "predicates": [
            {"field": "device", "op": "contains", "value": "panel", "actual": "panel-2"}
        ],
    }

    async def reply(event: dict[str, Any]) -> dict[str, Any]:
        result: Any = catalog
        if blob:
            result = {"blob": await live.upload(event, json.dumps(catalog).encode())}
        return {"outcome": "applied", "result": result}

    live.answers["profiles"] = reply
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    await _assert_rollback_preserved(admin, key)

    catalog = {**_catalog(8, None), "profiles": [row]}
    limit = 512 * 1024
    row["display_name"] = ""
    row["display_name"] = "P" * (limit - len(json.dumps(catalog).encode()) - 1)
    assert len(json.dumps(catalog).encode()) == limit - 1
    row["matched_rule"] = rule
    assert len(json.dumps(catalog).encode()) > limit

    result = await _ok(
        admin, "panel", entry_id=entry.entry_id, include_matched_rule=True
    )
    assert result["catalog"] == catalog
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])


async def _disconnect_native(
    hass: HomeAssistant, entry_id: str, live: SessionPanel
) -> None:
    disconnected = asyncio.Event()
    sessions = async_get_sessions(hass)

    @callback
    def session_changed(changed_entry: str | None, topic: str) -> None:
        if (
            changed_entry == entry_id
            and topic == SIDEBAR_SESSION
            and sessions.get(entry_id) is None
        ):
            disconnected.set()

    unsubscribe = async_dispatcher_connect(hass, SIGNAL_SIDEBAR, session_changed)
    try:
        await live.ws.close()
        if sessions.get(entry_id) is not None:
            await disconnected.wait()
    finally:
        unsubscribe()


async def test_central_edits_prune_superseded_yaml_and_preserve_independent_copy(
    hass: HomeAssistant, admin: Any
) -> None:
    original = (await _save(admin))["profile"]
    separate_yaml = YAML + "# independent copy\n"
    latest = await _save(admin, separate_yaml)
    separate = latest["profile"]
    key = original["key"]
    for index in range(3):
        edited_yaml = YAML + f"# revision {index}\n"
        latest = await _ok(
            admin,
            "save",
            yaml=edited_yaml,
            edit_key=key,
            expected_generation=latest["generation"],
        )
        key = latest["profile"]["key"]

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    after = await _ok(admin, "list")
    assert {p["key"] for p in after["profiles"] if p["source"] == "custom"} == {
        key,
        separate["key"],
    }
    for profile_key, yaml in ((key, edited_yaml), (separate["key"], separate_yaml)):
        assert (await _ok(admin, "get", key=profile_key))["profile"]["yaml"] == yaml
    old = await _request(admin, "get", key=original["key"])
    assert not old["success"], old
    assert old["error"]["code"] == "profile_invalid"


async def test_configured_panel_preserves_edited_yaml_and_owner_can_delete_it(
    hass: HomeAssistant, admin: Any
) -> None:
    offline = MockConfigEntry(domain=DOMAIN, title="Offline panel")
    offline.add_to_hass(hass)
    original = await _save(admin)
    key = original["profile"]["key"]
    edited_yaml = YAML + "# edit while the panel is offline\n"
    latest = await _ok(
        admin,
        "save",
        yaml=edited_yaml,
        edit_key=key,
        expected_generation=original["generation"],
    )
    latest_key = latest["profile"]["key"]

    before = await _ok(admin, "list")
    assert any(
        p["entry_id"] == offline.entry_id and not p["online"] for p in before["panels"]
    )
    assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML
    eligible = {p["key"]: p["can_delete"] for p in before["profiles"]}
    assert eligible[key]
    assert not eligible[latest_key]
    after = await _ok(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    assert after["generation"] == before["generation"] + 1
    assert after["stored_yaml_bytes"] == len(edited_yaml.encode())
    assert {p["key"] for p in after["profiles"] if p["source"] == "custom"} == {
        latest_key
    }
    assert (await _ok(admin, "get", key=latest_key))["profile"]["yaml"] == edited_yaml


async def test_offline_panel_rollback_remains_readable_and_blocks_owner_delete(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry, live: SessionPanel
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    original = (await _save(admin))["profile"]
    catalog = _catalog(7, original["ref"])

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    live.answers["profiles"] = answer
    worker = ProfileConvergence(hass, hass.data[DOMAIN][DATA_PROFILES])
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert await live.event("profiles")
        await live.ws.close()
        await hass.async_block_till_done(wait_background_tasks=True)
    finally:
        await worker.async_stop()

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    await _assert_rollback_preserved(admin, original["key"])


@pytest.mark.parametrize(
    ("native_outcome", "convergence_state"),
    [
        ("healthy-adoption", "applied"),
        ("advanced-activation", "pending"),
        ("incompatible", "rejected"),
        ("profile-not-healthy", "rejected"),
        ("activation-device-mismatch", "rejected"),
        ("activation-touchscreen-grab-forbidden", "rejected"),
        ("receipt-persist-failed", "error"),
    ],
)
async def test_managed_apply_settles_catalogue_custody(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    managed_live: SessionPanel,
    native: NativeProfiles,
    native_outcome: str,
    convergence_state: str,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    unrelated = (await _save(admin))["profile"]
    desired_yaml = YAML.replace("id: owner-test", "id: followed-profile")
    desired = (await _save(admin, desired_yaml))["profile"]
    ref = desired["ref"]
    bundled = {
        "ref": {"id": "generic", "revision": "0" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
    }
    imported = {**bundled, "origin": "imported", "ref": ref}
    pin = {"mode": "pinned", "ref": ref}
    activation_refused = native_outcome.startswith("activation-")
    native.status = {
        **_catalog(7, ref if activation_refused else None),
        "profiles": [bundled],
        "active": bundled,
    }
    already_pinned = native_outcome in {"healthy-adoption", "profile-not-healthy"}
    if already_pinned or activation_refused or native_outcome == "advanced-activation":
        native.status["profiles"].append(imported)
    if already_pinned:
        native.status.update(active=imported, selection=pin)
    if native_outcome == "profile-not-healthy":
        native.status["activation"]["state"] = "rolled_back"

    async def inventory(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": native.status}

    async def managed_apply(event: dict[str, Any]) -> dict[str, Any]:
        args = event["args"]
        native.applies.append(args)
        if native_outcome != "receipt-persist-failed":
            native.receipt = {
                **{
                    field: args[field]
                    for field in ("assignment_id", "intent_id", "sequence")
                },
                "ref": ref,
                "state": convergence_state,
            }
        if native_outcome == "advanced-activation":
            native.status.update(
                catalog_revision=8,
                selection=pin,
                activation={
                    "state": "pending",
                    "generation": 8,
                    "previous": {"mode": "auto"},
                    "desired": pin,
                },
            )
        if convergence_state == "rejected":
            assert native.receipt is not None
            native.receipt["error"] = (
                "profile-incompatible"
                if native_outcome == "incompatible"
                else native_outcome
            )
        reply = native.result()
        if native_outcome == "profile-not-healthy":
            reply["result"]["ok"] = False
        elif activation_refused or native_outcome in {
            "incompatible",
            "receipt-persist-failed",
        }:
            error = (
                "profile-incompatible"
                if native_outcome == "incompatible"
                else native_outcome
            )
            reply["result"].update(ok=False, error=error)
        return reply

    managed_live.answers.update(
        {"profiles": inventory, "profiles.managed_apply": managed_apply}
    )
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
        "catalog"
    ] == native.status
    assert _can_delete(await _ok(admin, "list"), unrelated["key"])

    profiles = hass.data[DOMAIN][DATA_PROFILES]
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        async with asyncio.timeout(10):
            await worker.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
            await _assign(admin, "panel", entry.entry_id, desired["key"])
            await hass.async_block_till_done(wait_background_tasks=True)
        assert len(native.applies) == 1
        assert native.applies[0]["expected_catalog_revision"] == 7
        assert native.applies[0]["body"] == desired_yaml
        view = await _ok(admin, "list")
        panel = next(row for row in view["panels"] if row["entry_id"] == entry.entry_id)
        assert panel["convergence"]["state"] == convergence_state
        assert panel["convergence"]["desired_ref"] == ref
        if native_outcome == "profile-not-healthy":
            assert panel["convergence"]["error"] == native_outcome
            assert panel["convergence"]["applied_ref"] is None
        else:
            assert panel["convergence"]["applied_ref"] == (
                ref if native_outcome == "healthy-adoption" else bundled["ref"]
            )
    finally:
        unsubscribe()
        await worker.async_stop()

    assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
        "catalog"
    ] == native.status
    if native_outcome == "receipt-persist-failed":
        await _assert_rollback_preserved(admin, unrelated["key"])
        native.status["catalog_revision"] = 8
        await _ok(admin, "panel", entry_id=entry.entry_id)

    view = await _ok(admin, "list")
    deleted = await _request(
        admin, "delete", key=unrelated["key"], expected_generation=view["generation"]
    )
    assert (deleted["success"], _can_delete(view, unrelated["key"])) == (True, True), (
        deleted.get("error")
    )
    assert not (await _request(admin, "get", key=unrelated["key"]))["success"]
    assert (await _ok(admin, "get", key=desired["key"]))["profile"][
        "yaml"
    ] == desired_yaml


@pytest.mark.parametrize(
    "case", ["expired", "expired-after-lost-select", "structured-expiry"]
)
async def test_managed_apply_pre_dispatch_expiry_releases_only_its_request(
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
    case: str,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    unrelated = (await _save(admin))["profile"]
    desired_yaml = YAML.replace("id: owner-test", "id: followed-profile")
    desired = (await _save(admin, desired_yaml))["profile"]
    bundled = {
        "ref": {"id": "generic", "revision": "0" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
    }
    native.status = {**_catalog(7, None), "profiles": [bundled], "active": bundled}

    async def inventory(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": native.status}

    managed_live.answers["profiles"] = inventory
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
        "catalog"
    ] == native.status
    assert _can_delete(await _ok(admin, "list"), unrelated["key"])

    if case == "expired-after-lost-select":

        async def lose_reply(event: dict[str, Any]) -> dict[str, Any]:
            await _disconnect_native(hass, entry.entry_id, managed_live)
            raise asyncio.CancelledError

        managed_live.answers["profiles.select"] = lose_reply
        async with asyncio.timeout(5):
            lost = await _request(
                admin,
                "select_auto",
                entry_id=entry.entry_id,
                expected_catalog_revision=7,
                confirm=True,
            )
        assert not lost["success"] and lost["error"]["code"] == "profile_unavailable"
        lost_event = await managed_live.event("profiles.select")
        assert lost_event["args"]["expected_catalog_revision"] == 7
        managed_live = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {**HELLO, "managed_profiles": {"version": 1}},
        )
        native.serve(managed_live)
        managed_live.answers["profiles"] = inventory

    async def expire(event: dict[str, Any]) -> dict[str, Any]:
        reply: dict[str, Any] = {"outcome": "refused", "code": "expired"}
        if case == "structured-expiry":
            # A dispatched operation's result is not the session's pre-dispatch refusal.
            reply["result"] = {"ok": False, "error": "expired"}
        return reply

    managed_live.answers["profiles.managed_apply"] = expire
    profiles = hass.data[DOMAIN][DATA_PROFILES]
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        async with asyncio.timeout(10):
            await worker.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
            await _assign(admin, "panel", entry.entry_id, desired["key"])
            await hass.async_block_till_done(wait_background_tasks=True)
        dispatched = await managed_live.event("profiles.managed_apply")
        assert dispatched["args"]["expected_catalog_revision"] == 7
        assert dispatched["args"]["body"] == desired_yaml
        view = await _ok(admin, "list")
        panel = next(row for row in view["panels"] if row["entry_id"] == entry.entry_id)
        assert panel["convergence"]["state"] == "error"
        assert panel["convergence"]["desired_ref"] == desired["ref"]
    finally:
        unsubscribe()
        await worker.async_stop()

    for _ in range(2):
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == native.status
    if case != "expired":
        await _assert_rollback_preserved(admin, unrelated["key"])
        native.status["catalog_revision"] = 8
        await _ok(admin, "panel", entry_id=entry.entry_id)
    before = await _ok(admin, "list")
    deleted = await _request(
        admin, "delete", key=unrelated["key"], expected_generation=before["generation"]
    )
    assert deleted["success"], (_can_delete(before, unrelated["key"]), deleted)
    assert _can_delete(before, unrelated["key"])
    missing = await _request(admin, "get", key=unrelated["key"])
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"
    assert (await _ok(admin, "get", key=desired["key"]))["profile"][
        "yaml"
    ] == desired_yaml


@pytest.mark.parametrize("source", ["inspect", "managed-worker"])
async def test_catalog_read_error_preserves_revision_until_clean_inventory(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    managed_live: SessionPanel,
    source: str,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    saved = await _save(admin)
    original = saved["profile"]
    key, ref = original["key"], original["ref"]
    await _ok(
        admin,
        "save",
        yaml=YAML + "# subsequent revision\n",
        edit_key=key,
        expected_generation=saved["generation"],
    )

    bundled = {
        "ref": {"id": "bundled-profile", "revision": "0" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
    }
    imported = {**bundled, "ref": ref, "origin": "imported"}
    catalog = {**_catalog(7, None), "active": bundled, "profiles": [bundled, imported]}
    managed_reads: list[int] = []

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def managed_status(event: dict[str, Any]) -> dict[str, Any]:
        status = {
            field: value for field, value in catalog.items() if field != "profiles"
        }
        status["issues"] = []
        managed_reads.append(status["catalog_revision"])
        return {"outcome": "applied", "result": {"status": status}}

    managed_live.answers.update(
        {"profiles": answer, "profiles.managed_status": managed_status}
    )
    worker = ProfileConvergence(hass, hass.data[DOMAIN][DATA_PROFILES])

    async def refresh() -> None:
        if source == "inspect":
            assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
                "catalog"
            ] == catalog
        else:
            worker.converge(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
            assert managed_reads and managed_reads[-1] == catalog["catalog_revision"]

    try:
        await refresh()
        await _assert_rollback_preserved(admin, key)

        catalog = {**_catalog(8, None), "active": bundled, "profiles": [bundled]}
        catalog["issues"] = [
            {
                "severity": "error",
                "path": (
                    "catalog[/data/user/0/io.panelassistant.android/files/profiles/imported/"
                    f"{ref['id']}/{ref['revision']}.yaml]"
                ),
                "message": "Could not read imported profile.",
                "presentation_code": "imported-profile-read-failed",
            },
        ]
        await refresh()
        await _assert_rollback_preserved(admin, key)

        catalog = {**_catalog(9, None), "active": bundled, "profiles": [bundled]}
        await refresh()
        before = await _ok(admin, "list")
        assert _can_delete(before, key)
        await _ok(admin, "delete", key=key, expected_generation=before["generation"])
        deleted = await _request(admin, "get", key=key)
        assert not deleted["success"]
        assert deleted["error"]["code"] == "profile_invalid"
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("complete", [True, False], ids=["complete", "partial"])
async def test_inspect_rollback_blocks_delete_and_survives_store_reload(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    complete: bool,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    saved = await _save(admin)
    original = saved["profile"]
    key = original["key"]
    await _ok(
        admin,
        "save",
        yaml=YAML + "# edit while the panel can still roll back to the prior version\n",
        edit_key=key,
        expected_generation=saved["generation"],
    )
    assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML
    before = await _ok(admin, "list")
    assert _can_delete(before, key)

    catalog = _catalog(7, original["ref"])
    if not complete:
        del catalog["active"]

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    live.answers["profiles"] = answer
    observed = await _ok(admin, "panel", entry_id=entry.entry_id)
    assert observed["catalog"]["rollback_ref"] == original["ref"]
    assert (await _ok(admin, "list"))["generation"] == before["generation"]
    await _assert_rollback_preserved(admin, key)

    await live.ws.close()
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    offline = await _ok(admin, "list")
    assert any(
        p["entry_id"] == entry.entry_id and not p["online"] for p in offline["panels"]
    )
    await _assert_rollback_preserved(admin, key)


@pytest.mark.parametrize("source", ["inspect", "worker"])
async def test_only_newer_complete_evidence_releases_observed_rollback(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    source: str,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    original = (await _save(admin))["profile"]
    key = original["key"]
    catalog = _catalog(7, original["ref"])

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    live.answers["profiles"] = answer
    worker = ProfileConvergence(hass, hass.data[DOMAIN][DATA_PROFILES])
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        await _assert_rollback_preserved(admin, key)

        for revision in (6, 7):
            catalog = _catalog(revision, None)
            assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
                "catalog"
            ] == catalog
            await _assert_rollback_preserved(admin, key)

        catalog = _catalog(8, None)
        del catalog["rollback_ref"]
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
        await _assert_rollback_preserved(admin, key)

        catalog = _catalog(8, None)
        if source == "inspect":
            assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
                "catalog"
            ] == catalog
        else:
            worker.converge(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)

        before = await _ok(admin, "list")
        assert _can_delete(before, key)
        await _ok(admin, "delete", key=key, expected_generation=before["generation"])
        deleted = await _request(admin, "get", key=key)
        assert not deleted["success"]
        assert deleted["error"]["code"] == "profile_invalid"
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("pause_at", ["preview", "import"])
async def test_manual_delivery_and_owner_delete_preserve_exact_revision_custody(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    pause_at: str,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    profile = (await _save(admin))["profile"]
    key, ref = profile["key"], profile["ref"]
    delivery_admin = await hass_ws_client(hass)
    release = asyncio.Event()
    preview_token = "authenticated-preview"

    async def inventory(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": _catalog(7, None)}

    async def preview(event: dict[str, Any]) -> dict[str, Any]:
        assert event["args"]["body"] == YAML
        if pause_at == "preview":
            await release.wait()
        return {
            "outcome": "applied",
            "result": {
                "compatible": True,
                "preview_token": preview_token,
                "content_sha256": ref["revision"],
            },
        }

    async def import_profile(event: dict[str, Any]) -> dict[str, Any]:
        assert event["args"]["body"] == YAML
        assert event["args"]["preview_token"] == preview_token
        if pause_at == "import":
            await release.wait()
        status = _catalog(8, None)
        del status["profiles"]
        return {
            "outcome": "applied",
            "result": {
                "ok": True,
                "imported_ref": ref,
                "catalog_revision": 8,
                "status": status,
            },
        }

    live.answers.update(
        {
            "profiles": inventory,
            "profiles.preview": preview,
            "profiles.import": import_profile,
        }
    )
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == _catalog(
        7, None
    )
    assert _can_delete(await _ok(admin, "list"), key)
    async with asyncio.timeout(5), asyncio.TaskGroup() as operations:
        delivery = operations.create_task(
            _request(delivery_admin, "deliver", entry_id=entry.entry_id, key=key)
        )
        try:
            await live.event(f"profiles.{pause_at}")
            generation = (await _ok(admin, "list"))["generation"]
            deleted = await _request(
                admin, "delete", key=key, expected_generation=generation
            )
            if pause_at == "preview":
                assert deleted["success"], deleted
                missing = await _request(admin, "get", key=key)
                assert (
                    not missing["success"]
                    and missing["error"]["code"] == "profile_invalid"
                )
            else:
                assert (
                    not deleted["success"]
                    and deleted["error"]["code"] == "profile_conflict"
                )
                assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML
        finally:
            release.set()

    completed = delivery.result()
    if pause_at == "preview":
        assert [
            event for event in live.events if event.get("op") == "profiles.import"
        ] == [], completed
        assert not completed["success"] and completed["error"]["code"] in {
            "profile_invalid",
            "profile_conflict",
        }
    else:
        assert completed["success"], completed
        assert completed["result"]["outcome"] == "applied"
        assert completed["result"]["result"]["imported_ref"] == ref
        await _assert_rollback_preserved(admin, key)


@pytest.mark.parametrize("action", ["select_auto", "deliver"])
async def test_native_mutation_status_preserves_rollback_until_clean_inventory(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    action: str,
) -> None:
    if setup_worker := async_get_profile_convergence(hass):
        await setup_worker.async_stop()
    saved = await _save(admin)
    original = saved["profile"]
    key, ref = original["key"], original["ref"]
    edited = await _ok(
        admin,
        "save",
        yaml=YAML + "# subsequent revision\n",
        edit_key=key,
        expected_generation=saved["generation"],
    )
    head = edited["profile"]
    assert _can_delete(await _ok(admin, "list"), key)
    catalog = _catalog(8, ref)
    if action == "select_auto":
        catalog["activation"].update(
            state="pending",
            previous={"mode": "pinned", "ref": ref},
            desired={"mode": "auto"},
        )

    async def mutate(event: dict[str, Any]) -> dict[str, Any]:
        status = {
            field: value for field, value in catalog.items() if field != "profiles"
        }
        result = {
            "ok": True,
            "restart_required": status["activation"]["state"] == "pending",
            "catalog_revision": status["catalog_revision"],
            "status": status,
        }
        if action == "deliver":
            result["imported_ref"] = head["ref"]
        return {"outcome": "applied", "result": result}

    async def preview(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {
                "compatible": True,
                "preview_token": "authenticated-preview",
                "content_sha256": head["ref"]["revision"],
            },
        }

    async def read_catalog(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    live.answers.update(
        {
            "profiles": read_catalog,
            "profiles.select": mutate,
            "profiles.preview": preview,
            "profiles.import": mutate,
        }
    )

    async def edit_panel(expected_revision: int) -> dict[str, Any]:
        args = (
            {"key": head["key"]}
            if action == "deliver"
            else {"expected_catalog_revision": expected_revision, "confirm": True}
        )
        reply = await _ok(admin, action, entry_id=entry.entry_id, **args)
        assert reply["outcome"] == "applied" and reply["result"]["ok"]
        if action == "deliver":
            assert reply["result"]["imported_ref"] == head["ref"]
        return reply["result"]["status"]

    assert (await edit_panel(7))["rollback_ref"] == ref
    await _assert_rollback_preserved(admin, key)

    bundled = {
        "ref": {"id": "bundled-profile", "revision": "0" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
    }
    catalog = {**_catalog(9, None), "active": bundled, "profiles": [bundled]}
    assert (await edit_panel(8))["rollback_ref"] is None
    await _assert_rollback_preserved(admin, key)

    partial = dict(catalog)
    del partial["issues"]
    catalog, clean = partial, catalog
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == partial
    await _assert_rollback_preserved(admin, key)

    catalog = clean
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    deleted = await _request(admin, "get", key=key)
    assert not deleted["success"] and deleted["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize("case", ["connected", "disconnected", "superseded_read"])
async def test_native_receipt_waiting_for_storage_keeps_exact_yaml(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    original = (await _save(admin))["profile"]
    key, ref = original["key"], original["ref"]
    assert _can_delete(await _ok(admin, "list"), key)
    catalog = _catalog(7, ref)
    status = _catalog(8, ref)
    del status["profiles"]
    request_entered = asyncio.Event()
    reply_permitted = asyncio.Event()

    async def mutate(event: dict[str, Any]) -> dict[str, Any]:
        request_entered.set()
        await reply_permitted.wait()
        return {
            "outcome": "applied",
            "result": {"ok": True, "catalog_revision": 8, "status": status},
        }

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        if catalog["rollback_ref"] is None:
            request_entered.set()
            await reply_permitted.wait()
        return {"outcome": "applied", "result": catalog}

    live.answers.update({"profiles.select": mutate, "profiles": inspect})
    if case == "superseded_read":
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
        await _assert_rollback_preserved(admin, key)
        catalog = _catalog(8, None)
    writer = await hass_ws_client(hass)
    library = hass.data[DOMAIN][DATA_PROFILES]
    store_entered, resume_store, receipt_entered = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    load, record = library.store.async_load, library.async_record_catalog

    async def hold_store(*args: Any, **kwargs: Any) -> Any:
        store_entered.set()
        await resume_store.wait()
        return await load(*args, **kwargs)

    async def mark_receipt(*args: Any, **kwargs: Any) -> bool:
        receipt_entered.set()
        return await record(*args, **kwargs)

    with monkeypatch.context() as patches:
        async with asyncio.TaskGroup() as tasks:
            try:
                async with asyncio.timeout(5):
                    if case == "superseded_read":
                        request = tasks.create_task(
                            _request(admin, "panel", entry_id=entry.entry_id)
                        )
                    else:
                        request = tasks.create_task(
                            _request(
                                admin,
                                "select_auto",
                                entry_id=entry.entry_id,
                                expected_catalog_revision=7,
                                confirm=True,
                            )
                        )
                    await request_entered.wait()
                    patches.setattr(library.store, "async_load", hold_store)
                    patches.setattr(library, "async_record_catalog", mark_receipt)
                    tasks.create_task(_save(writer, YAML + "# independent write\n"))
                    await store_entered.wait()
                    reply_permitted.set()
                    await receipt_entered.wait()
                    if case == "disconnected":
                        await _disconnect_native(hass, entry.entry_id, live)
                    elif case == "superseded_read":
                        replacement = await hass_ws_client(
                            hass, hass_read_only_access_token
                        )
                        await replacement.send_json_auto_id(HELLO)
                        assert (await _receive(replacement))["success"]
            finally:
                reply_permitted.set()
                resume_store.set()

    if case != "superseded_read":
        reply = request.result()
        assert reply["success"], reply
        assert reply["result"]["result"]["status"]["rollback_ref"] == ref
    await _assert_rollback_preserved(admin, key)
    if case == "disconnected":
        hass.data[DOMAIN].pop(DATA_PROFILES)
        await async_setup_device_profiles(hass)
        await _assert_rollback_preserved(admin, key)


def _selection_receipt(
    revision: int, rollback_ref: dict[str, str] | None = None
) -> dict[str, Any]:
    status = _catalog(revision, rollback_ref)
    del status["profiles"]
    return {
        "outcome": "applied",
        "result": {"ok": True, "catalog_revision": revision, "status": status},
    }


@pytest.fixture
async def second_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
) -> tuple[MockConfigEntry, SessionPanel]:
    other_did = "e" * 64
    other = MockConfigEntry(
        domain=DOMAIN, title="Hall", data={CONF_ADDRESS: "127.0.0.1:1"}
    )
    other.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(
            return_value=replace(HEALTH, panel_id="beta", discovery_id=other_did)
        ),
    ):
        await _load_entry(hass, other)
    other_panel = await _connect_panel(
        hass,
        hass_ws_client,
        hass_client,
        session_panels,
        other,
        hass_read_only_user.id,
        hass_read_only_access_token,
        HELLO | {"did": other_did},
    )
    return other, other_panel


async def test_delete_waits_for_neither_panel_but_retains_late_rollback(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    second_panel: tuple[MockConfigEntry, SessionPanel],
) -> None:
    other, other_panel = second_panel
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()

    original = (await _save(admin))["profile"]
    key, ref = original["key"], original["ref"]
    settled_first = asyncio.Event()
    settled_second = asyncio.Event()

    async def first_selection(event: dict[str, Any]) -> dict[str, Any]:
        await settled_first.wait()
        return _selection_receipt(8)

    async def late_selection(event: dict[str, Any]) -> dict[str, Any]:
        await settled_second.wait()
        return _selection_receipt(81, ref)

    async def first_inventory(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": _catalog(9, None)}

    live.answers.update(
        {"profiles.select": first_selection, "profiles": first_inventory}
    )
    other_panel.answers["profiles.select"] = late_selection
    first_browser = await hass_ws_client(hass)
    closing_browser = await hass_ws_client(hass)

    async def assert_delete_conflicts() -> None:
        generation = (await _ok(admin, "list"))["generation"]
        deletion = await _request(
            admin, "delete", key=key, expected_generation=generation
        )
        assert (
            not deletion["success"] and deletion["error"]["code"] == "profile_conflict"
        )
        assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML

    async with asyncio.TaskGroup() as requests:
        first = requests.create_task(
            _ok(
                first_browser,
                "select_auto",
                entry_id=entry.entry_id,
                expected_catalog_revision=7,
                confirm=True,
            )
        )
        try:
            async with asyncio.timeout(5):
                await closing_browser.send_json_auto_id(
                    {
                        "type": f"{DOMAIN}/profiles",
                        "action": "select_auto",
                        "entry_id": other.entry_id,
                        "expected_catalog_revision": 7,
                        "confirm": True,
                    }
                )
                await live.event("profiles.select")
                await other_panel.event("profiles.select")
                await assert_delete_conflicts()

                independent = (await _save(admin, YAML + "# independent write\n"))[
                    "profile"
                ]
                assert independent["key"] != key
                settled_first.set()
                assert (await first)["result"]["status"]["rollback_ref"] is None
                assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
                    "catalog"
                ] == _catalog(9, None)
                await closing_browser.close()
                await assert_delete_conflicts()
                previous_replies = len(other_panel.results)
        finally:
            settled_first.set()
            settled_second.set()

    async with asyncio.timeout(5):
        while len(other_panel.results) == previous_replies:
            other_panel.acknowledged.clear()
            await other_panel.acknowledged.wait()
        assert other_panel.results[previous_replies]["success"]
        await hass.async_block_till_done()

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    catalog = _catalog(7, None)

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    other_panel.answers["profiles"] = inspect
    for revision in (7, 81):
        catalog = _catalog(revision, None)
        assert (await _ok(admin, "panel", entry_id=other.entry_id))[
            "catalog"
        ] == catalog
        await _assert_rollback_preserved(admin, key)
    catalog = _catalog(82, None)
    assert (await _ok(admin, "panel", entry_id=other.entry_id))["catalog"] == catalog
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    assert not (await _request(admin, "get", key=key))["success"]
    assert (await _ok(admin, "get", key=independent["key"]))["profile"][
        "yaml"
    ] == independent["yaml"]


async def test_native_request_during_primary_delete_write_never_reaches_panel(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    key = (await _save(admin))["profile"]["key"]
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    panel_admin = await hass_ws_client(hass)
    library = hass.data[DOMAIN][DATA_PROFILES]
    save = library.store.async_save
    write_entered = asyncio.Event()
    finish_write = asyncio.Event()

    async def hold_write(document: dict[str, Any]) -> None:
        await save(document)
        write_entered.set()
        await finish_write.wait()

    async def answer_selection(event: dict[str, Any]) -> dict[str, Any]:
        return _selection_receipt(8)

    async def select() -> dict[str, Any]:
        return await _request(
            panel_admin,
            "select_auto",
            entry_id=entry.entry_id,
            expected_catalog_revision=7,
            confirm=True,
        )

    live.answers["profiles.select"] = answer_selection
    with monkeypatch.context() as patches:
        patches.setattr(library.store, "async_save", hold_write)
        async with asyncio.TaskGroup() as requests:
            delete = requests.create_task(
                _request(
                    admin, "delete", key=key, expected_generation=before["generation"]
                )
            )
            try:
                async with asyncio.timeout(5):
                    await write_entered.wait()
                    selected = requests.create_task(select())
                    panel_event = requests.create_task(live.event("profiles.select"))
                    done, _ = await asyncio.wait(
                        {selected, panel_event}, return_when=asyncio.FIRST_COMPLETED
                    )
                    assert panel_event not in done, (
                        "Select Auto reached the panel during Delete"
                    )
                    panel_event.cancel()
                    response = selected.result()
                    assert (
                        not response["success"]
                        and response["error"]["code"] == "profile_conflict"
                    )
            finally:
                finish_write.set()

    assert delete.result()["success"], delete.result()
    assert delete.result()["result"]["generation"] == before["generation"] + 1
    assert not any(event.get("op") == "profiles.select" for event in live.events)
    assert (await select())["success"]
    assert (await live.event("profiles.select"))["op"] == "profiles.select"
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


async def test_failed_second_panel_receipt_keeps_rollback_until_its_own_clean_scan(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    second_panel: tuple[MockConfigEntry, SessionPanel],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other, other_panel = second_panel
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    original = (await _save(admin))["profile"]
    key, ref = original["key"], original["ref"]
    assert _can_delete(await _ok(admin, "list"), key)
    store = hass.data[DOMAIN][DATA_PROFILES].store
    write = store._async_write_data
    fail_next_write = False
    failed = False

    async def fail_receipt_write(document: dict[str, Any]) -> None:
        nonlocal fail_next_write, failed
        if fail_next_write:
            fail_next_write = False
            failed = True
            raise WriteError("could not persist the second panel's receipt")
        await write(document)

    async def first_receipt(event: dict[str, Any]) -> dict[str, Any]:
        return _selection_receipt(113, ref)

    async def second_receipt(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal fail_next_write
        fail_next_write = True
        return _selection_receipt(914, ref)

    async def select(target: MockConfigEntry, revision: int) -> dict[str, Any]:
        return await _request(
            admin,
            "select_auto",
            entry_id=target.entry_id,
            expected_catalog_revision=revision,
            confirm=True,
        )

    live.answers["profiles.select"] = first_receipt
    other_panel.answers["profiles.select"] = second_receipt
    first = await select(entry, 112)
    assert first["success"], first
    assert first["result"]["result"]["status"]["rollback_ref"] == ref
    with monkeypatch.context() as fault:
        fault.setattr(store, "_async_write_data", fail_receipt_write)
        second = await select(other, 913)
    assert failed
    assert not second["success"] and second["error"]["code"] == "profile_unavailable"

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)

    async def clean_first(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": _catalog(127, None)}

    second_inventory = _catalog(912, None)

    async def clean_second(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": second_inventory}

    live.answers["profiles"] = clean_first
    other_panel.answers["profiles"] = clean_second
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == _catalog(
        127, None
    )
    await _assert_rollback_preserved(admin, key)

    independent_yaml = YAML.replace("owner-test", "independent")
    independent = (await _save(admin, independent_yaml))["profile"]
    await _assert_rollback_preserved(admin, key)

    assert (await _ok(admin, "panel", entry_id=other.entry_id))["catalog"] == (
        second_inventory
    )
    await _assert_rollback_preserved(admin, key)
    second_inventory = _catalog(915, None)
    assert (await _ok(admin, "panel", entry_id=other.entry_id))["catalog"] == (
        second_inventory
    )
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    assert not (await _request(admin, "get", key=key))["success"]
    assert (await _ok(admin, "get", key=independent["key"]))["profile"][
        "yaml"
    ] == independent_yaml


@pytest.mark.parametrize(
    "lost_mutation", [False, True], ids=["read-only", "with-lost-mutation"]
)
async def test_lost_inspect_allows_same_revision_to_settle_read_custody(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    lost_mutation: bool,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    key = (await _save(admin))["profile"]["key"]
    caller = await hass_ws_client(hass)
    catalog = _catalog(7, None)

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def reconnect() -> SessionPanel:
        replacement = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
        )
        replacement.answers["profiles"] = inspect
        return replacement

    async def lose_reply(
        connection: SessionPanel, action: str, op: str, **args: Any
    ) -> None:
        calls_before = sum(event.get("op") == op for event in connection.events)

        async def disconnect(event: dict[str, Any]) -> dict[str, Any]:
            await _disconnect_native(hass, entry.entry_id, connection)
            raise asyncio.CancelledError

        connection.answers[op] = disconnect
        async with asyncio.timeout(5):
            request = await _request(caller, action, entry_id=entry.entry_id, **args)
        assert (
            not request["success"] and request["error"]["code"] == "profile_unavailable"
        )
        assert (
            sum(event.get("op") == op for event in connection.events)
            == calls_before + 1
        )

    live.answers["profiles"] = inspect
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    assert _can_delete(await _ok(admin, "list"), key)
    if lost_mutation:
        await lose_reply(
            live,
            "select_auto",
            "profiles.select",
            expected_catalog_revision=7,
            confirm=True,
        )
        live = await reconnect()
    await lose_reply(live, "panel", "profiles")

    await hass.async_block_till_done()
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    await reconnect()
    for _ in range(2):
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
    if lost_mutation:
        await _assert_rollback_preserved(admin, key)
        catalog["catalog_revision"] = 8
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
    before = await _ok(admin, "list")
    deleted = await _request(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    assert deleted["success"], (_can_delete(before, key), deleted)
    assert _can_delete(before, key)
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize("fault_phase", ["none", "receipt", "preflight"])
async def test_inspect_receipt_preserves_exact_rollback_after_reload(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
    fault_phase: str,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    original = (await _save(admin))["profile"]
    key, ref = original["key"], original["ref"]
    assert _can_delete(await _ok(admin, "list"), key)
    store = hass.data[DOMAIN][DATA_PROFILES].store
    write = Store._async_write_data
    catalog = _catalog(8, ref)
    sent_receipt = False
    failed = False

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal sent_receipt
        sent_receipt = True
        return {"outcome": "applied", "result": catalog}

    async def fail_write(storage: Store[Any], document: dict[str, Any]) -> None:
        nonlocal failed
        fail_preflight = fault_phase == "preflight" and storage.key.startswith(
            store.key
        )
        fail_receipt = storage is store and sent_receipt and not failed
        if fail_preflight or (fault_phase == "receipt" and fail_receipt):
            failed = True
            raise WriteError("could not persist the Inspect evidence")
        await write(storage, document)

    live.answers["profiles"] = answer
    if fault_phase == "preflight":
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
        await _save(admin, YAML.replace("owner-test", "independent"))
        sent_receipt = False
        catalog = _catalog(9, ref)
    received_before = sum(event.get("op") == "profiles" for event in live.events)
    with monkeypatch.context() as fault:
        if fault_phase != "none":
            fault.setattr(Store, "_async_write_data", fail_write)
        inspected = await _request(admin, "panel", entry_id=entry.entry_id)
    if fault_phase == "preflight":
        await hass.async_block_till_done()
        assert not sent_receipt
        assert sum(event.get("op") == "profiles" for event in live.events) == (
            received_before
        )
    else:
        assert sent_receipt
    if fault_phase != "none":
        assert failed
        assert not inspected["success"]
        assert inspected["error"]["code"] == "profile_unavailable"
    else:
        assert inspected["success"]
        assert inspected["result"]["catalog"] == catalog

    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    await _assert_rollback_preserved(admin, key)

    catalog = _catalog(10, None)
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize("requests", [1, 2], ids=["one", "overlapping"])
async def test_unchanged_selections_allow_complete_same_revision_to_release_yaml(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    requests: int,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    key = (await _save(admin))["profile"]["key"]
    catalog = _catalog(7, None)

    async def inventory(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def select(browser: Any) -> dict[str, Any]:
        return await _ok(
            browser,
            "select_auto",
            entry_id=entry.entry_id,
            expected_catalog_revision=7,
            confirm=True,
        )

    live.answers["profiles"] = inventory
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    assert _can_delete(await _ok(admin, "list"), key)

    browsers = [admin]
    if requests == 2:
        browsers.append(await hass_ws_client(hass))
    unchanged = _selection_receipt(7)
    unchanged["result"].update(
        restart_required=False,
        presentation_code="profile-selection-unchanged",
        presentation_params={},
    )
    # Receive both commands on the panel socket before sending either result.
    assert live.task is not None
    live.task.cancel()
    await asyncio.gather(live.task, return_exceptions=True)
    try:
        async with asyncio.TaskGroup() as group:
            selections = [group.create_task(select(browser)) for browser in browsers]
            commands = []
            while len(commands) < requests:
                message = await _receive(live.ws)
                if message["type"] != "event":
                    continue
                event = message["event"]
                assert event["op"] == "profiles.select"
                assert event["args"]["expected_catalog_revision"] == 7
                assert event["args"]["auto"] is True
                commands.append(event)
            assert len({command["command_id"] for command in commands}) == requests
            for command in reversed(commands):
                await live.send_result(command, **unchanged)
    finally:
        live.task = asyncio.create_task(live.run())

    for selection in selections:
        receipt = selection.result()["result"]
        assert receipt["presentation_code"] == "profile-selection-unchanged"
        assert receipt["catalog_revision"] == 7

    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    before = await _ok(admin, "list")
    deletion = await _request(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    assert _can_delete(before, key) and deletion["success"], deletion
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


def _backup_with_profile(ref: dict[str, str]) -> bytes:
    contents = _entries(_archive("2026-11-01T00:00:00Z"))
    manifest = json.loads(contents["manifest.json"])
    contents["manifest.json"] = json.dumps({**manifest, "owner_profile": ref}).encode()
    archive = BytesIO()
    with ZipFile(archive, "w") as backup_file:
        for name, data in contents.items():
            backup_file.writestr(name, data)
    return archive.getvalue()


@pytest.mark.parametrize("fault_phase", ["none", "primary", "both"])
async def test_removed_panel_backup_keeps_cold_rollback_yaml_until_expiry(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    monkeypatch: pytest.MonkeyPatch,
    freezer: FrozenDateTimeFactory,
    fault_phase: str,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    freezer.move_to("2026-11-01T00:00:00Z")
    original = (await _save(admin))["profile"]
    key, ref = original["key"], original["ref"]
    assert _can_delete(await _ok(admin, "list"), key)
    backups = async_get_panel_backups(hass)
    assert backups is not None
    snapshot = await backups.async_add(
        entry.entry_id, _backup_with_profile(ref), trigger=TRIGGER_MANUAL
    )

    store = hass.data[DOMAIN][DATA_PROFILES].store
    write = Store._async_write_data
    sent = False
    failed: set[str] = set()

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal sent
        sent = True
        return {"outcome": "applied", "result": _catalog(8, ref)}

    async def fail_write(storage: Store[Any], document: dict[str, Any]) -> None:
        target = storage is store or (
            fault_phase == "both" and storage.key.startswith(store.key)
        )
        if sent and target and storage.key not in failed:
            failed.add(storage.key)
            raise WriteError("could not store the Inspect receipt")
        await write(storage, document)

    live.answers["profiles"] = inspect
    with monkeypatch.context() as fault:
        if fault_phase != "none":
            fault.setattr(Store, "_async_write_data", fail_write)
        inspected = await _request(admin, "panel", entry_id=entry.entry_id)
    assert sent
    assert len(failed) == {"none": 0, "primary": 1, "both": 2}[fault_phase]
    assert inspected["success"] is (fault_phase == "none"), inspected
    if fault_phase != "none":
        assert inspected["error"]["code"] == "profile_unavailable"
    await _assert_rollback_preserved(admin, key)

    await hass.config_entries.async_remove(entry.entry_id)
    assert hass.config_entries.async_get_entry(entry.entry_id) is None
    assert [kept.id for kept in backups.snapshots(entry.entry_id)] == [snapshot.id]
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)
    await _assert_rollback_preserved(admin, key)

    freezer.move_to("2026-12-02T00:00:00Z")
    await backups.async_prune()
    assert not backups.snapshots(entry.entry_id)
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize("retained_backup", [True, False], ids=["backup", "no-backup"])
async def test_queued_panel_export_preserves_yaml_for_retained_backup(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    retained_backup: bool,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    browser = await hass_ws_client(hass)
    saved = (await _save(admin))["profile"]
    key, ref = saved["key"], saved["ref"]
    assert _can_delete(await _ok(admin, "list"), key)
    backups = async_get_panel_backups(hass)
    assert backups is not None
    if retained_backup:
        await backups.async_add(
            entry.entry_id, _backup_with_profile(ref), trigger=TRIGGER_MANUAL
        )

    library = hass.data[DOMAIN][DATA_PROFILES]
    record = library.async_record_catalog
    recording, resume = asyncio.Event(), asyncio.Event()

    async def delay_receipt(*args: Any, **kwargs: Any) -> bool:
        recording.set()
        await resume.wait()
        return await record(*args, **kwargs)

    async def export(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "outcome": "applied",
            "result": {"blob": await live.upload(event, saved["yaml"].encode())},
        }

    live.answers["profiles.revision"] = export
    with monkeypatch.context() as patches:
        patches.setattr(library, "async_record_catalog", delay_receipt)
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            tasks.create_task(
                _ui(
                    browser,
                    entry.entry_id,
                    {
                        "op": "profiles.revision",
                        "kind": "manage",
                        "command_id": "removal-queue",
                        "args": ref,
                    },
                    answer_seconds=10,
                )
            )
            try:
                await recording.wait()
                before = await _ok(admin, "list")
                blocked = await _request(
                    admin, "delete", key=key, expected_generation=before["generation"]
                )
                assert (
                    not blocked["success"]
                    and blocked["error"]["code"] == "profile_conflict"
                )
                await hass.config_entries.async_remove(entry.entry_id)
                assert hass.config_entries.async_get_entry(entry.entry_id) is None
            finally:
                resume.set()
    assert bool(backups.snapshots(entry.entry_id)) is retained_backup
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)

    if retained_backup:
        await _assert_rollback_preserved(admin, key)
        delete_after = backups.delete_after(entry.entry_id)
        assert delete_after is not None
        expiry = datetime.fromisoformat(delete_after)
        with monkeypatch.context() as patches:
            patches.setattr(dt_util, "utcnow", lambda: expiry)
            await backups.async_prune()
        assert not backups.snapshots(entry.entry_id)
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize(
    ("action", "op", "code"),
    [
        ("rollback", "profiles.rollback", "approval_denied"),
        ("rollback", "profiles.rollback", "approval_timeout"),
        ("select_auto", "profiles.select", "approval_denied"),
        pytest.param("rollback", "profiles.rollback", None, id="missing-final-reply"),
    ],
)
async def test_native_approval_refusal_releases_only_the_confirmed_attempt(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    action: str,
    op: str,
    code: str | None,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    key = (await _save(admin))["profile"]["key"]
    bundled = {
        "ref": {"id": "generic", "revision": "0" * 64},
        "origin": "bundled",
        "schema": 2,
        "compatible": True,
    }
    catalog = {
        **_catalog(7, bundled["ref"]),
        "selection": {"mode": "pinned", "ref": bundled["ref"]},
        "profiles": [bundled],
        "active": bundled,
    }

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def approval(event: dict[str, Any]) -> dict[str, Any]:
        await live.pending_approval(event)
        if code is None:
            await _disconnect_native(hass, entry.entry_id, live)
            raise asyncio.CancelledError
        return {"outcome": "refused", "code": code, "status": 400}

    live.answers.update({"profiles": inspect, op: approval})
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    assert _can_delete(await _ok(admin, "list"), key)
    async with asyncio.timeout(5):
        attempt = await _request(
            admin,
            action,
            entry_id=entry.entry_id,
            expected_catalog_revision=7,
            confirm=True,
        )
    event = await live.event(op)
    assert event["args"]["expected_catalog_revision"] == 7
    if code is None:
        assert (
            not attempt["success"] and attempt["error"]["code"] == "profile_unavailable"
        )
        replacement = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
        )
        replacement.answers["profiles"] = inspect
    else:
        assert attempt["success"], attempt
        assert attempt["result"] == {"outcome": "refused", "code": code, "status": 400}

    for _ in range(2):
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
    if code is None:
        await _assert_rollback_preserved(admin, key)
        catalog["catalog_revision"] = 8
        await _ok(admin, "panel", entry_id=entry.entry_id)

    before = await _ok(admin, "list")
    deleted = await _request(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    assert deleted["success"], (_can_delete(before, key), deleted)
    assert _can_delete(before, key)
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize(
    ("receipt", "disconnect"),
    [
        ("unavailable", False),
        ("persist_failed", False),
        ("staged", False),
        pytest.param("unavailable", True, id="disconnected-unavailable"),
        pytest.param("persist_failed", True, id="disconnected-persist-failed"),
    ],
)
async def test_rollback_receipt_releases_only_when_no_change_is_known(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    monkeypatch: pytest.MonkeyPatch,
    receipt: str,
    disconnect: bool,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()
    key = (await _save(admin))["profile"]["key"]
    catalog = _catalog(7, None)
    dispatched = asyncio.Event()
    may_reply = asyncio.Event()
    if not disconnect:
        may_reply.set()

    async def inspect(event: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "applied", "result": catalog}

    async def rollback(event: dict[str, Any]) -> dict[str, Any]:
        assert event["args"]["expected_catalog_revision"] == 7
        dispatched.set()
        await may_reply.wait()
        if receipt == "staged":
            response = _selection_receipt(8)
            response["status"] = 202
            response["result"].update(
                restart_required=True,
                presentation_code="profile-selection-staged",
                presentation_params={},
            )
            return response
        status = dict(catalog)
        del status["profiles"]
        unavailable = receipt == "unavailable"
        issue = {
            "severity": "error",
            "path": "last_known_good" if unavailable else "activation",
            "message": "No previous proven selection is available."
            if unavailable
            else "Could not persist the staged selection.",
            "presentation_code": "rollback-unavailable"
            if unavailable
            else "selection-persist-failed",
            "presentation_params": {},
        }
        return {
            "outcome": "refused",
            "code": "invalid_value",
            "status": 422,
            "result": {
                "ok": False,
                "error": "profile-mutation-rejected",
                "catalog_revision": 7,
                "status": status,
                "issues": [issue],
            },
        }

    live.answers.update({"profiles": inspect, "profiles.rollback": rollback})
    assert (await _ok(admin, "panel", entry_id=entry.entry_id))["catalog"] == catalog
    assert _can_delete(await _ok(admin, "list"), key)

    async def request_rollback() -> dict[str, Any]:
        return await _ok(
            admin,
            "rollback",
            entry_id=entry.entry_id,
            expected_catalog_revision=7,
            confirm=True,
        )

    if disconnect:
        library = hass.data[DOMAIN][DATA_PROFILES]
        record = library.async_record_catalog
        received = asyncio.Event()

        async def mark_receipt(*args: Any, **kwargs: Any) -> bool:
            received.set()
            return await record(*args, **kwargs)

        with monkeypatch.context() as patches:
            async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                request = tasks.create_task(request_rollback())
                await dispatched.wait()
                async with library._lock:
                    patches.setattr(library, "async_record_catalog", mark_receipt)
                    may_reply.set()
                    await received.wait()
                    await _disconnect_native(hass, entry.entry_id, live)
        rolled = request.result()
        replacement = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
        )
        replacement.answers["profiles"] = inspect
    else:
        rolled = await request_rollback()
    if receipt == "staged":
        assert rolled["outcome"] == "applied"
        assert rolled["result"]["restart_required"] is True
    else:
        assert rolled["outcome"] == "refused" and rolled["status"] == 422
        assert rolled["result"]["issues"][0]["presentation_code"] == (
            "rollback-unavailable"
            if receipt == "unavailable"
            else "selection-persist-failed"
        )
    for _ in range(2):
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
    if receipt != "unavailable":
        await _assert_rollback_preserved(admin, key)
        catalog = _catalog(9, None)
        assert (await _ok(admin, "panel", entry_id=entry.entry_id))[
            "catalog"
        ] == catalog
    before = await _ok(admin, "list")
    assert _can_delete(before, key)
    await _ok(admin, "delete", key=key, expected_generation=before["generation"])
    missing = await _request(admin, "get", key=key)
    assert not missing["success"] and missing["error"]["code"] == "profile_invalid"
