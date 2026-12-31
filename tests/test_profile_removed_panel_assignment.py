"""A removed panel's own profile choice must not keep the profile in use."""

# ruff: noqa: F401, F811 -- shared Home Assistant fixtures.

from typing import Any
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import (
    async_get_profile_library,
    async_setup_device_profiles,
)
from custom_components.panel_assistant.panel_backup import TRIGGER_MANUAL
from custom_components.panel_assistant.profile_convergence import ProfileConvergence
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.runtime import (
    DATA_PROFILES,
    async_get_panel_backups,
)
from tests.test_device_profiles import YAML, _ok, _request, _save, admin, library
from tests.test_embed import SessionPanel, entry, panel, session_panels
from tests.test_profile_assignments import _assign
from tests.test_profile_convergence import NativeProfiles, native
from tests.test_profile_convergence import live as managed_live
from tests.test_profile_migration import _catalog
from tests.test_profile_retention import _backup_with_profile


async def _restart(hass: HomeAssistant) -> None:
    """Home Assistant restarts: the library is read back from storage."""
    hass.data[DOMAIN].pop(DATA_PROFILES)
    await async_setup_device_profiles(hass)


async def _remove_panel_then_delete_profile(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry, *, cleared: bool
) -> None:
    key = (await _save(admin))["profile"]["key"]
    view = await _assign(admin, "panel", entry.entry_id, key)
    chosen = next(p for p in view["profiles"] if p["key"] == key)
    # While the panel exists its choice rightly protects the profile.
    assert (chosen["can_delete"], chosen["follower_count"]) == (False, 1)
    if cleared:
        await _assign(admin, "panel", entry.entry_id, None)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _restart(hass)

    view = await _ok(admin, "list")
    assert view["panels"] == []
    profile = next(p for p in view["profiles"] if p["key"] == key)
    release = await _request(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=None,
        expected_generation=view["generation"],
    )
    deleted = await _request(
        admin,
        "delete",
        key=key,
        expected_generation=(await _ok(admin, "list"))["generation"],
    )
    assert {
        "assignments": view["assignments"],
        "follower_count": profile["follower_count"],
        "can_delete": profile["can_delete"],
        "delete_error": deleted.get("error"),
    } == {
        "assignments": [],
        "follower_count": 0,
        "can_delete": True,
        "delete_error": None,
    }, f"the owner's attempt to clear the removed panel's choice: {release}"


@pytest.mark.parametrize("cleared", [False, True], ids=["chosen", "cleared-first"])
async def test_profile_chosen_for_a_removed_panel_can_be_deleted(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    managed_live: SessionPanel,
    native: NativeProfiles,
    cleared: bool,
) -> None:
    """The panel was connected, so its profile list is stored."""
    native.status = _catalog()
    profiles = await async_get_profile_library(hass)
    # The shared fixtures replace the background worker, so run the real one.
    worker = ProfileConvergence(hass, profiles)
    unsubscribe = profiles.async_listen(worker.changed)
    try:
        await worker.async_start()
        await hass.async_block_till_done(wait_background_tasks=True)
        stored = await profiles.store.async_load()
        assert stored is not None
        assert entry.entry_id in stored["managed"]["catalogs"]
        await _remove_panel_then_delete_profile(hass, admin, entry, cleared=cleared)
    finally:
        unsubscribe()
        await worker.async_stop()


@pytest.mark.parametrize("cleared", [False, True], ids=["chosen", "cleared-first"])
async def test_profile_chosen_for_a_removed_offline_panel_can_be_deleted(
    hass: HomeAssistant, admin: Any, entry: MockConfigEntry, cleared: bool
) -> None:
    """The panel never sent a profile list, so removal has none to discard."""
    await _remove_panel_then_delete_profile(hass, admin, entry, cleared=cleared)


async def test_profile_in_a_removed_panels_backup_is_kept_until_the_backup_expires(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Only the choice shows that the panel's backup may need the profile."""
    freezer.move_to("2026-11-01T00:00:00Z")
    profile = (await _save(admin))["profile"]
    await _assign(admin, "panel", entry.entry_id, profile["key"])
    backups = async_get_panel_backups(hass)
    assert backups is not None
    await backups.async_add(
        entry.entry_id, _backup_with_profile(profile["ref"]), trigger=TRIGGER_MANUAL
    )

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    async def shown() -> tuple[bool, int]:
        view = await _ok(admin, "list")
        row = next(p for p in view["profiles"] if p["key"] == profile["key"])
        return row["can_delete"], row["follower_count"]

    assert await shown() == (False, 0)
    freezer.move_to("2026-12-02T00:00:00Z")
    await backups.async_prune()
    assert await shown() == (True, 0)


async def _removed_before_the_fix(
    hass: HomeAssistant, entry: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An earlier Panel Assistant removed the panel and kept its choice."""
    with monkeypatch.context() as older:
        older.setattr(ProfileLibrary, "async_remove_panel", AsyncMock())
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_choice_left_by_a_panel_removed_earlier_goes_at_the_next_start(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Choices of panels Home Assistant still has stay, loaded or not."""
    other = MockConfigEntry(domain=DOMAIN, title="Other", entry_id="other")
    other.add_to_hass(hass)
    removed, kept = [
        (await _save(admin, yaml))["profile"]["key"]
        for yaml in (YAML, YAML.replace("owner-test", "other-test"))
    ]
    await _assign(admin, "panel", entry.entry_id, removed)
    await _assign(admin, "panel", "other", kept)
    await _removed_before_the_fix(hass, entry, monkeypatch)
    await _restart(hass)

    view = await _ok(admin, "list")
    assert [a["target"] for a in view["assignments"]] == ["other"]
    deletable = {p["key"]: p["can_delete"] for p in view["profiles"]}
    assert (deletable[removed], deletable[kept]) == (True, False)
    await _ok(admin, "delete", key=removed, expected_generation=view["generation"])


async def test_a_choice_made_for_an_ignored_device_goes_at_the_next_start(
    hass: HomeAssistant, admin: Any
) -> None:
    """Profiles listed ignored devices before, and no longer does."""
    ignored = MockConfigEntry(domain=DOMAIN, source=SOURCE_IGNORE)
    ignored.add_to_hass(hass)
    key = (await _save(admin))["profile"]["key"]
    await _assign(admin, "panel", ignored.entry_id, key)
    await _restart(hass)

    view = await _ok(admin, "list")
    assert view["assignments"] == []
    await _ok(admin, "delete", key=key, expected_generation=view["generation"])


async def test_a_choice_left_earlier_keeps_the_profile_its_panels_backup_needs(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The choice goes, and the profile stays while the backup does."""
    profile = (await _save(admin))["profile"]
    await _assign(admin, "panel", entry.entry_id, profile["key"])
    backups = async_get_panel_backups(hass)
    assert backups is not None
    await backups.async_add(
        entry.entry_id, _backup_with_profile(profile["ref"]), trigger=TRIGGER_MANUAL
    )
    await _removed_before_the_fix(hass, entry, monkeypatch)
    await _restart(hass)

    view = await _ok(admin, "list")
    row = next(p for p in view["profiles"] if p["key"] == profile["key"])
    assert (view["assignments"], row["can_delete"]) == ([], False)


async def test_a_start_that_cannot_save_the_dropped_choices_still_loads(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next start tries again."""
    key = (await _save(admin))["profile"]["key"]
    await _assign(admin, "panel", entry.entry_id, key)
    await _removed_before_the_fix(hass, entry, monkeypatch)
    with monkeypatch.context() as full:
        full.setattr(
            ProfileLibrary, "_async_save_verified", AsyncMock(side_effect=OSError)
        )
        await _restart(hass)
    view = await _ok(admin, "list")
    assert [a["target"] for a in view["assignments"]] == [entry.entry_id]
    await _restart(hass)
    assert (await _ok(admin, "list"))["assignments"] == []
