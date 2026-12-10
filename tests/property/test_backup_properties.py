"""Properties of the Home Assistant backup hooks in ``backup.py``.

Covers ``async_pre_backup`` and ``async_post_backup`` against a plain fake
store: the hooks never raise, hold the store with the documented limits, warn
exactly when the hold was not taken, always release in the post hook, and do
nothing when no store exists.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import backup
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_backup import DATA_PANEL_BACKUPS

_ERRORS = st.sampled_from(
    [RuntimeError("x"), OSError("disk"), ValueError("v"), TimeoutError(), KeyError("k")]
)
# None means "no failure"; otherwise the exception to raise.
_MAYBE_ERROR = st.one_of(st.none(), _ERRORS)


class _Store:
    def __init__(self, hold_result=True, hold_error=None, note_error=None):
        self.hold_result = hold_result
        self.hold_error = hold_error
        self.note_error = note_error
        self.hold_calls: list[tuple] = []
        self.released = 0
        self.notes: list[str] = []

    async def async_hold(self, wait, limit):
        self.hold_calls.append((wait, limit))
        if self.hold_error is not None:
            raise self.hold_error
        return self.hold_result

    def release(self):
        self.released += 1

    async def async_note_all(self, reason):
        self.notes.append(reason)
        if self.note_error is not None:
            raise self.note_error


def _hass(store):
    data = {} if store is None else {DOMAIN: {DATA_PANEL_BACKUPS: store}}
    return SimpleNamespace(data=data)


@given(held=st.booleans(), error=_MAYBE_ERROR)
def test_pre_backup_never_raises_and_holds_with_documented_limits(held, error):
    """Pre-backup never raises and asks for the hold once, with the set limits.

    Promised in the backup module docstring: a raising hook fails the backup;
    the wait is HOOK_WAIT_SECONDS and the hold ends after HOLD_LIMIT.
    """
    store = _Store(hold_result=held, hold_error=error)
    asyncio.run(backup.async_pre_backup(_hass(store)))
    assert store.hold_calls == [
        (backup.HOOK_WAIT_SECONDS, backup.HOLD_LIMIT.total_seconds())
    ]
    assert store.released == 0


@given(held=st.booleans())
def test_pre_backup_warns_exactly_when_hold_not_taken(held):
    """Warn exactly when the store could not be held in time (async_pre_backup)."""
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = _Capture(level=logging.WARNING)
    logger = logging.getLogger(backup.__name__)
    logger.addHandler(handler)
    try:
        asyncio.run(backup.async_pre_backup(_hass(_Store(hold_result=held))))
    finally:
        logger.removeHandler(handler)
    assert bool(records) is (not held)


@given(error=_MAYBE_ERROR)
def test_post_backup_always_releases_and_never_raises(error):
    """Post-backup always releases, notes every panel, and never raises.

    Promised by async_post_backup and the backup module docstring.
    """
    store = _Store(note_error=error)
    asyncio.run(backup.async_post_backup(_hass(store)))
    assert store.released == 1
    assert store.notes == ["home_assistant_backup"]


@given(
    other=st.dictionaries(st.text(max_size=5), st.integers(), max_size=3),
    domain_present=st.booleans(),
)
def test_hooks_are_no_ops_without_a_store(other, domain_present):
    """With no store registered both hooks return and change nothing."""
    data = dict(other)
    if domain_present:
        data[DOMAIN] = {}
    hass = SimpleNamespace(data=data)
    before = repr(hass.data)
    asyncio.run(backup.async_pre_backup(hass))
    asyncio.run(backup.async_post_backup(hass))
    assert repr(hass.data) == before
