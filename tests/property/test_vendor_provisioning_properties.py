"""Property tests for the pure rules in ``panel_assistant.vendor_provisioning``.

Covers the probe interpretation (``needs_vendor_setup``), the parsers for the
panel's answer to the vendor setup, restore and display settlement programs,
the ``converged`` rules of the two setup results, and the nonce and package
checks of the display settlement command.
"""

from __future__ import annotations

import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.app_identity import LAUNCH_COMPONENTS, PACKAGE_ID
from custom_components.panel_assistant.vendor_provisioning import (
    META_PORTAL_DEVICES,
    ShellySetup,
    VendorResponseError,
    VendorSetup,
    needs_vendor_setup,
    parse_vendor_display_settlement,
    parse_vendor_restore,
    parse_vendor_setup,
    vendor_display_settlement_command,
)

_LAUNCH = LAUNCH_COMPONENTS[PACKAGE_ID][-1]
MODES = ("allow", "ignore", "deny", "default", "foreground")
OVERLAYS = (*MODES, "absent", "unknown")
VALUES = st.text(
    alphabet=st.characters(min_codepoint=0x20, max_codepoint=0x7E), max_size=40
)
READING = st.one_of(st.none(), st.sampled_from(("", "0", "1")), VALUES)
WORDS = st.one_of(
    st.sampled_from(("restored", "unrestored", "none", "settled", "skipped")),
    st.text(max_size=12),
)
SHORT = st.one_of(
    st.sampled_from((*OVERLAYS, "x", "vendor:other", "vendor:")), st.text(max_size=20)
)
VENDORS = ("vendor:shelly", "vendor:none")
DEVICES = st.one_of(
    st.sampled_from(META_PORTAL_DEVICES),
    st.text(alphabet=string.ascii_lowercase + string.digits + "_-", max_size=12),
)


def _line(name: str, value: str | None) -> str:
    return f"unreadable:{name}" if value is None else f"{name}={value}"


@given(DEVICES, st.sampled_from(VENDORS))
def test_probe_decision_matches_portal_or_shelly(device: str, vendor: str) -> None:
    """A probe answer needs setup exactly for a Portal device or Shelly's launcher.

    Promised by ``needs_vendor_setup`` (docstring) and ``META_PORTAL_DEVICES``.
    """
    expected = device in META_PORTAL_DEVICES or vendor == "vendor:shelly"
    assert needs_vendor_setup(f"device:{device}", vendor) is expected


@given(
    st.text(max_size=20).filter(lambda t: not t.startswith("device:")),
    st.sampled_from(VENDORS),
)
def test_probe_refuses_unrecognised_device_line(device: str, vendor: str) -> None:
    """A device line without the ``device:`` prefix yields None.

    Promised by ``needs_vendor_setup``: None when a line is not one the probe prints.
    """
    assert needs_vendor_setup(device, vendor) is None


@given(
    DEVICES,
    SHORT.filter(lambda t: t not in VENDORS),
)
def test_probe_refuses_unrecognised_vendor_line(device: str, vendor: str) -> None:
    """A vendor line other than the two the probe prints yields None.

    Promised by ``needs_vendor_setup``: None when a line is not one the probe prints.
    """
    assert needs_vendor_setup(f"device:{device}", vendor) is None


@given(
    READING,
    READING,
    st.sampled_from(OVERLAYS),
    READING,
    st.one_of(st.none(), st.tuples(VALUES, VALUES, VALUES)),
    st.one_of(st.none(), VALUES),
)
def test_portal_answer_round_trips(
    components: str | None,
    default: str | None,
    overlay: str,
    verifier: str | None,
    record: tuple[str, str, str] | None,
    verifier_record: str | None,
) -> None:
    """A well-formed Portal answer parses back to exactly the values printed.

    Promised by ``parse_vendor_setup`` and the ``VendorSetup`` field comments.
    """
    lines: list[str] = []
    if record is not None:
        lines += [
            f"record:screensaver_components={record[0]}",
            f"record:screensaver_default_component={record[1]}",
            f"record:controlcenter_overlay={record[2]}",
        ]
    if verifier_record is not None:
        lines.append(f"verifier_record:package_verifier_enable={verifier_record}")
    lines += [
        _line("screensaver_components", components),
        _line("screensaver_default_component", default),
        f"controlcenter_overlay={overlay}",
        _line("package_verifier_enable", verifier),
    ]
    assert parse_vendor_setup(lines) == VendorSetup(
        record, components, default, overlay, verifier_record, verifier
    )


@given(
    st.sampled_from(OVERLAYS),
    st.one_of(st.none(), st.sampled_from(MODES)),
)
def test_shelly_answer_round_trips(overlay: str, record: str | None) -> None:
    """A well-formed Shelly answer parses back to the recorded and current modes.

    Promised by ``parse_vendor_setup`` and the ``ShellySetup`` field comments.
    """
    lines = ["vendor:shelly"]
    if record is not None:
        lines.append(f"record:stargate_overlay={record}")
    lines.append(f"stargate_overlay={overlay}")
    assert parse_vendor_setup(lines) == ShellySetup(record, overlay)


@given(SHORT.filter(lambda t: t not in MODES))
def test_shelly_record_outside_overlay_modes_is_refused(bad: str) -> None:
    """A recorded Shelly mode that is not an overlay mode is refused.

    Promised by ``_parse_shelly_setup``: records are only ever overlay modes.
    """
    lines = ["vendor:shelly", f"record:stargate_overlay={bad}", "stargate_overlay=deny"]
    with pytest.raises(VendorResponseError):
        parse_vendor_setup(lines)


@given(SHORT.filter(lambda t: t not in OVERLAYS))
def test_overlay_outside_known_modes_is_refused(bad: str) -> None:
    """An overlay reading that is neither a mode, absent nor unknown is refused.

    Promised by the overlay field comments of ``VendorSetup`` and ``ShellySetup``.
    """
    portal = [
        "screensaver_components=",
        "screensaver_default_component=",
        f"controlcenter_overlay={bad}",
        "package_verifier_enable=0",
    ]
    with pytest.raises(VendorResponseError):
        parse_vendor_setup(portal)
    with pytest.raises(VendorResponseError):
        parse_vendor_setup(["vendor:shelly", f"stargate_overlay={bad}"])


def test_other_device_answer_means_no_vendor() -> None:
    """The line ``device:other`` means a panel with no vendor setup.

    Promised by ``parse_vendor_setup`` docstring.
    """
    assert parse_vendor_setup(["device:other"]) is None


_CONVERGED = {
    "record": ("a", "b", "c"),
    "components": "",
    "default": "",
    "overlay": "deny",
    "verifier_record": "1",
    "verifier": "0",
}
_FIELDS = st.sampled_from(sorted(_CONVERGED))
_ANY = {
    "record": st.one_of(st.none(), st.tuples(VALUES, VALUES, VALUES)),
    "components": READING,
    "default": READING,
    "overlay": st.sampled_from(OVERLAYS),
    "verifier_record": st.one_of(st.none(), VALUES),
    "verifier": READING,
}


@st.composite
def _near_converged(draw):
    """A converged state with zero, one or two fields replaced by any value."""
    state = dict(_CONVERGED)
    state["overlay"] = draw(st.sampled_from(("deny", "absent")))
    for field in draw(st.lists(_FIELDS, max_size=2)):
        state[field] = draw(_ANY[field])
    return state


@given(_near_converged())
def test_portal_converged_rule(state: dict) -> None:
    """Converged means dreams blank, bar denied or absent, verifier off, undo on record.

    Promised by ``VendorSetup.converged`` docstring.
    """
    record, components, default = state["record"], state["components"], state["default"]
    overlay, verifier = state["overlay"], state["verifier"]
    verifier_record = state["verifier_record"]
    setup = VendorSetup(record, components, default, overlay, verifier_record, verifier)
    expected = (
        record is not None
        and components == ""
        and default == ""
        and overlay in ("deny", "absent")
        and verifier_record is not None
        and verifier == "0"
    )
    assert setup.converged is expected


@given(st.sampled_from(OVERLAYS), st.one_of(st.none(), st.sampled_from(MODES)))
def test_shelly_converged_rule(overlay: str, record: str | None) -> None:
    """Converged means the overlay is denied or absent and the undo is on record.

    Promised by ``ShellySetup.converged`` docstring.
    """
    expected = record is not None and overlay in ("deny", "absent")
    assert ShellySetup(record, overlay).converged is expected


@given(st.sampled_from(("restored", "unrestored", "none")))
def test_restore_parser_accepts_each_known_word(word: str) -> None:
    """Each of restored, unrestored and none is accepted, unchanged.

    Promised by ``parse_vendor_restore`` docstring.
    """
    assert parse_vendor_restore([word]) == word


@given(st.lists(WORDS, max_size=3))
def test_restore_parser_accepts_exactly_one_known_word(lines: list[str]) -> None:
    """Only a single line of restored, unrestored or none is accepted, unchanged.

    Promised by ``parse_vendor_restore`` docstring.
    """
    if len(lines) == 1 and lines[0] in ("restored", "unrestored", "none"):
        assert parse_vendor_restore(lines) == lines[0]
    else:
        with pytest.raises(VendorResponseError):
            parse_vendor_restore(lines)


@given(st.lists(WORDS, max_size=3))
def test_settlement_parser_accepts_exactly_settled_or_skipped(
    lines: list[str],
) -> None:
    """Only a single line of settled or skipped is accepted, unchanged.

    Promised by ``parse_vendor_display_settlement`` docstring.
    """
    if len(lines) == 1 and lines[0] in ("settled", "skipped"):
        assert parse_vendor_display_settlement(lines) == lines[0]
    else:
        with pytest.raises(VendorResponseError):
            parse_vendor_display_settlement(lines)


@given(st.text(alphabet="0123456789abcdef", min_size=32, max_size=32))
def test_settlement_command_frames_with_nonce(nonce: str) -> None:
    """A valid nonce frames the program with matching begin and end markers.

    Promised by ``vendor_display_settlement_command`` (nonce check and framing).
    """
    lines = vendor_display_settlement_command(nonce, PACKAGE_ID, _LAUNCH).splitlines()
    assert lines[0] == f"echo HAPANELD_VENDOR_DISPLAY_SETTLEMENT_BEGIN:{nonce}"
    assert lines[-1] == f"echo HAPANELD_VENDOR_DISPLAY_SETTLEMENT_END:{nonce}:0"


@given(
    st.text(max_size=40).filter(
        lambda t: not (len(t) == 32 and set(t) <= set("0123456789abcdef"))
    )
)
def test_settlement_command_refuses_bad_nonce(nonce: str) -> None:
    """A nonce that is not 32 lowercase hex characters is refused.

    Promised by ``vendor_display_settlement_command``: the nonce check.
    """
    with pytest.raises(VendorResponseError):
        vendor_display_settlement_command(nonce, PACKAGE_ID, _LAUNCH)


@given(st.text(max_size=40).filter(lambda t: t != PACKAGE_ID))
def test_settlement_command_refuses_other_package(package: str) -> None:
    """Any package other than the app's own is refused.

    Promised by ``vendor_display_settlement_command``: the package check.
    """
    with pytest.raises(VendorResponseError):
        vendor_display_settlement_command("a" * 32, package, _LAUNCH)
