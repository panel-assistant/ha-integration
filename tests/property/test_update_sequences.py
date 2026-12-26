"""Random orders of the events a panel update and its Repairs can meet.

``test_panel_updates.py`` and the update Repair tests each walk one order of
events. This walks random ones: builds offered, installed, unanswered, refused
or lost; panels back on the old or the new build, or gone; the owner's Try
again, Clear error and Ignore; Home Assistant restarted or cut off at any
moment; panels removed. The rules it holds Panel Assistant to are the ones
promised at the top of ``panel_updates.py`` and ``device_setup.py``.

``update_world`` plays the panels. A failing run prints its sequence, step by
step; the deep profile (see ``conftest.py``) also shortens it, which can take
longer than a test may run in CI.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from functools import partial, wraps
from typing import Any

import pytest
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Event, callback
from hypothesis import HealthCheck, Phase, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.panel_assistant.panel_operations import panel_operation_active
from custom_components.panel_assistant.update import HaPaneldUpdateEntity

from .update_world import NEWER, NEWEST, OLD, PAIRED, FakePanel, Fate, Room, World

PANELS = st.integers(0, 1)
FATES = st.sampled_from(Fate)
RELEASES = (PAIRED, NEWER, NEWEST)


class Trouble(Enum):
    """What keeps a panel from finishing its updates, until it is well again."""

    NONE = "nothing"
    BLANK_HOME = "its dashboard does not show"
    SETUP = "its setup cannot be finished"
    WEBVIEW_DEFERRED = "it puts its WebView step off"
    WEBVIEW_REFUSED = "it refuses its WebView step"


def _present(_world: World, panel: FakePanel) -> bool:
    return panel.present


def _idle(world: World, panel: FakePanel) -> bool:
    return panel.present and world.idle(panel)


def _offered(world: World, panel: FakePanel) -> bool:
    return panel.online and world.offers(panel)


def _not_the_last(world: World, panel: FakePanel) -> bool:
    return panel.present and len(world.present()) > 1


def _can_still_install(_world: World, panel: FakePanel) -> bool:
    return panel.present and panel.may_still_install() is not None


def _online(_world: World, panel: FakePanel) -> bool:
    return panel.online


def _repair_shown(world: World, panel: FakePanel) -> bool:
    return world.update_repair(panel) is not None


def _setup_shown(world: World, panel: FakePanel) -> bool:
    return panel.present and world.shown(world.setup_issue_id(panel))


type Able = Callable[[World, FakePanel], bool]


def panel_rule(able: Able, **choices: Any) -> Any:
    """A step for a panel that ``able`` allows, and only drawn when there is one."""

    def decorate(step: Callable[..., None]) -> Any:
        @wraps(step)
        def run(self: UpdateSequences, index: int, **chosen: Any) -> None:
            panels = [p for p in self.world.panels if able(self.world, p)]
            step(self, panels[index % len(panels)], **chosen)

        # Hypothesis reads the arguments of the step it is given.
        del run.__wrapped__
        return precondition(
            lambda self: any(able(self.world, panel) for panel in self.world.panels)
        )(rule(index=PANELS, **choices)(run))

    return decorate


class UpdateSequences(RuleBasedStateMachine):
    """Two panels, one owner and one Home Assistant."""

    config_dirs: Any

    def __init__(self) -> None:
        super().__init__()
        self.world = World(self.config_dirs())
        self.world.__enter__()

    def teardown(self) -> None:
        try:
            self.all_ends_well()
        finally:
            self.world.__exit__(None, None, None)

    # Offers.

    @initialize(
        released=st.integers(0, 2),
        automatic=st.booleans(),
        fates=st.tuples(FATES, FATES),
    )
    def begin(self, released: int, automatic: bool, fates: tuple[Fate, Fate]) -> None:
        for panel, fate in zip(self.world.panels, fates, strict=True):
            panel.fate = fate
        for build in RELEASES[:released]:
            self.world.offer(build)
        self.world.set_automatic(automatic)

    @precondition(lambda self: len(self.world.releases) < len(RELEASES))
    @rule()
    def a_release_is_offered(self) -> None:
        self.world.offer(RELEASES[len(self.world.releases)])

    @rule()
    def owner_switches_automatic_updates(self) -> None:
        self.world.set_automatic(not self.world.automatic)

    # Installs, and what becomes of them.

    @precondition(lambda self: self.world.automatic)
    @panel_rule(_present, fate=FATES)
    def next_install_will(self, panel: FakePanel, fate: Fate) -> None:
        panel.fate = fate

    @panel_rule(_offered, fate=FATES)
    def owner_installs(self, panel: FakePanel, fate: Fate) -> None:
        panel.fate = fate
        self.world.start(self.world.install(panel))
        self.world.home.pass_time(1)

    @precondition(lambda self: not self.world.automatic)
    @panel_rule(_offered)
    def owner_skips_the_release(self, panel: FakePanel) -> None:
        self.world.start(self.world.skip(panel))
        self.world.home.pass_time(1)

    # Time, the network and power.

    @rule(seconds=st.sampled_from((5, 45, 130, 300, 700)))
    def time_passes(self, seconds: int) -> None:
        self.world.home.pass_time(seconds)

    @panel_rule(_present, away=st.sampled_from((3, 90, 400)))
    def panel_restarts_on_its_build(self, panel: FakePanel, away: int) -> None:
        self.world.call(partial(panel.restart, panel.build, away=away))
        self.world.home.pass_time(5)

    @panel_rule(_can_still_install)
    def panel_comes_back_on_the_build_it_was_sent(self, panel: FakePanel) -> None:
        build = panel.may_still_install()
        self.world.call(partial(panel.restart, build, away=3))
        self.world.home.pass_time(5)

    @panel_rule(_online)
    def panel_loses_power(self, panel: FakePanel) -> None:
        self.world.call(panel.lose_power)
        self.world.home.pass_time(5)

    @panel_rule(_present, trouble=st.sampled_from(Trouble))
    def panel_has(self, panel: FakePanel, trouble: Trouble) -> None:
        panel.home_ready = trouble is not Trouble.BLANK_HOME
        panel.setup_ready = trouble is not Trouble.SETUP
        panel.webview_reason = {
            Trouble.WEBVIEW_DEFERRED: "webview_deferred",
            Trouble.WEBVIEW_REFUSED: "refused",
        }.get(trouble)

    @panel_rule(_present, room=st.sampled_from(Room))
    def panel_has_room_for(self, panel: FakePanel, room: Room) -> None:
        panel.room = room

    @rule(clean=st.booleans(), seconds=st.sampled_from((5, 120)))
    def home_assistant_restarts(self, clean: bool, seconds: int) -> None:
        before = self.settled_repairs()
        self.world.go_down(clean=clean, seconds=seconds)
        after = self.settled_repairs()
        assert before == {name: after.get(name) for name in before}
        self.world.home.pass_time(5)

    @panel_rule(_idle, seconds=st.sampled_from((30, 400)))
    def something_else_uses_the_panel(self, panel: FakePanel, seconds: int) -> None:
        self.world.occupy(panel, seconds)

    @panel_rule(_present)
    def panel_entry_reloads(self, panel: FakePanel) -> None:
        self.world.reload(panel)

    @panel_rule(_not_the_last)
    def owner_removes_the_panel(self, panel: FakePanel) -> None:
        self.world.remove(panel)

    # The owner and the Repairs.

    @panel_rule(_repair_shown, fate=FATES)
    def owner_tries_again(self, panel: FakePanel, fate: Fate) -> None:
        panel.fate = fate
        self.world.try_again(panel)

    @panel_rule(_repair_shown)
    def owner_clears_the_error(self, panel: FakePanel) -> None:
        self.world.clear_error(panel)

    @panel_rule(_repair_shown)
    def owner_ignores_the_repair(self, panel: FakePanel) -> None:
        self.world.ignore(panel)

    @panel_rule(_setup_shown)
    def owner_finishes_setting_up(self, panel: FakePanel) -> None:
        can_finish = panel.online and panel.setup_ready and self.world.idle(panel)
        self.world.finish_setup(panel)
        assert not (can_finish and self.world.owes_setup(panel)), (
            f"{panel.name} is asked to finish setting up and cannot"
        )

    # What must hold after every step.

    def settled_repairs(self) -> dict[str, bool]:
        """The update Repairs of the panels nothing is being done to."""
        return {
            panel.name: self.world.update_repair(panel) is not None
            for panel in self.world.present()
            if self.world.idle(panel)
        }

    @invariant()
    def nothing_was_sent_that_should_not_be(self) -> None:
        assert self.world.broken == []

    @invariant()
    def one_problem_shows_one_repair(self) -> None:
        for panel in self.world.present():
            if self.world.issue(self.world.setup_issue_id(panel)) is not None:
                assert not self.world.issue(self.world.update_issue_id(panel)), (
                    f"{panel.name} is asked to finish setting up a failed update"
                )
                asked_before = not self.world.idle(panel) and any(
                    sent.setup_asked for sent in panel.sent[-1:]
                )
                assert asked_before or not panel.unproven | panel.awaited, (
                    f"{panel.name} is asked to finish setting up on an unproven build"
                )

    @invariant()
    def only_an_unproven_build_stops_the_others(self) -> None:
        for name in self.world.stopped_by():
            # A report is settled once nothing works on its panel.
            assert any(
                p.name == name and (p.unproven or not self.world.idle(p))
                for p in self.world.panels
            ), f"{name} stops the others and answered every update"

    @invariant()
    def the_panel_that_stops_the_others_is_named(self) -> None:
        world = self.world
        due = list(filter(world.waits_for_the_declared_build, world.present()))
        if not world.automatic or not due:
            return
        named = world.stopped_by()
        for panel in world.present():
            if PAIRED in panel.unproven and world.idle(panel) and due != [panel]:
                assert panel.name in named, f"{panel.name} stops the others unnamed"

    @invariant()
    def a_removed_panel_leaves_nothing(self) -> None:
        for panel in self.world.panels:
            if not panel.present:
                assert self.world.issue(self.world.update_issue_id(panel)) is None
                assert self.world.issue(self.world.setup_issue_id(panel)) is None

    @invariant()
    def an_unanswered_update_asks_for_its_owner(self) -> None:
        """Once nobody works on it, an unproven build has its panel's Repair."""
        for panel in self.world.present():
            if panel.unproven and self.world.idle(panel):
                assert self.world.issue(self.world.update_issue_id(panel)), (
                    f"{panel.name} was sent {panel.unproven} and nothing says so"
                )

    def all_ends_well(self) -> None:
        """Healthy panels on the newest build leave nothing to repair or hold."""
        world = self.world
        world.settle(lambda: all(map(world.idle, world.present())))
        self.every_waiting_panel_is_updated()
        world.set_automatic(False)
        for panel in world.present():
            panel.home_ready = panel.setup_ready = True
            panel.webview_reason = None
            newest = max(
                [panel.build, *world.releases, *(sent.build for sent in panel.sent)]
            )
            world.call(partial(panel.restart, newest, away=3))
        world.settle(
            lambda: (
                not any(
                    world.issue(world.update_issue_id(panel))
                    for panel in world.present()
                )
            )
        )
        for panel in world.present():
            # Only its Try again finishes a WebView step the panel put off.
            if panel.webview_unfinished and world.issue(world.update_issue_id(panel)):
                world.ignore(panel, on=False)
                world.try_again(panel)
        self.nothing_was_sent_that_should_not_be()
        for panel in world.present():
            assert world.idle(panel), f"{panel.name} is still busy"
            assert not panel_operation_active(world.hass, panel.entry_id)
            assert world.issue(world.update_issue_id(panel)) is None, (
                f"{panel.name} runs {panel.build.version} and keeps its update Repair"
            )
            assert world.owes_setup(panel) or not panel.setup_due, (
                f"{panel.name} was updated and its setup is forgotten"
            )
            if world.owes_setup(panel):
                assert world.shown(world.setup_issue_id(panel)), (
                    f"{panel.name} owes its setup and nothing says so"
                )
                world.finish_setup(panel)
                assert not world.owes_setup(panel), f"{panel.name} cannot finish"
                assert world.issue(world.setup_issue_id(panel)) is None
        assert world.holds() == []

    def every_waiting_panel_is_updated(self) -> None:
        """Automatic updates reach each panel that nothing holds back.

        One without room for the build waits, unharmed, until it has.
        """
        world = self.world
        if not world.automatic or PAIRED not in world.releases:
            return
        for panel in world.present():
            panel.fate = Fate.INSTALLS
            panel.home_ready = panel.setup_ready = True
            panel.webview_reason = None
            if not panel.online:
                world.call(partial(panel.restart, panel.build, away=3))

        full = [panel for panel in world.present() if panel.room is Room.NONE]
        well = [
            panel
            for panel in full
            if panel.waits_for_room_for(PAIRED)
            and world.issue(world.update_issue_id(panel)) is None
        ]

        def waiting() -> list[str]:
            held = any(
                PAIRED in panel.unproven or panel.still_holds(PAIRED)
                for panel in world.present()
            )
            return [
                panel.name
                for panel in world.present()
                if panel.build < PAIRED
                and panel.room is not Room.NONE
                and not held
                and world.issue(world.update_issue_id(panel)) is None
            ]

        def settled() -> bool:
            return not waiting() and all(map(world.idle, world.present()))

        world.settle(settled)
        assert waiting() == []
        for panel in well:
            assert world.issue(world.update_issue_id(panel)) is None, (
                f"{panel.name} only waits for room and got a Repair"
            )
        if full:
            for panel in full:
                panel.room = Room.ENOUGH
            world.settle(settled)
            assert waiting() == []


@pytest.fixture
def machine(tmp_path_factory: pytest.TempPathFactory) -> type[UpdateSequences]:
    class Machine(UpdateSequences):
        config_dirs = staticmethod(lambda: tmp_path_factory.mktemp("home"))

    return Machine


@pytest.mark.parametrize("fate", Fate)
def test_each_way_an_update_ends(machine: type[UpdateSequences], fate: Fate) -> None:
    """An automatic update, and the Try again after it that the panel refuses."""
    sequence = machine()

    def rules_hold(seconds: int) -> None:
        sequence.time_passes(seconds=seconds)
        for check in sequence.invariants:
            check.function(sequence)

    try:
        sequence.begin(released=1, automatic=True, fates=(fate, Fate.INSTALLS))
        rules_hold(300)
        if any(_repair_shown(sequence.world, panel) for panel in sequence.world.panels):
            sequence.owner_tries_again(index=0, fate=Fate.REFUSED)
            rules_hold(45)
    finally:
        sequence.teardown()


def test_a_release_its_owner_skipped_is_installed_all_the_same(
    machine: type[UpdateSequences],
) -> None:
    """Core allows Skip only while automatic updates are off."""
    sequence = machine()
    try:
        # A release offered after the skip would replace it.
        sequence.begin(len(RELEASES), automatic=False, fates=(Fate.INSTALLS,) * 2)
        sequence.owner_skips_the_release(index=0)
        assert len(list(filter(sequence.world.offers, sequence.world.panels))) == 1
        sequence.owner_switches_automatic_updates()
    finally:
        sequence.teardown()


def test_a_panel_without_room_waits_and_the_other_is_updated(
    machine: type[UpdateSequences],
) -> None:
    """It gets no Repair, a report that is missing is not room, and room is enough.

    An app that reports no limit at all is no reason to wait.
    """
    sequence = machine()
    world = sequence.world
    full, other = world.panels

    def after(seconds: int) -> tuple[bool, bool]:
        sequence.time_passes(seconds=seconds)
        for check in sequence.invariants:
            check.function(sequence)
        assert not _repair_shown(world, full)
        return full.build == PAIRED, other.build == PAIRED

    try:
        full.room, other.room = Room.NONE, Room.UNSAID
        sequence.time_passes(seconds=45)
        sequence.begin(released=1, automatic=True, fates=(Fate.INSTALLS,) * 2)
        assert after(130) == (False, True)
        # Long enough for an update that was put off to be tried again.
        full.measures_after = 700
        sequence.panel_restarts_on_its_build(index=0, away=90)
        assert after(850) == (False, True)
        full.room = Room.DECLARED
        assert after(130) == (True, True)
    finally:
        sequence.teardown()


def test_a_panel_that_was_away_at_the_release_is_updated_once_it_is_back(
    machine: type[UpdateSequences],
) -> None:
    """At once, and not when an update that could not start is tried again."""
    sequence = machine()
    world = sequence.world
    away, other = world.panels
    try:
        sequence.time_passes(seconds=45)
        sequence.panel_restarts_on_its_build(index=0, away=200)
        sequence.begin(released=1, automatic=True, fates=(Fate.INSTALLS,) * 2)
        sequence.time_passes(seconds=130)
        assert (away.online, other.build) == (False, PAIRED)
        assert away.build != PAIRED
        sequence.time_passes(seconds=130)
        assert away.build == PAIRED
    finally:
        sequence.teardown()


def _drops_when_asked(panel: Any, *, back: float = 0.2, every_time: bool) -> None:
    """Its connection goes as it is asked for its state, and returns after ``back``.

    The update entity stays available meanwhile, as the panel's state is known.
    """
    panel.syncs = True
    panel.world.call(panel.disconnect)
    panel.world.call(panel.connect)
    # Home Assistant reads a panel that has just connected.
    panel.world.home.pass_time(45)
    answer = panel._answer

    def drop(op: str, args: dict[str, Any]) -> Any:
        if op != "snapshot":
            return answer(op, args)
        if not every_time:
            panel._answer = answer
        panel.disconnect()
        panel.world.later(back, panel.connect)
        return None

    panel._answer = drop


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Each panel the updater read, and whether it answered."""
    seen: list[tuple[str, bool]] = []
    read_panel = HaPaneldUpdateEntity.async_read_panel

    async def note(entity: HaPaneldUpdateEntity) -> bool:
        answered = await read_panel(entity)
        seen.append((entity.entity_id, answered))
        return answered

    monkeypatch.setattr(HaPaneldUpdateEntity, "async_read_panel", note)
    return seen


@pytest.mark.parametrize("back", [1, 5])
def test_a_panel_whose_connection_drops_as_it_is_asked_is_updated_once_it_is_back(
    machine: type[UpdateSequences], reads: list[tuple[str, bool]], back: int
) -> None:
    """At once, and not when an update that could not start is tried again.

    It can be back before Home Assistant has given up on its answer.
    """
    sequence = machine()
    world = sequence.world
    dropping, other = world.panels
    world.address_takes = 3
    try:
        sequence.time_passes(seconds=45)
        _drops_when_asked(dropping, back=back, every_time=False)
        sequence.begin(released=1, automatic=True, fates=(Fate.INSTALLS,) * 2)
        sequence.time_passes(seconds=130)
        assert (dropping.build, other.build) == (PAIRED, PAIRED)
        asked = [said for entity, said in reads if entity == world.entity_id(dropping)]
        assert asked[:2] == [False, True]
    finally:
        sequence.teardown()


@pytest.mark.parametrize("silent", [False, True])
def test_a_panel_that_never_answers_keeps_no_other_waiting(
    machine: type[UpdateSequences], reads: list[tuple[str, bool]], silent: bool
) -> None:
    """Its connection drops at every question, or stays and brings no answer."""
    sequence = machine()
    world = sequence.world
    bad, other = world.panels
    world.address_takes = 3
    try:
        sequence.time_passes(seconds=45)
        _drops_when_asked(bad, back=1, every_time=True)
        if silent:
            bad._answer = lambda _op, _args: None
        sequence.begin(released=1, automatic=True, fates=(Fate.INSTALLS,) * 2)
        sequence.time_passes(seconds=300)
        assert (bad.build, other.build) == (OLD, PAIRED)
        assert reads.count((world.entity_id(bad), False)) == (1 if silent else 2)
        # Once it answers again, its own retry updates it.
        del bad._answer
    finally:
        sequence.teardown()


def test_a_panel_that_could_not_be_updated_is_not_tried_at_each_new_connection(
    machine: type[UpdateSequences],
) -> None:
    """Only the update that never got an answer is due again when it is back."""
    sequence = machine()
    world = sequence.world
    busy = world.panels[0]
    tried: list[str] = []

    @callback
    def service_called(event: Event[Any]) -> None:
        if event.data["service"] == "install":
            tried.append(event.data["service_data"]["entity_id"])

    try:
        sequence.time_passes(seconds=45)
        world.hass.bus.async_listen(EVENT_CALL_SERVICE, service_called)
        _drops_when_asked(busy, every_time=False)
        world.occupy(busy, 300)
        sequence.begin(released=1, automatic=True, fates=(Fate.INSTALLS,) * 2)
        for _ in range(4):
            sequence.time_passes(seconds=45)
            world.call(busy.disconnect)
            world.call(busy.connect)
        assert tried.count(world.entity_id(busy)) == 1
        assert not _repair_shown(world, busy)
    finally:
        sequence.teardown()


def test_an_owner_sends_again_what_the_panel_has_just_come_back_on(
    machine: type[UpdateSequences],
) -> None:
    """Pressed before the panel was read: it answers, and the others follow."""
    sequence = machine()
    late, other = sequence.world.panels
    try:
        fates = (Fate.COMES_BACK_OLD, Fate.INSTALLS)
        sequence.begin(released=1, automatic=True, fates=fates)
        sequence.time_passes(seconds=300)
        sequence.panel_entry_reloads(index=0)
        sequence.panel_comes_back_on_the_build_it_was_sent(index=0)
        assert (late.build, other.build < PAIRED) == (PAIRED, True)
        sequence.owner_installs(index=0, fate=Fate.INSTALLS)
        sequence.time_passes(seconds=130)
        assert [sent.build for sent in late.sent] == [PAIRED, PAIRED]
        assert other.build == PAIRED
    finally:
        sequence.teardown()


def test_an_owner_is_told_there_is_no_room_and_nothing_begins(
    machine: type[UpdateSequences],
) -> None:
    """Also when the room goes while the build is downloaded."""
    sequence = machine()
    world = sequence.world
    full, filling = world.panels
    try:
        full.room = Room.DECLARED
        sequence.time_passes(seconds=45)
        sequence.begin(released=2, automatic=False, fates=(Fate.INSTALLS,) * 2)
        refused = world.home.run(world.install(full))
        assert refused is not None
        assert "does not have enough free storage" in refused
        assert not _repair_shown(world, full)

        world.download_takes = 100
        world.start(world.install(filling))
        world.home.pass_time(5)
        filling.room = Room.DECLARED
        world.home.pass_time(130)
        # What was begun and could not be finished has its Repair.
        assert _repair_shown(world, filling)
        assert not full.sent
        assert not filling.sent
        for check in sequence.invariants:
            check.function(sequence)
        world.download_takes = 2
    finally:
        sequence.teardown()


def test_random_sequences_of_updates_and_repairs(machine: Any) -> None:
    examples = settings().max_examples // 2
    shorten = [Phase.shrink] if examples > 100 else []
    run_state_machine_as_test(
        machine,
        settings=settings(
            max_examples=examples,
            stateful_step_count=12,
            phases=[Phase.generate, *shorten],
            suppress_health_check=list(HealthCheck),
        ),
    )
