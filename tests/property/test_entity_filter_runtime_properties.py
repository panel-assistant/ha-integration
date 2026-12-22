"""Properties of the entity filter runtime in ``entity_filter_runtime.py``.

Covers the plain-value surface of ``EntityFilterRuntime`` against a fake hass:
which entries the runtime selects, the three read-only entry predicates
(``enrollment_configured``, ``enrollment_active``, ``consumption_selected``),
the refusals of ``async_select_filter_runtime`` leaving state unchanged, and the
settings helpers ``_settings_enabled`` and ``_settings_refused``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_runtime import (
    EntityFilterRuntime,
    _Entry,
    async_select_filter_runtime,
)
from custom_components.panel_assistant.runtime import DATA_FILTER_RUNTIME
from custom_components.panel_assistant.transport_sessions import CommandOutcome

_IDS = st.sampled_from(["a", "b", "c", "d", "e"])
_ID_SETS = st.frozensets(_IDS)


def _make(entries=None, **kwargs):
    """Build a runtime on a fake hass; ``entries`` maps entry id to its entry."""
    registry = dict(entries or {})
    hass = SimpleNamespace(
        data={DOMAIN: {}},
        bus=SimpleNamespace(async_listen_once=lambda *_a: lambda: None),
        config_entries=SimpleNamespace(async_get_entry=registry.get),
    )
    owner = EntityFilterRuntime(hass, **kwargs)
    hass.data[DOMAIN][DATA_FILTER_RUNTIME] = owner
    return hass, owner, registry


def _attach_fake(owner, registry, entry_id):
    entry = SimpleNamespace(entry_id=entry_id, domain=DOMAIN)
    registry[entry_id] = entry
    owner._entries[entry_id] = _Entry(entry, None, lambda: None)  # type: ignore[arg-type]


@given(_ID_SETS, st.booleans(), st.one_of(st.none(), _ID_SETS), _IDS)
def test_selection_rule(enrolled, enabled, selected, entry_id) -> None:
    """An enrolled entry is always selected; others follow the explicit
    selection when one was made, else the enabled flag (``_selects``)."""
    _hass, owner, _ = _make(enabled=enabled, enrolled=enrolled)
    owner._selected = selected
    expected = entry_id in enrolled or (
        enabled if selected is None else entry_id in selected
    )
    assert owner._selects(entry_id) is expected
    if entry_id in enrolled:
        assert owner._selects(entry_id) is True


@given(_ID_SETS, _IDS)
def test_enrollment_configured_is_durable_membership(enrolled, entry_id) -> None:
    """The durable household selection ignores attachment and stop state
    (``enrollment_configured`` docstring)."""
    _hass, owner, _ = _make(enrolled=enrolled)
    assert owner.enrollment_configured(entry_id) is (entry_id in enrolled)
    owner._stopped = True
    assert owner.enrollment_configured(entry_id) is (entry_id in enrolled)


@given(
    _ID_SETS,
    st.one_of(st.none(), _ID_SETS),
    _ID_SETS,
    st.booleans(),
    _IDS,
)
def test_active_predicates_need_a_current_owner(
    enrolled, selected, attached, stopped, entry_id
) -> None:
    """Native filtering and render evidence are granted only to an attached,
    current entry; stopping revokes both, and active enrollment implies
    consumption selection (``enrollment_active``, ``consumption_selected``)."""
    _hass, owner, registry = _make(enrolled=enrolled)
    owner._selected = selected
    for other in attached:
        _attach_fake(owner, registry, other)
    owner._stopped = stopped
    active = owner.enrollment_active(entry_id)
    consumed = owner.consumption_selected(entry_id)
    live = entry_id in attached and not stopped
    assert active is (live and entry_id in enrolled and owner._selects(entry_id))
    explicit = entry_id in enrolled or (selected is not None and entry_id in selected)
    assert consumed is (live and explicit and owner._selects(entry_id))
    if active:
        assert consumed
    if stopped or entry_id not in attached:
        assert not active
        assert not consumed


@given(_ID_SETS, st.sampled_from(["other_domain", "missing"]))
def test_select_refusal_leaves_state_unchanged(valid, kind) -> None:
    """An unknown or foreign entry id is refused with ValueError
    and changes no selection (``async_select_filter_runtime``)."""
    _hass, owner, registry = _make(enabled=False)
    for entry_id in valid:
        registry[entry_id] = SimpleNamespace(entry_id=entry_id, domain=DOMAIN)
    if kind == "other_domain":
        registry["zz"] = SimpleNamespace(entry_id="zz", domain="elsewhere")
        bad = "zz"
    else:
        bad = "nope"
    with pytest.raises(ValueError):
        async_select_filter_runtime(_hass, entry_ids=frozenset(valid | {bad}))
    assert owner._selected is None
    assert owner._entries == {}


@given(_ID_SETS)
def test_select_on_stopped_or_missing_runtime_refused(entry_ids) -> None:
    """A stopped or absent runtime refuses selection with RuntimeError and
    keeps its previous selection (``async_select_filter_runtime``)."""
    hass, owner, _ = _make()
    owner._stopped = True
    owner._selected = frozenset({"a"})
    with pytest.raises(RuntimeError):
        async_select_filter_runtime(hass, entry_ids=entry_ids)
    assert owner._selected == frozenset({"a"})
    hass.data[DOMAIN].pop(DATA_FILTER_RUNTIME)
    with pytest.raises(RuntimeError):
        async_select_filter_runtime(hass, entry_ids=entry_ids)


_STATUSES = ["saved", "saved-apply-pending", "no-op"]


def _result(status="saved", ok=True, learning=True, outcome="applied"):
    return CommandOutcome(
        outcome,
        None,
        {
            "ok": ok,
            "status": status,
            "settings": {"dashboard_entity_learning": learning},
        },
    )


@given(st.sampled_from(_STATUSES), st.dictionaries(st.text(max_size=5), st.integers()))
def test_settings_enabled_accepts_complete_success(status, extra) -> None:
    """A fully applied, ok, saved result with learning on counts as enabled,
    whatever extra settings accompany it (``_settings_enabled``)."""
    outcome = _result(status)
    outcome.result["settings"].update(extra)
    outcome.result["settings"]["dashboard_entity_learning"] = True
    assert EntityFilterRuntime._settings_enabled(outcome) is True


@given(
    st.sampled_from(
        [
            {"outcome": "refused"},
            {"outcome": "failed"},
            {"ok": False},
            {"ok": 1},
            {"ok": None},
            {"status": "error"},
            {"status": "Saved"},
            {"status": None},
            {"status": 3},
            {"learning": False},
            {"learning": 1},
            {"learning": None},
        ]
    )
)
def test_settings_enabled_rejects_any_single_deviation(deviation) -> None:
    """Any one deviation from a clean applied result (outcome, ok, status or
    learning flag) means the mode is not enabled (``_settings_enabled``)."""
    assert EntityFilterRuntime._settings_enabled(_result(**deviation)) is False


@given(
    st.one_of(
        st.none(),
        st.text(max_size=5),
        st.lists(st.integers(), max_size=3),
        st.dictionaries(
            st.sampled_from(["ok", "status", "settings"]),
            st.one_of(st.none(), st.booleans(), st.text(max_size=5), st.just({})),
        ),
    )
)
def test_settings_enabled_total_on_arbitrary_results(result) -> None:
    """Malformed panel results never raise and never read as enabled unless
    they hold the full success shape (``_settings_enabled``)."""
    for outcome in ("applied", "refused"):
        assert (
            EntityFilterRuntime._settings_enabled(CommandOutcome(outcome, None, result))
            is False
        )


@given(st.text(max_size=20))
def test_settings_refused_shape(reason) -> None:
    """A refusal is a refused ``invalid_value`` outcome carrying the reason and
    no payload (``_settings_refused``, relayed to the browser)."""
    outcome, payload = EntityFilterRuntime._settings_refused(reason)
    assert payload is None
    assert outcome.outcome == "refused"
    assert outcome.code == "invalid_value"
    assert outcome.result == {"reason": reason}
