"""Observable outcomes of the authorized ADB update route."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

import pytest
from adb_shell.exceptions import DeviceAuthError
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import storage
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from yarl import URL

from custom_components.panel_assistant import (
    adb_credentials,
    device_setup,
    install_network,
    local_adb,
    provisioning,
    update_progress,
    update_route,
    update_staging,
)
from custom_components.panel_assistant.adb_credentials import (
    AdbCredentialError,
    AdbCredentialMissingError,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
    LaunchOutcome,
)
from custom_components.panel_assistant.app_identity import (
    LAUNCH_COMPONENTS,
    PACKAGE_ID,
)
from custom_components.panel_assistant.build_feed import BuildFeed, FeedBuild
from custom_components.panel_assistant.client import (
    PanelHealth,
    PanelInstallStatus,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    HaPaneldError,
    UpdateApprovalRequiredError,
    UpdateBusyError,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_DEVICE_SETUP_OWED,
    CONF_SESSION_WRITES,
    DOMAIN,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_issues import (
    async_clear_adb_authorization,
)
from custom_components.panel_assistant.failure_store import async_setup_update_pending
from custom_components.panel_assistant.feed_coordinator import BuildFeedCoordinator
from custom_components.panel_assistant.install_network import (
    PinnedPanelTarget,
    async_pin_install_target,
)
from custom_components.panel_assistant.issue_ids import (
    adb_authorization_issue_id,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_apk_submission,
)
from custom_components.panel_assistant.runtime import PanelSnapshot
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import (
    PanelUpdateCoordinator,
    PanelUpdateSnapshot,
)
from tests.loop_io_guard import LoopIoGuard
from tests.test_device_setup_repair import _open_repair
from tests.test_failure_repair_flow import repairs_ready  # noqa: F401
from tests.test_repair_links import assert_repair_links

from .config_flow_helpers import CURRENT_FORMAT
from .patch_bindings import set_everywhere


def _backup() -> bytes:
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("manifest.json", '{"discovery_id":"panel-a"}')
        archive.writestr("settings.json", "{}")
    return data.getvalue()


def _health(
    *,
    panel_id: str = "panel-a",
    package: str = PACKAGE_ID,
    discovery_id: str | None = None,
) -> PanelHealth:
    return PanelHealth(
        version="0.9.7-rc4",
        version_code=771,
        panel_id=panel_id,
        build="1000",
        config_hash="1a2b3c4d",
        package=package,
        discovery_id=discovery_id,
        protocol=(5, 5),
    )


@pytest.fixture
async def route(hass: HomeAssistant, tmp_path, monkeypatch: pytest.MonkeyPatch):
    """A signed feed and a reachable, authorized panel without an on-panel route."""
    hass.config.config_dir = str(tmp_path)
    apk = b"signed-apk"
    address = normalize_address("192.168.1.10")
    client = SimpleNamespace(
        address=address,
        address_revision=0,
        async_backup_panel=AsyncMock(return_value=_backup()),
        async_get_panel_install_status=AsyncMock(
            return_value=PanelInstallStatus(running=False, component="")
        ),
        async_stage_apk=AsyncMock(),
        async_commit_apk=AsyncMock(),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    coordinator.data = PanelSnapshot(
        health=_health(),
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="none"
        ),
        status_error=None,
    )
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[method-assign]
    updates = PanelUpdateCoordinator(hass, client)  # type: ignore[arg-type]
    updates.data = PanelUpdateSnapshot(operation=None, error=None)
    build = FeedBuild(
        version_code=772,
        version_name="0.9.7-rc4",
        apk_url=URL("https://feed.example/apks/update.apk"),
        apk_sha256=hashlib.sha256(apk).hexdigest(),
        apk_size=len(apk),
        commit="0" * 40,
        database_compatibility="hapaneld-db:v1:ha-paneld.db:11:14",
        min_sdk=26,
        package_id=PACKAGE_ID,
        launch_component=LAUNCH_COMPONENTS[PACKAGE_ID][0],
        published="2026-09-11T10:00:00Z",
        protocol_min=5,
        protocol_max=5,
    )
    feed = BuildFeedCoordinator(hass, URL("https://feed.example/maintainer.json"))
    feed.data = BuildFeed(channel="maintainer", builds=(build,))
    feed.last_update_success = True
    feed._verified_apks[build.apk_sha256] = apk
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: address.stored_value},
        **CURRENT_FORMAT,
    )
    entry.add_to_hass(hass)
    entity = HaPaneldUpdateEntity(entry.entry_id, coordinator, updates, feed)
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()
    entity._installed_code = 771

    pinned = PinnedPanelTarget(address, address)
    credential = SimpleNamespace(signer=object(), generation_id="credential-a")
    probe = InstallTargetProbe(
        state=InstallTargetState.INSTALLED,
        serial="serial-a",
        model="model-a",
        primary_abi="arm64-v8a",
        android_sdk=30,
    )
    pinned_health = AsyncMock(return_value=_health())
    get_credential = AsyncMock(return_value=credential)
    pin = AsyncMock(return_value=pinned)
    revalidate = AsyncMock(return_value=pinned)
    probe_target = AsyncMock(return_value=probe)
    preflight = AsyncMock(
        return_value=SimpleNamespace(target_installed=True, root_mode="rootless")
    )
    adb_install = AsyncMock(return_value=InstallOutcome.INSTALLED)
    launch = AsyncMock(return_value=LaunchOutcome.STARTED)
    monkeypatch.setattr(
        update_staging, "async_get_clientsession", lambda _hass: object()
    )
    monkeypatch.setattr(
        install_network,
        "HaPaneldClient",
        lambda *_args: SimpleNamespace(async_get_health=pinned_health),
    )
    monkeypatch.setattr(
        update_route, "async_get_durable_adb_credential", get_credential
    )
    monkeypatch.setattr(
        update_staging, "async_get_durable_adb_credential", get_credential
    )
    set_everywhere(monkeypatch, install_network, "async_pin_install_target", pin)
    monkeypatch.setattr(update_route, "async_revalidate_install_target", revalidate)
    monkeypatch.setattr(update_route, "async_probe_install_target", probe_target)
    monkeypatch.setattr(update_route, "async_preflight_install", preflight)
    monkeypatch.setattr(update_staging, "async_preflight_install", preflight)
    monkeypatch.setattr(update_staging, "async_update_installed_apk", adb_install)
    monkeypatch.setattr(update_staging, "async_launch_installed_app", launch)
    yield SimpleNamespace(
        entity=entity,
        entry=entry,
        client=client,
        pinned_health=pinned_health,
        get_credential=get_credential,
        pin=pin,
        revalidate=revalidate,
        probe_target=probe_target,
        preflight=preflight,
        adb_install=adb_install,
        launch=launch,
        credential=credential,
        pinned=pinned,
        probe=probe,
    )

    entity._cancel_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def _adb_update_with_owed_setup(
    hass: HomeAssistant, route: SimpleNamespace
) -> PanelHealth:
    entry = route.entry
    coordinator = route.entity.coordinator
    did = "a" * 64
    health = replace(coordinator.data.health, discovery_id=did, setup_complete=True)
    hass.config_entries.async_update_entry(
        entry,
        unique_id=did,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    coordinator.data = replace(coordinator.data, health=health)
    route.pinned_health.return_value = health
    return health


async def _dismiss_adb_update_report(
    hass: HomeAssistant, client: Any, entry: MockConfigEntry
) -> None:
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    menu = await response.json()
    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await client.post(url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await client.post(url, json={})
    assert (await response.json())["type"] == "create_entry"
    assert registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.usefixtures("repairs_ready")
@pytest.mark.parametrize(
    ("refused", "prior_build", "update_error", "setup_error"),
    [
        pytest.param(
            True, None, "update_rejected", "panel_connection_unavailable", id="refused"
        ),
        pytest.param(
            False, None, "update_not_complete", "panel_update_pending", id="result_lost"
        ),
        pytest.param(
            True, 772, "update_rejected", "panel_update_pending", id="prior_same_build"
        ),
        pytest.param(
            True, 773, "update_rejected", "panel_update_pending", id="prior_other_build"
        ),
    ],
)
async def test_adb_update_result_fences_only_unresolved_builds_in_finish_setup(
    hass: HomeAssistant,
    hass_client: Any,
    route: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    refused: bool,
    prior_build: int | None,
    update_error: str,
    setup_error: str,
) -> None:
    """A definite refusal only withdraws this attempt's admitted APK."""
    entry = route.entry
    coordinator = route.entity.coordinator
    health = _adb_update_with_owed_setup(hass, route)
    if prior_build is not None:
        prior = ReleaseArtifact(
            f"build-{prior_build}",
            health.version,
            "panel.apk",
            "https://example.test/previous.apk",
            "0" * 64,
        )
        await async_record_apk_submission(
            hass, entry.entry_id, f"{health.version} build {prior_build}", prior
        )

    async def complete_adb_attempt(*args, before_install, before_stage):
        before_stage()
        await before_install()
        assert await async_setup_update_pending(hass, entry.entry_id, health)
        if refused:
            return InstallOutcome.REFUSED
        raise InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)

    route.adb_install.side_effect = complete_adb_attempt
    with pytest.raises(HomeAssistantError) as rejected:
        await route.entity.async_install(None, False)
    assert rejected.value.translation_key == update_error
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_INSTALL

    client = await hass_client()
    await _dismiss_adb_update_report(hass, client, entry)

    monkeypatch.setattr(coordinator, "async_refresh", AsyncMock())
    target = AsyncMock(
        side_effect=InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
    )
    monkeypatch.setattr(local_adb, "async_target", target)
    setup_issue = device_setup.device_setup_issue_id(entry.entry_id)
    device_setup.async_raise_issue(hass, entry)
    if setup_error == "panel_update_pending":
        # An APK is still unverified, so clearing the report confirmed
        # nothing: Finish setting up waits, and the install's pass is fenced.
        assert CONF_DEVICE_SETUP_AWAITS in entry.data
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
        monkeypatch.setattr(device_setup, "SETUP_ATTEMPTS", 1)
        tries = len(device_setup.recent_tries(entry.entry_id))
        device_setup.async_start(hass, entry)
        await hass.async_block_till_done(wait_background_tasks=True)
        # The awaited update's Repair keeps the pass: it makes no try.
        assert len(device_setup.recent_tries(entry.entry_id)) == tries
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
    else:
        url = await _open_repair(client, setup_issue)
        response = await client.post(url, json={})
        assert response.status == 200
        assert (await response.json())["errors"] == {"base": setup_error}
    assert target.await_count == (0 if setup_error == "panel_update_pending" else 1)
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_INSTALL
    if prior_build is not None:
        prior_installed = replace(health, version_code=prior_build)
        assert not await async_setup_update_pending(
            hass, entry.entry_id, prior_installed
        )


@pytest.mark.usefixtures("repairs_ready")
async def test_adb_refusal_preserves_earlier_same_build_after_concurrent_dismissal(
    hass: HomeAssistant,
    hass_client: Any,
    route: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clearing a report during new admission keeps earlier ambiguous custody."""
    entry = route.entry
    health = _adb_update_with_owed_setup(hass, route)

    async def lost_result(*args, before_install, before_stage):
        before_stage()
        await before_install()
        raise InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)

    route.adb_install.side_effect = lost_result
    with pytest.raises(HomeAssistantError) as ambiguous:
        await route.entity.async_install(None, False)
    assert ambiguous.value.translation_key == "update_not_complete"
    assert await async_setup_update_pending(hass, entry.entry_id, health)

    admitted, resume = asyncio.Event(), asyncio.Event()

    async def refused_attempt(*args, before_install, before_stage):
        before_stage()
        await before_install()
        admitted.set()
        await resume.wait()
        return InstallOutcome.REFUSED

    route.adb_install.side_effect = refused_attempt
    client = await hass_client()
    install = asyncio.create_task(route.entity.async_install(None, False))
    setup_issue = device_setup.device_setup_issue_id(entry.entry_id)
    try:
        await asyncio.wait_for(admitted.wait(), 5)
        await _dismiss_adb_update_report(hass, client, entry)
        # Dismissed while the new APK is admitted: that confirms nothing, so
        # Finish setting up stays hidden.
        device_setup.async_raise_issue(hass, entry)
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
    finally:
        resume.set()
        with pytest.raises(HomeAssistantError) as refused:
            await install
    assert refused.value.translation_key == "update_rejected"

    # The refusal withdraws only its own APK: the earlier ambiguous one of
    # the same build still fences the pass.
    assert await async_setup_update_pending(hass, entry.entry_id, health)
    monkeypatch.setattr(route.entity.coordinator, "async_refresh", AsyncMock())
    target = AsyncMock(
        side_effect=InstallAdbError(InstallAdbErrorCode.TARGET_UNREACHABLE)
    )
    monkeypatch.setattr(local_adb, "async_target", target)
    monkeypatch.setattr(device_setup, "SETUP_ATTEMPTS", 1)
    tries = len(device_setup.recent_tries(entry.entry_id))
    device_setup.async_start(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    # The awaited update's Repair keeps the pass: it makes no try.
    assert len(device_setup.recent_tries(entry.entry_id)) == tries
    target.assert_not_awaited()
    assert ir.async_get(hass).async_get_issue(DOMAIN, setup_issue) is None
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_INSTALL


@pytest.mark.parametrize("mismatch", ["panel_id", "package"])
async def test_pinned_http_peer_mismatch_withholds_offer_and_install(
    route: SimpleNamespace, mismatch: str
) -> None:
    """A pinned address must still answer as the configured panel and app."""
    other = {mismatch: "different-panel" if mismatch == "panel_id" else "other.app"}
    route.pinned_health.return_value = _health(**other)

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    route.client.async_backup_panel.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    route.adb_install.assert_not_awaited()


async def test_pinned_peer_with_same_model_but_other_identity_gets_no_update(
    route: SimpleNamespace, hass: HomeAssistant
) -> None:
    """An address reassigned to a similar panel cannot admit an ADB update."""
    hass.config_entries.async_update_entry(route.entry, unique_id="a" * 64)
    route.pinned_health.return_value = _health(discovery_id="b" * 64)

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    route.probe_target.assert_not_awaited()
    route.adb_install.assert_not_awaited()


async def test_changed_health_identity_invalidates_cached_adb_offer(
    route: SimpleNamespace, hass: HomeAssistant
) -> None:
    hass.config_entries.async_update_entry(route.entry, unique_id="a" * 64)
    route.entity.coordinator.data = replace(
        route.entity.coordinator.data, health=_health(discovery_id="a" * 64)
    )
    route.pinned_health.return_value = _health(discovery_id="a" * 64)
    await route.entity._async_refresh_route()
    assert route.entity.latest_version == "0.9.7-rc4 build 772"

    route.entity.coordinator.data = replace(
        route.entity.coordinator.data, health=_health(discovery_id="b" * 64)
    )
    assert route.entity.latest_version == route.entity.installed_version
    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    route.preflight.assert_awaited_once()
    route.adb_install.assert_not_awaited()


async def test_an_identity_mismatch_refuses_the_adb_update(
    route: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device answering at the address but not as this panel gets no app."""
    deliver = AsyncMock()
    monkeypatch.setattr(route.entity._delivery, "async_deliver_adb", deliver)
    route.entity.coordinator.identity_mismatch = True

    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    deliver.assert_not_awaited()


async def test_a_route_answer_for_a_changed_panel_is_not_adopted(
    route: SimpleNamespace,
) -> None:
    """A route resolved for the panel as it was says nothing about it now."""
    entity = route.entity

    async def stale_answer() -> tuple[str, object, object]:
        entity.coordinator.data = replace(
            entity.coordinator.data, health=replace(_health(), build="1001")
        )
        return update_route.ROUTE_ADB, None, None

    entity._async_install_route = stale_answer

    await entity._async_refresh_route()

    assert "update_unavailable_reason" not in (entity.extra_state_attributes or {})


@pytest.mark.parametrize(
    "address",
    ["100.127.77.20", "100.127.77.20:8888", "[2001:db8:77::20]"],
    ids=["cgnat", "cgnat_port_8888", "global_ipv6"],
)
async def test_panel_added_outside_install_range_is_never_an_adb_target(
    route: SimpleNamespace,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    address: str,
) -> None:
    """A running panel added at any address is updated only by its own route."""
    hass.config_entries.async_update_entry(route.entry, unique_id="a" * 64)
    route.client.address = normalize_address(address)
    route.entity.coordinator.data = replace(
        route.entity.coordinator.data, health=_health(discovery_id="a" * 64)
    )
    route.pinned_health.return_value = _health(discovery_id="a" * 64)
    # The installer's own address rule, not the fixture's stand-in, decides.
    set_everywhere(monkeypatch, install_network, "async_pin_install_target", route.pin)
    route.pin.side_effect = async_pin_install_target

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    route.pin.assert_awaited()
    route.pinned_health.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    route.preflight.assert_not_awaited()
    route.client.async_backup_panel.assert_not_awaited()
    route.adb_install.assert_not_awaited()
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, adb_authorization_issue_id("entry-id")
        )
        is None
    )


def _durable_store_writes() -> Any:
    """Undo the HA pytest fixture's Store write mock to exercise the file path."""
    if hasattr(storage.Store, "_write_data"):

        async def write_data(store: storage.Store, data: dict[str, object]) -> None:
            await store.hass.async_add_executor_job(store._write_data, data)

        return patch.object(storage.Store, "_async_write_data", write_data)

    # Core 2026.11 moved file writes into _FileStoreIO, which the fixture swaps
    # for a dictionary-backed subclass that keeps the real _write.
    async def write(io: Any, mode: str, json_data: str | bytes) -> None:
        await io._hass.async_add_executor_job(io._write, mode, json_data)

    return patch.object(storage._FileStoreIO, "async_write", write)


async def test_existing_keyless_shelly_offers_and_installs_from_ha(
    route: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    """An existing entry can use open ADB without prior HA key provisioning."""

    monkeypatch.setattr(
        update_route,
        "async_get_adb_credential",
        adb_credentials.async_get_adb_credential,
    )
    monkeypatch.setattr(
        update_route,
        "async_get_durable_adb_credential",
        adb_credentials.async_get_durable_adb_credential,
    )
    deliver = AsyncMock()
    monkeypatch.setattr(route.entity._delivery, "async_deliver_adb", deliver)
    key_path = Path(hass.config.path(".storage/panel_assistant.adb_key"))
    await hass.async_add_executor_job(
        lambda: key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    )
    assert not await hass.async_add_executor_job(key_path.exists)

    hass.config_entries.async_update_entry(
        route.entry, title="Kitchen display", data={CONF_ADDRESS: "192.168.1.10"}
    )
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNREACHABLE
    )
    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    assert not await hass.async_add_executor_job(key_path.exists)
    route.probe_target.return_value = route.probe
    route.probe_target.reset_mock()
    with _durable_store_writes():
        route.entity._handle_coordinator_update()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert route.entity.latest_version == "0.9.7-rc4 build 772"
    await route.entity.async_install(None, False)

    assert await hass.async_add_executor_job(key_path.exists)
    assert (await adb_credentials.async_get_durable_adb_credential(hass)).generation_id
    assert route.probe_target.await_args_list[0].args == (route.pinned.pinned,)
    deliver.assert_awaited_once()
    route.client.async_stage_apk.assert_not_awaited()


@pytest.mark.parametrize("capability", ["api", None])
async def test_an_app_on_an_older_protocol_is_updated_over_adb(
    route: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capability: str | None,
    hass: HomeAssistant,
) -> None:
    """It can install for itself only with a session's policy, which it never gets.

    So its own install route, whatever its status reports, is passed over for
    the authorized ADB route.
    """
    hass.config_entries.async_update_entry(
        route.entry, data={CONF_ADDRESS: "192.168.1.10"}
    )
    coordinator = route.entity.coordinator
    coordinator.data = PanelSnapshot(
        health=replace(_health(), protocol=None),
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability=capability
        ),
        status_error=None,
    )
    route.client.async_discard_apk = AsyncMock()
    deliver = AsyncMock()
    monkeypatch.setattr(route.entity._delivery, "async_deliver_adb", deliver)

    await route.entity._async_refresh_route()
    await route.entity.async_install(None, False)

    deliver.assert_awaited_once()
    route.client.async_stage_apk.assert_not_awaited()


@pytest.mark.parametrize("stored_key", [False, True])
async def test_existing_protected_panel_requires_explicit_authorization(
    route: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
    stored_key: bool,
) -> None:
    """Background refresh and install admission never prompt a protected panel."""
    entry = route.entry
    hass.config_entries.async_update_entry(
        entry, title="Kitchen display", data={CONF_ADDRESS: "192.168.1.10"}
    )
    if not stored_key:
        route.get_credential.side_effect = AdbCredentialMissingError()
    prompts: list[object] = []

    async def reject_untrusted_key(**kwargs: object) -> bool:
        if not kwargs["rsa_keys"]:
            raise DeviceAuthError("No key available")
        # A protected peer rejected the signature, including a global HA key
        # trusted by another panel. adb-shell calls this before offering a key.
        if callback := kwargs.get("auth_callback"):
            callback(device)
        prompts.append(kwargs["rsa_keys"])
        raise DeviceAuthError("Waiting for physical approval")

    device = SimpleNamespace(connect=reject_untrusted_key, close=AsyncMock())
    monkeypatch.setattr(provisioning, "AdbDeviceAsync", lambda *_a, **_kw: device)
    monkeypatch.setattr(
        update_route,
        "async_probe_install_target",
        provisioning.async_probe_install_target,
    )
    create_credential = AsyncMock()
    monkeypatch.setattr(
        update_route, "async_get_adb_credential", create_credential, raising=False
    )

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, adb_authorization_issue_id(entry.entry_id)
    )
    assert issue is not None
    assert issue.translation_placeholders == {
        "panel": "Kitchen display",
        "approval_url": issue.learn_more_url,
        "learn_more_url": issue.learn_more_url,
    }
    assert_repair_links(issue)
    assert issue.data == {"entry_id": entry.entry_id}
    # A missing ADB authorization is a problem for the owner, never a bridge waiting.
    assert "Allow updates on Kitchen display" in (
        route.entity.extra_state_attributes.get("update_unavailable_reason") or ""
    )
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)
    assert caught.value.translation_key == "adb_authorization_required"
    assert "Kitchen display" in str(caught.value)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, adb_authorization_issue_id(entry.entry_id)
        )
        is None
    )
    failure = ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id("update:entry-id")
    )
    assert failure is not None
    assert failure.translation_key == "installer_failure_adb_authorization"
    assert failure.data["entry_id"] == entry.entry_id
    events = await async_failure_events(hass, panel_failure_issue_id("update:entry-id"))
    assert events[-1]["reason"] == str(caught.value)
    assert events[-1]["target_version"] == "0.9.7-rc4 build 772"
    async_clear_adb_authorization(hass, entry.entry_id)
    await route.entity._async_refresh_route()
    repeated = ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id("update:entry-id")
    )
    assert repeated is not None
    assert repeated.translation_key == "installer_failure_adb_authorization"
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, adb_authorization_issue_id(entry.entry_id)
        )
        is None
    )
    assert prompts == []
    create_credential.assert_not_awaited()
    route.client.async_backup_panel.assert_not_awaited()
    route.adb_install.assert_not_awaited()


async def test_corrupt_adb_store_does_not_gain_an_update_route(
    route: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    route.get_credential.side_effect = AdbCredentialError()
    create_credential = AsyncMock(side_effect=AdbCredentialError())
    monkeypatch.setattr(update_route, "async_get_adb_credential", create_credential)

    await route.entity._async_refresh_route()

    assert route.entity.latest_version == route.entity.installed_version
    create_credential.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    route.preflight.assert_not_awaited()
    route.adb_install.assert_not_awaited()


@pytest.mark.parametrize(
    "state",
    [InstallTargetState.INCOMPATIBLE, InstallTargetState.ADB_UNAUTHORIZED],
)
async def test_adb_probe_refusal_withholds_offer_and_install(
    route: SimpleNamespace, state: InstallTargetState
) -> None:
    route.probe_target.return_value = InstallTargetProbe(
        state=state,
        serial="serial-a",
        model="model-a",
        primary_abi="arm64-v8a",
        android_sdk=30,
    )

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == (
        "adb_authorization_required"
        if state is InstallTargetState.ADB_UNAUTHORIZED
        else "update_unavailable"
    )
    route.client.async_backup_panel.assert_not_awaited()
    route.preflight.assert_not_awaited()
    route.adb_install.assert_not_awaited()


async def test_installed_app_preflight_refusal_withholds_offer_and_install(
    route: SimpleNamespace,
) -> None:
    route.preflight.return_value = SimpleNamespace(
        target_installed=False, root_mode="rootless"
    )

    await route.entity._async_refresh_route()
    assert route.entity.latest_version == route.entity.installed_version
    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    route.client.async_backup_panel.assert_not_awaited()
    route.adb_install.assert_not_awaited()


@pytest.mark.parametrize("change", ["credential", "target"])
async def test_changed_authority_after_backup_refuses_adb_mutation(
    route: SimpleNamespace, change: str
) -> None:
    route.adb_install.side_effect = AssertionError("unauthorized ADB mutation")
    if change == "credential":
        changed = SimpleNamespace(signer=object(), generation_id="credential-b")
        route.get_credential.side_effect = [route.credential, changed]
    else:
        other = normalize_address("192.168.1.11")
        route.pin.side_effect = [route.pinned, PinnedPanelTarget(other, other)]

    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_unavailable"
    route.client.async_backup_panel.assert_awaited_once()
    assert route.revalidate.await_count == 2
    route.adb_install.assert_not_awaited()
    route.launch.assert_not_awaited()
    assert route.entity.extra_state_attributes == {}


async def test_adb_package_manager_refusal_reports_panel_action(
    route: SimpleNamespace,
) -> None:
    route.adb_install.return_value = InstallOutcome.REFUSED

    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_domain == DOMAIN
    assert caught.value.translation_key == "update_rejected"
    assert "Ask the developer" in str(caught.value)
    route.client.async_backup_panel.assert_awaited_once()
    route.adb_install.assert_awaited_once()
    route.launch.assert_not_awaited()
    assert route.entity.extra_state_attributes == {}


@pytest.mark.parametrize(
    ("paired", "reconnect"),
    [
        pytest.param(True, False, id="paired"),
        pytest.param(True, True, id="paired-reconnect"),
        pytest.param(False, False, id="legacy"),
    ],
)
async def test_rootless_adb_update_recovery_after_launch(
    route: SimpleNamespace,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    paired: bool,
    reconnect: bool,
) -> None:
    """A paired panel must reconnect before retrying a rootless ADB update."""
    coordinator = route.entity.coordinator
    sessions = async_get_sessions(hass)
    session = replacement = None
    if paired:
        did = "a" * 64
        hass.config_entries.async_update_entry(
            route.entry,
            unique_id=did,
            data={**route.entry.data, CONF_SESSION_WRITES: True},
        )
        health = _health(discovery_id=did)
        coordinator.data = replace(coordinator.data, health=health)
        route.pinned_health.return_value = health
        session = PanelSession(
            route.entry.entry_id,
            did,
            "before-launch",
            SimpleNamespace(subscriptions={}, send_message=MagicMock()),
            1,
            "owner",
            health.version,
            health.version_code,
            "c" * 64,
            frozenset({"management"}),
            {},
            dt_util.utcnow(),
        )
        sessions.open(session)
        if reconnect:
            replacement = replace(
                session,
                token="after-launch",
                connection=SimpleNamespace(subscriptions={}, send_message=MagicMock()),
                app_version_code=772,
            )
            monkeypatch.setattr(
                SessionCarrier,
                "async_get_status",
                AsyncMock(
                    return_value=PanelStatus(
                        warning_count=0,
                        capability_count=0,
                        home_ui={
                            "state": "ready",
                            "reason": "dashboard",
                            "evidence": "x",
                        },
                    )
                ),
            )
        monkeypatch.setattr(
            SessionCarrier, "async_backup_panel", AsyncMock(return_value=_backup())
        )
        monkeypatch.setattr(
            SessionCarrier,
            "async_get_panel_install_status",
            AsyncMock(return_value=PanelInstallStatus(running=False, component="")),
        )

    async def install(
        _target, _signer, _descriptor, _apk_path, *, before_install, before_stage=None
    ):
        if before_stage is not None:
            before_stage()
        await before_install()
        return InstallOutcome.INSTALLED

    async def launch(*_args, **_kwargs):
        if session is not None:
            sessions.close(session, "connection_lost")
        coordinator.reachable = False
        coordinator.last_update_success = False
        return LaunchOutcome.STARTED

    route.adb_install.side_effect = install
    route.launch.side_effect = launch
    recovery_pin = AsyncMock(return_value=route.pinned)
    monkeypatch.setattr(update_route, "async_pin_install_target", recovery_pin)
    monkeypatch.setattr(
        update_route, "async_installed_artifact_size", AsyncMock(return_value=10)
    )
    recovery_launch = AsyncMock(return_value=LaunchOutcome.STARTED)
    monkeypatch.setattr(update_route, "async_launch_installed_app", recovery_launch)

    now = 0.0

    async def advance(seconds: float) -> None:
        nonlocal now
        now += seconds
        if (
            replacement is not None
            and now >= 120
            and sessions.get(replacement.entry_id) is None
        ):
            sessions.open(replacement)
            coordinator.data = replace(
                coordinator.data,
                health=replace(
                    coordinator.data.health, build="returned", version_code=772
                ),
            )
            coordinator.last_update_success = True

    monkeypatch.setattr(
        update_progress,
        "asyncio",
        SimpleNamespace(
            get_running_loop=lambda: SimpleNamespace(time=lambda: now),
            sleep=advance,
        ),
    )

    try:
        if reconnect:
            await route.entity.async_install(None, False)
            assert sessions.get(route.entry.entry_id) is replacement
            assert route.entity.installed_version == "0.9.7-rc4 build 772"
        else:
            with pytest.raises(HomeAssistantError) as caught:
                await route.entity.async_install(None, False)
            if paired:
                assert caught.value.translation_key == "panel_session_required"
                assert "reconnect to Home Assistant, then try again" in str(
                    caught.value
                )
            else:
                assert caught.value.translation_key == "update_not_complete"
    finally:
        if live_session := sessions.get(route.entry.entry_id):
            sessions.close(live_session, "connection_lost")
        sessions.clear_restart_notice(route.entry.entry_id)

    route.adb_install.assert_awaited_once()
    route.launch.assert_awaited_once()
    assert not route.entity.in_progress
    if paired:
        recovery_launch.assert_not_awaited()
        recovery_pin.assert_not_awaited()
    else:
        recovery_launch.assert_awaited_once()


async def test_an_adb_update_keeps_file_work_off_the_event_loop(
    route: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, hass: HomeAssistant
) -> None:
    """The backup check and the APK's temporary file run in the executor."""
    guard = LoopIoGuard()
    guard.install_files(monkeypatch)
    verified = AsyncMock()
    monkeypatch.setattr(route.entity._delivery, "async_wait_for_build", verified)

    await route.entity.async_install(None, False)

    route.adb_install.assert_awaited_once()
    verified.assert_awaited_once()
    assert guard.on_loop == []


@pytest.mark.parametrize(
    ("capture_error", "operation", "blocked"),
    [
        pytest.param(CannotConnectError, None, False, id="unreachable"),
        pytest.param(
            CannotConnectError,
            PanelInstallStatus(running=False, component="Backup"),
            False,
            id="unreachable-idle",
        ),
        pytest.param(
            CannotConnectError,
            PanelInstallStatus(running=True, component="Restore"),
            True,
            id="unreachable-restore",
        ),
        pytest.param(
            CannotConnectError,
            PanelInstallStatus(running=True, component="Backup"),
            True,
            id="unreachable-backup",
        ),
        pytest.param(
            UpdateApprovalRequiredError,
            PanelInstallStatus(running=True, component="Restore"),
            True,
            id="approval-restore",
        ),
        pytest.param(
            None,
            PanelInstallStatus(running=True, component="Restore"),
            True,
            id="saved-restore",
        ),
    ],
)
async def test_adb_update_admits_install_independently_of_backup_capture(
    route: SimpleNamespace,
    hass: HomeAssistant,
    capture_error: type[HaPaneldError] | None,
    operation: PanelInstallStatus | None,
    blocked: bool,
) -> None:
    entry = route.entry
    entity = route.entity
    build = entity._offer.feed.data.builds[0]
    snapshot = entity.coordinator.data
    installed = False
    if capture_error is not None:
        route.client.async_backup_panel.side_effect = capture_error(
            "backup unavailable"
        )
    route.client.async_get_status = AsyncMock(
        return_value=PanelStatus(
            warning_count=0,
            capability_count=0,
            home_ui={"state": "ready", "reason": "dashboard", "evidence": "x"},
        )
    )
    notice_id = f"panel_assistant_update_backup_failed_{entry.entry_id}"
    notices = persistent_notification._async_get_or_create_notifications(hass)

    async def install(
        _target, _signer, _descriptor, apk_path, *, before_install, before_stage=None
    ):
        nonlocal installed
        if before_stage is not None:
            before_stage()
        assert (notice_id in notices) == (capture_error is not None)
        assert entity.in_progress
        if capture_error is not None:
            persistent_notification.async_dismiss(hass, notice_id)
        assert notice_id not in notices
        apk = await hass.async_add_executor_job(apk_path.read_bytes)
        assert hashlib.sha256(apk).hexdigest() == build.apk_sha256
        # An operation can start while ADB verifies the staged bytes. Only
        # a fresh status read at package-manager admission will see it.
        status = route.client.async_get_panel_install_status
        if operation is None:
            status.side_effect = CannotConnectError("install status unavailable")
        else:
            status.return_value = operation
        await before_install()
        installed = True
        return InstallOutcome.INSTALLED

    async def returned_health() -> None:
        if installed:
            entity.coordinator.data = replace(
                snapshot,
                health=replace(
                    snapshot.health, version_code=build.version_code, build="returned"
                ),
            )

    route.adb_install.side_effect = install
    entity.coordinator.async_request_refresh.side_effect = returned_health

    if blocked:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_install(None, False)

        assert caught.value.translation_key == "update_busy"
        route.client.async_backup_panel.assert_awaited_once()
        route.adb_install.assert_awaited_once()
        route.launch.assert_not_awaited()
        assert not installed
        assert entity.installed_version == "0.9.7-rc4 build 771"
        assert not entity.in_progress
        return

    async with asyncio.timeout(10):
        await entity.async_install(None, False)

    route.client.async_backup_panel.assert_awaited_once()
    route.client.async_stage_apk.assert_not_awaited()
    route.launch.assert_awaited_once()
    route.client.async_get_status.assert_any_await(home_proof=True)
    assert entity.installed_version == build.label
    assert entity.extra_state_attributes == {
        "update_route": "installed_by_home_assistant_adb"
    }
    assert not entity.in_progress
    assert notice_id not in notices
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert await async_failure_events(hass, issue_id) == []


@pytest.mark.parametrize(
    ("retry", "operation"),
    [
        pytest.param("busy", PanelInstallStatus(False, ""), id="busy-idle"),
        pytest.param("busy", PanelInstallStatus(False, "Backup"), id="busy-backup"),
        pytest.param(
            "busy", PanelInstallStatus(True, "Backup"), id="busy-active-backup"
        ),
        pytest.param("busy", PanelInstallStatus(True, "Restore"), id="busy-restore"),
        pytest.param("busy", None, id="busy-status-unavailable"),
        pytest.param("invalid", PanelInstallStatus(False, ""), id="invalid"),
    ],
)
async def test_adb_update_defers_on_explicit_backup_busy(
    route: SimpleNamespace,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    retry: str,
    operation: PanelInstallStatus | None,
) -> None:
    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0, raising=False)
    route.client.async_backup_panel.side_effect = [
        UpdateBusyError("panel busy"),
        UpdateBusyError("panel still busy") if retry == "busy" else b"not an archive",
    ]
    status = route.client.async_get_panel_install_status
    if operation is None:
        status.side_effect = CannotConnectError("install status unavailable")
    else:
        status.return_value = operation

    async def install(
        _target, _signer, _descriptor, _apk_path, *, before_install, before_stage=None
    ):
        if before_stage is not None:
            before_stage()
        await before_install()
        pytest.fail("ADB package replacement reached after backup reported busy")

    route.adb_install.side_effect = install

    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == (
        "update_busy" if retry == "busy" else "panel_backup_failed"
    )
    assert route.client.async_backup_panel.await_count == 2
    status.assert_not_awaited()
    route.client.async_stage_apk.assert_not_awaited()
    route.client.async_commit_apk.assert_not_awaited()
    route.adb_install.assert_not_awaited()
    route.launch.assert_not_awaited()
    assert route.entity.installed_version == "0.9.7-rc4 build 771"
    assert not route.entity.in_progress
    notice_id = f"panel_assistant_update_backup_failed_{route.entry.entry_id}"
    notices = persistent_notification._async_get_or_create_notifications(hass)
    assert "stopped" in notices[notice_id]["message"].lower()


@pytest.mark.parametrize("action", ["retarget", "cancel"])
async def test_adb_busy_backup_wait_does_not_outlive_update_target(
    route: SimpleNamespace,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    retry_delay = 271.0
    waiting = asyncio.Event()
    release = asyncio.Event()
    sleep = asyncio.sleep

    async def wait(seconds: float, *args: Any):
        if seconds != retry_delay:
            return await sleep(seconds, *args)
        waiting.set()
        await release.wait()

    monkeypatch.setattr(
        update_staging, "_BUSY_BACKUP_RETRY_SECONDS", retry_delay, raising=False
    )
    monkeypatch.setattr(update_staging.asyncio, "sleep", wait)
    route.client.async_backup_panel.side_effect = [UpdateBusyError(), _backup()]
    install = hass.async_create_task(route.entity.async_install(None, False))
    try:
        async with asyncio.timeout(5):
            await waiting.wait()
        if action == "retarget":
            hass.config_entries.async_update_entry(
                route.entry, data={**route.entry.data, CONF_ADDRESS: "192.168.1.11"}
            )
            release.set()
            with pytest.raises(HomeAssistantError) as caught:
                await install
            assert caught.value.translation_key == "panel_changed_during_update"
        else:
            install.cancel()
            with pytest.raises(asyncio.CancelledError):
                await install
    finally:
        if not install.done():
            install.cancel()
        # Retrieve the task result even if the timing assertion fails.
        await asyncio.gather(install, return_exceptions=True)

    route.client.async_backup_panel.assert_awaited_once()
    route.client.async_stage_apk.assert_not_awaited()
    route.client.async_commit_apk.assert_not_awaited()
    route.adb_install.assert_not_awaited()
    route.launch.assert_not_awaited()
    assert route.entity.installed_version == "0.9.7-rc4 build 771"
    assert not route.entity.in_progress


@pytest.mark.parametrize(
    ("staged_first", "retarget"),
    [
        pytest.param(False, False, id="control"),
        pytest.param(False, True, id="retarget"),
        pytest.param(True, False, id="fallback-control"),
        pytest.param(True, True, id="fallback-retarget"),
    ],
)
async def test_busy_backup_retains_target_until_adb_filesync(
    route: SimpleNamespace,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    staged_first: bool,
    retarget: bool,
) -> None:
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    from custom_components.panel_assistant import install_adb
    from custom_components.panel_assistant.runtime import async_get_panel_backups

    from .install_adb_fakes import (
        NONCES,
        REMOTE_PATH,
        FakeDevice,
        _cleanup_output,
        _identity_root_output,
        _install_update_fake,
        _installed_package_output,
        _preflight_output,
        _remote_output,
        _single_output,
    )

    monkeypatch.setattr(update_staging, "_BUSY_BACKUP_RETRY_SECONDS", 0)
    route.client.async_backup_panel.side_effect = [UpdateBusyError(), _backup()]
    route.credential.signer = object.__new__(PythonRSASigner)
    monkeypatch.setattr(
        update_staging,
        "async_update_installed_apk",
        install_adb.async_update_installed_apk,
    )
    build = route.entity._offer.feed.data.builds[0]
    if staged_first:
        from .test_feed_update import _preview, _refuse_committed_install

        coordinator = route.entity.coordinator
        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, install_capability="api"),
        )
        route.client.async_stage_apk.return_value = _preview(version=build.version_name)
        _refuse_committed_install(
            route.client, "panel-app downgrades are not permitted"
        )

    wait_for_build = route.entity._delivery.async_wait_for_build
    verified = AsyncMock()

    async def wait_for_delivery(*args, **kwargs):
        if kwargs.get("watch_refusal"):
            await wait_for_build(*args, **kwargs)
        else:
            await verified(*args, **kwargs)

    monkeypatch.setattr(
        route.entity._delivery, "async_wait_for_build", wait_for_delivery
    )
    identity = {"model": "model-a", "serial": "serial-a", "sdk": 30}
    installed = {"successor_retained_lines": [f"package:{PACKAGE_ID}"]}
    remote = {"size": build.apk_size, "sha256": build.apk_sha256}
    outputs = [
        _preflight_output(NONCES[0], **identity, **installed),
        _installed_package_output(NONCES[1]),
        _cleanup_output(NONCES[2]),
        _remote_output(NONCES[3], **remote),
        _preflight_output(NONCES[4], **identity, **installed),
        _installed_package_output(NONCES[5]),
        _remote_output(NONCES[6], **remote),
        _identity_root_output(NONCES[7], **identity)
        if retarget
        else _single_output("INSTALL", NONCES[7], ["Success"], 0),
        _cleanup_output(NONCES[8]),
    ]

    class RetargetBeforePush(FakeDevice):
        async def streaming_shell(self, command, **kwargs):
            async for body in super().streaming_shell(command, **kwargs):
                if f"HAPANELD_CLEANUP_BEGIN:{NONCES[2]}" in command:
                    store = async_get_panel_backups(hass)
                    assert store is not None
                    assert len(store.snapshots(route.entry.entry_id)) == 1
                    assert self.pushes == []
                    if retarget:
                        address = "192.168.1.11"
                        hass.config_entries.async_update_entry(
                            route.entry,
                            data={**route.entry.data, CONF_ADDRESS: address},
                        )
                        route.client.address = normalize_address(address)
                        route.client.address_revision += 1
                yield body

    device = RetargetBeforePush(outputs)
    _install_update_fake(monkeypatch, device)

    if retarget:
        with pytest.raises(HomeAssistantError) as caught:
            await route.entity.async_install(None, False)
        assert caught.value.translation_key == "panel_changed_during_update"
        assert not any("pm install " in command for command in device.commands)
        assert device.pushes == [], "FileSync sent APK bytes to the previous target"
        route.launch.assert_not_awaited()
        verified.assert_not_awaited()
    else:
        await route.entity.async_install(None, False)
        assert [args[1] for args, _ in device.pushes] == [REMOTE_PATH]
        assert any(
            f"pm install -r {REMOTE_PATH}" in command for command in device.commands
        )
        route.launch.assert_awaited_once()
        verified.assert_awaited_once()
    if staged_first:
        route.client.async_stage_apk.assert_awaited_once()
        route.client.async_commit_apk.assert_awaited_once_with("tok-1")
    else:
        route.client.async_stage_apk.assert_not_awaited()
    assert route.client.async_backup_panel.await_count == 2
    assert device.closed


async def test_offering_the_adb_route_clears_what_a_cut_off_update_left(
    hass: HomeAssistant, route: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The update entity makes this connection by itself, without a new update."""
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    from custom_components.panel_assistant import install_adb

    from .install_adb_fakes import FakePanel

    panel = FakePanel(runs_app=True)
    panel.install(monkeypatch)
    panel.files[install_adb._remote_path(install_adb._UPDATE_SLOT_ID)] = b"left"
    route.credential.signer = object.__new__(PythonRSASigner)
    route.probe_target.return_value = replace(
        route.probe, serial="SERIAL-1", model="Test Panel", android_sdk=34
    )
    monkeypatch.setattr(
        update_route, "async_preflight_install", install_adb.async_preflight_install
    )

    chosen, _target, _credential = await update_route.async_install_route(
        hass,
        route.entry.entry_id,
        route.entity.coordinator,
        route.entity._offer,
        lambda: "Test panel",
    )

    assert chosen == update_route.ROUTE_ADB
    assert panel.files == {}


def _update_files(directory: Path) -> list[Path]:
    return list(
        directory.glob(".cache/panel_assistant/updates/panel-assistant-update-*")
    )


async def _no_update_file_left(hass: HomeAssistant, directory: Path) -> list[Path]:
    """Return update files still present once the executor has caught up."""
    for _ in range(50):
        await hass.async_block_till_done()
        left = await hass.async_add_executor_job(_update_files, directory)
        if not left:
            return left
        await asyncio.sleep(0.02)
    return left


async def test_an_update_cancelled_while_its_apk_is_written_leaves_no_file(
    route: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    hass: HomeAssistant,
) -> None:
    """The file belongs to the update from the moment the executor creates it."""
    written = threading.Event()
    release = threading.Event()
    write = update_staging._write_update_apk

    def slow_write(apk: bytes, directory: str) -> Path:
        path = write(apk, directory)
        written.set()
        release.wait(10)
        return path

    monkeypatch.setattr(update_staging, "_write_update_apk", slow_write)
    install = hass.async_create_task(route.entity.async_install(None, False))
    assert await hass.async_add_executor_job(written.wait, 10)

    active = await hass.async_add_executor_job(
        _update_files, Path(hass.config.config_dir)
    )
    install.cancel()
    with pytest.raises(asyncio.CancelledError):
        await install
    release.set()

    assert len(active) == 1
    assert await _no_update_file_left(hass, Path(hass.config.config_dir)) == []
    route.adb_install.assert_not_awaited()


async def test_an_update_cancelled_during_install_removes_its_apk_file(
    route: SimpleNamespace,
    hass: HomeAssistant,
) -> None:
    started = asyncio.Event()

    async def hang(*_args: Any, **_kwargs: Any) -> InstallOutcome:
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    route.adb_install.side_effect = hang
    install = hass.async_create_task(route.entity.async_install(None, False))
    async with asyncio.timeout(10):
        await started.wait()

    active = await hass.async_add_executor_job(
        _update_files, Path(hass.config.config_dir)
    )
    install.cancel()
    with pytest.raises(asyncio.CancelledError):
        await install

    assert len(active) == 1
    assert await _no_update_file_left(hass, Path(hass.config.config_dir)) == []


async def test_post_install_launch_refusal_does_not_report_success(
    route: SimpleNamespace,
) -> None:
    route.launch.return_value = LaunchOutcome.REFUSED

    with pytest.raises(HomeAssistantError) as caught:
        await route.entity.async_install(None, False)

    assert caught.value.translation_key == "update_not_complete"
    route.client.async_backup_panel.assert_awaited_once()
    route.adb_install.assert_awaited_once()
    route.launch.assert_awaited_once()
    assert route.entity.extra_state_attributes == {}


@pytest.mark.parametrize("revoke_at", ["write", "push", "verification", "submitted"])
async def test_adb_transaction_rechecks_policy_until_command_submission(
    route, hass, monkeypatch, revoke_at
):
    """Preparation is reversible; a submitted PM request must finish and verify."""
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner

    from custom_components.panel_assistant import install_adb, update_policy

    from .install_adb_fakes import (
        JOB_ID,
        NONCES,
        REMOTE_PATH,
        FakeDevice,
        _cleanup_output,
        _identity_root_output,
        _install_update_fake,
        _installed_package_output,
        _preflight_output,
        _remote_output,
        _single_output,
    )

    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0-rc1")

    def revoke():
        monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.7.0")

    original_executor = hass.async_add_executor_job

    def executor(target, *args):
        job = original_executor(target, *args)
        if target is not update_staging._write_update_apk:
            return job

        async def revoke_after_write():
            result = await job
            revoke()
            return result

        return hass.async_create_task(revoke_after_write())

    if revoke_at == "write":
        monkeypatch.setattr(hass, "async_add_executor_job", executor)
    build = route.entity._offer.feed.data.builds[0]
    identity = {"model": "model-a", "serial": "serial-a", "sdk": 30}
    installed = {"successor_retained_lines": [f"package:{PACKAGE_ID}"]}
    remote = {"size": build.apk_size, "sha256": build.apk_sha256}
    outputs = [
        _preflight_output(NONCES[0], **identity, **installed),
        _installed_package_output(NONCES[1]),
        _cleanup_output(NONCES[2]),
        _remote_output(NONCES[3], **remote),
        _preflight_output(NONCES[4], **identity, **installed),
        _installed_package_output(NONCES[5]),
        _remote_output(NONCES[6], **remote),
        _single_output("INSTALL", NONCES[7], ["Success"], 0)
        if revoke_at == "submitted"
        else _identity_root_output(NONCES[7], **identity),
        _cleanup_output(NONCES[8]),
    ]

    class PolicyChangingDevice(FakeDevice):
        async def push(self, *args, **kwargs):
            await super().push(*args, **kwargs)
            if revoke_at == "push":
                revoke()

        async def streaming_shell(self, command, **kwargs):
            async for body in super().streaming_shell(command, **kwargs):
                if (
                    revoke_at == "verification"
                    and f"HAPANELD_ARTIFACT_BEGIN:{NONCES[6]}" in command
                ) or (revoke_at == "submitted" and "pm install -r " in command):
                    revoke()
                yield body

    device = PolicyChangingDevice(outputs)
    _install_update_fake(monkeypatch, device)
    route.credential.signer = object.__new__(PythonRSASigner)
    monkeypatch.setattr(
        update_staging,
        "async_update_installed_apk",
        install_adb.async_update_installed_apk,
    )
    verified = AsyncMock()
    monkeypatch.setattr(route.entity._delivery, "async_wait_for_build", verified)
    if revoke_at == "submitted":
        await route.entity.async_install(None, False)
        assert any(f"pm install -r {REMOTE_PATH}" in cmd for cmd in device.commands)
        route.launch.assert_awaited_once()
        verified.assert_awaited_once()
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await route.entity.async_install(None, False)
        assert not any("pm install " in cmd for cmd in device.commands)
        assert caught.value.translation_key == "update_unavailable"
        assert device.pushes[0][0][1] == REMOTE_PATH
        route.launch.assert_not_awaited()
        verified.assert_not_awaited()
    assert (
        f"rm -f /data/local/tmp/ha-paneld-install-{JOB_ID}.apk" in device.commands[-1]
    )
    assert device.closed
