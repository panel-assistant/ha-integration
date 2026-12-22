"""Properties of the entry migration, the YAML schema and the setup log line.

Covers ``async_migrate_entry`` (dropped keys, the device setup record, minor
version steps, idempotence), ``CONFIG_SCHEMA`` (the entity filter entry bounds
and extra keys) and ``_log_setup_time`` (the one line it logs), all against
plain fake objects instead of a running Home Assistant.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import (
    CONF_ENTITY_FILTER_ENTRIES,
    CONFIG_SCHEMA,
    DATA_SETUP_TIMES,
    FIRST_ANSWER_WAIT_SECONDS,
    _log_setup_time,
    _SetupTimes,
    async_migrate_entry,
)
from custom_components.panel_assistant.const import (
    CONF_AUTHORITY,
    CONF_DEVICE_SETUP,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
)

_KEYS = st.text(min_size=1, max_size=8)
_VALUES = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8))


class _ConfigEntries:
    def __init__(self):
        self.calls = 0

    def async_update_entry(self, entry, *, data=None, options=None, minor_version=None):
        self.calls += 1
        if data is not None:
            entry.data = data
        if options is not None:
            entry.options = options
        if minor_version is not None:
            entry.minor_version = minor_version


def _migrate(version, minor, data, options):
    entry = SimpleNamespace(
        version=version, minor_version=minor, data=dict(data), options=dict(options)
    )
    hass = SimpleNamespace(config_entries=_ConfigEntries())
    result = asyncio.run(async_migrate_entry(hass, entry))
    return entry, result, hass.config_entries.calls


@given(
    minor=st.integers(min_value=0, max_value=1),
    data=st.dictionaries(_KEYS, _VALUES, max_size=5),
    options=st.dictionaries(_KEYS, _VALUES, max_size=5),
    with_authority=st.booleans(),
    with_channels=st.booleans(),
)
def test_old_entries_lose_authority_and_channels_but_keep_the_rest(
    minor, data, options, with_authority, with_channels
):
    """Migration drops only the authority option and the channel record.

    Promised by the ``async_migrate_entry`` docstring in ``__init__.py``.
    """
    data = {k: v for k, v in data.items() if k != CONF_DEVICE_SETUP}
    if with_channels:
        data["supported_channels"] = ["x"]
    if with_authority:
        options[CONF_AUTHORITY] = "mqtt"
    entry, result, _ = _migrate(1, minor, data, options)
    assert result is True
    assert entry.minor_version == 4
    assert CONF_AUTHORITY not in entry.options
    assert "supported_channels" not in entry.data
    assert entry.options == {k: v for k, v in options.items() if k != CONF_AUTHORITY}
    kept = {k: v for k, v in data.items() if k != "supported_channels"}
    assert entry.data == {**kept, CONF_DEVICE_SETUP: DEVICE_SETUP_ADOPT}


@given(
    minor=st.integers(min_value=0, max_value=4),
    data=st.dictionaries(_KEYS, _VALUES, max_size=5),
    options=st.dictionaries(_KEYS, _VALUES, max_size=5),
)
def test_migration_is_idempotent_and_current_entries_are_untouched(
    minor, data, options
):
    """A second migration changes nothing, and minor 4 entries are not rewritten.

    Promised by the minor version steps in ``async_migrate_entry``.
    """
    entry, _, _ = _migrate(1, minor, data, options)
    snapshot = (entry.minor_version, dict(entry.data), dict(entry.options))
    again, result, calls = _migrate(1, entry.minor_version, entry.data, entry.options)
    assert result is True
    assert calls == 0
    assert (again.minor_version, again.data, again.options) == snapshot


@given(
    version=st.integers(min_value=0, max_value=5).filter(lambda v: v != 1),
    minor=st.integers(min_value=0, max_value=5),
    data=st.dictionaries(_KEYS, _VALUES, max_size=4),
)
def test_other_major_versions_are_not_rewritten(version, minor, data):
    """Only version 1 entries are migrated; others pass through and load."""
    entry, result, calls = _migrate(version, minor, data, {CONF_AUTHORITY: "x"})
    assert result is True
    assert calls == 0
    assert entry.data == data
    assert entry.options == {CONF_AUTHORITY: "x"}


@given(
    entries=st.lists(st.text(min_size=1, max_size=64), max_size=5),
    extra=st.dictionaries(_KEYS.filter(lambda k: k != DOMAIN), _VALUES, max_size=3),
)
def test_schema_accepts_bounded_filter_entries_and_extra_keys(entries, extra):
    """Entity filter entries of 1 to 64 characters pass, and extra keys are kept.

    Promised by ``CONFIG_SCHEMA`` in ``__init__.py`` (``vol.Length`` bounds and
    ``extra=vol.ALLOW_EXTRA``).
    """
    config = {**extra, DOMAIN: {CONF_ENTITY_FILTER_ENTRIES: entries}}
    assert CONFIG_SCHEMA(config) == config


@given(
    bad=st.one_of(st.just(""), st.text(min_size=65, max_size=90)),
    others=st.lists(st.text(min_size=1, max_size=64), max_size=3),
)
def test_schema_refuses_empty_or_oversized_filter_entries(bad, others):
    """One entry outside 1 to 64 characters makes the whole config invalid.

    Promised by ``CONFIG_SCHEMA`` in ``__init__.py``.
    """
    with pytest.raises(vol.Invalid):
        CONFIG_SCHEMA({DOMAIN: {CONF_ENTITY_FILTER_ENTRIES: [*others, bad]}})


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


def _run_log(times):
    hass = SimpleNamespace(data={DOMAIN: {DATA_SETUP_TIMES: times}})
    logger = logging.getLogger("custom_components.panel_assistant")
    handler = _Capture()
    logger.addHandler(handler)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        _log_setup_time(hass)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)
    return handler.records


_SECONDS = st.floats(min_value=0, max_value=600, allow_nan=False)


@given(
    shared=_SECONDS,
    entries=st.dictionaries(st.text(min_size=1, max_size=6), _SECONDS, max_size=6),
    unanswered=st.sets(st.text(min_size=1, max_size=6), max_size=4),
)
def test_setup_log_total_is_shared_plus_slowest_panel(shared, entries, unanswered):
    """Panels are set up side by side, so the logged total is shared + slowest.

    Promised by the log text of ``_log_setup_time`` ("set up side by side").
    """
    times = _SetupTimes(shared, entries, unanswered)
    times.slowest_await = "panel logs"
    times.await_seconds = shared / 2
    records = _run_log(times)
    assert len(records) == 1
    total, logged_shared, count, slowest, wait, missed = records[0].args[:6]
    message = records[0].getMessage()
    assert message.endswith(f"slowest shared await panel logs {shared / 2:.2f} s)")
    assert total == pytest.approx(shared + max(entries.values(), default=0.0))
    assert logged_shared == shared
    assert slowest == max(entries.values(), default=0.0)
    assert count == len(entries)
    assert missed == len(unanswered)
    assert wait == FIRST_ANSWER_WAIT_SECONDS


@given(
    entries=st.dictionaries(st.text(min_size=1, max_size=6), _SECONDS, max_size=4),
    present=st.booleans(),
)
def test_setup_log_is_silent_until_shared_setup_finished(entries, present):
    """Nothing is logged without a record or before the shared time is known.

    Promised by the early return in ``_log_setup_time``.
    """
    times = _SetupTimes(None, entries) if present else None
    assert _run_log(times) == []
