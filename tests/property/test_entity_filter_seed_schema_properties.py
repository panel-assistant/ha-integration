"""Property tests for ``panel_assistant.entity_filter_seed_schema``.

Covers the pure seed checks: the finding-group digest, the stored ``seeded``
metadata validator and the captured panel inventory validator.
"""

from __future__ import annotations

import copy
import json
import re

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.entity_filter_seed_schema import (
    ManualEditError,
    SeedFindingGroup,
    SeedInventory,
    SeedManualIntent,
    SeedPanelSnapshot,
    _finding_group,
    _seed_digest,
    _valid_seeded,
    _validate_seed_inventory,
)

AT = "2026-01-01T00:00:00+00:00"
HEX = "0123456789abcdef"

entity_ids = st.builds(
    lambda d, o: f"{d}.{o}",
    st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True),
    st.from_regex(r"[a-z0-9][a-z0-9_]{0,8}", fullmatch=True),
)
sorted_ids = st.lists(entity_ids, max_size=6, unique=True).map(sorted)
digests = st.text(HEX, min_size=64, max_size=64)
text_any = st.text(max_size=20)
groups = st.tuples(st.text(min_size=1, max_size=10), text_any)


@st.composite
def seeded_docs(draw):
    entry_ids = draw(
        st.lists(
            st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True), max_size=4, unique=True
        )
    )
    rows = []
    for entry_id in entry_ids:
        manual = draw(st.lists(entity_ids, max_size=4, unique=True))
        acks = draw(st.lists(groups, max_size=4, unique=True))
        row = {
            "entry_id": entry_id,
            "custody_hash": draw(digests),
            "handover": draw(digests),
            "at": AT,
            "history": draw(
                st.sampled_from(["never_served", "previously_served", "unknown"])
            ),
            "manual": [
                {
                    "entity_id": e,
                    "pinned": draw(st.booleans()),
                    "excluded": draw(st.booleans()),
                }
                for e in manual
            ],
            "acknowledgements": [{"type": t, "view": v} for t, v in acks],
            "imported_pins": draw(sorted_ids),
            "imported_exclusions": draw(sorted_ids),
        }
        if draw(st.booleans()):
            row["add_policy"] = {
                "auto_static": draw(st.booleans()),
                "auto_runtime": draw(st.booleans()),
                "baseline": draw(sorted_ids),
            }
        rows.append(row)
    imported = {}
    for t, v in draw(st.lists(groups, max_size=3, unique=True)):
        g = {"type": t, "view": v, "entry_id": "x", "at": AT}
        imported[_finding_group(g)] = g
    return {
        "seeded": rows,
        "imported_finding_acknowledgements": imported,
        "imported_finding_restores": draw(
            st.lists(digests, max_size=3, unique=True).map(sorted)
        ),
    }


@st.composite
def inventories(draw):
    entry_ids = draw(
        st.lists(
            st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True),
            min_size=1,
            max_size=4,
            unique=True,
        )
    )
    panels = []
    for entry_id in entry_ids:
        known = draw(st.booleans())
        panels.append(
            SeedPanelSnapshot(
                entry_id=entry_id,
                session=object(),
                token=draw(st.text(min_size=1, max_size=10)),
                connection=object(),
                user_id=draw(st.text(min_size=1, max_size=10)),
                home_dashboard=draw(st.from_regex(r"[a-z0-9_-]{1,12}", fullmatch=True)),
                custody_hash=draw(digests),
                authority=draw(st.sampled_from(["panel", "server", "manual"])),
                stream=draw(st.sampled_from(["filtered", "held", "unfiltered"])),
                filtering_enabled=draw(st.booleans()),
                automatic=draw(st.booleans()),
                subscribed=tuple(draw(st.lists(entity_ids, max_size=4, unique=True))),
                manual=tuple(
                    SeedManualIntent(e, draw(st.booleans()), draw(st.booleans()))
                    for e in draw(st.lists(entity_ids, max_size=4, unique=True))
                ),
                acknowledgements=tuple(
                    SeedFindingGroup(t, v)
                    for t, v in draw(st.lists(groups, max_size=3, unique=True))
                ),
                history=draw(
                    st.sampled_from(["never_served", "previously_served", "unknown"])
                ),
                auto_static=draw(st.booleans()) if known else None,
                auto_runtime=draw(st.booleans()) if known else None,
            )
        )
    return SeedInventory(tuple(panels))


def _refusal(inventory):
    try:
        _validate_seed_inventory(inventory)
    except ManualEditError as err:
        return err.code
    return None


@given(groups, groups)
def test_finding_group_is_a_digest_and_separates_pairs(a, b):
    """The finding-group key is a stable 64-hex digest of the exact (type, view) pair.

    Promised by ``_finding_group`` and the digest check ``_seed_digest`` that
    stored restore keys must satisfy.
    """
    ga, gb = {"type": a[0], "view": a[1]}, {"type": b[0], "view": b[1]}
    key = _finding_group(ga)
    assert key == _finding_group(dict(ga))
    assert re.fullmatch(r"[a-f0-9]{64}", key)
    assert _seed_digest(key)
    if a != b:
        assert key != _finding_group(gb)


@settings(max_examples=30)
@given(seeded_docs())
def test_well_formed_seeded_documents_are_accepted_after_a_json_round_trip(doc):
    """A well-formed stored seeded block stays valid when persisted as JSON.

    Promised by ``_valid_seeded``, which gates stored metadata that is
    serialised and reloaded.
    """
    assert _valid_seeded(doc)
    assert _valid_seeded(json.loads(json.dumps(doc)))


@settings(max_examples=30)
@given(seeded_docs(), st.data())
def test_seeded_document_refuses_unsorted_or_duplicated_id_lists(doc, data):
    """Imported pin lists must be sorted unique entity ids; breaking that is refused.

    Promised by ``_sorted_seed_ids`` use inside ``_valid_seeded``.
    """
    rows = [r for r in doc["seeded"] if isinstance(r, dict)]
    if not rows:
        return
    row_index = data.draw(st.integers(0, len(rows) - 1))
    ids = data.draw(
        st.lists(entity_ids, min_size=2, max_size=5, unique=True).map(sorted)
    )
    for bad in (list(reversed(ids)), [*ids, ids[0]]):
        broken = copy.deepcopy(doc)
        broken["seeded"][row_index]["imported_pins"] = bad
        assert not _valid_seeded(broken)


@settings(max_examples=30)
@given(seeded_docs(), st.data())
def test_seeded_document_refuses_duplicate_panels_and_stray_keys(doc, data):
    """Each panel appears once and a seeded row carries no unknown key.

    Promised by the ``seen`` entry tracking and the key-set check in ``_valid_seeded``.
    """
    rows = doc["seeded"]
    if not rows:
        return
    dup = copy.deepcopy(doc)
    dup["seeded"].append(copy.deepcopy(rows[data.draw(st.integers(0, len(rows) - 1))]))
    assert not _valid_seeded(dup)
    stray = copy.deepcopy(doc)
    stray["seeded"][0]["surprise"] = 1
    assert not _valid_seeded(stray)
    missing = copy.deepcopy(doc)
    del missing["seeded"][0]["handover"]
    assert not _valid_seeded(missing)


@settings(max_examples=30)
@given(seeded_docs(), groups)
def test_imported_acknowledgement_key_must_match_its_group(doc, g):
    """An imported acknowledgement is keyed by the digest of its own type and view.

    Promised by the ``key != _finding_group(group)`` check in ``_valid_seeded``.
    """
    group = {"type": g[0] or "t", "view": g[1], "entry_id": "x", "at": AT}
    good = copy.deepcopy(doc)
    good["imported_finding_acknowledgements"] = {_finding_group(group): group}
    assert _valid_seeded(good)
    bad = copy.deepcopy(doc)
    bad["imported_finding_acknowledgements"] = {"0" * 64: group}
    assert not _valid_seeded(bad)


@settings(max_examples=30)
@given(inventories())
def test_well_formed_inventory_is_accepted(inventory):
    """A coherent captured inventory is accepted without raising.

    Promised by ``_validate_seed_inventory``, which only raises on refusal.
    """
    assert _validate_seed_inventory(inventory) is None


@settings(max_examples=30)
@given(inventories(), st.data())
def test_inventory_refuses_duplicates_with_invalid_seed(inventory, data):
    """Duplicate entry ids or duplicate manual entities are refused as invalid_seed.

    Promised by the ``seen`` and ``ids`` tracking in ``_validate_seed_inventory``.
    """
    panels = inventory.panels
    copy_of = data.draw(st.sampled_from(panels))
    assert _refusal(SeedInventory((*panels, copy_of))) == "invalid_seed"
    with_manual = [p for p in panels if p.manual]
    if with_manual:
        p = data.draw(st.sampled_from(with_manual))
        dup = SeedPanelSnapshot(**{**p.__dict__, "manual": (*p.manual, p.manual[0])})
        assert _refusal(SeedInventory((dup,))) == "invalid_seed"


@settings(max_examples=30)
@given(inventories(), st.sampled_from(["authority", "stream", "history"]), text_any)
def test_inventory_refuses_unknown_enum_values(inventory, field, value):
    """Authority, stream and history only take their documented values.

    Promised by the membership checks in ``_validate_seed_inventory``.
    """
    allowed = {
        "authority": {"panel", "server", "manual"},
        "stream": {"filtered", "held", "unfiltered"},
        "history": {"never_served", "previously_served", "unknown"},
    }[field]
    if value in allowed:
        return
    p = inventory.panels[0]
    bad = SeedPanelSnapshot(**{**p.__dict__, field: value})
    assert _refusal(SeedInventory((bad,))) == "invalid_seed"


def test_inventory_over_the_entity_limit_reports_result_limit():
    """An inventory past MAX_ENTITY_IDS items is refused as result_limit.

    Promised by the running ``count`` check in ``_validate_seed_inventory``.
    """
    base = dict(
        session=None,
        token="t",
        connection=None,
        user_id="u",
        home_dashboard="d",
        custody_hash="0" * 64,
        authority="panel",
        stream="held",
        filtering_enabled=True,
        automatic=False,
        manual=(),
    )

    def snap(entry, n):
        return SeedPanelSnapshot(
            entry_id=entry, subscribed=tuple(f"light.e{i}" for i in range(n)), **base
        )

    assert _refusal(SeedInventory((snap("a", 30_000), snap("b", 20_000)))) is None
    assert (
        _refusal(SeedInventory((snap("a", 30_000), snap("b", 20_001))))
        == "result_limit"
    )


@settings(max_examples=30)
@given(seeded_docs(), st.lists(digests, min_size=2, max_size=4, unique=True))
def test_seeded_document_refuses_unsorted_or_duplicated_restores(doc, keys):
    """Imported finding restore keys must be sorted and unique digests.

    Promised by the ``restores != sorted(set(restores))`` check in ``_valid_seeded``.
    """
    ordered = sorted(keys)
    good = copy.deepcopy(doc)
    good["imported_finding_restores"] = ordered
    assert _valid_seeded(good)
    for bad in (ordered[::-1], [*ordered, ordered[0]]):
        broken = copy.deepcopy(doc)
        broken["imported_finding_restores"] = bad
        assert not _valid_seeded(broken)
