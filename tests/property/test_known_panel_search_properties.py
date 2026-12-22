"""Property tests for the scheduling rules of ``panel_assistant.known_panel_search``.

Covers when the background search is armed (delay counted from Core start,
refusals that change nothing, one timer at a time), what ``stop`` clears, how the
owner's stored choice is read and saved, when an unloading entry stops the
search, and how the search's own flows are marked. Home Assistant is replaced by
plain fakes; nothing is scheduled for real.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import ConfigEntryState
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import known_panel_search as kps
from custom_components.panel_assistant.const import DOMAIN

from ..patch_bindings import patch_everywhere

MOD = "custom_components.panel_assistant.known_panel_search"
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _search(**state) -> kps.KnownPanelSearch:
    with patch(f"{MOD}.Store"):
        search = kps.KnownPanelSearch(MagicMock())
    for name, value in state.items():
        setattr(search, name, value)
    return search


def _arm(search: kps.KnownPanelSearch, now: datetime):
    """Arm with a fake clock; return the mocked scheduler."""
    with (
        patch(f"{MOD}.dt_util.utcnow", return_value=now),
        patch(f"{MOD}.async_call_later") as later,
    ):
        later.return_value = MagicMock()
        search.arm()
    return later


@given(elapsed=st.integers(0, 3 * kps.START_DELAY))
def test_arm_counts_the_delay_from_core_start(elapsed: int) -> None:
    """The wait is START_DELAY from Core start, never negative (arm docstring)."""
    search = _search(_chosen=True, _started_at=T0)
    later = _arm(search, T0 + timedelta(seconds=elapsed))
    later.assert_called_once()
    delay = later.call_args.args[1]
    assert delay == max(0, kps.START_DELAY - elapsed)
    assert 0 <= delay <= kps.START_DELAY
    assert search._timer is later.return_value


@given(
    chosen=st.booleans() | st.none(),
    done=st.booleans(),
    stopping=st.booleans(),
    started=st.booleans(),
    timer=st.booleans(),
    task=st.booleans(),
)
def test_arm_schedules_only_when_nothing_blocks_it(
    chosen, done, stopping, started, timer, task
) -> None:
    """Arm does nothing if disabled, done, stopping, unstarted, or already pending."""
    t, k = object(), object()
    search = _search(
        _chosen=chosen,
        _done=done,
        _stopping=stopping,
        _started_at=T0 if started else None,
        _timer=t if timer else None,
        _task=k if task else None,
    )
    later = _arm(search, T0)
    free = search.enabled and started and not (done or stopping or timer or task)
    assert later.called == free
    if not free:
        assert search._timer is (t if timer else None)
        assert search._task is (k if task else None)
        assert search._done == done


@given(st.integers(0, 5))
def test_arm_is_idempotent(extra_calls: int) -> None:
    """Repeated arm calls leave exactly one timer scheduled (arm docstring)."""
    search = _search(_chosen=True, _started_at=T0)
    later = _arm(search, T0)
    for _ in range(extra_calls):
        again = _arm(search, T0)
        assert not again.called
    later.assert_called_once()


@given(has_timer=st.booleans(), has_task=st.booleans(), stops=st.integers(1, 4))
def test_stop_cancels_everything_and_allows_arming_again(
    has_timer, has_task, stops
) -> None:
    """Stop cancels the wait and the search; a later arm may schedule again."""
    timer, task = MagicMock(), MagicMock()
    search = _search(
        _chosen=True,
        _started_at=T0,
        _timer=timer if has_timer else None,
        _task=task if has_task else None,
        _busy_since=T0,
    )
    for _ in range(stops):
        search.stop()
    assert search._turn == stops
    assert search._timer is None and search._task is None
    assert search._busy_since is None
    assert timer.call_count == (1 if has_timer else 0)
    assert task.cancel.call_count == (1 if has_task else 0)
    assert _arm(search, T0).call_count == 1


@given(
    stored=st.one_of(
        st.none(),
        st.booleans(),
        st.integers(),
        st.text(),
        st.dictionaries(
            st.sampled_from(["enabled", "other"]),
            st.one_of(st.booleans(), st.integers(), st.text(), st.none()),
        ),
    )
)
def test_load_takes_only_a_stored_boolean_choice(stored) -> None:
    """Only a stored boolean 'enabled' counts as the owner's choice; else default."""
    search = _search()
    search._store.async_load = AsyncMock(return_value=stored)
    with patch(f"{MOD}.async_at_started"):
        asyncio.run(search.async_load())
    valid = isinstance(stored, dict) and isinstance(stored.get("enabled"), bool)
    expected = stored["enabled"] if valid else kps.DEFAULT_ENABLED
    assert search.enabled is expected
    assert (search._chosen is not None) == valid


@given(first=st.booleans(), second=st.booleans())
def test_set_enabled_saves_and_applies_the_choice(first, second) -> None:
    """The saved choice is what 'enabled' reports; off leaves nothing scheduled."""
    search = _search(_started_at=T0)
    search._store.async_save = AsyncMock()
    with (
        patch(f"{MOD}.dt_util.utcnow", return_value=T0),
        patch(f"{MOD}.async_call_later") as later,
        patch_everywhere(
            "custom_components.panel_assistant.transport_sessions.async_sidebar_changed"
        ),
    ):
        later.return_value = MagicMock()
        for value in (first, second):
            asyncio.run(search.async_set_enabled(value))
            assert search.enabled is value
            search._store.async_save.assert_awaited_with({"enabled": value})
            assert (search._timer is not None) == value


@given(
    states=st.lists(
        st.tuples(st.sampled_from(list(ConfigEntryState)), st.booleans()),
        max_size=6,
    )
)
def test_entry_unloaded_stops_only_without_another_loaded_entry(states) -> None:
    """Stop once no other panel entry is loaded (entry_unloaded docstring)."""
    entries = [
        SimpleNamespace(state=state, entry_id=f"e{i}")
        for i, (state, _) in enumerate(states)
    ]
    entries.append(SimpleNamespace(state=ConfigEntryState.LOADED, entry_id="going"))
    search = _search(_chosen=True)
    search._hass.config_entries.async_entries.return_value = entries
    search.entry_unloaded("going")
    others_loaded = any(state is ConfigEntryState.LOADED for state, _ in states)
    assert search._turn == (0 if others_loaded else 1)


@given(
    value=st.one_of(st.none(), st.integers(), st.text(), st.just(object())),
    present=st.booleans(),
)
def test_get_search_returns_only_a_search_instance(value, present) -> None:
    """Only a KnownPanelSearch stored by Panel Assistant is returned, else None."""
    data = {DOMAIN: {kps.DATA_KNOWN_PANEL_SEARCH: value}} if present else {}
    hass = SimpleNamespace(data=data)
    assert kps.async_get_known_panel_search(hass) is None
    real = _search()
    hass.data = {DOMAIN: {kps.DATA_KNOWN_PANEL_SEARCH: real}}
    assert kps.async_get_known_panel_search(hass) is real


def test_context_marks_the_search_flows_as_discovery() -> None:
    """The flow context is an integration discovery marked as this search's own."""
    context = kps._context()
    assert context["source"] == "integration_discovery"
    assert context[kps._MARK] is True
