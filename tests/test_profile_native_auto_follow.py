"""Native healthy selection resolves overlapping supplied hardware matches."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_device_profiles import YAML, library
from .test_profile_convergence import (
    NativeProfiles,
    SessionPanel,
    entry,
    live,
    native,
    panel,
    session_panels,
)
from .test_profile_supplied_updates import catalog, stop_setup_worker


def overlapping_catalog(profiles: ProfileLibrary) -> dict[str, Any]:
    """The public Portal profiles deliberately match broad and specific hardware."""
    stock = {p["ref"]["id"]: p for p in profiles.view()["profiles"]}
    observed = catalog(stock["meta-portal-10-gen2"])
    observed["profiles"].append(catalog(stock["meta-portal"])["profiles"][0])
    return observed


@pytest.mark.parametrize("pinned", [False, True])
async def test_native_specific_choice_enrolls_overlap_without_native_mutation(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    pinned: bool,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    observed = overlapping_catalog(profiles)
    active_ref = observed["active"]["ref"]
    if pinned:
        observed["selection"] = {"mode": "pinned", "ref": active_ref}
    native.status = deepcopy(observed)
    async_get_sessions(hass).get(entry.entry_id).managed_profiles_offer = None

    async def answer(event: Any) -> dict[str, Any]:
        return {"outcome": "applied", "result": deepcopy(observed)}

    live.answers["profiles"] = answer
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        assert status["source"] == "supplied"
        assert status["state"] == "unsupported"
        assert status["desired_ref"] == status["applied_ref"] == active_ref
        assert profiles.view()["assignments"] == []
        assert native.applies == []
        assert native.status == observed
        restored = ProfileLibrary(hass)
        await restored.async_load()
        assert restored.convergence(entry.entry_id) == status
    finally:
        await worker.async_stop()


@pytest.mark.parametrize("change", ["custom", "unknown", "unsettled", "missing"])
async def test_overlap_requires_a_verifiable_native_supplied_choice(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    change: str,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    observed = overlapping_catalog(profiles)
    if change == "custom":
        observed["active"]["origin"] = "imported"
        observed["selection"] = {"mode": "pinned", "ref": observed["active"]["ref"]}
    elif change == "unknown":
        observed["active"]["ref"] = {"id": "unknown", "revision": "c" * 64}
    elif change == "unsettled":
        observed["activation"]["state"] = "applying"
    else:
        observed["active"] = None
    assert await profiles.async_follow_intent(entry.entry_id, observed) is None
    assert profiles.convergence(entry.entry_id)["state"] == "unassigned"


@pytest.mark.parametrize("choice", ["single_type", "conflicting_types", "panel"])
async def test_overlap_preserves_explicit_assignment_precedence_and_ambiguity(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    choice: str,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    observed = overlapping_catalog(profiles)
    saved = (await profiles.async_save(YAML, profiles.generation))["profile"]
    await profiles.async_assign(
        "type", "meta-portal", saved["key"], profiles.generation
    )
    if choice == "conflicting_types":
        specific = next(
            p
            for p in profiles.view()["profiles"]
            if p["ref"]["id"] == "meta-portal-10-gen2"
        )
        await profiles.async_assign(
            "type", "meta-portal-10-gen2", specific["key"], profiles.generation
        )
    elif choice == "panel":
        await profiles.async_assign(
            "panel", entry.entry_id, saved["key"], profiles.generation
        )
    intent = await profiles.async_follow_intent(entry.entry_id, observed)
    if choice == "panel":
        assert intent["source"] == "panel"
        assert intent["ref"] == saved["ref"]
    else:
        assert intent is None
        assert profiles.desired(entry.entry_id, observed)["state"] == "ambiguous"
