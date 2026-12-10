"""Properties of the session table in ``transport_sessions.py``.

Covers ``writes_catalog`` (which management requests may change a panel's
profile catalogue) and ``TransportSessions`` driven by random sequences of
open, close, close_entry, close_user and timer expiry against plain fakes: at
most one live session per entry, the token index, supersede and close
semantics, the held session and its grace period, ``rendered`` and
``session_available`` agreement, and the catalogue revision.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import transport_sessions as ts
from custom_components.panel_assistant.transport_protocol import REASON_SUPERSEDED

# ---------------------------------------------------------------- writes_catalog

_READS = frozenset(
    {
        "profiles",
        "profiles.managed_status",
        "profiles.revision",
        "profiles.report",
        "profiles.schema",
        "profiles.drivers",
        "profiles.template",
        "profiles.device_draft",
        "profiles.preview",
        "profiles.validate",
        "profiles.compare",
        "profiles.probe",
    }
)
_OPS = st.one_of(
    st.sampled_from(sorted(_READS)),
    st.text(max_size=20).map(lambda s: "profiles." + s),
    st.text(max_size=20),
    st.sampled_from(["restore", "profiles", "restore.x", "Profiles.save", "backup"]),
)


@given(op=st.one_of(st.none(), st.integers(), st.lists(st.text()), _OPS))
def test_writes_catalog_classification(op):
    """Only restore and non-read profiles.* requests are catalogue writes.

    Promised in ``writes_catalog`` and the ``PROFILE_READS`` comment: reads
    never count as changes, an unknown ``profiles.`` request does, and
    non-strings never do.
    """
    result = ts.writes_catalog(op)
    assert isinstance(result, bool)
    if not isinstance(op, str) or op in ts.PROFILE_READS:
        assert result is False
    elif op == "restore" or op.startswith("profiles."):
        assert result is True
    else:
        assert result is False


# ---------------------------------------------------------------- session table


class _Future:
    def __init__(self):
        self._result = "unset"

    def done(self):
        return self._result != "unset"

    def set_result(self, value):
        self._result = value


class _Conn:
    def __init__(self):
        self.subscriptions = {}
        self.sent = []

    def send_message(self, message):
        self.sent.append(message)


class _Relay:
    def __init__(self):
        self.ended = 0

    def session_ended(self):
        self.ended += 1


_COUNTER = [0]


def _session(entry_id, user_id, full_sync, conn=None):
    _COUNTER[0] += 1
    n = _COUNTER[0]
    return ts.PanelSession(
        entry_id=entry_id,
        did="d",
        token=f"tok{n}",
        connection=conn or _Conn(),
        subscription_id=n,
        user_id=user_id,
        app_version="1",
        app_version_code=1,
        contract_digest="x",
        capabilities=frozenset(),
        descriptors={},
        opened_at=datetime(2026, 1, 1, tzinfo=UTC),
        full_sync_complete=full_sync,
    )


class _Env:
    """Patches the dispatcher and timers; records signals and fires timers."""

    def __init__(self):
        self.signals = []
        self.timers = []  # [delay, callback, cancelled]
        self.hass = SimpleNamespace(loop=SimpleNamespace(time=lambda: 0.0))

    def dispatch(self, _hass, signal, *args):
        self.signals.append((signal, args))

    def call_later(self, _hass, delay, action):
        timer = [delay, action, False]
        self.timers.append(timer)

        def cancel():
            timer[2] = True

        return cancel

    def __enter__(self):
        self._patches = [
            patch.object(ts, "async_dispatcher_send", self.dispatch),
            patch.object(ts, "async_call_later", self.call_later),
            patch.object(ts, "async_get_voice_stream", lambda _h: None),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


_ENTRIES = st.sampled_from(["e1", "e2", "e3"])
_USERS = st.sampled_from(["u1", "u2"])
_STEP = st.one_of(
    st.tuples(st.just("open"), _ENTRIES, _USERS, st.booleans()),
    st.tuples(st.just("close"), _ENTRIES, st.booleans()),
    st.tuples(st.just("close_entry"), _ENTRIES),
    st.tuples(st.just("close_user"), _USERS),
    st.tuples(st.just("expire"), _ENTRIES),
    st.tuples(st.just("sync"), _ENTRIES),
)


def _check(table, all_sessions, entries, session_futures):
    live = {e: table.get(e) for e in entries if table.get(e) is not None}
    for entry_id, session in live.items():
        assert session.entry_id == entry_id
        assert session.closed_at is None
        assert table._by_token[session.token] is session
        assert session.connection.subscriptions.get(session.subscription_id)
        assert table.latest(entry_id) is session
    # The token index holds exactly the live sessions.
    assert {s.token for s in live.values()} == set(table._by_token)
    for session in all_sessions:
        if session in live.values():
            continue
        assert session.closed_at is not None
        assert session.close_reason is not None
        assert not session.pending
        assert all(f.done() and f._result is None for f in session_futures[id(session)])
        assert session.subscription_id not in session.connection.subscriptions
        assert table.for_request(session.token, session.connection) is None
    for entry_id in entries:
        rendered = table.rendered(entry_id)
        available = rendered is not None and rendered.full_sync_complete
        hass = SimpleNamespace(data={ts.DOMAIN: {ts.DATA_TRANSPORT: table}})
        assert ts.session_available(hass, entry_id) is available
        held = table._held.get(entry_id)
        if held is not None:
            assert held.full_sync_complete
            assert table._by_entry.get(entry_id) is not held
            assert held.closed_at is not None


@settings(max_examples=60)
@given(steps=st.lists(_STEP, max_size=30))
def test_session_table_invariants_over_random_operations(steps):
    """Any operation sequence keeps the table consistent.

    Promised in ``TransportSessions`` and ``open``/``close``: at most one live
    session per entry, a token index of exactly the live sessions, ended
    sessions keep a reason and time and fail nothing left pending, and a held
    session was fully synced and is never also the live one.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        all_sessions = []
        session_futures = {}
        for step in steps:
            kind = step[0]
            if kind == "open":
                s = _session(step[1], step[2], step[3])
                future = _Future()
                session_futures[id(s)] = [future]
                s.pending["c"] = ts.PendingCommand("ch", future)
                all_sessions.append(s)
                table.open(s)
            elif kind == "close":
                live = table.get(step[1])
                if live is not None:
                    table.close(live, "r", hold=step[2])
            elif kind == "close_entry":
                table.close_entry(step[1], "gone")
            elif kind == "close_user":
                table.close_user(step[1], "removed")
            elif kind == "sync":
                live = table.get(step[1])
                if live is not None:
                    live.full_sync_complete = True
                    table.mark_changed(live)
            else:
                for timer in list(env.timers):
                    if not timer[2]:
                        timer[2] = True
                        timer[1](None)
            _check(table, all_sessions, ["e1", "e2", "e3"], session_futures)


@given(full_sync=st.booleans(), hold=st.booleans(), expired=st.booleans())
def test_rendered_follows_the_held_session_for_the_grace_period(
    full_sync, hold, expired
):
    """A fully synced session ended with hold stays rendered until the grace ends.

    Promised in ``TransportSessions.rendered`` and ``SESSION_LOST_GRACE``: the
    panel's entities keep the last synced session after it ends, for the grace
    period only, and never when hold is false or the sync never completed.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        s = _session("e", "u", full_sync)
        table.open(s)
        assert table.rendered("e") is s
        table.close(s, "r", hold=hold)
        expect_held = hold and full_sync
        assert table.rendered("e") is (s if expect_held else None)
        if expect_held:
            assert [t[0] for t in env.timers] == [ts.SESSION_LOST_GRACE]
        if expired:
            for t in env.timers:
                t[1](None)
            assert table.rendered("e") is None
        # The panel's last session stays visible to diagnostics regardless.
        assert table.latest("e") is s


@given(full_sync=st.booleans(), new_sync=st.booleans())
def test_supersede_announces_once_and_closes_previous(full_sync, new_sync):
    """Opening over a live session closes it with REASON_SUPERSEDED, announcing once.

    Promised in ``TransportSessions.open``: the change is announced once with
    the new session in place, and the previous session ends with the
    supersede reason and a session_closed event.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        old = _session("e", "u", full_sync)
        table.open(old)
        env.signals.clear()
        new = _session("e", "u", new_sync)
        table.open(new)
        assert table.get("e") is new
        assert old.close_reason == REASON_SUPERSEDED
        assert table.for_request(old.token, old.connection) is None
        changed = [s for s, _ in env.signals if s == ts.signal_session_changed("e")]
        assert len(changed) == 1
        assert len(old.connection.sent) == 1
        assert REASON_SUPERSEDED in str(old.connection.sent[0])
        assert table._last_by_entry.get("e") is None


@given(hold=st.booleans())
def test_close_is_idempotent_and_fails_pending_commands(hold):
    """Closing twice sends and announces once; waiting commands settle with None.

    Promised in ``close`` and ``_forget``: a session no longer live is not
    closed again, and every command still waited for fails now, settling once.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        s = _session("e", "u", True)
        settled = []
        future = _Future()
        s.pending["c"] = ts.PendingCommand(
            "ch", future, on_settled=lambda: settled.append(1)
        )
        relay = _Relay()
        s.ui_relays["r"] = [relay]
        table.open(s)
        sent = len(s.connection.sent)
        table.close(s, "why", hold=hold)
        signals = len(env.signals)
        table.close(s, "again", hold=hold)
        assert len(s.connection.sent) == sent + 1
        assert len(env.signals) == signals
        assert s.close_reason == "why"
        assert settled == [1]
        assert future.done()
        assert future._result is None
        assert s.pending == {}
        assert relay.ended == 1


@given(opens=st.integers(0, 6), changes=st.integers(0, 6))
def test_catalog_revision_counts_opens_and_changes(opens, changes):
    """The catalogue revision rises by one per session open and per change.

    Promised in ``TransportSessions.__init__`` (catalogue comment),
    ``open`` and ``catalog_changed``; it is dropped when the entry is
    forgotten.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        assert table.catalog_revision("e") == 0
        for _ in range(opens):
            table.open(_session("e", "u", False))
        for _ in range(changes):
            table.catalog_changed("e")
        assert table.catalog_revision("e") == opens + changes
        assert table.catalog_revision("other") == 0
        table.forget_entry("e")
        assert table.catalog_revision("e") == 0


@given(requester_same=st.booleans())
def test_for_request_only_on_own_connection(requester_same):
    """A request resolves a session only from the connection that owns it.

    Promised in ``TransportSessions.for_request``.
    """
    with _Env() as env:
        table = ts.TransportSessions(env.hass)
        s = _session("e", "u", False)
        table.open(s)
        conn = s.connection if requester_same else _Conn()
        assert table.for_request(s.token, conn) is (s if requester_same else None)
        assert table.for_request("nope", s.connection) is None


@given(remaining=st.integers(1, 10_000), elapsed=st.integers(0, 20_000))
def test_restart_notice_expires_at_its_deadline(remaining, elapsed):
    """A restart notice is returned only before its deadline.

    Promised in ``TransportSessions.restart_notice`` ("only an unexpired
    notice") and ``set_restart_notice``.
    """
    with _Env() as env:
        clock = [0.0]
        env.hass.loop.time = lambda: clock[0]
        table = ts.TransportSessions(env.hass)
        table.set_restart_notice("e", "scope", "why", remaining)
        clock[0] = elapsed / 1000
        notice = table.restart_notice("e")
        assert (notice is not None) == (remaining > elapsed)
        table.clear_restart_notice("e")
        assert table.restart_notice("e") is None


@given(calls=st.integers(1, 5))
def test_pending_command_settles_once(calls):
    """``on_settled`` runs once however often ``settle`` is called.

    Promised in ``PendingCommand.settle`` ("Run ``on_settled`` once").
    """
    ran = []
    command = ts.PendingCommand("ch", _Future(), on_settled=lambda: ran.append(1))
    for _ in range(calls):
        command.settle()
    assert ran == [1]


def test_every_documented_profile_read_is_not_a_catalogue_write():
    """Each documented read-only profiles request is not a catalogue write.

    Promised in the ``PROFILE_READS`` comment: requests that only read a
    panel's profile catalogue never count as changes.
    """
    assert all(ts.writes_catalog(op) is False for op in _READS)
    assert ts.PROFILE_READS == _READS
