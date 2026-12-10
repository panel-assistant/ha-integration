"""Property tests for the pure validators in entity_filter_observations.

Covers validate_applied (the native stream status shared by both entry points),
the location, nonce and source validators, and the result serialiser.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_observations as obs
from custom_components.panel_assistant.entity_filter_observations import (
    ObservationError,
    ObservationResult,
    validate_applied,
)

HEX16 = st.text(alphabet="0123456789abcdef", min_size=16, max_size=16)
HASH = st.one_of(st.just(""), HEX16)


@st.composite
def applied_status(draw):
    stream = draw(st.sampled_from(["filtered", "held", "unfiltered"]))
    if stream == "unfiltered":
        digest, count = "", 0
    else:
        digest = draw(HASH)
        count = draw(st.integers(0, 50_000))
    return {
        "hash": digest,
        "count": count,
        "authority": draw(st.sampled_from(["panel", "server", "manual"])),
        "stream": stream,
        "pending": draw(st.one_of(st.none(), HEX16)),
    }


JSON_LEAF = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=True),
    st.text(max_size=20),
)
JSON_VALUE = st.recursive(
    JSON_LEAF,
    lambda c: st.one_of(
        st.lists(c, max_size=4), st.dictionaries(st.text(max_size=8), c, max_size=6)
    ),
    max_leaves=10,
)


@given(applied_status())
def test_well_formed_status_is_returned_unchanged(status):
    """validate_applied returns the very dict it accepted (validate_applied)."""
    before = dict(status)
    assert validate_applied(status) is status
    assert status == before


@given(applied_status(), st.text(min_size=1, max_size=8))
def test_extra_or_missing_keys_are_refused(status, extra):
    """The status key set is exactly five keys (validate_applied keys check)."""
    if extra not in status:
        with pytest.raises(ObservationError) as err:
            validate_applied({**status, extra: 1})
        assert err.value.code == "invalid_format"
    for key in status:
        short = {k: v for k, v in status.items() if k != key}
        with pytest.raises(ObservationError):
            validate_applied(short)


@given(
    applied_status(),
    HASH,
    st.integers(0, 50_000),
)
def test_unfiltered_stream_must_be_empty(status, digest, count):
    """An unfiltered stream carries no hash and no count (validate_applied)."""
    candidate = {**status, "stream": "unfiltered", "hash": digest, "count": count}
    if digest == "" and count == 0:
        assert validate_applied(candidate) is candidate
    else:
        with pytest.raises(ObservationError):
            validate_applied(candidate)


@given(
    applied_status(),
    st.one_of(
        st.integers(50_001, 2**60),
        st.integers(-(2**60), -1),
        st.booleans(),
        st.floats(),
        st.text(max_size=4),
        st.none(),
    ),
)
def test_count_must_be_a_plain_bounded_integer(status, count):
    """count is a non-negative int up to 50000; bools and floats are refused."""
    candidate = {**status, "stream": "filtered", "count": count}
    with pytest.raises(ObservationError):
        validate_applied(candidate)


HEXISH = st.text(alphabet="0123456789abcdefABG-", max_size=20)


@given(
    applied_status(),
    st.one_of(HEXISH, st.text(alphabet="0123456789abcdef", max_size=20)),
)
def test_hash_and_pending_formats(status, text):
    """hash is 16 lowercase hex or empty; pending is None or 16 lowercase hex."""
    candidate = {**status, "stream": "filtered", "hash": text}
    ok = re.fullmatch(r"[a-f0-9]{16}|", text) is not None
    if ok:
        assert validate_applied(candidate) is candidate
    else:
        with pytest.raises(ObservationError):
            validate_applied(candidate)
    pending = {**status, "pending": text}
    if re.fullmatch(r"[a-f0-9]{16}", text):
        assert validate_applied(pending) is pending
    else:
        with pytest.raises(ObservationError):
            validate_applied(pending)


@settings(max_examples=300)
@given(JSON_VALUE)
def test_arbitrary_input_only_ever_raises_observation_error(value):
    """Untrusted values are accepted or refused with invalid_format only."""
    try:
        result = validate_applied(value)
    except ObservationError as err:
        assert err.code == "invalid_format"
    else:
        assert result is value


DASHBOARD = st.one_of(
    st.text(alphabet="abcz09_-AÄ ", max_size=70),
    st.integers(0, 70).map(lambda n: "a" * n),
)
VIEW = st.one_of(
    st.text(max_size=300),
    st.text(alphabet="ab\ud800é", min_size=250, max_size=258),
    st.integers(250, 258).map(lambda n: "é" * n),
)


@example("a" * 64, "v")
@example("a" * 65, "v")
@example("a", "é" * 255)
@example("a", "é" * 256)
@given(DASHBOARD, VIEW)
def test_location_rule(dashboard, view):
    """Dashboard is 1-64 of [a-z0-9_-]; view is at most 255 chars, UTF-8 safe."""
    valid_dashboard = re.fullmatch(r"[a-z0-9_-]{1,64}", dashboard) is not None
    try:
        view.encode("utf-8")
        encodable = True
    except UnicodeError:
        encodable = False
    expected_ok = valid_dashboard and len(view) <= 255 and encodable
    if expected_ok:
        assert obs._location(dashboard, view) is None
    else:
        with pytest.raises(ObservationError) as err:
            obs._location(dashboard, view)
        assert err.value.code == "invalid_format"


@given(
    st.one_of(st.none(), st.integers(), st.binary(max_size=5), st.lists(st.text())),
    st.one_of(st.none(), st.integers(), st.text(max_size=5)),
)
def test_location_refuses_non_strings(dashboard, view):
    """A non-string dashboard is always refused."""
    with pytest.raises(ObservationError):
        obs._location(dashboard, view)


@example("a" * 128)
@example("a" * 129)
@example("a" * 127)
@given(
    st.one_of(
        st.text(alphabet="azAZ09_-.", max_size=130),
        st.integers(0, 130).map(lambda n: "a" * n),
    )
)
def test_nonce_rule(value):
    """A nonce is 1-128 characters of [A-Za-z0-9_-] (_nonce)."""
    expected = re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None
    assert obs._nonce(value) is expected


@given(
    st.text(alphabet="0123456789abcdef", min_size=64, max_size=64),
    st.sampled_from(["extra", "other"]),
)
def test_source_requires_exact_version_and_hash(digest, key):
    """A source is exactly {version, hash} with the pinned version and a 64-hex hash."""
    good = {"version": obs._SOURCE_VERSION, "hash": digest}
    assert obs._source(good) is True
    assert obs._source({**good, key: 1}) is False
    assert obs._source({**good, "version": "x"}) is False
    assert obs._source({**good, "hash": digest[:-1]}) is False
    assert obs._source({**good, "hash": digest.upper() + "G"}) is False


@given(
    st.integers(0, 1000),
    st.text(max_size=20),
    st.one_of(st.none(), st.tuples(st.text(max_size=10), st.booleans())),
)
def test_result_serialises_audit_and_consumption(accepted, reason, consumption):
    """as_dict reports accepted, an incomplete audit, and consumption only when set."""
    res = obs._result(accepted, reason, consumption)
    assert isinstance(res, ObservationResult)
    out = res.as_dict()
    assert out["accepted"] == accepted
    assert out["audit"] == {"status": "incomplete", "reason": reason}
    assert isinstance(out["audit"], dict)
    if consumption is None:
        assert "consumption" not in out
    else:
        assert out["consumption"] == {"id": consumption[0], "accepted": consumption[1]}


@given(applied_status())
def test_unfiltered_panel_rule(status):
    """_unfiltered_panel: panel authority, unfiltered stream, no pending."""
    expected = (
        status["authority"] == "panel"
        and status["stream"] == "unfiltered"
        and status["pending"] is None
    )
    assert obs._unfiltered_panel(status) is expected
