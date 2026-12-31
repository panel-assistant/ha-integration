"""Post-update permission repair follows the route that actually delivered the build."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from adb_shell.auth.sign_pythonrsa import PythonRSASigner
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
)

from custom_components.panel_assistant import (
    device_setup,
    install_adb,
    install_network,
    update_panel_install,
    update_route,
    update_staging,
)
from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant.adb_credentials import AdbCredential
from custom_components.panel_assistant.adb_protocol import (
    InstallOutcome,
    LaunchOutcome,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.client import (
    PanelInstallStatus,
    normalize_address,
    parse_panel_install_status,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_OWED,
    CONF_SESSION_WRITES,
    DOMAIN,
)
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update_route import (
    ROUTE_ADB,
    ROUTE_ATTRIBUTE,
    ROUTE_SESSION,
    ROUTE_STAGED,
)

from . import test_feed_update as feed
from .install_adb_fakes import _install_fakes
from .patch_bindings import set_everywhere
from .test_feed_update import delivery  # noqa: F401
from .test_install_adb import signer  # noqa: F401
from .test_lan_staged_update import _InstalledPanel

LEGACY = "install failed: daemon install failed"
VERIFIER = "install failed: the root helper could not run APK verification"
DOWNGRADE = "panel-app downgrades are not permitted"
SETUP_RECORD = {
    "did": "d" * 64,
    "package": PACKAGE_ID,
    "version_code": 772,
    "root": False,
}


def _loaded_panel(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    adb_signer: PythonRSASigner,
    tmp_path: Path,
    *,
    mode: str,
    sdk: int = 34,
) -> SimpleNamespace:
    """Build a loaded panel entry wired to real ADB launch and grant repair seams."""
    hass.config.config_dir = str(tmp_path)
    paired = mode in ("paired-session-ordinary", "paired-session-helper-fallback")
    use_feed = mode in (
        "version-order-fallback",
        "staged-ordinary",
        "adb-direct",
        "paired-session-ordinary",
        "paired-session-helper-fallback",
    )
    if mode == "helper-legacy-fallback":
        start_version = "1.0.11"
        monkeypatch.setattr(feed, "NAME", "1.1.0")
    elif mode in (
        "helper-verifier-fallback",
        "paired-session-helper-fallback",
        "paired-session-ordinary",
        "adb-fallback-webview-unfinished",
        "failed-fallback",
    ):
        start_version = "1.1.0-rc1"
        monkeypatch.setattr(feed, "NAME", "1.1.0")
    elif mode in ("session-ordinary", "staged-webview-unfinished"):
        start_version = "1.0.11"
        monkeypatch.setattr(feed, "NAME", "1.1.0")
    else:
        start_version = feed.NAME

    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test Panel",
        data={CONF_ADDRESS: "192.168.1.10", CONF_SESSION_WRITES: paired},
    )
    entry.add_to_hass(hass)

    entity, client = feed._entity(
        hass,
        version=start_version,
        with_feed=use_feed,
        installed_code=771,
        package=PACKAGE_ID,
    )
    if not use_feed:
        candidate = replace(feed_release_artifact(feed._build(772)), tag="v1.1.0")
        entity._offer.release = StableReleaseCoordinator(hass)
        entity._offer.release._candidates[candidate.tag, PACKAGE_ID] = candidate

    mock_integration(
        hass,
        MockModule(
            DOMAIN,
            async_setup_entry=AsyncMock(return_value=True),
            async_unload_entry=AsyncMock(return_value=True),
        ),
        built_in=False,
    )
    entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    entity.coordinator._entry_id = entry.entry_id

    if paired:
        attempt = feed._STAGED_ATTEMPT_ID
        session = SimpleNamespace(
            token="session",
            capabilities=frozenset({"management"}),
            did=entry.unique_id,
            user_id="owner",
            local_adb_identity=None,
            app_version=start_version,
            app_version_code=771,
        )
        monkeypatch.setattr(async_get_sessions(hass), "get", lambda _id: session)
        entity.coordinator.async_verify_address = AsyncMock(return_value=True)
        if mode == "paired-session-ordinary":

            async def paired_commit(*_args: Any, **_kwargs: Any) -> str:
                feed._restart_into(entity, client, 772)
                return attempt

            client.async_commit_apk = AsyncMock(side_effect=paired_commit)
        else:
            client.async_commit_apk = AsyncMock(return_value=attempt)
            result = {
                "running": False,
                "component": "APK",
                "attempt_id": attempt,
                "message": VERIFIER,
                "presentation": {
                    "code": "install-retryable-failure",
                    "params": {"install_reason": "staging_failed"},
                },
            }
            client.async_get_panel_install_status.return_value = (
                parse_panel_install_status(json.dumps(result).encode())
            )
        for method in (
            "async_backup_panel",
            "async_stage_apk",
            "async_commit_apk",
            "async_discard_apk",
            "async_get_panel_install_status",
            "async_get_status",
        ):
            mock = getattr(client, method)
            monkeypatch.setattr(
                SessionCarrier,
                method,
                lambda _self, *args, _m=mock, **kwargs: _m(*args, **kwargs),
            )
    elif mode == "adb-direct":
        entity.coordinator.data = replace(
            entity.coordinator.data,
            status=replace(entity.coordinator.data.status, install_capability="none"),
        )
        client.async_get_panel_install_status.return_value = PanelInstallStatus(
            running=False, component=""
        )
    elif mode in ("staged-ordinary", "staged-webview-unfinished"):

        async def staged_commit(*_args: Any, **_kwargs: Any) -> None:
            feed._restart_into(entity, client, 772)

        client.async_commit_apk = AsyncMock(side_effect=staged_commit)
    elif mode == "session-ordinary":
        entity.coordinator.reachable = False
        session = SimpleNamespace(
            token="session",
            capabilities=frozenset({"management"}),
            did=entry.unique_id,
            user_id="owner",
            local_adb_identity=None,
            app_version=start_version,
            app_version_code=771,
        )
        monkeypatch.setattr(async_get_sessions(hass), "get", lambda _id: session)

        async def session_commit(*_args: Any, **_kwargs: Any) -> None:
            feed._restart_into(entity, client, 772)
            orig_refresh = entity.coordinator.async_request_refresh

            async def session_refresh() -> None:
                await orig_refresh()
                entity.coordinator.reachable = True

            entity.coordinator.async_request_refresh = AsyncMock(
                side_effect=session_refresh
            )

        client.async_commit_apk = AsyncMock(side_effect=session_commit)
        for method in (
            "async_backup_panel",
            "async_stage_apk",
            "async_commit_apk",
            "async_discard_apk",
            "async_get_panel_install_status",
            "async_get_status",
        ):
            mock = getattr(client, method)
            monkeypatch.setattr(
                SessionCarrier,
                method,
                lambda _self, *args, _m=mock, **kwargs: _m(*args, **kwargs),
            )
    elif mode in (
        "helper-verifier-fallback",
        "adb-fallback-webview-unfinished",
        "failed-fallback",
    ):
        result = {
            "running": False,
            "component": "APK",
            "message": VERIFIER,
            "presentation": {
                "code": "install-retryable-failure",
                "params": {"install_reason": "staging_failed"},
            },
        }
        client.async_get_panel_install_status.return_value = parse_panel_install_status(
            json.dumps(result).encode()
        )
    elif mode == "helper-legacy-fallback":
        client.async_get_panel_install_status.return_value = parse_panel_install_status(
            json.dumps(
                {"running": False, "component": "APK", "message": LEGACY}
            ).encode()
        )
    elif mode == "version-order-fallback":
        feed._refuse_committed_install(client, DOWNGRADE)

    client.address = normalize_address("192.168.1.10")
    pinned = PinnedPanelTarget(client.address, client.address)
    credential = AdbCredential(adb_signer, "held-key")
    for feature in ("camera.any", "microphone"):
        (tmp_path / f"feature.android.hardware.{feature}").write_text("true\n")
    devices = [_InstalledPanel(tmp_path) for _ in range(10)]
    for device in devices:
        device.package_id = PACKAGE_ID
    _install_fakes(monkeypatch, devices)

    probe = AsyncMock(
        return_value=InstallTargetProbe(
            state=InstallTargetState.INSTALLED,
            serial="SERIAL-1",
            model="Test Panel",
            primary_abi="arm64-v8a",
            android_sdk=sdk,
        )
    )
    monkeypatch.setattr(
        update_route,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=credential),
    )
    monkeypatch.setattr(
        update_panel_install,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=credential),
    )
    monkeypatch.setattr(
        update_staging,
        "async_get_durable_adb_credential",
        AsyncMock(return_value=credential),
    )
    set_everywhere(
        monkeypatch,
        install_network,
        "async_pin_install_target",
        AsyncMock(return_value=pinned),
    )
    monkeypatch.setattr(
        update_route, "async_revalidate_install_target", AsyncMock(return_value=pinned)
    )
    monkeypatch.setattr(update_route, "async_probe_install_target", probe)
    pinned_client = SimpleNamespace(
        async_get_health=AsyncMock(side_effect=lambda: entity.coordinator.data.health)
    )
    monkeypatch.setattr(install_network, "HaPaneldClient", lambda *_args: pinned_client)

    async def adb_replace(
        _target: Any,
        _signer: Any,
        _descriptor: Any,
        path: Path,
        *,
        before_install,
        before_stage=None,
    ) -> InstallOutcome:
        if before_stage is not None:
            before_stage()
        await before_install()
        assert await hass.async_add_executor_job(path.read_bytes) == feed.APK
        feed._restart_into(entity, client, 772)
        return InstallOutcome.INSTALLED

    adb_install = AsyncMock(side_effect=adb_replace)
    monkeypatch.setattr(update_staging, "async_update_installed_apk", adb_install)

    # Instrument the real seams without bypassing their production code.
    events: list[str] = []
    grants_passes: list[str] = []
    setup_after: list[asyncio.Task[Any] | None] = []
    repair_calls = 0
    launch_calls = 0

    real_repair_perms = install_adb._async_repair_app_permissions

    async def tracked_repair_perms(*args: Any, **kwargs: Any) -> str | None:
        grants_passes.append("grants")
        events.append("grants")
        return await real_repair_perms(*args, **kwargs)

    set_everywhere(
        monkeypatch, install_adb, "_async_repair_app_permissions", tracked_repair_perms
    )

    real_launch = update_staging.async_launch_installed_app

    async def tracked_launch(*args: Any, **kwargs: Any) -> LaunchOutcome:
        nonlocal launch_calls
        launch_calls += 1
        events.append("adb_launch")
        return await real_launch(*args, **kwargs)

    monkeypatch.setattr(update_staging, "async_launch_installed_app", tracked_launch)

    real_post_repair = panel_update.async_repair_update_permissions

    async def tracked_post_repair(*args: Any, **kwargs: Any) -> None:
        nonlocal repair_calls
        repair_calls += 1
        events.append("post_update_repair_start")
        await real_post_repair(*args, **kwargs)
        events.append("post_update_repair_end")

    monkeypatch.setattr(
        panel_update, "async_repair_update_permissions", tracked_post_repair
    )

    real_setup_start = device_setup.async_start

    def tracked_setup_start(
        h: HomeAssistant,
        owner: Any,
        *,
        after: asyncio.Task[Any] | None = None,
        retry: bool = False,
    ) -> None:
        setup_after.append(after)
        real_setup_start(h, owner, after=after, retry=retry)

    set_everywhere(monkeypatch, device_setup, "async_start", tracked_setup_start)

    async def fake_setup_attempt(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        events.append("device_setup")
        return SETUP_RECORD

    setup_attempt = AsyncMock(side_effect=fake_setup_attempt)
    monkeypatch.setattr(device_setup, "async_attempt", setup_attempt)

    return SimpleNamespace(
        entity=entity,
        client=client,
        entry=entry,
        probe=probe,
        adb_install=adb_install,
        devices=devices,
        events=events,
        grants_passes=grants_passes,
        setup_after=setup_after,
        setup_attempt=setup_attempt,
        counts=lambda: SimpleNamespace(
            launch=launch_calls, repair=repair_calls, grants=len(grants_passes)
        ),
    )


@pytest.mark.parametrize(
    ("mode", "expected_route", "expect_launch", "expect_repair"),
    [
        pytest.param("staged-ordinary", ROUTE_STAGED, 0, 1, id="staged-ordinary"),
        pytest.param("session-ordinary", ROUTE_SESSION, 0, 1, id="session-ordinary"),
        pytest.param(
            "paired-session-ordinary", ROUTE_SESSION, 0, 1, id="paired-session-ordinary"
        ),
        pytest.param("adb-direct", ROUTE_ADB, 1, 0, id="adb-direct"),
        pytest.param(
            "helper-verifier-fallback", ROUTE_ADB, 1, 0, id="helper-verifier-fallback"
        ),
        pytest.param(
            "paired-session-helper-fallback",
            ROUTE_ADB,
            1,
            0,
            id="paired-session-helper-fallback",
        ),
        pytest.param(
            "helper-legacy-fallback", ROUTE_ADB, 1, 0, id="helper-legacy-fallback"
        ),
        pytest.param(
            "version-order-fallback", ROUTE_ADB, 1, 0, id="version-order-fallback"
        ),
    ],
)
async def test_delivered_install_runs_exactly_one_grants_pass_on_delivery_route(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    expected_route: str,
    expect_launch: int,
    expect_repair: int,
) -> None:
    """Every delivered route runs one grants pass on the route that delivered it."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode=mode)

    await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    counts = panel.counts()
    assert panel.entity.extra_state_attributes == {ROUTE_ATTRIBUTE: expected_route}
    assert counts.launch == expect_launch
    assert counts.repair == expect_repair
    assert counts.grants == 1
    assert len(panel.setup_after) == 1
    if expected_route == ROUTE_ADB:
        assert panel.setup_after[0] is None
    else:
        assert isinstance(panel.setup_after[0], asyncio.Task)
        assert panel.events.index("post_update_repair_end") < panel.events.index(
            "device_setup"
        )
    panel.setup_attempt.assert_awaited_once()
    assert CONF_DEVICE_SETUP_OWED not in panel.entry.data


@pytest.mark.parametrize(
    "mode",
    [
        "helper-verifier-fallback",
        "paired-session-helper-fallback",
        "helper-legacy-fallback",
        "version-order-fallback",
        "staged-ordinary",
    ],
)
async def test_adb_fallback_does_not_delay_device_setup_behind_retrying_repair(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
) -> None:
    """ADB fallback starts device setup at once; ordinary staged waits for repair."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode=mode)
    repair_entered = asyncio.Event()
    release_repair = asyncio.Event()
    wrapped_repair = panel_update.async_repair_update_permissions

    async def held_repair(*args: Any, **kwargs: Any) -> None:
        repair_entered.set()
        await release_repair.wait()
        await wrapped_repair(*args, **kwargs)

    monkeypatch.setattr(panel_update, "async_repair_update_permissions", held_repair)

    await panel.entity.async_install(None, False)
    try:
        if mode == "staged-ordinary":
            async with asyncio.timeout(5):
                await repair_entered.wait()
            for _ in range(3):
                await asyncio.sleep(0)
            panel.setup_attempt.assert_not_awaited()
            release_repair.set()
            await hass.async_block_till_done(wait_background_tasks=True)
            panel.setup_attempt.assert_awaited_once()
            assert panel.counts().grants == 1
            assert panel.counts().repair == 1
            assert panel.counts().launch == 0
        else:
            # Let scheduled tasks run while held_repair remains blocked.
            for _ in range(5):
                await asyncio.sleep(0)
            assert not repair_entered.is_set()
            assert panel.setup_after == [None]
            panel.setup_attempt.assert_awaited_once()
            assert panel.counts().grants == 1
            assert panel.counts().repair == 0
            assert panel.counts().launch == 1
    finally:
        release_repair.set()
        await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("mode", "expect_launch", "expect_repair"),
    [
        pytest.param(
            "adb-fallback-webview-unfinished",
            1,
            0,
            id="adb-fallback-webview-unfinished",
        ),
        pytest.param("staged-webview-unfinished", 0, 1, id="staged-webview-unfinished"),
    ],
)
async def test_webview_unfinished_respects_actual_delivery_route(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    expect_launch: int,
    expect_repair: int,
) -> None:
    """An unfinished WebView step still follows the actual app delivery route."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode=mode)
    monkeypatch.setattr(
        panel_update, "async_update_webview", AsyncMock(return_value="rejected")
    )

    with pytest.raises(HomeAssistantError) as caught:
        await panel.entity.async_install(None, False)
    assert caught.value.translation_key == "update_webview_unfinished"
    await hass.async_block_till_done(wait_background_tasks=True)

    counts = panel.counts()
    assert counts.launch == expect_launch
    assert counts.repair == expect_repair
    assert counts.grants == 1
    assert len(panel.setup_after) == 1
    if expect_launch:
        assert panel.setup_after[0] is None
    else:
        assert isinstance(panel.setup_after[0], asyncio.Task)


@pytest.mark.parametrize(
    ("mode", "unload_during_webview", "expect_launch", "expect_repair"),
    [
        pytest.param(
            "staged-webview-unfinished",
            False,
            0,
            1,
            id="staged-cancelled-loaded",
        ),
        pytest.param(
            "adb-fallback-webview-unfinished",
            False,
            1,
            0,
            id="adb-fallback-cancelled-loaded",
        ),
        pytest.param(
            "staged-webview-unfinished",
            True,
            0,
            0,
            id="staged-cancelled-unloaded",
        ),
    ],
)
async def test_webview_cancellation_respects_actual_delivery_route(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    unload_during_webview: bool,
    expect_launch: int,
    expect_repair: int,
) -> None:
    """Cancelling the WebView step still repairs staged installs once while loaded."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode=mode)

    async def cancel_webview(*_args: Any, **_kwargs: Any) -> str | None:
        if unload_during_webview:
            panel.entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
        raise asyncio.CancelledError

    monkeypatch.setattr(panel_update, "async_update_webview", cancel_webview)

    with pytest.raises(asyncio.CancelledError):
        await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    counts = panel.counts()
    assert counts.launch == expect_launch
    assert counts.repair == expect_repair
    assert counts.grants == expect_launch + expect_repair
    if expect_repair:
        assert len(panel.setup_after) == 1
        assert isinstance(panel.setup_after[0], asyncio.Task)
    elif expect_launch:
        assert panel.setup_after == [None]


async def test_failed_adb_fallback_runs_zero_grants_passes_and_no_setup(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A failed ADB fallback never delivers, grants, or starts device setup."""
    panel = _loaded_panel(hass, monkeypatch, signer, tmp_path, mode="failed-fallback")
    panel.probe.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNREACHABLE
    )

    with pytest.raises(HomeAssistantError) as caught:
        await panel.entity.async_install(None, False)
    assert caught.value.translation_key == "update_failed_on_panel"
    await hass.async_block_till_done(wait_background_tasks=True)

    counts = panel.counts()
    assert counts.launch == 0
    assert counts.repair == 0
    assert counts.grants == 0
    assert panel.setup_after == []
    panel.setup_attempt.assert_not_awaited()


@pytest.mark.parametrize("second_delivery", ["real-staged", "mocked-staged"])
async def test_adb_fallback_route_never_leaks_into_next_staged_install(
    hass: HomeAssistant,
    delivery: SimpleNamespace,  # noqa: F811
    signer: PythonRSASigner,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    second_delivery: str,
) -> None:
    """After an ADB fallback, a later staged install on the same entity repairs."""
    panel = _loaded_panel(
        hass, monkeypatch, signer, tmp_path, mode="version-order-fallback"
    )

    # First install delivers build 772 via ADB fallback.
    await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert panel.counts() == SimpleNamespace(launch=1, repair=0, grants=1)
    assert panel.setup_after == [None]

    # Publish build 773 and restore normal staged install on the same entity.
    new_feed = feed._feed_data(772, 773)
    panel.entity._offer.feed.data = new_feed
    newest = new_feed.newest(PACKAGE_ID)
    assert newest is not None
    panel.entity._offer.feed._verified_apks[newest.apk_sha256] = feed.APK
    panel.client.async_get_panel_install_status.return_value = PanelInstallStatus(
        running=False, component=""
    )
    if second_delivery == "mocked-staged":

        async def mocked_deliver(*_args: Any, **_kwargs: Any) -> None:
            feed._restart_into(panel.entity, panel.client, 773)
            await panel.entity.coordinator.async_request_refresh()

        panel.entity._delivery.async_deliver_build = AsyncMock(
            side_effect=mocked_deliver
        )
    else:

        async def staged_commit_773(*_args: Any, **_kwargs: Any) -> None:
            feed._restart_into(panel.entity, panel.client, 773)
            orig_refresh = panel.entity.coordinator.async_request_refresh

            async def refresh_773() -> None:
                await orig_refresh()
                snap = panel.entity.coordinator.data
                panel.entity.coordinator.data = replace(
                    snap, health=replace(snap.health, build="3000")
                )

            panel.entity.coordinator.async_request_refresh = AsyncMock(
                side_effect=refresh_773
            )

        panel.client.async_commit_apk = AsyncMock(side_effect=staged_commit_773)

    await panel.entity.async_install(None, False)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert panel.counts() == SimpleNamespace(launch=1, repair=1, grants=2)
    assert len(panel.setup_after) == 2
    assert isinstance(panel.setup_after[1], asyncio.Task)
    assert panel.setup_attempt.await_count == 2
