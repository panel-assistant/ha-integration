"""Uncustomised native Auto joins supplied updates without changing its selection."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_library, runtime
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    DATA_PROFILES,
    async_get_profile_library,
)
from custom_components.panel_assistant.profile_convergence import (
    ProfileConvergence,
    async_get_profile_convergence,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary, _profile
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    signal_session_changed,
)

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


@pytest.mark.parametrize(
    ("pinned", "custom_copies"),
    [(False, 0), (True, 0), (False, 17)],
    ids=["auto", "pinned", "auto-with-custom-history"],
)
async def test_supplied_auto_is_durable_current_without_native_selection_or_restart(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    pinned: bool,
    custom_copies: int,
) -> None:
    await stop_setup_worker(hass)
    for index in range(custom_copies):
        await _save(admin, YAML + f"# independent copy {index}\n")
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


async def test_view_names_the_default_a_panel_follows_without_its_override(
    hass: HomeAssistant, library: None, entry: MockConfigEntry
) -> None:
    profiles = await async_get_profile_library(hass)

    def default() -> Any:
        return next(
            p["default"]
            for p in profiles.view()["panels"]
            if p["entry_id"] == entry.entry_id
        )

    assert default() is None, "no catalogue yet, so nothing is claimed"
    stock = supplied(profiles)
    other = supplied(profiles, "tpa10")
    observed = catalog(stock)
    saved = (await profiles.async_save(YAML, profiles.generation))["profile"]
    # One shared profile is the default for two hardware types.
    await profiles.async_assign(
        "type", other["ref"]["id"], saved["key"], profiles.generation
    )
    await profiles.async_assign(
        "type", stock["ref"]["id"], saved["key"], profiles.generation
    )
    await profiles.async_follow_intent(entry.entry_id, observed)
    expected = {
        "state": "assigned",
        "scope": "type",
        "target": stock["ref"]["id"],
        "key": saved["key"],
    }
    assert default() == expected
    # A panel override does not change what clearing it would give.
    await profiles.async_assign(
        "panel", entry.entry_id, stock["key"], profiles.generation
    )
    await profiles.async_follow_intent(entry.entry_id, observed)
    assert default() == expected


@pytest.mark.parametrize(
    ("scope", "clear_when", "stock_id", "overlap_id"),
    [
        ("panel", "online", "nspanel-pro", None),
        ("type", "online", "nspanel-pro", None),
        ("type", "offline", "nspanel-pro", None),
        ("panel", "local-selection", "nspanel-pro", None),
        ("panel", "local-reselect-during-retry", "nspanel-pro", None),
        ("panel", "same-activation-retry", "nspanel-pro", None),
        ("panel", "foreign-same-pin-during-retry", "nspanel-pro", None),
        ("panel", "different-receipt", "nspanel-pro", None),
        ("panel", "offline", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "online", "shelly-wall-display-xl", "shelly-wall-display-v2"),
        ("panel", "unknown-auto", "meta-portal-10-gen2", "meta-portal"),
        ("type", "superseded", "nspanel-pro", None),
        ("panel", "superseded-foreign", "nspanel-pro", None),
        ("panel", "rejected", "nspanel-pro", None),
        ("panel", "rejected-reselected", "nspanel-pro", None),
        ("panel", "native-auto-status", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "native-auto-generic", "generic", "meta-portal"),
        ("panel", "native-auto-invalid", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "native-auto-unavailable", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "deferred-auto", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "deferred-auto-legacy", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "deferred-auto-local", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "deferred-auto-foreign", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "legacy-bundled-override", "meta-portal-10-gen2", "meta-portal"),
        ("panel", "in-flight-clear", "nspanel-pro", None),
        ("panel", "in-flight-clear-reload", "nspanel-pro", None),
        ("panel", "pending-first-superseded", "nspanel-pro", None),
        ("panel", "pending-rollback", "nspanel-pro", None),
        ("panel", "pending-rollback-local", "nspanel-pro", None),
        ("panel", "pending-rollback-then-rejected", "nspanel-pro", None),
        ("panel", "pending-rollback-then-rejected-local", "nspanel-pro", None),
        ("panel", "stock-rollback", "nspanel-pro", None),
        ("panel", "stock-rollback-immediate", "nspanel-pro", None),
        ("panel", "stock-rejected", "nspanel-pro", None),
        ("panel", "stock-rollback-local", "nspanel-pro", None),
        ("panel", "stock-rollback-wrong-sequence", "nspanel-pro", None),
        ("panel", "stock-rollback-wrong-generation", "nspanel-pro", None),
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
    native.status["activation"]["generation"] = 7
    if clear_when == "native-auto-generic":
        # Native device matchers tie and the native Auto resolver falls back
        # to Generic, which is bundled but does not have a device matcher.
        native.status["profiles"][0]["matches_this_device"] = False
        gen2 = supplied(profiles, "meta-portal-10-gen2")
        native.status["profiles"].insert(0, catalog(gen2)["profiles"][0])
    if overlap_id is not None:
        # Both assets match on Portal omni and Shelly blake. The real native
        # branch priorities choose the active stock record before the override.
        overlap = supplied(profiles, overlap_id)
        native.status["profiles"].insert(0, catalog(overlap)["profiles"][0])
    custom = (
        supplied(profiles, overlap_id)
        if clear_when == "legacy-bundled-override" and overlap_id is not None
        else (await _save(admin))["profile"]
    )
    in_flight_clear = clear_when.startswith("in-flight-clear")
    pending_rollback = clear_when.startswith("pending-rollback")
    pending_first = clear_when == "pending-first-superseded"
    stock_failure = clear_when.startswith("stock-")
    entered = asyncio.Event()
    release_apply = asyncio.Event()
    apply_committed = asyncio.Event()
    deferred_auto = clear_when.startswith("deferred-auto")
    pinned_at_start = (
        deferred_auto
        or clear_when.startswith("native-auto")
        or in_flight_clear
        or clear_when in {"unknown-auto", "legacy-bundled-override"}
    )
    if pinned_at_start:
        other_ref = {"id": "local-custom", "revision": "c" * 64}
        native.status.update(
            selection={"mode": "pinned", "ref": other_ref},
            active={"ref": other_ref, "origin": "imported", "compatible": True},
        )
    newer = _profile(stock["yaml"] + "\n# Next distribution revision\n", "stock")
    successor_yaml = YAML.replace("1.0.0", "1.0.1")
    rejected = _profile(successor_yaml, "custom")
    after_rollback = clear_when.startswith("pending-rollback-then-rejected")
    later_rejected_yaml = YAML.replace("1.0.0", "1.0.2")
    later_rejected = _profile(later_rejected_yaml, "custom")
    native_profiles = {
        p["yaml"]: p for p in (stock, custom, newer, rejected, later_rejected)
    }

    stock_attempts = 0
    retry_clear = clear_when in {
        "local-reselect-during-retry",
        "same-activation-retry",
        "foreign-same-pin-during-retry",
    }

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        nonlocal stock_attempts
        args = deepcopy(event["args"])
        assert args["expected_catalog_revision"] == native.status["catalog_revision"]
        if args["body"] == stock["yaml"]:
            stock_attempts += 1
            if retry_clear and stock_attempts == 1:
                if clear_when == "foreign-same-pin-during-retry":
                    # A different controller requested the exact selected pin.
                    # Native persists its applied receipt without reactivating.
                    native.receipt = {
                        "assignment_id": f"{'f' * 32}:{entry.entry_id}",
                        "intent_id": "f" * 64,
                        "sequence": args["sequence"] + 1,
                        "ref": custom["ref"],
                        "state": "applied",
                    }
                    result = native.result()
                    result["result"].update(ok=False, error="stale-intent")
                    return result
                native.status["catalog_revision"] += 1
                if clear_when == "local-reselect-during-retry":
                    # A local selection away and back retains the same ref but
                    # changes the activation generation.
                    native.status["catalog_revision"] += 2
                    native.status["activation"]["generation"] += 2
                    assert native.receipt is not None
                    native.receipt.update(
                        state="rolled_back", error="activation-superseded"
                    )
                result = native.result()
                result["result"].update(ok=False, error="catalog-stale")
                return result
        if native.status["activation"]["state"] == "pending":
            result = native.result()
            result["result"].update(ok=False, error="activation-in-progress")
            return result
        native.applies.append(args)
        profile = native_profiles[args["body"]]
        ref = profile["ref"]
        if in_flight_clear and profile is custom:
            entered.set()
            await release_apply.wait()
        native.receipt = {
            k: args[k] for k in ("assignment_id", "intent_id", "sequence")
        }
        if profile is stock and clear_when == "stock-rollback-immediate":
            # Native can abort the managed restart and roll back before replying.
            native.status["catalog_revision"] += 2
            native.status["activation"]["generation"] += 1
            native.status["activation"]["state"] = "rolled_back"
            native.receipt.update(
                ref=ref, state="rolled_back", error="activation-rolled-back"
            )
            return native.result()
        if (
            (profile is rejected and pending_rollback)
            or (pending_first and profile is custom)
            or (profile is stock and clear_when.startswith("stock-rollback"))
        ):
            native.receipt.update(ref=ref, state="pending")
            native.status["catalog_revision"] += 1
            native.status["activation"]["generation"] += 1
            native.status["activation"]["state"] = "pending"
            native.status["selection"] = {"mode": "pinned", "ref": ref}
            return native.result()
        if (
            profile is later_rejected
            or profile is rejected
            or (profile is stock and clear_when == "stock-rejected")
        ):
            native.receipt.update(
                ref=ref, state="rejected", error="profile-incompatible"
            )
            result = native.result()
            result["result"].update(ok=False, error="profile-incompatible")
            return result
        native.receipt.update(ref=ref, state="applied")
        bundled = any(
            summary["ref"] == ref and summary["origin"] == "bundled"
            for summary in native.status["profiles"]
        )
        native.status["catalog_revision"] += 1
        native.status["activation"]["generation"] += 1
        native.status["activation"]["state"] = "active"
        native.status.update(
            selection={"mode": "pinned", "ref": ref},
            active={
                "ref": ref,
                "origin": "bundled" if bundled else "imported",
                "compatible": True,
            },
        )
        if in_flight_clear and profile is custom:
            apply_committed.set()
        return native.result()

    async def assign(key: str | None, *, settle: bool = True) -> None:
        await _ok(
            admin,
            "assign",
            scope=scope,
            target=entry.entry_id if scope == "panel" else stock["ref"]["id"],
            key=key,
            expected_generation=(await _ok(admin, "list"))["generation"],
        )
        if settle:
            await hass.async_block_till_done(wait_background_tasks=True)

    live.answers["profiles.managed_apply"] = apply
    if stock_failure or after_rollback:

        async def read_catalog(event: dict[str, Any]) -> dict[str, Any]:
            return {"outcome": "applied", "result": deepcopy(native.status)}

        live.answers["profiles"] = read_catalog
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert profiles.convergence(entry.entry_id)["state"] == (
            "unassigned" if pinned_at_start else "current"
        )
        await assign(custom["key"], settle=not in_flight_clear)
        if in_flight_clear:
            async with asyncio.timeout(5):
                await entered.wait()
            updated = await _ok(
                admin,
                "save",
                yaml=successor_yaml,
                edit_key=custom["key"],
                expected_generation=(await _ok(admin, "list"))["generation"],
            )
            assert (
                profiles.convergence(entry.entry_id)["desired_ref"]
                == updated["profile"]["ref"]
            )
            await assign(None, settle=False)
            assert profiles.convergence(entry.entry_id)["source"] == "supplied"
            if clear_when == "in-flight-clear-reload":
                # Simulate HA stopping after native receipt custody transferred
                # to the relay, before HA could consume the apply reply.
                unsubscribe()
                await worker.async_stop()
            release_apply.set()
            if clear_when == "in-flight-clear-reload":
                async with asyncio.timeout(5):
                    await apply_committed.wait()
                profiles = ProfileLibrary(hass)
                await profiles.async_load()
                worker = ProfileConvergence(hass, profiles)
                unsubscribe = profiles.async_listen(worker.changed)
                await worker.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert [a["body"] for a in native.applies] == [
                custom["yaml"],
                stock["yaml"],
            ]
            assert native.status["selection"]["ref"] == stock["ref"]
            assert profiles.convergence(entry.entry_id)["source"] == "supplied"
            return
        if pending_first:
            assert profiles.convergence(entry.entry_id)["state"] == "pending"
            updated = await _ok(
                admin,
                "save",
                yaml=successor_yaml,
                edit_key=custom["key"],
                expected_generation=(await _ok(admin, "list"))["generation"],
            )
            await hass.async_block_till_done(wait_background_tasks=True)
            assert (
                profiles.convergence(entry.entry_id)["desired_ref"]
                == updated["profile"]["ref"]
            )
            await assign(None)
            assert native.status["selection"]["ref"] == custom["ref"]
            # Native restarted successfully while the newer owner edit was
            # waiting. The persisted native receipt still belongs to v1.
            native.status["catalog_revision"] += 1
            native.status["activation"]["state"] = "active"
            native.status["active"] = {
                "ref": custom["ref"],
                "origin": "imported",
                "compatible": True,
            }
            assert native.receipt is not None
            native.receipt["state"] = "applied"
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert [a["body"] for a in native.applies] == [
                custom["yaml"],
                stock["yaml"],
            ]
            assert native.status["selection"]["ref"] == stock["ref"]
            return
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
            disconnected = asyncio.Event()

            @callback
            def observe_disconnect() -> None:
                if async_get_sessions(hass).get(entry.entry_id) is None:
                    disconnected.set()

            unobserve = async_dispatcher_connect(
                hass, signal_session_changed(entry.entry_id), observe_disconnect
            )
            try:
                assert live.task is not None
                live.task.cancel()
                await live.ws.close()
                async with asyncio.timeout(5):
                    await disconnected.wait()
            finally:
                unobserve()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert profiles.convergence(entry.entry_id)["state"] == "offline"
        reject_successor = clear_when.startswith("rejected")
        if clear_when.startswith("superseded") or reject_successor or pending_rollback:
            successor = (
                await _ok(
                    admin,
                    "save",
                    yaml=successor_yaml,
                    edit_key=custom["key"],
                    expected_generation=(await _ok(admin, "list"))["generation"],
                )
            )["profile"]
            assert (
                profiles.convergence(entry.entry_id)["desired_ref"] == successor["ref"]
            )
            if pending_rollback:
                await hass.async_block_till_done(wait_background_tasks=True)
                assert native.status["selection"]["ref"] == successor["ref"]
                assert native.status["active"]["ref"] == custom["ref"]
                assert native.receipt["state"] == "pending"
            else:
                assert native.status["selection"]["ref"] == custom["ref"]
            if reject_successor:
                await hass.async_block_till_done(wait_background_tasks=True)
                assert profiles.convergence(entry.entry_id)["state"] == "rejected"
                assert native.receipt["state"] == "rejected"
        if after_rollback:
            native.status["catalog_revision"] += 1
            native.status["activation"]["state"] = "rolled_back"
            native.status["selection"] = {"mode": "pinned", "ref": custom["ref"]}
            assert native.receipt is not None
            native.receipt.update(state="rolled_back", error="activation-rolled-back")
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert profiles.convergence(entry.entry_id)["state"] == "rolled_back"
            unsubscribe()
            await worker.async_stop()
            profiles = ProfileLibrary(hass)
            await profiles.async_load()
            hass.data[DOMAIN][runtime.DATA_PROFILES] = profiles
            worker = ProfileConvergence(hass, profiles)
            unsubscribe = profiles.async_listen(worker.changed)
            pending_rollback = False
            if clear_when.endswith("-local"):
                native.status["catalog_revision"] += 2
                native.status["activation"]["generation"] += 2
                native.status["activation"]["state"] = "active"
            await _ok(
                admin,
                "save",
                yaml=later_rejected_yaml,
                edit_key=successor["key"],
                expected_generation=(await _ok(admin, "list"))["generation"],
            )
            await hass.async_block_till_done(wait_background_tasks=True)
            assert profiles.convergence(entry.entry_id)["state"] == "rejected"
            assert native.receipt["state"] == "rejected"
            assert native.status["selection"]["ref"] == custom["ref"]
            assert native.status["active"]["ref"] == custom["ref"]
        if clear_when == "rejected-reselected":
            # The owner locally selected different bytes and then pinned v1 again.
            native.status["activation"]["generation"] += 2
            native.status["catalog_revision"] += 2
        if clear_when.startswith("native-auto"):
            native.status["automatic_ref"] = {
                "native-auto-invalid": {**stock["ref"], "revision": "f" * 64},
                "native-auto-unavailable": None,
            }.get(clear_when, stock["ref"])
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
        if clear_when in {"different-receipt", "superseded-foreign"}:
            # The same YAML may be pinned by an operation we did not issue.
            assert native.receipt is not None
            native.receipt["intent_id"] = "f" * 64

        if clear_when == "deferred-auto-legacy":
            # An earlier HA build persisted the applied result and pinned
            # catalogue without recording prior intent or native Auto data.
            unsubscribe()
            await worker.async_stop()
            saved = await profiles.store.async_load()
            assert saved is not None
            previous = saved["managed"]["intents"][entry.entry_id]
            previous.pop("applied_intent")
            previous.pop("supplied_type", None)
            saved["managed"].pop("deferred_clears")
            await profiles.store.async_save(saved)
            profiles = ProfileLibrary(hass)
            await profiles.async_load()
            hass.data[DOMAIN][runtime.DATA_PROFILES] = profiles
            worker = ProfileConvergence(hass, profiles)
            unsubscribe = profiles.async_listen(worker.changed)

        await assign(None)
        if after_rollback:
            observed = await _ok(admin, "desired", entry_id=entry.entry_id)
            if clear_when.endswith("-local"):
                assert observed["convergence"]["state"] == "unassigned"
                assert native.status["selection"]["ref"] == custom["ref"]
                assert [a["body"] for a in native.applies] == [
                    custom["yaml"],
                    successor_yaml,
                    later_rejected_yaml,
                ]
            else:
                assert observed["convergence"]["source"] == "supplied", observed[
                    "convergence"
                ]
                assert observed["convergence"]["applied_ref"] == stock["ref"]
                assert native.status["selection"]["ref"] == stock["ref"]
                assert [a["body"] for a in native.applies] == [
                    custom["yaml"],
                    successor_yaml,
                    later_rejected_yaml,
                    stock["yaml"],
                ]
            return
        if stock_failure:
            if (
                clear_when.startswith("stock-rollback")
                and clear_when != "stock-rollback-immediate"
            ):
                assert native.status["selection"]["ref"] == stock["ref"]
                assert profiles.convergence(entry.entry_id)["state"] == "pending"
                # Read the native pending pin, then reload PA before it sees the
                # terminal receipt for the stock write's failed activation.
                worker.changed()
                await hass.async_block_till_done(wait_background_tasks=True)
                unsubscribe()
                await worker.async_stop()
                native.status["catalog_revision"] += 1
                native.status["activation"]["state"] = "rolled_back"
                native.status["selection"] = {"mode": "pinned", "ref": custom["ref"]}
                assert native.receipt is not None
                native.receipt.update(
                    state="rolled_back", error="activation-rolled-back"
                )
                if clear_when == "stock-rollback-wrong-sequence":
                    native.receipt["sequence"] += 1
                if clear_when == "stock-rollback-wrong-generation":
                    native.status["activation"]["generation"] += 1
                profiles = ProfileLibrary(hass)
                await profiles.async_load()
                hass.data[DOMAIN][runtime.DATA_PROFILES] = profiles
                worker = ProfileConvergence(hass, profiles)
                unsubscribe = profiles.async_listen(worker.changed)
                await worker.async_start()
                await hass.async_block_till_done(wait_background_tasks=True)

            profile_state = await _ok(admin, "desired", entry_id=entry.entry_id)
            status = profile_state["convergence"]
            if clear_when in {
                "stock-rollback-wrong-sequence",
                "stock-rollback-wrong-generation",
            }:
                assert status["state"] == "unassigned"
            else:
                assert status["state"] == (
                    "rejected" if clear_when == "stock-rejected" else "rolled_back"
                )
                assert profile_state["state"] == "assigned"
                assert status["source"] == "supplied"
                assert status["desired_ref"] == stock["ref"]
                assert status["applied_ref"] == custom["ref"]
                assert (await _ok(admin, "list"))["assignments"] == []
            if clear_when == "stock-rollback-local":
                # A later local away/back can keep the same selected ref;
                # the old rollback receipt must not own the new activation.
                native.status["catalog_revision"] += 2
                native.status["activation"]["state"] = "active"
                native.status["activation"]["generation"] += 2
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
            fresh = (await _ok(admin, "desired", entry_id=entry.entry_id))[
                "convergence"
            ]
            if clear_when == "stock-rollback-local":
                assert fresh["state"] == "unassigned"
            else:
                assert fresh == status
            assert profiles.get(custom["key"])["ref"] == custom["ref"]
            assert native.status["selection"]["ref"] == custom["ref"]
            assert stock_attempts == 1
            assert [a["body"] for a in native.applies] == [
                custom["yaml"],
                stock["yaml"],
            ]
            return
        if retry_clear:
            assert stock_attempts == 1
            assert native.status["selection"]["ref"] == custom["ref"]
            # Recover the retry from durable state, as after an HA restart.
            unsubscribe()
            await worker.async_stop()
            profiles = ProfileLibrary(hass)
            await profiles.async_load()
            worker = ProfileConvergence(hass, profiles)
            unsubscribe = profiles.async_listen(worker.changed)
            await worker.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
            if clear_when != "same-activation-retry":
                assert stock_attempts == 1
                assert native.status["selection"]["ref"] == custom["ref"]
                assert [a["body"] for a in native.applies] == [custom["yaml"]]
                return
            assert stock_attempts == 2
        if pending_rollback:
            assert native.status["selection"]["ref"] == rejected["ref"]
            native.status["catalog_revision"] += 1
            native.status["activation"]["state"] = "rolled_back"
            native.status["selection"] = {"mode": "pinned", "ref": custom["ref"]}
            native.receipt.update(state="rolled_back", error="activation-rolled-back")
            if clear_when == "pending-rollback-local":
                native.status["catalog_revision"] += 2
                native.status["activation"].update(
                    state="active",
                    generation=native.status["activation"]["generation"] + 2,
                )
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
        if deferred_auto:
            assert native.status["selection"]["ref"] == custom["ref"]
            assert profiles.convergence(entry.entry_id)["state"] == "unassigned"
            unsubscribe()
            await worker.async_stop()
            profiles = ProfileLibrary(hass)
            await profiles.async_load()
            worker = ProfileConvergence(hass, profiles)
            unsubscribe = profiles.async_listen(worker.changed)
            if clear_when == "deferred-auto-local":
                native.status["activation"]["generation"] += 2
            if clear_when == "deferred-auto-foreign":
                assert native.receipt is not None
                native.receipt["intent_id"] = "f" * 64
            native.status["catalog_revision"] += 2
            native.status["automatic_ref"] = stock["ref"]
            await worker.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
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
                {
                    **HELLO,
                    "app": {
                        **HELLO["app"],
                        "version": "1.1.0-rc2",
                        "version_code": 93280,
                    },
                    "managed_profiles": {"version": 1},
                },
            )
            native.serve(reconnected)
            reconnected.answers["profiles.managed_apply"] = apply
            await hass.async_block_till_done(wait_background_tasks=True)
        if clear_when in {
            "different-receipt",
            "local-selection",
            "superseded-foreign",
            "unknown-auto",
            "rejected-reselected",
            "deferred-auto-local",
            "deferred-auto-foreign",
            "native-auto-invalid",
            "native-auto-unavailable",
            "legacy-bundled-override",
            "pending-rollback-local",
        }:
            assert native.status["selection"]["ref"] == (
                local_ref if clear_when == "local-selection" else custom["ref"]
            )
            assert profiles.convergence(entry.entry_id)["state"] == "unassigned"
            attempted = (
                [custom["yaml"], successor_yaml]
                if reject_successor or pending_rollback
                else [custom["yaml"]]
            )
            assert [a["body"] for a in native.applies] == attempted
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
    if clear_when == "native-auto-generic":
        # Generic can advance only once the native app bundles the new bytes.
        native.status["profiles"].append(
            {**catalog(newer)["profiles"][0], "matches_this_device": False}
        )
        native.status["automatic_ref"] = newer["ref"]
        native.status["catalog_revision"] += 1
    worker = ProfileConvergence(hass, restored)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert restored.convergence(entry.entry_id)["applied_ref"] == newer["ref"]
        assert native.status["selection"]["ref"] == newer["ref"]
        assert [a["body"] for a in native.applies] == [
            custom["yaml"],
            *([successor_yaml] if reject_successor or pending_rollback else []),
            stock["yaml"],
            newer["yaml"],
        ]
    finally:
        await worker.async_stop()


async def test_zx_outputs_wait_for_the_bundled_profile_in_auto(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles, "zx-smt156")
    old_ref = {
        "id": "zx-smt156",
        "revision": "444d23336d7d0f551ed32296db400f3113fd40644f7165baa27c434103e6ae33",
    }
    native.status = catalog({"ref": old_ref})
    native.apply_error = "profile-incompatible"
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert native.applies == []
        assert status["state"] == "unsupported"
        assert status["desired_ref"] == stock["ref"]
        assert status["applied_ref"] == old_ref

        session = async_get_sessions(hass).get(entry.entry_id)
        session.app_version = "1.1.0-rc2"
        native.status = catalog(stock)
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "current"
        assert status["desired_ref"] == status["applied_ref"] == stock["ref"]
        assert native.status["selection"] == {"mode": "auto"}
        assert native.applies == []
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


async def test_supplied_enrollment_keeps_history_beyond_the_former_limit(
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
    intent = await updated.async_follow_intent(entry.entry_id, catalog(latest))
    assert intent is not None
    assert intent["source"] == "supplied"
    assert intent["ref"] == latest["ref"]
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"]
    assert restored.convergence(entry.entry_id)["desired_ref"] == latest["ref"]
    for revision in [*retained, latest]:
        assert restored.get(revision["key"])["yaml"] == revision["yaml"]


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


@pytest.mark.parametrize(
    "scenario",
    [
        "same-profile-file",
        "changed-profile-file",
        "app-updated-first",
        "real-rollback",
        "new-type",
    ],
)
@pytest.mark.parametrize("scope", ["panel", "type"])
async def test_chosen_builtin_profile_stays_up_to_date_after_an_app_update(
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
    scenario: str,
) -> None:
    """The app moves a pinned built-in to its new revision; nothing was rolled back."""
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles)
    generic = supplied(profiles, "generic")
    profile_changed = scenario != "same-profile-file"
    available = scenario not in {"app-updated-first", "new-type"}
    target = entry.entry_id if scope == "panel" else stock["ref"]["id"]
    native.status = catalog(stock)
    native.status["activation"]["generation"] = 1
    shipped = (
        _profile(stock["yaml"] + "\n# Next app release\n", "stock")
        if profile_changed
        else stock
    )
    receipt_generation = 0

    async def apply(event: dict[str, Any]) -> dict[str, Any]:
        """Pin bundled bytes as the app does; a new selection waits for a restart."""
        nonlocal receipt_generation
        args = deepcopy(event["args"])
        native.applies.append(args)
        ref = next(
            p["ref"] for p in (stock, shipped, generic) if p["yaml"] == args["body"]
        )
        selection = {"mode": "pinned", "ref": ref}
        restart = native.status["selection"] != selection
        if restart:
            native.status["selection"] = selection
            native.status["activation"]["generation"] += 1
            native.status["activation"]["state"] = "pending"
            native.status["catalog_revision"] += 1
        receipt_generation = native.status["activation"]["generation"]
        native.receipt = {
            **{k: args[k] for k in ("assignment_id", "intent_id", "sequence")},
            "ref": ref,
            "state": "pending" if restart else "applied",
        }
        return native.result()

    async def managed_status(event: dict[str, Any]) -> dict[str, Any]:
        """Settle the receipt against what runs, as the app does on every read."""
        receipt = native.receipt
        if receipt is not None and receipt["state"] in {"pending", "applied"}:
            activation = native.status["activation"]
            if activation["generation"] != receipt_generation:
                receipt.update(state="rolled_back", error="activation-superseded")
            elif activation["state"] == "active":
                receipt["state"] = "applied"
        return await native.read(event)

    def serve(panel: SessionPanel) -> None:
        native.serve(panel)
        panel.answers["profiles.managed_apply"] = apply
        panel.answers["profiles.managed_status"] = managed_status

    async def reconnect(version: str, version_code: int) -> SessionPanel:
        connected = await _connect_panel(
            hass,
            hass_ws_client,
            hass_client,
            session_panels,
            entry,
            hass_read_only_user.id,
            hass_read_only_access_token,
            {
                **HELLO,
                "app": {
                    **HELLO["app"],
                    "version": version,
                    "version_code": version_code,
                },
                "managed_profiles": {"version": 1},
            },
        )
        serve(connected)
        await hass.async_block_till_done(wait_background_tasks=True)
        return connected

    async def row() -> dict[str, Any]:
        """What the Profiles page is told about this panel."""
        panels = (await _ok(admin, "list"))["panels"]
        status = next(
            p["convergence"] for p in panels if p["entry_id"] == entry.entry_id
        )
        return {
            "state": status["state"],
            "error": status.get("error"),
            "source": status["source"],
            "wanted": status["desired_ref"]["revision"][:8],
            "runs": status["applied_ref"]["revision"][:8],
        }

    def up_to_date(revision: str) -> dict[str, Any]:
        return {
            "state": "applied",
            "error": None,
            "source": scope,
            "wanted": revision[:8],
            "runs": revision[:8],
        }

    serve(live)
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)

    async def reload_library(panel: SessionPanel, updated: bool) -> None:
        nonlocal worker, unsubscribe
        await panel.ws.close()
        await hass.async_block_till_done(wait_background_tasks=True)
        unsubscribe()
        await worker.async_stop()
        library_files = [
            shipped if updated and p["key"] == stock["key"] else p
            for p in profile_library._stock()
        ]
        monkeypatch.setattr(profile_library, "_stock", lambda: library_files)
        profiles = ProfileLibrary(hass)
        await profiles.async_load()
        hass.data[DOMAIN][DATA_PROFILES] = profiles
        worker = ProfileConvergence(hass, profiles)
        unsubscribe = profiles.async_listen(worker.changed)
        await worker.async_start()

    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)

        # The owner chooses the built-in profile by name; the panel restarts on it.
        await _ok(
            admin,
            "assign",
            scope=scope,
            target=target,
            key=stock["key"],
            expected_generation=(await _ok(admin, "list"))["generation"],
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        await live.ws.close()
        await hass.async_block_till_done(wait_background_tasks=True)
        native.status["activation"]["state"] = "active"
        native.status["catalog_revision"] += 1
        panel = await reconnect("1.1.0-rc1", 93280)
        assert await row() == up_to_date(stock["ref"]["revision"])

        # Home Assistant may get the new file before the app update.
        await reload_library(panel, available)
        panel = await reconnect("1.1.0-rc1", 93280)
        assert await row() == up_to_date(stock["ref"]["revision"])

        # The app update. If the pinned built-in's file changed, the app pins and
        # runs the new revision as a new activation, and keeps the old one listed
        # for rollback. It does not touch the managed receipt.
        await panel.ws.close()
        await hass.async_block_till_done(wait_background_tasks=True)
        if profile_changed:
            summary = {**native.status["active"], "ref": shipped["ref"]}
            native.status["profiles"].append(deepcopy(summary))
            native.status["selection"] = {"mode": "pinned", "ref": shipped["ref"]}
            native.status["active"] = summary
            native.status["activation"]["generation"] += 1
            native.status["catalog_revision"] += 2
        if scenario == "new-type":
            # The new app also changes which type matches this panel.
            await _ok(
                admin,
                "assign",
                scope="type",
                target="generic",
                key=generic["key"],
                expected_generation=(await _ok(admin, "list"))["generation"],
            )
            for item in native.status["profiles"]:
                item["matches_this_device"] = False
            native.status["active"]["matches_this_device"] = False
            native.status["profiles"].extend(catalog(generic)["profiles"])
        if scenario == "real-rollback":
            # A real rollback restores the old pin. The same generation change
            # supersedes its receipt, but the activation reports the rollback.
            native.status["selection"]["ref"] = stock["ref"]
            native.status["active"]["ref"] = stock["ref"]
            native.status["activation"]["state"] = "rolled_back"
            await reconnect("1.1.0-rc2", 93281)
            failed = await row()
            assert failed["state"] == "rolled_back"
            assert failed["error"] == "activation-superseded"
            return
        panel = await reconnect("1.1.0-rc2", 93281)
        if scenario == "new-type" and scope == "type":
            # The obsolete type must not delay the new choice until another poll.
            assert (await row())["wanted"] == generic["ref"]["revision"][:8]
            assert native.applies[-1]["body"] == generic["yaml"]
            return
        assert native.status["active"]["ref"] == shipped["ref"]
        if not available:
            assert await row() == {
                **up_to_date(stock["ref"]["revision"]),
                "state": "pending",
                "runs": shipped["ref"]["revision"][:8],
            }
            assert native.status["selection"]["ref"] == shipped["ref"]

            # The next Home Assistant start brings the same file as the app.
            await reload_library(panel, True)
            panel = await reconnect("1.1.0-rc2", 93281)
        assert await row() == up_to_date(shipped["ref"]["revision"])
        # The next start keeps this panel on the revision it accepted.
        await reload_library(panel, True)
        await reconnect("1.1.0-rc2", 93281)
        assert await row() == up_to_date(shipped["ref"]["revision"])
        # A panel may move ahead of others that use the same type choice.
        assignments = (await _ok(admin, "list"))["assignments"]
        assert [
            (a["scope"], a["target"], a["key"])
            for a in assignments
            if a["target"] != "generic"
        ] == [(scope, target, shipped["key"] if scope == "panel" else stock["key"])]
        if scope == "type" and profile_changed:
            library_now = await async_get_profile_library(hass)
            peer = library_now.desired("other", catalog(stock))
            assert peer["profile"]["key"] == stock["key"]

            # The owner can still change the whole type and change it back.
            await worker.async_stop()
            for revision in (shipped, stock):
                await _ok(
                    admin,
                    "assign",
                    scope="type",
                    target=target,
                    key=revision["key"],
                    expected_generation=(await _ok(admin, "list"))["generation"],
                )
                assert (await row())["wanted"] == revision["ref"]["revision"][:8]
    finally:
        unsubscribe()
        await worker.async_stop()
