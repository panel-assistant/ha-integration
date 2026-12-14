"""A failed update is one Repair, whatever the owner does first.

An update that fails before its last step leaves two things owed: the update
itself, and the device setup pass that ends every update. While the update is
not confirmed, only its Repair shows; its Try again finishes the setup too, and
"Finish setting up" appears only once the update is confirmed and the setup
alone is owed. Clearing or ignoring the update Repair is not confirming it.

Each row starts from a failed update and walks the owner through the Repairs
the way Home Assistant does, through its Repairs API, so Core's own deletion
of a finished Repair runs. After every step no panel shows both Repairs,
"Finish setting up" never shows for an unconfirmed update, and an owed setup
for a confirmed one with no pass running is never hidden.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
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
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_OWED,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    update_unique_id,
)
from custom_components.panel_assistant.coordinator import (
    HaPaneldDataUpdateCoordinator,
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
from custom_components.panel_assistant.status import PanelStatus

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

    def confirmed(self) -> bool:
        """No update Repair in any state (ignored too), and none cleared unseen."""
        return (
            ir.async_get(self.hass).async_get_issue(
                DOMAIN, panel_failure_issue_id(f"update:{self.entry.entry_id}")
            )
            is None
            and CONF_DEVICE_SETUP_AWAITS not in self.entry.data
        )

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)
        shown = self.visible()
        assert shown != {UPDATE, SETUP}, "one problem shows two Repairs"
        if SETUP in shown:
            assert self.confirmed(), "Finish setting up for an unconfirmed update"
        if (
            self.owed() is not None
            and self.confirmed()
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

    async def setup_repair_then_failed_update(self, owed: str = "install") -> None:
        """A pass already left its Repair, then the owner's next update failed."""
        device_setup.async_mark_owed(self.hass, self.entry, owed)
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

    async def panel_reports_old_build(self) -> None:
        """The poll sees the panel still on the build it had before the update."""
        await async_clear_update_failure_if_installed(
            self.hass, self.entry.entry_id, "1.0.6", 1400
        )
        await self.settle()

    async def reinstall(self) -> None:
        """The owner installs the app again: the install owes its own pass."""
        device_setup.async_request(self.hass, self.entry, device_setup.OWED_INSTALL)
        await self.settle()

    async def install_from_update_entity(self) -> None:
        """The owner installs the offered build from the panel's update control."""
        await self.hass.services.async_call(
            "update", "install", {"entity_id": self.entity_id}, blocking=True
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


async def _setting_up(panel: Panel) -> None:
    """Home Assistant sets the entry up: its reconcile runs before it is loaded."""
    panel.entry.mock_state(panel.hass, ConfigEntryState.SETUP_IN_PROGRESS)
    device_setup.async_reconcile(panel.hass, panel.entry)
    await panel.settle()


async def _loaded(panel: Panel) -> None:
    panel.entry.mock_state(panel.hass, ConfigEntryState.LOADED)
    await panel.settle()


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


async def _folded_after_update(panel: Panel) -> None:
    """An earlier update's pass left its Repair; the next update then failed."""
    await panel.setup_repair_then_failed_update(device_setup.OWED_UPDATE)


def _setup_dialog_open_when_the_update_fails(choice: str) -> Step:
    """Finish setting up was open when the next update failed; the owner acts in it.

    The dialog is older than the update Repair it folded into: it sends
    nothing and keeps what is owed for that Repair's Try again.
    """

    async def stale(panel: Panel) -> None:
        device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
        device_setup.async_raise_issue(panel.hass, panel.entry)
        menu = await panel._open(SETUP)
        if choice == "submit":
            await panel._step(menu, {"next_step_id": "confirm_setup"})
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            TARGET,
            RuntimeError("download timed out"),
        )
        await panel.settle()
        assert panel.visible() == {UPDATE}
        body = {} if choice == "submit" else {"next_step_id": choice}
        result = await panel._step(menu, body)
        assert result["type"] == "abort", result
        assert result["reason"] == "update_unconfirmed"
        await _no_pass_ran(panel)

    return stale


async def _no_pass_ran(panel: Panel) -> None:
    assert panel.attempt.await_count == 0
    assert panel.owed() == device_setup.OWED_UPDATE
    await panel.settle()


async def _recovered_update_failed(panel: Panel) -> None:
    """A restart lost the update's target; the build the panel ran before was kept."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        None,
        RuntimeError("observation timed out"),
        observed_before=("1.0.6", 1400),
    )
    panel.show_update(installed=INSTALLED, offered=INSTALLED)
    await panel.settle()


def _webview_only_update_failed_on(installed: str, *, pending: bool = True) -> Step:
    """A WebView-only update fails: it names the app build already running.

    The panel refused the WebView (not pending), or its install is still owed.
    """

    async def fails(panel: Panel) -> None:
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            installed,
            RuntimeError("The app is installed; its WebView update is unfinished"),
            webview_pending=pending,
        )
        panel.show_update(installed=installed, offered=installed)
        await panel.settle()

    return fails


_webview_only_update_fails = _webview_only_update_failed_on(INSTALLED)


async def _try_again_proves_nothing(panel: Panel) -> None:
    """Try again cannot prove the update landed: it holds and runs no pass."""
    tries = panel.attempt.await_count
    result = await panel.try_again()
    assert result["type"] == "form", result
    assert result["errors"] == {"base": "retry_cannot_prove_safe"}
    assert panel.attempt.await_count == tries
    assert panel.owed() == device_setup.OWED_UPDATE


def _poll_sees_its_webview_current(version: str, code: int) -> Step:
    async def poll(panel: Panel) -> None:
        await async_clear_update_failure_if_installed(
            panel.hass, panel.entry.entry_id, version, code, webview_completed=True
        )
        await panel.settle()

    return poll


async def _on_a_newer_build_with_nothing_offered(panel: Panel) -> None:
    panel.show_update(installed=TARGET, offered=TARGET)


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
    # Try again cannot go ahead: the update Repair stays the only one, and
    # clearing it confirms nothing.
    "try-again-held-then-cleared": (
        FAILED,
        _gone,
        _try_again("form"),
        _shows(UPDATE),
        Panel.clear_error,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Clear error first: nothing shows until the panel is seen on the build;
    # then the setup alone is owed, and its Repair works.
    "clear-error-then-panel-reaches-target": (
        FAILED,
        Panel.clear_error,
        _shows(),
        Panel.panel_reports_old_build,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-target-then-finish-not-ready-then-ready": (
        FAILED,
        Panel.clear_error,
        Panel.panel_reports_target,
        _not_ready,
        _finish("form"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-target-then-stop-asking": (
        FAILED,
        Panel.clear_error,
        Panel.panel_reports_target,
        Panel.stop_asking,
        _nothing_owed,
    ),
    "clear-error-then-restart": (
        FAILED,
        Panel.clear_error,
        Panel.restart,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # After Clear error the update control is the way back: its install owes
    # and runs the pass, or a new failure raises the update Repair again.
    "clear-error-then-install-from-update-control": (
        FAILED,
        Panel.clear_error,
        _shows(),
        Panel.install_from_update_entity,
        _nothing_owed,
    ),
    "clear-error-then-reinstall-not-ready": (
        FAILED,
        Panel.clear_error,
        _not_ready,
        Panel.reinstall,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-fails-again": (
        FAILED,
        Panel.clear_error,
        FAILED,
        _shows(UPDATE),
        _try_again("create_entry"),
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
        Panel.panel_reports_target,
        _shows(),
        _set_up_again,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The update is confirmed after the entry's reconcile but before it is
    # loaded: the setup Repair shows once setup ends, or at the next setup.
    "confirmed-while-setting-up": (
        FAILED,
        _setting_up,
        _shows(UPDATE),
        Panel.panel_reports_target,
        _shows(),
        _loaded,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "confirmed-while-setting-up-then-setup-fails": (
        FAILED,
        _setting_up,
        Panel.panel_reports_target,
        _unloaded,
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
    # Ignoring the update Repair confirms nothing: no Repair shows until the
    # owner shows it again, or the panel is seen on the build.
    "ignore-update-then-unignore": (
        FAILED,
        Panel.ignore_update,
        _shows(),
        Panel.unignore_update,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "ignore-update-then-restart": (
        FAILED,
        Panel.ignore_update,
        Panel.restart,
        _shows(),
        Panel.unignore_update,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "ignore-update-then-panel-reaches-target": (
        FAILED,
        Panel.ignore_update,
        Panel.panel_reports_old_build,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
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
        _shows(),
        Panel.panel_reports_target,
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
    # An install's pass is for the build already running: clearing the
    # later update's Repair leaves it to its own Repair.
    "setup-repair-then-failed-update-cleared": (
        FOLDED,
        Panel.clear_error,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # A Finish setting up dialog left open when the update failed sends
    # nothing; the update Repair that now holds the pass still finishes it.
    "setup-dialog-open-then-update-fails-then-stop-asking": (
        _setup_dialog_open_when_the_update_fails("stop_asking"),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "setup-dialog-open-then-update-fails-then-finish": (
        _setup_dialog_open_when_the_update_fails("confirm_setup"),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "setup-dialog-open-then-update-fails-then-submit": (
        _setup_dialog_open_when_the_update_fails("submit"),
        Panel.clear_error,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # An update that named no build is confirmed only by a build newer than
    # the one the panel ran before it: Try again on that old build proves
    # nothing and runs no pass.
    "recovered-update-try-again-on-the-old-build": (
        _recovered_update_failed,
        _shows(UPDATE),
        _try_again("form"),
        _shows(UPDATE),
        _no_pass_ran,
        _on_a_newer_build_with_nothing_offered,
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # A later WebView-only failure names only the running build: it never
    # stands in for the app build the earlier update still needs, cleared or
    # not, through the poll, Clear error or Try again.
    "clear-error-then-webview-only-fails-then-cleared": (
        FAILED,
        Panel.clear_error,
        _webview_only_update_fails,
        _shows(UPDATE),
        Panel.clear_error,
        Panel.panel_reports_old_build,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "webview-only-fails-after-update-then-cleared": (
        FAILED,
        _webview_only_update_fails,
        Panel.clear_error,
        Panel.panel_reports_old_build,
        _shows(),
        Panel.panel_reports_target,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "webview-only-fails-after-update-then-webview-current": (
        FAILED,
        _webview_only_update_fails,
        _poll_sees_its_webview_current("1.0.6", 1400),
        _shows(UPDATE),
        _try_again_proves_nothing,
        _shows(UPDATE),
        _poll_sees_its_webview_current("1.0.7", 1500),
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Try again on the later WebView Repair needs the cleared update's build
    # too: on the old build it proves nothing; on the cleared build it
    # finishes the WebView step, or confirms the build, and runs the pass.
    "clear-error-then-webview-only-fails-then-try-again": (
        FAILED,
        Panel.clear_error,
        _webview_only_update_fails,
        _try_again_proves_nothing,
        _shows(UPDATE),
        _poll_sees_its_webview_current("1.0.7", 1500),
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-webview-only-fails-then-try-again-at-target": (
        FAILED,
        Panel.clear_error,
        _webview_only_update_failed_on(TARGET),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-webview-refused-then-try-again": (
        FAILED,
        Panel.clear_error,
        _webview_only_update_failed_on(INSTALLED, pending=False),
        _try_again_proves_nothing,
        _shows(UPDATE),
        _on_a_newer_build_with_nothing_offered,
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # Try again confirms the cleared build with the panel's: a pass that then
    # cannot finish leaves Finish setting up at once.
    "clear-error-then-webview-refused-then-try-again-setup-not-ready": (
        FAILED,
        Panel.clear_error,
        _webview_only_update_failed_on(INSTALLED, pending=False),
        _on_a_newer_build_with_nothing_offered,
        _not_ready,
        _try_again("create_entry"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # An earlier update's pass now waits with the failed update's build; the
    # update control finishes both.
    "update-setup-repair-then-failed-update-cleared": (
        _folded_after_update,
        _shows(UPDATE),
        Panel.clear_error,
        _shows(),
        Panel.install_from_update_entity,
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


async def test_the_health_poll_confirms_a_cleared_update_by_its_build(
    hass: HomeAssistant,
) -> None:
    """With no update Repair left, the poll still watches the cleared update's build.

    Until the panel reports that build, Finish setting up stays hidden; once
    it does, the update is confirmed and the setup Repair shows.
    """
    entry = MockConfigEntry(
        domain=DOMAIN, title="Portal", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    device_setup.async_await_update(hass, entry, [{"target_version": TARGET}])
    client = SimpleNamespace(
        address="panel.local",
        async_get_health=AsyncMock(),
        async_get_status=AsyncMock(return_value=PanelStatus(0, 0)),
        async_get_version_code=AsyncMock(),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]
    setup_issue = device_setup.device_setup_issue_id(entry.entry_id)

    for version, code in (("1.0.6", 1400), ("1.0.7", 1500)):
        client.async_get_health.return_value = PanelHealth(
            version=version,
            version_code=code,
            panel_id="alpha",
            build=str(code),
            config_hash="abcd",
            protocol=(5, 5),
        )
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        await hass.async_block_till_done()
        shown = ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is not None
        assert shown is (code == 1500)
        assert (CONF_DEVICE_SETUP_AWAITS in entry.data) is (code == 1400)
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_UPDATE
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def test_a_poll_for_another_panel_does_not_confirm_a_cleared_update(
    panel: Panel,
) -> None:
    """A health answer that no longer belongs to this entry confirms nothing."""
    await panel.fails_after_delivery()
    await panel.clear_error()
    for current in (False, True):
        await async_clear_update_failure_if_installed(
            panel.hass,
            panel.entry.entry_id,
            "1.0.7",
            1500,
            is_current=lambda current=current: current,
        )
        await panel.settle()
        assert (CONF_DEVICE_SETUP_AWAITS in panel.entry.data) is not current
        assert panel.visible() == ({SETUP} if current else set())


async def _record_a_later_failure(panel: Panel) -> None:
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        "1.0.8 build 1600",
        RuntimeError("download timed out"),
    )


async def test_a_failure_recorded_while_clear_error_submits_stays_awaited(
    panel: Panel,
) -> None:
    """Clear error waits for every build in the report it clears.

    A later update's failure that lands while the owner's Clear error is
    submitting is either cleared with it, and awaited, or left as its Repair.
    """
    await panel.fails_after_delivery()
    menu = await panel._open(UPDATE)
    await panel._step(menu, {"next_step_id": "clear_error"})
    async with _failure_store(panel.hass).lock:
        clear = asyncio.create_task(panel._step(menu, {}))
        await asyncio.sleep(0.05)
        later = asyncio.create_task(_record_a_later_failure(panel))
        await asyncio.sleep(0.05)
    assert (await clear)["type"] == "create_entry"
    await later
    await panel.settle()
    await async_clear_update_failure_if_installed(
        panel.hass, panel.entry.entry_id, "1.0.7", 1500, webview_completed=True
    )
    await panel.settle()
    assert SETUP not in panel.visible(), "build 1500 cannot confirm the update to 1600"
    assert panel.owed() == device_setup.OWED_UPDATE


@pytest.mark.parametrize("newer_failure", [False, True], ids=["alone", "newer-failure"])
async def test_try_again_keeps_a_failure_recorded_while_it_ran(
    panel: Panel, newer_failure: bool
) -> None:
    """Try again's success clears only the report it judged.

    A later update's failure recorded while Try again reaches the old build
    keeps its Repair, so that build cannot raise Finish setting up.
    """
    await panel.fails_after_delivery()
    panel.ready = False
    await _on_a_newer_build_with_nothing_offered(panel)
    assert panel.visible() == {UPDATE}
    menu = await panel._open(UPDATE)
    async with _failure_store(panel.hass).lock:
        retry = asyncio.create_task(panel._step(menu, {"next_step_id": "retry"}))
        await asyncio.sleep(0.05)
        if newer_failure:
            later = asyncio.create_task(_record_a_later_failure(panel))
            await asyncio.sleep(0.05)
    result = await retry
    if newer_failure:
        await later
    await panel.settle()
    if result["type"] == "progress":
        await panel._step(menu, {})
        await panel.settle()
    assert panel.visible() == ({UPDATE} if newer_failure else {SETUP})
