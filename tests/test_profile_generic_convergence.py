"""Supplied generic follows verified native fallback bytes."""

from copy import deepcopy
from typing import Any

from homeassistant.core import HomeAssistant
from pytest import MonkeyPatch, fixture
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import profile_library
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.profile_library import ProfileLibrary, _profile

from .test_device_profiles import library as library
from .test_profile_convergence import NativeProfiles, SessionPanel
from .test_profile_convergence import entry as entry
from .test_profile_convergence import live as live
from .test_profile_convergence import native as native
from .test_profile_convergence import panel as panel
from .test_profile_convergence import session_panels as session_panels
from .test_profile_supplied_updates import catalog, stop_setup_worker


def fallback_catalog(stock: dict[str, Any]) -> dict[str, Any]:
    snapshot = catalog(stock)
    # Native fallback is eligible when no specific hardware matcher succeeds.
    snapshot["profiles"][0]["matches_this_device"] = False
    snapshot["active"]["matches_this_device"] = False
    return snapshot


@fixture
async def generic(
    hass: HomeAssistant, library: None, monkeypatch: MonkeyPatch
) -> tuple[ProfileLibrary, dict[str, Any], dict[str, Any]]:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    bundled = next(
        p for p in profiles.view()["profiles"] if p["ref"]["id"] == "generic"
    )
    old = profiles.get(bundled["key"])
    new = _profile(old["yaml"] + "\n# Updated bundled fallback\n", "stock")
    monkeypatch.setattr(profile_library, "_stock", lambda: [new])
    profiles = ProfileLibrary(hass)
    await profiles.async_load()
    return profiles, old, new


async def test_supplied_generic_waits_for_the_app_to_bundle_the_exact_revision(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    generic: tuple[ProfileLibrary, dict[str, Any], dict[str, Any]],
) -> None:
    profiles, old, new = generic
    native.status = fallback_catalog(old)
    native.apply_error = "profile-incompatible"
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert native.applies == []
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "unsupported"
        assert status["source"] == "supplied"
        assert status["desired_ref"] == new["ref"]
        assert status["applied_ref"] == old["ref"]

        native.status = fallback_catalog(new)
        worker.changed()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert status["state"] == "current"
        assert status["desired_ref"] == status["applied_ref"] == new["ref"]
        assert native.applies == []
        assert native.status["selection"] == {"mode": "auto"}
    finally:
        await worker.async_stop()


async def test_supplied_generic_recovers_from_a_durable_native_rejection(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    generic: tuple[ProfileLibrary, dict[str, Any], dict[str, Any]],
) -> None:
    profiles, old, new = generic
    native.status = fallback_catalog(old)
    intent = await profiles.async_follow_intent(entry.entry_id, deepcopy(native.status))
    assert intent is not None
    native.receipt = {
        key: intent[key] for key in ("assignment_id", "intent_id", "sequence")
    }
    native.receipt.update(
        ref=new["ref"], state="rejected", error="profile-incompatible"
    )
    assert await profiles.async_follow_result(
        entry.entry_id,
        intent["intent_id"],
        {
            "state": "rejected",
            "sequence": intent["sequence"],
            "desired_ref": new["ref"],
            "applied_ref": old["ref"],
            "receipt": native.receipt,
            "error": "profile-incompatible",
        },
    )
    restored = ProfileLibrary(hass)
    await restored.async_load()
    worker = ProfileConvergence(hass, restored)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert restored.convergence(entry.entry_id)["state"] == "rejected"

        native.status = fallback_catalog(new)
        for _ in range(2):
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
            status = restored.convergence(entry.entry_id)
            assert status["state"] == "current"
            assert status["desired_ref"] == status["applied_ref"] == new["ref"]
            assert "error" not in status
            assert "receipt" not in status
            assert native.applies == []
    finally:
        await worker.async_stop()
