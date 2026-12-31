"""Properties of the unfiltered-dashboard Repair rules.

Covers ``repairs_entity_hold``: the per-panel issue id, the "released from an
entity hold" test on a panel status, and the reconcile step that logs a release,
raises the Repair only once the dashboard has stayed unfiltered for
``UNFILTERED_REPAIR_AFTER``, and clears it when the hold ends. The reconcile step
runs against plain fakes for Home Assistant and the issue registry.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_entity_hold as mod
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.status import PanelStatus

from ..patch_bindings import patch_everywhere

ENTRY_IDS = st.text(min_size=1, max_size=40)
HOLD_STATES = st.one_of(
    st.none(),
    st.sampled_from(["released", "learning", "holding", "", "Released"]),
    st.text(max_size=10),
)
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _status(renderer: dict | None) -> PanelStatus:
    return PanelStatus(warning_count=0, capability_count=0, renderer=renderer)


def _run(
    entry_id: str,
    statuses: list[tuple[timedelta, dict | None]],
    registered: bool = True,
):
    """Reconcile at each offset from T0; return (hass, ir mock)."""
    entry = SimpleNamespace(entry_id=entry_id)
    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(
            async_get_entry=lambda _id: (
                entry if registered else SimpleNamespace(entry_id=entry_id)
            )
        ),
    )
    ir_mock = MagicMock()
    with (
        patch.object(mod, "ir", ir_mock),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name",
            return_value="p",
        ),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.sidebar_url",
            return_value="/x",
        ),
    ):
        for offset, renderer in statuses:
            with patch.object(mod.dt_util, "utcnow", return_value=T0 + offset):
                mod.async_reconcile_entity_hold_issue(hass, entry, _status(renderer))
    return hass, ir_mock


@given(a=ENTRY_IDS, b=ENTRY_IDS)
def test_issue_id_is_one_per_entry(a: str, b: str) -> None:
    """The issue id is unique per configured panel (dashboard_unfiltered_issue_id)."""
    assert (
        mod.dashboard_unfiltered_issue_id(a) == mod.dashboard_unfiltered_issue_id(b)
    ) == (a == b)
    assert a in mod.dashboard_unfiltered_issue_id(a)


@given(state=HOLD_STATES, extra=st.dictionaries(st.text(max_size=8), st.integers()))
def test_released_only_for_released_state(state, extra) -> None:
    """Released means the renderer reports entity_hold_state == 'released'."""
    renderer = dict(extra)
    renderer.pop("entity_hold_state", None)
    if state is not None:
        renderer["entity_hold_state"] = state
    assert mod.dashboard_released_unfiltered(_status(renderer)) == (state == "released")


def test_released_false_without_status_or_renderer() -> None:
    """No status or no renderer report is never a release ."""
    assert mod.dashboard_released_unfiltered(None) is False
    assert mod.dashboard_released_unfiltered(_status(None)) is False


RELEASED = {"entity_hold_state": "released"}


@settings(max_examples=40)
@given(
    entry_id=ENTRY_IDS,
    first=st.integers(0, 3 * 3600),
    gap=st.one_of(
        st.integers(0, 3 * 3600),
        st.integers(1795, 1805),
    ),
)
def test_repair_raised_only_after_time_limit(entry_id, first, gap) -> None:
    """Repair appears only once unfiltered for UNFILTERED_REPAIR_AFTER ."""
    t1 = timedelta(seconds=first)
    t2 = t1 + timedelta(seconds=gap)
    _, ir_mock = _run(entry_id, [(t1, RELEASED), (t2, RELEASED)])
    raised = ir_mock.async_create_issue.called
    assert raised == (timedelta(seconds=gap) >= mod.UNFILTERED_REPAIR_AFTER)
    if raised:
        args = ir_mock.async_create_issue.call_args
        assert args.args[2] == mod.dashboard_unfiltered_issue_id(entry_id)
        assert args.kwargs["data"] == {"entry_id": entry_id}


@settings(max_examples=40)
@given(
    entry_id=ENTRY_IDS,
    state=HOLD_STATES,
    gap=st.integers(0, 3 * 3600),
)
def test_hold_end_clears_issue_and_timer(entry_id, state, gap) -> None:
    """A status that is not released clears the issue and restarts the clock."""
    if state == "released":
        state = "learning"
    end = {"entity_hold_state": state} if state is not None else {}
    hass, ir_mock = _run(
        entry_id,
        [(timedelta(0), RELEASED), (timedelta(seconds=gap), end)],
    )
    ir_mock.async_delete_issue.assert_called_once_with(
        hass, DOMAIN, mod.dashboard_unfiltered_issue_id(entry_id)
    )
    assert entry_id not in hass.data[DOMAIN][mod.DATA_UNFILTERED_SINCE]
    ir_mock.async_create_issue.assert_not_called()


@settings(max_examples=40)
@given(entry_id=ENTRY_IDS, offset=st.integers(0, 10**6), released=st.booleans())
def test_unregistered_entry_changes_nothing(entry_id, offset, released) -> None:
    """A refresh for an entry no longer registered changes nothing."""
    renderer = RELEASED if released else None
    hass, ir_mock = _run(
        entry_id, [(timedelta(seconds=offset), renderer)], registered=False
    )
    assert ir_mock.mock_calls == []
    assert hass.data == {}
