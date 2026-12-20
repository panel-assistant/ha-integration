"""Property tests for the pure parts of ``panel_assistant.diagnostics``.

Covers ``hide_panel_identifiers`` (shape, hiding, idempotence, pass-through)
with plain fake entries and coordinators.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import diagnostics as diag
from custom_components.panel_assistant.const import DOMAIN

REDACTED = "**REDACTED**"
alnum = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789:-", min_size=1, max_size=30
)
long_ids = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=12, max_size=30
)


class _Snapshot(diag.PanelSnapshot):
    """A PanelSnapshot carrying only a health dict and no status."""

    def __init__(self, health: dict[str, Any]) -> None:
        object.__setattr__(self, "health", SimpleNamespace(as_dict=lambda: health))
        object.__setattr__(self, "status", None)


def _hass(entry: Any) -> Any:
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda _id: entry)
    )


def _entry(unique_id: str | None, health: dict[str, Any] | None = None) -> Any:
    runtime = None
    if health is not None:
        coordinator = SimpleNamespace(data=_Snapshot(health))
        runtime = SimpleNamespace(coordinator=coordinator)
    return SimpleNamespace(
        domain=DOMAIN, unique_id=unique_id, runtime_data=runtime, data={}
    )


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=40),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=15,
)


def _walk_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shape(v) for v in value]
    return None


@given(data=json_values, entry_id=st.none() | st.text(max_size=5))
def test_unknown_entry_returns_data_unchanged(data, entry_id):
    """No matching entry means the data comes back as is.

    Promised by ``hide_panel_identifiers`` (entry None or wrong domain returns data).
    """
    assert diag.hide_panel_identifiers(_hass(None), entry_id, data) is data
    other = SimpleNamespace(domain="other", unique_id="x" * 20)
    assert diag.hide_panel_identifiers(_hass(other), "id", data) is data


@given(ident=long_ids, pieces=st.lists(st.text(max_size=10), min_size=1, max_size=4))
def test_long_identifier_hidden_inside_any_text(ident, pieces):
    """A long identifier never survives inside text, at any depth.

    Promised by ``hide_panel_identifiers`` and ``_MIN_IDENTIFIER_IN_TEXT``.
    """
    text = ident.join(pieces)
    data = {"a": [text, {"b": (text,)}], "c": text}
    out = diag.hide_panel_identifiers(_hass(_entry(ident)), "id", data)
    for string in _walk_strings(out):
        assert ident not in string


@given(ident=alnum, noise=st.text(max_size=10))
def test_identifier_whole_value_hidden_but_keys_kept(ident, noise):
    """A value equal to an identifier is hidden; keys and shape never change.

    Promised by ``hide_panel_identifiers`` ("Keys are never changed").
    """
    data = {ident: ident, "n ": [ident, noise], "t ": (ident,)}
    out = diag.hide_panel_identifiers(_hass(_entry(ident)), "id", data)
    assert out[ident] == REDACTED
    assert out["n "][0] == REDACTED
    assert out["t "] == [REDACTED]
    assert set(out) == set(data)


@given(data=json_values, ident=long_ids)
def test_hiding_keeps_shape_and_is_idempotent(data, ident):
    """Hiding preserves nesting and keys, and hiding twice equals hiding once.

    Promised by ``hide_panel_identifiers`` ("the report keeps its shape").
    """
    hass = _hass(_entry(ident))
    once = diag.hide_panel_identifiers(hass, "id", data)
    assert _shape(once) == _shape(data)
    assert diag.hide_panel_identifiers(hass, "id", once) == once


@given(
    health=st.fixed_dictionaries(
        {
            "panel_id": long_ids,
            "discovery_id": long_ids,
            "legacy_discovery_id": long_ids,
            "adb_serial": long_ids,
        }
    )
)
def test_health_identifiers_are_hidden(health):
    """Every identifier in the cached health is hidden in report text.

    Promised by ``hide_panel_identifiers`` and ``_HEALTH_KEYS_TO_REDACT``.
    """
    entry = _entry(None, health)
    data = [f"x {v} y" for v in health.values()]
    out = diag.hide_panel_identifiers(_hass(entry), "id", data)
    for string in out:
        assert not any(v in string for v in health.values())
