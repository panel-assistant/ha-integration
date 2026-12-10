"""Property tests for the pure plan binding in ``panel_assistant.install_plan``.

Covers ``build_install_plan``: how a pinned target, a probe, a release and an
ADB credential id become one frozen plan with a deterministic digest, and the
stable error codes it refuses with.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import PanelAddress
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.install_plan import (
    InstallPlanError,
    InstallPlanErrorCode,
    build_install_plan,
)
from custom_components.panel_assistant.install_receipt import install_plan_sha256
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.release import InstallDescriptor, ReleaseArtifact

APK_SHA256 = "a" * 64
SIGNER_SHA256 = "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
ABIS = ("arm64-v8a", "armeabi-v7a")
CODE = InstallPlanErrorCode


def _descriptor(**changes: object) -> InstallDescriptor:
    value = InstallDescriptor(
        schema="io.github.maxlyth.hapaneld.install.v1",
        release_tag="v0.1.0",
        version_name="0.1.0",
        version_code=100,
        apk_name="panel-assistant-v0.1.0-manual-setup-required.apk",
        apk_size=12_345,
        apk_sha256=APK_SHA256,
        package_id="io.panelassistant.android",
        signer_certificate_sha256=SIGNER_SHA256,
        min_sdk=26,
        supported_abis=ABIS,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:1:14",
        launch_component=(
            "io.panelassistant.android/io.github.maxlyth.hapaneld.MainActivity"
        ),
    )
    return replace(value, **changes)


def _release(**changes: object) -> ReleaseArtifact:
    value = ReleaseArtifact(
        tag="v0.1.0",
        version="0.1.0",
        apk_name="panel-assistant-v0.1.0-manual-setup-required.apk",
        apk_url="https://example.invalid/a.apk",
        sha256=APK_SHA256,
        descriptor=_descriptor(),
        protocol_min=5,
        protocol_max=5,
    )
    return replace(value, **changes)


lan_hosts = st.one_of(
    st.builds(
        lambda a, b: f"192.168.{a}.{b}",
        st.integers(0, 255),
        st.integers(1, 254),
    ),
    st.builds(
        lambda a, b: f"10.20.{a}.{b}",
        st.integers(0, 255),
        st.integers(1, 254),
    ),
)
public_hosts = st.builds(
    lambda a, b, c, d: f"{a}.{b}.{c}.{d}",
    st.sampled_from([1, 8, 11, 45, 100, 126, 130, 200]),
    st.integers(0, 255),
    st.integers(0, 255),
    st.integers(1, 254),
)
ports = st.integers(1, 65535)
dns_label = st.from_regex(r"[a-z][a-z0-9]{0,10}", fullmatch=True)
dns_names = st.builds(
    lambda labels: ".".join(labels), st.lists(dns_label, min_size=1, max_size=3)
).filter(lambda n: not n.replace(".", "").isdigit())
safe_text = st.text(
    alphabet=st.characters(
        categories=("Lu", "Ll", "Nd"), include_characters=" -_.", max_codepoint=0x24F
    ),
    min_size=1,
    max_size=40,
).filter(lambda s: s == s.strip())
serials = st.from_regex(r"[A-Za-z0-9._:-]{1,40}", fullmatch=True)
credentials = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)


@st.composite
def good_inputs(draw: st.DrawFn) -> tuple[PinnedPanelTarget, InstallTargetProbe, str]:
    host = draw(lan_hosts)
    port = draw(ports)
    original_host = draw(st.one_of(st.just(host), dns_names))
    target = PinnedPanelTarget(
        original=PanelAddress(host=original_host, port=port),
        pinned=PanelAddress(host=host, port=port),
    )
    probe = InstallTargetProbe(
        state=InstallTargetState.INSTALL_CANDIDATE,
        model=draw(safe_text),
        serial=draw(serials),
        primary_abi=draw(st.sampled_from(ABIS)),
        android_sdk=draw(st.integers(26, 100)),
    )
    return target, probe, draw(credentials)


def _refusal(*args: object, **kwargs: object) -> InstallPlanError:
    with pytest.raises(InstallPlanError) as caught:
        build_install_plan(*args, **kwargs)  # type: ignore[arg-type]
    return caught.value


@given(good_inputs())
def test_plan_maps_inputs_and_digest_is_the_receipt_digest(inputs) -> None:
    """The plan carries each probe and address field and the receipt digest.

    Promised by ``build_install_plan`` ("bind one exact target, release, and
    ADB key generation") and ``InstallPlan`` ("deterministic authorization
    digest"); building twice, or with another download URL, gives the same plan.
    """
    target, probe, credential = inputs
    plan = build_install_plan(target, probe, _release(), credential)
    assert plan.target.address == target.original.stored_value
    assert plan.target.pinned_address == target.pinned.stored_value
    assert plan.target.adb_serial == probe.serial
    assert plan.target.model == probe.model
    assert plan.target.primary_abi == probe.primary_abi
    assert plan.target.android_sdk == probe.android_sdk
    assert plan.adb_credential_id == credential
    assert plan.plan_sha256 == install_plan_sha256(
        plan.target, plan.artifact, credential
    )
    again = build_install_plan(
        target, probe, _release(apk_url="https://example.invalid/b.apk"), credential
    )
    assert again == plan


@given(good_inputs(), credentials)
def test_digest_binds_credential(inputs, other_credential) -> None:
    """Changing the ADB key generation changes the digest.

    The digest authorizes one exact target and key generation
    (``InstallPlan`` and ``build_install_plan`` docstrings).
    """
    target, probe, credential = inputs
    plan = build_install_plan(target, probe, _release(), credential)
    if other_credential != credential:
        other = build_install_plan(target, probe, _release(), other_credential)
        assert other.plan_sha256 != plan.plan_sha256


@given(
    good_inputs(),
    st.one_of(
        st.text(max_size=80).filter(
            lambda s: (
                not (
                    len(s) == 64
                    and all(c in "0123456789abcdef" for c in s)
                    and s.isascii()
                )
            )
        ),
        st.text(alphabet="0123456789ABCDEF", min_size=64, max_size=64).filter(
            lambda s: s != s.lower()
        ),
        st.just(None),
        st.integers(),
        st.binary(min_size=64, max_size=64),
    ),
)
def test_non_canonical_credential_is_refused(inputs, bad_credential) -> None:
    """Only a lowercase 64-hex credential id is accepted.

    Promised by ``build_install_plan``: any other value raises
    ``INVALID_CREDENTIAL``.
    """
    target, probe, _ = inputs
    error = _refusal(target, probe, _release(), bad_credential)
    assert error.code is CODE.INVALID_CREDENTIAL


@given(
    good_inputs(),
    st.sampled_from(["model", "serial", "primary_abi", "android_sdk"]),
    st.data(),
)
def test_unusable_probe_facts_are_incomplete_probe(inputs, field, data) -> None:
    """A missing, blank, padded or out-of-range probe fact is refused.

    Promised by ``_build_target``: model, serial, ABI and SDK must be bounded
    clean values, else ``INCOMPLETE_PROBE``.
    """
    target, probe, credential = inputs
    if field == "android_sdk":
        bad = data.draw(
            st.one_of(
                st.none(),
                st.booleans(),
                st.integers(max_value=0),
                st.integers(min_value=101),
                st.integers(101, 300),
                st.text(max_size=3),
            )
        )
    else:
        base = getattr(probe, field)
        bad = data.draw(
            st.one_of(
                st.none(),
                st.just(""),
                st.just(" " + base),
                st.just(base + "\n"),
                st.just(base + "\x00"),
                st.just(base + "x" * 300),
                st.integers(),
            )
        )
    error = _refusal(target, replace(probe, **{field: bad}), _release(), credential)
    assert error.code is CODE.INCOMPLETE_PROBE


@given(
    good_inputs(),
    st.integers(1, 100),
    st.integers(1, 100),
    st.from_regex(r"[a-z0-9]{1,10}", fullmatch=True).filter(lambda a: a not in ABIS),
)
def test_incompatible_sdk_or_abi_is_refused_exactly(
    inputs, sdk, min_sdk, other_abi
) -> None:
    """A panel below the release minimum SDK or with an unlisted ABI is refused.

    Promised by ``build_install_plan``: ``INCOMPATIBLE_RELEASE`` exactly when
    the SDK is below ``min_sdk`` or the ABI is not in the supported list.
    """
    target, probe, credential = inputs
    release = _release(descriptor=_descriptor(min_sdk=min_sdk))
    sdk_probe = replace(probe, android_sdk=sdk)
    if sdk < min_sdk:
        assert (
            _refusal(target, sdk_probe, release, credential).code
            is CODE.INCOMPATIBLE_RELEASE
        )
    else:
        assert build_install_plan(target, sdk_probe, release, credential)
    abi_probe = replace(probe, android_sdk=100, primary_abi=other_abi)
    release = _release(descriptor=_descriptor(min_sdk=min_sdk))
    assert (
        _refusal(target, abi_probe, release, credential).code
        is CODE.INCOMPATIBLE_RELEASE
    )


@given(good_inputs(), public_hosts, st.data())
def test_target_must_be_one_lan_address_on_one_port(inputs, public, data) -> None:
    """A non-LAN pin, a different original IP or a port mismatch is refused.

    Promised by ``_build_target``: the pinned address must be an allowed LAN
    literal on the original's port, and an original IP literal must equal it.
    """
    target, probe, credential = inputs
    bad_pin = PinnedPanelTarget(
        original=target.original,
        pinned=PanelAddress(host=public, port=target.original.port),
    )
    assert _refusal(bad_pin, probe, _release(), credential).code is CODE.INVALID_TARGET

    other_ip = data.draw(lan_hosts.filter(lambda h: h != target.pinned.host))
    moved = PinnedPanelTarget(
        original=PanelAddress(host=other_ip, port=target.pinned.port),
        pinned=target.pinned,
    )
    assert _refusal(moved, probe, _release(), credential).code is CODE.INVALID_TARGET

    other_port = data.draw(ports.filter(lambda p: p != target.pinned.port))
    split = PinnedPanelTarget(
        original=PanelAddress(host=target.original.host, port=other_port),
        pinned=target.pinned,
    )
    assert _refusal(split, probe, _release(), credential).code is CODE.INVALID_TARGET


@given(good_inputs(), st.integers(0, 200_000))
def test_installed_target_needs_matching_artifact_size(inputs, size) -> None:
    """An installed panel is planned only when its APK size equals the release's.

    Promised by the comment in ``build_install_plan``: an installed package
    enters a plan only after its size is proved against the signed descriptor.
    """
    target, probe, credential = inputs
    release = _release()
    installed = replace(
        probe, state=InstallTargetState.INSTALLED, installed_artifact_size=size
    )
    if size == release.descriptor.apk_size:
        plan = build_install_plan(target, installed, release, credential)
        assert plan.artifact.apk_size == size
    else:
        error = _refusal(target, installed, release, credential)
        assert error.code is CODE.PROBE_NOT_INSTALL_CANDIDATE


@given(
    good_inputs(),
    st.sampled_from(
        [
            s
            for s in InstallTargetState
            if s
            not in (InstallTargetState.INSTALL_CANDIDATE, InstallTargetState.INSTALLED)
        ]
    ),
)
def test_other_probe_states_are_not_install_candidates(inputs, state) -> None:
    """Only candidate and installed probe states can be planned.

    Promised by ``_build_target``: every other state raises
    ``PROBE_NOT_INSTALL_CANDIDATE``.
    """
    target, probe, credential = inputs
    probe = replace(probe, state=state, installed_artifact_size=12_345)
    error = _refusal(target, probe, _release(), credential)
    assert error.code is CODE.PROBE_NOT_INSTALL_CANDIDATE


@given(
    good_inputs(),
    st.one_of(
        st.text(min_size=1, max_size=20),
        st.from_regex(r"v[0-9]\.[0-9]\.[0-9]", fullmatch=True),
    ),
)
def test_explicit_tag_must_equal_release_tag_and_errors_leak_nothing(
    inputs, tag
) -> None:
    """An explicit selection must name the release exactly; errors carry a code.

    Promised by ``_selection_matches`` ("bind an explicit selection exactly")
    and ``InstallPlanError`` ("only a stable code, never input").
    """
    target, probe, credential = inputs
    if tag == "v0.1.0":
        return
    probe = replace(probe, serial="SECRET-" + probe.serial)
    error = _refusal(target, probe, _release(), credential, expected_rc_tag=tag)
    assert error.code is CODE.INVALID_RELEASE
    assert str(error) == error.code.value
    assert "SECRET" not in repr(error.args)


@given(good_inputs())
def test_target_error_wins_over_release_error(inputs) -> None:
    """An input bad in both target and release reports the target error.

    Promised by the comment in ``build_install_plan`` ("Target first").
    """
    target, probe, credential = inputs
    bad_target = PinnedPanelTarget(
        original=target.original,
        pinned=PanelAddress(host="8.8.8.8", port=target.original.port),
    )
    error = _refusal(bad_target, probe, _release(descriptor=None), credential)
    assert error.code is CODE.INVALID_TARGET


@given(good_inputs(), st.integers(101, 300))
def test_sdk_above_the_bound_is_incomplete_probe(inputs, sdk) -> None:
    """An Android SDK level above 100 is not a believable probe fact.

    Promised by ``_build_target`` (``_MAX_SDK`` bounds the probe's SDK).
    """
    target, probe, credential = inputs
    error = _refusal(target, replace(probe, android_sdk=sdk), _release(), credential)
    assert error.code is CODE.INCOMPLETE_PROBE
