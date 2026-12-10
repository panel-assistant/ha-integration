"""Property tests for the pure framing and parsing rules in ``adb_protocol``.

Covers the identity bound (``_observed_target``), framed shell replies
(``_parse_identity``, ``_parse_sections``, ``_parse_artifact_observation``,
``_parse_installed_apk_path``), the transport timeout bound and
``same_physical_target``.
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import adb_protocol as ap

nonces = st.text(alphabet="0123456789abcdef", min_size=8, max_size=32)

serials = st.from_regex(r"[A-Za-z0-9._:-]{1,128}", fullmatch=True)
abis = st.from_regex(r"[A-Za-z0-9_.-]{1,64}", fullmatch=True)
models = st.text(
    alphabet=st.characters(min_codepoint=0x21, max_codepoint=0x7E),
    min_size=1,
    max_size=40,
)
sdks = st.integers(1, 100)


def frame(prefix, nonce, sections):
    """Build a well-formed framed reply from (name, lines, status) triples."""
    out = [f"HAPANELD_{prefix}_BEGIN:{nonce}"]
    for name, lines, status in sections:
        out.append(f"HAPANELD_{prefix}_{name}_BEGIN:{nonce}")
        out.extend(lines)
        out.append(f"HAPANELD_{prefix}_{name}_END:{nonce}:{status}")
    out.append(f"HAPANELD_{prefix}_END:{nonce}")
    return ("\n".join(out) + "\n").encode()


@given(nonces, models, serials, abis, sdks)
def test_identity_round_trip(nonce, model, serial, abi, sdk):
    """A well-formed framed identity reply parses back to the values framed.

    Promised by ``_parse_identity`` and ``_framed_value_commands``.
    """
    body = frame(
        "PRE",
        nonce,
        [
            ("MODEL", [model], 0),
            ("SERIAL", [serial], 0),
            ("ABI", [abi], 0),
            ("SDK", [str(sdk)], 0),
        ],
    )
    got = ap._parse_identity(body, nonce, "PRE")
    assert (got.model, got.serial, got.primary_abi, got.android_sdk) == (
        model,
        serial,
        abi,
        sdk,
    )


@given(
    nonces, models, serials, abis, sdks, st.sampled_from(range(4)), st.integers(1, 255)
)
def test_identity_nonzero_status_refused(nonce, model, serial, abi, sdk, which, status):
    """A failed property read (non-zero status) never yields an identity.

    Promised by ``_parse_identity``.
    """
    vals = [model, serial, abi, str(sdk)]
    names = ["MODEL", "SERIAL", "ABI", "SDK"]
    body = frame(
        "PRE",
        nonce,
        [
            (n, [v], status if i == which else 0)
            for i, (n, v) in enumerate(zip(names, vals, strict=True))
        ],
    )
    with pytest.raises(ap._MalformedAdbResponse):
        ap._parse_identity(body, nonce, "PRE")


@given(nonces, nonces, models, serials, abis, sdks)
def test_identity_bound_to_nonce(n1, n2, model, serial, abi, sdk):
    """A reply whose outer frame carries a different nonce is refused.

    Promised by ``_parse_sections``: the frame is bound to the per-call nonce.
    """
    if n1 == n2:
        return
    body = frame(
        "PRE",
        n2,
        [
            ("MODEL", [model], 0),
            ("SERIAL", [serial], 0),
            ("ABI", [abi], 0),
            ("SDK", [str(sdk)], 0),
        ],
    ).decode()
    lines = body.splitlines()
    lines[0] = f"HAPANELD_PRE_BEGIN:{n1}"
    lines[-1] = f"HAPANELD_PRE_END:{n1}"
    with pytest.raises(ap._MalformedAdbResponse):
        ap._parse_identity(("\n".join(lines) + "\n").encode(), n2, "PRE")


@given(st.binary(max_size=200), nonces)
def test_parsers_only_raise_malformed(body, nonce):
    """Arbitrary bytes yield a result or the module's malformed-response error.

    Promised by the shell parsers' single refusal type.
    """
    for call in (
        lambda: ap._parse_identity(body, nonce, "PRE"),
        lambda: ap._parse_path_state(body, nonce),
        lambda: ap._parse_installed_apk_path(body, nonce),
        lambda: ap._parse_artifact_observation(body, nonce, "/x", prepare=False),
    ):
        with contextlib.suppress(ap._MalformedAdbResponse):
            call()


@given(
    st.text(max_size=140),
    st.one_of(serials, st.text(max_size=20)),
    st.one_of(abis, st.text(max_size=20)),
    st.one_of(st.integers(-5, 400).map(str), st.text(max_size=8)),
)
def test_observed_target_acceptance_matches_bounds(model, serial, abi, sdk):
    """An identity is accepted only within the documented bounds.

    Promised by ``_observed_target``: bounded model, serial, ABI and SDK 1..100.
    """
    try:
        got = ap._observed_target(model, serial, abi, sdk)
    except ap._MalformedAdbResponse:
        return
    assert got.model == model == model.strip()
    assert 1 <= len(model) <= 128 and model.isprintable()
    assert ap._SERIAL_PATTERN.fullmatch(serial)
    assert ap._ABI_PATTERN.fullmatch(abi)
    assert 1 <= got.android_sdk <= 100
    assert sdk.isascii() and sdk.isdigit() and int(sdk) == got.android_sdk


@given(models, serials, abis, sdks, st.sampled_from([" ", "\t"]))
def test_observed_target_refuses_padded_model(model, serial, abi, sdk, pad):
    """A model with leading or trailing whitespace is refused.

    Promised by ``_observed_target`` (model must equal its stripped form).
    """
    for padded in (pad + model, model + pad):
        with pytest.raises(ap._MalformedAdbResponse):
            ap._observed_target(padded, serial, abi, str(sdk))


@given(models, serials, abis, st.integers(-5, 400))
def test_observed_target_sdk_range(model, serial, abi, sdk):
    """SDK values outside 1..100 are refused, inside are accepted.

    Promised by ``_observed_target``.
    """
    text = str(sdk)
    if 1 <= sdk <= 100:
        assert ap._observed_target(model, serial, abi, text).android_sdk == sdk
    else:
        with pytest.raises(ap._MalformedAdbResponse):
            ap._observed_target(model, serial, abi, text)


@given(
    st.one_of(
        st.floats(allow_nan=True, allow_infinity=True),
        st.none(),
        st.booleans(),
        st.integers(-10, 400),
    )
)
def test_transport_timeout_bound(value):
    """Only finite numbers in (0, max] pass, returned as float; others refused.

    Promised by ``_bounded_transport_timeout``.
    """
    ok = (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value
        and 0 < value <= ap._MAX_TRANSPORT_TIMEOUT_SECONDS
    )
    if ok:
        got = ap._bounded_transport_timeout(value)
        assert isinstance(got, float) and got == value
    else:
        with pytest.raises(ap._UnsafeAdbPacket):
            ap._bounded_transport_timeout(value)


@given(
    nonces,
    st.integers(0, 0xFFFFFFFF),
    st.integers(0, ap._MAX_APK_BYTES),
    st.binary(min_size=32, max_size=32),
    st.from_regex(r"/data/local/tmp/[A-Za-z0-9_.-]{1,30}", fullmatch=True),
    st.text(alphabet=" \t", max_size=3),
)
def test_artifact_observation_round_trip(nonce, mode, size, digest, path, pad):
    """A well-formed artifact reply parses back to its mode, size and sha256.

    Promised by ``_parse_artifact_observation``.
    """
    sha = digest.hex()
    body = frame(
        "ARTIFACT",
        nonce,
        [
            ("MODE", [format(mode, "x")], 0),
            ("SIZE", [pad + str(size) + pad], 0),
            ("SHA", [f"{sha}  {path}"], 0),
        ],
    )
    got = ap._parse_artifact_observation(body, nonce, path, prepare=False)
    assert got == (mode, size, sha)


@given(
    nonces,
    st.integers(ap._MAX_APK_BYTES + 1, 9_999_999_999),
    st.text(alphabet="0123456789abcdef", min_size=64, max_size=64),
)
def test_artifact_oversize_refused(nonce, size, sha):
    """An artifact larger than the APK limit is refused.

    Promised by ``_parse_artifact_observation``.
    """
    body = frame(
        "ARTIFACT",
        nonce,
        [("MODE", ["1a4"], 0), ("SIZE", [str(size)], 0), ("SHA", [f"{sha}  /p"], 0)],
    )
    with pytest.raises(ap._MalformedAdbResponse):
        ap._parse_artifact_observation(body, nonce, "/p", prepare=False)


path_part = st.sampled_from([".", "..", "", "a", "b-c", "~~x==", "x y", "x;y"])


@given(nonces, st.lists(path_part, min_size=1, max_size=5))
def test_installed_apk_path_is_safe(nonce, parts):
    """An accepted installed path is a plain /data/app base.apk path.

    Promised by ``_parse_installed_apk_path`` (kept out of shell syntax).
    """
    path = "/data/app/" + "/".join(parts) + "/base.apk"
    body = (
        f"HAPANELD_PACKAGE_BEGIN:{nonce}\npackage:{path}\n"
        f"HAPANELD_PACKAGE_END:{nonce}:0\n"
    ).encode()
    try:
        got = ap._parse_installed_apk_path(body, nonce)
    except ap._MalformedAdbResponse:
        return
    assert got == path
    assert ap._INSTALLED_APK_PATH_PATTERN.fullmatch(got)
    assert "//" not in got
    assert not {".", ".."} & set(got.split("/"))


ident = st.tuples(serials, models, abis, sdks)


@given(ident, ident)
def test_same_physical_target_is_field_equality(a, b):
    """Two observations match exactly when serial, model, ABI and SDK all match.

    Promised by ``same_physical_target``.
    """

    def mk(t):
        return SimpleNamespace(
            serial=t[0], model=t[1], primary_abi=t[2], android_sdk=t[3], extra=object()
        )

    assert ap.same_physical_target(mk(a), mk(b)) == (a == b)
    assert ap.same_physical_target(mk(a), mk(b)) == ap.same_physical_target(
        mk(b), mk(a)
    )
