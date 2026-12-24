"""Every order of events a panel update and its Repairs can meet.

``test_panel_updates.py`` and the update Repair tests each walk one order of
events. This walks random ones: builds offered, installed, unanswered, refused
or lost; panels back on the old or the new build, or gone; the owner's Try
again, Clear error and Ignore; Home Assistant restarted or cut off at any
moment; panels removed. The rules it holds Panel Assistant to are the ones
promised at the top of ``panel_updates.py`` and ``device_setup.py``.

``update_world`` plays the panels. A failing run prints its shortest sequence,
which can be pasted into a test as it is.
"""

from __future__ import annotations

from functools import partial
from typing import Any

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    rule,
    run_state_machine_as_test,
)

from custom_components.panel_assistant.panel_operations import panel_operation_active

from .update_world import NEWER, PAIRED, Build, Fate, World

PANELS = st.integers(0, 1)
FATES = st.sampled_from(Fate)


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

    @rule(build=st.sampled_from((PAIRED, NEWER)))
    def a_release_is_offered(self, build: Build) -> None:
        self.world.offer(build)

    @rule(on=st.booleans())
    def owner_sets_automatic_updates(self, on: bool) -> None:
        self.world.set_automatic(on)

    # Installs, and what becomes of them.

    @rule(index=PANELS, fate=FATES)
    def next_install_will(self, index: int, fate: Fate) -> None:
        self.world.panels[index].fate = fate

    @rule(index=PANELS, fate=FATES)
    def owner_installs(self, index: int, fate: Fate) -> None:
        panel = self.world.panels[index]
        if self.world.offers(panel):
            panel.fate = fate
            self.world.start(self.world.install(panel))
            self.world.home.pass_time(1)

    # Time, the network and power.

    @rule(seconds=st.sampled_from((5, 45, 130, 300, 700)))
    def time_passes(self, seconds: int) -> None:
        self.world.home.pass_time(seconds)

    @rule(index=PANELS, away=st.sampled_from((3, 90, 400)))
    def panel_restarts_on_its_build(self, index: int, away: int) -> None:
        panel = self.world.panels[index]
        if panel.present:
            self.world.call(partial(panel.restart, panel.build, away=away))
            self.world.home.pass_time(5)

    @rule(index=PANELS)
    def panel_comes_back_on_the_build_it_was_sent(self, index: int) -> None:
        panel = self.world.panels[index]
        if panel.present and (build := panel.may_still_install()) is not None:
            self.world.call(partial(panel.restart, build, away=3))
            self.world.home.pass_time(5)

    @rule(index=PANELS)
    def panel_loses_power(self, index: int) -> None:
        self.world.call(self.world.panels[index].lose_power)
        self.world.home.pass_time(5)

    @rule(index=PANELS, ready=st.booleans())
    def panel_dashboard(self, index: int, ready: bool) -> None:
        self.world.panels[index].home_ready = ready

    @rule(index=PANELS, ready=st.booleans())
    def panel_setup_can_finish(self, index: int, ready: bool) -> None:
        self.world.panels[index].setup_ready = ready

    @rule(index=PANELS, reason=st.sampled_from((None, "webview_deferred", "refused")))
    def panel_webview_step(self, index: int, reason: str | None) -> None:
        self.world.panels[index].webview_reason = reason

    @rule(clean=st.booleans(), seconds=st.sampled_from((5, 120)))
    def home_assistant_restarts(self, clean: bool, seconds: int) -> None:
        self.world.go_down(clean=clean, seconds=seconds)
        self.world.home.pass_time(5)

    @rule(index=PANELS)
    def panel_entry_reloads(self, index: int) -> None:
        panel = self.world.panels[index]
        if panel.present:
            self.world.reload(panel)

    @rule(index=PANELS)
    def owner_removes_the_panel(self, index: int) -> None:
        panel = self.world.panels[index]
        if panel.present:
            self.world.remove(panel)

    # The owner and the Repairs.

    @rule(index=PANELS, fate=FATES)
    def owner_tries_again(self, index: int, fate: Fate) -> None:
        panel = self.world.panels[index]
        if self.world.update_repair(panel) is not None:
            panel.fate = fate
            self.world.try_again(panel)

    @rule(index=PANELS)
    def owner_clears_the_error(self, index: int) -> None:
        panel = self.world.panels[index]
        if self.world.update_repair(panel) is not None:
            self.world.clear_error(panel)

    @rule(index=PANELS)
    def owner_ignores_the_repair(self, index: int) -> None:
        panel = self.world.panels[index]
        if self.world.update_repair(panel) is not None:
            self.world.ignore(panel)

    # What must hold after every step.

    @invariant()
    def nothing_was_sent_that_should_not_be(self) -> None:
        assert self.world.broken == []

    @invariant()
    def one_problem_shows_one_repair(self) -> None:
        for panel in self.world.present():
            assert not (
                self.world.shown(self.world.update_issue_id(panel))
                and self.world.shown(self.world.setup_issue_id(panel))
            ), f"{panel.name} shows both Repairs"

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
        world.set_automatic(False)
        world.home.pass_time(1500)
        for panel in world.present():
            panel.home_ready = panel.setup_ready = True
            panel.webview_reason = None
            newest = max(
                [panel.build, *world.releases, *(sent.build for sent in panel.sent)]
            )
            world.call(partial(panel.restart, newest, away=3))
        world.home.pass_time(1500)
        self.nothing_was_sent_that_should_not_be()
        for panel in world.present():
            assert world.idle(panel), f"{panel.name} is still busy"
            assert not panel_operation_active(world.hass, panel.entry_id)
            assert world.issue(world.update_issue_id(panel)) is None, (
                f"{panel.name} runs {panel.build.version} and keeps its update Repair"
            )
        assert world.stopped_by() == []


@pytest.fixture
def machine(tmp_path_factory: pytest.TempPathFactory) -> type[UpdateSequences]:
    class Machine(UpdateSequences):
        config_dirs = staticmethod(lambda: tmp_path_factory.mktemp("home"))

    return Machine


def test_every_sequence_of_updates_and_repairs(machine: Any) -> None:
    run_state_machine_as_test(
        machine,
        settings=settings(
            max_examples=max(1, settings().max_examples // 4),
            stateful_step_count=12,
            suppress_health_check=list(HealthCheck),
        ),
    )
