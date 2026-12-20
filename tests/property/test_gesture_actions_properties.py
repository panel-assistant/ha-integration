"""Property tests for the gesture actions Panel Assistant runs in Home Assistant.

Covers ``panel_assistant.gesture_actions``: which reported gestures run and
which are refused, what each action calls, that a failure never escapes, the
sidebar menu's shape and the filtering of unknown triggers. Home Assistant is
replaced by plain recording fakes.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.exceptions import HomeAssistantError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import gesture_actions as ga
from custom_components.panel_assistant.gestures import (
    DEFAULTS,
    FIXED,
    MENU,
    TARGETS,
    TRIGGERS,
    runs_in_home_assistant,
    valid_action,
)

slug = st.from_regex(r"[a-z][a-z0-9]{0,12}", fullmatch=True)
triggers = st.sampled_from(TRIGGERS)
actions = st.one_of(
    st.sampled_from(sorted(FIXED)),
    slug.map(lambda s: f"script.{s}").map(lambda e: f"script:{e}"),
    slug.map(lambda s: f"automation:automation.{s}"),
    slug.map(lambda s: f"camera:camera.{s}"),
    slug.map(lambda s: f"dashboard:{s}"),
    st.text(max_size=20),
    st.none(),
)
ha_actions = st.one_of(
    st.sampled_from(["event", "area:lights_off", "area:lights_on"]),
    slug.map(lambda s: f"script:script.{s}"),
    slug.map(lambda s: f"automation:automation.{s}"),
)


class FakeHass:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fired: list[tuple] = []
        self.tasks: list = []
        self.services = SimpleNamespace(async_call=self._call)
        self.bus = SimpleNamespace(async_fire=self._fire)

    async def _call(self, domain, service, data, blocking=False, context=None):
        self.calls.append((domain, service, data, context))

    def _fire(self, name, data, context=None):
        self.fired.append((name, data, context))

    def async_create_background_task(self, coro, name):
        self.tasks.append((coro, name))
        coro.close()


def perform(chosen, trigger, granted, override, area_id="area1", user="u1"):
    hass = FakeHass()
    entry = SimpleNamespace(entry_id="e1", title="Panel")
    device = (
        None if area_id == "nodevice" else SimpleNamespace(id="d1", area_id=area_id)
    )
    registry = SimpleNamespace(async_get_device_by_identifier=lambda *a: device)
    shared = SimpleNamespace(granted=lambda *a: granted)

    async def overrides(_hass, _entry_id):
        return ({trigger: override} if override is not None else {}), frozenset()

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(ga, "async_get_shared_settings", lambda h: shared)
        )
        stack.enter_context(patch.object(ga, "_async_panel_gestures", overrides))
        stack.enter_context(patch.object(ga.dr, "async_get", lambda h: registry))
        stack.enter_context(patch.object(ga, "panel_display_name", lambda h, e: "Name"))
        asyncio.run(ga._async_perform(hass, entry, trigger, chosen, user))
    return hass


@given(chosen=actions, trigger=triggers, granted=st.booleans(), override=actions)
def test_runs_only_a_valid_ha_action_that_is_set_for_the_panel(
    chosen, trigger, granted, override
):
    """An action runs only if valid, run by Panel Assistant, and set for the panel.

    Promised in the gesture_actions module docstring and the comments in
    ``_async_perform``.
    """
    hass = perform(chosen, trigger, granted, override)
    ran = bool(hass.calls or hass.fired)
    allowed = (
        chosen is not None
        and valid_action(chosen)
        and runs_in_home_assistant(chosen)
        and (granted or override == chosen)
    )
    if not allowed:
        assert not ran
    else:
        # area actions with an area, and every script/automation/event, act
        assert ran


@given(chosen=ha_actions, trigger=triggers, user=slug)
def test_a_run_action_carries_the_gesture_and_the_reporting_context(
    chosen, trigger, user
):
    """A run action gets the panel, device, area, gesture and the user context.

    Promised in the gesture_actions module docstring.
    """
    hass = perform(chosen, trigger, True, None, user=user)
    kind, _, target = chosen.partition(":")
    expected = {
        "panel": "Name",
        "device_id": "d1",
        "area_id": "area1",
        "gesture": trigger,
    }
    if chosen == "event":
        ((name, data, context),) = hass.fired
        assert name == ga.EVENT_GESTURE and data == expected
        assert not hass.calls
    elif kind in ("script", "automation"):
        ((domain, service, data, context),) = hass.calls
        assert domain == kind
        assert service == ("turn_on" if kind == "script" else "trigger")
        assert data == {"entity_id": target, "variables": expected}
        assert not hass.fired
    else:
        ((domain, service, data, context),) = hass.calls
        assert domain == "light" and data == {"area_id": "area1"}
        assert service == ("turn_off" if target == "lights_off" else "turn_on")
    assert context.user_id == user


@given(chosen=st.sampled_from(["area:lights_off", "area:lights_on"]), trigger=triggers)
def test_area_actions_do_nothing_for_a_panel_without_an_area(chosen, trigger):
    """An area action on a panel with no area calls nothing.

    Promised by the area_id None branch of ``_async_perform``.
    """
    for area in (None, "nodevice"):
        hass = perform(chosen, trigger, True, None, area_id=area)
        assert not hass.calls and not hass.fired


@given(
    chosen=ha_actions,
    trigger=triggers,
    error=st.sampled_from([HomeAssistantError("boom"), ga.vol.Invalid("bad")]),
)
def test_a_failing_action_is_swallowed(chosen, trigger, error):
    """A failure is logged and never returned to the panel.

    Promised in the gesture_actions module docstring and ``_async_run``.
    """
    hass = FakeHass()

    async def boom(*args, **kwargs):
        raise error

    entry = SimpleNamespace(entry_id="e1", title="Panel")
    with patch.object(ga, "_async_perform", boom):
        asyncio.run(ga._async_run(hass, entry, trigger, chosen, "u"))


@given(name=st.text(max_size=12), chosen=ha_actions)
def test_unknown_triggers_start_no_task(name, chosen):
    """Only triggers the contract defines schedule a background run.

    Promised by ``reported`` in ``async_follow_gestures``.
    """
    hass = FakeHass()
    entry = SimpleNamespace(entry_id="e1", title="Panel")
    captured = {}

    def connect(_hass, _signal, handler):
        captured["handler"] = handler
        return lambda: None

    with patch.object(ga, "async_dispatcher_connect", connect):
        ga.async_follow_gestures(hass, entry)
    captured["handler"](name, chosen, "u")
    assert bool(hass.tasks) == (name in DEFAULTS)


state_rows = st.lists(
    st.tuples(slug, st.text(min_size=1, max_size=8)),
    max_size=5,
    unique_by=lambda r: r[0],
)


@given(
    scripts=state_rows,
    autos=state_rows,
    cameras=state_rows,
    dashboards=st.lists(slug, max_size=4, unique=True),
    reuse=st.integers(0, 3),
    bound=st.sets(actions.filter(lambda a: isinstance(a, str)), max_size=6),
)
def test_menu_shape(scripts, autos, cameras, dashboards, reuse, bound):
    """The menu lists every group in order, fixed ones verbatim, with no repeats.

    Promised by ``_async_menu``: groups in MENU order, a bound target Home
    Assistant no longer has stays in its group, and Panel Assistant-run
    options say so with ``ha``.
    """
    # Some bound actions are targets Home Assistant still has: no repeats.
    bound = bound | {f"script:script.{s}" for s, _ in scripts[:reuse]}
    by_domain = {
        "script": scripts,
        "automation": autos,
        "camera": cameras,
    }

    class States:
        def async_all(self, domain):
            return [
                SimpleNamespace(entity_id=f"{domain}.{s}", name=n)
                for s, n in by_domain[domain]
            ]

    hass = SimpleNamespace(states=States())

    async def lists(_hass):
        return [{"dashboard": d, "title": d.upper()} for d in dashboards]

    with patch.object(ga, "async_list_dashboards", lists):
        menu = asyncio.run(
            ga._async_menu(hass, bound, FIXED | {f"{prefix}:" for prefix in TARGETS})
        )
    assert [g["group"] for g in menu] == [g for g, _ in MENU]
    for entry, (group, fixed) in zip(menu, MENU, strict=True):
        acts = [o["action"] for o in entry["options"]]
        assert len(acts) == len(set(acts))
        for option in entry["options"]:
            assert ("ha" in option) == runs_in_home_assistant(option["action"])
        if fixed is not None:
            assert acts == list(fixed)
        else:
            prefixes = [p for p, (g, _) in TARGETS.items() if g == group]
            for choice in bound:
                if choice.partition(":")[0] in prefixes:
                    assert choice in acts
            assert all(a.partition(":")[0] in prefixes for a in acts)
