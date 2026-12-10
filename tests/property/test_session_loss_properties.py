"""Properties of the panel session-loss log in ``session_loss.py``.

``SessionLossLog`` is driven through random sequences of session opens and
closes, restart notices, update restarts, Core phase changes and timer expiries
against plain fakes for the session store, the scheduler and the clock. The
rules checked: a loss is logged at WARNING only after a full grace with the
panel still away and not restarting, at most once per loss; its end is logged
at INFO only after such a warning; at most one timer waits and none while the
panel is connected; a loss that began while Core was not running never warns.
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import example, given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import session_loss
from custom_components.panel_assistant.session_loss import SessionLossLog
from custom_components.panel_assistant.transport_sessions import SESSION_LOST_GRACE

_REASONS = st.sampled_from(["connection_closed", "ping_timeout", "peer_reset", "x y"])
_EVENT = st.one_of(
    st.tuples(st.just("open")),
    st.tuples(st.just("close"), _REASONS),
    st.tuples(st.just("notice"), st.floats(0, 600)),
    st.tuples(st.just("clear_notice")),
    st.just(("restarting", True)),
    st.just(("restarting", False)),
    st.just(("restarting", False)),
    st.just(("running", False)),
    st.just(("running", True)),
    st.just(("running", True)),
    st.just(("running", True)),
    st.tuples(st.just("advance"), st.floats(0, 200)),
    st.tuples(st.just("fire")),
    st.tuples(st.just("changed")),
    st.tuples(st.just("close_log")),
    # A full grace passing with the timer firing, so losses actually mature.
    st.tuples(st.just("wait")),
    st.tuples(st.just("wait")),
    st.tuples(st.just("wait")),
    st.tuples(st.just("open")),
    st.tuples(st.just("close"), _REASONS),
    st.tuples(st.just("close"), _REASONS),
)
_EVENTS = st.lists(_EVENT, max_size=40)


class _Logger:
    def __init__(self, world: _World) -> None:
        self.world = world
        self.calls: list[tuple[str, str]] = []

    def warning(self, fmt: str, *args: object) -> None:
        self.world.on_warning(args)
        self.calls.append(("warning", fmt % args))

    def info(self, fmt: str, *args: object) -> None:
        self.calls.append(("info", fmt % args))


class _World:
    """The fake session store, scheduler and clock around one log."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.live = False
        self.closed: SimpleNamespace | None = None
        self.notice: SimpleNamespace | None = None
        self.restarting = False
        self.running = True
        self.timers: list[SimpleNamespace] = []
        self.firing_origin: bool | None = None
        self.delays: list[float] = []
        self.warned_with: list[dict] = []
        self.origins: list[bool] = []
        self.logger = _Logger(self)

    # Session store surface used by the log.
    def get(self, _entry_id):
        return object() if self.live else None

    def latest(self, _entry_id):
        return object() if self.live else self.closed

    def restart_notice(self, _entry_id):
        return self.notice

    # Scheduler.
    def call_later(self, _hass, delay, action):
        seconds = delay.total_seconds() if isinstance(delay, timedelta) else delay
        self.delays.append(seconds)
        origin = self.running if self.firing_origin is None else self.firing_origin
        timer = SimpleNamespace(action=action, live=True, origin=origin)
        self.timers.append(timer)

        def cancel() -> None:
            timer.live = False

        return cancel

    def pending(self) -> list[SimpleNamespace]:
        return [t for t in self.timers if t.live]

    def utcnow(self) -> datetime:
        return datetime.fromtimestamp(self.now, tz=UTC)

    def on_warning(self, args: tuple) -> None:
        self.warned_with.append(
            {
                "live": self.live,
                "notice": self.notice,
                "restarting": self.restarting,
                "origin": self.firing_origin,
                "args": args,
            }
        )

    def fire(self) -> None:
        pending = self.pending()
        if pending:
            timer = pending[0]
            timer.live = False
            self.firing_origin = timer.origin
            try:
                timer.action(self.utcnow())
            finally:
                self.firing_origin = None


class _Hass:
    def __init__(self, world: _World) -> None:
        self._world = world
        self.loop = SimpleNamespace(time=lambda: world.now)

    @property
    def is_running(self) -> bool:
        return self._world.running


def _drive(events: list[tuple]):
    """Run the events; yield (world, log, event) after each step via a list."""
    world = _World()
    hass = _Hass(world)
    sessions = SimpleNamespace(
        get=world.get, latest=world.latest, restart_notice=world.restart_notice
    )
    log = SessionLossLog(hass, "entry", lambda: "alpha", lambda: world.restarting)
    states = []
    with ExitStack() as stack:
        stack.enter_context(
            patch.object(session_loss, "async_get_sessions", lambda _h: sessions)
        )
        stack.enter_context(
            patch.object(session_loss, "async_call_later", world.call_later)
        )
        stack.enter_context(
            patch.object(session_loss, "dt_util", SimpleNamespace(utcnow=world.utcnow))
        )
        stack.enter_context(patch.object(session_loss, "_LOGGER", world.logger))
        for event in events:
            kind = event[0]
            if kind == "open":
                world.live = True
                world.closed = None
                log.changed()
            elif kind == "close":
                if world.live:
                    world.live = False
                    world.closed = SimpleNamespace(
                        closed_at=world.utcnow(), close_reason=event[1]
                    )
                    log.changed()
            elif kind == "notice":
                world.notice = SimpleNamespace(deadline=world.now + event[1])
            elif kind == "clear_notice":
                world.notice = None
            elif kind == "restarting":
                world.restarting = event[1]
            elif kind == "running":
                world.running = event[1]
            elif kind == "advance":
                world.now += event[1]
            elif kind == "wait":
                world.now += SESSION_LOST_GRACE.total_seconds() + 1
                world.fire()
            elif kind == "fire":
                world.fire()
            elif kind == "changed":
                log.changed()
            elif kind == "close_log":
                log.close()
            states.append((world.live, len(world.pending())))
    return world, states


@settings(max_examples=300)
@given(_EVENTS)
def test_warnings_and_returns_alternate_starting_with_a_warning(events) -> None:
    """A return is logged only after a loss warning, and a loss warns once.

    Promised by the module docstring and ``SessionLossLog.changed``: a lasting
    loss is logged once at WARNING and its return at INFO, so the records
    alternate warning, info, warning, ... and a connected panel has none open.
    """
    world, _states = _drive(events)
    levels = [level for level, _ in world.logger.calls]
    assert levels == ["warning", "info"] * (len(levels) // 2) + (
        ["warning"] if len(levels) % 2 else []
    )
    for message_level, message in world.logger.calls:
        assert "alpha" in message
        if message_level == "info":
            assert message == "alpha restored its connection to Home Assistant"


@settings(max_examples=300)
@given(_EVENTS)
def test_at_most_one_timer_waits_and_none_while_connected(events) -> None:
    """One grace timer at a time, and a returned panel leaves none running.

    Promised by ``SessionLossLog.changed`` (returns after cancelling via
    ``close``) and ``close`` ("Stop waiting: the panel returned").
    """
    world, states = _drive(events)
    for live, pending in states:
        assert pending <= 1
        if live:
            assert pending == 0
    assert len(world.pending()) <= 1


@settings(max_examples=300)
@given(_EVENTS)
@example([("open",), ("running", False), ("close", "peer_reset"), ("wait",)])
@example([("open",), ("close", "peer_reset"), ("restarting", True), ("wait",)])
def test_a_warning_needs_an_absent_unannounced_panel(events) -> None:
    """A warning is logged only if the panel is away and not restarting.

    Promised by ``SessionLossLog._lost``: a panel that announced a restart, or
    one Panel Assistant is restarting, is given more time and not warned, and
    a loss that began while Core was not running never warns.
    """
    world, _states = _drive(events)
    for seen in world.warned_with:
        assert seen["live"] is False
        assert seen["notice"] is None
        assert seen["restarting"] is False
        assert seen["origin"] is True


@settings(max_examples=300)
@given(_EVENTS)
def test_waits_are_never_shorter_than_the_grace(events) -> None:
    """Every scheduled wait is at least the reconnect grace period.

    Promised by the module docstring (a loss is logged only once it outlasts a
    reconnect) and ``SessionLossLog._lost``, which adds the grace to any
    announced restart bound.
    """
    world, _states = _drive(events)
    grace = SESSION_LOST_GRACE.total_seconds()
    assert all(delay >= grace for delay in world.delays)


@settings(max_examples=300)
@given(_EVENTS)
def test_warning_names_the_reason_and_a_non_negative_absence(events) -> None:
    """The warning names the panel and close reason with a sane duration.

    Promised by the module docstring ("naming the panel and why the session
    ended") and the warning text ("has not reconnected for N seconds").
    """
    world, _states = _drive(events)
    for seen in world.warned_with:
        name, reason, seconds = seen["args"]
        assert name == "alpha"
        assert reason in {"connection_closed", "ping_timeout", "peer_reset", "x y"}
        assert seconds >= 0


@settings(max_examples=300)
@given(_EVENTS, _REASONS)
@example([("open",), ("running", False), ("close", "peer_reset")], "ping_timeout")
@example(
    [("open",), ("close", "peer_reset"), ("wait",), ("restarting", True)],
    "ping_timeout",
)
def test_a_plain_lasting_loss_always_warns_whatever_came_before(events, reason) -> None:
    """After any history, a clean connected panel that stays away warns once.

    Promised by the module docstring ("One that stays away longer is logged once
    at WARNING") and ``SessionLossLog.changed``, which clears the Core-stop
    mark and the logged mark when the session returns.
    """
    clean = [
        ("open",),
        ("clear_notice",),
        ("restarting", False),
        ("running", True),
        ("close", reason),
        ("wait",),
    ]
    world, _states = _drive([*events, *clean])
    assert world.warned_with
    seen = world.warned_with[-1]
    assert seen["args"][1] == reason
    assert world.logger.calls[-1][0] == "warning"
