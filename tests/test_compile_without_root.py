"""Behavior tests for compiling the app over ADB on panels without root."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    install_adb,
    local_adb,
    update_panel_install,
    update_route,
)
from custom_components.panel_assistant import (
    update as panel_update,
)
from custom_components.panel_assistant.adb_credentials import (
    AdbCredential,
    AdbCredentialMissingError,
)
from custom_components.panel_assistant.adb_protocol import (
    AdbInstallTarget,
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.local_adb import RecoveryState
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
    release_panel_operation,
)
from custom_components.panel_assistant.panel_storage import StorageUsage
from custom_components.panel_assistant.release import InstallDescriptor, ReleaseArtifact

from . import test_feed_update as feed
from .install_adb_fakes import (
    FakeDevice,
    _identity_root_output,
    _install_fakes,
    _single_output,
)
from .test_feed_update import delivery  # noqa: F401
from .test_install_adb import descriptor, signer, target  # noqa: F401
from .test_update_fallback_permission_repair import _loaded_panel


def _compile_commands(devices: list[Any]) -> list[str]:
    return [
        command
        for device in devices
        for command in device.commands
        if "cmd package compile -m speed-profile " in command
    ]


async def _updated_panel(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    adb_signer: PythonRSASigner,
    tmp_path: Path,
    *,
    mode: str = "adb-direct",
) -> tuple[SimpleNamespace, ReleaseArtifact]:
    """Build a loaded panel already refreshed onto the newly updated build 772."""
    panel = _loaded_panel(hass, monkeypatch, adb_signer, tmp_path, mode=mode)
    artifact = feed.feed_release_artifact(feed._build(772))
    feed._restart_into(panel.entity, panel.client, 772)
    await panel.entity.coordinator.async_request_refresh()
    assert panel.entity.coordinator.data.health.version_code == 772
    return panel, artifact


@pytest.mark.parametrize("mode", ["adb-direct", "staged-ordinary", "session-ordinary"])
async def test_rootless_update_compiles_once_after_update_and_setup_finish(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
) -> None:
    """Rootless panels compile once over existing ADB after the update finishes."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode=mode)
    observed_active_during_compile: list[bool] = []
    real_compile = update_panel_install.async_compile_installed_app

    async def tracked_compile(*args: Any, **kwargs: Any) -> bool:
        observed_active_during_compile.append(
            panel_operation_active(hass, panel.entry.entry_id)
        )
        panel.events.append("compile")
        return await real_compile(*args, **kwargs)

    monkeypatch.setattr(
        update_panel_install, "async_compile_installed_app", tracked_compile
    )

    await panel.entity.async_install(None, False)
    assert not observed_active_during_compile
    await hass.async_block_till_done(wait_background_tasks=True)

    commands = _compile_commands(panel.devices)
    assert len(commands) == 1
    assert f"cmd package compile -m speed-profile {PACKAGE_ID}" in commands[0]
    assert observed_active_during_compile == [False]
    assert panel.events.index("device_setup") < panel.events.index("compile")


async def test_failed_or_unfinished_update_does_not_compile(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An update whose WebView step did not finish never kicks off a compile."""
    panel = _loaded_panel(
        hass, monkeypatch, signer, tmp_path, mode="staged-webview-unfinished"
    )
    monkeypatch.setattr(
        panel_update,
        "async_update_webview",
        AsyncMock(return_value="webview_deferred"),
    )

    with pytest.raises(Exception, match="WebView update is unfinished"):
        await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _compile_commands(panel.devices) == []


async def test_panel_with_held_adb_lease_skips_adb_compile(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A panel whose helper holds an ADB lease skips ADB compile without opening ADB."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    monkeypatch.setattr(local_adb, "async_held_lease", AsyncMock(return_value=True))
    admit = AsyncMock(return_value=None)

    result = await update_panel_install.async_compile_updated_app(
        hass,
        panel.entity.coordinator,
        artifact,
        admit_adb_target=admit,
        panel_name=lambda: "Leased Panel",
    )

    assert result is False
    admit.assert_not_awaited()


async def test_compile_skips_when_panel_unhealthy_or_wrong_build(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Unhealthy panels or panels not yet on the updated build are never compiled."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode="adb-direct")
    artifact = feed.feed_release_artifact(feed._build(772))
    admit = AsyncMock(return_value=None)

    # Still on old build 771 (not yet on 772).
    assert (
        await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Old Build Panel",
        )
        is False
    )

    # On 772, but unavailable / unhealthy.
    feed._restart_into(panel.entity, panel.client, 772)
    await panel.entity.coordinator.async_request_refresh()
    panel.entity.coordinator.reachable = False
    assert not panel.entity.coordinator.available
    assert (
        await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Unhealthy Panel",
        )
        is False
    )
    admit.assert_not_awaited()


async def test_panel_with_root_helper_skips_adb_compile(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """When the panel's root helper is ready, the app compiles itself."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode="staged-ordinary")
    monkeypatch.setattr(
        local_adb, "session_for", lambda _hass, _entry: SimpleNamespace(did="d" * 64)
    )
    monkeypatch.setattr(
        local_adb,
        "async_recovery_state",
        AsyncMock(
            return_value=RecoveryState(
                ready=True, legacy=False, managed=False, helper_needs_upgrade=False
            )
        ),
    )
    compile_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(
        update_panel_install, "async_compile_installed_app", compile_spy
    )

    await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    compile_spy.assert_not_awaited()
    assert _compile_commands(panel.devices) == []


@pytest.mark.parametrize("root_mode", [AdbRootMode.ROOT_ADBD, AdbRootMode.ROOT_SU])
async def test_panel_with_root_adb_skips_adb_compile(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    root_mode: AdbRootMode,
) -> None:
    """When ADB reports root or su, the app compiles itself so PA skips compile."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    credential = AdbCredential(signer, "held-key")
    admit = AsyncMock(
        return_value=(
            AdbInstallTarget(
                address=panel.client.address,
                serial="SERIAL-1",
                model="Test Panel",
                primary_abi="arm64-v8a",
                android_sdk=34,
            ),
            credential,
            root_mode,
        )
    )
    compile_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(
        update_panel_install, "async_compile_installed_app", compile_spy
    )

    result = await update_panel_install.async_compile_updated_app(
        hass,
        panel.entity.coordinator,
        artifact,
        admit_adb_target=admit,
        panel_name=lambda: "Rooted Panel",
    )

    assert result is False
    admit.assert_awaited_once()
    compile_spy.assert_not_awaited()


async def test_compile_skips_when_another_operation_is_active(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A panel busy with an update or operation is never compiled during it."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    admit = AsyncMock(return_value=None)
    assert claim_panel_operation(hass, panel.entry.entry_id)
    try:
        result = await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Busy Panel",
        )
    finally:
        release_panel_operation(hass, panel.entry.entry_id)

    assert result is False
    admit.assert_not_awaited()


async def test_compile_skips_without_requesting_new_adb_trust(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Missing ADB credentials skip quietly without asking for new trust."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    admit = AsyncMock(return_value=None)
    monkeypatch.setattr(
        update_panel_install,
        "async_get_durable_adb_credential",
        AsyncMock(side_effect=AdbCredentialMissingError("none")),
    )

    assert (
        await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "No Key Panel",
        )
        is False
    )
    admit.assert_not_awaited()


async def test_compile_skips_when_storage_is_short(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Short /data storage skips compilation before touching ADB."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    admit = AsyncMock(return_value=None)
    panel.entity.coordinator.data = replace(
        panel.entity.coordinator.data,
        status=replace(
            panel.entity.coordinator.data.status,
            storage_usage=StorageUsage(
                measured_at_ms=1,
                available_bytes=80 * 1024 * 1024,
                total_bytes=2 * 1024 * 1024 * 1024,
                categories={},
            ),
        ),
    )

    assert (
        await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Low Space Panel",
        )
        is False
    )
    admit.assert_not_awaited()


async def test_install_adb_compile_verifies_rootless_posture_and_parses_result(
    monkeypatch: pytest.MonkeyPatch,
    signer: PythonRSASigner,  # noqa: F811
    target: AdbInstallTarget,  # noqa: F811
    descriptor: InstallDescriptor,  # noqa: F811
) -> None:
    """async_compile_installed_app sends the exact framed command and closes on exit."""
    ok_device = FakeDevice(
        [
            _identity_root_output("00000000000000000000000000000001"),
            _single_output(
                "COMPILE", "00000000000000000000000000000002", ["Success"], 0
            ),
        ]
    )
    _install_fakes(monkeypatch, [ok_device])

    assert (
        await install_adb.async_compile_installed_app(
            target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
        )
        is True
    )
    assert ok_device.closed is True
    assert len(ok_device.commands) == 2
    assert (
        f"cmd package compile -m speed-profile {descriptor.package_id}"
        in ok_device.commands[1]
    )

    fail_device = FakeDevice(
        [
            _identity_root_output("00000000000000000000000000000001"),
            _single_output(
                "COMPILE", "00000000000000000000000000000002", ["Failure"], 1
            ),
        ]
    )
    _install_fakes(monkeypatch, [fail_device])
    assert (
        await install_adb.async_compile_installed_app(
            target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
        )
        is False
    )
    assert fail_device.closed is True

    bad_device = FakeDevice(
        [
            _identity_root_output("00000000000000000000000000000001"),
            b"truncated output without end marker\n",
        ]
    )
    _install_fakes(monkeypatch, [bad_device])
    with pytest.raises(InstallAdbError) as exc_info:
        await install_adb.async_compile_installed_app(
            target, signer, descriptor, expected_root_mode=AdbRootMode.ROOTLESS
        )
    assert exc_info.value.code is InstallAdbErrorCode.TARGET_UNREACHABLE
    assert bad_device.closed is True

    # Non-rootless posture is refused without opening ADB.
    assert (
        await install_adb.async_compile_installed_app(
            target, signer, descriptor, expected_root_mode=AdbRootMode.ROOT_SU
        )
        is False
    )


async def test_cancelling_compile_does_not_cancel_awaited_setup_task(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cancelling compile isolates cancellation from awaited setup/repair tasks."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    admit = AsyncMock(return_value=None)
    release_setup = asyncio.Event()
    setup_started = asyncio.Event()

    async def running_setup() -> str:
        setup_started.set()
        await release_setup.wait()
        return "setup-finished"

    setup_task = asyncio.create_task(running_setup())
    await setup_started.wait()
    compile_task = asyncio.create_task(
        update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Waiting Panel",
            after=(setup_task,),
        )
    )
    loop = asyncio.get_running_loop()
    turn = loop.create_future()
    loop.call_soon(turn.set_result, None)
    await turn
    assert any(
        frame.f_code.co_name == "async_compile_updated_app"
        for frame in compile_task.get_stack()
    )
    compile_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await compile_task

    assert not setup_task.cancelled()
    assert not setup_task.done()
    release_setup.set()
    assert await setup_task == "setup-finished"
    admit.assert_not_awaited()


async def test_compile_rechecks_panel_operation_after_connect_and_identity_before_send(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An operation claimed during connect/identity aborts compile before send."""
    panel, artifact = await _updated_panel(hass, monkeypatch, signer, tmp_path)
    credential = AdbCredential(signer, "held-key")
    adb_target = AdbInstallTarget(
        address=panel.client.address,
        serial="SERIAL-1",
        model="Test Panel",
        primary_abi="arm64-v8a",
        android_sdk=34,
    )
    admit = AsyncMock(return_value=(adb_target, credential, AdbRootMode.ROOTLESS))

    class ClaimDuringIdentityDevice(FakeDevice):
        async def streaming_shell(
            self, command: str, **kwargs: Any
        ) -> AsyncIterator[bytes]:
            async for chunk in super().streaming_shell(command, **kwargs):
                yield chunk
            if len(self.commands) == 1:
                assert claim_panel_operation(hass, panel.entry.entry_id)

    device = ClaimDuringIdentityDevice(
        [
            _identity_root_output("00000000000000000000000000000001"),
            _single_output(
                "COMPILE", "00000000000000000000000000000002", ["Success"], 0
            ),
        ]
    )
    _install_fakes(monkeypatch, [device])

    try:
        result = await update_panel_install.async_compile_updated_app(
            hass,
            panel.entity.coordinator,
            artifact,
            admit_adb_target=admit,
            panel_name=lambda: "Removing Panel",
        )
    finally:
        release_panel_operation(hass, panel.entry.entry_id)

    assert result is False
    assert device.closed is True
    assert len(device.commands) == 1
    assert _compile_commands([device]) == []


async def test_compile_admission_uses_passive_preflight_authorize_false(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Post-update compile admission passes authorize=False through preflight."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode="adb-direct")
    preflight_authorize: list[bool] = []
    real_preflight = update_route.async_preflight_install

    async def spy_preflight(*args: Any, **kwargs: Any) -> Any:
        preflight_authorize.append(kwargs.get("authorize", True))
        return await real_preflight(*args, **kwargs)

    monkeypatch.setattr(update_route, "async_preflight_install", spy_preflight)

    await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    # First preflight is for the ADB install admission (authorize=True default);
    # the post-update compile admission must pass authorize=False.
    assert preflight_authorize
    assert preflight_authorize[-1] is False
    assert len(_compile_commands(panel.devices)) == 1
