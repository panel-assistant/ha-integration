"""Panel Assistant 1.1 starts on the files each released version left behind.

The files are real: ``old_home_generator.py`` had the released code write them in
a home that was lived in. Each test starts today's Panel Assistant on a copy, lets
the same panels reconnect with the app they already had, and compares what the
owner sees with what the old version last showed (``seen``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from custom_components.panel_assistant import release, update_policy
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.runtime import async_get_panel_backups

from .played_panel import (
    DOMAIN,
    ENTRIES,
    HOMES,
    KEY_PLACEHOLDER,
    App,
    Disk,
    PlayedHome,
    as_files,
    seen,
)

RELEASED = ("1.0.5", "1.0.10", "1.0.12", "1.1.0-rc1")
#: The home of 1.0.12 whose owner updated the panels first, to today's app.
PANELS_FIRST = "1.0.12-then-app-1.1.0"
TODAY = App.released("1.1.0")

type StartsOn = Callable[..., PlayedHome]


def _kept(name: str) -> dict[str, Any]:
    kept: dict[str, Any] = json.loads((HOMES / f"{name}.json").read_text())
    return kept


def _store(disk: Disk, key: str) -> Any:
    return json.loads(disk[f".storage/{key}"])["data"]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StartsOn:
    """Today's Panel Assistant, to be started on what a released version left."""
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", TODAY.version)
    monkeypatch.setattr(update_policy, "PAIRED_APP", (TODAY.version, TODAY.code))

    def on(name: str, disk: Disk | None = None, app: App | None = None) -> PlayedHome:
        config = tmp_path / f"config-{len(list(tmp_path.iterdir()))}"
        for path, content in (disk or _files(name)).items():
            (config / path).parent.mkdir(parents=True, exist_ok=True)
            (config / path).write_bytes(content)
        origin = _kept(name)["origin"]
        world = PlayedHome(config, app or App.released(origin["app"]))
        world.releases.published = [
            App.released(origin["app"]),
            App.released(origin["offered"]),
        ]
        # An hour after the old version was stopped.
        world.home.clock.now = origin["lived_seconds"] + 3600
        monkeypatch.setattr(
            release, "_RELEASE_PUBLIC_KEY_PEM", world.releases.public_key
        )
        return world

    return on


def _files(name: str) -> Disk:
    disk = as_files(_kept(name)["files"])
    key = b"%064x" % 0x1C0DE
    disk[ENTRIES] = disk[ENTRIES].replace(KEY_PLACEHOLDER.encode(), key)
    return disk


def _disk(config: Path) -> Disk:
    return {
        str(path.relative_to(config)): path.read_bytes()
        for path in sorted(config.rglob("*"))
        if path.is_file()
    }


@contextmanager
def _every_power_cut(config: Path) -> Iterator[list[Disk]]:
    """Keep the disk as it is just before each rename or removal.

    Every file here is written beside its place and renamed into it, so these
    are all the states a power cut can leave behind.
    """
    disks: list[Disk] = []
    with ExitStack() as stack:
        for name in ("rename", "replace", "remove", "unlink"):
            real = getattr(os, name)

            def change(*args: Any, _real: Any = real, **kwargs: Any) -> None:
                if (disk := _disk(config)) not in disks:
                    disks.append(disk)
                _real(*args, **kwargs)

            stack.enter_context(patch.object(os, name, change))
        yield disks


def _offered(world: PlayedHome) -> dict[str, Any]:
    """What the pages of today's Panel Assistant offer that has no entity."""
    voice = world.owner(f"{DOMAIN}/voice")
    profiles = world.owner(f"{DOMAIN}/profiles", action="list")["profiles"]
    store = async_get_panel_backups(world.hass)
    assert store is not None
    return {
        "wake words": sorted(
            word["phrase"] for word in voice["words"] if word["source"] != "bundled"
        ),
        "backups": {
            entry_id: [
                (
                    backup.taken_at,
                    _manifest(world.home.run(store.async_archive(entry_id, backup.id))),
                )
                for backup in reversed(store.snapshots(entry_id))
            ]
            for entry_id in store.panels()
        },
        "logs": world.owner(f"{DOMAIN}/fleet_log_policy")["policy"],
        "automatic updates": world.owner(f"{DOMAIN}/panel_updates")["enabled"],
        "panel search": world.owner(f"{DOMAIN}/known_panel_search")["enabled"],
        "gestures": world.owner(f"{DOMAIN}/gestures")["bindings"],
        "own profiles": {
            profile["display_name"]: profile["follower_count"]
            for profile in profiles
            if profile["source"] == "custom"
        },
    }


def _after_a_while(world: PlayedHome) -> dict[str, Any]:
    world.pass_time(300)
    shown = {**seen(world.hass), "offered": _offered(world)}
    _assert_owed_setup_can_be_finished(world, shown)
    return shown


def _assert_owed_setup_can_be_finished(
    world: PlayedHome, shown: dict[str, Any]
) -> None:
    """Setup a panel still owes has one Repair: its failed update's, or its own."""
    for entry in world.hass.config_entries.async_entries(DOMAIN):
        if "device_setup_owed" in entry.data:
            repairs = {
                panel_failure_issue_id(f"update:{entry.entry_id}"),
                f"device_setup_unfinished_{entry.entry_id}",
            } & shown["repairs"].keys()
            assert len(repairs) == 1, entry.title
            assert world.can_repair(repairs.pop()), entry.title


def _expected(version: str) -> dict[str, Any]:
    """What the owner saw before, less what 1.1 drops by decision."""
    before = _kept(version)["seen"]
    for entry in before["entries"].values():
        # A stable Panel Assistant offers stable apps, whatever a panel had chosen.
        entry["options"].pop("prerelease_panel_builds", None)
    # The panels no longer say whether Home Assistant's own app has an update.
    for entity_id, entity in list(before["entities"].items()):
        if entity["unique_id"].endswith("_ha_companion_update"):
            del before["entities"][entity_id], before["updates"][entity_id]
    # Finishing the setup is part of Try again in the Repair of the failed update.
    before["repairs"] = {
        issue_id: issue
        for issue_id, issue in before["repairs"].items()
        if issue["text"] != "device_setup_unfinished"
    }
    return before


def _backups(version: str) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """Every backup a 1.0 version kept: its date, and the manifest inside it."""
    found: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    disk = _files(version)
    for path in sorted(path for path in disk if path.endswith(".zip")):
        receipt = json.loads(disk[f"{path}.json"])
        assert receipt["sha256"] == sha256(disk[path]).hexdigest()
        kept = found.setdefault(Path(path).name.partition("-")[0], [])
        kept.append((receipt["taken_at"], _manifest(disk[path])))
    return found


def _manifest(archive: bytes) -> dict[str, Any]:
    with ZipFile(BytesIO(archive)) as opened:
        manifest: dict[str, Any] = json.loads(opened.read("manifest.json"))
    return manifest


@pytest.mark.parametrize("name", [*RELEASED, PANELS_FIRST])
def test_the_files_are_those_of_the_released_version(name: str) -> None:
    """A fixture that lost its old shape would make the tests below prove nothing."""
    disk = _files(name)
    origin = _kept(name)["origin"]
    version = name.partition("-then-")[0]
    assert origin["manifest_version"] == version
    assert origin["ran_from"].startswith(f"released-src/{version}/")
    entries = _store(disk, "core.config_entries")["entries"]
    assert {(e["version"], e["minor_version"]) for e in entries} == {(1, 3)}
    options = [set(entry["options"]) for entry in entries]
    assert ({"prerelease_panel_builds"} in options) == (version in ("1.0.5", "1.0.10"))
    assert ({"duck_players"} in options) == (version == "1.1.0-rc1")
    stores = {Path(path).name for path in disk}
    assert not stores & {f"{DOMAIN}.adb_key", f"{DOMAIN}.voice_stream", "auth"}
    kept = {entry: len(backups) for entry, backups in _backups(name).items()}
    if version == "1.1.0-rc1":
        assert f"{DOMAIN}.shared_settings" in stores
        assert not kept
    else:
        assert f"{DOMAIN}.panel_logs" in stores
        assert f"{DOMAIN}.shared_settings" not in stores
        assert sorted(kept.values()) == ([1, 5] if name == version else [1, 2, 5])


@pytest.mark.parametrize("version", RELEASED)
def test_an_owner_who_updates_loses_nothing(home: StartsOn, version: str) -> None:
    before = _expected(version)
    world = home(version)
    saved = _store(_files(version), "core.config_entries")["entries"]
    with world:
        world.pass_time(300)
        after = seen(world.hass)
        offered = _offered(world)
        _assert_owed_setup_can_be_finished(world, after)
        assert after["entries"] == before["entries"]
        for entry in saved:
            now = world.hass.config_entries.async_get_entry(entry["entry_id"])
            assert now is not None
            assert entry["data"].items() <= now.data.items()
        assert after["devices"] == before["devices"]
        assert before["entities"].items() <= after["entities"].items()
        assert after["repairs"] == before["repairs"]
        assert after["updates"] == before["updates"]
        # Nothing new asks for attention either: 1.1 adds its entities disabled.
        new = after["entities"].keys() - before["entities"].keys()
        assert {after["entities"][name]["disabled"] for name in new} <= {"integration"}
        assert [panel.name for panel in world.panels if panel.connected] == [
            panel.name for panel in world.kept
        ]
        assert set(world.shed.refusals) == {"entry_removed"}
        for issue_id, issue in after["repairs"].items():
            assert not issue["fixable"] or world.can_repair(issue_id), issue
        # The panels are asked for their logs, as they were before.
        for panel in world.kept:
            assert panel.granted["logs"]["sources"] == {"app": 4, "system": 6}
        assert offered["logs"] == {
            "destination": "udp",
            "host": "192.0.2.50",
            "port": 1514,
            "app_level": 4,
            "system_level": 6,
            "also_home_assistant": False,
        }
        assert offered["wake words"] == ["Hey Lighthouse"]
        assert offered["automatic updates"] is False
        if version == "1.1.0-rc1":
            assert offered["gestures"]["two_double_tap"] == "back"
            assert offered["panel search"] is False
            assert offered["own profiles"] == {"My tablet": 1}
            store = _store(_files(version), f"{DOMAIN}.panel_backups")
            assert {
                entry_id: [taken_at for taken_at, _ in backups]
                for entry_id, backups in offered["backups"].items()
            } == {
                entry_id: [backup["taken_at"] for backup in kept["snapshots"]]
                for entry_id, kept in store["panels"].items()
            }
        else:
            assert offered["backups"] == _backups(version)
        assert not world.unknown


# 1.0.10 and 1.0.12 leave the same set of files as 1.0.5.
@pytest.mark.parametrize("version", ["1.0.5", "1.1.0-rc1"])
def test_a_power_cut_during_the_first_start_loses_nothing(
    home: StartsOn, version: str
) -> None:
    world = home(version)
    with _every_power_cut(world.config_dir) as disks, world:
        clean = _after_a_while(world)
        world.stop()
    # Its own files, and Core's registries: far fewer means a write was missed.
    assert len(disks) > 20
    wrong = {}
    for number, disk in enumerate(disks):
        with home(version, disk) as again:
            if (found := _after_a_while(again)) != clean:
                wrong[number] = found
    assert wrong == {}


@pytest.fixture
def both_updated(home: StartsOn) -> Callable[[str], dict[str, Any]]:
    """What an owner sees who updated Panel Assistant and the panels together."""

    def shown(version: str) -> dict[str, Any]:
        with home(version, app=TODAY) as world:
            return _comparable(_after_a_while(world))

    return shown


def _comparable(shown: dict[str, Any]) -> dict[str, Any]:
    """Without the backups: updating a panel through Panel Assistant adds one."""
    offered = {
        name: view for name, view in shown["offered"].items() if name != "backups"
    }
    return {**shown, "offered": offered}


def _open_repairs(shown: dict[str, Any]) -> set[str]:
    return {issue["text"] for issue in shown["repairs"].values()}


@pytest.mark.parametrize("version", RELEASED)
def test_updating_the_panels_after_panel_assistant_ends_the_same(
    home: StartsOn, both_updated: Callable[[str], dict[str, Any]], version: str
) -> None:
    with home(version) as world:
        world.releases.published = [TODAY]
        world.pass_time(300)
        world.update_panels(TODAY)
        after = _comparable(_after_a_while(world))
    assert after == both_updated(version)
    before = _expected(version)["entities"]
    assert before.items() <= after["entities"].items()
    assert _open_repairs(after) == {"volume_number_removed"}


def test_updating_the_panels_before_panel_assistant_ends_the_same(
    home: StartsOn, both_updated: Callable[[str], dict[str, Any]]
) -> None:
    with home(PANELS_FIRST) as world:
        after = _comparable(_after_a_while(world))
    assert after == both_updated("1.0.12")
    before = _expected("1.0.12")["entities"]
    assert before.items() <= after["entities"].items()
    assert _open_repairs(after) == {"volume_number_removed"}


def test_the_released_1_0_12_works_with_the_1_1_app() -> None:
    """Recorded from the released code: owners will meet this order."""
    before = _kept("1.0.12")["seen"]
    after = _kept(PANELS_FIRST)["seen"]
    for panel in ("attic", "porch", "cellar"):
        entity_id = f"update.{panel}_panel_assistant_update"
        assert before["updates"][entity_id] == ["on", "1.0.11", "1.1.0"]
        assert after["updates"][entity_id] == ["off", "1.1.0", "1.1.0"]
    # Nothing is lost but the update of Home Assistant's own app.
    assert after["entities"] == _expected("1.0.12")["entities"]
    assert after["entries"] == before["entries"]
    # The updates that failed are done; what 1.0.12 finishes over ADB, which
    # nobody plays here, it asks its owner to finish.
    assert _open_repairs(after) == {"volume_number_removed", "device_setup_unfinished"}
