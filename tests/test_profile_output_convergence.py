"""Supplied outputs wait for bundled support. Owners' copies go to the panel."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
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
from .test_profile_supplied_updates import catalog, stop_setup_worker, supplied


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


@pytest.mark.parametrize("scope", ["panel", "type"])
@pytest.mark.parametrize(
    ("mapping", "native_error"),
    [
        ("{}", None),
        ("{output_gpio_control: []}", None),
        ("{output_gpio_control: [0, 1]}", "profile-incompatible"),
    ],
)
async def test_saved_output_copy_reaches_native_validation(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    live: SessionPanel,
    native: NativeProfiles,
    scope: str,
    mapping: str,
    native_error: str | None,
) -> None:
    await stop_setup_worker(hass)
    profiles = await async_get_profile_library(hass)
    native.status = catalog(supplied(profiles, "zx-smt156"))
    session = async_get_sessions(hass).get(entry.entry_id)
    session.app_version = "1.1.0-rc2"
    session.app_version_code = 93586
    body = YAML.replace("hardware: {}", f"hardware: {mapping}")
    saved = (await profiles.async_save(body, profiles.generation))["profile"]
    target = entry.entry_id if scope == "panel" else "zx-smt156"
    await profiles.async_assign(scope, target, saved["key"], profiles.generation)
    native.apply_error = native_error
    worker = ProfileConvergence(hass, profiles)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert [call["body"] for call in native.applies] == [body]
        if native_error is None:
            native.healthy()
            worker.changed()
            await hass.async_block_till_done(wait_background_tasks=True)
        expected = "rejected" if native_error else "applied"
        assert profiles.convergence(entry.entry_id)["state"] == expected
    finally:
        await worker.async_stop()
