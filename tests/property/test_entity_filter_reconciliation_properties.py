"""Properties of ``PanelFilterReconciler`` bookkeeping and refusals.

Covers ``custom_components/panel_assistant/entity_filter_reconciliation.py``
with plain fakes for the Home Assistant data dict, the accepted sessions, the
per-session delivery adapter and the handover helpers (all patched at the
module seam), so only the reconciler's own rules run:

* offers are counted across accepted-session replacements, and the last offer
  time follows the adapter that made the last offer;
* a closed reconciler or a missing/ended session refuses without dispatching;
* an unprepared or foreign preparation is refused without dispatching;
* custody is single-flight (a nested call is "busy") and the flag is always
  released, even when delivery raises;
* one adapter per accepted session; a replaced adapter is closed;
* ``can_resume`` and ``release_confirmed`` refuse once closed.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import entity_filter_reconciliation as mod
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_delivery import (
    FilterDeliveryResult,
)
from custom_components.panel_assistant.transport_sessions import DATA_TRANSPORT

ENTRY = "entry-1"

_APPLIED = FilterDeliveryResult("applied", None, "h", False)


class FakeSessions(dict):
    """Session registry keyed by entry id."""


class FakeSession:
    def __init__(self) -> None:
        self.closed_at: float | None = None


class World:
    """Shared script and tape for the fakes."""

    def __init__(self) -> None:
        self.clock = 0.0
        self.delta = 0
        self.raises = False
        self.apply_calls = 0
        self.adapters: list[FakeDelivery] = []
        self.nested: Any = None


class FakeDelivery:
    def __init__(
        self,
        hass: Any,
        session: Any,
        *,
        on_apply_outcome: Any = None,
        on_answer: Any = None,
    ):
        self.session = session
        self.world: World = hass.world
        self.offer_count = 0
        self.last_offered_at: float | None = None
        self.closed = False
        self.world.adapters.append(self)

    def close(self) -> None:
        self.closed = True

    def is_bound_to(self, session: Any) -> bool:
        return self.session is session

    def can_resume(self, session: Any) -> bool:
        return True

    def release_confirmed(self, session: Any) -> bool:
        return True

    def _offer(self) -> None:
        world = self.world
        if world.delta:
            world.clock += 1.0
            self.offer_count += world.delta
            self.last_offered_at = world.clock
        if world.raises:
            raise RuntimeError("delivery failed")

    async def async_release(self, *, current: Any, authorize: Any) -> Any:
        self.world.apply_calls += 1
        self._offer()
        return _APPLIED


def _make(entry_id: str = ENTRY) -> tuple[mod.PanelFilterReconciler, Any, World]:
    world = World()
    sessions = FakeSessions()
    hass = SimpleNamespace(
        data={DOMAIN: {DATA_TRANSPORT: sessions}}, world=world, sessions=sessions
    )
    return mod.PanelFilterReconciler(hass, entry_id), hass, world


@dataclass
class Prep:
    entry_id: str
    status: str
    reason: str | None = None


async def _fake_apply(prep: Any, *, transport: Any) -> Any:
    transport.world.apply_calls += 1
    if transport.world.nested is not None:
        transport.world.nested.append(await transport.world.nested_call())
    transport._offer()
    return _APPLIED


def _patched(world: World, prepared: Prep | None = None):
    async def prepare(hass: Any, entry_id: str) -> Prep:
        return prepared or Prep(entry_id, "prepared")

    return (
        patch.object(mod, "EntityFilterDelivery", FakeDelivery),
        patch.object(mod, "async_apply_prepared_handover", _fake_apply),
        patch.object(mod, "async_prepare_server_reconciliation", prepare),
    )


def _run(world: World, coro_factory: Any, prepared: Prep | None = None) -> Any:
    p1, p2, p3 = _patched(world, prepared)
    with p1, p2, p3:
        return asyncio.run(coro_factory())


ops = st.lists(
    st.tuples(
        st.sampled_from(["reconcile", "release", "swap", "end", "none"]),
        st.integers(0, 3),
        st.booleans(),
    ),
    max_size=14,
)


@settings(max_examples=60)
@given(ops)
def test_offer_accounting_follows_adapters_across_session_replacement(
    script: list[tuple[str, int, bool]],
) -> None:
    """Offers are summed across replaced sessions; last time follows the last offer.

    Promised by ``PanelFilterReconciler.offer_count`` ("Count offers across
    accepted-session replacements") and ``last_offered_at`` in
    ``entity_filter_reconciliation.py``; both also hold after delivery raises.
    """
    rec, hass, world = _make()
    hass.sessions[ENTRY] = FakeSession()
    expected_count = 0
    expected_time: float | None = None
    clock = 0.0

    async def drive() -> None:
        nonlocal expected_count, expected_time, clock
        for op, delta, raises in script:
            world.delta, world.raises = delta, raises
            if op == "swap":
                hass.sessions[ENTRY] = FakeSession()
                continue
            if op == "end":
                if ENTRY in hass.sessions:
                    hass.sessions[ENTRY].closed_at = 1.0
                continue
            if op == "none":
                hass.sessions.pop(ENTRY, None)
                continue
            live = ENTRY in hass.sessions and hass.sessions[ENTRY].closed_at is None
            try:
                result = await (
                    rec.async_reconcile()
                    if op == "reconcile"
                    else rec.async_release(current=lambda: True, authorize=_ok)
                )
            except RuntimeError:
                assert live
                result = None
            if live:
                if delta:
                    clock += 1.0
                    expected_count += delta
                    expected_time = clock
            else:
                assert result == FilterDeliveryResult(
                    "unavailable", "panel_unavailable"
                )
            assert rec.offer_count == expected_count
            assert rec.last_offered_at == expected_time

    _run(world, drive)


async def _ok() -> bool:
    return True


@settings(max_examples=40)
@given(st.sampled_from(["reconcile", "release"]), st.booleans())
def test_closed_reconciler_refuses_without_dispatch(op: str, had_session: bool) -> None:
    """After ``close`` every call answers unavailable/closed and dispatches nothing.

    Promised by ``close`` ("Stop future work") and the leading guard of
    ``async_reconcile`` and ``async_release`` in ``entity_filter_reconciliation.py``.
    """
    rec, hass, world = _make()
    if had_session:
        hass.sessions[ENTRY] = FakeSession()
    world.delta = 1

    async def drive() -> Any:
        if had_session:
            await rec.async_reconcile()
        rec.close()
        before = (world.apply_calls, rec.offer_count, rec.last_offered_at)
        res = await (
            rec.async_reconcile()
            if op == "reconcile"
            else rec.async_release(current=lambda: True, authorize=_ok)
        )
        assert (world.apply_calls, rec.offer_count, rec.last_offered_at) == before
        return res

    assert _run(world, drive) == FilterDeliveryResult("unavailable", "closed")
    assert all(a.closed for a in world.adapters)


@settings(max_examples=60)
@given(
    st.sampled_from(["prepared", "unavailable"]),
    st.booleans(),
    st.one_of(st.none(), st.text(min_size=1, max_size=8)),
)
def test_preparation_is_checked_before_dispatch(
    status: str, same_entry: bool, reason: str | None
) -> None:
    """A foreign or unprepared preparation is refused and never dispatched.

    Promised by ``async_reconcile`` in ``entity_filter_reconciliation.py``
    ("Offer a current prepared intent"): a different entry is
    ``handover_unavailable``, an unprepared one passes its reason through.
    The reconciler is usable again afterwards.
    """
    rec, hass, world = _make()
    hass.sessions[ENTRY] = FakeSession()
    prep = Prep(ENTRY if same_entry else "other-entry", status, reason)

    async def drive() -> tuple[Any, Any]:
        first = await rec.async_reconcile(prep)
        world.delta = 1
        second = await rec.async_reconcile()
        return first, second

    first, second = _run(world, drive)
    if not same_entry:
        assert first == FilterDeliveryResult("unavailable", "handover_unavailable")
        assert world.apply_calls == 1
    elif status != "prepared":
        assert first == FilterDeliveryResult("unavailable", reason)
        assert world.apply_calls == 1
    else:
        assert first == _APPLIED
        assert world.apply_calls == 2
    assert second == _APPLIED


@settings(max_examples=30)
@given(
    st.sampled_from(["reconcile", "release"]), st.sampled_from(["reconcile", "release"])
)
def test_nested_call_is_busy_and_flag_is_released(outer: str, inner: str) -> None:
    """A call made while another holds custody is busy; custody then frees.

    Promised by the ``_active`` guards in ``async_reconcile`` and
    ``async_release`` in ``entity_filter_reconciliation.py``, and by
    ``can_resume`` ("Require settled custody") returning False while active.
    """
    rec, hass, world = _make()
    session = FakeSession()
    hass.sessions[ENTRY] = session
    seen: list[Any] = []

    def make(kind: str) -> Any:
        if kind == "reconcile":
            return rec.async_reconcile()
        return rec.async_release(current=lambda: True, authorize=_ok)

    async def nested_call() -> Any:
        seen.append(rec.can_resume(session))
        return await make(inner)

    world.nested = []
    world.nested_call = nested_call

    async def drive() -> Any:
        if outer == "reconcile":
            result = await rec.async_reconcile()
        else:
            # release path: reuse the nested hook through the adapter
            adapter_release = FakeDelivery.async_release

            async def release(self: Any, *, current: Any, authorize: Any) -> Any:
                world.nested.append(await nested_call())
                return await adapter_release(self, current=current, authorize=authorize)

            with patch.object(FakeDelivery, "async_release", release):
                result = await rec.async_release(current=lambda: True, authorize=_ok)
        busy = list(world.nested)
        world.nested = None
        return result, rec.can_resume(session), busy

    (result, resumable, busy) = _run(world, drive)
    assert busy == [FilterDeliveryResult("unavailable", "busy")]
    assert result == _APPLIED
    assert seen == [False]
    assert resumable is True


@settings(max_examples=40)
@given(st.integers(1, 5))
def test_one_adapter_per_session_and_replaced_adapter_is_closed(swaps: int) -> None:
    """The same accepted session reuses one adapter; a new session replaces it.

    Promised by the class docstring ("A changed session gets a new adapter")
    and ``_current_transport`` in ``entity_filter_reconciliation.py``; the
    retired adapter is closed, the live one is not.
    """
    rec, hass, world = _make()

    async def drive() -> None:
        for _ in range(swaps):
            hass.sessions[ENTRY] = FakeSession()
            await rec.async_reconcile()
            await rec.async_reconcile()

    _run(world, drive)
    assert len(world.adapters) == swaps
    assert [a.closed for a in world.adapters] == [True] * (swaps - 1) + [False]
    assert rec.can_resume(hass.sessions[ENTRY]) is True


@settings(max_examples=30)
@given(st.booleans())
def test_closed_reconciler_cannot_resume_or_confirm_release(has_adapter: bool) -> None:
    """After ``close`` neither ``can_resume`` nor ``release_confirmed`` is True.

    Promised by ``can_resume`` and ``release_confirmed`` in
    ``entity_filter_reconciliation.py`` (both lead with a closed check).
    """
    rec, hass, world = _make()
    session = FakeSession()
    hass.sessions[ENTRY] = session

    async def drive() -> None:
        if has_adapter:
            await rec.async_reconcile()
        assert rec.can_resume(session) is True
        assert rec.release_confirmed(session) is has_adapter
        rec.close()
        assert rec.can_resume(session) is False
        assert rec.release_confirmed(session) is False

    _run(world, drive)
