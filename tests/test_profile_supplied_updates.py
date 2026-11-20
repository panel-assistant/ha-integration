"""Uncustomised native Auto joins supplied updates without changing its selection."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_library
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import (
    ProfileConvergence,
    async_get_profile_convergence,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary, _profile
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_device_profiles import YAML, _ok, _save, admin, library
from .test_embed import HELLO, WsClientFactory, _connect_panel
from .test_profile_convergence import (
    NativeProfiles,
    SessionPanel,
    entry,
    live,
    native,
    panel,
    session_panels,
)


async def stop_setup_worker(hass: HomeAssistant) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()


def supplied(
    profiles: ProfileLibrary, profile_id: str = "nspanel-pro"
) -> dict[str, Any]:
    stock = next(p for p in profiles.view()["profiles"] if p["ref"]["id"] == profile_id)
    return profiles.get(stock["key"])


def catalog(stock: dict[str, Any]) -> dict[str, Any]:
    summary = {
        "ref": stock["ref"],
        "origin": "bundled",
        "compatible": True,
        "matches_this_device": True,
    }
    return {
        "catalog_revision": 7,
        "profiles": [deepcopy(summary)],
        "selection": {"mode": "auto"},
        "active": deepcopy(summary),
        "activation": {"state": "active"},
    }


@pytest.mark.parametrize("pinned", [False, True])
async def test_supplied_auto_is_durable_current_without_native_selection_or_restart(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    pinned: bool,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles)
    observed = catalog(stock)
    if pinned:
        observed["selection"] = {"mode": "pinned", "ref": stock["ref"]}
    native.status = deepcopy(observed)

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    live.answers["profiles"] = answer
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "current"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == status["applied_ref"] == stock["ref"]
        assert profiles.view()["assignments"] == []
        assert native.applies == []
        assert native.status["selection"] == observed["selection"]
        assert {
            e["op"] for e in live.events if e.get("op", "").startswith("profiles")
        } == {"profiles", "profiles.managed_status"}
        restored = ProfileLibrary(hass)
        await restored.async_load()
        assert restored.view()["writable"]
        assert restored.convergence(entry.entry_id) == status
        await live.ws.close()
        await hass.async_block_till_done(wait_background_tasks=True)
        offline = profiles.convergence(entry.entry_id)
        assert offline["state"] == "offline"
        assert offline["source"] == "supplied"
        assert offline["desired_ref"] == offline["applied_ref"] == stock["ref"]
    finally:
        await worker.async_stop()


@pytest.mark.parametrize(
    "change", ["custom", "pin", "ambiguous", "unsettled", "incompatible", "missing"]
)
async def test_only_verified_uncustomised_auto_gets_an_implicit_default(
    hass: HomeAssistant, library: None, entry: MockConfigEntry, change: str
) -> None:
    profiles = await async_get_profile_library(hass)
    observed = catalog(supplied(profiles))
    if change == "custom":
        observed["active"]["origin"] = "imported"
    elif change == "pin":
        old_ref = {"id": observed["active"]["ref"]["id"], "revision": "e" * 64}
        observed["active"]["ref"] = old_ref
        observed["profiles"][0]["ref"] = old_ref
        observed["selection"] = {"mode": "pinned", "ref": old_ref}
    elif change == "ambiguous":
        observed["profiles"].append(
            {**observed["profiles"][0], "ref": {"id": "other", "revision": "b" * 64}}
        )
        observed["active"] = None
    elif change == "unsettled":
        observed["activation"]["state"] = "applying"
    elif change == "incompatible":
        observed["active"]["compatible"] = False
    else:
        observed["active"] = None
    assert await profiles.async_follow_intent(entry.entry_id, observed) is None
    assert profiles.convergence(entry.entry_id)["state"] == "unassigned"


async def test_distribution_update_survives_reload_and_keeps_original_bytes(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profiles = await async_get_profile_library(hass)
    old = supplied(profiles)
    first = await profiles.async_follow_intent(entry.entry_id, catalog(old))
    assert first is not None
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"]
    following = await restored.async_follow_intent(entry.entry_id, catalog(old))
    assert following is not None
    assert following["ref"] == newer["ref"]
    assert following["sequence"] > first["sequence"]
    assert restored.get(old["key"])["yaml"] == old["yaml"]
    saved = await Store(hass, 1, f"{DOMAIN}.device_profiles").async_load()
    assert old["yaml"] in saved["retained"]
    assert newer["yaml"] in saved["retained"]
    again = ProfileLibrary(hass)
    await again.async_load()
    assert again.view()["writable"]
    assert (await again.async_follow_intent(entry.entry_id, None))["ref"] == newer[
        "ref"
    ]


async def test_explicit_type_and_panel_choices_win_over_supplied_default(
    hass: HomeAssistant, library: None, entry: MockConfigEntry
) -> None:
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles)
    observed = catalog(stock)
    saved = (await profiles.async_save(YAML, profiles.generation))["profile"]
    await profiles.async_assign(
        "type", stock["ref"]["id"], saved["key"], profiles.generation
    )
    intent = await profiles.async_follow_intent(entry.entry_id, observed)
    assert intent["source"] == "type"
    assert intent["ref"] == saved["ref"]
    await profiles.async_assign(
        "panel", entry.entry_id, stock["key"], profiles.generation
    )
    intent = await profiles.async_follow_intent(entry.entry_id, observed)
    assert intent["source"] == "panel"
    assert intent["ref"] == stock["ref"]


@pytest.mark.parametrize(
    ("scope", "clear_when", "stock_id", "overlap_id"),
    [
        ("panel", "online", "nspanel-pro", None),
        ("type", "online", "nspanel-pro", None),
        ("type", "offline", "nspanel-pro", None),
        ("panel", "local-selection", "nspanel-pro", None),
        ("panel", "different-receipt", "nspanel-pro", None),
        ("panel", "offline", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "online", "shelly-wall-display-xl", "shelly-wall-display-v2"),
        ("panel", "unknown-auto", "meta-portal-10-gen2", "meta-portal"),
        ("type", "superseded", "nspanel-pro", None),
        ("panel", "superseded-foreign", "nspanel-pro", None),
    ],
)
async def test_clear_applied_assignment_restores_supplied_following(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    session_panels: list[SessionPanel],
    scope: str,
    clear_when: str,
    stock_id: str,
    overlap_id: str | None,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles, stock_id)
    native.status = catalog(stock)
    if overlap_id is not None:
        # Both assets match on Portal omni and Shelly blake. The real native
        # branch priorities choose the active stock record before the override.
        overlap = supplied(profiles, overlap_id)
        native.status["profiles"].insert(0, catalog(overlap)["profiles"][0])
    custom = (await _save(admin))["profile"]
    if clear_when == "unknown-auto":
        other_ref = {"id": "local-custom", "revision": "c" * 64}
        native.status.update(
            selection={"mode": "pinned", "ref": other_ref},
            active={"ref": other_ref, "origin": "imported", "compatible": True},
        )
    newer = _profile(stock["yaml"] + "\n# Next distribution revision\n", "stock")
    native_profiles = {p["yaml"]: p for p in (stock, custom, newer)}

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        args = deepcopy(event["args"])
        assert args["expected_catalog_revision"] == native.status["catalog_revision"]
        native.applies.append(args)
        profile = native_profiles[args["body"]]
        ref = profile["ref"]
        native.receipt = {
            k: args[k] for k in ("assignment_id", "intent_id", "sequence")
        }
        native.receipt.update(ref=ref, state="applied")
        native.status["catalog_revision"] += 1
        native.status.update(
            selection={"mode": "pinned", "ref": ref},
            active={
                "ref": ref,
                "origin": "bundled" if profile is stock else "imported",
                "compatible": True,
            },
        )
        return native.result()

    async def assign(key: str | None) -> None:
        await _ok(
            admin,
            "assign",
            scope=scope,
            target=entry.entry_id if scope == "panel" else stock["ref"]["id"],
            key=key,
            expected_generation=(await _ok(admin, "list"))["generation"],
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    live.answers["profiles.managed_apply"] = apply
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert profiles.convergence(entry.entry_id)["state"] == (
            "unassigned" if clear_when == "unknown-auto" else "current"
        )
        await assign(custom["key"])
        assert profiles.convergence(entry.entry_id)["state"] == "applied"
        assert native.status["selection"] == {"mode": "pinned", "ref": custom["ref"]}
        if scope == "panel":
            # Exercise both an already-refreshed catalogue and a clear before
            # the worker has observed the new native pin.
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)

        if clear_when == "local-selection":
            # A different local pin chosen after the managed apply must survive
            # clearing PA's old assignment, even before PA sees the new pin.
            local_ref = {"id": "local-custom", "revision": "c" * 64}
            native.status["catalog_revision"] += 1
            native.status["selection"]["ref"] = local_ref
            native.status["active"]["ref"] = local_ref
        offline = clear_when in {"offline", "superseded", "superseded-foreign"}
        if offline:
            await live.ws.close()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert profiles.convergence(entry.entry_id)["state"] == "offline"
        if clear_when.startswith("superseded"):
            successor = (
                await _ok(
                    admin,
                    "save",
                    yaml=YAML.replace("1.0.0", "1.0.1"),
                    edit_key=custom["key"],
                    expected_generation=(await _ok(admin, "list"))["generation"],
                )
            )["profile"]
            assert (
                profiles.convergence(entry.entry_id)["desired_ref"] == successor["ref"]
            )
            assert native.status["selection"]["ref"] == custom["ref"]
        if clear_when in {"different-receipt", "superseded-foreign"}:
            # The same YAML may be pinned by an operation we did not issue.
            assert native.receipt is not None
            native.receipt["intent_id"] = "f" * 64

        await assign(None)
        if offline:
            assert native.status["selection"]["ref"] == custom["ref"]
            assert profiles.convergence(entry.entry_id)["state"] == "offline"
            unsubscribe()
            await worker.async_stop()
            profiles = ProfileLibrary(hass)
            await profiles.async_load()
            worker = ProfileConvergence(hass, profiles)
            unsubscribe = profiles.async_listen(worker.changed)
            await worker.async_start()
            reconnected = await _connect_panel(
                hass,
                hass_ws_client,
                hass_client,
                session_panels,
                entry,
                hass_read_only_user.id,
                hass_read_only_access_token,
                {**HELLO, "managed_profiles": {"version": 1}},
            )
            native.serve(reconnected)
            reconnected.answers["profiles.managed_apply"] = apply
            await hass.async_block_till_done(wait_background_tasks=True)
        if clear_when in {
            "different-receipt",
            "local-selection",
            "superseded-foreign",
            "unknown-auto",
        }:
            assert native.status["selection"]["ref"] == (
                local_ref if clear_when == "local-selection" else custom["ref"]
            )
            assert profiles.convergence(entry.entry_id)["state"] == "unassigned"
            assert [a["body"] for a in native.applies] == [custom["yaml"]]
            return
        assert native.status["selection"]["ref"] == stock["ref"]
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "applied"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == status["applied_ref"] == stock["ref"]
    finally:
        unsubscribe()
        await worker.async_stop()

    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    restored = ProfileLibrary(hass)
    await restored.async_load()
    worker = ProfileConvergence(hass, restored)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert restored.convergence(entry.entry_id)["applied_ref"] == newer["ref"]
        assert native.status["selection"]["ref"] == newer["ref"]
        assert [a["body"] for a in native.applies] == [
            custom["yaml"],
            stock["yaml"],
            newer["yaml"],
        ]
    finally:
        await worker.async_stop()


async def test_older_native_has_supplied_target_and_unsupported_status_without_mutation(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles)
    observed = catalog(stock)
    session = async_get_sessions(hass).get(entry.entry_id)
    session.managed_profiles_offer = None

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    live.answers["profiles"] = answer
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "unsupported"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == status["applied_ref"] == stock["ref"]
        assert native.applies == []
        assert all(
            e.get("op") not in {"profiles.managed_apply", "profiles.managed_status"}
            for e in live.events
        )
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("initial_pin", [False, True])
async def test_changed_stock_applies_and_follows_our_pin_but_preserves_local_exception(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    monkeypatch: pytest.MonkeyPatch,
    initial_pin: bool,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    old = supplied(profiles)
    observed = catalog(old)
    if initial_pin:
        observed["selection"] = {"mode": "pinned", "ref": old["ref"]}
    native.status = deepcopy(observed)

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    live.answers["profiles"] = answer
    first_worker = ProfileConvergence(hass, profiles)
    await first_worker.async_start()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert profiles.convergence(entry.entry_id)["state"] == "current"
    assert native.applies == []
    await first_worker.async_stop()
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    restored = ProfileLibrary(hass)
    await restored.async_load()

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        args = deepcopy(event["args"])
        native.applies.append(args)
        assert args["body"] == newer["yaml"]
        native.receipt = {
            k: args[k] for k in ("assignment_id", "intent_id", "sequence")
        }
        native.receipt.update(ref=newer["ref"], state="applied")
        native.status.update(
            selection={"mode": "pinned", "ref": newer["ref"]},
            active={**observed["active"], "ref": newer["ref"], "origin": "imported"},
            activation={"state": "active"},
        )
        return native.result()

    live.answers["profiles.managed_apply"] = apply
    worker = ProfileConvergence(hass, restored)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = restored.convergence(entry.entry_id)
        assert status["state"] == "applied"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == status["applied_ref"] == newer["ref"]
        assert len(native.applies) == 1
        observed.update(deepcopy(native.status))
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert restored.convergence(entry.entry_id)["state"] == "applied"
        assert len(native.applies) == 1
        reloaded = ProfileLibrary(hass)
        await reloaded.async_load()
        assert (await reloaded.async_follow_intent(entry.entry_id, observed))[
            "ref"
        ] == newer["ref"]

        # A second distribution proves that an older cached pin cannot replace
        # the newer receipt's ownership anchor during the durable result commit.
        await worker.async_stop()
        newer = _profile(old["yaml"] + "\n# Second distribution revision\n", "stock")
        final = ProfileLibrary(hass)
        await final.async_load()
        worker = ProfileConvergence(hass, final)
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert final.convergence(entry.entry_id)["state"] == "applied"
        assert final.convergence(entry.entry_id)["desired_ref"] == newer["ref"]
        assert len(native.applies) == 2
        observed.update(deepcopy(native.status))
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert final.convergence(entry.entry_id)["state"] == "applied"
        restored = final

        # A deliberate unrelated local selection is not converted into a stock follower.
        observed["selection"] = {
            "mode": "pinned",
            "ref": {"id": "custom-local", "revision": "c" * 64},
        }
        observed["active"] = {**observed["active"], "ref": observed["selection"]["ref"]}
        native.status.update(deepcopy(observed))
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert restored.convergence(entry.entry_id)["state"] == "unassigned"
        assert len(native.applies) == 2
    finally:
        await worker.async_stop()


async def test_retention_limit_refuses_enrollment_before_corrupting_durable_state(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = supplied(await async_get_profile_library(hass))
    retained = [
        _profile(original["yaml"] + f"\n# retained {i}\n", "stock") for i in range(16)
    ]
    monkeypatch.setattr(profile_library, "_stock", lambda: retained)
    profiles = ProfileLibrary(hass)
    await profiles.async_load()
    for stock in retained:
        await profiles.async_assign(
            "panel", entry.entry_id, stock["key"], profiles.generation
        )
    await profiles.async_assign("panel", entry.entry_id, None, profiles.generation)
    latest = _profile(original["yaml"] + "\n# Latest distribution\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [latest])
    updated = ProfileLibrary(hass)
    await updated.async_load()
    assert updated.view()["writable"]
    store = Store(hass, 1, f"{DOMAIN}.device_profiles")
    before = await store.async_load()
    with pytest.raises(ValueError, match="16 per id"):
        await updated.async_follow_intent(entry.entry_id, catalog(latest))
    assert await store.async_load() == before
    assert updated.convergence(entry.entry_id)["state"] == "unassigned"
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"]


@pytest.mark.parametrize("owned_pin", [False, True])
@pytest.mark.parametrize("new_selection", ["custom", "supplied"])
async def test_fresh_native_snapshot_controls_supplied_eligibility_and_apply_fence(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    monkeypatch: pytest.MonkeyPatch,
    owned_pin: bool,
    new_selection: str,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    old = supplied(profiles)
    observed = catalog(old)
    if owned_pin:
        observed["selection"] = {"mode": "pinned", "ref": old["ref"]}
    original = await profiles.async_follow_intent(entry.entry_id, observed)
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    updated = ProfileLibrary(hass)
    await updated.async_load()
    observed["catalog_revision"] = 10
    if owned_pin:
        observed["active"]["origin"] = "imported"
    fresh = deepcopy(observed)
    fresh["catalog_revision"] = 11
    if new_selection == "custom":
        custom_ref = {"id": "local-custom", "revision": "c" * 64}
        fresh["selection"] = {"mode": "pinned", "ref": custom_ref}
        fresh["active"].update(ref=custom_ref, origin="imported")
    native.status = deepcopy(fresh)

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        args = deepcopy(event["args"])
        native.applies.append(args)
        assert args["expected_catalog_revision"] == 11
        assert args["body"] == newer["yaml"]
        native.receipt = {
            key: args[key] for key in ("assignment_id", "intent_id", "sequence")
        }
        native.receipt.update(ref=newer["ref"], state="applied")
        native.status.update(
            selection={"mode": "pinned", "ref": newer["ref"]},
            active={**fresh["active"], "ref": newer["ref"], "origin": "imported"},
        )
        return native.result()

    live.answers["profiles"] = answer
    live.answers["profiles.managed_apply"] = apply
    worker = ProfileConvergence(hass, updated)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert native.applies == []
        unchanged = await updated.async_follow_intent(entry.entry_id, None)
        assert unchanged["intent_id"] == original["intent_id"]
        assert unchanged["ref"] == old["ref"]
        # A later pass can join the inventory and status once both reads
        # describe revision 11; the mismatched attempt cannot enroll or apply.
        observed.update(deepcopy(fresh))
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        if new_selection == "custom":
            assert native.applies == []
            assert updated.convergence(entry.entry_id)["state"] == "unassigned"
            assert native.status == fresh
        else:
            assert len(native.applies) == 1
            assert updated.convergence(entry.entry_id)["state"] == "applied"
            assert updated.convergence(entry.entry_id)["applied_ref"] == newer["ref"]
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("invalid", ["missing", "incomplete", "regressed"])
async def test_incomplete_native_snapshot_preserves_unconfirmed_supplied_token(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    monkeypatch: pytest.MonkeyPatch,
    invalid: str,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    old = supplied(profiles)
    observed = catalog(old)
    observed["catalog_revision"] = 10
    original = await profiles.async_follow_intent(entry.entry_id, observed)
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    updated = ProfileLibrary(hass)
    await updated.async_load()
    status: dict[str, Any] | None
    if invalid == "missing":
        status = None
    elif invalid == "incomplete":
        status = {"catalog_revision": 11}
    else:
        status = {**deepcopy(observed), "catalog_revision": 9}

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    async def managed_status(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": {"status": status, "receipt": None}}

    live.answers["profiles"] = answer
    live.answers["profiles.managed_status"] = managed_status
    worker = ProfileConvergence(hass, updated)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert native.applies == []
        intent = await updated.async_follow_intent(entry.entry_id, None)
        assert intent["intent_id"] == original["intent_id"]
        assert intent["ref"] == old["ref"]
        assert updated.convergence(entry.entry_id)["state"] == "error"
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("matching_receipt", [True, False])
async def test_native_pin_committed_before_ha_receipt_requires_exact_ownership(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    monkeypatch: pytest.MonkeyPatch,
    matching_receipt: bool,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    old = supplied(profiles)
    await profiles.async_follow_intent(entry.entry_id, catalog(old))
    newer = _profile(old["yaml"] + "\n# Next distribution revision\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [newer])
    restored = ProfileLibrary(hass)
    await restored.async_load()
    intent = await restored.async_follow_intent(entry.entry_id, catalog(old))
    newest = _profile(
        old["yaml"] + "\n# Distribution after the native commit\n", "stock"
    )
    monkeypatch.setattr(profile_library, "_stock", lambda: [newest])
    recovered = ProfileLibrary(hass)
    await recovered.async_load()
    assert (await recovered.async_follow_intent(entry.entry_id, None))["ref"] == newer[
        "ref"
    ]
    # Startup may report offline, and unrelated library edits may commit before
    # the panel reconnects. Neither may erase its unconfirmed native token.
    await recovered.async_follow_result(
        entry.entry_id,
        intent["intent_id"],
        {
            "state": "offline",
            "desired_ref": newer["ref"],
            "applied_ref": None,
        },
    )
    await recovered.async_save(YAML, recovered.generation)
    offline_intent = await recovered.async_follow_intent(entry.entry_id, None)
    assert offline_intent["intent_id"] == intent["intent_id"]
    assert offline_intent["ref"] == newer["ref"]
    observed = catalog(newer)
    observed["selection"] = {"mode": "pinned", "ref": newer["ref"]}
    observed["active"]["origin"] = "imported"
    native.status = deepcopy(observed)
    native.receipt = {k: intent[k] for k in ("assignment_id", "intent_id", "sequence")}
    native.receipt.update(ref=newer["ref"], state="applied")
    if not matching_receipt:
        native.receipt["intent_id"] = "f" * 64

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    live.answers["profiles"] = answer

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        native.applies.append(deepcopy(event["args"]))
        assert event["args"]["body"] == newest["yaml"]
        return {"outcome": "applied", "result": {"ok": False, "error": "test-stop"}}

    live.answers["profiles.managed_apply"] = apply
    worker = ProfileConvergence(hass, recovered)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert recovered.convergence(entry.entry_id)["state"] == (
            "rejected" if matching_receipt else "unassigned"
        )
        assert len(native.applies) == int(matching_receipt)
        if matching_receipt:
            assert recovered.convergence(entry.entry_id)["desired_ref"] == newest["ref"]
        again = ProfileLibrary(hass)
        await again.async_load()
        assert again.view()["writable"]
        assert again.convergence(entry.entry_id) == recovered.convergence(
            entry.entry_id
        )
    finally:
        await worker.async_stop()
