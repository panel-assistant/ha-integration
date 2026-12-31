"""Random orders of calls between rooms, beside everything else said to a panel.

Everything in ``test_broadcast_sequences``, and people who call a room from a phone
or from another panel. The rules are the owner's:

- the chosen panels ring until one answers, for 30 s at most, and only that one is
  let into the call; a busy one does not ring, and Decline is for that room only;
- whoever hangs up, or whose connection goes, ends it at both ends, and each is
  told once;
- a timer that finishes in a call sounds once and rings on after it, and answering
  a call stops a timer that rings;
- nothing of a call is left once it is over, and the panel can be called again.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, settings
from hypothesis import strategies as st
from hypothesis.stateful import rule

from custom_components.panel_assistant import calls

from .call_world import CallRoom, CallWorld
from .test_broadcast_sequences import BroadcastSequences, rooms
from .test_voice_sequences import DEEP, OFF_BEAT, holds, moments
from .voice_world import TIMER_TAG, VoiceWorld


class CallSequences(BroadcastSequences):
    """A house whose people also call one another."""

    world: CallWorld

    # Played with voice and Broadcast already; without them most steps are calls.
    radio = turn_the_knob = disturb_a_turn = None  # type: ignore[assignment]
    mute = jam_the_speaker = break_the_player = None  # type: ignore[assignment]
    switch_voice = reload_the_panel = stop_the_script = None  # type: ignore[assignment]

    def make_world(self, config_dir: Path) -> VoiceWorld:
        return CallWorld(config_dir)

    @rule(who=st.integers(0, 4), which=rooms, then=moments)
    def call_rooms(self, who: int, which: list[int], then: float) -> None:
        world = self.world
        world.home.pass_time(OFF_BEAT)
        card, chosen = world.cards[who], [world.panels[index] for index in which]
        if any(room is not card.source for room in chosen):
            world.place(card, chosen)
        world.home.pass_time(then)

    @rule(index=st.integers(0, 2), then=moments)
    def answer(self, index: int, then: float) -> None:
        self.world.answer_call(self.world.panels[index])
        self.world.home.pass_time(then)

    @rule(
        who=st.integers(0, 4),
        index=st.integers(0, 2),
        which=rooms,
        rings=moments,
        what=st.sampled_from(
            [
                "nothing",
                "goes on",
                "answered in error",
                "timer",
                "caller's timer",
                "ringing timer",
                "panel leaves",
                "caller leaves",
            ]
        ),
        noticed_in=st.sampled_from([0.0, 0.0, 20.0]),
        then=moments,
    )
    def talk(
        self,
        who: int,
        index: int,
        which: list[int],
        rings: float,
        what: str,
        noticed_in: float,
        then: float,
    ) -> None:
        """A call that is answered, and what most often happens in one."""
        world = self.world
        room, card = world.panels[index], world.cards[who]
        if card is room.card:
            return
        for other in (card, room.card):
            world.hang_up(other)  # nobody is in two calls
        if what == "ringing timer":
            self.timer(index, 1, None, 2.6)
        self.call_rooms(who, sorted({index, *which}), rings)
        self.answer(index, 0.0 if what == "answered in error" else 0.6)
        if what == "answered in error":  # and left before Home Assistant says so
            world.hang_up(room.card)
        elif what == "timer":
            self.timer(index, 3, None, then)
        elif what == "caller's timer" and card.source is not None:
            self.timer(who - len(world.phones), 3, None, then)
        elif what == "goes on":  # for longer than it may ring
            world.home.pass_time(35)
        elif what.endswith("leaves"):
            gone = room.card if what.startswith("panel") else card
            world.call(partial(gone.leave, noticed_in))
        world.home.pass_time(then)

    @rule(index=st.integers(0, 2), then=moments)
    def decline(self, index: int, then: float) -> None:
        self.world.decline(self.world.panels[index])
        self.world.home.pass_time(then)

    @rule(who=st.integers(0, 4), then=moments)
    def hang_up(self, who: int, then: float) -> None:
        self.world.hang_up(self.world.cards[who])
        self.world.home.pass_time(then)

    def settle(self) -> None:
        for card in self.world.cards:
            self.world.hang_up(card)
        super().settle()

    def probe(self) -> None:
        super().probe()
        world = self.world
        for index, room in enumerate(world.panels):
            call_through_two_timers(world, world.panels[index - 1], room)
        holds(world.wrongs(1.5))
        holds(world.left_over())


def call_through_two_timers(world: CallWorld, caller: CallRoom, room: CallRoom) -> None:
    """One panel calls another, and a timer finishes at each while they talk."""
    both = (caller, room)

    began = world.now

    def rang(panel: CallRoom) -> int:
        return sum(s.tag == TIMER_TAG and s.start > began for s in panel.sounds)

    for panel in both:
        panel.attended = False
    call = world.place(caller.card, [room])
    assert call is not None, f"{caller.name}'s Call button does nothing"
    world.home.pass_time(3)
    assert room.ringing is not None, f"{room.name} does not ring"
    world.answer_call(room)
    world.home.pass_time(1)
    assert call.answered == room.entry_id, f"{room.name} was not let in"
    for panel in both:
        world.start_timer(panel, 2, None)
    world.home.pass_time(12)
    for panel in both:
        assert rang(panel) == 1, f"{panel.name}'s timer rang {rang(panel)} times"
    world.hang_up(room.card)
    world.home.pass_time(10)
    for panel in both:
        assert rang(panel) > 1, f"{panel.name}'s timer rang no more after the call"
        panel.attended = True
    world.home.pass_time(8)
    assert call.results == {room.entry_id: calls.ROOM_ANSWERED}


CallSequences.TestCase.settings = settings(
    max_examples=300 if DEEP else 30,
    stateful_step_count=25 if DEEP else 15,
    deadline=None,
    phases=(Phase.generate, Phase.shrink) if DEEP else (Phase.generate,),
)
test_random_orders_of_calls: Any = CallSequences.TestCase


@pytest.fixture
def world(tmp_path: Path) -> Any:
    with CallWorld(tmp_path) as world:
        yield world


def test_a_call_is_answered_in_one_of_the_rooms_that_ring(world: CallWorld) -> None:
    call = world.place(world.phones[0], world.panels)
    assert call is not None
    world.home.pass_time(25)
    assert all(room.ringing for room in world.panels)
    world.answer_call(world.panels[2])
    world.home.pass_time(1)
    assert call.answered == world.panels[2].entry_id
    assert not any(room.ringing for room in world.panels)
    world.hang_up(world.panels[2].card)
    world.home.pass_time(1)
    assert call.results == {
        room.entry_id: calls.ROOM_ANSWERED
        if room is world.panels[2]
        else calls.ROOM_NO_ANSWER
        for room in world.panels
    }
    holds(world.wrongs(1.5) + world.missing() + world.left_over())


def test_a_call_rings_for_30_s_and_a_decline_is_for_one_room(world: CallWorld) -> None:
    declines, *others = world.panels
    call = world.place(world.phones[0], world.panels)
    assert call is not None
    world.home.pass_time(2)
    world.decline(declines)
    world.home.pass_time(27)
    assert declines.ringing is None
    assert all(room.ringing for room in others)
    world.home.pass_time(2)
    assert not any(room.ringing for room in others)
    assert call.results == {
        room.entry_id: calls.ROOM_DECLINED if room is declines else calls.ROOM_NO_ANSWER
        for room in world.panels
    }
    holds(world.wrongs(1.5) + world.missing() + world.left_over())


def test_a_panel_that_calls_or_talks_is_not_rung_and_cannot_call(
    world: CallWorld,
) -> None:
    caller, room, other = world.panels
    phone = world.phones[0]
    call = world.place(caller.card, [room])
    assert call is not None
    world.home.pass_time(0.6)
    for busy in ([caller], [caller, room]):
        world.place(phone, [*busy, other])
        world.home.pass_time(2)
        assert caller.ringing is None and other.ringing is not None
        world.hang_up(phone)
        world.home.pass_time(1)
        world.answer_call(room)
        world.home.pass_time(1)
    refused = world.place(room.card, [other])
    world.home.pass_time(1)
    assert refused is not None and refused.caller.refused is not None
    assert call.goes_on(world.now) and other.ringing is None
    holds(world.wrongs(1.5) + world.missing())


def test_a_timer_rings_once_at_either_end_of_a_call_and_on_after_it(
    world: CallWorld,
) -> None:
    call_through_two_timers(world, world.panels[0], world.panels[2])
    holds(world.wrongs(1.5) + world.left_over())
