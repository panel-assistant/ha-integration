"""Property tests for the entity filter's reported-miss admission.

Covers ``async_add_reported_misses`` and ``async_record_filtered_reads`` in
``custom_components/panel_assistant/entity_filter_reported_misses.py`` against plain
fake documents, so no running Home Assistant is needed. The dashboard lookup and the
entity registry are replaced with small stand-ins.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_reported_misses as misses

IDS = st.sampled_from([f"sensor.s{i}" for i in range(12)] + ["light.x", "switch.y"])
ID_LISTS = st.lists(IDS, max_size=20)
ID_SETS = st.frozensets(IDS)
INCARNATION = "inc-1"
IDENTITY = "ident-1"
_META = {"identity": IDENTITY}


class _Documents:
    def __init__(self, known, effective, exclusions, confirm=True, registry=()):
        self.hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda i: object() if i in known else None)
        )
        self.registry_ids = set(registry)
        self.lock = asyncio.Lock()
        self.documents = {
            "lovelace": {
                "incarnation": INCARNATION,
                "identity": IDENTITY,
                "effective": list(effective),
                "exclusions": list(exclusions),
                # Held ids come from static or pins here, never another seed.
                "observed": {},
            }
        }
        self.invalid: set[str] = set()
        self.retirement = SimpleNamespace(_retired_contexts=set())
        self.confirm_result = confirm
        self.confirmed: list[tuple[str, ...]] = []
        self.rechecks = []
        self.days: list[list[str]] = []

    async def async_confirm_consumption(self, dashboard, additions, recheck, reason):
        self.confirmed.append(tuple(additions))
        self.rechecks.append(recheck)
        return self.confirm_result

    async def async_record_report_day(self, dashboard, admitted, recheck):
        self.days.append(list(admitted))
        self.rechecks.append(recheck)
        return True


def _user(readable):
    return SimpleNamespace(
        permissions=SimpleNamespace(check_entity=lambda i, policy: i in readable)
    )


def _run(coro_fn, documents, user, incarnation=INCARNATION, active=lambda: True, **kw):
    metadata = _META
    registry = SimpleNamespace(entities=documents.registry_ids)
    with (
        patch.object(misses, "dashboard_metadata", lambda d, u, n: metadata),
        patch.object(misses.er, "async_get", lambda hass: registry),
    ):
        return asyncio.run(
            coro_fn(documents, user, "lovelace", incarnation, kw["ids"], active)
        )


@given(ID_LISTS, ID_SETS, ID_SETS, ID_SETS, ID_SETS)
def test_additions_are_exactly_the_known_readable_unheld_misses(
    missing, known, readable, effective, exclusions
):
    """Added ids are the sorted unique known, readable, not-held, not-excluded misses.

    An effective id with no observed row (held by static analysis alone) is marked
    as reported beside them but not counted as added.

    Promised by the module docstring and ``async_add_reported_misses``.
    """
    docs = _Documents(known, effective, exclusions)
    result = _run(misses.async_add_reported_misses, docs, _user(readable), ids=missing)
    wanted = {m for m in missing if m in known and m in readable} - set(exclusions)
    expected = sorted(wanted - set(effective))
    marked = sorted(wanted & set(effective))
    if expected or marked:
        assert docs.confirmed == [tuple(expected) + tuple(marked)]
        assert result == len(expected)
    else:
        assert docs.confirmed == []
        assert result == 0


@given(st.integers(0, 3))
def test_a_report_over_the_ceiling_adds_nothing(extra):
    """More than MAX_REPORTED_ADDITIONS new ids add nothing; the ceiling itself passes.

    Promised by the comment on MAX_REPORTED_ADDITIONS.
    """
    limit = misses.MAX_REPORTED_ADDITIONS
    ids = [f"sensor.e{i}" for i in range(limit + extra)]
    docs = _Documents(set(ids), [], [])
    result = _run(misses.async_add_reported_misses, docs, _user(set(ids)), ids=ids)
    if extra == 0:
        assert result == limit and len(docs.confirmed[0]) == limit
    else:
        assert result == 0 and docs.confirmed == []


@given(ID_LISTS, st.booleans(), st.sampled_from(["incarnation", "inactive", "none"]))
def test_a_stale_or_declined_admission_reports_zero(missing, confirm, stale):
    """A changed incarnation, inactive report or declined write counts nothing.

    Promised by ``_Admission.current`` and the return value of
    ``async_add_reported_misses``.
    """
    universe = {f"sensor.s{i}" for i in range(12)}
    docs = _Documents(universe, [], [], confirm=confirm)
    kwargs = {}
    if stale == "incarnation":
        kwargs["incarnation"] = "other"
    if stale == "inactive":
        kwargs["active"] = lambda: False
    result = _run(
        misses.async_add_reported_misses, docs, _user(universe), ids=missing, **kwargs
    )
    if stale != "none":
        assert result == 0 and docs.confirmed == []
    elif docs.confirmed:
        assert result == (len(docs.confirmed[0]) if confirm else 0)


@given(ID_LISTS, ID_SETS, ID_SETS, ID_SETS)
def test_recorded_reads_are_the_deduplicated_readable_ids_in_order(
    used, known, registered, readable
):
    """Only known-or-registered, readable ids are recorded, once each, in order.

    Promised by the ``async_record_filtered_reads`` docstring.
    """
    docs = _Documents(known, [], [], registry=registered)
    result = _run(misses.async_record_filtered_reads, docs, _user(readable), ids=used)
    expected = [
        i
        for i in dict.fromkeys(used)
        if (i in known or i in registered) and i in readable
    ]
    assert docs.days == ([expected] if expected else [])
    assert result is bool(expected)


@given(ID_LISTS, ID_SETS, ID_SETS)
def test_recorded_reads_ignore_a_stale_incarnation(used, known, readable):
    """A report for another incarnation of the dashboard records nothing.

    Promised by the ``async_record_filtered_reads`` docstring.
    """
    docs = _Documents(known, [], [])
    result = _run(
        misses.async_record_filtered_reads,
        docs,
        _user(readable),
        incarnation="old",
        ids=used,
    )
    assert result is False and docs.days == []


@given(st.lists(IDS, min_size=1, max_size=6, unique=True), IDS)
def test_recheck_fails_once_any_held_id_is_unreadable(held, victim):
    """The write-time recheck needs a current dashboard and every held id readable.

    Promised by the ``_Admission`` docstring.
    """
    universe = {f"sensor.s{i}" for i in range(12)} | {"light.x", "switch.y"}
    readable = set(universe)
    docs = _Documents(universe, [], [])
    _run(misses.async_add_reported_misses, docs, _user(readable), ids=held)
    recheck = docs.rechecks[0]
    with patch.object(misses, "dashboard_metadata", lambda d, u, n: _META):
        assert recheck() is True
        readable.discard(victim)
        assert recheck() == (victim not in held)
        readable.add(victim)
        assert recheck() is True
        docs.documents["lovelace"]["incarnation"] = "replaced"
        assert recheck() is False
