"""Accepted update failures remain repairable until a verified update succeeds."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant import (
    update_policy,
    update_progress,
    update_route,
    update_staging,
)
from custom_components.panel_assistant.app_identity import (
    LAUNCH_COMPONENTS,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.build_feed import (
    BuildDownloadError,
    BuildFeed,
    FeedBuild,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import (
    PanelHealth,
    PanelInstallStatus,
    StagedApk,
    normalize_address,
    parse_panel_install_status,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    UpdateBusyError,
    UpdateRejectedError,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_OWED,
    DOMAIN,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.device_setup import OWED_UPDATE
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.feed_coordinator import (
    BuildFeedCoordinator,
    StableReleaseCoordinator,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import _RELEASE_SIGNER_CERTIFICATE_SHA256
from custom_components.panel_assistant.repairs_failure import (
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import DATA_BUILD_FEED, PanelSnapshot
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
)
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .panel_client_double import PanelClientDouble
from .test_update import _connection_refused


@pytest.fixture
def repairs(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Observe the repair API while leaving the update entity real."""
    calls = SimpleNamespace(record=AsyncMock(), clear=AsyncMock())
    monkeypatch.setattr(
        panel_update, "async_update_webview", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        panel_update, "async_record_update_failure", calls.record, raising=False
    )
    monkeypatch.setattr(
        panel_update,
        "async_clear_update_failure_if_installed",
        calls.clear,
        raising=False,
    )
    return calls


@pytest.fixture
def legacy_panel_entry(hass: HomeAssistant) -> None:
    MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    ).add_to_hass(hass)


def _entity(
    hass: HomeAssistant,
    *,
    recovered: bool = False,
    feed: bool = False,
) -> tuple[HaPaneldUpdateEntity, SimpleNamespace]:
    client = PanelClientDouble(
        async_get_panel_install_status=AsyncMock(
            return_value=PanelInstallStatus(running=True, component="APK")
        ),
        async_backup_panel=AsyncMock(return_value=b"backup"),
        async_stage_apk=AsyncMock(
            return_value=StagedApk(
                token="token-1",
                package=PACKAGE_ID,
                version="0.9.10",
                signer=_RELEASE_SIGNER_CERTIFICATE_SHA256,
            )
        ),
        async_commit_apk=AsyncMock(),
        async_discard_apk=AsyncMock(),
        async_get_status=AsyncMock(
            return_value=PanelStatus(
                warning_count=0,
                capability_count=0,
                home_ui={"state": "ready", "reason": "dashboard", "evidence": "x"},
            )
        ),
    )
    health = HaPaneldDataUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    health.data = PanelSnapshot(
        health=PanelHealth(
            version="0.9.9",
            version_code=101,
            panel_id="alpha",
            build="101",
            config_hash="abcd",
            package=PACKAGE_ID,
            protocol=(5, 5),
        ),
        status=PanelStatus(
            warning_count=0,
            capability_count=0,
            install_capability="api",
        ),
        status_error=None,
    )
    health.async_request_refresh = AsyncMock()
    updates = PanelUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    updates.data = PanelUpdateSnapshot(
        operation=(
            PanelInstallStatus(running=True, component="ha-paneld")
            if recovered
            else None
        ),
        error=None,
    )
    updates.async_request_refresh = AsyncMock()
    coordinator = None
    build = FeedBuild(
        version_code=102,
        version_name="0.9.10",
        apk_url=URL("https://feed.example/apk"),
        apk_sha256="a" * 64,
        apk_size=3,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        published="2026-09-28T00:00:00Z",
        package_id=PACKAGE_ID,
        launch_component=LAUNCH_COMPONENTS[PACKAGE_ID][0],
        protocol_min=5,
        protocol_max=5,
    )
    if feed:
        coordinator = BuildFeedCoordinator(hass, URL("https://feed.example/feed"))
        coordinator.data = BuildFeed(channel="maintainer", builds=(build,))
        coordinator.reachable = True
        coordinator._verified_apks[build.apk_sha256] = b"apk"
    host_artifact = replace(feed_release_artifact(build), tag="v0.9.10")
    host = StableReleaseCoordinator(hass)
    host._candidates[host_artifact.tag, PACKAGE_ID] = host_artifact
    entity = HaPaneldUpdateEntity(
        "entry-id",
        health,
        updates,
        coordinator,
        title="Test panel",
        release=host,
    )
    entity.hass = hass
    entity.entity_id = "update.kitchen_panel"
    entity.async_write_ha_state = MagicMock()
    if feed:
        entity._installed_code = 101
    return entity, client


async def test_recovered_terminal_without_target_is_unknown_without_requeue(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass, recovered=True)
    monkeypatch.setattr(update_progress, "_TERMINAL_STATUS_GRACE_SECONDS", 0)
    monkeypatch.setattr(panel_update.asyncio, "sleep", AsyncMock())

    statuses = iter(
        [
            PanelInstallStatus(running=True, component="ha-paneld"),
            PanelInstallStatus(running=False, component="ha-paneld"),
        ]
    )

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=next(statuses), error=None
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )

    # The recovered observer is the production entry point after entity reload.
    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None
    await observer

    repairs.record.assert_not_awaited()
    assert entity._update_coordinator.async_request_refresh.await_count == 2
    repairs.clear.assert_not_awaited()


async def test_recovered_stalled_update_creates_repair_without_requeue(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass, recovered=True)
    entity.coordinator.reachable = False
    monkeypatch.setattr(update_progress, "_UPDATE_TIMEOUT_SECONDS", 0.01)
    real_sleep = panel_update.asyncio.sleep

    async def wait_past_deadline(_seconds: float) -> None:
        await real_sleep(0.02)

    monkeypatch.setattr(panel_update.asyncio, "sleep", wait_past_deadline)
    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None

    with pytest.raises(HomeAssistantError, match="did not complete"):
        await observer

    async_get_sessions(hass).clear_restart_notice("entry-id")
    repairs.record.assert_awaited_once()
    assert repairs.record.await_args.args[3] is None
    assert isinstance(repairs.record.await_args.args[4], HomeAssistantError)
    assert repairs.record.await_args.kwargs["observed_before"] == ("0.9.9", 101)


@pytest.mark.usefixtures("legacy_panel_entry")
async def test_recovered_update_accepts_newer_health_when_offer_advanced(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass, recovered=True)
    # Home Assistant learned of a newer release while the panel was still
    # installing the one it took, so the offer no longer names that build.
    host = entity._offer.release
    assert host is not None
    taken = host._candidates["v0.9.10", PACKAGE_ID]
    host._candidates["v0.9.11", PACKAGE_ID] = replace(
        taken, version="0.9.11", tag="v0.9.11"
    )
    assert entity.latest_version == "0.9.11"
    snapshot = entity.coordinator.data
    entity.coordinator.data = PanelSnapshot(
        health=snapshot.health,
        status=PanelStatus(
            warning_count=0,
            capability_count=0,
        ),
        status_error=None,
    )
    refreshes = 0

    async def refresh_health() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes == 2:
            entity.coordinator.data = PanelSnapshot(
                health=PanelHealth(
                    version="0.9.10",
                    version_code=102,
                    panel_id="alpha",
                    build="102",
                    config_hash="abcd",
                    protocol=(5, 5),
                    package=PACKAGE_ID,
                ),
                status=PanelStatus(warning_count=0, capability_count=0),
                status_error=None,
            )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh_health)
    statuses = [
        PanelInstallStatus(running=True, component="ha-paneld"),
        PanelInstallStatus(running=False, component="ha-paneld"),
    ]

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=statuses.pop(0) if len(statuses) > 1 else statuses[0],
            error=None,
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    monkeypatch.setattr(update_progress, "_TERMINAL_STATUS_GRACE_SECONDS", 0)
    # Bound a wait for a build that never arrives, so a wrong target fails fast.
    monkeypatch.setattr(update_progress, "_UPDATE_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(panel_update.asyncio, "sleep", AsyncMock())
    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None
    await observer

    assert entity.installed_version == "0.9.10"
    repairs.record.assert_not_awaited()
    repairs.clear.assert_awaited_once_with(
        hass, "entry-id", "0.9.10", 102, verified_success=True
    )
    assert refreshes == 2


@pytest.mark.usefixtures("legacy_panel_entry")
async def test_recovered_feed_update_accepts_higher_code_with_same_name(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass, recovered=True, feed=True)
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot,
        health=replace(snapshot.health, version="0.9.10", version_code=101),
    )
    refreshes = 0

    async def refresh_health() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes == 2:
            current = entity.coordinator.data
            entity.coordinator.data = replace(
                current,
                health=replace(current.health, build="102", version_code=102),
            )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh_health)
    statuses = iter(
        [
            PanelInstallStatus(running=True, component="ha-paneld"),
            PanelInstallStatus(running=False, component="ha-paneld"),
        ]
    )

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=next(statuses), error=None
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    monkeypatch.setattr(update_progress, "_TERMINAL_STATUS_GRACE_SECONDS", 0)
    monkeypatch.setattr(panel_update.asyncio, "sleep", AsyncMock())

    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None
    await observer

    assert refreshes == 2
    repairs.record.assert_not_awaited()
    repairs.clear.assert_awaited_once_with(
        hass, "entry-id", "0.9.10", 102, verified_success=True
    )


@pytest.mark.parametrize("feed", [False, True])
async def test_recovered_update_already_advanced_is_not_reported_failed(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
    feed: bool,
) -> None:
    entity, _client = _entity(hass, recovered=True, feed=feed)
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot,
        health=replace(snapshot.health, version="0.9.10", version_code=102),
    )
    statuses = iter(
        [
            PanelInstallStatus(running=True, component="ha-paneld"),
            PanelInstallStatus(running=False, component="ha-paneld"),
        ]
    )

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=next(statuses), error=None
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    monkeypatch.setattr(update_progress, "_TERMINAL_STATUS_GRACE_SECONDS", 0)
    monkeypatch.setattr(panel_update.asyncio, "sleep", AsyncMock())

    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None
    await observer

    repairs.record.assert_not_awaited()
    repairs.clear.assert_not_awaited()


async def test_recovered_terminal_before_running_is_unknown(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass, recovered=True)
    monkeypatch.setattr(update_progress, "_TERMINAL_STATUS_GRACE_SECONDS", 0)

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=PanelInstallStatus(running=False, component="ha-paneld"),
            error=None,
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    entity._resume_running_operation()
    observer = entity._observer_task
    assert observer is not None

    await observer

    entity._update_coordinator.async_request_refresh.assert_awaited_once()
    repairs.record.assert_not_awaited()
    repairs.clear.assert_not_awaited()


@pytest.mark.usefixtures("legacy_panel_entry")
async def test_verified_panel_success_clears_previous_repair(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, repairs: SimpleNamespace
) -> None:
    entity, client = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.001)

    async def new_health() -> None:
        entity.coordinator.data = PanelSnapshot(
            health=PanelHealth(
                version="0.9.10",
                panel_id="alpha",
                build="102",
                config_hash="abcd",
                package=PACKAGE_ID,
                protocol=(5, 5),
                version_code=102,
            ),
            status=PanelStatus(warning_count=0, capability_count=0),
            status_error=None,
        )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=new_health)

    await entity.async_install(None, backup=False)

    client.async_commit_apk.assert_awaited_once_with("token-1")
    assert entity._offer.feed is not None and entity._offer.feed.data is not None
    repairs.clear.assert_awaited_once_with(
        hass,
        "entry-id",
        "0.9.10",
        102,
        verified_success=True,
        app_completed=True,
        webview_completed=True,
        installed_package=PACKAGE_ID,
        verified_successor=True,
        verified_stable_code=None,
        installed_artifact=feed_release_artifact(entity._offer.feed.data.builds[0]),
    )
    repairs.record.assert_not_awaited()


@pytest.mark.parametrize(
    ("target", "earlier", "reached", "clears", "observed_before"),
    [
        ("0.9.10", ("0.9.9", None), ("0.9.10", None), True, None),
        ("0.9.10", ("0.9.9", None), ("0.9.11", None), True, None),
        ("0.9.10", ("0.9.9", None), ("0.9.11-rc1", 103), True, None),
        pytest.param(
            "1.0.0-preview2",
            ("1.0.0-preview1", None),
            ("1.0.0-preview2", None),
            True,
            None,
            id="preview-target-equal",
        ),
        pytest.param(
            "1.0.0-rc1",
            ("1.0.0-preview1", None),
            ("1.0.0-rc1", None),
            True,
            None,
            id="rc-target-after-preview",
        ),
        pytest.param(
            "1.0.0-rc2",
            ("1.0.0-rc1", None),
            ("1.0.0-rc2", None),
            True,
            None,
            id="rc-target-equal",
        ),
        pytest.param(
            "1.0.0-preview2",
            ("1.0.0-preview1", None),
            ("1.0.0-rc1", None),
            True,
            None,
            id="preview-target-later-rc",
        ),
        pytest.param(
            "1.0.0-rc2",
            ("1.0.0-rc1", None),
            ("1.0.0", None),
            True,
            None,
            id="rc-target-later-stable",
        ),
        pytest.param(
            "1.0.0",
            ("1.0.0-rc1", None),
            ("1.0.0-rc1", None),
            False,
            None,
            id="stable-target-not-reached",
        ),
        pytest.param(
            "1.0.0-preview10",
            ("1.0.0-preview9", None),
            ("1.0.0-preview10", None),
            True,
            None,
            id="preview-target-numeric-order",
        ),
        pytest.param(
            "1.0.0-rc10",
            ("1.0.0-rc9", None),
            ("1.0.0-rc10", None),
            True,
            None,
            id="rc-target-numeric-order",
        ),
        pytest.param(
            "1.0.0-preview2",
            ("unknown", None),
            ("1.0.0-preview2-invalid!", None),
            False,
            None,
            id="unknown-installed-version-retained",
        ),
        pytest.param(
            "unknown",
            ("1.0.0-preview1", None),
            ("unknown", None),
            False,
            None,
            id="unknown-target-version-retained",
        ),
        ("0.9.7-rc4 build 102", ("0.9.7-rc4", 101), ("0.9.7-rc4", 102), True, None),
        ("0.9.7-rc4 build 102", ("0.9.7-rc4", 101), ("0.9.7-rc4", 103), True, None),
        ("0.9.7-rc4 build 102", ("0.9.7-rc4", 101), ("0.9.7-rc4", None), False, None),
        (None, ("0.9.9", None), ("0.9.11", 103), False, None),
        (None, ("0.9.7-rc4", 101), ("0.9.7-rc4", 102), True, ("0.9.7-rc4", 101)),
    ],
)
async def test_accepted_health_poll_clears_repair_when_failed_build_is_reached(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
    target: str | None,
    earlier: tuple[str, int | None],
    reached: tuple[str, int | None],
    clears: bool,
    observed_before: tuple[str, int | None] | None,
) -> None:
    freezer.move_to("2026-11-07T00:00:00+00:00")
    entry = MockConfigEntry(
        domain="panel_assistant",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        target,
        RuntimeError("interrupted rollout"),
        observed_before=observed_before,
    )
    freezer.tick(75)
    hass.data.pop("panel_assistant.failure_repair_store", None)
    client = PanelClientDouble(
        address=normalize_address("panel.local"),
        async_get_health=AsyncMock(),
        async_get_status=AsyncMock(return_value=PanelStatus(0, 0)),
    )

    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]

    client.async_get_health.return_value = PanelHealth(
        version=earlier[0],
        version_code=earlier[1],
        panel_id="alpha",
        build="earlier",
        config_hash="abcd",
        protocol=(5, 5),
    )
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is not None
    assert (await async_failure_events(hass, issue_id))[-1][
        "reason"
    ] == "interrupted rollout"

    freezer.tick(45)
    client.async_get_health.return_value = PanelHealth(
        version=reached[0],
        version_code=reached[1],
        panel_id="alpha",
        build="reached",
        config_hash="abcd",
        protocol=(5, 5),
    )
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert (
        ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is None
    ) is clears
    if clears:
        assert await async_failure_events(hass, issue_id) == []
    else:
        assert (await async_failure_events(hass, issue_id))[-1][
            "reason"
        ] == "interrupted rollout"

    # The same accepted health must not report the passive resolution twice.
    await coordinator.async_refresh()
    warnings = [
        record
        for record in caplog.records
        if record.name == "custom_components.panel_assistant.repairs_failure"
        and record.levelname == "WARNING"
    ]
    assert len(warnings) == int(clears)
    if clears:
        message = warnings[0].getMessage()
        assert "Test panel" in message
        assert str(target or "unknown") in message
        assert "120s" in message


@pytest.mark.parametrize(
    (
        "installed_code",
        "verified",
        "feed_ok",
        "package",
        "observed_before",
        "clears",
    ),
    [
        pytest.param(
            102,
            True,
            True,
            PACKAGE_ID,
            None,
            True,
            id="current",
        ),
        pytest.param(103, True, True, PACKAGE_ID, None, True, id="newer"),
        pytest.param(101, True, True, PACKAGE_ID, None, False, id="below"),
        pytest.param(
            102,
            False,
            True,
            PACKAGE_ID,
            None,
            False,
            id="unverified",
        ),
        pytest.param(
            102,
            True,
            False,
            PACKAGE_ID,
            None,
            False,
            id="stale-feed",
        ),
        pytest.param(
            102,
            True,
            True,
            LEGACY_PACKAGE_ID,
            None,
            False,
            id="other-package",
        ),
        pytest.param(None, True, True, PACKAGE_ID, None, False, id="unknown-code"),
        pytest.param(
            102,
            True,
            True,
            PACKAGE_ID,
            ("0.9.10", 102),
            False,
            id="fresh-failure-no-advance",
        ),
    ],
)
async def test_older_targetless_repair_clears_only_at_verified_current_feed_build(
    hass: HomeAssistant,
    installed_code: int | None,
    verified: bool,
    feed_ok: bool,
    package: str,
    observed_before: tuple[str, int] | None,
    clears: bool,
) -> None:
    entry = MockConfigEntry(
        domain="panel_assistant",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        None,
        RuntimeError("interrupted rollout"),
        observed_before=observed_before,
    )
    hass.data.pop("panel_assistant.failure_repair_store", None)

    build = FeedBuild(
        version_code=102,
        version_name="0.9.10",
        apk_url=URL("https://feed.example/apk"),
        apk_sha256="a" * 64,
        apk_size=3,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        published="2026-09-28T00:00:00Z",
        package_id=PACKAGE_ID,
        launch_component=LAUNCH_COMPONENTS[PACKAGE_ID][0],
        protocol_min=5,
        protocol_max=5,
    )
    feed = BuildFeedCoordinator(hass, URL("https://feed.example/feed"))
    feed.data = BuildFeed(channel="maintainer", builds=(build,))
    feed.last_update_success = feed_ok
    if verified:
        feed._verified_apks[build.apk_sha256] = b"apk"
    hass.data.setdefault("panel_assistant", {})[DATA_BUILD_FEED] = feed

    client = PanelClientDouble(
        address=normalize_address("panel.local"),
        async_get_health=AsyncMock(
            return_value=PanelHealth(
                version="0.9.10",
                version_code=installed_code,
                panel_id="alpha",
                build="installed",
                config_hash="abcd",
                package=package,
                protocol=(5, 5),
            )
        ),
        async_get_status=AsyncMock(return_value=PanelStatus(0, 0)),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]
    await coordinator.async_refresh()

    assert (
        ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is None
    ) is clears
    if clears:
        assert await async_failure_events(hass, issue_id) == []
    else:
        assert (await async_failure_events(hass, issue_id))[-1][
            "reason"
        ] == "interrupted rollout"


@pytest.mark.parametrize("pa_version,clears", [("0.9.0", False), ("0.9.0-rc1", True)])
async def test_repair_respects_loaded_build_channel_despite_legacy_entry_option(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, pa_version: str, clears: bool
) -> None:
    """Only a loaded prerelease counts the feed's newest prerelease as current."""
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", pa_version)
    entry = MockConfigEntry(
        domain="panel_assistant",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
        options={"prerelease_panel_builds": not clears},
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, None, RuntimeError("interrupted rollout")
    )
    hass.data.pop("panel_assistant.failure_repair_store", None)

    build = FeedBuild(
        version_code=102,
        version_name="0.9.11-rc1",
        apk_url=URL("https://feed.example/apk"),
        apk_sha256="a" * 64,
        apk_size=3,
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        published="2026-09-28T00:00:00Z",
        package_id=PACKAGE_ID,
        launch_component=LAUNCH_COMPONENTS[PACKAGE_ID][0],
        protocol_min=5,
        protocol_max=5,
    )
    feed = BuildFeedCoordinator(hass, URL("https://feed.example/feed"))
    feed.data = BuildFeed(channel="maintainer", builds=(build,))
    feed.last_update_success = True
    feed._verified_apks[build.apk_sha256] = b"apk"
    hass.data.setdefault("panel_assistant", {})[DATA_BUILD_FEED] = feed

    client = PanelClientDouble(
        address=normalize_address("panel.local"),
        async_get_health=AsyncMock(
            return_value=PanelHealth(
                version="0.9.11-rc1",
                version_code=102,
                panel_id="alpha",
                build="installed",
                config_hash="abcd",
                package=PACKAGE_ID,
                protocol=(5, 5),
            )
        ),
        async_get_status=AsyncMock(return_value=PanelStatus(0, 0)),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]
    await coordinator.async_refresh()

    assert (
        ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is None
    ) is clears


@pytest.mark.parametrize("reported_code", [101, 102, 103, None])
async def test_update_entity_health_reconciles_failed_build_without_diagnostics(
    hass: HomeAssistant, reported_code: int | None
) -> None:
    """Accepted health clears an equal/newer target; lower/unknown stays repairable."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test panel", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    entity, client = _entity(hass, feed=True)
    entity._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    entity.coordinator._entry_id = entry.entry_id
    client.address = normalize_address("panel.local")
    entity._offer.feed.async_refresh = AsyncMock()
    entity._offer.release.async_request_refresh = AsyncMock()
    entity._async_refresh_route = AsyncMock()
    client.async_get_health = AsyncMock(
        return_value=replace(
            entity.coordinator.data.health,
            version="0.9.10",
            version_code=reported_code,
            build="returned",
        )
    )
    # Use the coordinator refresh the entity requests in normal production.
    del entity.coordinator.async_request_refresh
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "0.9.10 build 102",
        HomeAssistantError("The panel update did not complete"),
    )
    hass.data.pop("panel_assistant.failure_repair_store", None)

    try:
        await entity.async_update()
    finally:
        await entity.coordinator.async_shutdown()

    assert (ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None) is (
        reported_code is not None and reported_code >= 102
    )
    if reported_code is not None and reported_code >= 102:
        assert await async_failure_events(hass, issue_id) == []


@pytest.mark.parametrize(
    "backup_error",
    [None, OSError("backup unavailable")],
    ids=["backup-saved", "backup-storage-failure"],
)
async def test_staged_update_finishes_on_reported_build_without_diagnostics(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    backup_error: OSError | None,
) -> None:
    """A complete signed-feed update must finish before its wait can create a Repair."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    entity, client = _entity(hass, feed=True)
    entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.001)
    store = AsyncMock(side_effect=backup_error)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", store)
    snapshot = entity.coordinator.data

    async def returned_health() -> None:
        entity.coordinator.data = replace(
            snapshot,
            health=replace(
                snapshot.health, version="0.9.10", version_code=102, build="returned"
            ),
        )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=returned_health)

    await entity.async_install(None, backup=False)

    client.async_backup_panel.assert_awaited_once()
    store.assert_awaited_once()
    notice_id = f"panel_assistant_update_backup_failed_{entry.entry_id}"
    notices = persistent_notification._async_get_or_create_notifications(hass)
    assert (notice_id in notices) is (backup_error is not None)
    if backup_error is not None:
        message = notices[notice_id]["message"]
        assert entry.title in message
        assert "fresh backup" in message and "recovery" in message
        assert "going ahead without one" in message and "Back up now" in message
        assert str(backup_error) in caplog.text
    client.async_commit_apk.assert_awaited_once_with("token-1")
    client.async_get_status.assert_any_await(home_proof=True)
    assert entity.installed_version == "0.9.10 build 102"
    assert not entity.in_progress
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert await async_failure_events(hass, issue_id) == []


async def test_verified_update_clears_orphan_repair_without_saved_report(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain="panel_assistant",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    ir.async_create_issue(
        hass,
        "panel_assistant",
        issue_id,
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="installer_failure_update",
        translation_placeholders={"panel": entry.title},
        data={"key": issue_id},
    )

    await async_clear_update_failure_if_installed(
        hass,
        entry.entry_id,
        "0.9.10",
        102,
        verified_success=True,
        webview_completed=True,
    )
    assert ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is None


async def test_installing_older_named_feed_build_keeps_newer_failure_repair(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain="panel_assistant",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "0.9.10 build 103",
        RuntimeError("newer update failed"),
    )
    entity, _client = _entity(hass, feed=True)
    entity._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=entity.coordinator)
    entity._async_install_route = AsyncMock(
        return_value=(update_route.ROUTE_STAGED, None, None)
    )
    entity._delivery.async_deliver_build = AsyncMock()

    await entity.async_install("0.9.10 build 102", backup=False)

    entity._delivery.async_deliver_build.assert_awaited_once()
    assert ir.async_get(hass).async_get_issue("panel_assistant", issue_id) is not None
    assert (await async_failure_events(hass, issue_id))[-1][
        "reason"
    ] == "newer update failed"


@pytest.mark.usefixtures("legacy_panel_entry")
async def test_invalid_request_does_not_create_repair(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, _client = _entity(hass)

    with pytest.raises(HomeAssistantError, match="unavailable"):
        await entity.async_install("0.9.11", backup=False)

    repairs.record.assert_not_awaited()
    repairs.clear.assert_not_awaited()


@pytest.mark.parametrize("failure", ["download", "stage", "verification"])
@pytest.mark.usefixtures("legacy_panel_entry")
async def test_valid_feed_update_failure_before_commit_creates_repair(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
    failure: str,
) -> None:
    entity, client = _entity(hass, feed=True)
    selected = entity._offer.feed.data.builds[0]
    if failure == "download":
        # An explicitly requested build outside the verified offer is still
        # downloaded and checked on demand, and its failure creates a repair.
        selected = replace(selected, version_code=103, apk_sha256="b" * 64)
        entity._offer.feed.data = BuildFeed(
            channel="maintainer", builds=(selected, *entity._offer.feed.data.builds)
        )
    backup = AsyncMock()
    download = AsyncMock(
        side_effect=BuildDownloadError("download unavailable")
        if failure == "download"
        else None,
        return_value=b"apk",
    )
    monkeypatch.setattr(update_staging, "async_store_panel_backup", backup)
    monkeypatch.setattr(
        update_staging, "async_get_clientsession", lambda _hass: object()
    )
    monkeypatch.setattr(update_staging, "async_download_build", download)
    if failure == "stage":

        async def refresh_feed_during_backup(*_args: object, **_kwargs: object) -> None:
            entity._offer.feed.data = BuildFeed(
                channel="maintainer",
                builds=(replace(selected, version_code=103, apk_sha256="b" * 64),),
            )

        backup.side_effect = refresh_feed_during_backup
        client.async_stage_apk.side_effect = UpdateBusyError
    elif failure == "verification":
        client.async_stage_apk.return_value = StagedApk(
            token="token-1",
            package=LEGACY_PACKAGE_ID,
            version="0.9.10",
            signer="0" * 64,
        )

    with pytest.raises(HomeAssistantError):
        await entity.async_install(
            "103" if failure == "download" else None, backup=False
        )

    backup.assert_awaited_once()
    if failure == "download":
        download.assert_awaited_once()
    else:
        download.assert_not_awaited()
    if failure in ("stage", "verification"):
        client.async_stage_apk.assert_awaited_once_with(b"apk")
    client.async_commit_apk.assert_not_awaited()
    repairs.record.assert_awaited_once()
    assert repairs.record.await_args.args[:4] == (
        hass,
        "entry-id",
        "Test panel",
        selected.label,
    )
    assert isinstance(repairs.record.await_args.args[4], HomeAssistantError)
    frozen = repairs.record.await_args.kwargs["artifact"]
    expected = asdict(feed_release_artifact(selected))
    for metadata in (
        "variants",
        "renderer_manifest",
        "renderer_signature",
        "renderer",
        "abi",
    ):
        expected.pop(metadata)
    assert frozen == expected
    assert frozen["sha256"] == selected.apk_sha256
    assert frozen["version"] == selected.version_name
    assert frozen["descriptor"]["package_id"] == selected.package_id
    repairs.clear.assert_not_awaited()


@pytest.mark.usefixtures("legacy_panel_entry")
async def test_accepted_staged_update_failure_creates_repair(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    entity, client = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(
        update_staging, "async_get_clientsession", lambda _hass: object()
    )
    monkeypatch.setattr(
        update_staging, "async_download_build", AsyncMock(return_value=b"apk")
    )
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0)

    with pytest.raises(HomeAssistantError, match="did not complete"):
        await entity.async_install(None, backup=False)

    client.async_commit_apk.assert_awaited_once_with("token-1")
    repairs.record.assert_awaited_once()
    assert repairs.record.await_args.args[:4] == (
        hass,
        "entry-id",
        "Test panel",
        "0.9.10 build 102",
    )
    assert isinstance(repairs.record.await_args.args[4], HomeAssistantError)
    repairs.clear.assert_not_awaited()


_STAGED_CANCELLED = (
    "update not installed: cancelled on the panel or refused by its package verifier"
)
_STAGED_RESULT_LOST = "install failed: the package installer stopped reporting"
_STATUS_DETAIL_FALLBACK = "see the panel for details"
_STAGED_ATTEMPT_ID = "d724ba94-07f1-4369-b519-19010b2b0f86"
_OTHER_ATTEMPT_ID = "26c64d5f-83cb-4cf1-a750-c01c0e43587d"
_MATCHED_ATTEMPT_IDS = (_STAGED_ATTEMPT_ID, _STAGED_ATTEMPT_ID)


@pytest.mark.usefixtures("legacy_panel_entry")
@pytest.mark.parametrize(
    ("message", "reason", "pending", "earlier_status", "install_reason", "attempt_ids"),
    [
        pytest.param(
            "refused (unsupported package)",
            "unsupported package",
            False,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="refused",
        ),
        pytest.param(
            f"{_STAGED_CANCELLED} (user)",
            f"{_STAGED_CANCELLED} (user)",
            False,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="cancelled",
        ),
        pytest.param(
            "refused (a different attempt failed)",
            None,
            True,
            PanelInstallStatus(True, "APK"),
            None,
            (_STAGED_ATTEMPT_ID, _OTHER_ATTEMPT_ID),
            id="attempt_mismatch",
        ),
        pytest.param(
            "refused (missing status attempt ID)",
            None,
            True,
            None,
            None,
            (_STAGED_ATTEMPT_ID, None),
            id="attempt_status_missing",
        ),
        pytest.param(
            "refused (legacy unsupported package)",
            "legacy unsupported package",
            True,
            None,
            None,
            (None, None),
            id="attempt_legacy",
        ),
        pytest.param(
            # An app before 1.1 can still be replaced after it says this.
            "update not confirmed on the panel in time",
            "update not confirmed on the panel in time",
            True,
            None,
            None,
            (None, None),
            id="confirmation_timeout_legacy",
        ),
        *(
            pytest.param(
                message, message, False, None, None, _MATCHED_ATTEMPT_IDS, id=case
            )
            for case, message in (
                ("android_failure", "install failed (INSTALL_FAILED_INVALID_APK)"),
                ("android_generic_failure", "install failed ()"),
                ("android_blocked", "install blocked on the panel (blocked by admin)"),
                ("android_storage", "install failed: insufficient storage (no space)"),
                (
                    "android_create_session",
                    "install failed: could not open an installer session (no space)",
                ),
                ("no_installer", "skipped: no permitted installer"),
                (
                    "saving_state",
                    "install deferred: application state is still being saved",
                ),
                ("offline_policy", "Panel Assistant must be online with update policy"),
                ("guard_db", "blocked: Guard DB maintenance owns package mutations"),
                ("helper_invalid_input", "install failed: invalid APK input"),
                ("helper_unreachable", "install failed: daemon unreachable"),
                ("helper_staging", "install failed: could not claim helper staging"),
                ("confirmation_timeout", "update not confirmed on the panel in time"),
            )
        ),
        *(
            pytest.param(
                message, message, True, None, None, _MATCHED_ATTEMPT_IDS, id=case
            )
            for case, message in (
                ("http_error", "error: installer transport exception"),
                ("generic_failure", "install failed: installer transport exception"),
                (
                    "pm_retry_may_follow_lost_reply",
                    "install failed: Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]",
                ),
            )
        ),
        *(
            pytest.param(
                f"{prefix} ({detail})",
                f"{prefix} ({_STATUS_DETAIL_FALLBACK})",
                False,
                None,
                None,
                _MATCHED_ATTEMPT_IDS,
                id=f"{case}_{detail_size}",
            )
            for case, prefix in (
                ("android_cancelled", _STAGED_CANCELLED),
                ("android_failure", "install failed"),
                ("android_blocked", "install blocked on the panel"),
                ("android_storage", "install failed: insufficient storage"),
                (
                    "android_create_session",
                    "install failed: could not open an installer session",
                ),
            )
            for detail_size, detail in (
                ("localized", "Espace mémoire saturé"),
                ("oversized", "package installer detail " * 30),
            )
        ),
        pytest.param(
            "refused (Politique de mise à jour indisponible)",
            _STATUS_DETAIL_FALLBACK,
            False,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="refused_localized",
        ),
        pytest.param(
            "refused (" + "update policy refusal " * 30 + ")",
            _STATUS_DETAIL_FALLBACK,
            False,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="refused_oversized",
        ),
        pytest.param(
            "install failed: échec de transmission",
            None,
            True,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="generic_localized",
        ),
        pytest.param(
            "error: " + "installer transport exception " * 30,
            None,
            True,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="generic_oversized",
        ),
        pytest.param(
            _STAGED_RESULT_LOST,
            _STAGED_RESULT_LOST,
            True,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="result_lost",
        ),
        pytest.param(
            _STAGED_RESULT_LOST,
            _STAGED_RESULT_LOST,
            True,
            PanelInstallStatus(True, "APK", message="refused (previous result)"),
            None,
            _MATCHED_ATTEMPT_IDS,
            id="running",
        ),
        pytest.param(
            _STAGED_RESULT_LOST,
            _STAGED_RESULT_LOST,
            True,
            PanelInstallStatus(False, "Backup", message="refused (unrelated result)"),
            None,
            _MATCHED_ATTEMPT_IDS,
            id="unrelated",
        ),
        pytest.param(
            "install failed: daemon install failed",
            "install failed: daemon install failed",
            True,
            None,
            None,
            _MATCHED_ATTEMPT_IDS,
            id="legacy_helper_failure",
        ),
        pytest.param(
            "install failed: package manager rejected APK",
            "install failed: package manager rejected APK",
            False,
            None,
            "pm_failed",
            _MATCHED_ATTEMPT_IDS,
            id="typed_pm_failed",
        ),
        *(
            pytest.param(
                message,
                "See the update status on the panel for details.",
                install_reason == "unknown_reply",
                None,
                install_reason,
                _MATCHED_ATTEMPT_IDS,
                id=f"{install_reason}_{kind}",
            )
            for install_reason in ("signature_mismatch", "unknown_reply")
            for kind, message in (
                ("blank", ""),
                ("localized", "install failed: échec de signature"),
                ("oversized", "install failed: " + "package installer detail " * 30),
            )
        ),
        pytest.param(
            "install failed: daemon reply missing",
            "install failed: daemon reply missing",
            True,
            None,
            "unknown_reply",
            _MATCHED_ATTEMPT_IDS,
            id="typed_unknown_reply",
        ),
    ],
)
async def test_staged_terminal_result_fences_only_unresolved_builds(
    hass: HomeAssistant,
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    message: str,
    reason: str | None,
    pending: bool,
    earlier_status: PanelInstallStatus | None,
    install_reason: str | None,
    attempt_ids: tuple[str | None, str | None],
) -> None:
    """A definite installer refusal settles the APK after an accepted commit."""
    assert await async_setup_component(hass, "repairs", {})
    hass.config.components.add(DOMAIN)
    entity, panel = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0.3)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0)
    health = entity.coordinator.data.health
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None

    accepted_id, status_id = attempt_ids

    async def commit(_token: str) -> str | None:
        assert await async_setup_update_pending(hass, "entry-id", health)
        wire_status: dict[str, Any] = {
            "running": False,
            "component": "APK",
            "message": message,
        }
        if status_id is not None:
            wire_status["attempt_id"] = status_id
        if install_reason is not None:
            wire_status["presentation"] = {
                "code": "install-retryable-failure",
                "params": {"install_reason": install_reason},
            }
        response = json.dumps(wire_status).encode()

        async def install_status() -> PanelInstallStatus:
            nonlocal earlier_status
            if earlier_status is not None:
                status, earlier_status = earlier_status, None
                return parse_panel_install_status(
                    json.dumps(
                        {
                            "running": status.running,
                            "component": status.component,
                            "message": status.message,
                            "attempt_id": accepted_id,
                        }
                    ).encode()
                )
            return parse_panel_install_status(response)

        panel.async_get_panel_install_status.side_effect = install_status
        return accepted_id

    panel.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, backup=False)
    if install_reason is not None:
        assert isinstance(error.value, PanelInstallFailureError)
        assert error.value.install_reason == install_reason
    if reason is None:
        assert error.value.translation_key == "update_not_complete"
    else:
        assert error.value.translation_key == (
            "update_failed_on_panel"
            if install_reason is not None
            or message == "install failed: daemon install failed"
            else "update_refused_by_panel"
        )
        assert error.value.translation_placeholders == {
            "panel": "Test panel",
            "reason": reason,
        }

    panel.async_commit_apk.assert_awaited_once_with("token-1")
    issue_id = panel_failure_issue_id("update:entry-id")
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None

    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    menu = await response.json()
    assert "clear_error" in menu["menu_options"], menu
    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await client.post(url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await client.post(url, json={})
    assert (await response.json())["type"] == "create_entry"

    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert await async_setup_update_pending(hass, "entry-id", health) is pending
    assert entry.data.get(CONF_DEVICE_SETUP_OWED) == (OWED_UPDATE if pending else None)


@pytest.mark.parametrize(
    ("commit_error", "owed", "attempts"),
    [
        pytest.param(CannotConnectError(), OWED_UPDATE, 1, id="lost_reply"),
        pytest.param(UpdateRejectedError("Refused"), None, 1, id="refused"),
        pytest.param(_connection_refused(), None, 2, id="connection_unstarted"),
    ],
)
@pytest.mark.usefixtures("legacy_panel_entry")
async def test_staged_commit_keeps_setup_debt_for_uncertain_admission(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    commit_error: Exception,
    owed: str | None,
    attempts: int,
) -> None:
    """A lost commit reply leaves the panel able to install the admitted build."""
    entity, client = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    assert CONF_DEVICE_SETUP_OWED not in entry.data
    health = entity.coordinator.data.health

    async def commit(_token: str) -> None:
        assert entry.data[CONF_DEVICE_SETUP_OWED] == OWED_UPDATE
        assert await async_setup_update_pending(hass, entry.entry_id, health)
        raise commit_error

    client.async_commit_apk.side_effect = commit

    with pytest.raises(HomeAssistantError):
        await entity.async_install(None, backup=False)

    assert client.async_commit_apk.await_count == attempts
    assert await async_setup_update_pending(hass, entry.entry_id, health) is bool(owed)
    assert entry.data.get(CONF_DEVICE_SETUP_OWED) == owed


@pytest.mark.parametrize(
    ("later_target", "pending"),
    [
        pytest.param("0.9.10 build 102", False, id="same_build"),
        pytest.param("0.9.10 build 103", True, id="different_build"),
    ],
)
@pytest.mark.usefixtures("legacy_panel_entry")
async def test_later_terminal_update_failure_only_settles_matching_admission(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    later_target: str,
    pending: bool,
) -> None:
    """An installer result for another build cannot retire the pending APK."""
    entity, client = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    client.async_commit_apk.side_effect = CannotConnectError()
    with pytest.raises(HomeAssistantError):
        await entity.async_install(None, backup=False)

    health = entity.coordinator.data.health
    assert await async_setup_update_pending(hass, "entry-id", health)

    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        later_target,
        PanelInstallFailureError("Test panel", "invalid_apk", "Invalid APK"),
    )

    assert await async_setup_update_pending(hass, "entry-id", health) is pending
    installed = replace(health, version="0.9.10", version_code=102)
    assert not await async_setup_update_pending(hass, "entry-id", installed)


@pytest.mark.parametrize(
    "versions", [("0.9.9-rc1", "0.9.9-rc2"), ("0.9.9-rc9", "0.9.9-rc10")]
)
@pytest.mark.usefixtures("legacy_panel_entry")
async def test_recovered_prerelease_advance_completes_without_repair(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
    versions: tuple[str, str],
) -> None:
    """A running update found by PA can return on a later release candidate."""
    entity, _client = _entity(hass, recovered=True)
    before, after = versions
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot, health=replace(snapshot.health, version=before, version_code=1050)
    )
    monkeypatch.setattr(update_progress, "_UPDATE_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.01)

    async def refresh_health() -> None:
        entity.coordinator.data = replace(
            snapshot, health=replace(snapshot.health, version=after, version_code=1068)
        )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh_health)

    async def refresh_status() -> None:
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=None, error=None
        )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    entity._resume_running_operation()
    await entity._observer_task

    assert entity.installed_version == after
    assert not entity.in_progress
    repairs.record.assert_not_awaited()
    repairs.clear.assert_awaited_once_with(
        hass, "entry-id", after, 1068, verified_success=True
    )


@pytest.mark.parametrize("outcome", ["not_started", "dashboard_missing"])
@pytest.mark.usefixtures("legacy_panel_entry")
async def test_reachable_panel_unproved_update_reports_incomplete(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
    outcome: str,
) -> None:
    """A panel answering health never becomes a claim that it did not return."""
    entity, _ = _entity(hass, feed=True)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.02)
    entity._update_coordinator.data = PanelUpdateSnapshot(operation=None, error=None)
    if outcome == "dashboard_missing":
        snapshot = entity.coordinator.data

        async def refresh_health() -> None:
            entity.coordinator.data = replace(
                snapshot,
                health=replace(snapshot.health, version="0.9.10", version_code=102),
            )

        entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh_health)
        entity.coordinator.client.async_get_status = AsyncMock(
            return_value=PanelStatus(warning_count=0, capability_count=0)
        )
    monkeypatch.setattr(update_progress, "_UPDATE_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.01)

    with pytest.raises(HomeAssistantError, match="update did not complete") as error:
        await entity.async_install(None, backup=False)

    assert error.value.translation_key == "update_not_complete"
    assert not entity.in_progress
    repairs.record.assert_awaited_once()


async def test_recovered_disappeared_operation_ends_unknown_without_repair(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    repairs: SimpleNamespace,
) -> None:
    """A past running sample with no durable target is not a failed install."""
    entity, _client = _entity(hass, recovered=True)
    # Two passes fit on a loaded runner; the deadline is also how the wait ends.
    monkeypatch.setattr(update_progress, "_UPDATE_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.01)
    refreshes = 0

    async def refresh_status() -> None:
        nonlocal refreshes
        refreshes += 1
        if refreshes > 1:
            entity._update_coordinator.data = PanelUpdateSnapshot(
                operation=None, error=None
            )

    entity._update_coordinator.async_request_refresh = AsyncMock(
        side_effect=refresh_status
    )
    entity._resume_running_operation()
    await entity._observer_task

    assert not entity.in_progress
    repairs.record.assert_not_awaited()
    repairs.clear.assert_not_awaited()
