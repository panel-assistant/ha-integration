"""Properties of the recovery bootstrap helpers in ``local_adb_bootstrap.py``.

Covers ``prepared_asset`` (the admission check for the staged helper file:
exact field set, exact app-private cache path, lowercase hex digests, and a
32-hex lease only for the leased form) and ``bootstrap_command`` (the shell
text sent to the panel: framed by nonce markers, one quoted program argument,
paths shell-quoted, digest compared on the root-owned copy).
"""

from __future__ import annotations

import re
import shlex
from pathlib import PurePosixPath

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.panel_assistant import adb_protocol as adb
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.local_adb_bootstrap import (
    RECOVERY_DIRECTORY,
    PreparedAsset,
    bootstrap_command,
    prepared_asset,
)

_HEX = "0123456789abcdef"
_SHA = st.text(_HEX, min_size=64, max_size=64)
_LEASE = st.text(_HEX, min_size=32, max_size=32)
_PREFIX = st.sampled_from(["/data/user/0", "/data/data"])
_NONCE = st.text(_HEX, min_size=32, max_size=32)


def _path(prefix: str, sha: str, leased: bool) -> str:
    kind = "managed" if leased else "helper"
    return f"{prefix}/{PACKAGE_ID}/cache/adb-recovery/{kind}-{sha}"


@st.composite
def _valid(draw, leased=None):
    leased = draw(st.booleans()) if leased is None else leased
    sha = draw(_SHA)
    result = {
        "path": _path(draw(_PREFIX), sha, leased),
        "sha256": sha,
        "build_id": draw(_SHA),
    }
    if leased:
        result["lease"] = draw(_LEASE)
    return result, leased


def _refused(result, leased):
    with pytest.raises(adb.InstallAdbError) as info:
        prepared_asset(result, leased=leased)
    return info.value.code is adb.InstallAdbErrorCode.INVALID_REQUEST


@given(_valid())
def test_well_formed_result_is_admitted_unchanged(case):
    """A well-formed staging result is admitted with its fields carried over.

    Promised by ``prepared_asset``: it admits the exact bundled file staged in
    the app's private cache; the lease is kept only for the leased form.
    """
    result, leased = case
    asset = prepared_asset(result, leased=leased)
    assert asset == PreparedAsset(
        result["path"],
        result["sha256"],
        result["build_id"],
        result.get("lease"),
    )


@given(_valid(), st.text(min_size=1, max_size=8), st.integers(0, 1000))
def test_extra_or_missing_field_is_refused(case, extra_key, junk):
    """Any added or removed field refuses the result with INVALID_REQUEST.

    Promised by ``prepared_asset``: the key set must equal the exact set.
    """
    result, leased = case
    expected = set(result)
    assume(extra_key not in expected)
    assert _refused({**result, extra_key: junk}, leased)
    for key in expected:
        assert _refused({k: v for k, v in result.items() if k != key}, leased)


@given(_valid(), st.sampled_from(["path", "sha256", "build_id"]), st.data())
def test_digest_or_path_that_is_not_exact_is_refused(case, field, data):
    """A digest that is not 64 lowercase hex, or a path off the cache, is refused.

    Promised by ``prepared_asset``: ``_SHA`` full-matches both digests and the
    path must be one of the two app-private cache locations for the digest.
    """
    result, leased = case
    original = result[field]
    if field == "path":
        bad = data.draw(
            st.one_of(
                st.text(max_size=80),
                st.just(original + "/"),
                st.just(original.replace("/cache/", "/files/")),
                st.just(original.replace("/data/user/0", "/data/user/1")),
                st.just("../" + original),
                st.just(original.replace(PACKAGE_ID, "com.example.other")),
            )
        )
    else:
        bad = data.draw(
            st.one_of(
                st.text(max_size=70),
                st.just(original.upper()),
                st.just(original + "0"),
                st.just(original[:-1]),
                st.just(original + "\n"),
                st.integers(),
                st.none(),
            )
        )
    assume(bad != original)
    # The build id is independent of the path: another valid digest is fine.
    assume(field != "build_id" or not re.fullmatch(r"[0-9a-f]{64}", str(bad)))
    assert _refused({**result, field: bad}, leased)


@given(_valid(), st.sampled_from(["sha256", "build_id"]))
def test_uppercase_digest_is_refused(case, field):
    """A digest with uppercase hex is refused, even when the path matches it.

    Promised by ``prepared_asset``: digests must full-match the lowercase
    64-hex pattern.
    """
    result, leased = case
    upper = result[field].upper()
    assume(upper != result[field])
    changed = {**result, field: upper}
    if field == "sha256":
        changed["path"] = result["path"].replace(result["sha256"], upper)
    assert _refused(changed, leased)


@given(
    _valid(),
    st.sampled_from(["/sdcard", "/data/local/tmp", "/data/user/10", "/data/user/0/x"]),
)
def test_path_under_any_other_root_is_refused(case, root):
    """A path under a root other than the app's own private cache is refused.

    Promised by ``prepared_asset``: only the two app-private cache locations
    (``/data/user/0`` and ``/data/data``) are admitted.
    """
    result, leased = case
    path = result["path"]
    moved = root + path[path.index("/" + PACKAGE_ID) :]
    assert _refused({**result, "path": moved}, leased)


@given(_valid(leased=True), st.data())
def test_leased_form_needs_a_32_hex_lease(case, data):
    """A leased result without a 32-lowercase-hex lease string is refused.

    Promised by ``prepared_asset``: the leased form adds ``lease`` and checks it
    against the 32-hex pattern.
    """
    result, _ = case
    bad = data.draw(
        st.one_of(
            st.text(max_size=40),
            st.just(result["lease"].upper()),
            st.just(result["lease"] + "0"),
            st.just(result["lease"] + "\n"),
            st.integers(),
            st.none(),
        )
    )
    assume(bad != result["lease"])
    assert _refused({**result, "lease": bad}, True)


@given(_valid())
def test_leased_and_unleased_forms_do_not_cross_admit(case):
    """A result staged for one form is refused when checked as the other.

    Promised by ``prepared_asset``: ``helper-<sha>`` is the plain file name and
    ``managed-<sha>`` (plus a lease) is the leased one, so neither passes as the
    other, whatever else matches.
    """
    result, leased = case
    assert _refused(result, not leased)


_SEGMENT = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="/\x00"),
    min_size=1,
    max_size=12,
)
_PATH = st.lists(_SEGMENT, min_size=3, max_size=6).map(
    lambda parts: "/" + "/".join(parts)
)
_FRAME = re.compile(
    r"echo HAPANELD_BOOTSTRAP_BEGIN:(?P<n>[0-9a-f]+); sh -c (?P<q>.*); "
    r"echo HAPANELD_BOOTSTRAP_END:(?P=n):\$\?",
    re.DOTALL,
)


@given(_PATH, _SHA, _NONCE)
def test_command_is_framed_by_nonce_and_one_quoted_program(path, sha, nonce):
    """The command is BEGIN marker, one quoted program for ``sh -c``, END marker.

    Promised by ``bootstrap_command`` and its reader ``_parse_single_section``:
    both markers carry the nonce, and the program must reach the shell as a
    single argument whatever characters the source path contains.
    """
    command = bootstrap_command(path, sha, nonce)
    match = _FRAME.fullmatch(command)
    assert match is not None
    assert match["n"] == nonce
    assert len(shlex.split(match["q"])) == 1


@given(_PATH, _SHA, _NONCE)
def test_program_quotes_every_path_and_pins_the_digest(path, sha, nonce):
    """Source, ancestors and stage appear shell-quoted; the digest is compared.

    Promised by the ``bootstrap_command`` docstring: the digest is proved on the
    root-owned copy before execution, and paths come from untrusted text so
    each is quoted with ``shlex.quote``.
    """
    program = shlex.split(_FRAME.fullmatch(bootstrap_command(path, sha, nonce))["q"])[0]
    posix = PurePosixPath(path)
    for item in (
        path,
        str(posix.parent),
        str(posix.parents[1]),
        str(posix.parents[2]),
        f"{RECOVERY_DIRECTORY}/.stage-{nonce}",
    ):
        assert shlex.quote(item) in program
    assert f'[ "$1" = {sha} ] || exit 1' in program


@given(_PATH, _SHA, _NONCE, _NONCE)
def test_command_is_deterministic_and_nonce_scoped(path, sha, nonce, other):
    """The same inputs give the same command; a new nonce changes the stage.

    Promised by ``bootstrap_command``: refusing an existing stage name avoids
    clobbering a competing bootstrap, so each invocation names its own stage.
    """
    assert bootstrap_command(path, sha, nonce) == bootstrap_command(path, sha, nonce)
    assume(other != nonce)
    assert bootstrap_command(path, sha, other) != bootstrap_command(path, sha, nonce)
