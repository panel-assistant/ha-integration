"""Property tests for the pure rules in ``panel_assistant.provisioning``.

Covers the nonce-bound status marker parser, the two shell-frame parsers (package
presence and retained package data) with the commands that produce those frames,
and ``InstallTargetProbe.adb_target``.
"""

from __future__ import annotations

import re

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import provisioning as pv
from custom_components.panel_assistant.adb_protocol import PROBED_PACKAGE_IDS
from custom_components.panel_assistant.client import PanelAddress

NONCES = st.text(alphabet="0123456789abcdef", min_size=8, max_size=32)
PATHS = st.from_regex(r"/[A-Za-z0-9_./=-]{1,40}", fullmatch=True)
COUNT = len(PROBED_PACKAGE_IDS)


@st.composite
def presence_frames(draw):
    """A well-formed presence frame and the presence map it must decode to."""
    nonce = draw(NONCES)
    lines = [f"HAPANELD_PKG_BEGIN:{nonce}"]
    expected = {}
    for index, package_id in enumerate(PROBED_PACKAGE_IDS):
        present = draw(st.booleans())
        if present:
            lines.append(f"package:{draw(PATHS)}")
            status = 0
        else:
            status = draw(st.sampled_from([0, 1]))
        lines.append(f"HAPANELD_PKG_TARGET{index}:{nonce}:{status}")
        expected[package_id] = (
            pv._PackagePresence.PRESENT if present else pv._PackagePresence.ABSENT
        )
    lines.append(f"package:{draw(PATHS)}")
    lines.append(f"HAPANELD_PKG_LIVE:{nonce}:0")
    lines.append(f"HAPANELD_PKG_END:{nonce}")
    return nonce, lines, expected


@st.composite
def data_frames(draw):
    """A well-formed retained-data frame and the map it must decode to."""
    nonce = draw(NONCES)
    lines = [f"HAPANELD_DATA_BEGIN:{nonce}"]
    expected = {}
    for index, package_id in enumerate(PROBED_PACKAGE_IDS):
        retained = draw(st.booleans())
        if retained:
            lines.append(f"package:{package_id}")
        lines.append(f"HAPANELD_DATA_TARGET{index}:{nonce}:0")
        expected[package_id] = (
            pv._RetainedPackageData.RETAINED
            if retained
            else pv._RetainedPackageData.ABSENT
        )
    lines.append(f"package:{draw(PATHS)}")
    lines.append(f"HAPANELD_DATA_LIVE:{nonce}:0")
    lines.append(f"HAPANELD_DATA_END:{nonce}")
    return nonce, lines, expected


@given(presence_frames(), st.sampled_from(["\n", "\r\n"]))
def test_presence_frame_decodes_to_the_presence_it_describes(frame, eol) -> None:
    """A complete nonce-bound frame yields one presence value per probed id.

    Promised by ``_parse_package_presence`` ("each probed package ... from a
    complete nonce-bound frame").
    """
    nonce, lines, expected = frame
    assert pv._parse_package_presence(eol.join(lines) + eol, nonce) == expected


@given(presence_frames(), NONCES)
def test_presence_frame_under_another_nonce_is_refused(frame, other) -> None:
    """A frame carrying a different nonce is never classified.

    Promised by ``_parse_package_presence`` ("nonce-bound"): markers from another
    run must not be accepted.
    """
    nonce, lines, _ = frame
    if other == nonce:
        return
    assert pv._parse_package_presence("\n".join(lines), other) is None


@given(presence_frames(), st.data())
def test_truncated_or_foreign_line_presence_frame_is_refused(frame, data) -> None:
    """Dropping any frame line, or adding stray text, leaves no classification.

    Promised by ``_parse_package_presence`` ("only from a complete ... frame");
    callers treat None as ambiguous, never as admission.
    """
    nonce, lines, _ = frame
    markers = [i for i, ln in enumerate(lines) if ln.startswith("HAPANELD_")]
    drop = data.draw(st.sampled_from(markers))
    assert (
        pv._parse_package_presence("\n".join(lines[:drop] + lines[drop + 1 :]), nonce)
        is None
    )
    stray = data.draw(st.text(alphabet="abcxyz ", min_size=1).filter(str.strip))
    extra = [*lines[:-1], stray, lines[-1]]
    assert pv._parse_package_presence("\n".join(extra), nonce) is None


@given(presence_frames(), st.data())
def test_presence_frame_with_failing_liveness_is_refused(frame, data) -> None:
    """A frame whose liveness check failed or showed no path is not trusted.

    Promised by ``_parse_package_presence``: the ``android`` liveness package
    must answer with status 0 and a path before absence means anything.
    """
    nonce, lines, _ = frame
    status = data.draw(st.integers(1, 255))
    bad = [
        f"HAPANELD_PKG_LIVE:{nonce}:{status}"
        if ln.startswith("HAPANELD_PKG_LIVE")
        else ln
        for ln in lines
    ]
    assert pv._parse_package_presence("\n".join(bad), nonce) is None
    live = max(i for i, ln in enumerate(lines) if ln.startswith("package:"))
    no_path = lines[:live] + lines[live + 1 :]
    assert pv._parse_package_presence("\n".join(no_path), nonce) is None


@given(data_frames(), st.sampled_from(["\n", "\r\n"]))
def test_retained_frame_decodes_to_the_data_it_describes(frame, eol) -> None:
    """A complete frame yields retained/absent per probed id.

    Promised by ``_parse_retained_package_data`` ("retained data per probed id
    from the uninstalled-package list").
    """
    nonce, lines, expected = frame
    assert pv._parse_retained_package_data(eol.join(lines) + eol, nonce) == expected


@given(data_frames(), NONCES, st.data())
def test_damaged_retained_frame_is_refused(frame, other, data) -> None:
    """Another nonce, a dropped marker or a failed child status refuses the frame.

    Promised by ``_parse_retained_package_data``: None means unreadable, which the
    probe turns into an ambiguous state rather than a clean candidate.
    """
    nonce, lines, _ = frame
    if other != nonce:
        assert pv._parse_retained_package_data("\n".join(lines), other) is None
    markers = [i for i, ln in enumerate(lines) if ln.startswith("HAPANELD_")]
    drop = data.draw(st.sampled_from(markers))
    cut = lines[:drop] + lines[drop + 1 :]
    assert pv._parse_retained_package_data("\n".join(cut), nonce) is None
    index = data.draw(st.integers(0, COUNT - 1))
    status = data.draw(st.integers(1, 255))
    bad = [
        f"HAPANELD_DATA_TARGET{index}:{nonce}:{status}"
        if ln.startswith(f"HAPANELD_DATA_TARGET{index}:")
        else ln
        for ln in lines
    ]
    assert pv._parse_retained_package_data("\n".join(bad), nonce) is None


@given(NONCES, st.integers(0, 999))
def test_status_marker_round_trips_and_binds_the_nonce(nonce, value) -> None:
    """A marker yields its 1 to 3 digit status only for the exact prefix and nonce.

    Promised by ``_parse_status_marker`` ("nonce-bound child exit-status marker").
    """
    line = f"HAPANELD_PKG_LIVE:{nonce}:{value}"
    assert pv._parse_status_marker(line, "HAPANELD_PKG_LIVE", nonce) == value
    assert pv._parse_status_marker(line, "HAPANELD_PKG_LIVE", nonce + "0") is None
    assert pv._parse_status_marker(line, "HAPANELD_PKG_OTHER", nonce) is None
    assert pv._parse_status_marker(f"{line}0000", "HAPANELD_PKG_LIVE", nonce) is None


@given(NONCES)
def test_probe_commands_are_read_only_and_carry_the_nonce(nonce) -> None:
    """Both observation commands only echo markers and query the package manager.

    Promised by the docstrings of ``_package_presence_command`` and
    ``_retained_package_data_command`` ("static read-only ... observation") and
    by the probe's read-only contract.
    """
    allowed = re.compile(
        r"echo HAPANELD_[A-Z0-9_]+(:\S+)?"
        r"|pm path [A-Za-z0-9_.]+"
        r"|pm list packages -u [A-Za-z0-9_.]+"
    )
    for command in (
        pv._package_presence_command(nonce),
        pv._retained_package_data_command(nonce),
    ):
        statements = [s.strip() for s in command.split(";")]
        assert all(allowed.fullmatch(s) for s in statements), command
        for package_id in PROBED_PACKAGE_IDS:
            assert package_id in command
        assert command.count(nonce) == COUNT + 3


@given(presence_frames())
def test_command_markers_are_the_ones_the_parser_accepts(frame) -> None:
    """The commands emit the marker names their parsers read, in order.

    The two functions claim one frame format: every echoed marker name in the
    command text must be accepted by the parser's frame, so a rename on one side
    shows up.
    """
    nonce, _, _ = frame
    for command, begin, parser in (
        (pv._package_presence_command(nonce), "PKG", pv._parse_package_presence),
        (
            pv._retained_package_data_command(nonce),
            "DATA",
            pv._parse_retained_package_data,
        ),
    ):
        echoes = re.findall(r"echo (HAPANELD_[A-Z0-9_]+:[0-9a-f]+(?::\$\?)?)", command)
        names = [e.split(":")[0] for e in echoes]
        expected = (
            [f"HAPANELD_{begin}_BEGIN"]
            + [f"HAPANELD_{begin}_TARGET{i}" for i in range(COUNT)]
            + [f"HAPANELD_{begin}_LIVE", f"HAPANELD_{begin}_END"]
        )
        assert names == expected
        # Simulate a healthy panel answering the command: statuses substituted.
        out = []
        for e in echoes:
            name = e.split(":")[0]
            if name.endswith("_BEGIN") or name.endswith("_END"):
                out.append(f"{name}:{nonce}")
            else:
                if name.endswith("_LIVE"):
                    out.append("package:/system/framework/framework-res.apk")
                out.append(f"{name}:{nonce}:0")
        assert parser("\n".join(out), nonce) is not None


@given(
    st.sampled_from(list(pv.InstallTargetState)),
    st.one_of(st.none(), st.text(min_size=1, max_size=10)),
    st.one_of(st.none(), st.text(min_size=1, max_size=10)),
    st.one_of(st.none(), st.sampled_from(["arm64-v8a", "armeabi-v7a"])),
    st.one_of(st.none(), st.integers(21, 40)),
)
def test_adb_target_needs_every_fact_and_echoes_them(
    state, model, serial, abi, sdk
) -> None:
    """The ADB target exists only when model, serial, ABI and SDK are all known.

    Promised by ``InstallTargetProbe.adb_target`` ("the ADB target ... this probe
    identified, or None"); the facts must be carried through unchanged.
    """
    address = PanelAddress(host="192.168.1.20", port=5555)
    probe = pv.InstallTargetProbe(
        state=state, model=model, serial=serial, primary_abi=abi, android_sdk=sdk
    )
    target = probe.adb_target(address)
    if None in (model, serial, abi, sdk):
        assert target is None
    else:
        assert target is not None
        assert (target.address, target.serial, target.model) == (address, serial, model)
        assert (target.primary_abi, target.android_sdk) == (abi, sdk)


@given(presence_frames(), st.data())
def test_presence_status_other_than_found_or_missing_is_refused(frame, data) -> None:
    """A package query that failed outright never reads as "absent".

    Promised by ``_parse_package_presence``: only exit status 0 (with a path) or
    1 (no path) classify a package; any other status leaves the frame unread.
    """
    nonce, lines, _ = frame
    index = data.draw(st.integers(0, COUNT - 1))
    status = data.draw(st.integers(2, 255))
    prefix = f"HAPANELD_PKG_TARGET{index}:"
    bad = [f"{prefix}{nonce}:{status}" if ln.startswith(prefix) else ln for ln in lines]
    assert pv._parse_package_presence("\n".join(bad), nonce) is None
