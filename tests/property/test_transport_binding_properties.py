"""Property tests for the pending binding requests in ``transport_binding``.

Covers the remembered account a panel asked to connect as before its entry
exists: the freshness window, the size bound, the protection of a pending
recovery grant from ordinary retries, discarding, and the Repairs issue id.
A plain fake ``hass`` (a ``data`` dict) and a controlled clock are enough.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import transport_binding as tb

START = datetime(2026, 1, 1, tzinfo=UTC)
dids = st.text("abcdef0123", min_size=1, max_size=4)
users = st.text("uvw", min_size=1, max_size=3)
proofs = st.one_of(st.none(), st.text("pq", min_size=1, max_size=3))
gaps = st.integers(0, 3600).map(lambda s: timedelta(seconds=s))


class Clock:
    def __init__(self) -> None:
        self.now = START

    def utcnow(self) -> datetime:
        return self.now


def _world():
    clock = Clock()
    hass = SimpleNamespace(data={})
    return hass, clock, patch.object(tb.dt_util, "utcnow", clock.utcnow)


@given(st.lists(st.tuples(dids, users, proofs, gaps), max_size=60))
def test_store_never_exceeds_bound_and_keeps_newest(events):
    """The store holds at most MAX_BINDING_REQUESTS and the latest write survives.

    Promised by ``MAX_BINDING_REQUESTS`` and ``async_record_binding_request``.
    """
    hass, clock, p = _world()
    with p:
        for did, user, proof, gap in events:
            clock.now += gap
            tb.async_record_binding_request(hass, did, user, setup_proof=proof)
            store = hass.data[tb.DOMAIN][tb.DATA_BINDING_REQUESTS]
            assert len(store) <= tb.MAX_BINDING_REQUESTS
            if proof is not None:
                assert store[did].user_id == user
            assert did in store


@example("a", "u", 1800)
@example("a", "u", 1801)
@given(dids, users, st.integers(-5, 5000))
def test_freshness_window(did, user, offset_s):
    """A request is returned up to and including the TTL, then forgotten.

    Promised by ``BINDING_REQUEST_TTL`` and ``async_fresh_binding_request``.
    """
    hass, clock, p = _world()
    with p:
        tb.async_record_binding_request(hass, did, user)
        age = timedelta(seconds=offset_s)
        clock.now = START + age
        fresh = tb.async_fresh_binding_request(hass, did)
        if age > tb.BINDING_REQUEST_TTL:
            assert fresh is None
            assert did not in hass.data[tb.DOMAIN][tb.DATA_BINDING_REQUESTS]
            assert tb.async_binding_request(hass, did) is None
        else:
            assert fresh is not None
            assert tb.async_binding_request(hass, did) == user


@given(dids, users, users, st.text("pq", min_size=1, max_size=3), proofs)
def test_ordinary_retry_cannot_displace_pending_grant(did, u1, u2, proof, refresh):
    """An ordinary retry leaves a fresh recovery grant untouched, while a retry
    with its own proof replaces it.

    Promised by the comment in ``async_record_binding_request``.
    """
    hass, clock, p = _world()
    with p:
        tb.async_record_binding_request(hass, did, u1, setup_proof=proof)
        before = tb.async_fresh_binding_request(hass, did)
        clock.now += timedelta(minutes=5)
        tb.async_record_binding_request(hass, did, u2, refresh_id=refresh)
        assert tb.async_fresh_binding_request(hass, did) is before
        tb.async_record_binding_request(hass, did, u2, setup_proof="new")
        assert tb.async_fresh_binding_request(hass, did).user_id == u2
        assert tb.async_fresh_binding_request(hass, did).setup_proof == "new"


@given(dids, users, users, gaps)
def test_ordinary_retry_renews_after_grant_expires_or_when_none(did, u1, u2, gap):
    """Without a fresh grant, an ordinary request overwrites and renews the record.

    Promised by ``async_record_binding_request``.
    """
    hass, clock, p = _world()
    with p:
        tb.async_record_binding_request(hass, did, u1)
        clock.now += gap
        tb.async_record_binding_request(hass, did, u2)
        rec = tb.async_fresh_binding_request(hass, did)
        assert rec.user_id == u2
        assert rec.asked_at == clock.now


@given(st.lists(dids, min_size=1, max_size=8, unique=True), st.data())
def test_discard_removes_only_that_panel(all_dids, data):
    """Discarding forgets one panel's request and leaves others; None is a no-op.

    Promised by ``async_discard_binding_request``.
    """
    hass, _clock, p = _world()
    with p:
        for d in all_dids:
            tb.async_record_binding_request(hass, d, "u")
        victim = data.draw(st.sampled_from(all_dids))
        tb.async_discard_binding_request(hass, None)
        assert all(tb.async_binding_request(hass, d) == "u" for d in all_dids)
        tb.async_discard_binding_request(hass, victim)
        tb.async_discard_binding_request(hass, victim)
        assert tb.async_binding_request(hass, victim) is None
        assert all(
            tb.async_binding_request(hass, d) == "u" for d in all_dids if d != victim
        )


@given(dids)
def test_lookups_on_empty_hass_and_none_did(did):
    """With nothing recorded, or no panel id, lookups return None without raising.

    Promised by the return types of ``async_fresh_binding_request``.
    """
    hass, _clock, p = _world()
    with p:
        assert tb.async_fresh_binding_request(hass, None) is None
        assert tb.async_fresh_binding_request(hass, did) is None
        assert tb.async_binding_request(hass, did) is None
        tb.async_discard_binding_request(hass, did)


@given(st.text(min_size=1), st.text(min_size=1))
@settings(max_examples=100)
def test_issue_id_is_per_entry(a, b):
    """The Repairs issue id embeds the entry id and differs per entry.

    Promised by ``binding_issue_id``.
    """
    assert a in tb.binding_issue_id(a)
    assert (tb.binding_issue_id(a) == tb.binding_issue_id(b)) == (a == b)
