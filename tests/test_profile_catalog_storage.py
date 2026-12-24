"""Profile convergence and removal against actual Home Assistant Store files."""

# ruff: noqa: F401, F811 -- shared Home Assistant fixtures.

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device_profiles import async_get_profile_library
from custom_components.panel_assistant.panel_backup import TRIGGER_MANUAL
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.runtime import async_get_panel_backups
from tests.test_device_profiles import YAML, _ok, admin, library
from tests.test_embed import SessionPanel, entry, live, panel, session_panels
from tests.test_entity_filter_documents import hass_storage
from tests.test_profile_migration import _answer, _catalog, _migrate, _ref, _summary
from tests.test_profile_retention import _backup_with_profile


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every profile library document that reached its Store file, in order."""
    writes: list[dict[str, Any]] = []

    def count(method: str) -> None:
        write = getattr(storage, method)

        def counted(filename: Any, *args: Any, **kwargs: Any) -> None:
            write(filename, *args, **kwargs)
            if Path(filename).name == f"{DOMAIN}.device_profiles":
                writes.append(json.loads(Path(filename).read_bytes())["data"])

        monkeypatch.setattr(storage, method, counted)

    count("write_utf8_file")
    count("write_utf8_file_atomic")
    return writes


async def test_follow_writes_only_changed_catalogues(
    hass: HomeAssistant,
    library: None,
    entry: MockConfigEntry,
    written: list[dict[str, Any]],
) -> None:
    profiles = await async_get_profile_library(hass)
    first = _catalog()
    changed = _catalog(issues=["changed"])
    for catalog in (first, deepcopy(first), changed, deepcopy(changed)):
        await profiles.async_follow_intent(entry.entry_id, catalog)
    assert [data["managed"]["catalogs"][entry.entry_id] for data in written] == [
        first,
        changed,
    ]


@pytest.mark.parametrize("backup", [False, True])
async def test_removal_prunes_catalogue_and_migration_but_keeps_yaml(
    hass: HomeAssistant,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    backup: bool,
) -> None:
    _answer(live, _catalog(_summary()), {_ref()["revision"]: YAML})
    await _migrate(admin, entry)
    profiles = await async_get_profile_library(hass)
    before = await profiles.store.async_load()
    assert before is not None
    assert entry.entry_id in before["managed"]["catalogs"]
    assert entry.entry_id in before["migrations"]
    key = before["migrations"][entry.entry_id]["keys"][0]
    if backup:
        backups = async_get_panel_backups(hass)
        assert backups is not None
        await backups.async_add(
            entry.entry_id, _backup_with_profile(_ref()), trigger=TRIGGER_MANUAL
        )
    # The migration receipt alone still protects the backup's revision.
    _answer(live, _catalog(catalog_revision=8), {})
    await _ok(admin, "panel", entry_id=entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)
    after = await profiles.store.async_load()
    assert after is not None
    assert entry.entry_id not in after["managed"]["catalogs"]
    assert entry.entry_id not in after["migrations"]
    assert YAML in after["profiles"]
    restored = ProfileLibrary(hass)
    await restored.async_load()
    assert restored.get(key)["can_delete"] is not backup
