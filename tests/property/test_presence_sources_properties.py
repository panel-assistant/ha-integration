"""Property tests for the pure helpers in ``panel_assistant.presence_sources``.

Covers the light body and its digest, entity friendly-name and device-class
normalisation, the history window, the recorder history reader (with the
recorder query replaced by a fake), entity id validation, area resolution and
the light membership filter.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import voluptuous as vol
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import device_areas
from custom_components.panel_assistant import presence_evidence as pe
from custom_components.panel_assistant import presence_sources as ps

text = st.text(max_size=40)
json_leaf = st.one_of(
    st.none(), st.booleans(), st.integers(-(2**31), 2**31), st.text(max_size=12)
)
area_st = st.none() | st.dictionaries(
    st.sampled_from(["id", "name"]), st.text(max_size=12), max_size=2
)
light_rows = st.lists(
    st.dictionaries(st.sampled_from(["id", "name", "area"]), json_leaf, max_size=3),
    max_size=4,
)
names = st.lists(st.text(max_size=10), max_size=4)
failures = st.none() | st.sampled_from([ps.FAILURE_TRANSPORT, ps.FAILURE_LIMIT])


@given(
    area=area_st,
    mode=st.sampled_from(["area", "chosen"]),
    lights=light_rows,
    missing=names,
    failure=failures,
)
def test_light_body_digest_covers_the_body_and_survives_the_wire(
    area, mode, lights, missing, failure
) -> None:
    """The digest is 32 hex over the body and the panel can re-derive it.

    Promised by ``light_body`` ("One panel's lights result as sent, with its
    digest") and the pinned-fixture round trip in the light sources tests.
    """
    body = ps.light_body(area, mode, lights, missing, failure)
    assert re.fullmatch(r"[0-9a-f]{32}", body["digest"])
    rest = {k: v for k, v in body.items() if k != "digest"}
    assert set(rest) == {"area", "mode", "lights", "missing", "failure"}
    assert ps.light_body(**rest)["digest"] == body["digest"]
    other = ps.light_body(area, mode, lights, [*missing, "x"], failure)
    assert other["digest"] != body["digest"]


@given(lights=light_rows)
def test_digest_ignores_key_order(lights) -> None:
    """The digest hashes sorted keys, so insertion order never changes it.

    Promised by ``_digest`` (``sort_keys=True``): equal bodies must agree.
    """
    body = {"b": lights, "a": 1, "c": {"y": 1, "x": 2}}
    reordered = {"c": {"x": 2, "y": 1}, "a": 1, "b": lights}
    assert ps._digest(body) == ps._digest(reordered)


@given(
    raw=st.one_of(
        text,
        st.text(min_size=250, max_size=300),
        st.none(),
        st.integers(),
        st.lists(st.text()),
    )
)
def test_name_is_clean_bounded_and_never_empty(raw) -> None:
    """A name has no control characters, fits the limit and falls back to the id.

    Promised by ``_name`` and ``MAX_NAME_LENGTH``.
    """
    state = SimpleNamespace(
        entity_id="binary_sensor.x", attributes={"friendly_name": raw}
    )
    name = ps._name(state)
    assert name
    assert len(name) <= ps.MAX_NAME_LENGTH
    assert not ps._CONTROL.search(name)
    if not isinstance(raw, str):
        assert name == state.entity_id


@given(raw=st.one_of(text, st.none(), st.integers()))
def test_device_class_is_lowercase_stripped_and_idempotent(raw) -> None:
    """The device class is trimmed and lower-cased, and non-text means none.

    Promised by ``_device_class`` and ``PRESENCE_CLASSES`` matching.
    """
    state = SimpleNamespace(attributes={"device_class": raw})
    result = ps._device_class(state)
    if not isinstance(raw, str):
        assert result == ""
        return
    assert result == result.strip()
    assert result == result.lower()
    again = ps._device_class(SimpleNamespace(attributes={"device_class": result}))
    assert again == result


@given(
    now=st.datetimes(
        min_value=datetime(2001, 1, 1),
        max_value=datetime(2100, 1, 1),
        timezones=st.just(UTC),
    )
)
def test_window_is_seven_days_ending_on_a_minute_boundary(now) -> None:
    """The window ends at the current minute and spans the history window.

    Promised by ``_window``: "The 7 days ending at the current minute".
    """
    start, end = ps._window(now)
    now_ms = int(now.timestamp() * 1000)
    assert end % pe.MINUTE_MS == 0
    assert end <= now_ms < end + pe.MINUTE_MS
    assert end - start == pe.HISTORY_WINDOW_MS == 7 * 24 * 60 * 60 * 1000


_ENTITY = st.from_regex(r"sensor\.[a-z0-9_]{1,12}", fullmatch=True)
_row = st.fixed_dictionaries(
    {"s": st.text(max_size=8), "lu": st.floats(1.0, 2e9, allow_nan=False)},
    optional={"lc": st.floats(1.0, 2e9, allow_nan=False)},
)


@given(
    data=st.dictionaries(_ENTITY, st.lists(_row, max_size=5), min_size=1, max_size=4),
    extra=st.lists(_ENTITY, max_size=2),
)
def test_changes_reports_every_requested_entity_in_order(data, extra) -> None:
    """Each requested entity gets its rows as ``(at_ms, state)``, last-changed first.

    Promised by ``_changes``: "Each entity's state changes in the window, as
    ``(at_ms, state)``".
    """
    ids = list(dict.fromkeys([*data, *extra]))
    with patch(
        "homeassistant.components.recorder.history.get_significant_states",
        return_value=data,
    ):
        out = ps._changes(None, ids, 0, 1)
    assert list(out) == ids
    for entity_id in ids:
        rows = data.get(entity_id, [])
        assert out[entity_id] == [
            (int(float(r.get("lc") or r["lu"]) * 1000), str(r["s"])) for r in rows
        ]
        assert all(isinstance(at, int) for at, _ in out[entity_id])


@given(
    sizes=st.lists(st.integers(0, 6), min_size=1, max_size=4), limit=st.integers(0, 12)
)
@settings(max_examples=30)
def test_changes_refuses_more_rows_than_one_read_may_carry(sizes, limit) -> None:
    """Over ``MAX_HISTORY_ROWS`` total rows raises, at or under it does not.

    Promised by ``_HistoryLimitError`` ("More recorder rows than one read may
    carry") and ``MAX_HISTORY_ROWS``.
    """
    ids = [f"sensor.s{i}" for i in range(len(sizes))]
    raw = {i: [{"s": "on", "lu": 5.0}] * n for i, n in zip(ids, sizes, strict=True)}
    with (
        patch(
            "homeassistant.components.recorder.history.get_significant_states",
            return_value=raw,
        ),
        patch.object(ps, "MAX_HISTORY_ROWS", limit),
    ):
        if sum(sizes) > limit:
            with pytest.raises(ps._HistoryLimitError):
                ps._changes(None, ids, 0, 1)
        else:
            assert len(ps._changes(None, ids, 0, 1)) == len(ids)


@given(value=st.one_of(text, st.integers(), st.none()))
def test_valid_entity_accepts_only_whole_matches_and_returns_them(value) -> None:
    """A value passes only if the whole string matches the pattern, unchanged.

    Promised by ``_valid_entity`` and the ``_SENSOR_ID`` / ``_REGISTRY_ID`` patterns.
    """
    for pattern in (ps._SENSOR_ID, ps._REGISTRY_ID):
        ok = isinstance(value, str) and pattern.fullmatch(value) is not None
        if ok:
            assert ps._valid_entity(value, pattern) == value
        else:
            with pytest.raises(vol.Invalid):
                ps._valid_entity(value, pattern)


@given(
    suffix=st.from_regex(r"[a-z0-9_]{1,10}", fullmatch=True),
    tail=st.sampled_from(["\n", " ", "A", ".", "-", "/"]),
)
def test_valid_entity_refuses_a_good_id_with_a_stray_tail(suffix, tail) -> None:
    """A sensor id with a trailing newline or other stray character is refused.

    Promised by ``_SENSOR_ID`` as the only accepted shape.
    """
    good = f"sensor.{suffix}"
    assert ps._valid_entity(good, ps._SENSOR_ID) == good
    with pytest.raises(vol.Invalid):
        ps._valid_entity(good + tail, ps._SENSOR_ID)


_ids = st.none() | st.text(alphabet="abc", min_size=1, max_size=3)


@given(entity_area=_ids, device_id=_ids, device_area=_ids, known=st.booleans())
def test_area_of_prefers_the_entity_area_then_the_device_area(
    entity_area, device_id, device_area, known
) -> None:
    """An entity's Area wins, else its device's, else none.

    Promised by ``entity_area_id`` ("an entity's area, else its device's area").
    The device's own area stands in for Core's effective area here.
    """
    devices = SimpleNamespace(
        async_get=lambda i: SimpleNamespace(area_id=device_area) if known else None
    )
    entry = SimpleNamespace(area_id=entity_area, device_id=device_id)
    with (
        patch.object(device_areas.dr, "async_get", lambda _hass: devices),
        patch.object(device_areas, "_EFFECTIVE_AREA_ID", None),
    ):
        result = device_areas.entity_area_id(None, entry)
        assert device_areas.entity_area_id(None, None) is None
    if entity_area:
        assert result == entity_area
    elif device_id and known:
        assert result == device_area
    else:
        assert result is None


@given(
    area_id=_ids,
    names=st.dictionaries(
        st.text(alphabet="abc", min_size=1, max_size=3), st.text(min_size=1, max_size=5)
    ),
)
def test_area_name_falls_back_to_the_id_then_empty(area_id, names) -> None:
    """A known Area gives its name, an unknown id itself, no id the empty string.

    Promised by ``_area_name``.
    """
    areas = SimpleNamespace(
        async_get_area=lambda i: SimpleNamespace(name=names[i]) if i in names else None
    )
    result = ps._area_name(areas, area_id)
    if not area_id:
        assert result == ""
    elif area_id in names:
        assert result == names[area_id]
    else:
        assert result == area_id


_STATES = ["on", "off", "unavailable", "unknown"]


def _event(entity_id, old, new):
    mk = lambda s: None if s is None else SimpleNamespace(state=s)  # noqa: E731
    return {"entity_id": entity_id, "old_state": mk(old), "new_state": mk(new)}


@given(old=st.sampled_from([None, *_STATES]), new=st.sampled_from([None, *_STATES]))
def test_light_membership_changes_only_when_availability_does(old, new) -> None:
    """A light flip between on and off is no membership change; appearing is one.

    Promised by ``_light_membership_changed`` ("appeared, went away, or became
    available or unavailable"); other domains never count.
    """
    changed = ps._light_membership_changed(_event("light.a", old, new))
    assert changed == (
        old is None or new is None or (old in ("on", "off")) != (new in ("on", "off"))
    )
    if old in ("on", "off") and new in ("on", "off"):
        assert not changed
    assert not ps._light_membership_changed(_event("switch.a", old, new))
