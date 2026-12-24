"""Update-entity, setup and backup tests for the signed build feed."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import logging
import stat
from contextlib import ExitStack, suppress
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

import pytest
from aiohttp.web import HTTPBadRequest
from homeassistant.components.update import UpdateEntityFeature
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import storage
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.panel_assistant import (
    CONFIG_SCHEMA,
    adb_protocol,
    async_setup,
    install_network,
    panel_backup,
    update_progress,
    update_route,
    update_staging,
)
from custom_components.panel_assistant import update as panel_update
from custom_components.panel_assistant.adb_credentials import AdbCredentialError
from custom_components.panel_assistant.adb_protocol import InstallOutcome
from custom_components.panel_assistant.app_identity import (
    LAUNCH_COMPONENTS,
    LEGACY_LAUNCH_COMPONENT,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from custom_components.panel_assistant.build_feed import (
    BuildDownloadError,
    BuildFeed,
    BuildFeedError,
    FeedBuild,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    PanelInstallStatus,
    StagedApk,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    UpdateApprovalRequiredError,
    UploadDisabledError,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.feed_coordinator import (
    BuildFeedCoordinator,
    StableReleaseCoordinator,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.panel_backup import (
    REMOVED_PANEL_DAYS,
    STORE_KEY,
    TRIGGER_BEFORE_UPDATE,
    PanelBackupStore,
    async_store_panel_backup,
)
from custom_components.panel_assistant.panel_backup_archive import (
    PanelBackupInvalidError,
)
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.release import (
    _RELEASE_SIGNER_CERTIFICATE_SHA256,
)
from custom_components.panel_assistant.runtime import (
    PanelSnapshot,
    async_get_feed_coordinator,
    async_get_panel_backups,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
)
from tests.backup_helpers import archive_entries, kept_backups

from .panel_client_double import PanelClientDouble
from .patch_bindings import set_everywhere
from .test_panel_backup_store import _legacy


def _archive(
    *, manifest: bool = True, entries: int = 1, state_error: bool = False
) -> bytes:
    """Build an archive shaped like the panel's own settings backup."""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        if manifest:
            archive.writestr(
                "manifest.json",
                '{"state":{"error":"capture-failed"}}'
                if state_error
                else '{"discovery_id":"a"}',
            )
        for index in range(entries):
            archive.writestr(f"payload-{index}.bin", b"state")
    return buffer.getvalue()


BACKUP = _archive()
FEED_URL = URL("https://feed.example/x/maintainer.json")
NAME = "0.9.7-rc4"
APK = b"apk-bytes"
FETCH = "custom_components.panel_assistant.feed_coordinator.async_fetch_build_feed"


def _build(code: int, package_id: str = PACKAGE_ID) -> FeedBuild:
    sha = hashlib.sha256(str(code).encode()).hexdigest()
    return FeedBuild(
        version_code=code,
        version_name=NAME,
        apk_url=FEED_URL.join(URL(f"apks/{sha}.apk")),
        apk_sha256=sha,
        apk_size=len(APK),
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        package_id=package_id,
        launch_component=(
            LEGACY_LAUNCH_COMPONENT
            if package_id == LEGACY_PACKAGE_ID
            else LAUNCH_COMPONENTS[package_id][0]
        ),
        published="2026-09-11T10:00:00Z",
        protocol_min=5,
        protocol_max=5,
    )


def _old_app_build(code: int) -> FeedBuild:
    """A build of the old app, which this release never installs."""
    return _build(code, LEGACY_PACKAGE_ID)


def _feed_data(*codes: int, package_id: str = PACKAGE_ID) -> BuildFeed:
    return BuildFeed(
        channel="maintainer",
        builds=tuple(_build(code, package_id) for code in sorted(codes, reverse=True)),
    )


def _preview(**replacements: str) -> StagedApk:
    values = {
        "token": "tok-1",
        "package": PACKAGE_ID,
        "version": NAME,
        "signer": _RELEASE_SIGNER_CERTIFICATE_SHA256,
    }
    values.update(replacements)
    return StagedApk(**values)


def _health(
    version: str,
    build: str = "1000",
    package: str | None = PACKAGE_ID,
    version_code: int | None = 771,
) -> PanelHealth:
    return PanelHealth(
        version=version,
        version_code=version_code,
        panel_id="alpha",
        build=build,
        config_hash="1a2b3c4d",
        package=package,
        protocol=(5, 5),
    )


def _entity(
    hass: HomeAssistant,
    *,
    version: str = NAME,
    feed: BuildFeed | None = None,
    with_feed: bool = True,
    entry_id: str = "entry-id",
    installed_code: int | None = 771,
    package: str | None = PACKAGE_ID,
) -> tuple[HaPaneldUpdateEntity, SimpleNamespace]:
    """A panel on the app by default; pass `package` for another report."""
    staged_package = LEGACY_PACKAGE_ID if package is None else package
    client = PanelClientDouble(
        async_get_panel_install_status=AsyncMock(
            return_value=PanelInstallStatus(running=True, component="APK")
        ),
        async_get_status=AsyncMock(
            return_value=PanelStatus(
                warning_count=0,
                capability_count=0,
                home_ui={
                    "state": "ready",
                    "reason": "dashboard",
                    "evidence": "foreground",
                },
            )
        ),
        async_backup_panel=AsyncMock(return_value=BACKUP),
        async_stage_apk=AsyncMock(return_value=_preview(package=staged_package)),
        async_commit_apk=AsyncMock(return_value=None),
        async_discard_apk=AsyncMock(),
    )
    health = HaPaneldDataUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    health.data = PanelSnapshot(
        health=_health(version, package=package, version_code=installed_code),
        status=PanelStatus(
            warning_count=0,
            capability_count=0,
            install_capability="api",
        ),
        status_error=None,
    )
    # Health never changes unless a test says the app restarted.
    health.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    updates = PanelUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    updates.data = PanelUpdateSnapshot(operation=None, error=None)
    coordinator: BuildFeedCoordinator | None = None
    if with_feed:
        coordinator = BuildFeedCoordinator(hass, FEED_URL)
        coordinator.data = (
            feed
            if feed is not None
            else _feed_data(770, 771, 772, package_id=staged_package)
        )
        coordinator.reachable = True
        for package_id in (LEGACY_PACKAGE_ID, PACKAGE_ID):
            newest = coordinator.data.newest(package_id)
            if newest is not None:
                coordinator._verified_apks[newest.apk_sha256] = APK
    if hass.config_entries.async_get_entry(entry_id) is None:
        MockConfigEntry(
            domain=DOMAIN, entry_id=entry_id, title="Test panel"
        ).add_to_hass(hass)
    entity = HaPaneldUpdateEntity(entry_id, health, updates, coordinator)
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()
    if installed_code is not None:
        entity._installed_code = installed_code
    return entity, client


def _assert_translated(error: HomeAssistantError, key: str) -> None:
    assert error.translation_domain == DOMAIN
    assert error.translation_key == key


@pytest.fixture
def delivery(
    hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    """Keep backups in a temporary config dir and stub the APK download."""
    hass.config.config_dir = str(tmp_path)
    # Provider bundle coverage drives real entries in test_webview_bundle.
    monkeypatch.setattr(
        panel_update, "async_update_webview", AsyncMock(return_value=None)
    )
    session = object()
    download = AsyncMock(return_value=APK)
    monkeypatch.setattr(
        update_staging, "async_get_clientsession", lambda _hass: session
    )
    monkeypatch.setattr(update_staging, "async_download_build", download)
    monkeypatch.setattr(panel_update.asyncio, "sleep", AsyncMock())
    # With sleep stubbed, an unexpected wait would spin to its real deadline;
    # keep that to about a second so a regression fails fast instead of hanging.
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 1)
    return SimpleNamespace(
        session=session,
        download=download,
        backups=tmp_path / DOMAIN / "backups",
    )


def _restart_into(
    entity: HaPaneldUpdateEntity,
    client: SimpleNamespace,
    code: int,
    calls: list[Any] | None = None,
    package: str | None = PACKAGE_ID,
) -> None:
    """Make the next health refresh show a restarted app reporting `code`."""

    async def refresh() -> None:
        if calls is not None:
            calls.append("refresh")
        entity.coordinator.data = PanelSnapshot(
            health=PanelHealth(
                version=NAME,
                version_code=code,
                panel_id="alpha",
                build="2000",
                config_hash="1a2b3c4d",
                package=package,
                protocol=(5, 5),
            ),
            status=PanelStatus(
                warning_count=0, capability_count=0, install_capability="api"
            ),
            status_error=None,
        )

    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh)


async def test_unstarted_staged_commit_retry_rechecks_loaded_build_policy(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A policy refusal after an unconnected commit discards the prepared upload."""
    from custom_components.panel_assistant import update_policy

    from .test_update import _connection_refused

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0-rc3")
    entity, client = _entity(hass, package=PACKAGE_ID)
    _restart_into(entity, client, 772, package=PACKAGE_ID)
    sent = []

    async def commit(token):
        sent.append(token)
        monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0")
        raise _connection_refused()

    client.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    _assert_translated(caught.value, "update_unavailable")
    assert sent == ["tok-1"]
    client.async_discard_apk.assert_awaited_once_with("tok-1")


# --- presentation ------------------------------------------------------------


async def test_without_a_feed_behaviour_is_unchanged(hass: HomeAssistant) -> None:
    """No feed: stable versions, no build numbers, no specific-version selector."""
    feed_entity, _ = _entity(hass)
    stable, _client = _entity(
        hass, version="0.9.9", with_feed=False, installed_code=None
    )

    assert feed_entity.supported_features & UpdateEntityFeature.SPECIFIC_VERSION
    assert not stable.supported_features & UpdateEntityFeature.SPECIFIC_VERSION
    assert stable.installed_version == "0.9.9"
    assert stable.latest_version == stable.installed_version
    assert stable.version_is_newer("0.9.10", "0.9.9") is True
    stable._refresh_installed_code()
    await hass.async_block_till_done()


async def test_update_entity_orders_previews_before_the_rc(hass: HomeAssistant) -> None:
    """Core shows an update only when version_is_newer says so."""
    entity, _ = _entity(hass, version="0.9.0", with_feed=False, installed_code=None)
    chain = ["0.9.0", "1.0.0-preview1", "1.0.0-preview2", "1.0.0-rc1", "1.0.0"]
    for older, newer in itertools.pairwise(chain):
        assert entity.version_is_newer(newer, older) is True
        assert entity.version_is_newer(older, newer) is False


async def test_feed_with_unknown_installed_code_falls_back_to_stable(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """An unknown running build leaves the stable update behavior available."""
    entity, client = _entity(hass, version="0.9.9", installed_code=None)

    assert entity.installed_version == "0.9.9"
    assert entity.latest_version == entity.installed_version
    assert entity.version_is_newer("0.9.10", "0.9.9") is True

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("0.9.7-rc4 build 772", backup=False)

    _assert_translated(error.value, "update_unavailable")
    client.async_backup_panel.assert_not_awaited()
    delivery.download.assert_not_awaited()


def test_failed_feed_read_falls_back_to_stable(hass: HomeAssistant) -> None:
    """A feed that could not be authenticated offers nothing."""
    entity, _ = _entity(hass, version="0.9.9")
    assert entity._offer.feed is not None
    entity._offer.feed.last_update_success = False

    assert entity.installed_version == "0.9.9"
    assert entity.latest_version == entity.installed_version


def test_feed_mode_names_builds_and_offers_the_newest(hass: HomeAssistant) -> None:
    """Installed 771 with a 770-772 feed offers 772 by build number."""
    entity, _ = _entity(hass)

    assert entity.supported_features & UpdateEntityFeature.SPECIFIC_VERSION
    assert entity.installed_version == "0.9.7-rc4 build 771"
    assert entity.latest_version == "0.9.7-rc4 build 772"
    assert entity.version_is_newer(entity.latest_version, entity.installed_version)
    assert not entity.version_is_newer("0.9.7-rc4 build 770", entity.installed_version)


def test_feed_mode_offers_nothing_when_installed_is_newest(
    hass: HomeAssistant,
) -> None:
    """No build newer than the running one means no update."""
    entity, _ = _entity(hass, installed_code=772)

    assert entity.latest_version == entity.installed_version == "0.9.7-rc4 build 772"


async def test_feed_offer_is_withheld_when_no_install_route_works(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A verified build is still withheld from a panel that cannot install it."""
    entity, client = _entity(hass)
    entity.coordinator.data = PanelSnapshot(
        health=entity.coordinator.data.health,
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="none"
        ),
        status_error=None,
    )
    monkeypatch.setattr(
        update_route,
        "async_get_durable_adb_credential",
        AsyncMock(side_effect=AdbCredentialError),
    )
    client.address = normalize_address("192.168.1.10")
    set_everywhere(
        monkeypatch,
        install_network,
        "async_pin_install_target",
        AsyncMock(side_effect=OSError("panel unreachable")),
    )

    assert entity.latest_version == entity.installed_version
    with pytest.raises(HomeAssistantError, match="unavailable"):
        await entity.async_install(None, False)
    client.async_stage_apk.assert_not_awaited()


# --- install -----------------------------------------------------------------


async def test_update_install_selects_the_installed_app_before_backup(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """The panel takes the app's signed APK, never a newer old-app build."""
    package, expected_code = PACKAGE_ID, 772
    feed = BuildFeed("maintainer", (_old_app_build(773), _build(772)))
    entity, client = _entity(hass, feed=feed)
    expected_apk = f"apk-for-{expected_code}-{package}".encode()
    assert entity._offer.feed is not None
    assert entity._offer.feed.verified_apk(_old_app_build(773)) is not None
    selected_build = entity._offer.feed.verified_newest(package)
    assert selected_build is not None
    verified_build = replace(
        selected_build,
        apk_sha256=hashlib.sha256(expected_apk).hexdigest(),
        apk_size=len(expected_apk),
    )
    entity._offer.feed.data = replace(
        entity._offer.feed.data,
        builds=tuple(
            verified_build if build == selected_build else build
            for build in entity._offer.feed.data.builds
        ),
    )
    entity._offer.feed._verified_apks[verified_build.apk_sha256] = expected_apk
    _restart_into(entity, client, expected_code, package=package)

    assert entity.latest_version == f"0.9.7-rc4 build {expected_code}"
    await entity.async_install(None, False)

    client.async_backup_panel.assert_awaited_once()
    client.async_stage_apk.assert_awaited_once_with(expected_apk)
    delivery.download.assert_not_awaited()
    kept = await kept_backups(hass, "entry-id")
    assert len(kept) == 1
    assert kept[0][1] == archive_entries(BACKUP)
    assert kept[0][0].archive_sha256 == hashlib.sha256(BACKUP).hexdigest()
    client.async_commit_apk.assert_awaited_once()


@pytest.mark.parametrize("target_installed", [True, False])
async def test_rootless_panel_uses_its_existing_authorized_adb_route(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    target_installed: bool,
) -> None:
    """Only a matching installed package permits the authorized ADB offer."""
    entity, client = _entity(hass)
    client.async_get_panel_install_status.return_value = PanelInstallStatus(
        running=False, component=""
    )
    client.address = normalize_address("192.168.1.10")
    entity.coordinator.data = PanelSnapshot(
        health=entity.coordinator.data.health,
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="none"
        ),
        status_error=None,
    )
    pinned = PinnedPanelTarget(client.address, client.address)
    credential = SimpleNamespace(signer=object(), generation_id="held-key")
    probe = InstallTargetProbe(
        state=InstallTargetState.INSTALLED,
        serial="serial-a",
        model="model-a",
        primary_abi="arm64-v8a",
        android_sdk=30,
    )
    monkeypatch.setattr(
        update_route,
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
    monkeypatch.setattr(
        update_route, "async_probe_install_target", AsyncMock(return_value=probe)
    )
    preflight = AsyncMock(
        return_value=SimpleNamespace(
            target_installed=target_installed, root_mode="rootless"
        )
    )
    monkeypatch.setattr(update_route, "async_preflight_install", preflight)
    monkeypatch.setattr(update_staging, "async_preflight_install", preflight)
    launch = AsyncMock(return_value=adb_protocol.LaunchOutcome.STARTED)
    monkeypatch.setattr(update_staging, "async_launch_installed_app", launch)
    pinned_client = SimpleNamespace(
        async_get_health=AsyncMock(return_value=entity.coordinator.data.health)
    )
    monkeypatch.setattr(install_network, "HaPaneldClient", lambda *_args: pinned_client)

    async def install(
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
        assert await hass.async_add_executor_job(path.read_bytes) == APK
        assert (
            stat.S_IMODE((await hass.async_add_executor_job(path.stat)).st_mode)
            == 0o600
        )
        return InstallOutcome.INSTALLED

    adb_install = AsyncMock(side_effect=install)
    monkeypatch.setattr(update_staging, "async_update_installed_apk", adb_install)
    _restart_into(entity, client, 772)

    await entity._async_refresh_route()
    try:
        entity._schedule_route_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        if not target_installed:
            assert entity.latest_version == entity.installed_version
            adb_install.assert_not_awaited()
            client.async_backup_panel.assert_not_awaited()
            return
        assert entity.latest_version == "0.9.7-rc4 build 772"
        await entity.async_install(None, False)

        adb_install.assert_awaited_once()
        launch.assert_awaited_once()
        preflight.assert_awaited()
        client.async_stage_apk.assert_not_awaited()
        client.async_commit_apk.assert_not_awaited()
        assert entity.extra_state_attributes == {
            "update_route": "installed_by_home_assistant_adb"
        }
    finally:
        entity._cancel_route_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_same_number_from_another_app_does_not_verify_the_install(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restarted legacy app cannot prove a successor installation."""
    feed = BuildFeed("maintainer", (_build(772, PACKAGE_ID),))
    entity, client = _entity(hass, feed=feed)
    health = entity.coordinator.data.health
    entity.coordinator.data = PanelSnapshot(
        health=PanelHealth(
            version=health.version,
            panel_id=health.panel_id,
            build=health.build,
            config_hash=health.config_hash,
            package=PACKAGE_ID,
            protocol=(5, 5),
        ),
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="api"
        ),
        status_error=None,
    )
    client.async_stage_apk.return_value = _preview(package=PACKAGE_ID)
    _restart_into(entity, client, 772, package=LEGACY_PACKAGE_ID)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0.01)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_not_complete")
    client.async_commit_apk.assert_awaited_once()


async def test_install_delivers_the_newest_build_in_order(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Backup, store, stage verified bytes, commit, then wait for exactly 772."""
    entity, client = _entity(hass)
    calls: list[Any] = []
    stored: list[Any] = []

    async def backup() -> bytes:
        calls.append("backup")
        return BACKUP

    async def store(*args: Any, **kwargs: Any) -> object:
        calls.append("store")
        snapshot = await async_store_panel_backup(*args, **kwargs)
        stored.append(snapshot)
        return snapshot

    async def stage(apk: bytes) -> StagedApk:
        kept = await kept_backups(hass, "entry-id")
        assert [snapshot.id for snapshot, _ in kept] == [stored[0].id]
        assert kept[0][1] == archive_entries(BACKUP)
        assert kept[0][0].archive_sha256 == hashlib.sha256(BACKUP).hexdigest()
        assert kept[0][0].archive_size == len(BACKUP)
        assert kept[0][0].taken_at.endswith("Z")
        calls.append(("stage", apk))
        return _preview()

    async def commit(token: str) -> None:
        calls.append(("commit", token))

    client.async_backup_panel = AsyncMock(side_effect=backup)
    client.async_stage_apk = AsyncMock(side_effect=stage)
    client.async_commit_apk = AsyncMock(side_effect=commit)
    monkeypatch.setattr(update_staging, "async_store_panel_backup", store)
    _restart_into(entity, client, 772, calls)

    await entity.async_install(None, False)

    assert calls == [
        "backup",
        "store",
        ("stage", APK),
        ("commit", "tok-1"),
        "refresh",
    ]
    delivery.download.assert_not_awaited()
    assert len(stored) == 1
    assert stored[0].version_code == 771
    assert stored[0].trigger == "before_update"
    assert entity.installed_version == "0.9.7-rc4 build 772"
    assert entity.in_progress is False
    client.async_discard_apk.assert_not_awaited()


async def test_install_a_specific_older_build(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A named build installs even when it is older than the running one."""
    entity, client = _entity(hass)
    _restart_into(entity, client, 770)

    await entity.async_install("770", False)

    assert delivery.download.await_args.args[2].descriptor.version_code == 770
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    assert entity.installed_version == "0.9.7-rc4 build 770"
    assert entity.in_progress is False


async def test_install_refreshes_the_feed_to_find_a_newly_published_build(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A build missing from the cached feed is looked up once more after a refresh."""
    entity, client = _entity(hass)
    feed = entity._offer.feed
    assert feed is not None

    async def publish() -> None:
        feed.data = _feed_data(770, 771, 772, 773)

    feed.async_refresh = AsyncMock(side_effect=publish)  # type: ignore[method-assign]
    _restart_into(entity, client, 773)

    await entity.async_install("0.9.7-rc4 build 773", False)

    feed.async_refresh.assert_awaited_once()
    assert delivery.download.await_args.args[2].descriptor.version_code == 773
    assert entity.installed_version == "0.9.7-rc4 build 773"


async def test_install_refuses_a_build_still_missing_after_one_refresh(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """An unknown build refreshes the feed exactly once, then is unavailable."""
    entity, client = _entity(hass)
    feed = entity._offer.feed
    assert feed is not None
    feed.async_refresh = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("999", False)

    _assert_translated(error.value, "update_unavailable")
    feed.async_refresh.assert_awaited_once()
    client.async_backup_panel.assert_not_awaited()
    delivery.download.assert_not_awaited()
    assert entity.in_progress is False


async def test_install_refuses_a_missing_build_when_the_refresh_fails(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A failed refresh never turns stale or absent data into an install."""
    entity, client = _entity(hass)
    feed = entity._offer.feed
    assert feed is not None

    async def fail() -> None:
        feed.data = _feed_data(770, 771, 772, 773)
        feed.last_update_success = False

    feed.async_refresh = AsyncMock(side_effect=fail)  # type: ignore[method-assign]

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("773", False)

    _assert_translated(error.value, "update_unavailable")
    client.async_backup_panel.assert_not_awaited()


@pytest.mark.parametrize(
    ("version", "backup"),
    [
        pytest.param("771", False, id="already-installed"),
        pytest.param("0.9.7-rc4 build 771", False, id="already-installed-label"),
    ],
)
async def test_install_refuses_without_contacting_anything(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    version: str | None,
    backup: bool,
) -> None:
    """The installed build is never offered."""
    entity, client = _entity(hass)
    feed = entity._offer.feed
    assert feed is not None
    feed.async_refresh = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(version, backup)

    _assert_translated(error.value, "update_unavailable")
    feed.async_refresh.assert_not_awaited()
    client.async_backup_panel.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()
    client.async_commit_apk.assert_not_awaited()
    delivery.download.assert_not_awaited()
    assert not delivery.backups.exists()


@pytest.mark.parametrize(
    "preview",
    [
        pytest.param(_preview(signer="0" * 64), id="wrong-signer"),
        pytest.param(_preview(package="io.github.other"), id="wrong-package"),
        pytest.param(_preview(version="0.9.7-rc3"), id="wrong-version"),
    ],
)
async def test_preview_mismatch_discards_and_never_commits(
    hass: HomeAssistant, delivery: SimpleNamespace, preview: StagedApk
) -> None:
    """The panel's own reading of the upload must match the signed build."""
    entity, client = _entity(hass)
    client.async_stage_apk = AsyncMock(return_value=preview)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "staged_app_mismatch")
    client.async_discard_apk.assert_awaited_once_with("tok-1")
    client.async_commit_apk.assert_not_awaited()
    assert entity.in_progress is False


async def test_identity_change_during_upload_refuses_commit(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A panel that changed app identity after selection cannot take the staged APK."""
    entity, client = _entity(hass)

    async def stage(_apk: bytes) -> StagedApk:
        snapshot = entity.coordinator.data
        assert snapshot is not None
        health = snapshot.health
        entity.coordinator.data = PanelSnapshot(
            health=PanelHealth(
                version=health.version,
                panel_id=health.panel_id,
                build=health.build,
                config_hash=health.config_hash,
                package=LEGACY_PACKAGE_ID,
                protocol=(5, 5),
            ),
            status=snapshot.status,
            status_error=snapshot.status_error,
        )
        return _preview()

    client.async_stage_apk = AsyncMock(side_effect=stage)
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "panel_changed_during_update")
    client.async_backup_panel.assert_awaited_once()
    client.async_discard_apk.assert_awaited_once_with("tok-1")
    client.async_commit_apk.assert_not_awaited()


@pytest.mark.parametrize("package", [None, LEGACY_PACKAGE_ID])
async def test_a_build_for_another_app_id_is_refused_before_backup(
    hass: HomeAssistant, delivery: SimpleNamespace, package: str | None
) -> None:
    """A panel still on the old app is never given the app beside it."""
    feed = _feed_data(772)
    entity, client = _entity(hass, feed=feed)
    health = entity.coordinator.data.health
    entity.coordinator.data = PanelSnapshot(
        health=PanelHealth(
            version=health.version,
            panel_id=health.panel_id,
            build=health.build,
            config_hash=health.config_hash,
            package=package,
            protocol=(5, 5),
        ),
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="api"
        ),
        status_error=None,
    )

    # Nothing is offered to it either.
    assert entity.latest_version == entity.installed_version
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "old_app_needs_090")
    client.async_backup_panel.assert_not_awaited()
    delivery.download.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()
    client.async_commit_apk.assert_not_awaited()


@pytest.mark.parametrize("package", [None, LEGACY_PACKAGE_ID])
async def test_delivery_refuses_an_identity_change_before_backup(
    hass: HomeAssistant, delivery: SimpleNamespace, package: str | None
) -> None:
    """The shared delivery seam refuses a panel that no longer reports the app."""
    entity, client = _entity(hass)
    selected = feed_release_artifact(_build(772))
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot, health=replace(snapshot.health, package=package)
    )
    with pytest.raises(HomeAssistantError) as error:
        await entity._delivery.async_deliver_build(hass, selected)
    _assert_translated(error.value, "panel_changed_during_update")
    client.async_backup_panel.assert_not_awaited()
    delivery.download.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()


async def test_download_failure_never_stages(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """Bytes that do not match the signed feed never reach the panel."""
    entity, client = _entity(hass)
    delivery.download.side_effect = BuildFeedError

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("770", False)

    _assert_translated(error.value, "build_verification_failed")
    client.async_backup_panel.assert_awaited_once()
    client.async_stage_apk.assert_not_awaited()
    client.async_commit_apk.assert_not_awaited()
    assert entity.in_progress is False


@pytest.mark.parametrize(
    ("capture_error", "archive", "fail_storage"),
    [
        pytest.param(CannotConnectError, BACKUP, False, id="unreachable-backup"),
        pytest.param(UpdateApprovalRequiredError, BACKUP, False, id="backup-approval"),
        pytest.param(None, b"not a zip at all", False, id="unreadable-archive"),
        pytest.param(None, _archive(state_error=True), False, id="capture-failed"),
        pytest.param(None, BACKUP, True, id="store-failed"),
    ],
)
async def test_backup_failure_warns_and_the_signed_build_installs(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: Any,
    caplog: pytest.LogCaptureFixture,
    capture_error: type[Exception] | None,
    archive: bytes,
    fail_storage: bool,
) -> None:
    """Backup failures leave a dismissible warning and the exact build runs."""
    assert await async_setup_component(hass, "websocket_api", {})
    assert await async_setup_component(hass, "persistent_notification", {})
    entity, client = _entity(hass, feed=_feed_data(2732), installed_code=2731)
    client.async_backup_panel = AsyncMock(
        return_value=archive, side_effect=capture_error
    )
    _restart_into(entity, client, 2732)
    with monkeypatch.context() as backup_fault:
        if fail_storage:
            previous = await async_store_panel_backup(
                hass, "removed-panel", 2730, _archive(entries=2)
            )
            store = async_get_panel_backups(hass)
            assert store is not None
            await store.async_mark_removed("removed-panel")
            expires_at = panel_backup.dt_util.utcnow() + timedelta(
                days=REMOVED_PANEL_DAYS, seconds=1
            )
            backup_fault.setattr(
                panel_backup, "dt_util", SimpleNamespace(utcnow=lambda: expires_at)
            )
            write_attempts = 0
            write_data = storage.Store._async_write_data

            async def fail_index_write(store, data):
                nonlocal write_attempts
                if store.key == STORE_KEY:
                    write_attempts += 1
                    raise WriteError("Backup index write failed")
                await write_data(store, data)

            backup_fault.setattr(storage.Store, "_async_write_data", fail_index_write)
        await entity.async_install(None, False)

    client.async_backup_panel.assert_awaited_once()
    client.async_stage_apk.assert_awaited_once_with(APK)
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    assert entity.installed_version == f"{NAME} build 2732"
    assert entity.in_progress is False
    assert await kept_backups(hass, "entry-id") == []
    if fail_storage:
        assert write_attempts == 1
        assert [
            snapshot.id for snapshot, _ in await kept_backups(hass, "removed-panel")
        ] == [previous.id]
    assert any(
        record.levelno == logging.WARNING
        and "backup" in record.message.lower()
        and "recovery" in record.message.lower()
        for record in caplog.records
    )

    viewer = await hass_ws_client(hass)
    notification_id = "panel_assistant_update_backup_failed_entry-id"
    await viewer.send_json_auto_id({"type": "persistent_notification/get"})
    notices = (await viewer.receive_json())["result"]
    [notice] = [item for item in notices if item["notification_id"] == notification_id]
    assert "backup" in notice["message"].lower()
    assert "recovery" in notice["message"].lower()
    await hass.services.async_call(
        "persistent_notification", "dismiss", {"notification_id": notification_id}, True
    )
    await viewer.send_json_auto_id({"type": "persistent_notification/get"})
    remaining = (await viewer.receive_json())["result"]
    assert notification_id not in {item["notification_id"] for item in remaining}


async def test_cancelling_during_backup_never_stages(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """Cancelling the caller while capturing a backup cancels the update."""
    entity, client = _entity(hass)
    started = asyncio.Event()
    release = asyncio.Event()

    async def backup() -> bytes:
        started.set()
        await release.wait()
        return BACKUP

    client.async_backup_panel.side_effect = backup
    install = asyncio.create_task(entity.async_install(None, False))
    try:
        async with asyncio.timeout(5):
            await started.wait()
        install.cancel()
        with pytest.raises(asyncio.CancelledError):
            await install
    finally:
        release.set()
        install.cancel()
        with suppress(asyncio.CancelledError):
            await install

    client.async_stage_apk.assert_not_awaited()
    client.async_commit_apk.assert_not_awaited()
    assert entity.in_progress is False


async def test_committing_an_apk_still_requires_panel_approval(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """Only an approved APK commit can replace the running build."""
    entity, client = _entity(hass)
    client.async_commit_apk.side_effect = UpdateApprovalRequiredError

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_approval_required")
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    assert entity.installed_version == f"{NAME} build 771"
    assert entity.in_progress is False


async def test_upload_disabled_is_reported(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A panel that refuses uploads says so."""
    entity, client = _entity(hass)
    client.async_stage_apk = AsyncMock(side_effect=UploadDisabledError)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "upload_disabled")
    client.async_commit_apk.assert_not_awaited()
    assert entity.in_progress is False


@pytest.mark.parametrize(
    ("stage", "commit", "reason"),
    [
        (
            (507, b'{"ok":false,"error":"insufficient-storage"}'),
            None,
            "it does not have enough free storage (insufficient-storage)",
        ),
        (
            (500, b'{"ok":false,"error":"upload-staging-failed"}'),
            None,
            "it could not prepare storage for the update (upload-staging-failed)",
        ),
        ((400, b"not json"), None, None),
        (
            None,
            (409, b'{"error":"ignored","status":"stale-or-missing"}'),
            "it no longer has the downloaded update, so start the update again "
            "(stale-or-missing)",
        ),
    ],
)
async def test_http_staging_refusal_names_the_panels_reason(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    stage: tuple[int, bytes] | None,
    commit: tuple[int, bytes] | None,
    reason: str | None,
) -> None:
    """The HTTP route passes the panel's refusal code on as the session does."""
    entity, client = _entity(hass)
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(entry, title="Example panel")
    http = HaPaneldClient(MagicMock(), normalize_address("panel.local"))
    if stage is not None:
        http._async_post_bounded = AsyncMock(return_value=stage)  # type: ignore[method-assign]
        client.async_stage_apk = http.async_stage_apk
    else:
        assert commit is not None
        http._async_post_bounded = AsyncMock(return_value=commit)  # type: ignore[method-assign]
        client.async_commit_apk = http.async_commit_apk

    with pytest.raises(ServiceValidationError) as error:
        await entity.async_install(None, False)

    if reason is None:
        _assert_translated(error.value, "update_rejected")
    else:
        _assert_translated(error.value, "update_refused_by_panel")
        assert error.value.translation_placeholders == {
            "panel": "Example panel",
            "reason": reason,
        }


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, b""),
        (500, b'{"ok":false,"error":"a-future-code"}'),
        (502, b'{"ok":false,"status":"upload-staging-failed"}'),
        (307, b'{"ok":false,"error":"upload-staging-failed"}'),
    ],
)
async def test_http_stage_server_error_without_a_staging_code_is_unreachable(
    hass: HomeAssistant, delivery: SimpleNamespace, status: int, body: bytes
) -> None:
    """Only a 5xx naming a staging failure in its error field is a refusal."""
    entity, client = _entity(hass)
    http = HaPaneldClient(MagicMock(), normalize_address("panel.local"))
    http._async_post_bounded = AsyncMock(return_value=(status, body))  # type: ignore[method-assign]
    client.async_stage_apk = http.async_stage_apk

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    assert error.value.translation_key == "update_not_accepted"


async def test_stage_503_refusal_reports_one_named_actionable_error(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    hass_client: Any,
    hass_ws_client: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A feed stage refusal stays translated and clean through both HA APIs."""
    entity, client = _entity(hass)
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(entry, title="Example panel")
    staging = HaPaneldClient(MagicMock(), normalize_address("panel.local"))
    staging._async_post_bounded = AsyncMock(return_value=(503, b""))  # type: ignore[method-assign]
    client.async_stage_apk = staging.async_stage_apk

    with pytest.raises(ServiceValidationError) as error:
        await entity.async_install(None, False)

    assert "Example panel" in str(error.value)
    assert "Install tab" in str(error.value)
    assert isinstance(error.value, HTTPBadRequest)
    _assert_translated(error.value, "update_rejected")
    assert error.value.translation_placeholders == {"panel": "Example panel"}
    staging._async_post_bounded.assert_awaited_once()
    client.async_commit_apk.assert_not_awaited()
    assert entity.in_progress is False

    async def install_service(_call: Any) -> None:
        await entity.async_install(None, False)

    hass.services.async_register("test_refusal", "install", install_service)
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "api", {})
    assert await async_setup_component(hass, "websocket_api", {})
    caplog.clear()
    api = await hass_client()
    rest = await api.post("/api/services/test_refusal/install", json={})
    assert rest.status == 400
    assert "Example panel" in await rest.text()

    websocket = await hass_ws_client(hass)
    await websocket.send_json_auto_id(
        {"type": "call_service", "domain": "test_refusal", "service": "install"}
    )
    response = await websocket.receive_json()
    assert response["error"]["code"] == "service_validation_error"
    assert response["error"]["translation_domain"] == DOMAIN
    assert response["error"]["translation_key"] == "update_rejected"
    assert response["error"]["translation_placeholders"] == {"panel": "Example panel"}
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "Example panel" in errors[0].message
    assert errors[0].exc_info is None


async def test_wait_refuses_a_restart_into_a_different_build(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """A restarted app with the wrong build number is not a completed update."""
    entity, client = _entity(hass)
    _restart_into(entity, client, 771)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_not_complete")
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    assert entity.in_progress is False
    assert entity.installed_version == "0.9.7-rc4 build 771"


async def test_manual_update_also_rereads_the_feed(hass: HomeAssistant) -> None:
    """Asking the entity to update refreshes panel health, then the feed."""
    entity, _ = _entity(hass)
    feed = entity._offer.feed
    assert feed is not None
    order: list[str] = []
    entity.coordinator.async_request_refresh = AsyncMock(
        side_effect=lambda: order.append("health")
    )
    feed.async_refresh = AsyncMock(side_effect=lambda: order.append("feed"))  # type: ignore[method-assign]

    await entity.async_update()

    assert order == ["health", "feed"]


# --- reading the running build number ---------------------------------------


# --- coordinator and YAML ----------------------------------------------------


async def test_feed_coordinator_turns_a_bad_feed_into_a_failed_read(
    hass: HomeAssistant,
) -> None:
    """An unauthenticated feed marks the read failed rather than raising."""
    coordinator = BuildFeedCoordinator(hass, FEED_URL)

    with patch(FETCH, AsyncMock(side_effect=BuildFeedError)) as fetch:
        await coordinator.async_refresh()

    assert coordinator.last_update_success is False
    assert fetch.await_args.args[1] == FEED_URL


def _patched_setup(fetch: AsyncMock) -> Any:
    return patch.multiple(
        "custom_components.panel_assistant",
        async_register_browser_delivery=MagicMock(),
        async_register_browser_panel=AsyncMock(),
    ), patch(FETCH, fetch)


async def test_yaml_build_feed_creates_one_coordinator(hass: HomeAssistant) -> None:
    """The one YAML key stores a feed coordinator and reads the feed once."""
    assert await async_setup_component(hass, "http", {})
    config = {DOMAIN: {"build_feed": "https://x/maintainer.json"}}
    assert CONFIG_SCHEMA(config) == config
    fetch = AsyncMock(return_value=_feed_data(772))
    download = AsyncMock(return_value=APK)
    browser, feed = _patched_setup(fetch)

    with (
        browser,
        feed,
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            download,
        ),
    ):
        assert await async_setup(hass, config)
        await hass.async_block_till_done(wait_background_tasks=True)

    coordinator = hass.data[DOMAIN]["build_feed"]
    assert isinstance(coordinator, BuildFeedCoordinator)
    assert async_get_feed_coordinator(hass) is coordinator
    assert coordinator.feed_url == URL("https://x/maintainer.json")
    fetch.assert_awaited_once()
    download.assert_awaited_once()
    assert fetch.await_args.args[1] == URL("https://x/maintainer.json")
    assert coordinator.data == _feed_data(772)


async def test_yaml_invalid_build_feed_is_logged_and_ignored(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A plaintext feed URL is refused loudly and nothing is fetched."""
    assert await async_setup_component(hass, "http", {})
    fetch = AsyncMock()
    browser, feed = _patched_setup(fetch)

    with browser, feed, caplog.at_level(logging.ERROR):
        assert await async_setup(
            hass, {DOMAIN: {"build_feed": "http://x/maintainer.json"}}
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert "build_feed" not in hass.data.get(DOMAIN, {})
    assert async_get_feed_coordinator(hass) is None
    assert any(
        record.levelno == logging.ERROR and "build_feed" in record.getMessage()
        for record in caplog.records
    )
    fetch.assert_not_awaited()


@pytest.mark.parametrize("config", [{}, {DOMAIN: {}}])
async def test_no_yaml_means_no_feed(
    hass: HomeAssistant, config: dict[str, Any]
) -> None:
    """Without the key there is no coordinator and no fetch."""
    assert await async_setup_component(hass, "http", {})
    fetch = AsyncMock()
    browser, feed = _patched_setup(fetch)

    with browser, feed:
        assert await async_setup(hass, config)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert async_get_feed_coordinator(hass) is None
    fetch.assert_not_awaited()


def _setup_patches() -> Any:
    executor = SimpleNamespace(
        async_reconcile_entry=AsyncMock(),
    )
    client = "custom_components.panel_assistant.client.HaPaneldClient"
    return (
        patch(f"{client}.async_get_health", AsyncMock(return_value=_health(NAME))),
        patch(
            f"{client}.async_get_status",
            AsyncMock(
                return_value=PanelStatus(
                    warning_count=0, capability_count=0, install_capability="api"
                )
            ),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=executor),
        ),
    )


def _update_state(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    update = next(
        item
        for item in er.async_get(hass).entities.values()
        if item.config_entry_id == entry.entry_id and item.domain == "update"
    )
    return hass.states.get(update.entity_id)


async def test_stable_setup_never_reads_a_feed(hass: HomeAssistant) -> None:
    """A panel set up without YAML never fetches a feed or reads diagnostics."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: "panel.local"})
    entry.add_to_hass(hass)
    patches = _setup_patches()
    fetch = AsyncMock()

    with ExitStack() as stack:
        for context in (patch(FETCH, fetch), *patches):
            stack.enter_context(context)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        state = _update_state(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)

    fetch.assert_not_awaited()
    assert state.attributes["installed_version"] == NAME
    assert not (
        state.attributes["supported_features"] & UpdateEntityFeature.SPECIFIC_VERSION
    )


@pytest.mark.parametrize("maintenance", ["legacy-import", "retention"])
async def test_update_entity_loads_after_backup_index_maintenance_fails(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, maintenance: str
) -> None:
    """Startup continues and retains backups after an index write fails."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: "panel.local"})
    entry.add_to_hass(hass)
    old_archive = _archive(entries=2)
    seed = PanelBackupStore(hass)
    previous = await seed.async_add(
        "previous-panel", old_archive, trigger=TRIGGER_BEFORE_UPDATE
    )
    directory = Path(hass.config.path(DOMAIN, "backups"))
    loose_object = directory / "objects" / "ff" / ("f" * 64)
    loose_object.parent.mkdir(parents=True)
    loose_object.write_bytes(b"left by a previous interrupted write")
    legacy = None
    if maintenance == "legacy-import":
        legacy = _legacy(directory, entry.entry_id, "20261118T030000Z", BACKUP)
    else:
        await seed.async_mark_removed("previous-panel")
        expires_at = panel_backup.dt_util.utcnow() + timedelta(
            days=REMOVED_PANEL_DAYS + 1
        )

    write_attempts = 0
    write_data = storage.Store._async_write_data

    async def fail_index_write(store, data):
        nonlocal write_attempts
        if store.key == STORE_KEY:
            write_attempts += 1
            raise WriteError("Backup index write failed during startup")
        await write_data(store, data)

    with monkeypatch.context() as backup_fault, ExitStack() as stack:
        backup_fault.setattr(storage.Store, "_async_write_data", fail_index_write)
        if maintenance == "retention":
            backup_fault.setattr(
                panel_backup, "dt_util", SimpleNamespace(utcnow=lambda: expires_at)
            )
        for context in _setup_patches():
            stack.enter_context(context)
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _update_state(hass, entry).attributes["installed_version"] == NAME
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert write_attempts == 1
    assert loose_object.exists()
    if legacy is not None:
        assert legacy.read_bytes() == BACKUP
        assert legacy.with_name(f"{legacy.name}.json").exists()
        assert await kept_backups(hass, entry.entry_id) == []
    store = async_get_panel_backups(hass)
    assert store is not None
    rebuilt = await store.async_archive("previous-panel", previous.id)
    assert archive_entries(rebuilt) == archive_entries(old_archive)


@pytest.mark.parametrize(
    ("pa_version", "latest", "state_value"),
    [("1.0.12", 771, "off"), ("1.1.0-rc1", 772, "on")],
)
async def test_yaml_feed_reaches_the_panel_update_entity(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    pa_version: str,
    latest: int,
    state_value: str,
) -> None:
    """An old RC install cannot opt a panel into the next RC build."""
    from custom_components.panel_assistant import update_policy

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", pa_version)
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=3,
        data={CONF_ADDRESS: "panel.local"},
        options={"prerelease_panel_builds": True, "duck_players": False},
    )
    entry.add_to_hass(hass)
    patches = _setup_patches()
    fetch = AsyncMock(return_value=_feed_data(770, 771, 772))
    download = AsyncMock(return_value=APK)

    with ExitStack() as stack:
        for context in (
            patch(FETCH, fetch),
            patch(
                "custom_components.panel_assistant.feed_coordinator.async_download_build",
                download,
            ),
            *patches,
        ):
            stack.enter_context(context)
        assert await async_setup_component(
            hass, DOMAIN, {DOMAIN: {"build_feed": str(FEED_URL)}}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        state = _update_state(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)

    fetch.assert_awaited()
    download.assert_awaited_once()
    assert state.attributes["installed_version"] == "0.9.7-rc4 build 771"
    assert state.attributes["latest_version"] == f"0.9.7-rc4 build {latest}"
    assert state.state == state_value
    assert entry.options == {"duck_players": False}
    assert entry.minor_version == 4
    assert state.attributes["supported_features"] & (
        UpdateEntityFeature.SPECIFIC_VERSION
    )


@pytest.mark.parametrize("error", [BuildDownloadError, BuildFeedError])
async def test_yaml_feed_does_not_offer_an_unverified_build(
    hass: HomeAssistant, error: type[BuildFeedError]
) -> None:
    """A missing or mismatched APK makes a signed feed entry unofferable."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: "panel.local"})
    entry.add_to_hass(hass)
    fetch = AsyncMock(return_value=_feed_data(770, 771, 772))
    download = AsyncMock(side_effect=error)

    with ExitStack() as stack:
        for context in (
            patch(FETCH, fetch),
            patch(
                "custom_components.panel_assistant.feed_coordinator.async_download_build",
                download,
                create=True,
            ),
            *_setup_patches(),
        ):
            stack.enter_context(context)
        assert await async_setup_component(
            hass, DOMAIN, {DOMAIN: {"build_feed": str(FEED_URL)}}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        state = _update_state(hass, entry)
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert state.attributes["installed_version"] == "0.9.7-rc4 build 771"
    assert state.attributes["latest_version"] == state.attributes["installed_version"]
    assert state.state == "off"


async def test_feed_offer_uses_the_verified_apk_after_its_origin_disappears(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """The install uses the bytes checked for the offer, not a second fetch."""
    entity, client = _entity(hass)
    assert entity._offer.feed is not None
    entity._offer.feed._verified_apks.clear()
    fetch = AsyncMock(return_value=_feed_data(770, 771, 772))
    verified_download = AsyncMock(return_value=APK)
    with (
        patch(FETCH, fetch),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            verified_download,
        ),
    ):
        await entity._offer.feed.async_refresh()
        verified_download.side_effect = BuildDownloadError
        await entity._offer.feed.async_refresh()

    assert entity.latest_version == "0.9.7-rc4 build 772"
    delivery.download.side_effect = BuildDownloadError
    _restart_into(entity, client, 772)
    await entity.async_install(None, False)

    verified_download.assert_awaited_once()
    delivery.download.assert_not_awaited()
    client.async_stage_apk.assert_awaited_once_with(APK)
    client.async_commit_apk.assert_awaited_once()


async def test_new_unverifiable_feed_head_withdraws_the_old_offer(
    hass: HomeAssistant,
) -> None:
    """A cached older APK cannot keep an obsolete offer alive."""
    entity, _ = _entity(hass)
    assert entity.latest_version == "0.9.7-rc4 build 772"
    assert entity._offer.feed is not None
    with (
        patch(FETCH, AsyncMock(return_value=_feed_data(770, 771, 773))),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            AsyncMock(side_effect=BuildDownloadError),
        ),
    ):
        await entity._offer.feed.async_refresh()

    assert entity.latest_version == entity.installed_version


async def test_unverified_feed_head_refuses_unversioned_install(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    """The service's default target is exactly the build eligible for offer."""
    entity, client = _entity(hass)
    assert entity._offer.feed is not None
    entity._offer.feed._verified_apks.clear()
    delivery.download.side_effect = BuildDownloadError

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_unavailable")
    client.async_backup_panel.assert_not_awaited()
    delivery.download.assert_not_awaited()


# --- backup store ------------------------------------------------------------


async def test_backup_store_keeps_its_files_private_and_whole(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Objects are owner-only in an owner-only directory; no partial file remains."""
    hass.config.config_dir = str(tmp_path)

    snapshot = await async_store_panel_backup(hass, "entry-id", None, BACKUP)

    objects = tmp_path / DOMAIN / "backups" / "objects"
    files = [path for path in objects.rglob("*") if path.is_file()]
    assert len(files) == 2
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in files)
    assert stat.S_IMODE(objects.stat().st_mode) == 0o700
    assert not [p for p in objects.rglob("*") if p.name.endswith(".partial")]
    assert snapshot.version_code is None


async def test_a_backup_is_proved_readable_before_it_is_kept(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """Existence is not proof: the record says what was actually checked."""
    hass.config.config_dir = str(tmp_path)

    snapshot = await async_store_panel_backup(hass, "entry-id", 771, BACKUP)

    assert snapshot.archive_size == len(BACKUP)
    assert snapshot.archive_sha256 == hashlib.sha256(BACKUP).hexdigest()
    assert len(snapshot.entries) == 2
    assert snapshot.taken_at.endswith("Z")
    kept = await kept_backups(hass, "entry-id")
    assert kept[0][1] == archive_entries(BACKUP)


@pytest.mark.parametrize(
    ("data", "why"),
    [
        pytest.param(b"", "empty", id="empty"),
        pytest.param(b"not a zip at all", "not an archive", id="not-a-zip"),
        pytest.param(BACKUP[: len(BACKUP) // 2], "truncated", id="truncated"),
        pytest.param(_archive(manifest=False), "no manifest", id="no-manifest"),
    ],
)
async def test_an_unusable_backup_is_never_written_or_counted(
    hass: HomeAssistant, tmp_path: Path, data: bytes, why: str
) -> None:
    """A copy can fail, truncate or arrive empty while still producing a file."""
    hass.config.config_dir = str(tmp_path)

    with pytest.raises(PanelBackupInvalidError):
        await async_store_panel_backup(hass, "entry-id", 771, data)

    objects = tmp_path / DOMAIN / "backups" / "objects"
    assert not objects.exists() or not list(objects.rglob("*.*")), why
    assert await kept_backups(hass, "entry-id") == [], why


async def test_a_manifest_with_no_payload_is_still_a_backup(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """A panel with no file-backed state sends a manifest and nothing else."""
    hass.config.config_dir = str(tmp_path)

    snapshot = await async_store_panel_backup(
        hass, "entry-id", 771, _archive(entries=0)
    )

    assert len(snapshot.entries) == 1
    assert [s.id for s, _ in await kept_backups(hass, "entry-id")] == [snapshot.id]


async def test_feed_skips_unknown_and_incompatible_heads_before_download(
    hass: HomeAssistant,
) -> None:
    """An unsupported newest build cannot hide the next compatible update."""
    feed = BuildFeed(
        "maintainer",
        (
            replace(_build(775), protocol_min=None, protocol_max=None),
            replace(_build(774), protocol_min=6, protocol_max=6),
            _build(772),
        ),
    )
    entity, _ = _entity(hass, feed=feed)
    assert entity._offer.feed is not None
    entity._offer.feed._verified_apks.clear()
    download = AsyncMock(return_value=APK)
    with (
        patch(FETCH, AsyncMock(return_value=feed)),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            download,
        ),
    ):
        await entity._offer.feed.async_refresh()

    assert entity.latest_version == _build(772).label
    assert [
        call.args[2].descriptor.version_code for call in download.await_args_list
    ] == [772]


@pytest.mark.parametrize(
    ("pa_version", "opt_in", "expected_code"),
    [
        ("0.7.0", False, 772),
        ("0.7.0", True, 772),
        ("0.7.0-rc3", False, 773),
    ],
)
async def test_feed_channel_follows_loaded_pa_despite_legacy_entry_option(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    pa_version: str,
    opt_in: bool,
    expected_code: int,
) -> None:
    from custom_components.panel_assistant import update_policy

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", pa_version)
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        options={"prerelease_panel_builds": opt_in},
    )
    entry.add_to_hass(hass)
    final = replace(_build(772), version_name="0.9.10")
    rc = replace(_build(773), version_name="0.9.11-rc1")
    feed = BuildFeed("maintainer", (rc, final))
    entity, _ = _entity(hass, version="0.9.9", feed=feed)
    assert entity._offer.feed is not None
    entity._offer.feed._verified_apks.clear()
    with (
        patch(FETCH, AsyncMock(return_value=feed)),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            AsyncMock(return_value=APK),
        ),
    ):
        await entity._offer.feed.async_refresh()
    assert entity.latest_version == feed.find(expected_code, PACKAGE_ID).label


async def test_prerelease_channel_includes_newer_final_promotion(
    hass: HomeAssistant,
) -> None:
    final = replace(_build(772), version_name="0.9.7")
    feed = BuildFeed("maintainer", (final,))
    entity, _ = _entity(hass, feed=feed)
    assert entity.latest_version == final.label
    assert entity.version_is_newer("0.9.7", "0.9.7-rc4")


async def test_shared_feed_keeps_both_channels_for_the_app(
    hass: HomeAssistant,
) -> None:
    builds = tuple(
        replace(_build(code), version_name=name)
        for code, name in ((773, "0.9.11-rc1"), (772, "0.9.10"))
    )
    coordinator = BuildFeedCoordinator(hass, FEED_URL)
    download = AsyncMock(return_value=APK)
    with (
        patch(FETCH, AsyncMock(return_value=BuildFeed("maintainer", builds))),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            download,
        ),
    ):
        await coordinator.async_refresh()
    stable = coordinator.verified_newest(PACKAGE_ID, allow_prerelease=False)
    testing = coordinator.verified_newest(PACKAGE_ID, allow_prerelease=True)
    assert stable is not None and stable.version_code == 772
    assert testing is not None and testing.version_code == 773
    # Each exact byte hash is fetched once.
    assert download.await_count == 2


async def test_feed_coordinator_verifies_the_highest_code_of_a_renumbered_line(
    hass: HomeAssistant,
) -> None:
    renumbered = replace(_build(1168, PACKAGE_ID), version_name="1.0.0-rc1")
    renamed = replace(_build(1199, PACKAGE_ID), version_name="0.9.11-rc1")
    coordinator = BuildFeedCoordinator(hass, FEED_URL)
    download = AsyncMock(return_value=APK)
    with (
        patch(
            FETCH,
            AsyncMock(return_value=BuildFeed("maintainer", (renumbered, renamed))),
        ),
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            download,
        ),
    ):
        await coordinator.async_refresh()
    assert coordinator.verified_newest(PACKAGE_ID, allow_prerelease=True) == renamed
    assert [
        call.args[2].descriptor.version_code for call in download.await_args_list
    ] == [1199]


@pytest.mark.parametrize(
    ("candidate_version", "candidate_code", "minimum", "maximum", "pa_version"),
    [
        ("1.1.0", 773, None, None, "0.7.0-rc3"),
        ("1.1.0", 773, 6, 6, "0.7.0-rc3"),
        ("1.1.0-rc1", 773, 5, 5, "0.7.0"),
        ("1.0.0", 770, 5, 5, "0.7.0-rc3"),
        ("1.1.0", 770, 5, 5, "0.7.0-rc3"),
    ],
    ids=[
        "unknown",
        "incompatible",
        "stable-channel",
        "older-code",
        "newer-name-older-code",
    ],
)
async def test_explicit_feed_install_refuses_unadmitted_candidate_before_backup(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    candidate_version: str,
    candidate_code: int,
    minimum: int | None,
    maximum: int | None,
    pa_version: str,
) -> None:
    from custom_components.panel_assistant import update_policy

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", pa_version)
    candidate = replace(
        _build(candidate_code),
        version_name=candidate_version,
        protocol_min=minimum,
        protocol_max=maximum,
    )
    record = AsyncMock()
    monkeypatch.setattr(panel_update, "async_record_update_failure", record)
    entity, client = _entity(
        hass, version="1.0.0", feed=BuildFeed("maintainer", (candidate,))
    )
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(str(candidate_code), False)
    assert caught.value.translation_key == "update_unavailable"
    # A build the owner may not install is refused, not reported as a failure.
    record.assert_not_awaited()
    client.async_backup_panel.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()
    client.async_commit_apk.assert_not_awaited()
    delivery.download.assert_not_awaited()


async def test_changed_running_pa_policy_discards_staged_prerelease_before_commit(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.panel_assistant import update_policy

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0-rc3")
    entity, client = _entity(hass)

    async def stage(_apk: bytes) -> StagedApk:
        monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0")
        return _preview()

    client.async_stage_apk.side_effect = stage
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    assert caught.value.translation_key == "update_unavailable"
    client.async_discard_apk.assert_awaited_once_with("tok-1")
    client.async_commit_apk.assert_not_awaited()


async def test_post_one_release_uses_native_version_code_without_feed_diagnostics(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
) -> None:
    """A newer version label cannot permit a lower Android build number."""
    candidate = replace(
        feed_release_artifact(replace(_build(772), version_name="1.1.0")),
        tag="v1.1.0",
    )
    entity, client = _entity(
        hass, version="1.0.0", with_feed=False, installed_code=None
    )
    snapshot = entity.coordinator.data
    entity.coordinator.data = replace(
        snapshot,
        health=replace(snapshot.health, version_code=800),
    )
    entity._offer.release = StableReleaseCoordinator(hass)
    entity._offer.release._candidates[candidate.tag, PACKAGE_ID] = candidate
    assert entity._offer.release.candidates_for(PACKAGE_ID) == (candidate,)
    assert entity.latest_version == entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    assert caught.value.translation_key == "update_unavailable"
    client.async_backup_panel.assert_not_awaited()
    client.async_stage_apk.assert_not_awaited()
    delivery.download.assert_not_awaited()

    entity.coordinator.data = replace(
        snapshot,
        health=replace(snapshot.health, version_code=771),
    )
    assert entity.latest_version == "1.1.0"


_STAGED_ATTEMPT_ID = "d724ba94-07f1-4369-b519-19010b2b0f86"


def _refuse_committed_install(
    client: SimpleNamespace, reason: str, *, attempt_id: str | None = _STAGED_ATTEMPT_ID
) -> None:
    """The panel takes the commit, then finishes the install by refusing it."""
    client.async_commit_apk.return_value = attempt_id
    client.async_get_panel_install_status = AsyncMock(
        return_value=PanelInstallStatus(
            running=False,
            component="APK",
            message=f"refused ({reason})",
            attempt_id=attempt_id,
        )
    )


def _authorized_adb(
    entity: HaPaneldUpdateEntity,
    client: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    *,
    sdk: int = 30,
) -> AsyncMock:
    """An authorized ADB peer for this panel; returns the ADB install call."""
    client.address = normalize_address("192.168.1.10")
    pinned = PinnedPanelTarget(client.address, client.address)
    credential = SimpleNamespace(signer=object(), generation_id="held-key")
    probe = InstallTargetProbe(
        state=InstallTargetState.INSTALLED,
        serial="serial-a",
        model="model-a",
        primary_abi="arm64-v8a",
        android_sdk=sdk,
    )
    monkeypatch.setattr(
        update_route,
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
    monkeypatch.setattr(
        update_route, "async_probe_install_target", AsyncMock(return_value=probe)
    )
    preflight = AsyncMock(
        return_value=SimpleNamespace(target_installed=True, root_mode="rootless")
    )
    monkeypatch.setattr(update_route, "async_preflight_install", preflight)
    monkeypatch.setattr(update_staging, "async_preflight_install", preflight)
    monkeypatch.setattr(
        update_staging,
        "async_launch_installed_app",
        AsyncMock(return_value=adb_protocol.LaunchOutcome.STARTED),
    )
    pinned_client = SimpleNamespace(
        async_get_health=AsyncMock(return_value=entity.coordinator.data.health)
    )
    monkeypatch.setattr(install_network, "HaPaneldClient", lambda *_args: pinned_client)

    async def install(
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
        assert await hass_read(path) == APK
        _restart_into(entity, client, 772)
        return InstallOutcome.INSTALLED

    async def hass_read(path: Path) -> bytes:
        return await entity.hass.async_add_executor_job(path.read_bytes)

    adb_install = AsyncMock(side_effect=install)
    monkeypatch.setattr(update_staging, "async_update_installed_apk", adb_install)
    return adb_install


async def test_a_refused_install_fails_at_once_with_the_panel_refusal(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal is reported at once, not waited out as an unfinished install."""
    entity, client = _entity(hass)
    _refuse_committed_install(
        client, "candidate cannot speak to the running Panel Assistant"
    )
    adb_install = _authorized_adb(entity, client, monkeypatch)
    record = AsyncMock()
    monkeypatch.setattr(panel_update, "async_record_update_failure", record)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_refused_by_panel")
    assert error.value.translation_placeholders == {
        "panel": entity._panel_name(),
        "reason": "candidate cannot speak to the running Panel Assistant",
    }
    # The failure Repair records the panel's own reason, not a generic refusal.
    assert str(record.await_args.args[4]).endswith(
        "refused the update: candidate cannot speak to the running Panel Assistant"
    )
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    entity.coordinator.async_request_refresh.assert_awaited_once()
    adb_install.assert_not_awaited()


async def test_a_refused_older_build_is_never_forced_over_adb(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a higher build crosses; the panel's refusal of an older one stands."""
    entity, client = _entity(hass)
    _refuse_committed_install(client, "panel-app downgrades are not permitted")
    adb_install = _authorized_adb(entity, client, monkeypatch)

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install("770", False)

    _assert_translated(error.value, "update_refused_by_panel")
    assert error.value.translation_placeholders["reason"] == (
        "panel-app downgrades are not permitted"
    )
    adb_install.assert_not_awaited()


@pytest.mark.parametrize(
    "attempt_id",
    [
        pytest.param(_STAGED_ATTEMPT_ID, id="correlated"),
        pytest.param(None, id="legacy"),
    ],
)
async def test_a_panel_refusing_a_higher_build_as_a_downgrade_is_crossed_over_adb(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    attempt_id: str | None,
) -> None:
    """vc1246 (1.0.0-rc1) refused 1391 (1.0.0-preview1); Android orders by build."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "192.168.1.10"},
    )
    entry.add_to_hass(hass)
    entity, client = _entity(hass)
    _refuse_committed_install(
        client, "panel-app downgrades are not permitted", attempt_id=attempt_id
    )
    adb_install = _authorized_adb(entity, client, monkeypatch)
    install = adb_install.side_effect

    async def check_staged_receipt_then_install(
        *args: Any, **kwargs: Any
    ) -> InstallOutcome:
        # The staged admission still gates Finish Setup when it could not be
        # correlated to a refusal. This runs before the ADB admission callback.
        assert await async_setup_update_pending(hass, entry.entry_id) is (
            attempt_id is None
        )
        return await install(*args, **kwargs)

    adb_install.side_effect = check_staged_receipt_then_install
    await entity.async_install(None, False)

    assert not await async_setup_update_pending(hass, entry.entry_id)
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    adb_install.assert_awaited_once()
    assert adb_install.await_args.args[2].version_code == 772
    assert entity.installed_version == "0.9.7-rc4 build 772"
    assert entity.in_progress is False


async def test_a_downgrade_refusal_without_an_adb_route_is_still_reported(
    hass: HomeAssistant, delivery: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity, client = _entity(hass)
    _refuse_committed_install(client, "panel-app downgrades are not permitted")
    adb_install = _authorized_adb(entity, client, monkeypatch)
    monkeypatch.setattr(
        update_route,
        "async_probe_install_target",
        AsyncMock(
            return_value=InstallTargetProbe(state=InstallTargetState.ADB_UNREACHABLE)
        ),
    )

    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, False)

    _assert_translated(error.value, "update_refused_by_panel")
    assert error.value.translation_placeholders["reason"] == (
        "panel-app downgrades are not permitted"
    )
    adb_install.assert_not_awaited()


@pytest.mark.parametrize(
    "reason",
    [
        (
            "update not installed: cancelled on the panel or refused by its package "
            "verifier (verifier detail)"
        ),
        "update not confirmed on the panel in time",
        "install failed: insufficient storage (no space)",
        "install blocked on the panel (verifier policy)",
        "install failed (incompatible package)",
        "update not installed: cancelled (panel-app downgrades are not permitted)",
    ],
)
async def test_finished_staged_failure_preserves_the_panel_reason(
    hass: HomeAssistant,
    delivery: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    """A finished failure ends once, without an ADB retry or a generic Repair."""
    MockConfigEntry(domain=DOMAIN, entry_id="entry-id", title="Test panel").add_to_hass(
        hass
    )
    entity, client = _entity(hass, package=PACKAGE_ID)
    client.async_commit_apk.return_value = _STAGED_ATTEMPT_ID
    client.async_get_panel_install_status.return_value = PanelInstallStatus(
        running=False, component="APK", message=reason, attempt_id=_STAGED_ATTEMPT_ID
    )
    adb_install = _authorized_adb(entity, client, monkeypatch)
    record = AsyncMock()
    monkeypatch.setattr(panel_update, "async_record_update_failure", record)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_install(None, False)
    assert caught.value.translation_key == "update_refused_by_panel"
    assert caught.value.translation_placeholders == {
        "panel": entity._panel_name(),
        "reason": reason,
    }
    assert reason in str(record.await_args.args[4])
    client.async_get_panel_install_status.assert_awaited_once()
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    adb_install.assert_not_awaited()
    assert entity.in_progress is False
