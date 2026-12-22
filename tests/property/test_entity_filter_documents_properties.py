"""Property tests for the pure rules in ``panel_assistant.entity_filter_documents``.

Covers the retired-archive and inactive-exclusion fence digests, the retired
removal record validator, the manual-intent rename mover, the fresh document
factory and the dashboard source summary (hash, structural flag and navigation
path keys).
"""

from __future__ import annotations

import copy
import math
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_documents as docs
from custom_components.panel_assistant import (
    entity_filter_manual,
    entity_filter_retirement,
)
from custom_components.panel_assistant.entity_filter_seed_schema import ManualEditError
from custom_components.panel_assistant.lovelace_adapter import LoadedDashboard

HEX64 = re.compile(r"[a-f0-9]{64}")

json_leaf = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**6), 10**6),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=8),
)
json_value = st.recursive(
    json_leaf,
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(max_size=6), children, max_size=4),
    ),
    max_leaves=12,
)
json_dict = st.dictionaries(st.text(max_size=6), json_value, max_size=4)


def reorder(value, reverse=True):
    """Return an equal JSON value whose dict insertion orders are reversed."""
    if isinstance(value, dict):
        items = [(k, reorder(v)) for k, v in value.items()]
        return dict(reversed(items) if reverse else items)
    if isinstance(value, list):
        return [reorder(v) for v in value]
    return value


# ---------------------------------------------------------------- digests


@given(json_value)
def test_retired_digests_are_hex_and_ignore_key_order(value):
    """A fence digest is a 64-char lowercase hex string that ignores dict order.

    Promised by ``retired_snapshot`` and ``retired_catalogue_snapshot``: sorted
    JSON feeds a sha256, and the retired removal validator requires exactly
    that hex shape for a recorded snapshot.
    """
    a = entity_filter_retirement.retired_snapshot(value)
    assert HEX64.fullmatch(a)
    assert a == entity_filter_retirement.retired_snapshot(reorder(value))
    c = entity_filter_retirement.retired_catalogue_snapshot(value)
    assert HEX64.fullmatch(c)
    assert c == entity_filter_retirement.retired_catalogue_snapshot(reorder(value))


@given(json_value)
def test_retired_digest_domains_are_separate(value):
    """The archive fence and the catalogue fence never coincide for one value.

    Promised by the distinct domain prefixes in ``retired_snapshot`` and
    ``retired_catalogue_snapshot``, which exist so one fence cannot stand in for
    the other.
    """
    assert entity_filter_retirement.retired_snapshot(
        value
    ) != entity_filter_retirement.retired_catalogue_snapshot(value)


@given(json_dict, json_dict)
def test_retired_digest_changes_with_content(a, b):
    """Different archive contents get different fences.

    Promised by ``retired_snapshot``: it fences "the whole validated archive",
    so a changed archive must be detectable.
    """
    if a != b:
        assert entity_filter_retirement.retired_snapshot(
            a
        ) != entity_filter_retirement.retired_snapshot(b)


@given(
    st.sampled_from([math.nan, math.inf, -math.inf]),
    st.sampled_from(["archive", "catalogue"]),
)
def test_retired_digest_refuses_unserialisable_values(bad, which):
    """Non-finite numbers and foreign objects raise a coded ManualEditError.

    Promised by ``_retired_digest``: ``allow_nan=False`` plus translating
    TypeError and ValueError into ``ManualEditError("invalid_document")``.
    """
    fn = (
        entity_filter_retirement.retired_snapshot
        if which == "archive"
        else entity_filter_retirement.retired_catalogue_snapshot
    )
    for value in ({"x": bad}, {"x": object()}):
        with pytest.raises(ManualEditError) as err:
            fn(value)  # type: ignore[arg-type]
        assert err.value.code == "invalid_document"


ENTITIES = st.sampled_from(["light.a", "light.b", "sensor.c", "switch.d"])
intent = st.dictionaries(
    st.sampled_from(["reason", "at", "n"]), st.integers(), max_size=3
)


@given(
    st.text(min_size=1, max_size=8),
    st.text(min_size=1, max_size=8),
    ENTITIES,
    intent,
    json_dict,
    json_dict,
)
def test_inactive_exclusion_snapshot_depends_only_on_the_named_intent(
    dashboard, incarnation, entity, entry, noise, other_entries
):
    """The dormant-intent fence reads dashboard, incarnation, entity and intent only.

    Promised by ``inactive_exclusion_snapshot``: it fences "one complete dormant
    intent"; unrelated document fields and other dormant entries must not move
    it, while a changed intent, entity, incarnation or dashboard must.
    """
    base = {
        "dashboard": dashboard,
        "incarnation": incarnation,
        "inactive_exclusions": {entity: entry},
    }
    snap = entity_filter_manual.inactive_exclusion_snapshot(base, entity)
    assert HEX64.fullmatch(snap)

    noisy = {**noise, **copy.deepcopy(base)}
    noisy["inactive_exclusions"] = {
        **{f"x.{k}": v for k, v in other_entries.items()},
        entity: entry,
    }
    assert entity_filter_manual.inactive_exclusion_snapshot(noisy, entity) == snap

    changed = copy.deepcopy(base)
    changed["inactive_exclusions"][entity] = {**entry, "extra": 1}
    assert entity_filter_manual.inactive_exclusion_snapshot(changed, entity) != snap
    assert (
        entity_filter_manual.inactive_exclusion_snapshot(
            {**base, "incarnation": incarnation + "x"}, entity
        )
        != snap
    )
    assert (
        entity_filter_manual.inactive_exclusion_snapshot(
            {**base, "dashboard": dashboard + "x"}, entity
        )
        != snap
    )
    moved = {**base, "inactive_exclusions": {"other.e": entry}}
    other = entity_filter_manual.inactive_exclusion_snapshot(moved, "other.e")
    assert other != snap


# ------------------------------------------------------- removal validator

valid_removal = st.builds(
    lambda snap, actor, at: {"snapshot": snap, "actor": actor, "at": at},
    st.text("0123456789abcdef", min_size=64, max_size=64),
    st.text(min_size=1, max_size=128),
    st.sampled_from(
        [
            "2026-12-01T10:00:00+00:00",
            "2026-12-01T10:00:00Z",
            "2026-01-31T23:59:59.5+01:00",
        ]
    ),
)


@given(valid_removal)
def test_removal_record_accepts_well_formed_and_snapshot_digests(rec):
    """A record with a 64-hex snapshot, 1-128 char actor and aware date is valid.

    Promised by ``_valid_retired_removal``; and a digest from ``retired_snapshot``
    is itself an acceptable snapshot value.
    """
    assert docs._valid_retired_removal(rec)
    assert docs._valid_retired_removal(
        {**rec, "snapshot": entity_filter_retirement.retired_snapshot({"a": 1})}
    )


@given(
    valid_removal,
    st.sampled_from(
        ["extra", "missing", "snapshot", "actor_empty", "actor_long", "date"]
    ),
    st.text(min_size=1, max_size=5),
)
def test_removal_record_refuses_malformed(rec, flaw, text):
    """Any extra or missing key, bad hex, bad actor length or naive date is refused.

    Promised by ``_valid_retired_removal``: exactly the keys snapshot, actor and
    at; snapshot full-match of 64 lowercase hex; actor 1 to 128 characters; at
    a timezone-aware datetime.
    """
    bad = dict(rec)
    if flaw == "extra":
        bad["more"] = text
    elif flaw == "missing":
        bad.pop(["snapshot", "actor", "at"][len(text) % 3])
    elif flaw == "snapshot":
        bad["snapshot"] = [
            bad["snapshot"][:-1],
            bad["snapshot"] + "0",
            bad["snapshot"].upper().replace("0", "A"),
            bad["snapshot"] + "\n",
            None,
        ][len(text) % 5]
    elif flaw == "actor_empty":
        bad["actor"] = ""
    elif flaw == "actor_long":
        bad["actor"] = "a" * (129 + len(text))
    else:
        bad["at"] = ["2026-12-01T10:00:00", "not a date", "", None][len(text) % 4]
    assert not docs._valid_retired_removal(bad)
    assert not docs._valid_retired_removal(list(rec))


# --------------------------------------------------------- _move_manual

pool = st.sampled_from(["light.a", "light.b", "light.c", "sensor.d"])
values = st.integers(0, 2)


@st.composite
def manual_docs(draw):
    pins = draw(st.sets(pool))
    excl = draw(st.sets(pool.filter(lambda e: e not in pins)))
    return {
        "pins": sorted(pins),
        "exclusions": sorted(excl),
        "manual_entries": draw(st.dictionaries(pool, values, max_size=4)),
        "inactive_exclusions": draw(st.dictionaries(pool, values, max_size=4)),
    }


@given(manual_docs(), pool, pool)
def test_move_manual_success_relocates_every_trace_of_old(doc, old, new):
    """A successful rename leaves nothing under the old id and no pin/exclusion clash.

    Promised by ``_move_manual`` as used when an entity is renamed: the manual
    intent follows the entity, and the return value is False exactly when a pin
    and an exclusion would collide on one entity.
    """
    before = copy.deepcopy(doc)
    ok = docs._move_manual(doc, old, new)
    clash = bool(set(doc["pins"]) & set(doc["exclusions"]))
    if not ok:
        return
    assert not clash
    if old != new:
        for field in ("pins", "exclusions", "manual_entries", "inactive_exclusions"):
            assert old not in doc[field]
    moved_pins = {new if i == old else i for i in before["pins"]}
    moved_excl = {new if i == old else i for i in before["exclusions"]}
    assert doc["pins"] == sorted(moved_pins)
    assert doc["exclusions"] == sorted(moved_excl)
    assert (new in doc["manual_entries"]) == (
        new in before["manual_entries"] or old in before["manual_entries"]
    )
    assert (new in doc["inactive_exclusions"]) == (
        new in before["inactive_exclusions"] or old in before["inactive_exclusions"]
    )


@given(manual_docs(), pool, pool, st.sampled_from(["inactive", "entries"]))
def test_move_manual_refuses_differing_intents_without_changing_anything(
    doc, old, new, field
):
    """Two different intents for old and new refuse the move and leave the doc alone.

    Promised by the early refusal in ``_move_manual``: the caller then records a
    conflict for the user, so the document must still be as it was.
    """
    key = "inactive_exclusions" if field == "inactive" else "manual_entries"
    if old == new:
        return
    doc[key][old] = 1
    doc[key][new] = 2
    before = copy.deepcopy(doc)
    assert docs._move_manual(doc, old, new) is False
    assert doc == before


@given(manual_docs(), pool)
def test_move_manual_old_to_same_id_is_stable(doc, old):
    """Renaming an id to itself keeps the sets of intent unchanged.

    Promised by ``_move_manual``: a move maps ids to ids, so the identity move
    cannot add, drop or reshape any manual intent.
    """
    before = copy.deepcopy(doc)
    assert docs._move_manual(doc, old, old) is True
    assert doc == before


# ------------------------------------------------------------------ _new


@given(
    st.text(max_size=8),
    st.dictionaries(st.sampled_from(["title", "kind", "z"]), st.integers(), max_size=3),
)
def test_new_documents_are_independent_and_start_empty(key, metadata):
    """Each fresh document has its own incarnation and its own mutable containers.

    Promised by ``_new``: it builds a new empty document per dashboard; sharing a
    list or dict between two documents would let one dashboard's edits leak into
    another, and a reused incarnation would defeat fencing by incarnation.
    """
    a = docs._new(key, metadata)
    b = docs._new(key, metadata)
    assert a["dashboard"] == key or "dashboard" in metadata
    assert a["revision"] == 0 and a["pins"] == [] and a["exclusions"] == []
    assert a["incarnation"] != b["incarnation"]
    for name, value in a.items():
        if isinstance(value, (list, dict)):
            assert value is not b[name]
    a["pins"].append("light.a")
    a["manual_entries"]["x"] = 1
    assert b["pins"] == [] and b["manual_entries"] == {}
    assert not docs._has_manual_intent(b)
    assert docs._has_manual_intent(a)


# ---------------------------------------------------------------- _source

STRUCT = [
    "area",
    "area_id",
    "device_id",
    "label",
    "label_id",
    "floor",
    "floor_id",
    "filter",
    "strategy",
    "target",
]
benign_key = st.sampled_from(
    ["type", "title", "entity", "name", "cards", "views", "icon"]
)
benign = st.recursive(
    st.one_of(st.none(), st.integers(), st.text("abc/ ", max_size=5)),
    lambda c: st.one_of(
        st.lists(c, max_size=3), st.dictionaries(benign_key, c, max_size=3)
    ),
    max_leaves=10,
)
card = st.dictionaries(benign_key, benign, max_size=3)
benign_config = st.fixed_dictionaries(
    {
        "title": st.text("abc", max_size=3),
        "views": st.lists(
            st.fixed_dictionaries({"cards": st.lists(card, max_size=3)}), max_size=3
        ),
    }
)


def dict_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from dict_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from dict_nodes(child)


def summary(config):
    return docs._source(LoadedDashboard("lovelace", config))


@given(benign_config)
def test_source_hash_ignores_key_order_and_is_hex(config):
    """The source hash is stable under dict key order and is a sha256 hex string.

    Promised by ``_source``: it serialises with ``sort_keys=True`` so that the
    same Lovelace configuration always yields the same analysis identity.
    """
    a = summary(config)
    b = summary(reorder(config))
    assert a == b
    assert HEX64.fullmatch(a[0])


@given(benign_config, benign_config)
def test_source_hash_tracks_configuration_changes(a, b):
    """Different configurations get different source hashes.

    Promised by ``_source``: the hash is the analysis identity used to detect a
    changed dashboard.
    """
    if a != b:
        assert summary(a)[0] != summary(b)[0]


@given(benign_config, st.sampled_from(STRUCT), st.integers(0, 50))
def test_source_structural_flag_follows_structural_keys(config, key, pick):
    """The structural flag is False without structural keys and True once one appears.

    Promised by ``_source``: any mapping at any depth carrying one of the area,
    device, label, floor, filter, strategy or target keys marks the dashboard
    structural.
    """
    assert summary(config)[1] is False
    nodes = list(dict_nodes(config)) or [config]
    nodes[pick % len(nodes)][key] = "x"
    assert summary(config)[1] is True


seg = st.text("abcdefghij0123456789-_", min_size=1, max_size=6)
good_path = st.builds(
    lambda s, tail: (s, f"/{s}{tail}"),
    seg,
    st.sampled_from(["", "/", "/x", "/x/y", "?q=1", "#f", "/x?q=1#f"]),
)
bad_path = st.one_of(
    seg.map(lambda s: f"//{s}"),
    seg,
    seg.map(lambda s: f"https://host/{s}"),
    seg.map(lambda s: f"mailto:{s}"),
    st.sampled_from(["/", "/?q=1", "/#f", "", 5, None, ["/a"]]),
)


@given(st.lists(good_path, max_size=5), st.lists(bad_path, max_size=5))
def test_source_collects_first_segments_of_local_navigation_paths(good, bad):
    """Only local absolute navigation paths contribute, as their first segment.

    Promised by ``_source``: paths starting with one slash and carrying no
    scheme or host give the dashboard keys other dashboards are reached by;
    protocol-relative, absolute-URL, relative and non-string values give none.
    """
    cards = [{"navigation_path": p} for _, p in good]
    cards += [{"navigation_path": p} for p in bad]
    config = {"views": [{"cards": cards}]}
    assert summary(config)[2] == {s for s, _ in good}
