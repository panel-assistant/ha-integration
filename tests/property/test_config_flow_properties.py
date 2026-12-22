"""Property tests for the pure helpers of the add-panel flow (``config_flow``).

Covers the installer outcome to abort-reason mapping, the installer network error
mapping, the install candidate placeholders, the same-install-target comparison,
the app port outcome classifier and the version choice list. Every reason the
helpers return must also exist in ``strings.json`` so the owner sees real text.
"""

from __future__ import annotations

import asyncio
import errno
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import ClientPayloadError, ServerDisconnectedError
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import config_flow as cf
from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    InvalidResponseError,
)
from custom_components.panel_assistant.discovery import markdown_literal
from custom_components.panel_assistant.install_network import (
    InstallNetworkError,
    InstallNetworkErrorCode,
)
from custom_components.panel_assistant.install_receipt import (
    HEALTH_UNREACHABLE_SUBCODE,
    InstallPhase,
    InstallResultCode,
)
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)

_STRINGS = json.loads(
    (Path(cf.__file__).with_name("strings.json")).read_text(encoding="utf-8")
)["config"]
_ABORTS = set(_STRINGS["abort"])
_ERRORS = set(_STRINGS["error"])

phases = st.sampled_from(list(InstallPhase))
codes = st.one_of(st.none(), st.sampled_from(list(InstallResultCode)))
subcodes = st.one_of(
    st.none(), st.just(HEALTH_UNREACHABLE_SUBCODE), st.text(max_size=20)
)
receipts = st.builds(
    SimpleNamespace, phase=phases, result_code=codes, result_subcode=subcodes
)


@given(receipts)
def test_abort_reason_is_always_a_translated_abort(receipt):
    """The reason shown for any receipt exists in strings.json abort texts.

    Promised by ``_install_terminal_abort_reason`` ("translated") and its
    caller handing the reason straight to ``async_abort``.
    """
    assert cf._install_terminal_abort_reason(receipt) in _ABORTS


@given(receipts)
def test_abort_reason_matches_the_phase_family(receipt):
    """A cancelled job reads as cancelled, a failed one as failed, and so on.

    Promised by ``_install_terminal_abort_reason`` ("one actionable outcome").
    """
    reason = cf._install_terminal_abort_reason(receipt)
    if receipt.phase is InstallPhase.CANCELLED:
        assert reason.startswith("install_cancelled")
    elif receipt.phase is InstallPhase.RECOVERY_REQUIRED:
        assert reason in {
            "install_recovery_required",
            "install_health_unreachable",
            "install_ambiguous_mutation",
            "install_verification_required",
        }
    else:
        assert not reason.startswith("install_cancelled")
        assert reason != "install_recovery_required"


@given(codes, subcodes)
def test_health_unreachable_only_in_recovery_with_a_result_code(code, subcode):
    """The "health unreachable" reason needs recovery phase, a code and the subcode.

    Promised by ``_install_terminal_abort_reason`` branch order.
    """
    for phase in InstallPhase:
        receipt = SimpleNamespace(phase=phase, result_code=code, result_subcode=subcode)
        reason = cf._install_terminal_abort_reason(receipt)
        expected = (
            phase is InstallPhase.RECOVERY_REQUIRED
            and code is not None
            and subcode == HEALTH_UNREACHABLE_SUBCODE
        )
        assert (reason == "install_health_unreachable") is expected


@given(st.sampled_from(list(InstallNetworkErrorCode)))
def test_network_error_maps_to_a_translated_distinct_error(code):
    """Every network refusal code has its own error key present in strings.json.

    Promised by ``_install_network_error`` ("translated flow error").
    """
    key = cf._install_network_error(InstallNetworkError(code))
    assert key in _ERRORS
    others = {
        cf._install_network_error(InstallNetworkError(c))
        for c in InstallNetworkErrorCode
        if c is not code
    }
    assert key not in others


texts = st.one_of(st.none(), st.text(max_size=12))
sdks = st.one_of(st.none(), st.integers(1, 40))
probes = st.builds(
    InstallTargetProbe,
    state=st.sampled_from(list(InstallTargetState)),
    model=texts,
    serial=texts,
    primary_abi=texts,
    android_sdk=sdks,
)


@given(probes)
def test_placeholders_complete_or_none(probe):
    """Placeholders exist only for a probe with all four physical facts.

    Promised by ``_install_candidate_placeholders`` ("complete physical facts"),
    with text literal for Markdown and the SDK as a decimal string.
    """
    result = cf._install_candidate_placeholders(probe)
    complete = None not in (
        probe.model,
        probe.serial,
        probe.primary_abi,
        probe.android_sdk,
    )
    if not complete:
        assert result is None
        return
    assert result == {
        "model": markdown_literal(probe.model),
        "serial": markdown_literal(probe.serial),
        "abi": markdown_literal(probe.primary_abi),
        "sdk": str(probe.android_sdk),
    }


@st.composite
def probe_pairs(draw):
    """Two probes that usually share an identity, so every rule is reached."""
    expected = draw(
        st.builds(
            InstallTargetProbe,
            state=st.sampled_from(list(InstallTargetState)),
            model=st.text(max_size=12),
            serial=st.text(max_size=12),
            primary_abi=st.text(max_size=12),
            android_sdk=st.integers(1, 40),
        )
    )
    fields = {
        "model": expected.model,
        "serial": expected.serial,
        "primary_abi": expected.primary_abi,
        "android_sdk": expected.android_sdk,
    }
    drift = draw(
        st.sampled_from(
            [None, None, None, None, "model", "serial", "primary_abi", "android_sdk"]
        )
    )
    if drift is not None:
        fields[drift] = draw(
            st.sampled_from(["other", 99, None]).filter(
                lambda v: isinstance(v, int) == (drift == "android_sdk") or v is None
            )
        )
    states = (
        list(InstallTargetState)
        + [
            InstallTargetState.INSTALL_CANDIDATE,
            InstallTargetState.INSTALLED,
        ]
        * 3
    )
    observed = InstallTargetProbe(state=draw(st.sampled_from(states)), **fields)
    return expected, observed


@settings(max_examples=300)
@given(probe_pairs())
def test_same_install_target_rules(pair):
    """Identity must match and the state may not slide from installed to clean.

    Promised by ``_same_install_target`` ("physical identity and a safe
    clean-or-adopt state to remain exact").
    """
    expected, observed = pair
    identity = (
        observed.serial,
        observed.model,
        observed.primary_abi,
        observed.android_sdk,
    ) == (expected.serial, expected.model, expected.primary_abi, expected.android_sdk)
    allowed_state = observed.state in {
        InstallTargetState.INSTALL_CANDIDATE,
        InstallTargetState.INSTALLED,
    } and not (
        expected.state is InstallTargetState.INSTALLED
        and observed.state is InstallTargetState.INSTALL_CANDIDATE
    )
    complete = cf._install_candidate_placeholders(observed) is not None
    assert cf._same_install_target(expected, observed) is (
        identity and allowed_state and complete
    )


@given(probes)
def test_same_install_target_accepts_a_complete_unchanged_probe(probe):
    """A complete clean or installed probe matches itself.

    Promised by ``_same_install_target`` (identity "remain exact").
    """
    ok = probe.state in {
        InstallTargetState.INSTALL_CANDIDATE,
        InstallTargetState.INSTALLED,
    }
    complete = cf._install_candidate_placeholders(probe) is not None
    assert cf._same_install_target(probe, probe) is (ok and complete)


class _Errno(Exception):
    """A cause carrying only an errno, as a wrapped connector error does."""

    def __init__(self, number):
        super().__init__(number)
        self.errno = number


def _chain(cause):
    error = CannotConnectError("x")
    error.__cause__ = cause
    return error


@settings(max_examples=30)
@given(st.integers(0, 255))
def test_app_port_outcome_classifies_causes(number):
    """Each kind of cause maps to its documented outcome; refused wins by errno.

    Promised by ``_app_port_outcome`` ("name what the panel app's port did").
    """
    assert cf._app_port_outcome(InvalidResponseError("x")) == "invalid_response"
    assert cf._app_port_outcome(_chain(None)) == "not_panel_app"
    assert cf._app_port_outcome(_chain(TimeoutError())) == "timed_out"
    assert cf._app_port_outcome(_chain(ConnectionResetError())) == "closed"
    assert cf._app_port_outcome(_chain(ClientPayloadError())) == "malformed_response"
    assert cf._app_port_outcome(_chain(ConnectionRefusedError())) == "refused"
    assert cf._app_port_outcome(_chain(OSError(errno.ECONNREFUSED, "r"))) == "refused"
    other = number if number != errno.ECONNREFUSED else 1
    assert cf._app_port_outcome(_chain(_Errno(other))) == "connection_failed"
    assert cf._app_port_outcome(_chain(_Errno(errno.ECONNREFUSED))) == "refused"
    assert cf._app_port_outcome(_chain(ServerDisconnectedError())) == "closed"


@given(
    st.sampled_from(
        [
            "refused",
            "invalid_response",
            "not_panel_app",
            "malformed_response",
            "timed_out",
            "closed",
            "connection_failed",
        ]
    ),
    st.booleans(),
)
def test_no_port_answered_is_a_translated_error(outcome, host_answers):
    """The add-panel error for a silent port is always a real error key.

    Promised by ``_no_port_answered`` (its result becomes ``errors["base"]``).
    """

    async def answers(_address):
        return host_answers

    with patch.object(cf, "_async_host_answers", answers):
        key = asyncio.run(
            cf._no_port_answered(outcome, PanelAddress("192.168.1.5", 8080))
        )
    assert key in _ERRORS
    if outcome == "refused":
        assert key == "app_port_refused"
    if outcome in ("timed_out", "closed", "connection_failed"):
        assert key == ("app_port_no_answer" if host_answers else "panel_unreachable")


releases = st.lists(
    st.fixed_dictionaries(
        {"tag": st.text(min_size=1, max_size=8), "prerelease": st.booleans()},
        optional={"name": st.text(max_size=8)},
    ),
    max_size=6,
)


@given(releases, st.booleans())
def test_version_options_lead_with_stable(items, allowed):
    """Option i is for release i; only a permitted first release is "stable".

    Promised by ``_version_options`` ("newest stable release first").
    """
    flow = SimpleNamespace(_install_releases=items)
    with patch.object(cf, "prereleases_allowed", lambda: allowed):
        options = cf.HaPaneldConfigFlow._version_options(flow)
    assert len(options) == len(items)
    for index, (option, release) in enumerate(zip(options, items, strict=True)):
        stable = index == 0 and (not release["prerelease"] or allowed)
        assert option["value"] == (cf._STABLE_CHOICE if stable else release["tag"])
        assert option["label"] == release.get("name", release["tag"])


def test_version_options_empty_when_no_releases():
    """No catalogue gives no options.

    Promised by ``_version_options`` (``_install_releases or []``).
    """
    flow = SimpleNamespace(_install_releases=None)
    assert cf.HaPaneldConfigFlow._version_options(flow) == []
