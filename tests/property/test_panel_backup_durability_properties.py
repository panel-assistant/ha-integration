"""Property tests for the settings restore point durability helpers.

Covers ``panel_backup_durability``: ``sync_recovery_point`` must flush the
index, every named object and every directory entry up to the config
directory (children before parents), and ``verify_recovery_archive`` must
only accept an archive whose manifest is this producer's own, for this
discovery id, with declared restore entries, refusing everything else with
``PanelBackupInvalidError``.
"""

import json
import os
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupInvalidError,
)
from custom_components.panel_assistant.panel_backup_durability import (
    sync_recovery_point,
    verify_recovery_archive,
)

_DIDS = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_", min_size=1, max_size=20
)
_SCALARS = st.one_of(
    st.text(max_size=10),
    st.integers(-5, 5),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
)
_CONFIGS = st.dictionaries(st.text(min_size=1, max_size=8), _SCALARS, min_size=1)
_DIGESTS = st.lists(
    st.text(alphabet="0123456789abcdef", min_size=8, max_size=16),
    min_size=0,
    max_size=6,
)


def _zip(manifest: object) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
    return buffer.getvalue()


def _manifest(did: str, config: dict, schema: int = 1) -> dict:
    return {
        "kind": "ha-paneld-backup",
        "discovery_id": did,
        "schema": schema,
        "config": config,
        "entity_state": {},
    }


@given(did=_DIDS, config=_CONFIGS, schema=st.integers(1, 50))
def test_well_formed_archive_is_accepted(did, config, schema):
    """A producer manifest for the same discovery id passes.

    Promised by verify_recovery_archive: it checks identity and declared entries.
    """
    verify_recovery_archive(_zip(_manifest(did, config, schema)), did)


@pytest.mark.parametrize(
    "flaw",
    [
        "kind",
        "other_did",
        "schema_zero",
        "schema_bool",
        "schema_str",
        "config_empty",
        "config_list",
        "config_nested",
        "companion",
        "no_entity_state",
        "entity_state_list",
        "config_missing",
    ],
)
@given(did=_DIDS, other=_DIDS, config=_CONFIGS)
def test_any_identity_or_entry_flaw_is_refused(flaw, did, other, config):
    """Each single flaw makes the archive unusable for offload.

    Promised by verify_recovery_archive: only this producer's Companion-excluded
    archive for this discovery id, with restore entries, authorises offload.
    """
    manifest = _manifest(did, config)
    asked = did
    if flaw == "kind":
        manifest["kind"] = "something-else"
    elif flaw == "other_did":
        asked = did + "x" + other
    elif flaw == "schema_zero":
        manifest["schema"] = 0
    elif flaw == "schema_bool":
        manifest["schema"] = True
    elif flaw == "schema_str":
        manifest["schema"] = "1"
    elif flaw == "config_empty":
        manifest["config"] = {}
    elif flaw == "config_list":
        manifest["config"] = [1]
    elif flaw == "config_nested":
        manifest["config"] = {**config, "x__nested": {"a": 1}}
    elif flaw == "companion":
        manifest["companion"] = {}
    elif flaw == "no_entity_state":
        del manifest["entity_state"]
    elif flaw == "entity_state_list":
        manifest["entity_state"] = []
    else:
        del manifest["config"]
    with pytest.raises(PanelBackupInvalidError):
        verify_recovery_archive(_zip(manifest), asked)


@given(data=st.binary(max_size=200), did=_DIDS)
def test_arbitrary_bytes_only_raise_the_invalid_error(data, did):
    """Garbage input is refused with PanelBackupInvalidError, never another error.

    Promised by verify_recovery_archive: callers treat that one error as refusal.
    """
    with pytest.raises(PanelBackupInvalidError):
        verify_recovery_archive(data, did)


@given(manifest=st.one_of(st.none(), st.integers(), st.text(), st.lists(st.integers())))
def test_non_object_manifest_is_refused(manifest):
    """A manifest that is not a JSON object is refused cleanly.

    Promised by verify_recovery_archive and verify_panel_backup.
    """
    with pytest.raises(PanelBackupInvalidError):
        verify_recovery_archive(_zip(manifest), "abc")


@settings(max_examples=25)
@given(digests=_DIGESTS, depth=st.integers(0, 2))
def test_sync_flushes_every_file_and_directory_children_first(digests, depth):
    """Files and every directory up to config are flushed, deepest first.

    Promised by sync_recovery_point: index, objects and directory entries are
    synced up to the HA config, so a directory entry never outlives its child.
    """
    with tempfile.TemporaryDirectory() as raw:
        config = Path(raw).resolve() / "cfg"
        store = config / "st"
        store.mkdir(parents=True)
        index = store / "index.json"
        index.write_text("{}")
        objects = config
        for part in range(depth):
            objects = objects / f"s{part}"
        objects = objects / "objects"
        wanted = {index}
        for digest in set(digests):
            path = objects / digest[:2] / digest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            wanted.add(path)
        opened: dict[int, Path] = {}
        synced: list[Path] = []
        real_open = os.open

        def spy_open(path, flags, *args, **kwargs):
            fd = real_open(path, flags, *args, **kwargs)
            opened[fd] = Path(path)
            return fd

        def spy_fsync(fd):
            synced.append(opened.get(fd, Path(os.readlink(f"/proc/self/fd/{fd}"))))

        with patch("os.open", spy_open), patch("os.fsync", spy_fsync):
            sync_recovery_point(index, objects, digests)
        dirs = [p for p in synced if p.is_dir()]
        files = {p for p in synced if not p.is_dir()}
        assert files == wanted
        expected_dirs = {config}
        for path in wanted:
            expected_dirs.update(p for p in path.parents if config in p.parents)
        assert set(dirs) == expected_dirs
        assert len(dirs) == len(set(dirs))
        assert [len(p.parts) for p in dirs] == sorted(
            (len(p.parts) for p in dirs), reverse=True
        )


@given(digest=st.text(alphabet="0123456789abcdef", min_size=8, max_size=16))
@settings(max_examples=15)
def test_object_outside_config_is_refused_before_any_directory_sync(digest):
    """An index and objects outside the config tree raise rather than sync.

    Promised by sync_recovery_point: the paths are relative to the HA config.
    """
    with tempfile.TemporaryDirectory() as raw:
        config = Path(raw).resolve() / "cfg"
        (config / "s").mkdir(parents=True)
        index = config / "s" / "index.json"
        index.write_text("{}")
        outside = Path(raw).resolve() / "elsewhere"
        target = outside / digest[:2] / digest
        target.parent.mkdir(parents=True)
        target.write_bytes(b"x")
        with patch("os.fsync"), pytest.raises(ValueError):
            sync_recovery_point(index, outside, [digest])
