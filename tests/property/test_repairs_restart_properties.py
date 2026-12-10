"""Property tests for the on-disk build reader in ``panel_assistant.repairs_restart``.

Covers ``read_installed_build``: the version and build it reports for a
directory of integration files, the older-layout fallback to ``const.py``, and
the rule that an unreadable or half-copied directory gives None.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.repairs_restart import read_installed_build

versions = st.text(max_size=20)
builds = st.integers(0, 10**9)
pad = st.text(alphabet=" \t", max_size=3)
noise = st.lists(
    st.sampled_from(["# comment", "X = 1", "", "import os", "NAME = 'a'"]), max_size=4
)


def _source(build: int, before: list[str], after: list[str], p1: str, p2: str) -> str:
    line = f"INTEGRATION_BUILD{p1}={p2}{build}"
    return "\n".join([*before, line, *after]) + "\n"


def _write(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text, encoding="utf-8")


def _read(files: dict[str, str | bytes]) -> object:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, content in files.items():
            if isinstance(content, bytes):
                (root / name).write_bytes(content)
            else:
                _write(root, name, content)
        return read_installed_build(root)


@given(
    versions, builds, noise, noise, pad, pad, st.sampled_from(["build.py", "const.py"])
)
def test_reads_back_what_the_files_describe(
    version, build, before, after, p1, p2, fname
):
    """A readable directory reports exactly its manifest version and build number.

    Promised by read_installed_build ("Return the version and build the files
    under root describe"), for both the build.py and the older const.py layout.
    """
    files = {
        "manifest.json": json.dumps({"version": version, "name": "x"}),
        fname: _source(build, before, after, p1, p2),
    }
    assert _read(files) == (version, build)


@given(versions, builds, builds)
def test_build_file_wins_over_const_when_both_exist(version, new, old):
    """build.py supplies the number whenever it exists, even if const.py differs.

    Promised by the comment in read_installed_build: const.py is used only for
    a build from before the number had its own file.
    """
    files = {
        "manifest.json": json.dumps({"version": version}),
        "build.py": f"INTEGRATION_BUILD = {new}\n",
        "const.py": f"INTEGRATION_BUILD = {old}\n",
    }
    assert _read(files) == (version, new)


@given(
    st.sampled_from(
        ["no_manifest", "bad_json", "not_object", "no_version", "bad_bytes"]
    ),
    versions,
    builds,
)
def test_unreadable_manifest_gives_none(kind, version, build):
    """A missing, half-copied or malformed manifest is reported as None, never raised.

    Promised by the read_installed_build docstring ("None when they cannot be
    read, as while an update is still being copied").
    """
    source = f"INTEGRATION_BUILD = {build}\n"
    manifest: str | bytes | None = {
        "no_manifest": None,
        "bad_json": '{"version": "' + version.replace('"', "")[:3],
        "not_object": json.dumps([version]),
        "no_version": json.dumps({"name": version}),
        "bad_bytes": b"\xff\xfe\x00{",
    }[kind]
    files: dict[str, str | bytes] = {"build.py": source}
    if manifest is not None:
        files["manifest.json"] = manifest
    assert _read(files) is None


@given(
    st.one_of(
        st.integers(),
        st.floats(allow_nan=False, allow_infinity=False),
        st.booleans(),
        st.none(),
        st.lists(st.text(max_size=3), max_size=2),
    ),
    builds,
)
def test_non_string_version_gives_none(version, build):
    """A manifest whose version is not a string is treated as unreadable.

    Promised by the Build type (version is a str) and the explicit isinstance
    check in read_installed_build.
    """
    files = {
        "manifest.json": json.dumps({"version": version}),
        "build.py": f"INTEGRATION_BUILD = {build}\n",
    }
    assert _read(files) is None


@given(versions, noise, st.sampled_from(["build.py", "const.py", "none"]))
def test_missing_build_line_gives_none(version, lines, where):
    """Files that carry no build number, or no build file at all, give None.

    Promised by the read_installed_build docstring: an unknown build is None.
    """
    files: dict[str, str | bytes] = {"manifest.json": json.dumps({"version": version})}
    if where != "none":
        files[where] = "\n".join(lines) + "\n"
    assert _read(files) is None
