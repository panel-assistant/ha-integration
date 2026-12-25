"""Property tests for the pure rules in ``panel_assistant.install_adb``.

Covers the staging timeout, the remote staging path and staged-artifact
validation, the vendor firmware filter, the move-step shell command framing,
the two move observation parsers (shell text and typed fields) and the
transfer error's progress figures.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import install_adb as ia
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
    _MalformedAdbResponse,
)
from custom_components.panel_assistant.app_identity import (
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.vendor_provisioning import SHELLY_LAUNCHER

JOB_IDS = st.text(alphabet="0123456789abcdef", min_size=32, max_size=32)
NONCES = st.text(alphabet="0123456789abcdef", min_size=8, max_size=32)
PACKAGES = (LEGACY_PACKAGE_ID, PACKAGE_ID, SHELLY_LAUNCHER)


@given(st.integers(min_value=0, max_value=2**31))
def test_stage_timeout_is_bounded_and_covers_a_minimum_speed_copy(size: int) -> None:
    """The copy deadline stays in its bounds and fits a minimum-speed transfer.

    Promised by ``_stage_timeout`` ("time proportional to its verified local
    size", capped) and the stage timeout constants in ``install_adb``.
    """
    timeout = ia._stage_timeout(size)
    assert ia._STAGE_TIMEOUT_SECONDS <= timeout <= ia._STAGE_MAX_TIMEOUT_SECONDS
    if timeout < ia._STAGE_MAX_TIMEOUT_SECONDS:
        assert timeout >= size / ia._STAGE_MIN_BYTES_PER_SECOND


@given(
    st.integers(min_value=0, max_value=2**31), st.integers(min_value=0, max_value=2**20)
)
def test_stage_timeout_never_shrinks_for_a_bigger_file(size: int, extra: int) -> None:
    """A larger file never gets a shorter deadline (``_stage_timeout``)."""
    assert ia._stage_timeout(size) <= ia._stage_timeout(size + extra)


@given(JOB_IDS)
def test_remote_path_is_the_job_owned_staging_path(job_id: str) -> None:
    """A valid job id maps to one path under the install prefix, and back.

    Promised by ``_remote_path`` and ``_REMOTE_PREFIX`` (one job-owned path).
    """
    path = ia._remote_path(job_id)
    assert path == f"{ia._REMOTE_PREFIX}{job_id}.apk"
    assert path.startswith("/data/local/tmp/")
    assert "/" not in path[len("/data/local/tmp/") :]


@given(
    st.one_of(
        st.text(max_size=40),
        st.text(alphabet="0123456789abcdefABCDEF", min_size=30, max_size=34),
    )
)
def test_remote_path_refuses_anything_but_32_lowercase_hex(job_id: str) -> None:
    """Any job id that is not 32 lowercase hex digits is refused as invalid.

    Promised by ``_remote_path`` and ``_JOB_ID_PATTERN``.
    """
    valid = re.fullmatch(r"[0-9a-f]{32}", job_id, flags=re.ASCII) is not None
    if valid:
        ia._remote_path(job_id)
        return
    with pytest.raises(InstallAdbError) as caught:
        ia._remote_path(job_id)
    assert caught.value.code == InstallAdbErrorCode.INVALID_REQUEST


@given(
    JOB_IDS,
    st.one_of(
        st.integers(min_value=-2, max_value=2),
        st.integers(min_value=ia._MAX_APK_BYTES - 2, max_value=ia._MAX_APK_BYTES + 2),
    ),
    st.text(alphabet="0123456789abcdef", min_size=62, max_size=66),
    st.text(max_size=20),
)
def test_staged_apk_validation_accepts_only_a_consistent_artifact(
    job_id: str, size: int, sha: str, other_path: str
) -> None:
    """A staged artifact is valid only if path, size and digest all agree.

    Promised by ``_validate_staged_apk``: the path is derived from the job id,
    the size is 1..max and the digest is 64 lowercase hex digits.
    """
    path = ia._remote_path(job_id)
    good = 1 <= size <= ia._MAX_APK_BYTES and len(sha) == 64
    ok = ia.StagedApk(job_id, path, size, sha)
    if good:
        assert ia._validate_staged_apk(ok) == path
    else:
        with pytest.raises(InstallAdbError):
            ia._validate_staged_apk(ok)
    if other_path != path:
        with pytest.raises(InstallAdbError):
            ia._validate_staged_apk(ia.StagedApk(job_id, other_path, 1, "a" * 64))


@given(
    st.one_of(
        st.text(max_size=120),
        st.integers(min_value=78, max_value=84).map(lambda n: "a" * n),
        st.from_regex(
            r"\s{0,3}[0-9A-Za-z][0-9A-Za-z ._+-]{0,90}\s{0,3}", fullmatch=True
        ),
    )
)
def test_firmware_filter_is_stripped_idempotent_and_bounded(value: str) -> None:
    """A kept firmware number is the stripped input, short and printable ASCII.

    Promised by ``_firmware`` and ``_FIRMWARE_PATTERN`` ("only a short,
    printable token is kept").
    """
    kept = ia.firmware_number(value)
    stripped = value.strip()
    token = re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z ._+-]{0,79}", stripped, re.ASCII)
    assert (kept is not None) == (token is not None)
    if kept is None:
        return
    assert kept == stripped
    assert 1 <= len(kept) <= 80
    assert kept.isascii() and kept.isprintable()
    assert kept[0].isalnum()
    assert ia.firmware_number(kept) == kept


@given(
    NONCES,
    st.sampled_from(list(ia.MoveStep)),
    st.sampled_from(["a.b/.Main", "x.y/x.y.Act"]),
)
def test_move_command_is_framed_by_its_nonce(
    nonce: str, step: ia.MoveStep, target: str
) -> None:
    """Every move command opens and closes the framing the parser expects.

    Promised by ``_move_command`` and ``_parse_move`` (one BEGIN and END line
    carrying the same nonce).
    """
    command = ia._move_command(nonce, step, target)
    parts = command.split("; ")
    assert parts[0] == f"echo HAPANELD_MOVE_BEGIN:{nonce}"
    assert parts[-1] == f"echo HAPANELD_MOVE_END:{nonce}:0"
    assert command.count("HAPANELD_MOVE_BEGIN") == 1
    assert command.count("HAPANELD_MOVE_END") == 1
    assert (target in command) == (step is ia.MoveStep.HAND_BACK_HOME)


PACKAGE_NAMES = st.from_regex(
    r"[a-z][a-z0-9_]{0,8}(\.[a-z][a-z0-9_]{0,8}){1,3}", fullmatch=True
)
ACTIVITIES = st.from_regex(r"\.?[A-Za-z][A-Za-z0-9_]{0,10}", fullmatch=True)
HOMES = st.one_of(
    st.tuples(PACKAGE_NAMES, ACTIVITIES).map(lambda t: f"{t[0]}/{t[1]}"),
    st.just("android/com.android.internal.app.ResolverActivity"),
    st.just(""),
    PACKAGE_NAMES,
)
FIRMWARES = st.one_of(
    st.from_regex(r"[0-9A-Za-z][0-9A-Za-z ._+-]{0,40}", fullmatch=True),
    st.just(""),
    st.just("bad|value"),
)


def _body(nonce: str, installed: list[str], home: str, firmware: str | None) -> bytes:
    lines = [f"HAPANELD_MOVE_BEGIN:{nonce}"]
    lines += [f"installed:{p}" for p in installed]
    lines.append(f"home:{home}")
    if firmware is not None:
        lines.append(f"firmware:{firmware}")
    lines.append(f"HAPANELD_MOVE_END:{nonce}:0")
    return ("\n".join(lines) + "\n").encode()


@given(
    NONCES,
    st.lists(st.sampled_from(PACKAGES), unique=True),
    HOMES,
    st.one_of(st.none(), FIRMWARES),
)
def test_parse_move_reads_back_what_the_observation_script_prints(
    nonce: str, installed: list[str], home: str, firmware: str | None
) -> None:
    """The shell observation parser recovers installed flags, HOME and firmware.

    Promised by ``_parse_move`` and ``MoveObservation`` (HOME is the package,
    never the system chooser or an empty answer).
    """
    seen = ia._parse_move(_body(nonce, installed, home, firmware), nonce)
    assert seen.legacy_installed == (LEGACY_PACKAGE_ID in installed)
    assert seen.successor_installed == (PACKAGE_ID in installed)
    assert seen.shelly_installed == (SHELLY_LAUNCHER in installed)
    package, slash, _ = home.partition("/")
    expected = package if slash and package and package != "android" else None
    assert seen.home == expected
    assert seen.firmware == (
        ia.firmware_number(firmware) if firmware is not None else None
    )


@given(NONCES, NONCES, HOMES)
def test_parse_move_refuses_a_response_for_another_nonce(
    nonce: str, other: str, home: str
) -> None:
    """A response framed with a different nonce is malformed, not accepted.

    Promised by ``_parse_move`` through the single-section framing check.
    """
    if other == nonce:
        return
    with pytest.raises(_MalformedAdbResponse):
        ia._parse_move(_body(other, [], home, None), nonce)


@given(
    NONCES,
    st.lists(st.sampled_from(PACKAGES), unique=True),
    HOMES,
    st.sampled_from(["x", "stray:thing", "installed:com.other.app"]),
)
def test_parse_move_refuses_unknown_lines_and_packages(
    nonce: str, installed: list[str], home: str, junk: str
) -> None:
    """Any line the script never prints makes the whole observation malformed.

    Promised by ``_parse_move``: every line must be a home, installed or
    firmware line, and installed names must be a known package.
    """
    body = _body(nonce, installed, home, None).decode().splitlines()
    body.insert(1, junk)
    with pytest.raises(_MalformedAdbResponse):
        ia._parse_move(("\n".join(body) + "\n").encode(), nonce)


@given(
    st.lists(st.sampled_from(PACKAGES), unique=True),
    st.tuples(PACKAGE_NAMES, ACTIVITIES).map(lambda t: f"{t[0]}/{t[1]}"),
    st.one_of(FIRMWARES, st.just("unknown")),
    st.booleans(),
)
def test_typed_and_shell_move_observations_agree(
    installed: list[str], home: str, firmware: str, handed: bool
) -> None:
    """The typed-field reader and the shell reader give the same observation.

    Promised by ``_fields_to_move`` ("read by the shell observation's rules").
    """
    fields = {
        "legacy": "installed" if LEGACY_PACKAGE_ID in installed else "absent",
        "new": "installed" if PACKAGE_ID in installed else "absent",
        "shelly": "installed" if SHELLY_LAUNCHER in installed else "absent",
        "home": home,
        "firmware": firmware,
    }
    if handed:
        fields["handed"] = "1"
    typed_view = ia._fields_to_move(fields, handback=handed)
    fw_line = None if firmware == "unknown" else firmware
    shell_view = ia._parse_move(_body("ab" * 4, installed, home, fw_line), "ab" * 4)
    if firmware == "unknown":
        assert typed_view.firmware is None
        assert typed_view == ia.MoveObservation(
            legacy_installed=shell_view.legacy_installed,
            successor_installed=shell_view.successor_installed,
            home=shell_view.home,
            firmware=None,
            shelly_installed=shell_view.shelly_installed,
        )
    else:
        assert typed_view == shell_view


@given(
    st.dictionaries(
        st.sampled_from(["legacy", "new", "shelly", "home", "firmware", "handed"]),
        st.sampled_from(["installed", "absent", "x", "1", "unknown", "a.b/.C"]),
    ),
    st.booleans(),
)
def test_typed_move_refuses_incomplete_or_unhanded_fields(
    fields: dict[str, str], handback: bool
) -> None:
    """Typed fields lacking a state, HOME, firmware or hand-back proof are refused.

    Promised by ``_fields_to_move``.
    """
    complete = (
        all(
            fields.get(k) in ("installed", "absent")
            for k in ("legacy", "new", "shelly")
        )
        and "home" in fields
        and "firmware" in fields
        and (not handback or fields.get("handed") == "1")
    )
    if complete:
        ia._fields_to_move(fields, handback=handback)
    else:
        with pytest.raises(_MalformedAdbResponse):
            ia._fields_to_move(fields, handback=handback)


@given(
    st.integers(min_value=0, max_value=2**31),
    st.floats(min_value=0, max_value=1e5, allow_nan=False),
    st.integers(min_value=0, max_value=2**31),
)
def test_transfer_error_progress_figures_are_sane(
    sent: int, elapsed: float, total: int
) -> None:
    """Progress figures are non-negative, and only a long slow copy is 'slow'.

    Promised by ``InstallAdbTransferError`` ("measured, privacy-safe progress")
    and the no-progress and slow-transfer constants.
    """
    err = ia.InstallAdbTransferError(
        InstallAdbErrorCode.INVALID_REQUEST,
        reason="stalled",
        bytes_sent=sent,
        elapsed_seconds=elapsed,
        total_bytes=total,
    )
    assert err.bytes_per_second >= 0
    if elapsed < ia._STAGE_NO_PROGRESS_SECONDS:
        assert not err.slow
    if err.slow:
        assert err.bytes_per_second < ia._SLOW_TRANSFER_BYTES_PER_SECOND
    assert str(sent) in str(err)


@given(
    st.one_of(
        st.text(alphabet="ab.9 /$_X", max_size=14),
        st.tuples(PACKAGE_NAMES, ACTIVITIES).map(lambda t: f"{t[0]}/{t[1]}"),
        st.just("android/.Chooser"),
    )
)
def test_typed_move_home_is_a_real_component_package_or_none(home: str) -> None:
    """A typed HOME is the package of a well-formed component, never the chooser.

    Promised by ``_fields_to_move`` (component check; "the system chooser and
    an empty answer are not a HOME") and ``_SERVICE_COMPONENT``.
    """
    fields = {
        "legacy": "absent",
        "new": "absent",
        "shelly": "absent",
        "home": home,
        "firmware": "unknown",
    }
    seen = ia._fields_to_move(fields, handback=False)
    if ia._SERVICE_COMPONENT.fullmatch(home) is None:
        assert seen.home is None
    else:
        package = home.partition("/")[0]
        assert seen.home == (None if package == "android" else package)
