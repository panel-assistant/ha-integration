"""Property tests for the pure wire rules in ``panel_assistant.presence_protocol``.

Covers the lenient presence and lights offer readers (``presence_offer``,
``lights_offer``) and the websocket command schemas (``PRESENCE_SCHEMA``,
``LIGHTS_SCHEMA``, ``HA_READ_SCHEMA``): session tokens, bounded integers and
bounded entity lists.
"""

from __future__ import annotations

import re

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.presence_protocol import (
    HA_READ_KINDS,
    HA_READ_SCHEMA,
    LIGHTS_SCHEMA,
    MAX_PRESENCE_HISTORY_SOURCES,
    MAX_PRESENCE_SOURCES,
    PRESENCE_SCHEMA,
    lights_offer,
    presence_offer,
)

json_leaf = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.text(max_size=300),
)
json_value = st.recursive(
    json_leaf,
    lambda c: st.one_of(
        st.lists(c, max_size=6), st.dictionaries(st.text(max_size=8), c, max_size=6)
    ),
    max_leaves=12,
)

READ = {"type": "panel_assistant/ha_read", "session": "s1"}
OFFERS = [
    (presence_offer, "binary_sensor", re.compile(r"^binary_sensor\.[a-z0-9_]+$")),
    (lights_offer, "light", re.compile(r"^light\.[a-z0-9_]+$")),
]
offer_case = st.sampled_from(OFFERS)

slug = st.text("abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=12)
digest = st.text("0123456789abcdef", min_size=32, max_size=32)


def source_pool(domain: str):
    return st.one_of(
        slug.map(lambda s: f"{domain}.{s}"),
        slug.map(lambda s: f"other.{s}"),
        st.text(max_size=20),
        json_leaf,
    )


@given(case=offer_case, value=json_value)
def test_offer_never_raises_and_has_fixed_shape(case, value):
    """An offer reader never raises; it gives None or the three-field result.

    Promised by ``presence_offer``: unreadable fields are left out rather than
    costing the hello.
    """
    fn, _, pattern = case
    result = fn(value)
    if result is None:
        return
    assert set(result) == {"area", "sources", "held"}
    assert isinstance(result["sources"], tuple)
    assert all(pattern.fullmatch(s) for s in result["sources"])


@given(
    case=offer_case,
    data=st.data(),
)
def test_offer_sources_sorted_unique_capped_and_from_input(case, data):
    """Sources come back sorted, unique, capped and drawn from the input.

    Promised by ``presence_offer`` ("sources past the panel's own cap are not
    read") and by ``_offer``'s sorted tuple of valid ids.
    """
    fn, domain, pattern = case
    raw = data.draw(st.lists(source_pool(domain), max_size=80))
    result = fn({"version": 1, "sources": raw})
    assert result is not None
    out = result["sources"]
    assert list(out) == sorted(set(out))
    assert len(out) <= MAX_PRESENCE_SOURCES
    valid_in_input = {s for s in raw if isinstance(s, str) and pattern.fullmatch(s)}
    assert set(out) <= valid_in_input
    if (
        len(valid_in_input) <= MAX_PRESENCE_SOURCES
        and len(raw) <= MAX_PRESENCE_SOURCES * 4
    ):
        assert set(out) == valid_in_input


@given(case=offer_case, data=st.data())
def test_offer_sources_independent_of_input_order_under_cap(case, data):
    """With fewer sources than the cap, input order does not change the result.

    Promised by ``_offer``: the result is a sorted tuple of the valid ids.
    """
    fn, domain, _ = case
    raw = data.draw(
        st.lists(slug.map(lambda s: f"{domain}.{s}"), max_size=MAX_PRESENCE_SOURCES)
    )
    shuffled = data.draw(st.permutations(raw))
    a = fn({"version": 1, "sources": raw})
    b = fn({"version": 1, "sources": shuffled})
    assert a == b


@given(case=offer_case, data=st.data())
def test_offer_is_a_fixed_point_of_its_own_output(case, data):
    """Reading an offer rebuilt from its own result gives the same result.

    Promised by ``_offer``: the output fields are already normalised, so a
    second read must not change them.
    """
    fn, domain, _ = case
    raw = data.draw(st.lists(source_pool(domain), max_size=40))
    offer = {
        "version": 1,
        "area": data.draw(st.one_of(st.none(), st.text(max_size=30))),
        "sources": raw,
        "held": data.draw(st.one_of(st.none(), digest, st.text(max_size=40))),
    }
    first = fn(offer)
    assert first is not None
    again = fn(
        {
            "version": 1,
            "area": first["area"],
            "sources": list(first["sources"]),
            "held": first["held"],
        }
    )
    assert again == first


@given(
    case=offer_case,
    version=st.one_of(
        st.integers().filter(lambda n: n != 1),
        st.booleans(),
        st.floats(allow_nan=False),
        st.text(max_size=5),
        st.none(),
    ),
)
def test_offer_requires_exact_integer_version_one(case, version):
    """Only the integer 1 is an accepted version; True and 1.0 are not.

    Promised by ``_offer``: ``type(version) is int`` and equal to 1.
    """
    fn, _, _ = case
    assert fn({"version": version}) is None


@given(case=offer_case)
def test_offer_rejects_non_dict_and_accepts_bare_version(case):
    """A non-dict gives no offer and a bare version-1 dict gives an empty one.

    Promised by ``presence_offer`` (None for no offer; unreadable fields left
    out).
    """
    fn, _, _ = case
    assert fn(None) is None
    assert fn([{"version": 1}]) is None
    assert fn({"version": 1}) == {"area": None, "sources": (), "held": None}


@given(
    case=offer_case,
    area=st.text(max_size=400),
    held=st.one_of(digest, st.text(max_size=40)),
)
def test_offer_area_and_held_are_normalised(case, area, held):
    """Area is stripped, bounded and control-free or None; held is a digest or None.

    Promised by ``presence_offer``: an unreadable Area name or digest is none.
    """
    fn, _, _ = case
    result = fn({"version": 1, "area": area, "held": held})
    assert result is not None
    out = result["area"]
    if out is not None:
        assert out == out.strip() and out
        assert len(out) <= 255
        assert not re.search(r"[\x00-\x1f\x7f]", out)
    if len(area) > 255 or re.search(r"[\x00-\x1f\x7f]", area):
        assert out is None
    if re.fullmatch(r"[0-9a-f]{32}", held):
        assert result["held"] == held
    else:
        assert result["held"] is None


tokens = st.from_regex(r"[A-Za-z0-9_-]{1,64}", fullmatch=True)
bad_tokens = st.one_of(
    st.text(max_size=100).filter(lambda s: not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", s)),
    st.integers(),
    st.none(),
    st.text("a", min_size=65, max_size=100),
)


@given(
    token=tokens,
    payload=st.one_of(
        st.none(), st.dictionaries(st.text(max_size=5), st.integers(), max_size=3)
    ),
)
def test_state_schemas_accept_valid_session_and_drop_extras(token, payload):
    """Presence and lights commands keep their fields and drop unknown keys.

    Promised by ``PRESENCE_SCHEMA`` and ``LIGHTS_SCHEMA`` (``REMOVE_EXTRA``,
    null stops the feature).
    """
    for schema, type_, key in (
        (PRESENCE_SCHEMA, "panel_assistant/presence", "presence"),
        (LIGHTS_SCHEMA, "panel_assistant/lights", "lights"),
    ):
        msg = {"type": type_, "session": token, key: payload, "id": 7, "junk": 1}
        assert schema(msg) == {"type": type_, "session": token, key: payload}


@given(token=bad_tokens)
def test_schemas_refuse_malformed_session_tokens(token):
    """A session token outside 1-64 of ``[A-Za-z0-9_-]`` is refused by every schema.

    Promised by ``_token`` ("invalid session").
    """
    for schema, msg in (
        (PRESENCE_SCHEMA, {"type": "panel_assistant/presence", "presence": None}),
        (LIGHTS_SCHEMA, {"type": "panel_assistant/lights", "lights": None}),
        (HA_READ_SCHEMA, {"type": "panel_assistant/ha_read", "kind": "lux_sources"}),
    ):
        with pytest.raises(vol.Invalid):
            schema({**msg, "session": token})


@given(
    kind=st.one_of(st.sampled_from(HA_READ_KINDS), st.text(max_size=20)),
)
def test_ha_read_kind_must_be_known(kind):
    """Only the listed read kinds pass the ha_read schema.

    Promised by ``HA_READ_KINDS`` and ``HA_READ_SCHEMA``.
    """
    msg = {"type": "panel_assistant/ha_read", "session": "s1", "kind": kind}
    if kind in HA_READ_KINDS:
        assert HA_READ_SCHEMA(msg)["kind"] == kind
    else:
        with pytest.raises(vol.Invalid):
            HA_READ_SCHEMA(msg)


@given(
    value=st.one_of(
        st.integers(-5, 2**54),
        st.booleans(),
        st.floats(allow_nan=False),
        st.none(),
        st.text(max_size=4),
    )
)
def test_ha_read_times_are_bounded_integers(value):
    """Start is an int in [0, 2**53-1], end in [1, 2**53-1]; bools, floats refused.

    Promised by ``_epoch_ms`` ("expected a bounded integer").
    """
    for key, minimum in (("start", 0), ("end", 1)):
        msg = {
            "type": "panel_assistant/ha_read",
            "session": "s1",
            "kind": "lux_history",
            key: value,
        }
        ok = type(value) is int and minimum <= value <= 2**53 - 1
        if ok:
            assert HA_READ_SCHEMA(msg)[key] == value
        else:
            with pytest.raises(vol.Invalid):
                HA_READ_SCHEMA(msg)


@given(
    ids=st.lists(
        slug.map(lambda s: f"binary_sensor.{s}"),
        max_size=MAX_PRESENCE_HISTORY_SOURCES + 5,
    ),
    bad=st.one_of(
        st.none(), st.sampled_from(["light.x", "binary_sensor.Up", "binary_sensor.", 5])
    ),
)
def test_ha_read_entity_ids_bounded_and_valid(ids, bad):
    """entity_ids holds at most 64 binary_sensor ids, each valid, returned unchanged.

    Promised by ``_sources`` (bounded list, "invalid entity id").
    """
    msg = {
        "type": "panel_assistant/ha_read",
        "session": "s1",
        "kind": "presence_history",
    }
    if bad is not None:
        with pytest.raises(vol.Invalid):
            HA_READ_SCHEMA({**msg, "entity_ids": [*ids[:3], bad]})
        return
    if len(ids) > MAX_PRESENCE_HISTORY_SOURCES:
        with pytest.raises(vol.Invalid):
            HA_READ_SCHEMA({**msg, "entity_ids": ids})
    else:
        assert HA_READ_SCHEMA({**msg, "entity_ids": ids})["entity_ids"] == ids


@given(
    case=offer_case,
    ids=st.lists(slug, min_size=MAX_PRESENCE_SOURCES, max_size=60, unique=True),
)
def test_offer_keeps_exactly_the_cap_when_more_are_offered(case, ids):
    """More valid sources than the panel's cap are cut to exactly the cap.

    Promised by ``MAX_PRESENCE_SOURCES`` and ``presence_offer`` (sources past
    the panel's own cap are not read).
    """
    fn, domain, _ = case
    result = fn({"version": 1, "sources": [f"{domain}.{s}" for s in ids]})
    assert result is not None
    assert len(result["sources"]) == MAX_PRESENCE_SOURCES


@given(
    case=offer_case,
    core=st.text("abc xyz", min_size=1, max_size=20).filter(lambda s: s.strip()),
    pad_l=st.text(" ", max_size=4),
    pad_r=st.text(" ", max_size=4),
)
def test_offer_area_is_stripped(case, core, pad_l, pad_r):
    """A padded Area name is returned without its surrounding whitespace.

    Promised by ``_offer``: the area is stripped; blank means None.
    """
    fn, _, _ = case
    result = fn({"version": 1, "area": pad_l + core + pad_r})
    assert result is not None
    assert result["area"] == core.strip()


@given(case=offer_case, length=st.sampled_from([254, 255, 256, 257]))
def test_offer_area_length_bound(case, length):
    """An Area name of up to 255 characters is read; longer is dropped.

    Promised by ``_plain`` (bounded string; ``_MAX_STRING_LENGTH``).
    """
    fn, _, _ = case
    result = fn({"version": 1, "area": "a" * length})
    assert result is not None
    assert result["area"] == ("a" * length if length <= 255 else None)


@given(
    text=st.text(max_size=300),
    length=st.one_of(st.none(), st.sampled_from([254, 255, 256, 257])),
)
def test_ha_read_entity_id_is_a_bounded_control_free_string(text, length):
    """entity_id is kept when at most 255 characters with no control characters.

    Promised by ``_string`` ("expected a bounded string").
    """
    value = text if length is None else "x" * length
    msg = {**READ, "kind": "lux_history", "entity_id": value}
    ok = len(value) <= 255 and not re.search(r"[\x00-\x1f\x7f]", value)
    if ok:
        assert HA_READ_SCHEMA(msg)["entity_id"] == value
    else:
        with pytest.raises(vol.Invalid):
            HA_READ_SCHEMA(msg)


@given(
    count=st.sampled_from(
        [MAX_PRESENCE_HISTORY_SOURCES, MAX_PRESENCE_HISTORY_SOURCES + 1]
    )
)
def test_ha_read_entity_ids_length_boundary(count):
    """Exactly the maximum number of entity ids is accepted; one more is refused.

    Promised by ``MAX_PRESENCE_HISTORY_SOURCES`` and ``_sources``.
    """
    ids = [f"binary_sensor.s{i}" for i in range(count)]
    msg = {**READ, "kind": "presence_history", "entity_ids": ids}
    if count <= MAX_PRESENCE_HISTORY_SOURCES:
        assert HA_READ_SCHEMA(msg)["entity_ids"] == ids
    else:
        with pytest.raises(vol.Invalid):
            HA_READ_SCHEMA(msg)


@given(value=st.sampled_from([2**53 - 2, 2**53 - 1, 2**53, 2**53 + 1, 0, 1, -1]))
def test_ha_read_time_boundaries(value):
    """The largest accepted time is 2**53 - 1; start allows 0 and end needs 1.

    Promised by ``_epoch_ms`` (bounded integer, JSON-safe range).
    """
    for key, minimum in (("start", 0), ("end", 1)):
        msg = {**READ, "kind": "lux_history", key: value}
        if minimum <= value <= 2**53 - 1:
            assert HA_READ_SCHEMA(msg)[key] == value
        else:
            with pytest.raises(vol.Invalid):
                HA_READ_SCHEMA(msg)
