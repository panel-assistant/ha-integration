"""Supplied following leaves a newer app-bundled revision on Auto alone."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

from copy import deepcopy

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence

from .test_device_profiles import library
from .test_profile_convergence import (
    NativeProfiles,
    SessionPanel,
    entry,
    live,
    native,
    panel,
    session_panels,
)
from .test_profile_supplied_updates import catalog, stop_setup_worker, supplied


def _bumped(version: str, step: int) -> str:
    """Move the last numeric component of a dotted version by ``step``."""
    *head, last = version.split(".")
    return ".".join([*head, str(int(last) + step)])


@pytest.mark.parametrize(("step", "pushed"), [(1, False), (0, True), (-1, True)])
async def test_supplied_following_never_pushes_older_than_healthy_bundled_auto(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    step: int,
    pushed: bool,
) -> None:
    """An app update can bundle a newer revision than Panel Assistant supplies."""
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    stock = supplied(profiles)
    observed = catalog(stock)
    bundled_ref = {"id": stock["ref"]["id"], "revision": "d" * 64}
    for summary in (observed["profiles"][0], observed["active"]):
        summary.update(
            ref=deepcopy(bundled_ref),
            content_version=_bumped(stock["content_version"], step),
        )
    observed["automatic_ref"] = deepcopy(bundled_ref)
    native.status = deepcopy(observed)
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        status = profiles.convergence(entry.entry_id)
        if pushed:
            assert status["source"] == "supplied"
            assert [a["body"] for a in native.applies] == [stock["yaml"]]
            return
        # Not followed: Panel Assistant neither imports, pins nor restarts.
        assert native.applies == []
        assert native.status["selection"] == {"mode": "auto"}
        assert status["state"] == "unassigned"
        assert profiles.view()["assignments"] == []
        reads = sum(e.get("op") == "profiles" for e in live.events)
        worker.changed(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert sum(e.get("op") == "profiles" for e in live.events) > reads
        assert native.applies == []
        assert profiles.convergence(entry.entry_id) == status
    finally:
        await worker.async_stop()
