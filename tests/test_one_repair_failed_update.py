"""A failed update is one Repair, whatever the owner does first.

An update that fails before its last step leaves two things owed: the update
itself, and the device setup pass that ends every update. While the update is
not confirmed, only its Repair shows; its Try again finishes the setup too, and
"Finish setting up" appears only once the update is confirmed (or its error
cleared) and the setup alone is owed.

Each row starts from a failed update and walks the owner through the Repairs
the way Home Assistant does, through its Repairs API, so Core's own deletion
of a finished Repair runs. After every step no panel shows both Repairs, and
an owed setup with no update Repair and no pass running is never hidden.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant import repairs as panel_repairs
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_OWED,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    update_unique_id,
)
from custom_components.panel_assistant.entry_issues import async_reconcile_issues
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from custom_components.panel_assistant.repairs_failure import (
    _failure_store,
    async_clear_update_failure_if_installed,
    async_record_update_bundle,
    async_record_update_failure,
    panel_failure_issue_id,
)

RECORD = {"did": "d" * 64, "package": "p", "version_code": 1500, "root": False}
INSTALLED = "1.0.6 build 1400"
TARGET = "1.0.7 build 1500"
UPDATE = "update"
SETUP = "setup"


class Panel:
    """One panel entry, its two Repairs, and the owner's actions on them."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: Any,
        ws_client: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.hass = hass
        self.client = client
        self._ws_client = ws_client
        self._ws: Any = None
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            title="Portal",
            unique_id="d" * 64,
            data={CONF_ADDRESS: "panel.local", CONF_TRANSPORT_USER_ID: "user-a"},
        )
        self.entry.add_to_hass(hass)
        self.entry.mock_state(hass, ConfigEntryState.LOADED)
        self.entry.runtime_data = type("Runtime", (), {"coordinator": object()})()
        # Whether the panel can finish its setup now, and every pass's tries.
        self.ready = True
        self.attempt = AsyncMock(side_effect=self._attempt)
        monkeypatch.setattr(device_setup, "async_attempt", self.attempt)
        monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
        monkeypatch.setattr(panel_repairs, "async_update_webview", self._webview)
        self.entity_id = (
            er.async_get(hass)
            .async_get_or_create(
                "update",
                DOMAIN,
                update_unique_id(self.entry.entry_id),
                suggested_object_id="portal",
            )
            .entity_id
        )
        self.installs: list[dict[str, Any]] = []
        hass.services.async_register("update", "install", self._install)
        self.show_update(installed=INSTALLED, offered=TARGET)

    async def _attempt(self, *_args: Any, **_kwargs: Any) -> dict[str, Any] | None:
        return dict(RECORD) if self.ready else None

    async def _webview(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def _install(self, call: ServiceCall) -> None:
        """The update entity's contract: owe the pass, deliver, run it at the end."""
        self.installs.append(dict(call.data))
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_UPDATE)
        await async_clear_update_failure_if_installed(
            self.hass,
            self.entry.entry_id,
            "1.0.7",
            1500,
            verified_success=True,
            webview_completed=True,
        )
        self.show_update(installed=TARGET, offered=TARGET)
        device_setup.async_start(self.hass, self.entry)

    def show_update(self, *, installed: str, offered: str) -> None:
        self.hass.states.async_set(
            self.entity_id,
            "on" if installed != offered else "off",
            {"installed_version": installed, "latest_version": offered},
        )

    # What the owner sees.

    def visible(self) -> set[str]:
        shown = set()
        registry = ir.async_get(self.hass)
        for kind, issue_id in (
            (UPDATE, panel_failure_issue_id(f"update:{self.entry.entry_id}")),
            (SETUP, device_setup.device_setup_issue_id(self.entry.entry_id)),
        ):
            issue = registry.async_get_issue(DOMAIN, issue_id)
            if issue is not None and issue.active and issue.dismissed_version is None:
                shown.add(kind)
        return shown

    def owed(self) -> str | None:
        return self.entry.data.get(CONF_DEVICE_SETUP_OWED)

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)
        shown = self.visible()
        assert shown != {UPDATE, SETUP}, "one problem shows two Repairs"
        if (
            self.owed() is not None
            and UPDATE not in shown
            and device_setup._running(self.hass, self.entry.entry_id) is None
            and not panel_operation_active(self.hass, self.entry.entry_id)
            and self.entry.state is ConfigEntryState.LOADED
        ):
            assert SETUP in shown, "an owed setup is hidden behind nothing"

    # How a failed update arrives.

    async def fails_after_delivery(self) -> None:
        """The app landed, its WebView step failed; the pass then cannot finish."""
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_UPDATE)
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            RuntimeError("The app is installed; its WebView update is unfinished"),
        )
        ready, self.ready = self.ready, False
        device_setup.async_start(self.hass, self.entry)
        await self.hass.async_block_till_done(wait_background_tasks=True)
        self.ready = ready
        await self.settle()

    async def restart_interrupted_update(self) -> None:
        """Home Assistant restarted while the update ran: its record outlives it."""
        await async_record_update_bundle(self.hass, self.entry.entry_id, TARGET, None)
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_UPDATE)
        await self.restart()

    async def setup_repair_then_failed_update(self) -> None:
        """A pass already left its Repair, then the owner's next update failed."""
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_INSTALL)
        device_setup.async_raise_issue(self.hass, self.entry)
        assert self.visible() == {SETUP}
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            RuntimeError("download timed out"),
        )
        await self.settle()

    # What the owner and Home Assistant do next.

    async def restart(self) -> None:
        """Startup: restore saved Repairs, then set up the entry."""
        registry = ir.async_get(self.hass)
        for issue_id in list(registry.issues):
            # Only persistent Repairs survive a restart.
            if issue_id[0] == DOMAIN and not registry.issues[issue_id].is_persistent:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id[1])
        await async_reconcile_issues(self.hass)
        device_setup.async_reconcile(self.hass, self.entry)
        await self.settle()

    async def _open(self, kind: str) -> dict[str, Any]:
        issue_id = (
            panel_failure_issue_id(f"update:{self.entry.entry_id}")
            if kind == UPDATE
            else device_setup.device_setup_issue_id(self.entry.entry_id)
        )
        response = await self.client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert response.status == 200
        return await response.json()

    async def _step(self, flow: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.post(
            f"/api/repairs/issues/fix/{flow['flow_id']}", json=body
        )
        assert response.status == 200
        return await response.json()

    async def try_again(self) -> dict[str, Any]:
        menu = await self._open(UPDATE)
        result = await self._step(menu, {"next_step_id": "retry"})
        if result["type"] == "progress":
            await self.hass.async_block_till_done()
            result = await self._step(menu, {})
        await self.settle()
        return result

    async def clear_error(self) -> None:
        menu = await self._open(UPDATE)
        await self._step(menu, {"next_step_id": "clear_error"})
        assert (await self._step(menu, {}))["type"] == "create_entry"
        await self.settle()

    async def _ignore_update(self, ignore: bool) -> None:
        """The Repairs list's Ignore (or Unignore) on the update Repair."""
        if self._ws is None:
            self._ws = await self._ws_client(self.hass)
        await self._ws.send_json_auto_id(
            {
                "type": "repairs/ignore_issue",
                "domain": DOMAIN,
                "issue_id": panel_failure_issue_id(f"update:{self.entry.entry_id}"),
                "ignore": ignore,
            }
        )
        assert (await self._ws.receive_json())["success"]
        await self.settle()

    async def ignore_update(self) -> None:
        await self._ignore_update(True)

    async def unignore_update(self) -> None:
        await self._ignore_update(False)

    async def look_and_close(self) -> None:
        """Open the update Repair and close the dialog without choosing anything."""
        menu = await self._open(UPDATE)
        await self.client.delete(f"/api/repairs/issues/fix/{menu['flow_id']}")
        await self.settle()

    async def finish_setup(self) -> dict[str, Any]:
        menu = await self._open(SETUP)
        await self._step(menu, {"next_step_id": "confirm_setup"})
        result = await self._step(menu, {})
        await self.settle()
        return result

    async def stop_asking(self) -> None:
        menu = await self._open(SETUP)
        assert (await self._step(menu, {"next_step_id": "stop_asking"}))[
            "type"
        ] == "create_entry"
        await self.settle()

    async def panel_reports_target(self) -> None:
        """The poll sees the panel on the build the update named."""
        await async_clear_update_failure_if_installed(
            self.hass, self.entry.entry_id, "1.0.7", 1500
        )
        await self.settle()


@pytest.fixture
async def panel(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Panel]:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    rig = Panel(hass, await hass_client(), hass_ws_client, monkeypatch)
    yield rig
    # The stand-in entry has no runtime for Home Assistant to unload.
    rig.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


Step = Callable[[Panel], Awaitable[Any]]


async def _ready(panel: Panel) -> None:
    panel.ready = True


async def _not_ready(panel: Panel) -> None:
    panel.ready = False


async def _at_target(panel: Panel) -> None:
    """The app already reached the build the failed update named."""
    panel.show_update(installed=TARGET, offered=TARGET)


async def _gone(panel: Panel) -> None:
    """Try again cannot prove which update entity to use: it holds."""
    er.async_get(panel.hass).async_remove(panel.entity_id)


async def _busy(panel: Panel) -> None:
    """Another operation holds the panel (a rooted panel's recovery restart)."""
    assert claim_panel_operation(panel.hass, panel.entry.entry_id)


async def _idle(panel: Panel) -> None:
    release_panel_operation(panel.hass, panel.entry.entry_id)
    await panel.settle()


async def _unloaded(panel: Panel) -> None:
    """The entry is not set up (the panel was offline when Home Assistant started)."""
    panel.entry.mock_state(panel.hass, ConfigEntryState.SETUP_RETRY)


async def _set_up_again(panel: Panel) -> None:
    panel.entry.mock_state(panel.hass, ConfigEntryState.LOADED)
    device_setup.async_reconcile(panel.hass, panel.entry)
    await panel.settle()


async def _webview_owed(panel: Panel) -> None:
    """The saved failure is the WebView step, with the app on its new build."""
    await _failure_store(panel.hass).clear(
        panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    )
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        TARGET,
        RuntimeError("The app is installed; its WebView update is unfinished"),
        webview_pending=True,
    )
    panel.show_update(installed=TARGET, offered=TARGET)
    await panel.settle()


def _finish(expected: str) -> Step:
    async def finish(panel: Panel) -> None:
        result = await panel.finish_setup()
        assert result["type"] == expected, result

    return finish


def _try_again(expected: str) -> Step:
    async def try_again(panel: Panel) -> None:
        result = await panel.try_again()
        assert result["type"] == expected, result

    return try_again


def _shows(*kinds: str) -> Step:
    async def shows(panel: Panel) -> None:
        assert panel.visible() == set(kinds)

    return shows


async def _nothing_owed(panel: Panel) -> None:
    assert panel.owed() is None
    assert panel.visible() == set()


FAILED = Panel.fails_after_delivery
RESTARTED = Panel.restart_interrupted_update
FOLDED = Panel.setup_repair_then_failed_update

ROWS: dict[str, tuple[Step, ...]] = {
    # Try again installs the update; its own pass finishes or leaves the Repair.
    "try-again-installs": (
        FAILED,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "try-again-installs-setup-not-ready": (
        FAILED,
        _not_ready,
        _try_again("create_entry"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Try again finds the app already on the target build: it runs the setup.
    "try-again-at-target": (
        FAILED,
        _at_target,
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "try-again-at-target-setup-not-ready": (
        FAILED,
        _at_target,
        _not_ready,
        _try_again("create_entry"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Try again finishes the WebView step: it runs the setup too.
    "try-again-webview": (
        FAILED,
        _webview_owed,
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # Try again cannot go ahead: the update Repair stays the only one.
    "try-again-held-then-cleared": (
        FAILED,
        _gone,
        _try_again("form"),
        _shows(UPDATE),
        Panel.clear_error,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Clear error first: the setup alone is owed, and its Repair works.
    "clear-error-then-finish": (
        FAILED,
        Panel.clear_error,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-finish-not-ready-then-ready": (
        FAILED,
        Panel.clear_error,
        _not_ready,
        _finish("form"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-stop-asking": (
        FAILED,
        Panel.clear_error,
        Panel.stop_asking,
        _nothing_owed,
    ),
    "clear-error-then-restart": (
        FAILED,
        Panel.clear_error,
        Panel.restart,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The panel reaches the build on its own: no pass runs unasked.
    "panel-reaches-target": (
        FAILED,
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The update Repair goes while another operation holds the panel: the
    # setup Repair waits for it to end rather than staying hidden.
    "panel-reaches-target-while-busy": (
        FAILED,
        _busy,
        Panel.panel_reports_target,
        _shows(),
        _idle,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # An entry that is not set up raises its setup Repair when it is.
    "clear-error-while-not-set-up": (
        FAILED,
        _unloaded,
        Panel.clear_error,
        _shows(),
        _set_up_again,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Opening the update Repair and closing it changes nothing.
    "look-and-close": (
        FAILED,
        Panel.look_and_close,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # An ignored update Repair hides nothing: the setup it left owed shows
    # until the owner shows the update Repair again, which folds it back.
    "ignore-update-then-unignore": (
        FAILED,
        Panel.ignore_update,
        _shows(SETUP),
        Panel.unignore_update,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "ignore-update-then-restart": (
        FAILED,
        Panel.ignore_update,
        Panel.restart,
        _shows(SETUP),
        Panel.unignore_update,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # A restart in the middle of the update raises the update Repair alone.
    "restart-during-update": (
        RESTARTED,
        _shows(UPDATE),
        Panel.restart,
        _shows(UPDATE),
        _at_target,
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "restart-during-update-then-clear": (
        RESTARTED,
        Panel.clear_error,
        Panel.restart,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # A setup Repair already open folds into a later failed update.
    "setup-repair-then-failed-update": (
        FOLDED,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "setup-repair-then-failed-update-cleared": (
        FOLDED,
        Panel.clear_error,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
}


@pytest.mark.parametrize("steps", list(ROWS.values()), ids=list(ROWS))
async def test_a_failed_update_is_one_repair_at_every_step(
    panel: Panel, steps: tuple[Step, ...]
) -> None:
    for step in steps:
        await step(panel)


@pytest.mark.parametrize("ending", ["finished", "failed", "cancelled"])
async def test_a_pass_waiting_for_the_grant_repair_follows_how_it_ends(
    panel: Panel, ending: str
) -> None:
    """The pass waits for the update's grant repair, whatever ends it.

    Finished or failed, the pass then runs. Cancelled (the entry unloading),
    it leaves the debt recorded, and the next setup raises its Repair.
    """
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    release = asyncio.Event()

    async def grant_repair() -> None:
        await release.wait()
        if ending == "failed":
            raise RuntimeError("the grant repair failed")

    repair = asyncio.ensure_future(grant_repair())
    device_setup.async_start(panel.hass, panel.entry, after=repair)
    for _ in range(5):
        await asyncio.sleep(0)
    assert panel.attempt.await_count == 0
    if ending == "cancelled":
        repair.cancel()
    else:
        release.set()
    await asyncio.wait((repair,))
    await panel.hass.async_block_till_done(wait_background_tasks=True)
    if ending == "failed":
        assert isinstance(repair.exception(), RuntimeError)

    if ending == "cancelled":
        assert panel.attempt.await_count == 0
        assert panel.owed() == device_setup.OWED_UPDATE
        assert panel.visible() == set()
        await panel.restart()
        assert panel.visible() == {SETUP}
    else:
        assert panel.attempt.await_count == 1
        await _nothing_owed(panel)
