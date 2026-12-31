"""Shelly's buttons after the app is installed again on a panel already listed.

The owner's choice, the add-by-address dialog, the install job, the launch and
the device setup pass are all the real ones. The panel is the shell stand-in
of test_deferred_admin.py; only its answers, the download and the package
install are stand-ins.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import (
    adb_credentials,
    adb_protocol,
    config_flow,
    device_setup,
    install_adb,
    install_executor,
    install_jobs,
    local_adb,
    provisioning,
)
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    CONF_SHELLY_OVERLAY,
    CONF_SHELLY_OVERLAY_STATE,
    DOMAIN,
)
from custom_components.panel_assistant.install_jobs import (
    InstallPhase,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.overview import overview_cards
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.shelly_overlay import SHELLY_OVERLAY_SHOWN
from custom_components.panel_assistant.status import PanelDevice, PanelStatus
from custom_components.panel_assistant.vendor_provisioning import (
    SHELLY_LAUNCHER,
    SHELLY_RESTORE_RECORD,
)

from . import config_flow_helpers, install_executor_harness
from .config_flow_helpers import DESCRIPTOR, RELEASE, _choose_version, _start_step
from .install_adb_fakes import _single_output
from .install_executor_harness import Harness, artifact
from .patch_bindings import set_everywhere
from .test_deferred_admin import DID, PACKAGE, panel  # noqa: F401
from .test_install_adb_grants import _run_on_stand_in_panel
from .test_transport import WsClientFactory
from .test_typed_pa_commands import FakeCommands, _target

install_release_catalog = config_flow_helpers.install_release_catalog
emulate_home_assistant_store_file = (
    install_executor_harness.emulate_home_assistant_store_file
)

LINK = "c" * 64
NEW_DID = "e" * 64
OVERLAY = f"appop.{SHELLY_LAUNCHER}.SYSTEM_ALERT_WINDOW"


@pytest.fixture
def shelly(panel: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """A Shelly Wall Display with the app installed and its buttons hidden."""
    state, directory = panel.state, panel.directory
    state.app_installed = True
    state.health = replace(
        state.health,
        version=RELEASE.version,
        version_code=DESCRIPTOR.version_code,
        protocol=(5, 5),
        installation_identity=True,
        legacy_discovery_id=LINK,
        setup_complete=True,
    )
    # What an earlier install leaves: Shelly's own mode recorded, then denied.
    (directory / "prop.ro.product.device").write_text("Jenna\n")
    (directory / f"package.{SHELLY_LAUNCHER}").touch()
    (directory / "shelly-record").write_text("stargate_overlay=allow\n")
    (directory / OVERLAY).write_text("deny\n")
    (directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    panel.hass.config_entries.async_update_entry(
        panel.entry,
        data={
            **panel.entry.data,
            "installation_identity": True,
            "legacy_did": LINK,
        },
        minor_version=3,
    )

    class ShellyDevice(adb_protocol.AdbDeviceAsync):  # type: ignore[misc]
        """The stand-in panel, running Shelly's programs in its real shell."""

        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            moved = re.search(r"echo HAPANELD_PREVIOUS_HOME:([0-9a-f]{32}):", command)
            if moved is not None:
                yield f"HAPANELD_PREVIOUS_HOME:{moved[1]}:0\n".encode()
                return
            match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
            assert match is not None, command
            if match[1] == "LAUNCH":
                yield _single_output("LAUNCH", match[2], ["Status: ok"], 0)
            elif match[1] in ("VENDOR", "SHELLY_OVERLAY"):
                yield _run_on_stand_in_panel(
                    command.replace(
                        SHELLY_RESTORE_RECORD, str(directory / "shelly-record")
                    ),
                    directory,
                )
            else:
                async for chunk in super().streaming_shell(command, **kwargs):
                    yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", ShellyDevice)

    async def health(_client: Any) -> Any:
        if not state.app_installed:
            raise CannotConnectError
        if (directory / "home_ack").exists():
            state.health = replace(state.health, home_pending=False)
        return state.health

    async def setup_complete(_client: Any) -> bool:
        return (await health(_client)).setup_complete

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    monkeypatch.setattr(HaPaneldClient, "async_get_setup_complete", setup_complete)
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(
            return_value=PanelStatus(
                0,
                0,
                panel_assistant_device=PanelDevice(
                    manufacturer="Shelly", model="Wall Display"
                ),
            )
        ),
    )

    async def probe(*_args: Any, keep_installed: Any = None, **_kwargs: Any) -> Any:
        if state.app_installed and keep_installed is not None:
            device = ShellyDevice()
            await device.connect()
            keep_installed(device)
        return InstallTargetProbe(
            InstallTargetState.INSTALLED
            if state.app_installed
            else InstallTargetState.INSTALL_CANDIDATE,
            "Test Panel",
            "SERIAL-1",
            "arm64-v8a",
            34,
        )

    set_everywhere(monkeypatch, provisioning, "async_probe_install_target", probe)

    # The install itself: the real job store, executor and launch.
    set_everywhere(
        monkeypatch,
        install_jobs,
        "async_get_install_job_manager",
        async_get_install_job_manager,
    )
    launch = install_adb.async_start_installed_app
    harness = Harness(monkeypatch, expected_version=RELEASE.version)
    monkeypatch.setattr(install_executor, "async_start_installed_app", launch)
    monkeypatch.setattr(install_executor.HaPaneldClient, "async_get_health", health)
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    package_install = install_executor.async_install_staged_apk

    async def install(*args: Any, **kwargs: Any) -> Any:
        outcome = await package_install(*args, **kwargs)
        state.app_installed = True
        return outcome

    monkeypatch.setattr(install_executor, "async_install_staged_apk", install)
    for name in ("async_get_durable_adb_credential", "async_get_adb_credential"):
        set_everywhere(monkeypatch, adb_credentials, name, harness.async_credential)
    release = replace(
        RELEASE, descriptor=replace(DESCRIPTOR, apk_size=artifact().apk_size)
    )
    monkeypatch.setattr(
        config_flow, "async_resolve_install_choice", AsyncMock(return_value=release)
    )
    monkeypatch.setattr(config_flow, "async_offer_ha_url", AsyncMock())
    monkeypatch.setattr(config_flow, "_SETUP_POLL_SECONDS", 0.01)
    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 1)
    return panel


async def _install_again(hass: HomeAssistant, shelly: Any) -> None:
    """The app is uninstalled in Android; its owner adds the panel once more."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    state.app_installed = False
    (directory / "home").unlink()
    (directory / "incomplete.setup").touch()
    state.health = replace(state.health, discovery_id=NEW_DID, setup_complete=False)

    form = await _start_step(hass, "add_panel")
    choose = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_ADDRESS: entry.data[CONF_ADDRESS]}
    )
    confirm = await _choose_version(hass, choose)
    assert confirm["step_id"] == "confirm_reinstall_candidate"
    result = await hass.config_entries.flow.async_configure(confirm["flow_id"], {})
    assert result["step_id"] == "install_progress"
    await hass.async_block_till_done()
    while (
        result["type"] is FlowResultType.SHOW_PROGRESS
        and result["step_id"] == "install_progress"
    ) or result["type"] is FlowResultType.SHOW_PROGRESS_DONE:
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "panel_setup"
    # The reinstall itself denied Shelly's overlay before device setup runs.
    assert (directory / OVERLAY).read_text().strip() == "deny"
    # The entry takes the new app's identity and reloads.
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # The owner finishes the panel's own setup, which makes the app HOME, and
    # the panel is polled again.
    (directory / "incomplete.setup").unlink()
    (directory / "home").write_text(f"{PACKAGE}/.DashboardActivity\n")
    state.health = replace(state.health, setup_complete=True)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert (result["type"], result["reason"]) == (
        FlowResultType.ABORT,
        "reinstall_successful",
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    # The install and the setup it owes are both over, on the same entry.
    [job] = await (await async_get_install_job_manager(hass)).async_list()
    assert job.phase is InstallPhase.CONSUMED
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.unique_id == NEW_DID
    assert CONF_DEVICE_SETUP_OWED not in entry.data
    assert entry.data[CONF_DEVICE_SETUP]["did"] == NEW_DID


@pytest.mark.parametrize(
    ("choice", "installed_again", "buttons"),
    [
        ("shown", False, "allow"),
        ("hidden", True, "deny"),
        ("shown", True, "allow"),
    ],
    ids=["control-no-reinstall", "control-hidden", "shown-reinstalled"],
)
async def test_shellys_buttons_match_the_owners_choice_after_a_reinstall(
    hass: HomeAssistant,
    shelly: Any,
    hass_ws_client: WsClientFactory,
    choice: str,
    installed_again: bool,
    buttons: str,
) -> None:
    """An owner who kept Shelly's buttons still has them once setup is done."""
    entry, directory = shelly.entry, shelly.directory
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": f"{DOMAIN}/overview/command",
            "entry_id": entry.entry_id,
            "channel": "shelly_overlay",
            "value": choice,
        }
    )
    response = await client.receive_json()
    assert response["success"], response
    assert (directory / OVERLAY).read_text().strip() == buttons
    assert entry.unique_id == DID

    if installed_again:
        await _install_again(hass, shelly)
    # A Home Assistant restart sets the entry up again and polls the panel.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED

    await client.send_json_auto_id({"type": f"{DOMAIN}/overview"})
    assert (await client.receive_json())["success"]
    [card] = (await client.receive_json())["event"]["panels"]
    await client.close()
    seen = {
        "Overview says": card["shelly_overlay"],
        "Shelly's launcher may draw its buttons": (directory / OVERLAY)
        .read_text()
        .strip(),
        "Repairs": [key for key in ir.async_get(hass).issues if key[0] == DOMAIN],
    }
    await hass.config_entries.async_unload(entry.entry_id)
    assert seen == {
        "Overview says": {"preference": choice, "showing": buttons == "allow"},
        "Shelly's launcher may draw its buttons": buttons,
        "Repairs": [],
    }


@pytest.mark.parametrize(
    ("home_pending", "drop_status", "shelly_home"),
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ],
    ids=[
        "home-settled",
        "home-claimed-during-setup",
        "replacement-without-status",
        "handback-with-shown",
    ],
)
async def test_setup_pass_restores_shellys_buttons_and_records_state(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    home_pending: bool,
    drop_status: bool,
    shelly_home: bool,
) -> None:
    """Restore Shown and record what was read even when no prior state is saved."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    hass.config_entries.async_update_entry(
        entry,
        data={
            key: value
            for key, value in entry.data.items()
            if key != CONF_SHELLY_OVERLAY_STATE
        }
        | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    if home_pending or shelly_home:
        (directory / "home").write_text(f"{SHELLY_LAUNCHER}/.activities.MainActivity\n")
    if home_pending:
        state.health = replace(state.health, home_pending=True)
    if drop_status:
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_status",
            AsyncMock(side_effect=CannotConnectError),
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    record = await device_setup.async_attempt(
        hass, entry, entry.runtime_data.coordinator, refresh=True
    )
    assert record is not None
    assert (directory / OVERLAY).read_text().strip() == "allow"
    assert (directory / "shelly-record").read_text().strip() == "stargate_overlay=allow"
    if shelly_home:
        assert (
            directory / "home"
        ).read_text().strip() == f"{SHELLY_LAUNCHER}/.activities.MainActivity"
    assert entry.data.get(CONF_SHELLY_OVERLAY_STATE) == "allow"
    [card] = overview_cards(hass)
    assert card["shelly_overlay"] == {"preference": "shown", "showing": True}
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("lines", "exit_status"),
    [
        (["vendor:shelly", "not_a_mode"], 0),
        (["vendor:shelly", "stargate_overlay=allow"], 1),
    ],
    ids=["vendor-response-error", "nonzero-section-status"],
)
async def test_setup_pass_blocks_cleanly_on_unreadable_shelly_overlay_reply(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    lines: list[str],
    exit_status: int,
) -> None:
    """An unreadable Shelly overlay reply blocks the attempt instead of crashing it."""
    entry = shelly.entry
    hass.config_entries.async_update_entry(
        entry,
        data={
            key: value
            for key, value in entry.data.items()
            if key != CONF_SHELLY_OVERLAY_STATE
        }
        | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    base_device = adb_protocol.AdbDeviceAsync

    class UnreadableShellyDevice(base_device):  # type: ignore[valid-type, misc]
        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_SHELLY_OVERLAY_BEGIN:([0-9a-f]{32})", command)
            if match is not None:
                yield _single_output("SHELLY_OVERLAY", match[1], lines, exit_status)
                return
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", UnreadableShellyDevice)
    failures: list[str] = []
    record = await device_setup.async_attempt(
        hass,
        entry,
        entry.runtime_data.coordinator,
        refresh=True,
        on_failure=failures.append,
    )
    assert record is None
    assert failures == ["panel_setup_failed"]
    assert device_setup.recent_tries(entry.entry_id)[-1]["step"] == "Shelly's buttons"
    assert CONF_SHELLY_OVERLAY_STATE not in entry.data
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("refuse_admin", "vendor"),
    [(True, True), (False, False)],
    ids=["admin-failed", "vendor-disabled"],
)
async def test_setup_pass_skips_shelly_restore_when_admin_failed_or_vendor_disabled(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    refuse_admin: bool,
    vendor: bool,
) -> None:
    """Shelly restore does not run when admin failed or vendor setup is disabled."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    state.refused = refuse_admin
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    commands_seen: list[str] = []
    base_device = adb_protocol.AdbDeviceAsync

    class TrackingDevice(base_device):  # type: ignore[valid-type, misc]
        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
            if match is not None:
                commands_seen.append(match[1])
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", TrackingDevice)
    failures: list[str] = []
    record = await device_setup.async_attempt(
        hass,
        entry,
        entry.runtime_data.coordinator,
        vendor=vendor,
        refresh=True,
        on_failure=failures.append,
    )
    if refuse_admin:
        assert record is None
        assert failures == ["panel_admin_unconfirmed"]
    else:
        assert record is not None
    assert "SHELLY_OVERLAY" not in commands_seen
    assert (directory / OVERLAY).read_text().strip() == "deny"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("lines", "expected_saved"),
    [
        (
            ["vendor:shelly", "record:stargate_overlay=allow", "stargate_overlay=deny"],
            "deny",
        ),
        (["vendor:shelly", "stargate_overlay=unknown"], None),
    ],
    ids=["still-denied", "unknown-mode"],
)
async def test_setup_pass_records_non_converged_shelly_overlay_reply(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    lines: list[str],
    expected_saved: str | None,
) -> None:
    """A refused or unknown Shelly mode logs a warning and skips vendor deny."""
    entry, state = shelly.entry, shelly.state
    hass.config_entries.async_update_entry(
        entry,
        data={
            key: value
            for key, value in entry.data.items()
            if key != CONF_SHELLY_OVERLAY_STATE
        }
        | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    base_device = adb_protocol.AdbDeviceAsync

    class RefusingShellyDevice(base_device):  # type: ignore[valid-type, misc]
        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
            if match is not None and match[1] == "SHELLY_OVERLAY":
                yield _single_output("SHELLY_OVERLAY", match[2], lines, 0)
                return
            if match is not None and match[1] == "VENDOR":
                state.vendor_passes += 1
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", RefusingShellyDevice)
    with caplog.at_level(logging.WARNING):
        record = await device_setup.async_attempt(
            hass, entry, entry.runtime_data.coordinator, refresh=True
        )
    assert record is not None
    assert entry.data.get(CONF_SHELLY_OVERLAY_STATE) == expected_saved
    assert state.vendor_passes == 0
    assert any("could not restore Shelly's buttons" in m for m in caplog.messages)
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("is_shelly", "expected_verbs"),
    [
        (True, ["PA_IDENTITY", "PA_ADMIN"]),
        (False, ["PA_IDENTITY", "PA_ADMIN", "PA_VENDOR"]),
    ],
    ids=["shelly-skips-shell-and-vendor", "non-shelly-runs-typed-vendor"],
)
async def test_setup_pass_typed_route_with_shown(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    is_shelly: bool,
    expected_verbs: list[str],
) -> None:
    """Typed routes never send shell text and skip PA_VENDOR only for Shelly."""
    entry = shelly.entry
    data = {
        key: value
        for key, value in entry.data.items()
        if key != CONF_SHELLY_OVERLAY_STATE
    } | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    if is_shelly:
        data[CONF_SHELLY_OVERLAY_STATE] = "allow"
    else:
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_status",
            AsyncMock(
                return_value=PanelStatus(
                    0,
                    0,
                    panel_assistant_device=PanelDevice(
                        manufacturer="SONOFF", model="NSPanel Pro"
                    ),
                )
            ),
        )
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    commands = FakeCommands(
        {
            "PA_IDENTITY": {"uid": "2000", "su": "absent"},
            "PA_ADMIN": {"admin": "active", "home": f"{PACKAGE}/.DashboardActivity"},
            "PA_VENDOR": {"device": "other", "converged": "1"},
        }
    )
    typed_target = _target(commands)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=typed_target))

    record = await device_setup.async_attempt(
        hass, entry, entry.runtime_data.coordinator, refresh=True
    )
    assert record is not None
    assert [verb for verb, _args in commands.calls] == expected_verbs
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("already_absent", "expect_shelly_probe"),
    [(False, True), (True, False)],
    ids=["first-pass-records-absent-and-falls-through", "already-absent-skips-probe"],
)
async def test_setup_pass_non_shelly_panel_with_inherited_shown_runs_vendor_setup(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    already_absent: bool,
    expect_shelly_probe: bool,
) -> None:
    """A non-Shelly with inherited Shown records absent and runs vendor setup."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    (directory / f"package.{SHELLY_LAUNCHER}").unlink()
    (directory / "prop.ro.product.device").write_text("omni\n")
    data = {
        key: value
        for key, value in entry.data.items()
        if key != CONF_SHELLY_OVERLAY_STATE
    } | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    if already_absent:
        data[CONF_SHELLY_OVERLAY_STATE] = "absent"
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(side_effect=CannotConnectError),
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    commands_seen: list[str] = []
    base_device = adb_protocol.AdbDeviceAsync

    class TrackingDevice(base_device):  # type: ignore[valid-type, misc]
        async def streaming_shell(self, command: str, **kwargs: Any) -> Any:
            match = re.search(r"HAPANELD_([A-Z_]+?)_BEGIN:([0-9a-f]{32})", command)
            if match is not None:
                commands_seen.append(match[1])
                if match[1] == "VENDOR":
                    state.vendor_passes += 1
                    yield _single_output("VENDOR", match[2], ["device:other"], 0)
                    return
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk

    monkeypatch.setattr(adb_protocol, "AdbDeviceAsync", TrackingDevice)
    with caplog.at_level(logging.WARNING):
        record = await device_setup.async_attempt(
            hass, entry, entry.runtime_data.coordinator, refresh=True
        )
    assert record is not None
    assert ("SHELLY_OVERLAY" in commands_seen) is expect_shelly_probe
    assert entry.data.get(CONF_SHELLY_OVERLAY_STATE) == "absent"
    assert state.vendor_passes == 1
    assert not any("could not restore Shelly's buttons" in m for m in caplog.messages)
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("home_pending", [False, True], ids=["settled", "home-pending"])
async def test_setup_pass_hides_shelly_buttons_on_locked_firmware_when_hidden(
    hass: HomeAssistant,
    shelly: Any,
    home_pending: bool,
) -> None:
    """Locked 2.8.6+ firmware with Shelly HOME hides buttons under default Hidden."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    (directory / "prop.ro.product.device").write_text("Jenna\n")
    (directory / f"version.{SHELLY_LAUNCHER}").write_text("2.8.7-ae4f77ca9\n")
    (directory / "home").write_text(f"{SHELLY_LAUNCHER}/.activities.SplashActivity\n")
    (directory / OVERLAY).write_text("allow\n")
    (directory / "shelly-record").unlink()
    if home_pending:
        (directory / "refuse.home").touch()
        state.health = replace(state.health, home_pending=True)
    hass.config_entries.async_update_entry(
        entry,
        data={
            key: value
            for key, value in entry.data.items()
            if key != CONF_SHELLY_OVERLAY_STATE
        }
        | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    record = await device_setup.async_attempt(
        hass, entry, entry.runtime_data.coordinator, refresh=True
    )

    assert record is not None
    assert (directory / OVERLAY).read_text().strip() == "deny"
    assert (directory / "shelly-record").read_text().strip() == "stargate_overlay=allow"
    assert entry.data.get(CONF_SHELLY_OVERLAY_STATE) == "deny"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("home_pending", "observed_state"),
    [
        (False, None),
        (True, None),
        (False, "absent"),
    ],
    ids=["settled-shown", "home-pending-shown", "absent-record-still-never-hides"],
)
async def test_setup_pass_never_hides_shelly_buttons_on_locked_firmware_when_shown(
    hass: HomeAssistant,
    shelly: Any,
    home_pending: bool,
    observed_state: str | None,
) -> None:
    """Owner's Shown choice is never overwritten on locked 2.8.6+ firmware."""
    entry, state, directory = shelly.entry, shelly.state, shelly.directory
    (directory / "prop.ro.product.device").write_text("Jenna\n")
    (directory / f"version.{SHELLY_LAUNCHER}").write_text(
        "20261208-133308/2.8.6-a461cb29b\n"
    )
    (directory / "home").write_text(f"{SHELLY_LAUNCHER}/.activities.SplashActivity\n")
    if observed_state == "absent":
        (directory / OVERLAY).write_text("allow\n")
    if home_pending:
        (directory / "refuse.home").touch()
        state.health = replace(state.health, home_pending=True)
    data = {
        key: value
        for key, value in entry.data.items()
        if key != CONF_SHELLY_OVERLAY_STATE
    } | {CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL}
    if observed_state is not None:
        data[CONF_SHELLY_OVERLAY_STATE] = observed_state
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        options={**entry.options, CONF_SHELLY_OVERLAY: SHELLY_OVERLAY_SHOWN},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    record = await device_setup.async_attempt(
        hass, entry, entry.runtime_data.coordinator, refresh=True
    )

    assert record is not None
    assert (directory / OVERLAY).read_text().strip() == "allow"
    if observed_state != "absent":
        assert entry.data.get(CONF_SHELLY_OVERLAY_STATE) == "allow"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_pass_typed_route_on_locked_shelly_home_stays_off_shell(
    hass: HomeAssistant,
    shelly: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Typed routes stay off shell and skip PA_VENDOR when Shelly is HOME."""
    entry = shelly.entry
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    commands = FakeCommands(
        {
            "PA_IDENTITY": {"uid": "2000", "su": "absent"},
            "PA_ADMIN": {
                "admin": "active",
                "home": f"{SHELLY_LAUNCHER}/.activities.SplashActivity",
            },
        }
    )
    typed_target = _target(commands)
    monkeypatch.setattr(local_adb, "async_target", AsyncMock(return_value=typed_target))

    record = await device_setup.async_attempt(
        hass, entry, entry.runtime_data.coordinator, refresh=True
    )

    assert record is not None
    assert [verb for verb, _args in commands.calls] == ["PA_IDENTITY", "PA_ADMIN"]
    await hass.config_entries.async_unload(entry.entry_id)
