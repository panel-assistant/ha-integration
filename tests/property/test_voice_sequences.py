"""Random orders of what a household does with the voice assistant.

Two panels in one room with two other speakers, for as many steps as Hypothesis
likes: a wake word, a stop, an announcement, a timer, a volume change by hand, a
lost connection, a restart. The rules are the owner's, taken from the design
notes, the website and the changelog, not from the code:

- a turn, an announcement or a ring nothing else touched is heard, whole and once;
- nobody hears an old reply in a new turn, or anything after they stopped it;
- once everything is quiet, nothing is left over: every panel is idle, every
  action has finished, and every other speaker is back at the level its owner chose;
- and then the next wake word and the next announcement work.
"""

from __future__ import annotations

import os
import tempfile
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

from .voice_world import TIMER_TAG, Panel, PlayedClient, Script, VoiceWorld

DEEP = os.environ.get("HYPOTHESIS_PROFILE") == "deep"
# Keeps two steps apart that no household does in the same millisecond.
OFF_BEAT = 0.217
# Sound already sent when something newer comes still plays for this long.
GRACE = 1.5
# The longest anything started before may need: a stalled download, a speaker
# that does not answer, a command that never ends and its follow-up.
QUIET = 75.0

panels = st.integers(0, 1)
moments = st.sampled_from([0.0, 0.1, 0.6, 1.7, 2.6, 4.5, 9.0, 9.0])
answers = st.builds(
    Script,
    speech=st.sampled_from([0, 1.0, 1.0]),
    reply=st.sampled_from([0, 2.0]),
)
spoken_to = st.builds(
    Script,
    speech=st.just(1.0),
    thinks=st.sampled_from([0.1, 0.5, 5.0]),
    reply=st.sampled_from([2.0, 2.0, 6.0]),
    early=st.booleans(),
    clip=st.sampled_from(["ok", "ok", "ok", "slow"]),
    question=st.booleans(),
    then=st.none() | answers,
)
# Said too long or not at all, not understood, or answered with trouble.
odd = st.builds(
    Script,
    speech=st.sampled_from([1.0, 1.0, 1.0, 0, 20.0]),
    hears=st.sampled_from(["ok", "ok", "ok", "nothing", "error"]),
    thinks=st.sampled_from([0.1, 5.0]),
    reply=st.sampled_from([2.0, 2.0, 0]),
    early=st.booleans(),
    clip=st.sampled_from(["ok", "slow", "pauses", "fails", "stalls", "empty"]),
    question=st.booleans(),
    then=st.none() | answers,
)
# Most turns are answered, so most steps that follow meet a real answer.
scripts = spoken_to | spoken_to | odd


def holds(broken: list[str]) -> None:
    """Fail with every broken rule in words."""
    if broken:
        raise AssertionError("; ".join(broken))


class VoiceSequences(RuleBasedStateMachine):
    """A room with two panels, and everything a household does there."""

    def __init__(self) -> None:
        super().__init__()
        self._dir = tempfile.TemporaryDirectory()
        self.world = self.make_world(Path(self._dir.name))
        self.world.__enter__()
        self.restarts = 0
        self.timers: list[tuple[Panel, float]] = []

    def make_world(self, config_dir: Path) -> VoiceWorld:
        return VoiceWorld(config_dir)

    def teardown(self) -> None:
        try:
            self.settle()
            self.probe()
        finally:
            self.world.__exit__(None, None, None)
            self._dir.cleanup()

    # What the house is like.

    @initialize(
        latency=st.sampled_from([0.0, 0.02, 0.3]),
        streams=st.lists(st.sampled_from([True, True, False]), min_size=2, max_size=2),
    )
    def house(self, latency: float, streams: list[bool]) -> None:
        self.furnish(latency, streams)

    def furnish(self, latency: float, streams: list[bool]) -> None:
        PlayedClient.drains_in = 0.01 + latency
        for panel, stream in zip(self.world.panels, streams, strict=True):
            panel.latency = latency
            panel.streams = stream
            self.world.call(panel.lose_link)
        self.world.connect_all()

    # What people do.

    def _ready(self, index: int) -> Panel:
        """The panel, connected and listening for its wake word."""
        panel = self.world.panels[index]
        panel.touched += 1
        if not panel.voice_on:
            panel.voice_on = True
            self.world.call(panel.configure)
            self.world.home.pass_time(1)
        if panel.link is None:
            self.world.call(panel.connect)
        if self.world.state(panel) in ("unavailable", "missing"):
            self.world.home.pass_time(3)
        return panel

    @rule(index=panels, script=scripts, then=moments)
    def wake(self, index: int, script: Script, then: float) -> None:
        self.begin(self._ready(index), script)
        self.world.home.pass_time(then)

    def begin(self, panel: Panel, script: Script) -> None:
        if panel.turn is not None and self.world.now - panel.turn.at < 0.1:
            self.world.home.pass_time(0.1)  # no finger is quicker
        if panel.run is not None:
            self.world.call(panel.stop)
            # The app says both in one breath.
            self.world.home.pass_time(0)
        self.world.call(lambda: panel.begin(script))

    @rule(
        index=panels,
        script=scripts,
        at=moments,
        what=st.sampled_from(["drops out", "loses a player", "is begun again"]),
        then=moments,
    )
    def disturb_a_turn(
        self, index: int, script: Script, at: float, what: str, then: float
    ) -> None:
        """The steps that most often went wrong, right after one another."""
        self.wake(index, script, at)
        if what == "drops out":
            self.lose_the_connection(index, noticed_in=20.0, away=0.2, then=then)
        elif what == "loses a player":
            self.radio(1, "reachable", then)
        else:
            self.turn_the_knob(0.4)
            self.wake(index, script, then)

    @rule(index=panels, player=st.booleans(), then=moments)
    def stop(self, index: int, player: bool, then: float) -> None:
        panel = self.world.panels[index]
        panel.touched += 1
        self.world.call(lambda: panel.stop(player=player))
        self.world.home.pass_time(then)

    @rule(
        who=st.sampled_from([[0], [1], [0, 1]]),
        seconds=st.sampled_from([1.0, 3.0]),
        fate=st.sampled_from(["ok", "ok", "ok", "slow", "fails", "stalls"]),
        chime=st.booleans(),
        question=st.booleans(),
        answer=answers,
        then=moments,
    )
    def announce(
        self,
        who: list[int],
        seconds: float,
        fate: str,
        chime: bool,
        question: bool,
        answer: Script,
        then: float,
    ) -> None:
        self.world.home.pass_time(OFF_BEAT)
        # Nor in the instant a timer finishes.
        while any(abs(due - self.world.now) < 0.3 for _, due in self.timers):
            self.world.home.pass_time(OFF_BEAT)
        self.world.answer = answer
        self.world.announce(
            [self.world.panels[index] for index in who],
            seconds,
            fate=fate,
            chime=chime,
            question=question,
        )
        self.world.home.pass_time(then)

    @precondition(lambda self: any(c.done_at is None for c in self.world.calls))
    @rule(then=moments)
    def stop_the_script(self, then: float) -> None:
        """The automation behind the last announcement is stopped."""
        call = [c for c in self.world.calls if c.done_at is None][-1]
        call.clean, call.stopped_at = False, self.world.now
        self.world.call(call.task.cancel)
        self.world.home.pass_time(then)

    @rule(
        index=panels,
        seconds=st.sampled_from([1, 3, 8]),
        name=st.sampled_from([None, "tea"]),
        then=moments,
    )
    def timer(self, index: int, seconds: int, name: str | None, then: float) -> None:
        panel = self._ready(index)
        due = self.world.now + seconds
        # Two that finish in the same instant are left out: only an exact tie
        # while a turn runs leaves a ring nobody can stop (see the funnel).
        if all(abs(due - other) > 0.5 for who, other in self.timers if who is panel):
            self.world.start_timer(panel, seconds, name)
            self.timers.append((panel, due))
        self.world.home.pass_time(then)

    @rule(
        index=panels,
        # Before it, and as its first or its second ring is being prepared.
        at=st.sampled_from([0.6, 0.96, 1.05, 1.1, 5.7]),
        script=scripts,
        then=moments,
    )
    def speak_as_a_timer_rings(
        self, index: int, at: float, script: Script, then: float
    ) -> None:
        self.timer(index, 1, None, at)
        self.wake(index, script, then)

    @rule(level=st.sampled_from([0.4, 0.8, 1.0]))
    def turn_the_knob(self, level: float) -> None:
        radio = self.world.radios[0]
        # Never in the moment the radio is told something, or takes to do it.
        self.world.home.pass_time(OFF_BEAT)
        while radio.changing:
            self.world.home.pass_time(1)
        if radio.reachable and radio.playing:
            radio.level = radio.chosen = level
            self.world.changed(radio)

    @rule(
        which=panels,
        what=st.sampled_from(["playing", "reachable", "slow"]),
        then=moments,
    )
    def radio(self, which: int, what: str, then: float) -> None:
        """A radio is switched off or on, loses its power, or answers slowly."""
        radio = self.world.radios[which]
        if what == "slow":
            radio.answers_in = 0.05 if radio.answers_in > 1 else 2.0
        else:
            setattr(radio, what, not getattr(radio, what))
        self.world.changed(radio)
        self.world.home.pass_time(then)

    # What goes wrong.

    @rule(
        index=panels,
        noticed_in=st.sampled_from([0.0, 20.0]),
        away=st.sampled_from([0.2, 3.0, 30.0]),
        then=moments,
    )
    def lose_the_connection(
        self, index: int, noticed_in: float, away: float, then: float
    ) -> None:
        panel = self.world.panels[index]
        panel.touched += 1
        self.world.call(lambda: panel.lose_link(noticed_in))
        self.world.home.pass_time(away)
        self.world.call(panel.connect)
        self.world.home.pass_time(then)

    @rule(index=panels, then=moments)
    def break_the_player(self, index: int, then: float) -> None:
        panel = self.world.panels[index]
        panel.touched += 1
        self.world.call(lambda: panel.spawn(panel.reset_player()))
        self.world.home.pass_time(then)

    @rule(index=panels, then=moments)
    def jam_the_speaker(self, index: int, then: float) -> None:
        """The app cannot reserve its speaker for streamed speech, or can again."""
        panel = self.world.panels[index]
        panel.touched += 1
        panel.speaker_works = not panel.speaker_works
        panel.upset_at = self.world.now
        self.world.home.pass_time(then)

    @rule(index=panels, then=moments)
    def switch_voice(self, index: int, then: float) -> None:
        panel = self.world.panels[index]
        panel.touched += 1
        panel.voice_on = not panel.voice_on
        if not panel.voice_on:
            self.world.call(panel.stop)
        self.world.call(panel.configure)
        self.world.home.pass_time(then)

    @precondition(lambda self: self.restarts == 0)
    @rule(clean=st.booleans(), away=st.sampled_from([5.0, 60.0]))
    def restart_home_assistant(self, clean: bool, away: float) -> None:
        self.restarts += 1
        # Between a question and its answer the room is held for 4 s; a restart
        # inside those seconds is left out. So is one in the moment a player takes
        # to do as it is told, or a wake word to be answered.
        self.world.home.pass_time(OFF_BEAT)
        while clean and (
            any(map(self.world.holds_for_an_answer, self.world.panels))
            or any(radio.changing for radio in self.world.radios)
            or any(self.world.now - t.at < 1 for t in self.world.turns.values())
        ):
            self.world.home.pass_time(1)
        for panel in self.world.panels:
            panel.touched += 1
        self.world.restart(clean=clean, away=away)
        for radio in self.world.radios:
            # A power cut, or a player that is off meanwhile, takes with it what
            # the player was at (see the funnel); somebody turns it up again.
            if not clean or not (radio.playing and radio.reachable):
                radio.level, radio.muted = radio.chosen, False
                self.world.changed(radio)

    @rule(index=panels)
    def reload_the_panel(self, index: int) -> None:
        panel = self.world.panels[index]
        panel.touched += 1
        self.world.reload(panel)

    @rule(seconds=st.sampled_from([0.3, 2.0, 4.2, 15.0]))
    def wait(self, seconds: float) -> None:
        self.world.home.pass_time(seconds)

    # What must hold at any time.

    @invariant()
    def nothing_old_is_heard(self) -> None:
        holds(self.world.wrongs(GRACE))

    # What must hold once it is quiet.

    def settle(self) -> None:
        world = self.world
        for radio in world.radios:
            radio.reachable = radio.playing = True
            radio.answers_in = 0.05
            world.changed(radio)
        for panel in world.panels:
            if not panel.speaker_works:
                panel.speaker_works, panel.upset_at = True, world.now
            if not panel.voice_on:
                panel.voice_on = True
                world.call(panel.configure)
            world.call(panel.connect)
            panel.attended = True
        world.home.pass_time(QUIET)
        holds(world.wrongs(GRACE))
        holds(world.left_over())
        holds(world.missing())

    def probe(self) -> None:
        """The wake word and an announcement work again, and lower the room once."""
        world = self.world
        for panel in world.panels:
            turn = world.call(partial(panel.begin, Script(speech=1.0, reply=2.0)))
            assert turn is not None, f"{panel.name} does not take the wake word"
            world.home.pass_time(15)
            assert turn.clean, f"{panel.name} was disturbed in {turn}"
            assert turn.lowered, f"{panel.name} did not lower the room in {turn}"
        world.announce(world.panels, 2.0)
        world.home.pass_time(15)
        holds(world.wrongs(GRACE))
        holds(world.left_over())
        holds(world.missing())


VoiceSequences.TestCase.settings = settings(
    # Each played house keeps some memory: search deeper by running this again.
    max_examples=400 if DEEP else 60,
    stateful_step_count=25 if DEEP else 15,
    deadline=None,
    # A failure prints its steps as they ran; only a deep search shortens them.
    phases=(Phase.generate, Phase.shrink) if DEEP else (Phase.generate,),
)
test_random_orders_of_voice_steps: Any = VoiceSequences.TestCase


@pytest.fixture
def world(tmp_path: Path) -> Any:
    with VoiceWorld(tmp_path) as world:
        yield world


@pytest.mark.parametrize("early", [False, True])
def test_a_reply_is_heard_whole_when_its_agent_uses_a_slow_tool_in_the_middle(
    world: VoiceWorld, early: bool
) -> None:
    panel = world.panels[0]
    script = Script(reply=5.0, early=early, clip="pauses", question=True, then=Script())
    turn = world.call(lambda: panel.begin(script))
    assert turn is not None
    world.home.pass_time(40)
    assert turn.ended and turn.error is None
    assert turn.reply is not None and world.heard(panel, turn.reply.tag) > 4.9
    assert len(world.turns) == 2  # and the answer to its question was listened to


def test_a_panel_listens_again_when_the_rest_of_a_reply_never_comes(
    world: VoiceWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tests.property.voice_world.TOOL_TAKES", 3600)
    panel = world.panels[0]
    turn = world.call(lambda: panel.begin(Script(early=True, clip="pauses")))
    assert turn is not None
    world.home.pass_time(25)
    assert turn.ended and turn.error == "failed"
    after = world.call(lambda: panel.begin(Script()))
    world.home.pass_time(10)
    assert after is not None and after.ended and after.error is None


def test_the_room_is_as_loud_after_home_assistant_restarts_in_a_conversation(
    world: VoiceWorld,
) -> None:
    world.call(lambda: world.panels[0].begin(Script(thinks=5.0)))
    world.home.pass_time(4)
    assert all(radio.quieter for radio in world.radios)
    world.restart(clean=True, away=30)
    world.home.pass_time(30)
    holds(world.left_over())


@pytest.mark.parametrize("after", [1.1, 5.7])  # the first round, and the second
def test_a_wake_word_said_as_a_timer_is_about_to_ring_is_answered(
    world: VoiceWorld, monkeypatch: pytest.MonkeyPatch, after: float
) -> None:
    monkeypatch.setattr(PlayedClient, "drains_in", 0.01)  # a random house may set it
    panel = world.panels[0]
    world.start_timer(panel, 1, None)
    world.home.pass_time(after)
    turn = world.call(lambda: panel.begin(Script()))
    assert turn is not None
    world.home.pass_time(7)
    assert turn.ended
    assert turn.reply is not None and world.heard(panel, turn.reply.tag) > 1.9
    # Nobody had heard the timer yet, or its ring has been answered.
    panel.attended = True
    world.home.pass_time(10)
    assert (panel.sounds[-1].tag == TIMER_TAG) == (after < 2)
