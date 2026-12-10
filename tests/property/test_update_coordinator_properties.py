"""Property tests for the restore-ownership rules in update_coordinator.

Covers ``RestoreStatusOrder`` (one status sample at a time, only the newest
sample is current), ``_RestoreOwner.current`` (every part of the entry/address
context must still match) and ``PanelUpdateCoordinator.restore_snapshot`` (a
snapshot is handed to a Repair only while every ownership check holds).
Plain fake objects stand in for Home Assistant.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
    RestoreStatusOrder,
    _RestoreOwner,
)

ADDRESS_VALUE = "192.168.1.20:8888"
CHECKS = ("entry", "address", "stored", "data", "identity")


def _owner_world(broken: str | None):
    """Build an owner plus hass/client fakes; ``broken`` fails one check."""
    entry_data = {"address": ADDRESS_VALUE}
    entry = SimpleNamespace(entry_id="e1", data=entry_data, unique_id="ident")
    address = SimpleNamespace(stored_value=ADDRESS_VALUE)
    owner = _RestoreOwner(entry, address, entry_data, "ident")
    registered = entry
    client = SimpleNamespace(address=address)
    if broken == "entry":
        registered = SimpleNamespace(entry_id="e1")
    elif broken == "address":
        client = SimpleNamespace(address=SimpleNamespace(stored_value=ADDRESS_VALUE))
    elif broken == "stored":
        address.stored_value = "192.168.1.21:8888"
    elif broken == "data":
        entry.data = dict(entry_data)
    elif broken == "identity":
        entry.unique_id = "other"
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda _id: registered)
    )
    return owner, hass, client


@given(st.sampled_from((None, *CHECKS)))
def test_owner_current_only_when_every_check_holds(broken):
    """_RestoreOwner.current is true only when entry, address, stored value,
    data object and identity all still match (docstring: moving away and back
    retires the old objects)."""
    owner, hass, client = _owner_world(broken)
    assert owner.current(hass, client) is (broken is None)


@given(st.integers(min_value=1, max_value=30))
def test_sequences_increase_and_only_latest_is_current(n):
    """RestoreStatusOrder hands out strictly increasing sequences; afterwards
    only the newest is current (RestoreStatusOrder.current docstring)."""

    async def run():
        order = RestoreStatusOrder()
        seen = []
        for _ in range(n):
            async with order.sample() as seq:
                assert order.current(seq)
                seen.append(seq)
        return order, seen

    order, seen = asyncio.run(run())
    assert seen == sorted(set(seen))
    assert [s for s in seen if order.current(s)] == [seen[-1]]


@settings(max_examples=25)
@given(st.integers(min_value=2, max_value=8))
def test_concurrent_samples_never_overlap(n):
    """RestoreStatusOrder.sample serialises samples: 'wait for each response
    before the next', so no two run at once and each is current while open."""

    async def run():
        order = RestoreStatusOrder()
        active = 0
        peak = 0

        async def one():
            nonlocal active, peak
            async with order.sample() as seq:
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0)
                assert order.current(seq)
                active -= 1
                return seq

        seqs = await asyncio.gather(*(one() for _ in range(n)))
        return peak, seqs

    peak, seqs = asyncio.run(run())
    assert peak == 1
    assert sorted(seqs) == list(range(1, n + 1))


def _coordinator(failing: str | None, with_owner: bool = True):
    """A fake coordinator whose restore_snapshot property can be evaluated."""
    owner, hass, client = _owner_world(None)
    session = object()
    order = RestoreStatusOrder()
    order._latest = 3
    coord = SimpleNamespace(
        hass=hass,
        client=client,
        restore_status_order=order,
        _restore_session=lambda: session,
        data=None,
    )
    runtime = SimpleNamespace(
        update_coordinator=coord, coordinator=SimpleNamespace(identity_mismatch=False)
    )
    owner.entry.runtime_data = runtime
    snapshot = PanelUpdateSnapshot(
        operation=None,
        error=None,
        _restore_owner=owner if with_owner else None,
        _restore_session=session,
        _restore_sequence=3,
    )
    coord.data = snapshot
    if failing == "runtime_none":
        owner.entry.runtime_data = None
    elif failing == "other_coordinator":
        runtime.update_coordinator = object()
    elif failing == "identity_mismatch":
        runtime.coordinator.identity_mismatch = True
    elif failing == "owner_stale":
        owner.entry.unique_id = "other"
    elif failing == "sequence_stale":
        order._latest = 4
    elif failing == "session_changed":
        coord._restore_session = lambda: object()
    return coord, snapshot


@given(
    st.sampled_from(
        (
            None,
            "runtime_none",
            "other_coordinator",
            "identity_mismatch",
            "owner_stale",
            "sequence_stale",
            "session_changed",
        )
    )
)
def test_restore_snapshot_requires_every_ownership_check(failing):
    """restore_snapshot returns the snapshot only while the runtime owner, the
    identity, the owner context, the sequence and the session all still hold
    ('Only the current runtime owner may use admitted data')."""
    coord, snapshot = _coordinator(failing)
    result = PanelUpdateCoordinator.restore_snapshot.fget(coord)
    assert result is (snapshot if failing is None else None)


def test_restore_snapshot_none_without_data_or_owner():
    """restore_snapshot is None when there is no data or the snapshot has no
    admitted owner."""
    coord, _ = _coordinator(None)
    coord.data = None
    assert PanelUpdateCoordinator.restore_snapshot.fget(coord) is None
    coord, _ = _coordinator(None, with_owner=False)
    assert PanelUpdateCoordinator.restore_snapshot.fget(coord) is None
