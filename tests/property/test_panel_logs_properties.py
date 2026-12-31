"""Property tests for the pure rules in ``panel_assistant.panel_logs``.

Covers parsing of captured logcat lines into ring records (threadtime and long
formats, size caps, year choice), policy validation (idempotence and refusal of
unknown shapes), and the one-line guarantee of forwarded syslog text.
"""

from __future__ import annotations

import contextlib
import copy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import voluptuous as vol
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.log_policy import validate_policy
from custom_components.panel_assistant.panel_logs import (
    _MAX_MESSAGE_BYTES,
    _MAX_TAG,
    _PRIORITIES,
    _RECORD_FIELDS,
    _one_line,
    _syslog,
    parse_log_line,
)

letters = st.sampled_from(sorted(_PRIORITIES))
tags = st.text(alphabet="abcXYZ_.-0129", min_size=1, max_size=40)
messages = st.text(max_size=200).filter(lambda s: "\n" not in s)
zones = st.integers(-12, 14).map(lambda h: timezone(timedelta(hours=h)))
nows = st.datetimes(min_value=datetime(2001, 1, 1), max_value=datetime(2090, 1, 1)).map(
    lambda d: d.replace(tzinfo=UTC)
)
pids = st.integers(0, 4_000_000)


@given(
    nows,
    zones,
    st.integers(1, 12),
    st.integers(1, 28),
    st.integers(0, 23),
    st.integers(0, 59),
    st.integers(0, 59),
    st.integers(0, 999),
    pids,
    letters,
    tags,
    messages,
)
def test_threadtime_line_round_trips_with_year_nearest_now(
    now, zone, mon, day, hour, minute, sec, ms, pid, letter, tag, message
):
    """parse_log_line: a threadtime line gives its fields and the year nearest now.

    Promised by the parse_log_line docstring (zone of Home Assistant, year
    nearest ``now``) and the ring record field list.
    """
    line = (
        f"{mon:02d}-{day:02d} {hour:02d}:{minute:02d}:{sec:02d}.{ms:03d} "
        f"{pid} 77 {letter} {tag}: {message}"
    )
    record = parse_log_line(line, "app", now, zone)
    assert record is not None
    assert tuple(record) == _RECORD_FIELDS
    assert record["source"] == "app"
    assert record["priority"] == _PRIORITIES[letter]
    assert record["pid"] == pid
    assert record["tag"] == tag
    assert record["message"] == message
    stamp = datetime.fromisoformat(record["timestamp"])
    assert stamp.utcoffset() == timedelta(0)
    local = stamp.astimezone(zone)
    assert (local.month, local.day, local.hour, local.minute, local.second) == (
        mon,
        day,
        hour,
        minute,
        sec,
    )
    assert local.microsecond == ms * 1000
    # No other year gives a closer instant to ``now``.
    for year in (local.year - 1, local.year + 1):
        try:
            other = local.replace(year=year)
        except ValueError:
            continue
        assert abs(stamp - now) <= abs(other - now)


@given(
    st.integers(0, 4_000_000_000),
    st.integers(0, 999_999),
    pids,
    letters,
    tags,
    st.text(max_size=100),
)
def test_long_format_round_trips_epoch_and_message(
    seconds, micro, pid, letter, tag, message
):
    """parse_log_line: a long-format record keeps its epoch time, pid and message.

    Promised by the capture-format comment above ``_LONG_HEADER``.
    """
    line = f"[ {seconds}.{micro:06d}  {pid}: 99 {letter}/{tag} ]\n{message}"
    record = parse_log_line(line, "system", datetime.now(UTC), UTC)
    assert record is not None
    stamp = datetime.fromisoformat(record["timestamp"])
    assert stamp == datetime.fromtimestamp(seconds, UTC) + timedelta(
        milliseconds=micro // 1000
    )
    assert (record["pid"], record["priority"], record["tag"]) == (
        pid,
        _PRIORITIES[letter],
        tag,
    )
    assert record["message"] == message
    assert record["source"] == "system"


@given(
    st.builds(
        lambda unit, count: unit * count,
        st.sampled_from(["a", "é", "€", "😀", "ab€"]),
        st.integers(1, 9000),
    ),
    st.text(alphabet="abc", min_size=100, max_size=400),
)
def test_record_message_and_tag_are_bounded(message, tag):
    """parse_log_line: messages stay within the byte cap and tags within the tag cap.

    Promised by RING_BYTES/_MAX_MESSAGE_BYTES in panel_logs: ten panels hold
    bounded memory however long their lines are.
    """
    line = f"01-02 03:04:05.000 1 2 I {tag}: {message}"
    record = parse_log_line(line, "app", datetime(2026, 1, 2, tzinfo=UTC), UTC)
    assert record is not None
    assert len(record["message"].encode()) <= _MAX_MESSAGE_BYTES
    assert message.startswith(record["message"])
    assert len(record["tag"]) <= _MAX_TAG


@given(st.one_of(st.none(), st.integers(), st.binary(), st.lists(st.text())))
def test_non_string_lines_are_dropped(line):
    """parse_log_line: anything that is not a string yields None.

    Promised by the ``line: Any`` signature and the None-for-fragment docstring.
    """
    assert parse_log_line(line, "app", datetime(2026, 1, 1, tzinfo=UTC), UTC) is None


@given(st.text(max_size=80).filter(lambda s: not s.startswith(("[", "0", "1"))))
def test_banners_are_dropped(line):
    """parse_log_line: text with neither capture header yields None.

    Promised by the docstring: None for a banner or fragment.
    """
    assert parse_log_line(line, "app", datetime(2026, 1, 1, tzinfo=UTC), UTC) is None


hosts = st.one_of(
    st.text(alphabet="abc.-1 \t\x01 ", max_size=12),
    st.sampled_from(["syslog.lan", "192.168.1.5", "http://x.lan/p", "a/b", "u@h"]),
)
destinations = st.one_of(
    st.none(),
    st.fixed_dictionaries({"protocol": st.sampled_from(["home_assistant", "ftp"])}),
    st.fixed_dictionaries(
        {
            "protocol": st.sampled_from(["udp", "tcp", "http"]),
            "host": hosts,
            "port": st.one_of(st.integers(-5, 70000), st.booleans(), st.none()),
        }
    ),
)
policies = st.fixed_dictionaries(
    {
        "sources": st.dictionaries(
            st.sampled_from(["app", "system", "other"]),
            st.one_of(st.integers(0, 9), st.booleans()),
            max_size=3,
        ),
        "destination": destinations,
        "also_home_assistant": st.one_of(st.booleans(), st.just(0), st.none()),
    }
)


@settings(max_examples=150)
@given(policies)
def test_validate_policy_is_idempotent_and_normalised(policy):
    """validate_policy: accepted output validates again to itself, in canonical form.

    Promised by the docstring: persisted and administrator-supplied policy are
    validated alike, so a stored result must be accepted unchanged on reload.
    """
    try:
        first = validate_policy(policy)
    except vol.Invalid:
        return
    assert validate_policy(first) == first
    assert set(first["sources"]) <= {"app", "system"}
    destination = first["destination"]
    if first.get("also_home_assistant"):
        assert destination and destination["protocol"] != "home_assistant"
    if destination and destination["protocol"] != "home_assistant":
        assert 1 <= destination["port"] <= 65535
        assert destination["host"] == destination["host"].strip() != ""


@given(policies)
def test_validate_policy_leaves_input_unchanged(policy):
    """validate_policy: neither an accepted nor a refused policy mutates its input.

    Promised by the caller contract: administrator input is validated before
    anything is stored.
    """
    before = copy.deepcopy(policy)
    with contextlib.suppress(vol.Invalid):
        validate_policy(policy)
    assert policy == before


@given(st.text(max_size=60))
def test_one_line_never_contains_a_line_break(text):
    """_one_line: forwarded text never carries a raw CR or LF.

    Promised by the docstring: a panel's text never starts a forged log entry.
    """
    out = _one_line(text)
    assert "\n" not in out and "\r" not in out
    if "\n" not in text and "\r" not in text:
        assert out == text


@given(
    st.text(max_size=40),
    st.text(
        alphabet=st.characters(codec="ascii", exclude_categories=["Cc"]), max_size=60
    ),
    st.sampled_from(sorted(_PRIORITIES.values())),
    st.text(alphabet=st.characters(exclude_categories=["Cc"]), max_size=20),
)
def test_syslog_is_one_line_whatever_the_panel_sends(message, package, priority, tag):
    """_syslog: one syslog frame is exactly one line, ended by a single newline.

    Promised by _one_line's docstring and the newline-terminated frame format.
    The package comes from the hello schema, which refuses control characters,
    and the tag from parse_log_line, which never yields a line break.
    """
    session = SimpleNamespace(did="d1", app_package=package, app_version_code=7)
    item = {
        "timestamp": "2026-01-01T00:00:00.000+00:00",
        "source": "app",
        "priority": priority,
        "tag": tag,
        "pid": 5,
        "message": message,
    }
    frame = _syslog(session, item)
    assert frame.endswith("\n")
    assert "\n" not in frame[:-1] and "\r" not in frame


syslog_hosts = st.text(alphabet="abc.-19", min_size=1, max_size=12)


@given(
    st.sampled_from(["udp", "tcp", "http"]),
    syslog_hosts,
    st.just(""),
    st.integers(-10, 70000),
    st.booleans(),
)
def test_endpoint_is_stored_and_port_ranged(protocol, host, padding, port, also):
    """validate_policy: an endpoint keeps its host and only a valid port is accepted.

    Promised by the validator itself: an in-range port is accepted, any other
    is refused with vol.Invalid.
    """
    policy = {
        "sources": {"app": 4},
        "destination": {"protocol": protocol, "host": padding + host, "port": port},
        "also_home_assistant": also,
    }
    if 1 <= port <= 65535:
        result = validate_policy(policy)
        assert result["destination"] == {
            "protocol": protocol,
            "host": host,
            "port": port,
        }
        assert result.get("also_home_assistant", False) is also
    else:
        with pytest.raises(vol.Invalid):
            validate_policy(policy)


@given(
    st.sampled_from(["udp", "tcp", "http"]),
    syslog_hosts,
    st.integers(0, 31),
    st.integers(0, 3),
)
def test_host_with_control_character_is_refused(protocol, host, code, at):
    """validate_policy: a host containing a control character is refused.

    Promised by the endpoint check ("invalid log endpoint"): such a host
    could forge extra lines in a forwarded stream.
    """
    cut = at % (len(host) + 1)
    bad = host[:cut] + chr(code) + host[cut:]
    policy = {
        "sources": {"app": 4},
        "destination": {"protocol": protocol, "host": bad, "port": 514},
    }
    if bad.strip() == bad:
        with pytest.raises(vol.Invalid):
            validate_policy(policy)


@given(st.sampled_from(["udp", "tcp"]), syslog_hosts, st.sampled_from("/@?# "))
def test_syslog_host_must_not_be_a_url(protocol, host, char):
    """validate_policy: a syslog host containing URL punctuation is refused.

    Promised by the "expected a syslog host" refusal.
    """
    policy = {
        "sources": {"system": 3},
        "destination": {"protocol": protocol, "host": host + char + "x", "port": 514},
    }
    with pytest.raises(vol.Invalid):
        validate_policy(policy)


@given(
    syslog_hosts,
    st.text(alphabet=" ", min_size=1, max_size=3),
    st.integers(1, 65535),
)
def test_http_host_padding_is_trimmed(host, padding, port):
    """validate_policy: padding around an HTTP host is stored trimmed.

    Promised by the validator storing host.strip() for every endpoint.
    """
    policy = {
        "sources": {"app": 4},
        "destination": {
            "protocol": "http",
            "host": padding + host + padding,
            "port": port,
        },
    }
    assert validate_policy(policy)["destination"]["host"] == host
