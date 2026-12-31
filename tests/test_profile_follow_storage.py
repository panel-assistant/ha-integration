"""Profile edits publish one durable desired revision for actual followers."""

# ruff: noqa: F401, F811 -- shared Home Assistant websocket fixtures.

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.runtime import DATA_PROFILES

from .test_device_profiles import YAML, _ok, _request, _save, admin, library


def _panel(hass: HomeAssistant, title: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=title, data={})
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("reload", [False, True])
@pytest.mark.parametrize("cached_catalog", [False, True])
async def test_reassign_keeps_sequence_history_and_refuses_stale_rejection(
    hass: HomeAssistant,
    admin: Any,
    reload: bool,
    cached_catalog: bool,
) -> None:
    entry = _panel(hass, "Following panel")
    saved = (await _save(admin))["profile"]
    await _assign(admin, entry, saved["key"])
    profiles = await async_get_profile_library(hass)
    previous = await profiles.async_follow_intent(
        entry.entry_id,
        {"profiles": []} if cached_catalog else None,
    )
    assert previous is not None
    # Restored/native sequence floors must also survive clearing the assignment.
    previous = await profiles.async_follow_sequence(
        entry.entry_id, previous["intent_id"], 73
    )
    assert previous is not None
    await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=None,
        expected_generation=profiles.generation,
    )
    assert await profiles.async_follow_intent(entry.entry_id, None) is None
    if reload:
        profiles = ProfileLibrary(hass)
        await profiles.async_load()
        hass.data[DOMAIN][DATA_PROFILES] = profiles
    await _assign(admin, entry, saved["key"])
    current = await profiles.async_follow_intent(entry.entry_id, None)
    assert current is not None
    assert current["sequence"] > previous["sequence"]
    assert current["intent_id"] != previous["intent_id"]
    assert not await profiles.async_follow_result(
        entry.entry_id,
        previous["intent_id"],
        {
            "state": "rejected",
            "desired_ref": previous["ref"],
            "applied_ref": None,
            "sequence": previous["sequence"],
            "error": "stale rejection",
        },
    )
    assert profiles.convergence(entry.entry_id)["state"] == "pending"


async def test_older_backup_cannot_recreate_a_previous_intent_token(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    entry = _panel(hass, "Following panel")
    saved = (await _save(admin))["profile"]
    backup = deepcopy(await Store(hass, 1, f"{DOMAIN}.device_profiles").async_load())
    assert backup is not None
    await _assign(admin, entry, saved["key"])
    profiles = await async_get_profile_library(hass)
    previous = await profiles.async_follow_intent(entry.entry_id, None)
    assert previous is not None
    await Store(hass, 1, f"{DOMAIN}.device_profiles").async_save(backup)
    restored = ProfileLibrary(hass)
    await restored.async_load()
    hass.data[DOMAIN][DATA_PROFILES] = restored
    await _assign(admin, entry, saved["key"])
    current = await restored.async_follow_intent(entry.entry_id, None)
    assert current is not None
    assert current["intent_id"] != previous["intent_id"]
    bumped = await restored.async_follow_sequence(
        entry.entry_id,
        current["intent_id"],
        previous["sequence"] + 1,
    )
    assert bumped is not None and bumped["sequence"] > previous["sequence"]
    assert not await restored.async_follow_result(
        entry.entry_id,
        previous["intent_id"],
        {"state": "rejected", "desired_ref": previous["ref"], "applied_ref": None},
    )


async def _assign(admin: Any, entry: MockConfigEntry, key: str) -> None:
    await _ok(
        admin,
        "assign",
        scope="panel",
        target=entry.entry_id,
        key=key,
        expected_generation=(await _ok(admin, "list"))["generation"],
    )


async def test_shared_edit_atomically_advances_offline_followers_and_retains_bytes(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    first, second = _panel(hass, "First"), _panel(hass, "Second")
    saved = await _save(admin)
    key = saved["profile"]["key"]
    for entry in (first, second):
        await _assign(admin, entry, key)
    profiles = await async_get_profile_library(hass)
    old = await profiles.async_follow_intent(first.entry_id, None)
    updated = await _ok(
        admin,
        "save",
        yaml=YAML + "# shared edit\n",
        edit_key=key,
        expected_generation=profiles.generation,
    )
    # A fresh library observes both follower intents and the new head together.
    restored = ProfileLibrary(hass)
    await restored.async_load()
    for entry in (first, second):
        intent = await restored.async_follow_intent(entry.entry_id, None)
        assert intent is not None and intent["key"] == updated["profile"]["key"]
        assert intent["state"] == "pending"
        assert intent["yaml"] == YAML + "# shared edit\n"
        assert old is not None and intent["intent_id"] != old["intent_id"]
    assert restored.get(key)["yaml"] == YAML
    assert not restored.get(key)["is_head"]
    assert restored.get(updated["profile"]["key"])["follower_count"] == 2
    assert [
        p["key"] for p in restored.discovery_documents() if p["source"] == "custom"
    ] == [updated["profile"]["key"]]


async def test_copy_and_explicit_panel_override_stay_independent(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    first, second = _panel(hass, "First"), _panel(hass, "Second")
    shared = (await _save(admin))["profile"]
    separate = (await _save(admin, YAML + "# separate custom copy\n"))["profile"]
    await _assign(admin, first, shared["key"])
    await _assign(admin, second, separate["key"])
    profiles = await async_get_profile_library(hass)
    before = await profiles.async_follow_intent(second.entry_id, None)
    await _ok(
        admin,
        "save",
        yaml=YAML + "# changed shared\n",
        edit_key=shared["key"],
        expected_generation=profiles.generation,
    )
    after = await profiles.async_follow_intent(second.entry_id, None)
    assert before == after
    assert after is not None and after["key"] == separate["key"]


async def test_failed_edit_publishes_neither_head_nor_follower_intent(
    hass: HomeAssistant,
    admin: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _panel(hass, "First")
    saved = (await _save(admin))["profile"]
    await _assign(admin, entry, saved["key"])
    profiles = await async_get_profile_library(hass)
    before = profiles.view()
    original = Store._async_write_data

    async def fail(self: Any, data: Any) -> None:
        if self.key == f"{DOMAIN}.device_profiles":
            raise WriteError("test unavailable storage")
        await original(self, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", fail)
        reply = await _request(
            admin,
            "save",
            yaml=YAML + "# uncommitted\n",
            edit_key=saved["key"],
            expected_generation=profiles.generation,
        )
    assert not reply["success"]
    assert reply["error"]["code"] == "profile_unavailable"
    assert profiles.view() == before


async def test_stale_revision_and_stale_worker_result_cannot_overwrite_new_desired(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    entry = _panel(hass, "First")
    original = (await _save(admin))["profile"]
    await _assign(admin, entry, original["key"])
    profiles = await async_get_profile_library(hass)
    old = await profiles.async_follow_intent(entry.entry_id, None)
    updated = await _ok(
        admin,
        "save",
        yaml=YAML + "# new desired\n",
        edit_key=original["key"],
        expected_generation=profiles.generation,
    )
    reply = await _request(
        admin,
        "save",
        yaml=YAML + "# stale browser\n",
        edit_key=original["key"],
        expected_generation=profiles.generation,
    )
    assert reply["error"]["code"] == "profile_conflict"
    assert old is not None
    assert not await profiles.async_follow_result(
        entry.entry_id,
        old["intent_id"],
        {"state": "applied", "applied_ref": old["ref"]},
    )
    current = await profiles.async_follow_intent(entry.entry_id, None)
    assert current is not None and current["ref"] == updated["profile"]["ref"]
    assert current["state"] == "pending"


async def test_migration_groups_proven_effective_settings_and_keeps_originals(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    from .test_device_profiles import _ref
    from .test_profile_migration import _catalog, _summary

    profiles = await async_get_profile_library(hass)
    entries = [
        _panel(hass, name) for name in ("First", "Same settings", "Different settings")
    ]
    documents = [
        YAML,
        YAML.replace("Owner panel", "Different name") + "# comment\n",
        YAML + "# operationally different fixture\n",
    ]
    keys = []
    for index, (entry, document) in enumerate(zip(entries, documents, strict=True)):
        fingerprint = {"version": 1, "sha256": ("a" if index < 2 else "b") * 64}
        summary = _summary(document, active=True, effective_configuration=fingerprint)
        snapshot = _catalog(summary, active=deepcopy(summary), entry_id=entry.entry_id)
        inventory = {
            "snapshot": snapshot,
            "complete": True,
            "retained_local": [],
            "documents": [
                {
                    "yaml": document,
                    "ref": _ref(document),
                    "origin": "imported",
                    "effective_configuration": fingerprint,
                }
            ],
        }
        migration = await profiles.async_migrate(inventory, profiles.generation)
        keys.append(migration["migration"]["keys"][0])
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.get(keys[0])["profile_id"] == restored.get(keys[1])["profile_id"]
    assert restored.get(keys[0])["profile_id"] != restored.get(keys[2])["profile_id"]
    for key, document in zip(keys, documents, strict=True):
        assert restored.get(key)["yaml"] == document
    first = await restored.async_follow_intent(entries[0].entry_id, None)
    same = await restored.async_follow_intent(entries[1].entry_id, None)
    different = await restored.async_follow_intent(entries[2].entry_id, None)
    assert first is not None and same is not None and different is not None
    assert first["key"] == same["key"] != different["key"]


def _inventory(entry: MockConfigEntry, document: str) -> dict[str, Any]:
    from .test_device_profiles import _ref
    from .test_profile_migration import _catalog, _summary

    fingerprint = {"version": 1, "sha256": "a" * 64}
    summary = _summary(document, active=True, effective_configuration=fingerprint)
    return {
        "snapshot": _catalog(
            summary, active=deepcopy(summary), entry_id=entry.entry_id
        ),
        "complete": True,
        "retained_local": [],
        "documents": [
            {
                "yaml": document,
                "ref": _ref(document),
                "origin": "imported",
                "effective_configuration": fingerprint,
            }
        ],
    }


async def test_importing_historical_bytes_does_not_revert_shared_head(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    entry = _panel(hass, "First")
    first = (await _save(admin))["profile"]
    await _assign(admin, entry, first["key"])
    profiles = await async_get_profile_library(hass)
    changed = await _ok(
        admin,
        "save",
        yaml=YAML + "# new head\n",
        edit_key=first["key"],
        expected_generation=profiles.generation,
    )
    await _save(admin, YAML)
    intent = await profiles.async_follow_intent(entry.entry_id, None)
    assert intent is not None and intent["key"] == changed["profile"]["key"]


@pytest.mark.parametrize("rename", [False, True])
async def test_migration_never_adopts_a_different_edited_head(
    hass: HomeAssistant,
    admin: Any,
    rename: bool,
) -> None:
    first, second = _panel(hass, "Edited"), _panel(hass, "Original settings")
    profiles = await async_get_profile_library(hass)
    captured = await profiles.async_migrate(
        _inventory(first, YAML), profiles.generation
    )
    original = captured["migration"]["keys"][0]
    changed = await _ok(
        admin,
        "save",
        yaml=YAML + "setting_defaults:\n  brightness: 30\n",
        edit_key=original,
        expected_generation=profiles.generation,
    )
    document = YAML.replace("Owner panel", "Other name") if rename else YAML
    await profiles.async_migrate(_inventory(second, document), profiles.generation)
    first_intent = await profiles.async_follow_intent(first.entry_id, None)
    second_intent = await profiles.async_follow_intent(second.entry_id, None)
    assert first_intent is not None and second_intent is not None
    assert first_intent["key"] == changed["profile"]["key"]
    assert second_intent["key"] != first_intent["key"]
    assert second_intent["yaml"] == document


async def test_capture_combines_already_stored_matching_custom_profiles(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    first, second = _panel(hass, "First"), _panel(hass, "Second")
    other = YAML.replace("Owner panel", "Another label")
    saved = [(await _save(admin, document))["profile"] for document in (YAML, other)]
    for entry, profile in zip((first, second), saved, strict=True):
        await _assign(admin, entry, profile["key"])
    profiles = await async_get_profile_library(hass)
    for entry, document in zip((first, second), (YAML, other), strict=True):
        await profiles.async_migrate(_inventory(entry, document), profiles.generation)
    followers = [
        await profiles.async_follow_intent(e.entry_id, None) for e in (first, second)
    ]
    assert followers[0] is not None and followers[1] is not None
    assert followers[0]["profile_id"] == followers[1]["profile_id"]
    assert followers[0]["key"] == followers[1]["key"]
    assert profiles.get(saved[1]["key"])["yaml"] == other


async def test_invalid_restored_intent_is_read_only_and_preserves_saved_bytes(
    hass: HomeAssistant,
    admin: Any,
) -> None:
    entry = _panel(hass, "First")
    saved = (await _save(admin))["profile"]
    await _assign(admin, entry, saved["key"])
    store = Store(hass, 1, f"{DOMAIN}.device_profiles")
    data = await store.async_load()
    assert data is not None
    del data["managed"]["intents"][entry.entry_id]["state"]
    await store.async_save(data)
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.view()["writable"] is False
    assert await store.async_load() == data


@pytest.mark.parametrize(
    "landed", [True, False], ids=["after-rename", "nothing-written"]
)
async def test_a_raised_profile_write_is_judged_by_what_the_disk_holds(
    hass: HomeAssistant,
    admin: Any,
    monkeypatch: pytest.MonkeyPatch,
    landed: bool,
) -> None:
    """Core 2027.1 raises a failed write, possibly after the rename."""
    saved = (await _save(admin))["profile"]
    profiles = await async_get_profile_library(hass)
    before, generation = profiles.view(), profiles.generation
    write = Store.async_save

    async def raising(self: Any, data: Any) -> None:
        if self.key != f"{DOMAIN}.device_profiles":
            await write(self, data)
            return
        if landed:
            await write(self, data)
        raise WriteError("controlled failure after the write")

    with monkeypatch.context() as fault:
        fault.setattr(Store, "async_save", raising)
        reply = await _request(
            admin,
            "save",
            yaml=YAML + "# raised write\n",
            edit_key=saved["key"],
            expected_generation=generation,
        )
    if landed:
        assert reply["success"], reply
        assert profiles.generation > generation
        assert profiles.view() != before
    else:
        assert not reply["success"]
        assert reply["error"]["code"] == "profile_unavailable"
        assert profiles.view() == before
        assert profiles.generation == generation
