"""Property tests for the pure parsers and rules in ``panel_assistant.client``.

Covers address normalisation, version ordering, the install-status, update-start
and staged-APK parsers, refusal codes and the legacy install refusal labels.
"""

from __future__ import annotations

import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import (
    DEFAULT_PORT,
    is_newer_stable_version,
    is_version_at_least,
    normalize_address,
    parse_panel_install_status,
    parse_staged_apk,
    parse_update_start_response,
    refusal_code,
)
from custom_components.panel_assistant.client_errors import (
    InvalidAddressError,
    InvalidResponseError,
    UpdateBusyError,
)

hosts = st.one_of(
    st.from_regex(r"[a-z][a-z0-9-]{0,20}(\.[a-z][a-z0-9-]{0,10}){0,2}", fullmatch=True),
    st.ip_addresses(v=4).map(str),
    st.ip_addresses(v=6).map(lambda a: f"[{a}]"),
)
ports = st.one_of(st.none(), st.integers(1, 65535))
numbers = st.integers(0, 999)
stable = st.builds(lambda a, b, c: f"{a}.{b}.{c}", numbers, numbers, numbers)
prerelease = st.from_regex(r"(rc|beta|alpha)[0-9]{1,3}", fullmatch=True)
versions = st.one_of(stable, st.builds(lambda s, p: f"{s}-{p}", stable, prerelease))
printable = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126))


def _dump(document: object) -> bytes:
    return json.dumps(document).encode()


@given(hosts, ports)
def test_normalized_address_round_trips_through_stored_value(host, port):
    """A normalised address survives its stored form (PanelAddress.stored_value)."""
    text = host if port is None else f"{host}:{port}"
    address = normalize_address(text)
    assert 1 <= address.port <= 65535
    assert normalize_address(address.stored_value) == address
    assert address.port == (DEFAULT_PORT if port is None else port)


@given(st.text(max_size=30))
def test_normalize_address_returns_valid_address_or_refuses(value):
    """normalize_address either refuses or yields a canonical, stable address."""
    try:
        address = normalize_address(value)
    except InvalidAddressError:
        return
    assert 1 <= address.port <= 65535
    assert address.host == address.host.lower()
    assert normalize_address(address.stored_value) == address


@given(versions, versions, versions)
def test_version_order_is_a_total_order(a, b, c):
    """is_version_at_least orders SemVer strings totally (is_version_at_least)."""
    assert is_version_at_least(a, a) is True
    if a != b and is_version_at_least(a, b) and is_version_at_least(b, a):
        # equal keys only, e.g. nothing else compares both ways
        pytest.fail("two different keys compare both ways")
    if is_version_at_least(a, b) and is_version_at_least(b, c):
        assert is_version_at_least(a, c) is True
    assert is_version_at_least(a, b) or is_version_at_least(b, a)


@given(stable, prerelease)
def test_release_is_later_than_its_own_release_candidates(core, pre):
    """A release is later than its own release candidates (is_version_at_least)."""
    assert is_version_at_least(core, f"{core}-{pre}") is True
    assert is_version_at_least(f"{core}-{pre}", core) is False


@given(st.integers(1, 200), st.integers(1, 200))
def test_release_candidates_order_numerically(m, n):
    """rc10 sorts after rc9: numeric suffixes compare as numbers (_prerelease_key)."""
    assert is_version_at_least(f"1.0.0-rc{m}", f"1.0.0-rc{n}") is (m >= n)


@given(
    st.sampled_from(["", "dev", "build-123", "1.2", "v1.2.3", "1.2.3.4", "01.2.3"]),
    versions,
)
def test_unparseable_versions_are_unknown(junk, good):
    """A free-form name has no place in the order, so the answer is None."""
    assert is_version_at_least(junk, good) is None
    assert is_version_at_least(good, junk) is None
    assert not is_newer_stable_version(junk, good)


@given(versions, versions)
def test_only_stable_strictly_newer_candidates_are_newer(candidate, installed):
    """A candidate is newer only if stable and strictly later than the install."""
    result = is_newer_stable_version(candidate, installed)
    if result:
        assert "-" not in candidate
        assert is_version_at_least(candidate, installed) is True
        assert candidate != installed
        assert not is_newer_stable_version(installed, candidate)
    if "-" not in candidate and candidate != installed:
        assert result is bool(is_version_at_least(candidate, installed))


@given(
    st.fixed_dictionaries(
        {
            "token": st.from_regex(r"[A-Za-z0-9._~-]{1,256}", fullmatch=True),
            "package": st.text(
                st.characters(min_codepoint=33, max_codepoint=126),
                min_size=1,
                max_size=256,
            ),
            "version": st.text(
                st.characters(min_codepoint=33, max_codepoint=126),
                min_size=1,
                max_size=256,
            ),
            "signer": st.text(
                st.characters(min_codepoint=33, max_codepoint=126),
                min_size=1,
                max_size=256,
            ),
        }
    )
)
def test_staged_apk_round_trips_valid_preview(fields):
    """A well-formed preview body yields exactly its four fields (parse_staged_apk)."""
    staged = parse_staged_apk(_dump({"ok": True, **fields}))
    assert (staged.token, staged.package, staged.version, staged.signer) == (
        fields["token"],
        fields["package"],
        fields["version"],
        fields["signer"],
    )


@given(
    st.sampled_from(["token", "package", "version", "signer"]),
    st.one_of(
        st.just(""),
        st.text(min_size=257, max_size=300, alphabet="a"),
        st.text(min_size=1, max_size=20).filter(
            lambda s: any(not " " < c <= "~" for c in s)
        ),
        st.integers(),
        st.none(),
    ),
)
def test_staged_apk_refuses_any_bad_field(key, bad):
    """Every preview field must be short printable text; else InvalidResponseError."""
    document = {"ok": True, "token": "t", "package": "p", "version": "v", "signer": "s"}
    document[key] = bad
    with pytest.raises(InvalidResponseError):
        parse_staged_apk(_dump(document))


@given(st.from_regex(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", fullmatch=True))
def test_update_start_returns_attempt_id(attempt):
    """A started update returns its operation id; a missing one is None."""
    assert (
        parse_update_start_response(_dump({"status": "started", "attempt_id": attempt}))
        == attempt
    )
    assert parse_update_start_response(_dump({"status": "started"})) is None


@given(
    st.one_of(
        st.sampled_from(["started", "busy"]),
        st.text(max_size=10),
        st.integers(),
        st.none(),
    )
)
def test_update_start_only_accepts_started_or_busy(status):
    """Only started succeeds, busy is distinct (parse_update_start_response)."""
    body = _dump({"status": status})
    if status == "started":
        parse_update_start_response(body)
    elif status == "busy":
        with pytest.raises(UpdateBusyError):
            parse_update_start_response(body)
    else:
        with pytest.raises(InvalidResponseError):
            parse_update_start_response(body)


@given(
    st.one_of(
        st.none(),
        st.text(max_size=300),
        st.integers(),
        st.dictionaries(st.sampled_from(["error", "status"]), st.text(max_size=300)),
    ),
    st.sampled_from(["error", "status"]),
)
def test_refusal_code_is_short_printable_or_none(body, key):
    """A refusal code is passed on only when non-empty, short and printable ASCII."""
    code = refusal_code(body, key)
    if code is None:
        return
    assert isinstance(body, dict)
    assert code == body[key]
    assert 0 < len(code) <= 120
    assert all(" " <= c <= "~" for c in code)


@given(st.sampled_from(["error", "status"]), printable.filter(bool))
def test_refusal_code_keeps_printable_codes(key, code):
    """A printable code within the bound is kept verbatim (refusal_code)."""
    if len(code) <= 120:
        assert refusal_code({key: code}, key) == code


@given(
    st.booleans(),
    printable.filter(bool),
    st.one_of(st.text(max_size=600), printable.map(lambda t: t * 40)),
    st.one_of(st.none(), st.text(max_size=30)),
)
def test_install_status_message_is_printable_and_bounded(
    running, component, message, junk
):
    """Parsed messages are bounded printable ASCII, never raw panel text."""
    if len(component) > 63:
        return
    status = parse_panel_install_status(
        _dump(
            {
                "running": running,
                "component": component,
                "message": message,
                "attempt_id": junk,
            }
        )
    )
    assert len(status.message) <= 512
    assert status.attempt_id is None
    assert all(" " <= c <= "~" for c in status.message)
    assert status.component == component
    assert status.running is running


@given(st.one_of(st.integers(), st.none(), st.text(max_size=5)), printable)
def test_install_status_requires_bool_running(running, component):
    """running must be a JSON boolean (parse_panel_install_status)."""
    with pytest.raises(InvalidResponseError):
        parse_panel_install_status(_dump({"running": running, "component": component}))


@given(ports, hosts)
def test_stored_value_omits_only_the_default_port(port, host):
    """The canonical stored form drops the default port and keeps any other."""
    bare = normalize_address(host).host
    address = normalize_address(host if port is None else f"{host}:{port}")
    if address.port == DEFAULT_PORT:
        assert ":" not in address.stored_value.rpartition("]")[2]
    else:
        assert address.stored_value.endswith(f":{address.port}")
    assert bare == address.host


@given(
    st.sampled_from(["error", "status"]),
    st.integers(121, 400),
)
def test_refusal_code_drops_overlong_codes(key, length):
    """A long code is dropped so the owner gets the generic refusal."""
    assert refusal_code({key: "a" * length}, key) is None
