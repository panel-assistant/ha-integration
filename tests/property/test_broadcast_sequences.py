"""Random orders of broadcasts, wake words and everything else at three panels.

Everything a household does in ``test_voice_sequences``, and beside it people who
hold the Broadcast button, on two phones and on the panels' own dashboards, and
who say a wake word that two panels hear. The rules are the owner's:

- what is said plays in the rooms chosen for that press and nowhere else, after
  the chime and only once somebody is heard, and stops soon after the finger lifts;
- each press has one result, soon, that says of every room what really happened;
- a panel's microphone is closed once the press is over, and the button works again;
- of the panels that hear one wake word, the one that heard it best answers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, settings
from hypothesis import strategies as st
from hypothesis.stateful import initialize, rule

from .broadcast_world import TRIMMED, BroadcastWorld, Press
from .test_voice_sequences import (
    DEEP,
    OFF_BEAT,
    VoiceSequences,
    holds,
    moments,
    scripts,
)
from .voice_world import TIMER_TAG, Panel, PlayedClient, Script, VoiceWorld

rooms = st.sampled_from([[0], [2], [0, 1], [0, 2], [0, 1, 2], [0, 1, 2]])
# How long the button is held; half a second and less is a slip or a tap.
helds = st.sampled_from([0.0, 0.15, 0.5, 2.0, 2.0, 6.0])


class BroadcastSequences(VoiceSequences):
    """A house with three panels, two phones, and everything done with them."""

    world: BroadcastWorld

    def make_world(self, config_dir: Path) -> VoiceWorld:
        return BroadcastWorld(config_dir)

    @initialize(
        latency=st.sampled_from([0.0, 0.02, 0.3]),
        streams=st.lists(
            st.sampled_from([True, True, True, False]), min_size=3, max_size=3
        ),
    )
    def house(self, latency: float, streams: list[bool]) -> None:
        for card in self.world.cards:
            card.latency = latency
        self.furnish(latency, streams)

    @rule(
        who=st.integers(0, 4),
        which=rooms,
        held=helds,
        speaks=st.sampled_from([True, True, True, False]),
        then=moments,
    )
    def hold_the_button(
        self, who: int, which: list[int], held: float, speaks: bool, then: float
    ) -> None:
        world = self.world
        world.home.pass_time(OFF_BEAT)
        chosen = [world.panels[index] for index in which]
        card = world.cards[who]
        if any(room is not card.source for room in chosen):
            world.press(card, chosen, held, speaks=speaks)
        world.home.pass_time(then)

    @rule(who=st.integers(0, 4), then=moments)
    def close_the_page(self, who: int, then: float) -> None:
        self.world.call(self.world.cards[who].leave)
        self.world.home.pass_time(then)

    def begin(self, panel: Panel, script: Script) -> None:
        """A busy panel does not hear its wake word: somebody touches it."""
        self.world.tapping = panel.run is not None
        super().begin(panel, script)
        self.world.tapping = False

    @rule(
        script=scripts,
        levels=st.sampled_from([(0.7, 0.4), (0.4, 0.7)]),
        then=moments,
    )
    def say_the_wake_word(
        self, script: Script, levels: tuple[float, float], then: float
    ) -> None:
        for index in (0, 1):
            self._ready(index)
        self.world.say_the_wake_word(script, levels)
        self.world.home.pass_time(then)

    @rule(index=st.integers(0, 2))
    def mute(self, index: int) -> None:
        room = self.world.panels[index]
        room.touched += 1
        room.muted = not room.muted

    @rule(away=st.sampled_from([0.2, 3.0, 30.0]), then=moments)
    def lose_the_study(self, away: float, then: float) -> None:
        self.lose_the_connection(2, noticed_in=0.0, away=away, then=then)

    def probe(self) -> None:
        world = self.world
        for room in world.panels:
            room.muted = False
        super().probe()
        world.say_the_wake_word(Script(speech=1.0, reply=2.0), (0.4, 0.7))
        world.home.pass_time(15)
        for card in world.cards:
            press = world.press(card, world.panels, 2.0, speaks=True)
            assert press is not None, f"{card.name}'s button does nothing"
            world.home.pass_time(7)
            assert press.result is not None, f"{card.name} waits for a result"
            assert _results(press) == {
                room.name: "played" if room.streams else "offline"
                for room in press.rooms
            }
        holds(world.wrongs(1.5))
        holds(world.left_over())
        holds(world.missing())


BroadcastSequences.TestCase.settings = settings(
    max_examples=300 if DEEP else 40,
    stateful_step_count=25 if DEEP else 15,
    deadline=None,
    phases=(Phase.generate, Phase.shrink) if DEEP else (Phase.generate,),
)
test_random_orders_of_broadcasts: Any = BroadcastSequences.TestCase


@pytest.fixture
def world(tmp_path: Path) -> Any:
    with BroadcastWorld(tmp_path) as world:
        yield world


def _results(press: Press | None) -> dict[str, str]:
    assert press is not None and press.result is not None
    return {room.name: press.result["rooms"][room.entry_id] for room in press.rooms}


def test_a_broadcast_plays_whole_in_each_chosen_room(world: BroadcastWorld) -> None:
    press = world.press(world.phones[0], world.panels, 2.0, speaks=True)
    world.home.pass_time(10)
    assert _results(press) == dict.fromkeys(("Attic", "Porch", "Study"), "played")
    holds(world.wrongs(1.5) + world.missing() + world.left_over())


@pytest.mark.parametrize("after", [0.0, 3.4])  # before it rings, and between rounds
def test_a_timer_rings_only_after_a_broadcast(
    world: BroadcastWorld, after: float
) -> None:
    room = world.panels[0]
    world.start_timer(room, 1, None)
    world.home.pass_time(after)
    press = world.press(world.phones[0], [room], 6.0, speaks=True)
    assert press is not None
    world.home.pass_time(15)
    assert _results(press) == {"Attic": "played"}
    assert world.heard(room, press.clip.tag) > 6 - TRIMMED - 0.15
    assert room.sounds[-1].tag == TIMER_TAG
    holds(world.wrongs(1.5))


# Home Assistant waits 0.25 s for another panel that shares the wake word.
# The round due at 1 s is sent at 1.2 s: it is begun, or only sent, in the wait.
@pytest.mark.parametrize("after", [0.96, 1.05])
def test_a_timer_does_not_ring_while_the_panel_that_answers_is_chosen(
    world: BroadcastWorld, monkeypatch: pytest.MonkeyPatch, after: float
) -> None:
    monkeypatch.setattr(PlayedClient, "drains_in", 0.01)  # a random house may set it
    panel = world.panels[0]
    world.start_timer(panel, 1, None)
    world.home.pass_time(after)
    turn = world.call(lambda: panel.begin(Script()))
    assert turn is not None
    world.home.pass_time(10)
    assert turn.ended, "the ring ended the turn"
    assert turn.reply is not None and world.heard(panel, turn.reply.tag)
