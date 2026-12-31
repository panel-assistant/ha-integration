"""A failed update is one Repair, whatever the owner does first.

An update that fails before its last step leaves two things owed: the update
itself, and the device setup pass that ends every update. "Finish setting up"
appears only once the update is confirmed. While the update Repair exists,
open or ignored, it is the only one, and its Try again finishes the setup too.
Clearing its error dismisses it without confirming anything: the setup waits
until a poll finds the panel running the update's build, or until the update
control installs it again.

An APK the panel has not proved it installed keeps the setup fenced: it never
runs on an unverified build.

Each row starts from a failed update and walks the owner through the Repairs
the way Home Assistant does, through its Repairs API, so Core's own deletion
of a finished Repair runs. After every step no panel shows both Repairs,
Finish setting up never shows before the update is confirmed, and an owed
setup with a confirmed update and no pass running is never hidden.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant import repairs as panel_repairs
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_OWED,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    update_unique_id,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.entry_issues import async_reconcile_issues
from custom_components.panel_assistant.failure_store import (
    _DATA_KEY,
    _failure_store,
    async_awaited_replacement_pending,
    async_setup_update_pending,
    async_unproven_app_builds,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from custom_components.panel_assistant.release import (
    ReleaseArtifact,
    ReleaseResolutionError,
    artifact_record,
)
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_apk_submission,
    async_record_update_bundle,
    async_record_update_failure,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .config_flow_helpers import DESCRIPTOR

RECORD = {"did": "d" * 64, "package": "p", "version_code": 1500, "root": False}
INSTALLED = "1.0.6 build 1400"
TARGET = "1.0.7 build 1500"
UPDATE = "update"
SETUP = "setup"
# The APK an update submitted: the panel must prove it runs it.
APK = ReleaseArtifact(
    "build-1500", "1.0.7", "panel.apk", "https://example.test/panel.apk", "0" * 64
)
# What the panel's health line reports for each build it can run.
RUNNING = {
    label: PanelHealth(
        version=label.partition(" build ")[0],
        panel_id="portal",
        build=label.partition(" build ")[2],
        config_hash="0" * 8,
        package=PACKAGE_ID,
        version_code=int(label.partition(" build ")[2]),
    )
    for label in (INSTALLED, TARGET)
}
HOME_READY = PanelStatus(
    0,
    0,
    home_ui={"state": "ready", "reason": "home_ready", "evidence": "dashboard_visible"},
)


class _Coordinator(HaPaneldDataUpdateCoordinator):
    """The panel's poll: its refresh resolves an APK only on the panel's proof."""

    reports_device_setup_complete = False

    def __init__(self, panel: Panel) -> None:
        # No real poll, only its update check, and the refresh a Try again
        # asks for.
        self._panel = panel
        self.hass = panel.hass
        self._entry_id = panel.entry.entry_id

    async def async_refresh(self) -> None:
        panel = self._panel
        if panel.clears_as_refresh_ends:
            # The owner clears the update Repair's error as the refresh ends.
            issue_id = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
            await async_clear_failure(panel.hass, issue_id)
            panel.hass.loop.call_soon(
                ir.async_delete_issue, panel.hass, DOMAIN, issue_id
            )
        if panel.clears_during_refresh:
            # The owner clears the update Repair's error while it is polled.
            menu = await panel._open(UPDATE)
            await panel._step(menu, {"next_step_id": "clear_error"})
            assert (await panel._step(menu, {}))["type"] == "create_entry"
        if panel.ignores_during_refresh:
            # The owner ignores the update Repair while the panel is polled.
            ir.async_ignore_issue(
                panel.hass,
                DOMAIN,
                panel_failure_issue_id(f"update:{panel.entry.entry_id}"),
                True,
            )
        if panel.proves:
            await async_clear_update_failure_if_installed(
                panel.hass,
                panel.entry.entry_id,
                "1.0.7",
                1500,
                installed_package=PACKAGE_ID,
                read_home_proof=AsyncMock(return_value=HOME_READY),
            )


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
        self.entry.runtime_data = type(
            "Runtime", (), {"coordinator": _Coordinator(self)}
        )()
        # Whether the panel can finish its setup now, and every pass's tries.
        self.ready = True
        self.attempt = AsyncMock(side_effect=self._attempt)
        monkeypatch.setattr(device_setup, "async_attempt", self.attempt)
        monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
        monkeypatch.setattr(panel_repairs, "async_update_webview", self._webview)
        # The build the panel runs, and whether its next refresh proves it
        # runs the submitted APK.
        self.health = RUNNING[INSTALLED]
        self.proves = False
        self.ignores_during_refresh = False
        self.clears_during_refresh = False
        self.clears_as_refresh_ends = False
        monkeypatch.setattr(
            panel_repairs,
            "async_resolve_install_choice",
            AsyncMock(return_value=APK),
        )
        # Every Repair the owner could see, after every change to either.
        self.seen: list[set[str]] = []
        hass.bus.async_listen(
            ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, self._record_seen
        )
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

    @callback
    def _record_seen(self, _event: Event[ir.EventIssueRegistryUpdatedData]) -> None:
        self.seen.append(self.visible())

    async def _attempt(
        self, hass: HomeAssistant, entry: Any, *_args: Any, **_kwargs: Any
    ) -> dict[str, Any] | None:
        if await async_setup_update_pending(hass, entry.entry_id, self.health):
            # The real pass refuses first while an APK the running app does
            # not match is unverified.
            return None
        return dict(RECORD) if self.ready else None

    async def _webview(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def _install(self, call: ServiceCall) -> None:
        """The update entity's contract: hold the panel, owe the pass, deliver,
        and run the pass once the panel is released."""
        self.installs.append(dict(call.data))
        assert claim_panel_operation(self.hass, self.entry.entry_id)
        try:
            device_setup.async_mark_owed(
                self.hass, self.entry, device_setup.OWED_UPDATE
            )
            await async_clear_update_failure_if_installed(
                self.hass,
                self.entry.entry_id,
                "1.0.7",
                1500,
                verified_success=True,
                installed_package=PACKAGE_ID,
                verified_successor=True,
                app_completed=True,
                webview_completed=True,
            )
            self.runs(TARGET)
        finally:
            release_panel_operation(self.hass, self.entry.entry_id)
        device_setup.async_start(self.hass, self.entry)

    def runs(self, label: str) -> None:
        """The panel runs this build, and its update entity shows it."""
        self.health = RUNNING[label]
        self.show_update(installed=label, offered=TARGET)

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

    def update_unconfirmed(self) -> bool:
        """The update Repair exists, open or ignored, or was cleared unconfirmed."""
        issue_id = panel_failure_issue_id(f"update:{self.entry.entry_id}")
        return (
            ir.async_get(self.hass).async_get_issue(DOMAIN, issue_id) is not None
            or CONF_DEVICE_SETUP_AWAITS in self.entry.data
        )

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)
        shown = self.visible()
        assert shown != {UPDATE, SETUP}, "one problem shows two Repairs"
        if self.update_unconfirmed():
            assert SETUP not in shown, (
                "Finish setting up before the update is confirmed"
            )
        elif (
            self.owed() is not None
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

    async def restart_with_unverified_apk(self) -> None:
        """An update's APK was submitted and never proved, and Home Assistant
        restarted with the update still owing the setup."""
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_UPDATE)
        await async_record_apk_submission(self.hass, self.entry.entry_id, TARGET, APK)
        await self.restart()

    async def webview_left_with_unverified_apk(self) -> None:
        """The APK was delivered and its WebView step failed; the panel has not
        yet proved it runs the APK."""
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_UPDATE)
        await async_record_apk_submission(self.hass, self.entry.entry_id, TARGET, APK)
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            RuntimeError("The app is installed; its WebView update is unfinished"),
            artifact=artifact_record(APK),
            webview_pending=True,
            app_verified=True,
        )
        self.runs(TARGET)
        await self.settle()

    async def fails_before_delivery(self) -> None:
        """An update failed before it delivered anything, so it owes no pass."""
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            RuntimeError("download timed out"),
        )
        await self.settle()

    async def install_debt_then_unverified_update(self) -> None:
        """An install left the setup owed, then an update's APK went unproved."""
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_INSTALL)
        device_setup.async_raise_issue(self.hass, self.entry)
        await async_record_apk_submission(self.hass, self.entry.entry_id, TARGET, APK)
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            RuntimeError("The panel did not answer after the update"),
        )
        await self.settle()

    async def install_debt_then_refused_update(self) -> None:
        """An install left the setup owed, then the panel refused an update's APK.

        Its Try again needs the panel's proof, and no APK is left unverified.
        """
        device_setup.async_mark_owed(self.hass, self.entry, device_setup.OWED_INSTALL)
        device_setup.async_raise_issue(self.hass, self.entry)
        await async_record_update_failure(
            self.hass,
            self.entry.entry_id,
            self.entry.title,
            TARGET,
            PanelInstallFailureError(self.entry.title, "no_space", "No space left"),
            artifact=artifact_record(APK),
        )
        await self.settle()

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

    async def install_from_update_control(self) -> None:
        """The owner installs the offered build from the panel's update control."""
        await self.hass.services.async_call(
            "update", "install", {"entity_id": self.entity_id}, blocking=True
        )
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

    async def poll(self) -> None:
        """The poll's update check on the build the panel runs, app and WebView."""
        await self.entry.runtime_data.coordinator._async_clear_update_failure(
            self.health, webview_completed=True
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
    panel.runs(TARGET)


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


async def _setting_up(panel: Panel) -> None:
    """Home Assistant sets the entry up again, and its setup looks at what is
    owed before it forwards the platforms."""
    panel.entry.mock_state(panel.hass, ConfigEntryState.NOT_LOADED)
    panel.entry.mock_state(panel.hass, ConfigEntryState.SETUP_IN_PROGRESS)
    device_setup.async_reconcile(panel.hass, panel.entry)
    await panel.settle()


async def _setup_ends(panel: Panel) -> None:
    """Core marks the entry loaded; the entry's own setup does not look again."""
    panel.entry.mock_state(panel.hass, ConfigEntryState.LOADED)
    await panel.settle()


async def _stale_poll(panel: Panel) -> None:
    """A poll whose answer is no longer this panel's by the time it is judged."""
    await panel.entry.runtime_data.coordinator._async_clear_update_failure(
        panel.health, webview_completed=True, is_current=lambda: False
    )
    await panel.settle()


async def _reports_setup_complete(panel: Panel) -> None:
    """The panel app reports, on its own, that its device setup is done."""
    panel.entry.runtime_data.coordinator.reports_device_setup_complete = True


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
    panel.runs(TARGET)
    await panel.settle()


def _finish(expected: str) -> Step:
    async def finish(panel: Panel) -> None:
        result = await panel.finish_setup()
        assert result["type"] == expected, result

    return finish


async def _ignored_during_refresh(panel: Panel) -> None:
    panel.ignores_during_refresh = True


async def _proves(panel: Panel) -> None:
    """The panel's next refresh proves it runs the APK, with its home screen."""
    panel.proves = True


async def _cleared_during_refresh(panel: Panel) -> None:
    panel.clears_during_refresh = True


async def _clears_as_refresh_ends(panel: Panel) -> None:
    panel.clears_as_refresh_ends = True


async def _mark(panel: Panel) -> None:
    """Start watching every Repair state from here, and every pass's tries."""
    panel.seen.clear()
    panel.attempt.reset_mock()


def _never_shown(kind: str) -> Step:
    async def never(panel: Panel) -> None:
        assert all(kind not in shown for shown in panel.seen), panel.seen

    return never


async def _no_pass_tried(panel: Panel) -> None:
    panel.attempt.assert_not_awaited()


async def _apk_still_unverified(panel: Panel) -> None:
    assert await async_setup_update_pending(panel.hass, panel.entry.entry_id)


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
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
    assert panel.visible() == set()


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


async def _update_without_a_build_failed(panel: Panel) -> None:
    """A restart lost the update's target; the build the panel ran before was kept."""
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        None,
        RuntimeError("observation timed out"),
        observed_before=("1.0.6", 1400),
    )
    await panel.settle()


async def _recovered_update_failed(panel: Panel) -> None:
    """The same, with the setup owed anew and no newer build offered."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await _update_without_a_build_failed(panel)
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


async def _provider_recovered_webview_failed(panel: Panel) -> None:
    """The panel's WebView provider ended an update's WebView step unfinished:
    the recovered failure names no app build."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        None,
        RuntimeError("The app is installed; its WebView update is unfinished"),
        webview_pending=True,
    )
    await panel.settle()


async def _try_again_proves_nothing(panel: Panel) -> None:
    """Try again cannot prove the update landed: it holds and runs no pass."""
    tries = panel.attempt.await_count
    result = await panel.try_again()
    assert result["type"] == "form", result
    assert result["errors"] == {"base": "retry_cannot_prove_safe"}
    assert panel.attempt.await_count == tries
    assert panel.owed() == device_setup.OWED_UPDATE


async def _on_a_newer_build_with_nothing_offered(panel: Panel) -> None:
    panel.health = RUNNING[TARGET]
    panel.show_update(installed=TARGET, offered=TARGET)


FAILED = Panel.fails_after_delivery
RESTARTED = Panel.restart_interrupted_update
FOLDED = Panel.setup_repair_then_failed_update
UNVERIFIED = Panel.restart_with_unverified_apk
WEBVIEW_UNVERIFIED = Panel.webview_left_with_unverified_apk
INSTALL_UNVERIFIED = Panel.install_debt_then_unverified_update
INSTALL_REFUSED = Panel.install_debt_then_refused_update
CLEAR = Panel.clear_error
POLL = Panel.poll

ROWS: dict[str, tuple[Step, ...]] = {
    # Try again installs the update; its own pass finishes or leaves the Repair.
    "try-again-installs": (
        FAILED,
        _shows(UPDATE),
        _mark,
        _try_again("create_entry"),
        _never_shown(SETUP),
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
    # Try again cannot go ahead, and the owner clears the error: the update
    # is still unconfirmed, so Finish setting up waits for the panel's build.
    "try-again-held-then-cleared": (
        FAILED,
        _gone,
        _try_again("form"),
        _shows(UPDATE),
        _mark,
        CLEAR,
        _shows(),
        POLL,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Clear error is not confirmation: a poll that finds the build is.
    "clear-error-then-poll-confirms": (
        FAILED,
        _mark,
        CLEAR,
        _shows(),
        _never_shown(SETUP),
        _no_pass_tried,
        POLL,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-poll-confirms-not-ready-then-ready": (
        FAILED,
        CLEAR,
        _at_target,
        POLL,
        _not_ready,
        _finish("form"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-confirmed-stop-asking": (
        FAILED,
        CLEAR,
        _at_target,
        POLL,
        Panel.stop_asking,
        _nothing_owed,
    ),
    # The update control offers the build again; its install runs the pass.
    "clear-error-then-update-control": (
        FAILED,
        CLEAR,
        _shows(),
        _mark,
        Panel.install_from_update_control,
        _never_shown(SETUP),
        _nothing_owed,
    ),
    # Its install is a new update: Finish setting up waits for no other.
    "clear-error-then-update-control-not-ready": (
        FAILED,
        CLEAR,
        _not_ready,
        Panel.install_from_update_control,
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Only a poll still current confirms the build.
    "clear-error-then-stale-poll": (
        FAILED,
        CLEAR,
        _at_target,
        _stale_poll,
        _shows(),
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The panel finishing its setup itself settles the wait with the debt.
    "clear-error-then-panel-reports-setup-done": (
        FAILED,
        CLEAR,
        _reports_setup_complete,
        Panel.restart,
        _nothing_owed,
    ),
    "clear-error-then-restart": (
        FAILED,
        CLEAR,
        Panel.restart,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # A fresh failure brings a new update Repair, which carries what is owed.
    "clear-error-then-fresh-failure": (
        FAILED,
        CLEAR,
        FAILED,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # Even one that failed before it delivered anything, and so owed nothing.
    "clear-error-then-failure-before-delivery": (
        FAILED,
        CLEAR,
        Panel.fails_before_delivery,
        _shows(UPDATE),
        _at_target,
        _not_ready,
        _try_again("create_entry"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The panel reaches the build on its own: no pass runs unasked.
    "panel-reaches-target": (
        FAILED,
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The update is confirmed while another operation holds the panel: the
    # setup Repair waits for it to end rather than staying hidden.
    "panel-reaches-target-while-busy": (
        FAILED,
        _busy,
        _at_target,
        POLL,
        _shows(),
        _idle,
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
    # An ignored update Repair is still the update's: the owner sees neither
    # Repair until it is shown again or the panel confirms the update.
    "ignore-update-then-unignore": (
        FAILED,
        _mark,
        Panel.ignore_update,
        _shows(),
        _never_shown(SETUP),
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
    "ignore-update-then-poll-confirms": (
        FAILED,
        Panel.ignore_update,
        POLL,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The update is confirmed while Home Assistant sets the entry up, after
    # its setup looked: Finish setting up shows once the entry is loaded.
    "update-confirmed-while-entry-sets-up": (
        FAILED,
        _setting_up,
        _shows(UPDATE),
        _at_target,
        POLL,
        _shows(),
        _setup_ends,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # And again at a later setup: each setup that misses it waits once more.
    "update-confirmed-while-entry-sets-up-twice": (
        FAILED,
        _setting_up,
        _at_target,
        POLL,
        _setup_ends,
        _shows(SETUP),
        FAILED,
        _shows(UPDATE),
        _setting_up,
        POLL,
        _shows(),
        _setup_ends,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "cleared-update-confirmed-while-entry-sets-up": (
        FAILED,
        CLEAR,
        _setting_up,
        _shows(),
        _at_target,
        POLL,
        _shows(),
        _setup_ends,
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
        CLEAR,
        _shows(),
        _at_target,
        POLL,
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
        CLEAR,
        _webview_only_update_fails,
        _shows(UPDATE),
        CLEAR,
        POLL,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "webview-only-fails-after-update-then-cleared": (
        FAILED,
        _webview_only_update_fails,
        CLEAR,
        POLL,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "webview-only-fails-after-update-then-webview-current": (
        FAILED,
        _webview_only_update_fails,
        POLL,
        _shows(UPDATE),
        _try_again_proves_nothing,
        _shows(UPDATE),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Try again on the later WebView Repair needs the cleared update's build
    # too: on the old build it proves nothing; on the cleared build it
    # finishes the WebView step, or confirms the build, and runs the pass.
    "clear-error-then-webview-only-fails-then-try-again": (
        FAILED,
        CLEAR,
        _webview_only_update_fails,
        _try_again_proves_nothing,
        _shows(UPDATE),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-webview-only-fails-then-try-again-at-target": (
        FAILED,
        CLEAR,
        _webview_only_update_failed_on(TARGET),
        _mark,
        _try_again("create_entry"),
        _never_shown(SETUP),
        _nothing_owed,
    ),
    "clear-error-then-webview-only-fails-then-try-again-at-target-not-ready": (
        FAILED,
        CLEAR,
        _webview_only_update_failed_on(TARGET),
        _not_ready,
        _try_again("create_entry"),
        _shows(SETUP),
        _ready,
        _finish("create_entry"),
        _nothing_owed,
    ),
    "clear-error-then-webview-refused-then-try-again": (
        FAILED,
        CLEAR,
        _webview_only_update_failed_on(INSTALLED, pending=False),
        _try_again_proves_nothing,
        _shows(UPDATE),
        _on_a_newer_build_with_nothing_offered,
        _mark,
        _try_again("create_entry"),
        _never_shown(SETUP),
        _nothing_owed,
    ),
    # A recovered WebView failure names no app build: once cleared, the next
    # poll confirms the update and Finish setting up shows.
    "provider-recovered-webview-cleared": (
        _provider_recovered_webview_failed,
        _shows(UPDATE),
        CLEAR,
        _shows(),
        POLL,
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
        CLEAR,
        Panel.restart,
        _shows(),
        _at_target,
        POLL,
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
    # An install's own debt does not wait for the update the owner cleared.
    "install-debt-cleared": (
        FOLDED,
        CLEAR,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # An entry that is not set up raises its setup Repair when it is.
    "install-debt-cleared-while-not-set-up": (
        FOLDED,
        _unloaded,
        CLEAR,
        _shows(),
        _set_up_again,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # Unless an APK is unverified: every pass is fenced, so it waits too.
    "install-debt-with-unverified-apk-cleared": (
        INSTALL_UNVERIFIED,
        CLEAR,
        _shows(),
        POLL,
        _shows(),
        _apk_still_unverified,
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The owner clears the update Repair as Try again's refresh ends without
    # proof: once that Try again is over, the install's debt shows.
    "install-debt-cleared-as-try-again-refresh-ends": (
        INSTALL_REFUSED,
        _at_target,
        _clears_as_refresh_ends,
        _mark,
        _try_again("form"),
        _shows(SETUP),
        _no_pass_tried,
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The production order on main: Home Assistant restarted with the APK
    # unverified. Only the update Repair shows, and its Try again finishes.
    "unverified-restart-try-again": (
        UNVERIFIED,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
    # Try again finds the panel on the APK: its refresh proves it, and the
    # setup runs without Finish setting up ever showing meanwhile.
    "unverified-at-target-proved": (
        UNVERIFIED,
        _at_target,
        _proves,
        _mark,
        _try_again("create_entry"),
        _never_shown(SETUP),
        _nothing_owed,
    ),
    # Without the panel's proof the update Repair stays, alone, and no pass
    # is spent on a build that is not verified.
    "unverified-at-target-unproved": (
        UNVERIFIED,
        _at_target,
        _mark,
        _try_again("form"),
        _shows(UPDATE),
        _no_pass_tried,
        _apk_still_unverified,
    ),
    # The owner ignores the update Repair while Try again polls the panel:
    # ignoring confirms nothing, so nothing runs and nothing else shows.
    "unverified-ignored-during-try-again": (
        UNVERIFIED,
        _at_target,
        _ignored_during_refresh,
        _mark,
        _try_again("form"),
        _shows(),
        _never_shown(SETUP),
        _no_pass_tried,
        Panel.unignore_update,
        _shows(UPDATE),
    ),
    # Clearing it while Try again polls is no proof either: nothing runs
    # until a poll finds the panel running the APK.
    "unverified-cleared-during-try-again": (
        UNVERIFIED,
        _at_target,
        _cleared_during_refresh,
        _mark,
        _try_again("form"),
        _shows(),
        _never_shown(SETUP),
        _no_pass_tried,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    # The APK was delivered and its WebView failed: Try again installs the
    # WebView, and the panel's proof in the refresh after it confirms both.
    "webview-proved": (
        WEBVIEW_UNVERIFIED,
        _proves,
        _mark,
        _try_again("create_entry"),
        _never_shown(SETUP),
        _nothing_owed,
    ),
    "webview-awaiting-proof": (
        WEBVIEW_UNVERIFIED,
        _mark,
        _try_again("menu"),
        _shows(UPDATE),
        _no_pass_tried,
    ),
    # Clearing the unverified update's error: nothing shows until a poll
    # finds the panel running the APK, and then Finish setting up works.
    "unverified-cleared-then-poll-confirms": (
        UNVERIFIED,
        _mark,
        CLEAR,
        _shows(),
        POLL,
        _shows(),
        _apk_still_unverified,
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "unverified-cleared-then-restart": (
        UNVERIFIED,
        CLEAR,
        Panel.restart,
        _shows(),
        _at_target,
        POLL,
        _shows(SETUP),
        _finish("create_entry"),
        _nothing_owed,
    ),
    "unverified-cleared-then-update-control": (
        UNVERIFIED,
        CLEAR,
        _mark,
        Panel.install_from_update_control,
        _never_shown(SETUP),
        _nothing_owed,
    ),
    "unverified-ignored-then-unignore": (
        UNVERIFIED,
        Panel.ignore_update,
        _shows(),
        Panel.unignore_update,
        _shows(UPDATE),
        _try_again("create_entry"),
        _nothing_owed,
    ),
}


@pytest.mark.parametrize("steps", list(ROWS.values()), ids=list(ROWS))
async def test_a_failed_update_is_one_repair_at_every_step(
    panel: Panel, steps: tuple[Step, ...]
) -> None:
    for step in steps:
        await step(panel)


async def test_the_pass_runs_and_logs_when_the_work_it_waited_for_fails(
    panel: Panel, caplog: pytest.LogCaptureFixture
) -> None:
    """An update's grant repair that raises is logged, and the pass still runs."""
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)

    async def grant_repair() -> None:
        raise RuntimeError("grant repair broke")

    after = panel.hass.async_create_task(grant_repair(), eager_start=False)
    device_setup.async_start(panel.hass, panel.entry, after=after)
    await panel.settle()
    assert [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING
        and record.exc_info is not None
        and str(record.exc_info[1]) == "grant repair broke"
    ]
    panel.attempt.assert_awaited_once()
    await _nothing_owed(panel)


async def test_an_apk_proof_never_confirms_another_update_build(panel: Panel) -> None:
    """The panel's proof that it runs a typed APK confirms that APK's build only.

    An earlier update to a higher build failed before it delivered anything;
    its build is still needed before the update Repair clears.
    """
    higher = "1.0.8 build 1600"
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        higher,
        RuntimeError("download timed out before dispatch"),
    )
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        TARGET,
        RuntimeError("The app is installed; its WebView update is unfinished"),
        artifact=artifact_record(APK),
        webview_pending=True,
        app_verified=True,
    )
    await panel.settle()
    assert panel.visible() == {UPDATE}
    panel.runs(TARGET)
    home = AsyncMock(return_value=HOME_READY)
    await panel.entry.runtime_data.coordinator._async_clear_update_failure(
        panel.health, webview_completed=True, read_home_proof=home
    )
    home.assert_awaited_once()
    await panel.settle()
    assert panel.visible() == {UPDATE}, "HOME from build 1500 cannot prove build 1600"
    assert panel.owed() == device_setup.OWED_UPDATE
    panel.attempt.assert_not_awaited()


async def _confirmed_then_send_withdrawn(panel: Panel) -> None:
    """The next update saved its goal, then stopped before anything was sent."""
    await panel.panel_reports_target()
    submission = await async_record_apk_submission(
        panel.hass, panel.entry.entry_id, TARGET, APK
    )
    await submission.discard()


@pytest.mark.parametrize(
    ("ends", "ignored", "shown"),
    [
        (Panel.panel_reports_target, False, {SETUP}),
        (Panel.panel_reports_target, True, {SETUP}),
        (Panel.clear_error, False, set()),
        (_confirmed_then_send_withdrawn, False, {SETUP}),
    ],
    ids=[
        "confirmed",
        "ignored then confirmed",
        "cleared by the owner",
        "confirmed, then a new send withdrawn",
    ],
)
async def test_a_power_cut_never_brings_back_an_ended_update_repair(
    hass_storage: dict[str, Any],
    panel: Panel,
    ends: Callable[[Panel], Awaitable[None]],
    ignored: bool,
    shown: set[str],
) -> None:
    """The report's end is saved at once, the Repair's only after a delay."""
    await panel.fails_after_delivery()
    issue_id = panel_failure_issue_id(f"update:{panel.entry.entry_id}")
    registry = ir.async_get(panel.hass)
    if ignored:
        ir.async_ignore_issue(panel.hass, DOMAIN, issue_id, True)
    on_disk = registry.issues[(DOMAIN, issue_id)]
    await ends(panel)
    assert registry.async_get_issue(DOMAIN, issue_id) is None

    # Power is lost before the issue registry's delayed save.
    registry.issues[(DOMAIN, issue_id)] = on_disk
    del panel.hass.data[f"{DOMAIN}.failure_repair_store"]
    await panel.restart()

    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert panel.visible() == shown


async def test_an_apk_proof_never_confirms_a_later_update_build(panel: Panel) -> None:
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        TARGET,
        RuntimeError("The app is installed; its WebView update is unfinished"),
        artifact=artifact_record(APK),
        webview_pending=True,
        app_verified=True,
    )
    await async_record_update_failure(
        panel.hass,
        panel.entry.entry_id,
        panel.entry.title,
        "1.0.8 build 1600",
        RuntimeError("download timed out before dispatch"),
    )
    await panel.settle()
    assert panel.visible() == {UPDATE}
    panel.runs(TARGET)
    await panel.entry.runtime_data.coordinator._async_clear_update_failure(
        panel.health,
        webview_completed=True,
        read_home_proof=AsyncMock(return_value=HOME_READY),
    )
    await panel.settle()
    assert panel.visible() == {UPDATE}, (
        "HOME from build 1500 cannot prove a later build 1600"
    )


async def test_a_failure_recorded_while_clear_error_submits_stays_awaited(
    panel: Panel,
) -> None:
    """Clear error waits for every build in the report it clears.

    A later update's failure that lands while the owner's Clear error is
    submitting is either cleared with it, and awaited, or left as its Repair.
    """
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await panel.fails_before_delivery()
    higher = "1.0.8 build 1600"

    async def later_failure() -> None:
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            higher,
            RuntimeError("download timed out"),
        )

    menu = await panel._open(UPDATE)
    await panel._step(menu, {"next_step_id": "clear_error"})
    store = _failure_store(panel.hass)
    async with store.lock:
        clear = asyncio.create_task(panel._step(menu, {}))
        await asyncio.sleep(0.05)
        later = asyncio.create_task(later_failure())
        await asyncio.sleep(0.05)
    assert (await clear)["type"] == "create_entry"
    await later
    await panel.settle()
    panel.runs(TARGET)
    await panel.poll()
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
    panel.ready = False
    device_setup.async_mark_owed(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await panel.fails_before_delivery()
    panel.runs(TARGET)
    assert panel.visible() == {UPDATE}
    menu = await panel._open(UPDATE)

    async def later_failure() -> None:
        await async_record_update_failure(
            panel.hass,
            panel.entry.entry_id,
            panel.entry.title,
            "1.0.8 build 1600",
            RuntimeError("download timed out"),
        )

    store = _failure_store(panel.hass)
    async with store.lock:
        retry = asyncio.create_task(panel._step(menu, {"next_step_id": "retry"}))
        await asyncio.sleep(0.05)
        if newer_failure:
            later = asyncio.create_task(later_failure())
            await asyncio.sleep(0.05)
    result = await retry
    if newer_failure:
        await later
    await panel.settle()
    if result["type"] == "progress":
        await panel._step(menu, {})
        await panel.settle()
    assert panel.visible() == ({UPDATE} if newer_failure else {SETUP})


@pytest.mark.parametrize(
    ("ending", "counts"),
    [
        ("power-lost", True),
        ("failed", True),
        ("failed-unsent", False),
        ("discarded", False),
        ("refused", False),
        ("proven", False),
        ("older-proven", False),
    ],
)
async def test_only_the_apk_sent_after_clear_error_counts(
    panel: Panel, ending: str, counts: bool
) -> None:
    """A cleared delivery stays cleared; a newer one stands on its own.

    Held against the other panels, and shown as a Repair after a restart, is
    only what was sent since the owner's Clear error.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)
    label, code = "1.0.8 build 1600", 1600
    if ending == "older-proven":
        # The owner went back to a build that never reaches the cleared one.
        newer = replace(newer, tag="build-1450", version="1.0.6")
        label, code = "1.0.6 build 1450", 1450

    async def held_after_restart() -> set[str]:
        hass.data.pop(_DATA_KEY)
        await panel.restart()
        builds = await async_unproven_app_builds(hass, [entry_id])
        return {build.version for build in builds.get(entry_id, set())}

    async def fail() -> None:
        await async_record_update_failure(
            hass, entry_id, "Portal", label, RuntimeError("timed out")
        )

    await panel.restart_with_unverified_apk()
    await panel.clear_error()
    assert await held_after_restart() == set()
    assert panel.visible() == set()

    # As an install does: its intent first, then the APK.
    await async_record_update_bundle(hass, entry_id, label, artifact_record(newer))
    if ending == "failed-unsent":
        await fail()
    else:
        submission = await async_record_apk_submission(hass, entry_id, label, newer)
        if ending == "failed":
            await fail()
        elif ending == "discarded":
            await submission.discard()
        elif ending == "refused":
            await submission.refuse()
        elif ending in {"proven", "older-proven"}:
            await async_record_update_bundle(
                hass, entry_id, label, artifact_record(newer), app_verified=True
            )
            await async_clear_update_failure_if_installed(
                hass,
                entry_id,
                newer.version,
                code,
                verified_success=True,
                webview_completed=True,
                app_completed=True,
                installed_package=PACKAGE_ID,
                installed_artifact=newer,
            )

    assert await held_after_restart() == ({"1.0.8"} if counts else set())
    shown = counts or ending == "failed-unsent"
    assert panel.visible() == ({UPDATE} if shown else set())
    assert {"target_version": TARGET} in panel.entry.data[CONF_DEVICE_SETUP_AWAITS]
    if shown:
        # Clear error again lets go of this one too.
        await panel.clear_error()
        assert await held_after_restart() == set()
        assert panel.visible() == set()


@pytest.mark.parametrize("proof", ["poll", "refresh"])
@pytest.mark.parametrize("label", ["1.0.8 build 1600", "1.0.7 build 1600", "1.0.7"])
async def test_a_cleared_build_proved_later_leaves_a_newer_failure(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, proof: str, label: str
) -> None:
    """The panel shows the build whose error was cleared, not the one that failed."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    version, _, code = label.partition(" build ")
    newer = replace(APK, tag="build-1600", version=version, sha256="1" * 64)
    if not code:
        # A release's label has no build number: only its descriptor says it.
        signed = replace(DESCRIPTOR, version_name=version, version_code=1600)
        newer = replace(newer, tag="v1.0.7", descriptor=signed)
    await panel.restart_with_unverified_apk()
    await panel.clear_error()
    # The next update fails before it sends anything.
    artifact = artifact_record(newer)
    await async_record_update_bundle(hass, entry_id, label, artifact)
    await async_record_update_failure(
        hass,
        entry_id,
        "Portal",
        label,
        RuntimeError("download timed out"),
        artifact=artifact,
    )
    assert panel.visible() == {UPDATE}

    panel.runs(TARGET)
    if proof == "poll":
        await panel.panel_reports_target()
    else:
        panel.proves = True
        await panel.entry.runtime_data.coordinator.async_refresh()
        await panel.settle()

    assert panel.visible() == {UPDATE}

    # Its Try again is for the update that failed, after a restart too.
    await panel.restart()
    assert panel.visible() == {UPDATE}
    resolve = AsyncMock(side_effect=ReleaseResolutionError)
    monkeypatch.setattr(panel_repairs, "async_resolve_install_choice", resolve)
    panel.show_update(installed=TARGET, offered=label)
    await panel.try_again()
    assert [call.args[1] for call in resolve.await_args_list] == [newer.tag]


@pytest.mark.parametrize("failed_last", ["cleared-build", "no-build"])
async def test_a_newer_failure_stays_when_another_followed_it(
    panel: Panel, failed_last: str
) -> None:
    """The panel shows the build whose error was cleared; 1.0.8 is still owed."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)
    await panel.restart_with_unverified_apk()
    await panel.clear_error()
    failures: list[tuple[str | None, ReleaseArtifact | None]] = [
        ("1.0.8 build 1600", newer),
        (TARGET, APK) if failed_last == "cleared-build" else (None, None),
    ]
    for label, apk in failures:
        await async_record_update_failure(
            hass,
            entry_id,
            "Portal",
            label,
            RuntimeError("download timed out"),
            artifact=artifact_record(apk) if apk else None,
            observed_before=None if apk else ("1.0.6", 1400),
        )

    panel.runs(TARGET)
    panel.proves = True
    for _ in range(2):
        await panel.entry.runtime_data.coordinator.async_refresh()
        await panel.settle()
        assert panel.visible() == {UPDATE}
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    report = await async_failure_events(hass, issue_id)
    assert "1.0.8 build 1600" in [event["target_version"] for event in report]


@pytest.mark.parametrize("landed", ["webview", "gecko"])
@pytest.mark.parametrize("cleared_one", [False, True])
async def test_the_other_engine_of_a_cleared_release_ends_only_its_own_wait(
    panel: Panel, landed: str, cleared_one: bool
) -> None:
    """One release has a file for each engine, with one name and build number."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    engines = {"webview": DESCRIPTOR.supported_abis, "gecko": ("arm64-v8a",)}
    files = {
        engine: replace(
            APK,
            sha256=digit * 64,
            descriptor=replace(
                DESCRIPTOR,
                version_name="1.0.7",
                version_code=1500,
                supported_abis=abis,
            ),
        )
        for digit, (engine, abis) in zip("12", engines.items(), strict=True)
    }
    other = "gecko" if landed == "webview" else "webview"
    first, second = (landed, other) if cleared_one else (other, landed)
    await async_record_apk_submission(hass, entry_id, "1.0.7", files[first])
    await panel.restart()
    await panel.clear_error()
    await async_record_apk_submission(hass, entry_id, "1.0.7", files[second])
    await panel.restart()
    assert panel.visible() == {UPDATE}

    ready = replace(HOME_READY, webview=SimpleNamespace(renderer_engine=landed))
    for _ in range(2):
        await async_clear_update_failure_if_installed(
            hass,
            entry_id,
            "1.0.7",
            1500,
            installed_package=PACKAGE_ID,
            observed_renderer=landed,
            verified_stable_code=1500,
            webview_completed=True,
            read_home_proof=AsyncMock(return_value=ready),
        )
        await panel.settle()
    held = await async_unproven_app_builds(hass, [entry_id])
    assert (panel.visible(), bool(held)) == (
        ({UPDATE}, True) if cleared_one else (set(), False)
    )


@pytest.mark.parametrize("failed_since", [None, "same-build", "webview", "no-build"])
async def test_going_back_to_a_cleared_build_ends_the_wait_for_a_newer_one(
    panel: Panel, failed_since: str | None
) -> None:
    """The panel shows the older build it was sent, so its setup is asked for."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)

    async def fails_unsent(label: str, apk: ReleaseArtifact) -> None:
        await async_record_update_failure(
            hass,
            entry_id,
            "Portal",
            label,
            RuntimeError("download timed out"),
            artifact=artifact_record(apk),
        )
        await panel.settle()

    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    await fails_unsent("1.0.8 build 1600", newer)
    await panel.clear_error()
    await async_record_apk_submission(hass, entry_id, TARGET, APK)
    await panel.restart()
    await panel.clear_error()
    if failed_since == "same-build":
        await fails_unsent(TARGET, APK)
    elif failed_since == "webview":
        await _provider_recovered_webview_failed(panel)
    elif failed_since == "no-build":
        await _update_without_a_build_failed(panel)

    panel.runs(TARGET)
    panel.proves = True
    await panel.entry.runtime_data.coordinator.async_refresh()
    await panel.settle()

    assert panel.visible() == {SETUP}
    await panel.finish_setup()
    assert panel.visible() == set()
    assert not panel.owed()


@pytest.mark.parametrize("ending", ["restarted", "discarded", "unanswered"])
async def test_clear_error_during_a_second_delivery_covers_the_first(
    panel: Panel, ending: str
) -> None:
    """A failure after it brings back only the delivery that itself failed."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)
    label = "1.0.8 build 1600"
    await panel.restart_with_unverified_apk()
    assert claim_panel_operation(hass, entry_id)
    submission = await async_record_apk_submission(hass, entry_id, label, newer)
    await panel.clear_error()
    if ending == "restarted":
        hass.data.pop(_DATA_KEY)
        release_panel_operation(hass, entry_id)
        await panel.restart()
    elif ending == "discarded":
        await submission.discard()
    await async_record_update_failure(
        hass, entry_id, "Portal", label, RuntimeError("no route")
    )
    release_panel_operation(hass, entry_id)
    assert panel.visible() == {UPDATE}
    builds = await async_unproven_app_builds(hass, [entry_id])
    assert {build.version for build in builds.get(entry_id, set())} == (
        {"1.0.8"} if ending == "unanswered" else set()
    )


def _release_file(version: str, code: int, *, gecko: bool = False) -> ReleaseArtifact:
    """A published file; its label, unlike a test build's, has no build number."""
    return replace(
        APK,
        tag=f"v{version}",
        version=version,
        sha256=f"{code:x}{'e' if gecko else 'f'}".ljust(64, "0"),
        descriptor=replace(
            DESCRIPTOR,
            version_name=version,
            version_code=code,
            supported_abis=("arm64-v8a",) if gecko else DESCRIPTOR.supported_abis,
        ),
    )


async def _panel_shows(
    panel: Panel,
    version: str,
    code: int,
    engine: str,
    *,
    newest: bool = True,
    feed: bool = False,
    dashboard: bool = True,
) -> None:
    """The poll finds the panel's dashboard on this file of the newest release.

    It reads the version first. Which engine runs, and without a build feed also
    whether the build is the newest, is known only with the status after.
    As in the coordinator, only the status is judged without a Repair, and for an
    owed setup alone. Each reading confirms an update that the owner cleared.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    health = replace(panel.health, version=version, version_code=code)
    fed = code if newest and feed else None
    if UPDATE in panel.visible():
        await async_clear_update_failure_if_installed(
            hass,
            entry_id,
            version,
            code,
            installed_package=PACKAGE_ID,
            observed_renderer=None,
            verified_successor=fed is not None,
            verified_current_code=fed,
        )
    await device_setup.async_confirm_awaited_update(hass, panel.entry, health)
    if UPDATE in panel.visible() or (
        panel.owed() is not None
        and (
            await async_setup_update_pending(hass, entry_id, health)
            or await async_awaited_replacement_pending(hass, entry_id)
        )
    ):
        ready = replace(HOME_READY, webview=SimpleNamespace(renderer_engine=engine))
        if not dashboard:
            ready = replace(ready, home_ui={"state": "starting"})
        await async_clear_update_failure_if_installed(
            hass,
            entry_id,
            version,
            code,
            installed_package=PACKAGE_ID,
            observed_renderer=engine,
            verified_successor=newest,
            verified_current_code=fed,
            verified_stable_code=code if newest else None,
            webview_completed=True,
            read_home_proof=AsyncMock(return_value=ready),
        )
        await device_setup.async_confirm_awaited_update(hass, panel.entry, health)
    await panel.settle()


async def test_an_older_update_is_settled_while_the_other_engine_is_owed(
    panel: Panel,
) -> None:
    """1.0.8 for one engine never arrived; the panel runs 1.0.8 for the other."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    gecko = _release_file("1.0.8", 1600, gecko=True)
    await async_record_update_failure(
        hass,
        entry_id,
        "Portal",
        "1.0.8",
        RuntimeError("download timed out"),
        artifact=artifact_record(gecko),
    )
    await async_record_apk_submission(
        hass, entry_id, "1.0.7", _release_file("1.0.7", 1500)
    )
    await panel.restart()
    assert await async_unproven_app_builds(hass, [entry_id])

    for _ in range(2):
        await _panel_shows(panel, "1.0.8", 1600, "webview")
        assert await async_unproven_app_builds(hass, [entry_id]) == {}
        assert panel.visible() == {UPDATE}
        await panel.restart()
    report = await async_failure_events(
        hass, panel_failure_issue_id(f"update:{entry_id}")
    )
    assert [event["target_version"] for event in report] == ["1.0.8"]

    await _panel_shows(panel, "1.0.8", 1600, "gecko")
    assert panel.visible() == set()


async def test_a_failure_without_a_build_ends_beside_a_cleared_update(
    panel: Panel,
) -> None:
    """The owner cleared 1.0.8; what failed since only needs a newer app."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    newer = replace(APK, tag="build-1600", version="1.0.8", sha256="1" * 64)
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_apk_submission(hass, entry_id, "1.0.8 build 1600", newer)
    await panel.restart()
    await panel.clear_error()
    await _update_without_a_build_failed(panel)
    assert panel.visible() == {UPDATE}
    await panel.panel_reports_old_build()
    assert panel.visible() == {UPDATE}

    panel.runs(TARGET)
    panel.proves = True
    await panel.entry.runtime_data.coordinator.async_refresh()
    await panel.settle()
    assert panel.visible() == set()
    assert {"target_version": "1.0.8 build 1600"} in panel.entry.data[
        CONF_DEVICE_SETUP_AWAITS
    ]
    await panel.restart()
    assert panel.visible() == set()


@pytest.mark.parametrize("since", ["other-engine", "newer-unanswered", "older-build"])
async def test_a_cleared_update_is_still_awaited_unless_the_last_apk_sent_runs(
    panel: Panel, since: str
) -> None:
    """What failed last names no build, and the panel runs none that ends the wait.

    That failure ends all the same, unless the panel runs the build of the last
    APK sent, whose own file is for the other engine.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    files = [
        _release_file("1.0.9", 1700),
        _release_file("1.0.8", 1600, gecko=since == "other-engine"),
    ]
    if since == "newer-unanswered":
        files = [
            _release_file("1.0.7", 1500),
            _release_file("1.0.8", 1600),
            _release_file("1.0.9", 1700),
        ]
    for apk in files:
        await async_record_apk_submission(hass, entry_id, apk.version, apk)
        await panel.restart()
        await panel.clear_error()
    await _update_without_a_build_failed(panel)
    assert panel.visible() == {UPDATE}

    running = ("1.0.7", 1500) if since == "older-build" else ("1.0.8", 1600)
    await _panel_shows(panel, *running, "webview")
    assert panel.visible() == ({UPDATE} if since == "other-engine" else set())
    assert {"target_version": "1.0.9"} in panel.entry.data[CONF_DEVICE_SETUP_AWAITS]


@pytest.mark.parametrize("known", ["with-the-feed", "with-the-status", "a-poll-later"])
@pytest.mark.parametrize(
    "running", [("1.0.7", 1500, "webview"), ("1.0.8", 1600, "gecko")]
)
async def test_a_cleared_update_that_runs_ends_the_wait_it_replaced(
    panel: Panel, running: tuple[str, int, str], known: str
) -> None:
    """1.0.7 was sent after the wait for 1.0.9 began, and both were cleared.

    Whether the panel runs the newest build is ``known`` sooner or later.
    """
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    for version, code in (("1.0.9", 1700), ("1.0.7", 1500)):
        apk = _release_file(version, code)
        await async_record_apk_submission(hass, entry_id, version, apk)
        await panel.restart()
        await panel.clear_error()
    await _update_without_a_build_failed(panel)
    assert panel.visible() == {UPDATE}

    if known == "a-poll-later":
        await _panel_shows(panel, *running, newest=False)
    await _panel_shows(panel, *running, feed=known == "with-the-feed")
    assert CONF_DEVICE_SETUP_AWAITS not in panel.entry.data
    assert panel.visible() == {SETUP}


@pytest.mark.parametrize("restarted", [False, True])
async def test_finish_setting_up_works_once_an_older_build_replaced_the_wait(
    panel: Panel, restarted: bool
) -> None:
    """1.0.9 never answered and was cleared; the panel then came back on 1.0.7."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    device_setup.async_mark_owed(hass, panel.entry, device_setup.OWED_UPDATE)
    await async_record_apk_submission(
        hass, entry_id, "1.0.9", _release_file("1.0.9", 1700)
    )
    await panel.restart()
    await panel.clear_error()
    assert panel.visible() == set()
    await async_record_apk_submission(
        hass, entry_id, "1.0.7", _release_file("1.0.7", 1500)
    )
    await panel.restart()
    assert panel.visible() == {UPDATE}

    panel.runs(TARGET)
    await _panel_shows(panel, "1.0.7", 1500, "webview", newest=False)
    assert panel.visible() == {SETUP}
    if restarted:
        await panel.restart()
        assert panel.visible() == {SETUP}, "the restart brought the wait back"

    await panel.finish_setup()
    assert panel.visible() == set()
    assert not panel.owed()

    # A later update that never reached the panel does not bring 1.0.9 back.
    await panel.fails_before_delivery()
    assert not await async_setup_update_pending(hass, entry_id, panel.health)


@pytest.mark.parametrize(
    ("offered", "sent", "installs"),
    [
        ("1.0.8", 1501, True),
        ("1.0.7", 1501, False),
        ("1.0.7 + WebView", 1501, False),
        ("1.0.8", 1500, False),
    ],
)
async def test_try_again_installs_what_is_newer_than_a_build_of_the_same_name(
    panel: Panel,
    monkeypatch: pytest.MonkeyPatch,
    offered: str,
    sent: int,
    installs: bool,
) -> None:
    """The panel runs one build of 1.0.7, and that or another one was sent."""
    hass, entry_id = panel.hass, panel.entry.entry_id
    webview = AsyncMock(return_value=None)
    monkeypatch.setattr(panel_repairs, "async_update_webview", webview)
    await async_record_apk_submission(
        hass, entry_id, "1.0.7", _release_file("1.0.7", sent)
    )
    await async_record_update_failure(
        hass,
        entry_id,
        "Portal",
        "1.0.7",
        RuntimeError("The app is installed; its WebView update is unfinished"),
        artifact=artifact_record(_release_file("1.0.7", 1500)),
        webview_pending=True,
        app_verified=True,
    )
    panel.entry.runtime_data.coordinator.data = SimpleNamespace(
        health=replace(RUNNING[TARGET]), status=None
    )
    panel.show_update(installed="1.0.7", offered=offered)
    await panel.try_again()
    assert (len(panel.installs), webview.await_count) == (
        (1, 0) if installs else (0, 1)
    )
