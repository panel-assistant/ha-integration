"""Property tests for the step logic of ``panel_assistant.options_flow``.

Covers the Configure menu composition, the voice step's option merge and form
default, the steps that close by echoing the entry options, the pre-release
abort reasons and the cancellation of the onboarding wait on close. The flow
is driven through plain fake objects, with no running Home Assistant.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_DUCK_PLAYERS,
    CONF_FOLLOW_UP,
    CONF_TIMER_RING_MINUTES,
    CONF_TRANSPORT_USER_ID,
)
from custom_components.panel_assistant.local_https import CONF_LOCAL_HTTPS
from custom_components.panel_assistant.options_flow import HaPaneldOptionsFlow

STEPS = HaPaneldOptionsFlow
VOICE_OPTIONS = (CONF_DUCK_PLAYERS, CONF_FOLLOW_UP)

option_values = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8))
extra_options = st.dictionaries(
    st.text(min_size=1, max_size=8).filter(
        lambda k: k not in (*VOICE_OPTIONS, CONF_TIMER_RING_MINUTES)
    ),
    option_values,
    max_size=5,
)


def make_flow(*, options=None, data=None, health=False, source=None, **extra):
    """Build a stand-in for the flow object the unbound steps are called on."""
    coordinator = SimpleNamespace(
        data=SimpleNamespace(health=MagicMock(spec=PanelHealth) if health else None)
    )
    entry = SimpleNamespace(
        options=options or {},
        data=data or {},
        runtime_data=SimpleNamespace(coordinator=coordinator),
    )
    flow = SimpleNamespace(
        config_entry=entry,
        context={"source": source},
        async_show_menu=lambda **kw: ("menu", kw),
        async_show_form=lambda **kw: ("form", kw),
        async_create_entry=lambda **kw: ("entry", kw),
        async_abort=lambda **kw: ("abort", kw),
        _panel_report_reference=None,
        **extra,
    )
    flow._current_panel_health = lambda: HaPaneldOptionsFlow._current_panel_health(flow)
    return flow


def run(coro):
    return asyncio.run(coro)


@given(
    onboarded=st.booleans(),
    health=st.booleans(),
    user_input=st.one_of(st.none(), st.just({})),
)
def test_menu_composition(onboarded, health, user_input):
    """The menu always offers the fixed steps, ends on remove_app, lists
    onboarding first only for an unbound panel and authorize_adb only while
    the panel answers (options_flow.async_step_init)."""
    data = {CONF_TRANSPORT_USER_ID: "u"} if onboarded else {}
    flow = make_flow(data=data, health=health)
    kind, kw = run(STEPS.async_step_init(flow, user_input))
    options = kw["menu_options"]
    assert kind == "menu"
    assert len(options) == len(set(options))
    assert {"updates", "voice", "local_https", "support"} <= set(options)
    assert options[-1] == "remove_app"
    assert ("onboarding" in options) == (not onboarded)
    if not onboarded:
        assert options[0] == "onboarding"
    assert ("authorize_adb" in options) == health


@given(
    options=extra_options,
    key=st.sampled_from(VOICE_OPTIONS),
    chosen=st.fixed_dictionaries(dict.fromkeys(VOICE_OPTIONS, st.booleans())),
    minutes=st.integers(1, 60),
    initial=st.one_of(st.none(), st.booleans()),
)
def test_voice_step_merges_without_mutating(options, key, chosen, minutes, initial):
    """Submitting the voice step stores the chosen voice settings beside every
    other option and leaves the entry's own options untouched
    (options_flow.async_step_voice)."""
    options = dict(options)
    if initial is not None:
        options[key] = initial
    before = dict(options)
    # The number field answers with a float; the option keeps whole minutes.
    chosen = {**chosen, CONF_TIMER_RING_MINUTES: float(minutes)}
    flow = make_flow(options=options)
    kind, kw = run(STEPS.async_step_voice(flow, chosen))
    assert kind == "entry"
    assert kw["data"] == {**before, **chosen}
    assert options == before


@given(
    options=extra_options,
    saved=st.sampled_from(VOICE_OPTIONS),
    initial=st.one_of(st.none(), st.booleans()),
)
def test_voice_form_default_follows_saved_option(options, saved, initial):
    """The voice form defaults to the saved setting and to on when none was
    saved (options_flow.async_step_voice)."""
    options = dict(options)
    if initial is not None:
        options[saved] = initial
    flow = make_flow(options=options)
    kind, kw = run(STEPS.async_step_voice(flow, None))
    assert kind == "form"
    assert {key.schema: key.default() for key in kw["data_schema"].schema} == {
        **dict.fromkeys(VOICE_OPTIONS, True),
        CONF_TIMER_RING_MINUTES: 15,
        **({} if initial is None else {saved: initial}),
    }


@given(options=extra_options)
def test_closing_steps_echo_a_copy_of_options(options):
    """Steps that only close echo the entry options as a fresh copy, so
    saving never alters them (options_flow.async_step_owner_report and
    async_step_report_sent)."""
    for name in ("async_step_report_sent", "async_step_owner_report"):
        flow = make_flow(options=options)
        flow._panel_report_reference = None
        kind, kw = run(getattr(STEPS, name)(flow, {}))
        assert kind == "entry"
        assert kw["data"] == options
        assert kw["data"] is not options


@given(options=extra_options, user_input=st.one_of(st.none(), st.just({})))
def test_report_sent_without_ref_closes(options, user_input):
    """With no stored reference the report-sent step closes the flow instead
    of showing an empty form (options_flow.async_step_report_sent)."""
    flow = make_flow(options=options)
    kind, kw = run(STEPS.async_step_report_sent(flow, user_input))
    assert kind == "entry"
    assert kw["data"] == options


@given(
    state=st.text(min_size=1, max_size=8),
    running_prerelease=st.booleans(),
    url=st.text(max_size=12),
)
def test_updates_abort_reason(state, running_prerelease, url):
    """The updates step aborts with store_prerelease_<state>, switching to the
    running-prerelease reason only when the store setting is off and a
    prerelease is running (options_flow.async_step_updates)."""
    flow = make_flow()
    flow.hass = object()
    with (
        patch(
            "custom_components.panel_assistant.options_flow.store_prerelease",
            return_value={"state": state, "url": url},
        ),
        patch(
            "custom_components.panel_assistant.options_flow.prereleases_allowed",
            return_value=running_prerelease,
        ),
    ):
        kind, kw = run(STEPS.async_step_updates(flow, None))
    expected = f"store_prerelease_{state}"
    if state == "off" and running_prerelease:
        expected = "store_prerelease_off_running_prerelease"
    assert kind == "abort"
    assert kw["reason"] == expected
    assert kw["description_placeholders"] == {"store_url": url}


@given(
    options=extra_options,
    use_ssl=st.booleans(),
    initial=st.booleans(),
    wanted=st.booleans(),
)
def test_local_https_step_aborts_on_core_ssl_and_preserves_entry_options(
    options, use_ssl, initial, wanted
):
    """Core SSL aborts the step; saving echoes a fresh copy of entry options
    (options_flow.async_step_local_https)."""
    before = dict(options)
    flow = make_flow(options=options)
    flow.hass = SimpleNamespace(
        config=SimpleNamespace(api=SimpleNamespace(use_ssl=use_ssl))
    )

    async def _get(_hass):
        return initial

    async def _set(_hass, _enabled):
        return None

    with (
        patch(
            "custom_components.panel_assistant.options_flow.async_local_https_enabled",
            _get,
        ),
        patch(
            "custom_components.panel_assistant.options_flow.async_set_local_https_enabled",
            _set,
        ),
    ):
        if use_ssl:
            kind, kw = run(STEPS.async_step_local_https(flow, None))
            assert kind == "abort"
            assert kw["reason"] == "local_https_core_ssl"
        else:
            kind, kw = run(STEPS.async_step_local_https(flow, None))
            assert kind == "form"
            assert {key.schema: key.default() for key in kw["data_schema"].schema} == {
                CONF_LOCAL_HTTPS: initial
            }
            kind, kw = run(
                STEPS.async_step_local_https(flow, {CONF_LOCAL_HTTPS: wanted})
            )
            assert kind == "entry"
            assert kw["data"] == before
            assert kw["data"] is not options
            assert options == before


@given(done=st.booleans(), has_waiter=st.booleans())
def test_async_remove_cancels_only_a_live_wait(done, has_waiter):
    """Closing the dialog cancels the onboarding wait only while it is still
    running (options_flow.async_remove)."""
    waiter = MagicMock()
    waiter.done.return_value = done
    flow = SimpleNamespace(_onboarding_waiter=waiter if has_waiter else None)
    STEPS.async_remove(flow)
    assert waiter.cancel.called == (has_waiter and not done)
