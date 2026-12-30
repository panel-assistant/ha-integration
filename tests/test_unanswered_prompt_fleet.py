"""An install prompt nobody pressed on one panel, and the other panels' updates.

The panel without root shows Android's install prompt. After five minutes
without a press its app abandons the install, waits until Android has dropped
it, and reports that nothing was installed, while it keeps running. The other
panels are then due their automatic update, as they are after a Cancel press.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from custom_components.panel_assistant.repairs_failure import async_failure_events

from .property.update_world import PAIRED, Build, FakePanel, Fate, World

# An app that asks on screen and reports only once Android has dropped the install.
RUNNING = Build(850, "1.1.0-rc1")
# How long after the prompt the panel's app answers, and what it then says.
CANCEL_PRESSED = (
    15,
    "update not installed: cancelled on the panel or refused by its package "
    "verifier (INSTALL_FAILED_ABORTED: User rejected permissions)",
)
NOBODY_PRESSED = (
    5 * 60,
    "update not confirmed on the panel in time: the panel asked Android to show "
    "its install prompt and no press of Install was reported within 5 minutes. "
    "Start the update again when someone at the panel can press Install.",
)


class _AskingPanel(FakePanel):
    """A panel whose Android asks for a press of Install and never gets one."""

    ending: tuple[float, str]

    def _commit(self) -> tuple[str, str | None, Any]:
        build, self._staged = self._staged, None
        assert build is not None
        self.world.record_sent(self, build, Fate.REFUSED)
        attempt = {"attempt_id": str(UUID(int=len(self.sent)))}

        def slot(running: bool, message: str, code: str) -> None:
            self._slot = {
                "running": running,
                "component": "APK",
                "message": message,
                **attempt,
                "presentation": {"code": code, "params": {"component": "apk"}},
            }

        def answered() -> None:
            self._refused = build
            slot(False, self.ending[1], "install-retryable-failure")

        slot(
            True,
            "Tap Install on the panel to finish installing io.panelassistant.android",
            "install-awaiting-confirmation",
        )
        self.world.later(self.ending[0], answered)
        return "applied", None, {"status": "started", **attempt}


@pytest.mark.parametrize(
    "ending",
    [
        pytest.param(CANCEL_PRESSED, id="cancel_pressed"),
        pytest.param(NOBODY_PRESSED, id="nobody_pressed"),
    ],
)
def test_a_prompt_that_installed_nothing_stops_no_other_panel(
    tmp_path: Path, ending: tuple[float, str]
) -> None:
    """The panel says nothing was installed, so only it keeps a Repair."""
    world = World(tmp_path, names=("Attic", "Garage", "Porch"))
    attic = _AskingPanel(world, 0, "Attic")
    attic.ending = ending
    world.panels[0] = attic
    for panel in world.panels:
        panel.build = RUNNING

    with world:
        world.offer(PAIRED)
        world.set_automatic(True)
        world.home.pass_time(60 * 60)

        # Attic was asked once, answered, and still runs its app, connected.
        assert [sent.build for sent in attic.sent] == [PAIRED]
        assert (attic.build, attic.online, world.idle(attic)) == (RUNNING, True, True)
        # Its Repair holds the panel's own answer, so nothing here timed out.
        assert world.update_repair(attic) is not None
        saved = world.home.run(
            async_failure_events(world.hass, world.update_issue_id(attic))
        )
        assert ending[1] in str(saved[-1])

        still_old = [
            panel.name
            for panel in world.panels
            if world.hass.states.get(world.entity_id(panel)).attributes[
                "installed_version"
            ]
            != PAIRED.version
        ]
        # Beside them, whom All panels > System names as stopping the rest.
        assert (still_old, world.stopped_by()) == (["Attic"], [])
