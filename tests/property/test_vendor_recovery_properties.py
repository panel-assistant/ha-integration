"""Properties of the pure parts of ``vendor_recovery.py``.

Covers the session observation validator, the ADB observation reader, the
component-name normaliser, the vendor-death scan, the force-stop attribution
that decides whether the one HOME navigation may be sent, and the shape of the
observation shell command.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant import vendor_recovery as vr

_VENDOR = vr._VENDOR
_PACKAGE = "io.example.panel"
_UPTIME = 1000.0
_GAPS = st.integers(100, 5000).map(lambda n: n / 1000)
_UUIDS = st.uuids().map(str)
_UPTIMES = st.builds(
    lambda a, b: f"{a}.{b:02d}", st.integers(0, 10**6), st.integers(0, 99)
).filter(lambda s: float(s) > 0)
_PIDS = st.integers(1, 99999)
_OTHER_NAMES = st.from_regex(r"[a-z]{1,8}(\.[a-z]{1,8}){0,3}", fullmatch=True).filter(
    lambda name: name != _VENDOR
)


def _line(when: float, message: str) -> str:
    return f"{when:.3f}  100  200 I ActivityManager: {message}"


def _stop(pid: int) -> str:
    return f"Force stopping {_PACKAGE} appid=10001 user=0: from pid {pid}"


def _start(pid: int, name: str) -> str:
    return f"Start proc {pid}:{name}/u0a1 for service"


def _death(pid: int) -> str:
    return f"Process {_VENDOR} (pid {pid}) has died: fg  SVC"


def _witness(uptime: float) -> vr._Witness:
    context = SimpleNamespace(package=_PACKAGE)
    return SimpleNamespace(context=context, uptime=uptime)  # type: ignore[return-value]


@given(
    boot=_UUIDS,
    uptime=_UPTIMES,
    home=st.text(max_size=255),
)
def test_valid_session_observation_round_trips(boot, uptime, home):
    """A well-formed app statement is returned field for field.

    Promised by ``_session_observation`` (the app states boot id, uptime, HOME).
    """
    got = vr._session_observation({"boot_id": boot, "uptime": uptime, "home": home})
    assert got == vr.SessionObservation(boot, float(uptime), home)


_JSONISH = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=3),
    max_leaves=4,
)


@example(
    result={"boot_id": str(UUID(int=1)), "uptime": "0.0", "home": "h"},
)
@given(
    result=st.fixed_dictionaries(
        {},
        optional={
            "boot_id": st.one_of(_UUIDS, _JSONISH),
            "uptime": st.one_of(_UPTIMES, st.just("0.0"), _JSONISH),
            "home": st.one_of(st.text(max_size=300), _JSONISH),
            "extra": _JSONISH,
        },
    )
)
def test_session_observation_only_refuses_with_value_error(result):
    """Any app statement is accepted whole or refused with ValueError only.

    ``async_session_observation`` catches only HomeAssistantError and
    ValueError, so ``_session_observation`` must never raise anything else, and
    an accepted result has a positive uptime and a HOME of at most 255 chars.
    """
    try:
        got = vr._session_observation(result)
    except ValueError:
        return
    assert set(result) == {"boot_id", "uptime", "home"}
    assert got.uptime > 0
    assert len(got.home) <= 255
    assert str(UUID(got.boot)) == got.boot


@given(
    boot=_UUIDS,
    uptime=_UPTIMES,
    home=st.text(max_size=255),
    drop=st.sampled_from(["boot_id", "uptime", "home"]),
    extra=st.text(min_size=1, max_size=5).filter(
        lambda k: k not in {"boot_id", "uptime", "home"}
    ),
)
def test_session_observation_refuses_wrong_key_set(boot, uptime, home, drop, extra):
    """A statement with a missing or additional key is refused.

    Promised by ``_session_observation``: the key set must be exactly boot_id,
    uptime and home.
    """
    full = {"boot_id": boot, "uptime": uptime, "home": home}
    missing = {k: v for k, v in full.items() if k != drop}
    for bad in (missing, {**full, extra: 1}):
        try:
            vr._session_observation(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


@given(
    boot=_UUIDS,
    uptime=_UPTIMES,
    home=st.text(min_size=256, max_size=400),
)
@example(boot=str(UUID(int=1)), uptime="1.5", home="h" * 256)
def test_session_observation_refuses_overlong_home(boot, uptime, home):
    """A HOME longer than 255 characters is refused (``_session_observation``)."""
    try:
        vr._session_observation({"boot_id": boot, "uptime": uptime, "home": home})
    except ValueError:
        return
    raise AssertionError("accepted an overlong HOME")


@given(
    boot=_UUIDS,
    uptime=_UPTIMES,
    home=st.text(max_size=40),
    pid=st.integers(0, 10**6),
    stopped=st.booleans(),
)
def test_read_parses_a_wellformed_observation(boot, uptime, home, pid, stopped):
    """A well-formed ADB observation is read back field for field.

    Promised by ``_read``: boot id, uptime, HOME, vendor pid, stopped state.
    """
    package_line = (
        f"  User 0: ceDataInode=1 installed=true stopped={str(stopped).lower()}"
    )
    got = vr._read([boot, uptime, home, str(pid), package_line])
    assert got == (boot, float(uptime), home, pid, stopped)


@given(lines=st.lists(st.text(max_size=30), max_size=7))
def test_read_only_refuses_with_value_error(lines):
    """``_read`` raises ValueError and nothing else for any shell output.

    ``_recover`` treats ValueError as "recovery not completed"; any other
    exception type would escape its handler.
    """
    try:
        boot, uptime, _home, pid, _stopped = vr._read(lines)
    except ValueError:
        return
    assert uptime > 0
    assert pid >= 0
    assert str(UUID(boot)) == boot


@given(
    boot=_UUIDS,
    uptime=_UPTIMES,
    pid=st.integers(0, 1000),
    state=st.sampled_from(["", "stopped=true stopped=false", "stopped=maybe"]),
)
def test_read_refuses_missing_or_ambiguous_stopped_state(boot, uptime, pid, state):
    """The stopped state must appear exactly once, as true or false (``_read``)."""
    package_line = f"User 0: installed=true {state}"
    try:
        vr._read([boot, uptime, "h", str(pid), package_line])
    except ValueError:
        return
    raise AssertionError("accepted an unknown stopped state")


@given(
    package=st.from_regex(r"[a-z]{1,6}(\.[a-z]{1,6}){1,3}", fullmatch=True),
    name=st.from_regex(r"[A-Za-z]{1,8}(\.[A-Za-z]{1,8}){0,2}", fullmatch=True),
)
def test_long_component_expands_short_form_and_is_idempotent(package, name):
    """``pkg/.Cls`` and ``pkg/pkg.Cls`` normalise alike; the result is stable.

    Promised by the ``_long_component`` docstring: the short form becomes the
    long form that both readers may print.
    """
    short = f"{package}/.{name}"
    long = f"{package}/{package}.{name}"
    assert vr._long_component(short) == long
    assert vr._long_component(long) == long
    assert vr._long_component(vr._long_component(short)) == long


@given(component=st.text(max_size=30).filter(lambda s: "/." not in s))
def test_long_component_leaves_other_text_alone(component):
    """A component without a ``/.`` short form is returned unchanged."""
    assert vr._long_component(component) == component


@given(
    pid=_PIDS,
    noise=st.lists(st.tuples(_PIDS, _OTHER_NAMES), max_size=4),
    started_first=st.booleans(),
)
def test_vendor_died_depends_on_what_names_the_pid_first(pid, noise, started_first):
    """A death counts only when no start reuses the pid before it.

    Promised by the ``_vendor_died`` docstring (``pid`` next leaves the log as
    the vendor's process dying) and the ``_vendor_stop`` docstring (death with
    no start between).
    """
    others = [(0.0, _start(p, n)) for p, n in noise if p != pid]
    first = [(1.0, _start(pid, "x.y")), (2.0, _death(pid))]
    if not started_first:
        first.reverse()
    assert vr._vendor_died([*others, *first], pid) is (not started_first)
    assert vr._vendor_died(others, pid) is False


@given(
    pid=_PIDS,
    gap=_GAPS,
    age=st.integers(0, 10).map(float),
)
def test_stop_by_a_process_the_vendor_started_is_reported(pid, gap, age):
    """A fresh force-stop from a vendor-started pid yields the stop message.

    Promised by the ``_vendor_stop`` docstring and the module docstring (one
    HOME navigation after the vendor stops the app).
    """
    stop_at = _UPTIME + gap
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + 0.01, _start(pid, _VENDOR)),
        _line(stop_at, _stop(pid)),
    ]
    got = vr._vendor_stop(lines, _witness(_UPTIME), stop_at + age, 0)
    assert got == _stop(pid)


@given(pid=_PIDS, name=_OTHER_NAMES, gap=_GAPS)
def test_stop_by_any_other_actor_is_never_reported(pid, name, gap):
    """A shell or any non-vendor process stopping the app is not recovered.

    Promised by the ``_vendor_stop`` docstring: any other actor, including a
    shell, is never the vendor.
    """
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + 0.01, _start(pid, name)),
        _line(_UPTIME + gap, _stop(pid)),
    ]
    assert vr._vendor_stop(lines, _witness(_UPTIME), _UPTIME + gap, 0) is None


@given(pid=_PIDS, gap=_GAPS, late=st.integers(1, 100).map(float))
def test_stale_or_future_stop_is_not_reported(pid, gap, late):
    """A stop older than the age limit, or after the clock, is not reported.

    Promised by ``_STOP_AGE_SECONDS`` use in ``_vendor_stop``: only a stop
    within the last 10 seconds counts.
    """
    stop_at = _UPTIME + gap
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + 0.01, _start(pid, _VENDOR)),
        _line(stop_at, _stop(pid)),
    ]
    old = stop_at + vr._STOP_AGE_SECONDS + late
    assert vr._vendor_stop(lines, _witness(_UPTIME), old, 0) is None
    early = stop_at - late
    assert vr._vendor_stop(lines, _witness(_UPTIME), early, 0) is None


@given(pid=_PIDS, other=_PIDS, name=_OTHER_NAMES, gap=_GAPS)
def test_only_the_latest_stop_decides(pid, other, name, gap):
    """A later stop by another actor supersedes an earlier vendor stop.

    Promised by ``_vendor_stop``: it returns the app's *last* stop when the
    vendor's process made it.
    """
    if other == pid:
        other = pid + 1
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + 0.01, _start(pid, _VENDOR)),
        _line(_UPTIME + 0.02, _start(other, name)),
        _line(_UPTIME + gap, _stop(pid)),
        _line(_UPTIME + gap + 0.5, _stop(other)),
    ]
    now = _UPTIME + gap + 1
    assert vr._vendor_stop(lines, _witness(_UPTIME), now, 0) is None
    later_vendor = [
        *lines[:3],
        _line(_UPTIME + gap, _stop(other)),
        _line(_UPTIME + gap + 0.5, _stop(pid)),
    ]
    assert vr._vendor_stop(later_vendor, _witness(_UPTIME), now, 0) == _stop(pid)


@given(pid=_PIDS, other_name=_OTHER_NAMES, gap=_GAPS)
def test_running_vendor_pid_reused_since_the_cursor_is_not_the_vendor(
    pid, other_name, gap
):
    """A vendor pid is trusted only if no start since the cursor reused it.

    Promised by the ``_vendor_stop`` docstring: the vendor's running pid when
    no start since the cursor reused it.
    """
    stop = _line(_UPTIME + gap, _stop(pid))
    anchor = _line(_UPTIME - 1, "other")
    now = _UPTIME + gap
    assert vr._vendor_stop([anchor, stop], _witness(_UPTIME), now, pid) == _stop(pid)
    reused = _line(_UPTIME + 0.01, _start(pid, other_name))
    assert vr._vendor_stop([anchor, reused, stop], _witness(_UPTIME), now, pid) is None


@given(pid=_PIDS, gap=_GAPS)
def test_vendor_death_attributes_a_pre_cursor_process(pid, gap):
    """A stop by a pid started before the cursor counts if the vendor died as it.

    Promised by the ``_vendor_stop`` docstring (death names it, no start between).
    """
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + gap, _stop(pid)),
        _line(_UPTIME + gap + 0.1, _death(pid)),
    ]
    now = _UPTIME + gap + 0.2
    assert vr._vendor_stop(lines, _witness(_UPTIME), now, 0) == _stop(pid)


@given(
    pid=_PIDS,
    gap=_GAPS,
    junk=st.text(max_size=20).filter(lambda s: not s.strip().startswith(("0", "1"))),
)
def test_unparseable_or_unreaching_history_refuses_recovery(pid, gap, junk):
    """Garbage lines or a log that starts after the cursor yield None.

    Promised by the ``_vendor_stop`` docstring: the history must reach back to
    the arm cursor.
    """
    good = [
        _line(_UPTIME + 0.01, _start(pid, _VENDOR)),
        _line(_UPTIME + gap, _stop(pid)),
    ]
    now = _UPTIME + gap
    anchored = [_line(_UPTIME - 1, "other"), *good]
    assert vr._vendor_stop(anchored, _witness(_UPTIME), now, 0) == _stop(pid)
    assert vr._vendor_stop(good, _witness(_UPTIME), now, 0) is None
    assert vr._vendor_stop([*anchored, junk], _witness(_UPTIME), now, 0) is None
    assert vr._vendor_stop([], _witness(_UPTIME), now, 0) is None


@given(nonce=st.text("0123456789abcdef", min_size=8, max_size=32), logs=st.booleans())
def test_observation_command_is_framed_by_the_nonce(nonce, logs):
    """The shell command begins and ends with the nonce markers.

    Promised by ``_observation`` and relied on by ``_parse_single_section``
    with ``prefix="RECOVERY"``; logs add exactly two commands.
    """
    plain = vr._observation(nonce, _PACKAGE)
    full = vr._observation(nonce, _PACKAGE, logs=logs)
    for command in (plain, full):
        parts = command.split("; ")
        assert parts[0] == f"echo HAPANELD_RECOVERY_BEGIN:{nonce}"
        assert parts[-1] == f"echo HAPANELD_RECOVERY_END:{nonce}:$?"
        assert f"dumpsys package {_PACKAGE} " in command
    assert ("logcat" in full) is logs
    assert "logcat" not in plain


@given(pid=_PIDS, gap=_GAPS)
def test_out_of_order_history_refuses_recovery(pid, gap):
    """A log whose timestamps go backwards is refused with None.

    Promised by ``_vendor_stop``: the history is read as one ordered record
    from the arm cursor; a backwards step means it cannot be trusted.
    """
    lines = [
        _line(_UPTIME - 1, "other"),
        _line(_UPTIME + gap + 1, _start(pid, _VENDOR)),
        _line(_UPTIME + gap, _stop(pid)),
    ]
    assert vr._vendor_stop(lines, _witness(_UPTIME), _UPTIME + gap + 1, 0) is None
