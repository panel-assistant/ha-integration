"""Property tests for the websocket schemas in ``entity_filter_transport``.

Covers the browser report and filter context schemas and the shared envelope
check: accepted reports pass through unchanged, the message id and counters are
strict integers, source-binding fields are all-or-nothing, the whole envelope
is capped in UTF-8 bytes, and unknown keys are refused.
"""

from __future__ import annotations

import json

import pytest
import voluptuous as vol
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_observations import (
    MAX_REPORT_BYTES,
)
from custom_components.panel_assistant.entity_filter_transport import (
    ws_browser_filter_report,
    ws_filter_context,
)

# The decorator extends each schema with Core's base message fields (``id``).
BROWSER_REPORT_SCHEMA = ws_browser_filter_report._ws_schema
CONTEXT_SCHEMA = ws_filter_context._ws_schema

MAX_INT = (1 << 53) - 1
ID_START = "abcdefghijklmnopqrstuvwxyz0123456789_"

entity_ids = st.from_regex(r"[a-z0-9_]{1,12}\.[a-z0-9_]{1,12}", fullmatch=True)
dashboards = st.from_regex(r"[a-z0-9_-]{1,64}", fullmatch=True)
nonces = st.from_regex(r"[A-Za-z0-9_-]{1,128}", fullmatch=True)
views = st.text(max_size=255)
message_ids = st.integers(0, MAX_INT)
counters = st.integers(0, MAX_INT)

contexts = st.from_regex(r"[\x00-\x7f]{1,128}", fullmatch=True)
sources = st.fixed_dictionaries(
    {
        "version": st.just("pa-lovelace-source-v1"),
        "hash": st.from_regex(r"[a-f0-9]{64}", fullmatch=True),
    }
)
lifecycles = st.fixed_dictionaries(
    {
        "render_nonce": nonces,
        "qualified_start": st.booleans(),
        "activity_seq": counters,
        "quiet_ms": counters,
        "clean": st.booleans(),
    }
)
BINDING = {"context": contexts, "loaded_source": sources, "lifecycle": lifecycles}


@st.composite
def browser_reports(draw, bound: bool | None = None):
    """A well-formed browser report, with or without the source binding."""
    msg = {
        "id": draw(message_ids),
        "type": "panel_assistant/browser_filter_report",
        "dashboard": draw(dashboards),
        "view": draw(views),
        "read": draw(st.lists(entity_ids, max_size=20)),
        "missing": draw(st.lists(entity_ids, max_size=20)),
        "dropped": draw(counters),
        "complete": draw(st.booleans()),
    }
    if draw(st.booleans()) if bound is None else bound:
        for key, strategy in BINDING.items():
            msg[key] = draw(strategy)
    return msg


def _size(msg: dict) -> int:
    return len(
        json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


@given(browser_reports())
def test_well_formed_browser_report_is_admitted_unchanged(msg):
    """A schema-valid report is returned equal (entity_filter_transport schemas)."""
    assert BROWSER_REPORT_SCHEMA(dict(msg)) == msg


@given(browser_reports(), st.sampled_from(["extra", "authority", "stream", "applied"]))
def test_unknown_keys_are_refused(msg, key):
    """Extra keys fail: the schemas use PREVENT_EXTRA (BROWSER_REPORT_SCHEMA)."""
    msg[key] = "x"
    with pytest.raises(vol.Invalid):
        BROWSER_REPORT_SCHEMA(msg)


@given(
    browser_reports(),
    st.one_of(st.integers(max_value=-1), st.integers(min_value=MAX_INT + 1)),
)
def test_message_id_must_be_within_the_json_safe_range(msg, bad):
    """Core's message id must lie in 0..2**53-1 (_envelope, _MAX_INTEGER)."""
    msg["id"] = bad
    with pytest.raises(vol.Invalid):
        BROWSER_REPORT_SCHEMA(msg)


@given(
    browser_reports(bound=False),
    st.lists(st.sampled_from(sorted(BINDING)), min_size=1, max_size=2, unique=True),
    st.data(),
)
def test_source_binding_is_all_or_nothing(msg, keys, data):
    """A partial context/loaded_source/lifecycle set is refused (_envelope)."""
    for key in keys:
        msg[key] = data.draw(BINDING[key])
    with pytest.raises(vol.Invalid):
        BROWSER_REPORT_SCHEMA(msg)


@given(
    browser_reports(bound=False),
    st.sampled_from(["dropped", "complete", "read", "missing"]),
    st.data(),
)
def test_report_fields_refuse_loosely_typed_values(msg, field, data):
    """Counters, flags and lists are strictly typed (_strict_int/_strict_bool)."""
    bad = {
        "dropped": st.one_of(st.booleans(), st.just(-1), st.floats(allow_nan=False)),
        "complete": st.one_of(st.integers(), st.text(max_size=3), st.none()),
        "read": st.one_of(st.text(max_size=5), st.tuples(), st.none()),
        "missing": st.one_of(st.text(max_size=5), st.tuples(), st.none()),
    }[field]
    msg[field] = data.draw(bad)
    with pytest.raises(vol.Invalid):
        BROWSER_REPORT_SCHEMA(msg)


@given(
    browser_reports(bound=False),
    st.lists(
        st.text(alphabet=st.characters(blacklist_categories=["Cs"]), max_size=4).filter(
            lambda s: not s or s[0] not in "abcdefghijklmnopqrstuvwxyz0123456789_"
        ),
        min_size=1,
        max_size=3,
    ),
)
def test_invalid_entity_ids_are_refused(msg, bad_ids):
    """Entity lists accept only whole entity ids (_entity_id, is_entity_id)."""
    msg["read"] = [*msg["read"], *bad_ids]
    with pytest.raises(vol.Invalid):
        BROWSER_REPORT_SCHEMA(msg)


def _sized_report(target: int, msg_id: int, view: str) -> dict | None:
    """Build a report whose compact UTF-8 encoding is exactly ``target`` bytes."""
    msg = {
        "id": msg_id,
        "type": "panel_assistant/browser_filter_report",
        "dashboard": "d",
        "view": view,
        "read": [],
        "missing": [],
        "dropped": 0,
        "complete": True,
    }
    fat = "sensor." + "a" * 248  # a 255-character entity id
    while target - _size(msg) > 520 and len(msg["read"]) < 1000:
        msg["read"].append(fat)
    if target - _size(msg) > 258:
        msg["read"].append("sensor." + "c" * 193)
    # An appended id costs its length plus two quotes (and a comma after the first).
    length = target - _size(msg) - 2 - (1 if msg["read"] else 0)
    if not 3 <= length <= 255:
        return None
    msg["read"].append("a." + "b" * (length - 2))
    return msg if _size(msg) == target else None


@settings(max_examples=40, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.one_of(st.integers(-1300, 300), st.integers(-30, 30)),
    st.integers(10**15, MAX_INT),
    st.text(alphabet="e\u00e9\u20ac\U0001f600", min_size=1, max_size=255),
)
def test_envelope_is_capped_in_utf8_bytes_including_the_id(delta, msg_id, view):
    """The whole encoded envelope must fit MAX_REPORT_BYTES (_envelope)."""
    msg = _sized_report(MAX_REPORT_BYTES + delta, msg_id, view)
    assume(msg is not None)
    if delta <= 0:
        assert BROWSER_REPORT_SCHEMA(dict(msg)) == msg
    else:
        with pytest.raises(vol.Invalid):
            BROWSER_REPORT_SCHEMA(msg)


@given(
    st.integers(0, MAX_INT),
    dashboards,
    views,
    nonces,
    st.one_of(st.none(), st.from_regex(r"[A-Za-z0-9_-]{1,64}", fullmatch=True)),
)
def test_context_request_round_trips_and_session_is_optional(
    msg_id, dashboard, view, nonce, session
):
    """A valid context request passes unchanged; session optional (CONTEXT_SCHEMA)"""
    msg = {
        "id": msg_id,
        "type": "panel_assistant/filter_context",
        "dashboard": dashboard,
        "view": view,
        "render_nonce": nonce,
    }
    if session is not None:
        msg["session"] = session
    assert CONTEXT_SCHEMA(dict(msg)) == msg
    del msg["render_nonce"]
    with pytest.raises(vol.Invalid):
        CONTEXT_SCHEMA(msg)


@given(
    st.integers(0, MAX_INT),
    dashboards,
    nonces,
    st.one_of(st.text(min_size=256, max_size=300), st.integers(), st.none()),
)
def test_view_must_be_a_bounded_string(msg_id, dashboard, nonce, view):
    """A view longer than 255 chars or not a str is refused (_view)."""
    msg = {
        "id": msg_id,
        "type": "panel_assistant/filter_context",
        "dashboard": dashboard,
        "view": view,
        "render_nonce": nonce,
    }
    with pytest.raises(vol.Invalid):
        CONTEXT_SCHEMA(msg)
