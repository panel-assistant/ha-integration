"""Central edits and owner deletion preserve exact revisions that panels may need."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    async_setup_device_profiles,
)
from custom_components.panel_assistant.profile_convergence import (
    ProfileConvergence,
    async_get_profile_convergence,
)
from custom_components.panel_assistant.profile_library import DATA_PROFILES

from .test_device_profiles import YAML, _ok, _request, _save, admin, library
from .test_embed import SessionPanel, entry, live, panel, session_panels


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
    catalog = {
        "catalog_revision": 7,
        "profiles": [],
        "selection": {"mode": "auto"},
        "active": None,
        "activation": {"state": "active", "previous": None, "desired": None},
        "rollback_ref": original["ref"],
        "rollback_auto": False,
    }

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
    key = original["key"]
    before = await _ok(admin, "list")
    blocked = await _request(
        admin, "delete", key=key, expected_generation=before["generation"]
    )
    assert not blocked["success"], blocked
    assert blocked["error"]["code"] == "profile_invalid"
    assert not next(p for p in before["profiles"] if p["key"] == key)["can_delete"]
    assert await _ok(admin, "list") == before
    assert (await _ok(admin, "get", key=key))["profile"]["yaml"] == YAML
