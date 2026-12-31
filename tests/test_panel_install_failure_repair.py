"""A panel-owned APK failure gives the owner a reason they can act on."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.update import DATA_COMPONENT
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import repairs, update_staging
from custom_components.panel_assistant.app_identity import LEGACY_PACKAGE_ID, PACKAGE_ID
from custom_components.panel_assistant.build_feed import (
    BuildDownloadError,
    BuildFeed,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import (
    PanelHealth,
    PanelInstallStatus,
    normalize_address,
    parse_panel_install_status,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN, update_unique_id
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.failure_store import (
    _DATA_KEY,
    _failure_store,
    async_unproven_app_builds,
)
from custom_components.panel_assistant.feed_coordinator import (
    DATA_STABLE_RELEASE,
    BuildFeedCoordinator,
)
from custom_components.panel_assistant.install_retry import (
    RetrySafetyHold,
    async_record_retry_hold,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.panel_storage import StorageUsage
from custom_components.panel_assistant.release import ReleaseArtifact, artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import DATA_BUILD_FEED
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_coordinator import PanelUpdateSnapshot
from custom_components.panel_assistant.update_errors import (
    PanelInstallFailureError,
    PanelNoSpaceError,
)
from tests.test_support_report_send import report_field

from .panel_client_double import PanelClientDouble
from .test_failure_repair_flow import repairs_ready  # noqa: F401
from .test_feed_update import (  # noqa: F401
    APK,
    FEED_URL,
    NAME,
    _authorized_adb,
    _build,
    _entity,
    _feed_data,
    _restart_into,
    delivery,
)
from .test_update_failure_repairs import _entity as _stable_entity
from .test_update_finished_proofs import added  # noqa: F401
from .test_update_terminal_results import update_clock  # noqa: F401
from .test_webview_recovery_guidance import _retry


async def _register_update(
    hass: HomeAssistant,
    entity: HaPaneldUpdateEntity,
    registered: list[Any],
) -> str:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, UPDATE_DOMAIN, {})
    entity._attr_unique_id = update_unique_id(entry.entry_id)
    entity.async_write_ha_state = Entity.async_write_ha_state.__get__(entity)
    component = hass.data[DATA_COMPONENT]
    platform = EntityPlatform(
        hass=hass,
        logger=component.logger,
        domain=UPDATE_DOMAIN,
        platform_name=DOMAIN,
        platform=None,
        scan_interval=component.scan_interval,
        entity_namespace=None,
    )
    component._platforms[(DOMAIN, None, entry.entry_id)] = platform
    platform.config_entry = entry
    await platform.async_add_entities([entity])
    registered.append(entity)
    entity_id = entity.entity_id
    assert entity_id is not None
    return entity_id


@pytest.mark.usefixtures("delivery")
async def test_storage_failure_reaches_repair_report_and_verified_retry(
    hass: HomeAssistant,
    hass_client: Any,
    repairs_ready: None,  # noqa: F811 - request the imported pytest fixture
    added: list[Any],  # noqa: F811 - request the imported pytest fixture
    monkeypatch: pytest.MonkeyPatch,
    update_clock: SimpleNamespace,  # noqa: F811 - request the imported pytest fixture
) -> None:
    entity, client = _entity(hass)
    entity_id = await _register_update(hass, entity, added)
    monkeypatch.setattr(
        repairs,
        "async_resolve_install_choice",
        AsyncMock(return_value=feed_release_artifact(_build(772))),
    )
    message = "install failed: insufficient free storage on the panel"
    wire = {
        "running": False,
        "component": "APK",
        "message": message,
        "presentation": {
            "code": "install-retryable-failure",
            "params": {"component": "apk", "install_reason": "no_space"},
        },
    }

    async def commit(_token: str) -> None:
        result = parse_panel_install_status(json.dumps(wire).encode())
        client.async_get_panel_install_status.return_value = result
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=result, error=None
        )

    client.async_commit_apk.side_effect = commit
    entity._update_coordinator.async_request_refresh = AsyncMock()
    adb_install = _authorized_adb(entity, client, monkeypatch)
    with pytest.raises(HomeAssistantError, match=message):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    assert update_clock.seconds == 0
    adb_install.assert_not_awaited()
    client.async_commit_apk.assert_awaited_once()

    issue_id = panel_failure_issue_id("update:entry-id")
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "installer_failure_update_panel"
    # Startup can find the saved report before the registry has flushed the issue.
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, "entry-id")
    restored = issues.async_get_issue(DOMAIN, issue_id)
    assert restored is not None and restored.translation_key == issue.translation_key

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    assert flow["menu_options"] == [
        "retry",
        "support",
        "clear_error",
    ]
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{restored.translation_key}"
    placeholders = {
        **(restored.translation_placeholders or {}),
        **flow["description_placeholders"],
    }
    description = strings[f"{prefix}.fix_flow.step.init.description"].format(
        **placeholders
    )
    assert "does not have enough free storage" in description

    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    await admin.post(url, json={"next_step_id": "support"})
    response = await admin.post(url, json={"how_to_report": "manual"})
    assert response.status == 200
    report = report_field(await response.json())
    assert message in report
    assert ".install_reason: no_space" in report

    assert (await admin.post(url, json={})).status == 200
    retry = await _retry(hass, admin, flow)
    assert retry["step_id"] == "retry_error"
    assert retry["errors"] == {"base": "retry_failed"}
    assert (
        "does not have enough free storage"
        in retry["description_placeholders"]["panel_install_guidance"]
    )
    still_open = issues.async_get_issue(DOMAIN, issue_id)
    assert still_open is not None
    assert still_open.translation_key == "installer_failure_update_panel"
    report = await async_support_report(hass, issue_id)
    assert report.count(".install_reason: no_space") == 2
    assert "retry_hold" not in report
    assert client.async_commit_apk.await_count == 2

    async def finish(_token: str) -> None:
        operation = parse_panel_install_status(
            b'{"running":false,"component":"APK","message":"installed"}'
        )
        client.async_get_panel_install_status.return_value = operation
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=operation, error=None
        )
        _restart_into(entity, client, 772)

    client.async_commit_apk.side_effect = finish
    assert (await admin.post(url, json={})).status == 200
    assert (await _retry(hass, admin, flow))["type"] == "create_entry"
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert message not in await async_support_report(hass, issue_id)
    assert client.async_commit_apk.await_count == 3


@pytest.mark.usefixtures("delivery", "repairs_ready")
async def test_a_retry_without_room_keeps_the_storage_advice(
    hass: HomeAssistant,
    hass_client: Callable[..., Awaitable[Any]],
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build = _build(772)
    artifact = feed_release_artifact(build)
    entity, client = _entity(hass, feed=replace(_feed_data(772), builds=(build,)))
    entity._offer.feed._verified_apks[build.apk_sha256] = APK
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        StorageUsage(1, None, None, {}, 1),
    )
    monkeypatch.setattr(
        repairs, "async_resolve_install_choice", AsyncMock(return_value=artifact)
    )
    await _register_update(hass, entity, added)
    issue_id = panel_failure_issue_id("update:entry-id")
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        build.label,
        PanelNoSpaceError("Test panel"),
        artifact=artifact_record(artifact),
    )
    before = await async_failure_events(hass, issue_id)

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    retry = await _retry(hass, admin, await response.json())

    assert "free storage" in retry["description_placeholders"]["retry_reason"]
    client.async_stage_apk.assert_not_awaited()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "installer_failure_update_panel"
    assert await async_failure_events(hass, issue_id) == before


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "before, target",
    [("0.9.9", "0.9.10"), ("0.9.10", "0.9.10 build 102")],
    ids=["version-bump", "same-version-rebuild"],
)
async def test_stable_update_failure_requires_exact_build_readback(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    before: str,
    target: str,
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    snapshot = coordinator.data
    initial_health = replace(snapshot.health, version=before)
    coordinator.data = replace(snapshot, health=initial_health)
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=coordinator.data.health)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    resolve_retry = AsyncMock(return_value=release)
    monkeypatch.setattr(repairs, "async_resolve_install_choice", resolve_retry)
    assert entity.latest_version == target
    operation = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )

    async def commit(_token: str) -> None:
        client.async_get_panel_install_status.return_value = operation
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=operation, error=None
        )

    client.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError, match="storage full"):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    older_release = replace(
        release, descriptor=replace(release.descriptor, version_code=101)
    )
    # A newly authenticated 101 cannot substitute for the attempted build 102.
    catalogue._candidates[release.tag, PACKAGE_ID] = older_release
    exact = replace(coordinator.data.health, version=release.version, version_code=102)
    ready = PanelStatus(0, 0, home_ui={"state": "ready"}, install_capability="api")
    client.async_get_status.return_value = ready
    for readback in (
        replace(exact, version_code=101),
        replace(exact, version_code=None),
        replace(exact, package=LEGACY_PACKAGE_ID),
    ):
        client.async_get_health.return_value = readback
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        assert ".install_reason: no_space" in await async_support_report(hass, issue_id)
        entity.async_write_ha_state()
        assert (await _retry(hass, admin, flow)).get("step_id") == "retry_error"
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        assert (await admin.post(url, json={})).status == 200
    client.async_commit_apk.assert_awaited_once()
    resolve_retry.assert_not_awaited()
    saved = (await async_failure_events(hass, issue_id))[-1]
    assert saved["target_version"] == target
    assert saved["artifact"]["tag"] == "v0.9.10"
    assert saved["artifact"]["descriptor"]["version_code"] == 102
    assert saved["artifact"]["descriptor"]["package_id"] == PACKAGE_ID

    # Native Retry can still submit the original authenticated stable offer.
    catalogue._candidates[release.tag, PACKAGE_ID] = release
    client.async_get_health.return_value = initial_health
    await coordinator.async_refresh()
    entity.async_write_ha_state()
    retry = await _retry(hass, admin, flow)
    assert retry.get("step_id") == "retry_error"
    assert retry["errors"] == {"base": "retry_failed"}
    assert client.async_commit_apk.await_count == 2
    resolve_retry.assert_awaited_once_with(hass, "v0.9.10")
    catalogue._candidates[release.tag, PACKAGE_ID] = older_release

    client.async_get_health.return_value = exact
    client.async_get_status.return_value = replace(ready, home_ui={"state": "waiting"})
    await coordinator.async_refresh()
    entity.async_write_ha_state()
    assert (await admin.post(url, json={})).status == 200
    assert (await _retry(hass, admin, flow)).get("step_id") == "retry_error"
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    client.async_get_status.return_value = ready
    assert (await admin.post(url, json={})).status == 200
    assert (await _retry(hass, admin, flow))["type"] == "create_entry"
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert ".install_reason: no_space" not in await async_support_report(hass, issue_id)
    assert client.async_commit_apk.await_count == 2


@pytest.mark.usefixtures("delivery", "repairs_ready")
async def test_stable_retry_holds_if_admitted_offer_changes(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, client = _stable_entity(hass)
    entity_id = await _register_update(hass, entity, added)
    assert hass.states.get(entity_id).attributes["latest_version"] == "0.9.10"
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None

    async def resolve(_hass: HomeAssistant, tag: str) -> ReleaseArtifact:
        assert tag == release.tag
        # The exact release-by-tag check passed, but a new catalogue offer
        # reached the update entity while the check was in flight.
        catalogue._candidates[release.tag, PACKAGE_ID] = replace(
            release, descriptor=replace(release.descriptor, version_code=103)
        )
        return release

    monkeypatch.setattr(repairs, "async_resolve_install_choice", resolve)
    issue_id = panel_failure_issue_id("update:entry-id")
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        "0.9.10",
        PanelInstallFailureError(
            "Test panel", "no_space", "The panel ran out of space"
        ),
        artifact=artifact_record(release),
    )
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    retry = await _retry(hass, admin, await response.json())
    assert retry.get("errors") == {"base": "retry_release_changed"}
    client.async_stage_apk.assert_not_awaited()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)


@pytest.mark.parametrize("target", ["0.9.10", "v0.9.10"])
async def test_typed_stable_history_requires_authenticated_build(
    hass: HomeAssistant, target: str
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test panel", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    coordinator._entry_id = entry.entry_id
    client.address = normalize_address("panel.local")
    exact = replace(coordinator.data.health, version="0.9.10", version_code=102)
    client.async_get_health = AsyncMock(return_value=exact)
    ready = PanelStatus(0, 0, home_ui={"state": "ready"})
    client.async_get_status.return_value = ready
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        target,
        PanelInstallFailureError(entry.title, "no_space", "The panel ran out of space"),
    )
    issues = ir.async_get(hass)
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    newer = replace(
        release,
        tag="v0.9.11",
        version="0.9.11",
        descriptor=replace(release.descriptor, version_name="0.9.11", version_code=103),
    )
    catalogue._candidates[newer.tag, PACKAGE_ID] = newer
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    for code in (101, None):
        client.async_get_health.return_value = replace(exact, version_code=code)
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
    client.async_get_health.return_value = exact
    client.async_get_status.return_value = replace(ready, home_ui={"state": "waiting"})
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    client.async_get_status.return_value = ready
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None


async def test_typed_failure_health_waits_for_fresh_home_proof(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test panel", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        _build(772).label,
        PanelInstallFailureError(entry.title, "no_space", "The panel ran out of space"),
    )
    target_health = PanelHealth(
        version=_build(772).version_name,
        version_code=772,
        panel_id="alpha",
        build="target",
        config_hash="abcd",
        package=PACKAGE_ID,
        protocol=(5, 5),
    )
    ready = PanelStatus(0, 0, home_ui={"state": "ready"})
    proof = PanelStatus(0, 0, home_ui={"state": "waiting"})

    during_proof: Callable[[], Awaitable[None]] | None = None

    async def status(*, home_proof: bool = False) -> PanelStatus:
        if not home_proof:
            return ready
        if during_proof is not None:
            await during_proof()
        return proof

    client = PanelClientDouble(
        address=normalize_address("panel.local"),
        async_get_health=AsyncMock(return_value=target_health),
        async_get_status=AsyncMock(side_effect=status),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]
    issues = ir.async_get(hass)

    def resolution_warnings() -> list[str]:
        return [
            record.getMessage()
            for record in caplog.records
            if "Cleared update failure" in record.getMessage()
        ]

    assert claim_panel_operation(hass, entry.entry_id)
    try:
        coordinator.expected_restart = True
        for _ in range(2):
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            assert issues.async_get_issue(DOMAIN, issue_id) is not None
            assert ".install_reason: no_space" in await async_support_report(
                hass, issue_id
            )
        assert resolution_warnings() == []
        assert all(
            not call.kwargs.get("home_proof")
            for call in client.async_get_status.await_args_list
        )
    finally:
        release_panel_operation(hass, entry.entry_id)
        coordinator.expected_restart = False

    for health in (
        replace(target_health, version_code=773),
        replace(target_health, version_code=771),
        replace(target_health, package=LEGACY_PACKAGE_ID),
        replace(target_health, version="0.0.1"),
    ):
        client.async_get_health.return_value = health
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert not any(
        call.kwargs.get("home_proof")
        for call in client.async_get_status.await_args_list
    )

    client.async_get_health.return_value = target_health
    for _ in range(2):
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert resolution_warnings() == []
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)
    proof = replace(ready, renderer={"mode": "builtin", "state": "loading"})
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    proof = replace(ready, renderer={"mode": "builtin", "state": "rendered"})

    async def replace_report() -> None:
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            _build(772).label,
            PanelInstallFailureError(entry.title, "no_space", "New update failure"),
        )

    during_proof = replace_report
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert "New update failure" in await async_support_report(hass, issue_id)

    async def lose_contact() -> None:
        coordinator.reachable = False

    async def quarantine_identity() -> None:
        coordinator.identity_mismatch = True

    for retire_proof in (lose_contact, quarantine_identity):
        during_proof = retire_proof
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        assert "New update failure" in await async_support_report(hass, issue_id)

    async def retire_address() -> None:
        client.address = normalize_address("other-panel.local")

    during_proof = retire_address
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert resolution_warnings() == []
    client.address = normalize_address("panel.local")
    during_proof = None
    for _ in range(2):
        await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert ".install_reason: no_space" not in await async_support_report(hass, issue_id)
    assert len(resolution_warnings()) == 1


@pytest.mark.parametrize("target", [_build(772).label, "v0.9.7", "0.9.7"])
async def test_typed_failure_clears_at_verified_successor(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, target: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test panel", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        target,
        PanelInstallFailureError(entry.title, "no_space", "The panel ran out of space"),
    )
    successor = replace(_build(773), version_name="0.9.8")
    feed = BuildFeedCoordinator(hass, FEED_URL)
    feed.data = BuildFeed(channel="maintainer", builds=(successor,))
    hass.data.setdefault(DOMAIN, {})[DATA_BUILD_FEED] = feed
    target_health = PanelHealth(
        version=successor.version_name,
        version_code=successor.version_code,
        panel_id="alpha",
        build="successor",
        config_hash="abcd",
        package=PACKAGE_ID,
    )
    ready = PanelStatus(0, 0, home_ui={"state": "ready"})
    proof = PanelStatus(0, 0, home_ui={"state": "waiting"})

    async def status(*, home_proof: bool = False) -> PanelStatus:
        return proof if home_proof else ready

    client = PanelClientDouble(
        address=normalize_address("panel.local"),
        async_get_health=AsyncMock(return_value=target_health),
        async_get_status=AsyncMock(side_effect=status),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)  # type: ignore[arg-type]
    issues = ir.async_get(hass)
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert all(
        not call.kwargs.get("home_proof")
        for call in client.async_get_status.await_args_list
    )

    feed._verified_apks[successor.apk_sha256] = APK
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)

    proof = ready
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert ".install_reason: no_space" not in await async_support_report(hass, issue_id)
    assert "after verifying successor 0.9.8 (773)" in caplog.text
    assert f"failed target: {target}" in caplog.text


@pytest.mark.parametrize(
    ("failed", "running", "clears"),
    [
        ("0.9.11-rc1", "0.9.11-rc2", True),
        # A later build number under an older release name proves nothing.
        ("0.9.12", "0.9.11", False),
    ],
)
async def test_the_newest_release_clears_a_failed_older_one_by_its_name(
    hass: HomeAssistant, failed: str, running: str, clears: bool
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test panel", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    coordinator._entry_id = entry.entry_id
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(
        return_value=replace(coordinator.data.health, version=running, version_code=103)
    )
    catalogue = entity._offer.release
    assert catalogue is not None
    offered = catalogue.artifact_for(PACKAGE_ID)
    assert offered is not None and offered.descriptor is not None

    def release(version: str, code: int) -> ReleaseArtifact:
        descriptor = replace(
            offered.descriptor, version_name=version, version_code=code
        )
        return replace(
            offered, tag=f"v{version}", version=version, descriptor=descriptor
        )

    newest = release(running, 103)
    catalogue._candidates = {(newest.tag, PACKAGE_ID): newest}
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        failed,
        PanelInstallFailureError(entry.title, "no_space", "The panel ran out of space"),
        artifact=artifact_record(release(failed, 102)),
    )
    await coordinator.async_refresh()
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert (issue is None) is clears


@pytest.mark.usefixtures("repairs_ready")
@pytest.mark.parametrize("named_apk", [True, False], ids=["named-apk", "no-apk"])
async def test_typed_failure_native_retry_requires_fresh_home_proof(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    named_apk: bool,
) -> None:
    entity, client = _entity(hass, installed_code=772)
    entity_id = await _register_update(hass, entity, added)
    assert hass.states.get(entity_id).state == "off"
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator = entity.coordinator
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=coordinator.data.health)
    proof = PanelStatus(0, 0, home_ui={"state": "waiting"})
    client.async_get_status.return_value = proof

    issue_id = panel_failure_issue_id("update:entry-id")
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        _build(772).label,
        PanelInstallFailureError(entry.title, "no_space", "The panel ran out of space"),
        artifact=artifact_record(feed_release_artifact(_build(772)))
        if named_apk
        else None,
    )
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    retry = await _retry(hass, admin, flow)
    assert retry.get("step_id") == "retry_error"
    assert retry["errors"] == {"base": "retry_failed"}
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)
    client.async_commit_apk.assert_not_awaited()

    client.async_get_status.return_value = replace(proof, home_ui={"state": "ready"})
    assert (
        await admin.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    ).status == 200
    assert (await _retry(hass, admin, flow))["type"] == "create_entry"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert ".install_reason: no_space" not in await async_support_report(hass, issue_id)
    client.async_commit_apk.assert_not_awaited()


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "origin,result",
    [
        ("installer_failure_update", "retry_failed"),
        ("installer_failure_retry_hold", "retry_failed"),
        ("installer_failure_update_panel", "retry_update_unavailable"),
        ("installer_failure_update_panel", "retry_panel_busy"),
        ("installer_failure_update_webview", "retry_failed"),
        ("installer_failure_update_webview", "retry_update_unavailable"),
        ("installer_failure_update_webview", "retry_panel_busy"),
    ],
    ids=[
        "generic-to-typed",
        "hold-to-typed",
        "typed-to-safety",
        "typed-to-busy",
        "webview-to-typed",
        "webview-to-safety",
        "webview-to-busy",
    ],
)
async def test_open_repair_renders_current_retry_result(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811 - request the imported pytest fixture
    monkeypatch: pytest.MonkeyPatch,
    origin: str,
    result: str,
) -> None:
    entity, client = _entity(hass)
    entity_id = await _register_update(hass, entity, added)
    issues = ir.async_get(hass)
    issue_id = panel_failure_issue_id("update:entry-id")
    old_typed = origin == "installer_failure_update_panel"
    error = (
        PanelInstallFailureError(
            "Test panel", "no_space", "install failed: storage full"
        )
        if old_typed
        else HomeAssistantError(
            "update incomplete",
            translation_key=(
                "update_webview_unfinished"
                if origin == "installer_failure_update_webview"
                else None
            ),
        )
    )
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        "0.9.7-rc4 build 772",
        error,
        webview_pending=origin == "installer_failure_update_webview",
    )
    if origin == "installer_failure_retry_hold":
        await async_record_retry_hold(
            hass,
            issue_id,
            {"entry_id": "entry-id", "address": "panel.local"},
            RetrySafetyHold("retry_release_changed"),
        )
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.translation_key == origin
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    menu = await response.json()

    operation = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )

    async def commit(_token: str) -> None:
        client.async_get_panel_install_status.return_value = operation
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=operation, error=None
        )

    client.async_commit_apk.side_effect = commit
    entity._update_coordinator.async_request_refresh = AsyncMock()
    _authorized_adb(entity, client, monkeypatch)
    if result == "retry_update_unavailable":
        er.async_get(hass).async_remove(entity_id)
    elif result == "retry_panel_busy":
        state = hass.states.get(entity_id)
        assert state is not None
        hass.states.async_set(
            entity_id, state.state, {**state.attributes, "in_progress": True}
        )
    retry = await _retry(hass, admin, menu)
    assert retry["step_id"] == "retry_error"
    assert retry["flow_id"] == menu["flow_id"]
    assert retry["errors"] == {"base": result}
    updated = issues.async_get_issue(DOMAIN, issue_id)
    assert updated is not None
    assert updated.translation_key == (
        "installer_failure_retry_hold"
        if result == "retry_update_unavailable"
        else origin
        if result == "retry_panel_busy"
        else "installer_failure_update_panel"
    )

    # HA's dialog looks up every step with the key captured at opening time.
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{origin}.fix_flow"
    placeholders = {
        **(issue.translation_placeholders or {}),
        **retry["description_placeholders"],
    }
    description = strings[f"{prefix}.step.retry_error.description"].format(
        **placeholders
    )
    error_text = strings[f"{prefix}.error.{retry['errors']['base']}"]
    assert "{retry" not in description
    storage_advice = "does not have enough free storage"
    assert "model-specific WebView update guide" not in description
    updated_links = updated.translation_placeholders or {}
    assert f"({updated_links['repair_url']})" in description
    assert f"({updated_links['learn_more_url']})" in description

    if result == "retry_failed":
        assert storage_advice in description
        client.async_commit_apk.assert_awaited_once()
    else:
        assert storage_advice not in description
        assert "Check how much internal storage is free" not in description
        assert "**Ask the developer** and **Manual**" in description
        client.async_commit_apk.assert_not_awaited()
        assert (
            "still busy"
            if result == "retry_panel_busy"
            else "update control is unavailable"
        ) in error_text

    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await admin.post(url, json={})
    assert response.status == 200
    returned = await response.json()
    assert returned["type"] == "menu"
    assert returned["flow_id"] == menu["flow_id"]
    if result == "retry_panel_busy":
        assert returned["step_id"] == "init"
        return

    description = strings[f"{prefix}.step.{returned['step_id']}.description"].format(
        **{
            **(issue.translation_placeholders or {}),
            **returned["description_placeholders"],
        }
    )
    assert "model-specific WebView update guide" not in description
    assert f"({updated_links['repair_url']})" in description
    assert f"({updated_links['learn_more_url']})" in description
    if result == "retry_failed":
        assert storage_advice in description
    else:
        assert "update control is unavailable" in description
        assert "storage" not in description

    assert returned["menu_options"] == [
        "retry",
        "support",
        "clear_error",
    ]
    assert (
        strings[f"{prefix}.step.{returned['step_id']}.menu_options.support"]
        == "Ask the developer"
    )
    await admin.post(url, json={"next_step_id": "support"})
    report = await admin.post(url, json={"how_to_report": "manual"})
    assert report.status == 200
    report_text = report_field(await report.json())
    if result == "retry_failed":
        assert "install failed: storage full" in report_text
    else:
        assert result in report_text

    response = await admin.post(url, json={})
    assert response.status == 200
    reopened = await response.json()
    assert reopened["flow_id"] == menu["flow_id"]
    assert reopened["step_id"] == returned["step_id"]
    assert reopened["description_placeholders"] == returned["description_placeholders"]


@pytest.mark.parametrize(
    "historical", ["matching", "typed_hold", "moved", "other_error"]
)
async def test_archived_opaque_helper_retry_reopens_actionable_repair_at_setup(
    hass: HomeAssistant, hass_client: Any, hass_storage: dict[str, Any], historical: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="panel-entry",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    reason = "Test panel refused the update: install failed: daemon install failed"
    error = f"Traceback (most recent call last):\n_UpdateRefusalError: {reason}\n"
    prior = {
        "kind": "update",
        "entry_id": entry.entry_id,
        "address": "panel.local",
        "reason": reason,
        "translation_key": "update_refused_by_panel",
        "target_version": "1.1.0-rc1 build 2732",
        "exception": error,
    }
    latest = {
        "kind": "retry_hold",
        "entry_id": entry.entry_id,
        "previous": entry.entry_id,
        "address": "panel.local",
        "reason": "retry_failed",
        "exception": error,
    }
    if historical == "typed_hold":
        latest["reason"] = "retry_release_changed"
    elif historical == "moved":
        latest["address"] = "other-panel.local"
    elif historical == "other_error":
        latest["exception"] = "RuntimeError: release download failed"
    store_key = f"{DOMAIN}.failure_repairs"
    hass_storage[store_key] = {
        "version": 1,
        "minor_version": 1,
        "key": store_key,
        "data": {issue_id: {"events": [prior, latest]}},
    }
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="installer_failure_retry_hold",
        translation_placeholders={"panel": entry.title},
        data={"key": issue_id},
    )
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    if historical != "matching":
        assert issue.translation_key == "installer_failure_retry_hold"
        return
    assert issue.translation_key == "installer_failure_update_panel"
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    menu = await response.json()
    guidance = menu["description_placeholders"]["panel_install_guidance"]
    assert "Check how much internal storage is free" in guidance
    assert "ran out" not in guidance
    assert "retry" in menu["menu_options"]
    assert reason in await async_support_report(hass, issue_id)


@pytest.mark.usefixtures("delivery")
@pytest.mark.parametrize("verified", [False, True], ids=["unverified", "verified"])
async def test_unknown_helper_reply_waits_for_verified_target(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    update_clock: SimpleNamespace,  # noqa: F811 - request the imported pytest fixture
    verified: bool,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    entity, client = _entity(hass)
    message = "install outcome unknown: streamed input released"
    result = parse_panel_install_status(
        json.dumps(
            {
                "running": False,
                "component": "APK",
                "message": message,
                "presentation": {
                    "code": "install-retryable-failure",
                    "params": {"component": "apk", "install_reason": "unknown_reply"},
                },
            }
        ).encode()
    )

    async def commit(_token: str) -> None:
        client.async_get_panel_install_status.return_value = result
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=result, error=None
        )

    async def refresh() -> None:
        if verified and update_clock.seconds >= 2:
            _restart_into(entity, client, 772)
            await entity.coordinator.async_request_refresh()

    client.async_commit_apk.side_effect = commit
    entity._update_coordinator.async_request_refresh = AsyncMock()
    entity.coordinator.async_request_refresh = AsyncMock(side_effect=refresh)
    adb_install = _authorized_adb(entity, client, monkeypatch)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    if verified:
        await entity.async_install(None, backup=False)
        assert entity.installed_version == "0.9.7-rc4 build 772"
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    else:
        with pytest.raises(HomeAssistantError, match=message):
            await entity.async_install(None, backup=False)
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert (
            issue is not None
            and issue.translation_key == "installer_failure_update_panel"
        )
        report = await async_support_report(hass, issue_id)
        assert ".install_reason: unknown_reply" in report
        assert message in report
    assert update_clock.seconds >= 2
    adb_install.assert_not_awaited()
    client.async_commit_apk.assert_awaited_once()


@pytest.mark.usefixtures("delivery")
@pytest.mark.parametrize(
    "after_relaunch",
    [
        None,
        "old_build",
        "wrong_package",
        "wrong_code",
        "home_pending",
        "verified",
        "new_ambiguity",
        "definite_failure",
        "legacy_refusal",
        "legacy_verified",
        "early_refusal",
        "self_restart",
    ],
    ids=[
        "offline",
        "late-relaunch",
        "wrong-package",
        "wrong-code",
        "home-pending",
        "verified",
        "new-ambiguity",
        "definite-failure",
        "legacy-refusal",
        "legacy-verified",
        "early-refusal",
        "self-restart",
    ],
)
async def test_staged_ambiguity_survives_health_loss(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    added: list[Any],  # noqa: F811 - request the imported pytest fixture
    update_clock: SimpleNamespace,  # noqa: F811 - request the imported pytest fixture
    after_relaunch: str | None,
) -> None:
    """Keep the helper result if the app drops it before proving completion."""
    early = after_relaunch in ("early_refusal", "self_restart")
    legacy = early or after_relaunch in ("legacy_refusal", "legacy_verified")
    entity, client = _entity(hass, version="1.0.11" if legacy else NAME)
    client.async_commit_apk.return_value = None  # Legacy panel omits an attempt ID.
    entity_id = await _register_update(hass, entity, added)
    sessions = async_get_sessions(hass)
    request.addfinalizer(lambda: sessions.clear_restart_notice("entry-id"))
    coordinator = entity.coordinator
    coordinator.reachable = True
    before = coordinator.data
    message = "install outcome unknown: daemon disconnected after staging"
    operation = parse_panel_install_status(
        json.dumps(
            {
                "running": False,
                "component": "APK",
                "message": message,
                "presentation": {
                    "code": "install-retryable-failure",
                    "params": {"component": "apk", "install_reason": "unknown_reply"},
                },
            }
        ).encode()
    )
    message_after_relaunch, reason_after_relaunch = {
        "new_ambiguity": (
            "install outcome unknown: installer restart",
            "unknown_reply",
        ),
        "definite_failure": ("install failed: insufficient free storage", "no_space"),
    }.get(after_relaunch, (message, "unknown_reply"))
    relaunched = False
    observed_ambiguity = False

    async def read_install_status() -> PanelInstallStatus:
        nonlocal observed_ambiguity
        if relaunched and (early or after_relaunch == "legacy_refusal"):
            return PanelInstallStatus(
                False,
                "APK",
                message=(
                    "update not installed: cancelled on the panel or refused by its "
                    "package verifier (INSTALL_FAILED_ABORTED: User rejected "
                    "permissions)"
                ),
            )
        if relaunched and after_relaunch in ("new_ambiguity", "definite_failure"):
            return replace(
                operation,
                message=message_after_relaunch,
                install_reason=reason_after_relaunch,
            )
        if client.async_commit_apk.await_count != 1 or relaunched:
            return PanelInstallStatus(running=False, component="")
        if update_clock.seconds >= 2:
            raise CannotConnectError
        if early:
            return PanelInstallStatus(running=True, component="APK")
        observed_ambiguity = True
        return operation

    async def refresh() -> None:
        nonlocal relaunched
        if after_relaunch == "self_restart" and update_clock.seconds >= 2:
            relaunched = True
        available = update_clock.seconds < 2 or relaunched
        coordinator.reachable = coordinator.last_update_success = available
        if not relaunched or after_relaunch in (
            "old_build",
            "new_ambiguity",
            "definite_failure",
            "legacy_refusal",
        ):
            return
        coordinator.data = replace(
            before,
            health=replace(
                before.health,
                build="2000",
                version=NAME,
                version_code=771 if after_relaunch == "wrong_code" else 772,
                package=(
                    "com.example.foreign"
                    if after_relaunch == "wrong_package"
                    else before.health.package
                ),
            ),
        )

    async def try_relaunch(*_args: Any) -> bool:
        nonlocal relaunched
        # Exercise both the restart after a minute away and the second wait.
        relaunched = after_relaunch is not None and (
            early or update_clock.seconds >= 240
        )
        return relaunched

    relaunch = AsyncMock(side_effect=try_relaunch)
    monkeypatch.setattr(update_staging, "async_relaunch_stopped_app", relaunch)
    client.async_get_panel_install_status.side_effect = read_install_status
    coordinator.async_request_refresh = AsyncMock(side_effect=refresh)
    entity._update_coordinator.async_request_refresh = AsyncMock()
    if early or after_relaunch == "home_pending":
        client.async_get_status.return_value = replace(
            client.async_get_status.return_value, home_ui={"state": "waiting"}
        )

    issue_id = panel_failure_issue_id("update:entry-id")
    issues = ir.async_get(hass)

    async def install() -> None:
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )

    if early:
        # The new app is running, but HOME is not ready. Its refusal is unrelated.
        with pytest.raises(HomeAssistantError) as error:
            await install()
        assert await async_unproven_app_builds(hass, ["entry-id"])
        assert error.value.translation_key == "update_not_complete"
    elif after_relaunch in ("verified", "legacy_verified"):
        await install()
        assert entity.installed_version == "0.9.7-rc4 build 772"
        assert issues.async_get_issue(DOMAIN, issue_id) is None
        # A build the panel proved stops no other panel's automatic update.
        assert not await async_unproven_app_builds(hass, ["entry-id"])
    else:
        with pytest.raises(HomeAssistantError) as error:
            await install()
        if after_relaunch == "legacy_refusal":
            assert await async_unproven_app_builds(hass, ["entry-id"])
        assert message_after_relaunch in str(error.value)
        assert error.value.translation_key == "update_failed_on_panel"
        issue = issues.async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.translation_key == "installer_failure_update_panel"
        report = await async_support_report(hass, issue_id)
        assert f".install_reason: {reason_after_relaunch}" in report
        assert message_after_relaunch in report

    assert observed_ambiguity == (not early)
    assert relaunched == (after_relaunch is not None)
    assert relaunch.await_count == {"self_restart": 0, "early_refusal": 1}.get(
        after_relaunch, 2
    )
    client.async_commit_apk.assert_awaited_once()

    if after_relaunch is None:
        # A second delivery with an empty operation slot owns its own result.
        coordinator.async_request_refresh = AsyncMock()
        coordinator.reachable = coordinator.last_update_success = True
        with pytest.raises(HomeAssistantError) as error:
            await install()
        assert error.value.translation_key == "update_not_complete"
        assert client.async_commit_apk.await_count == 2
        # Sent and never proven: what stops the other panels' automatic update.
        builds = await async_unproven_app_builds(hass, ["entry-id"])
        assert {build.version for build in builds["entry-id"]} == {"0.9.7-rc4"}


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize("cleared", [False, True])
async def test_install_success_preserves_a_distinct_unanswered_apk(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
    cleared: bool,
) -> None:
    entity, client = _entity(hass)
    entity_id = await _register_update(hass, entity, added)
    installed = feed_release_artifact(_build(772))
    assert installed.descriptor is not None
    unanswered = replace(
        installed,
        sha256="f" * 64,
        descriptor=replace(installed.descriptor, apk_sha256="f" * 64),
    )
    await async_record_apk_submission(
        hass, "entry-id", entity._offer.label(unanswered), unanswered
    )
    if cleared:
        await async_clear_failure(hass, panel_failure_issue_id("update:entry-id"))
    else:
        await async_record_apk_submission(
            hass, "entry-id", entity._offer.label(installed), installed
        )
        await async_clear_update_failure_if_installed(
            hass,
            "entry-id",
            installed.version,
            772,
            installed_package=installed.descriptor.package_id,
            read_home_proof=AsyncMock(
                return_value=PanelStatus(
                    0, 0, home_ui={"state": "ready"}, install_capability="api"
                )
            ),
        )
        assert (
            len((await async_unproven_app_builds(hass, ["entry-id"]))["entry-id"]) == 2
        )
    _restart_into(entity, client, 772)
    await hass.services.async_call(
        UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
    )
    assert entity.installed_version == "0.9.7-rc4 build 772"
    hass.data.pop(_DATA_KEY)
    # A subsequent health-only proof cannot mistake the running APK for A.
    await async_clear_update_failure_if_installed(
        hass,
        "entry-id",
        installed.version,
        772,
        installed_package=installed.descriptor.package_id,
        read_home_proof=client.async_get_status,
        webview_completed=True,
    )
    held = (await async_unproven_app_builds(hass, ["entry-id"])).get("entry-id", set())
    if cleared:
        assert not held
        record = (await _failure_store(hass).load())[
            panel_failure_issue_id("update:entry-id")
        ]
        assert record["owner_cleared"] is True
        assert any(
            event.get("artifact", {}).get("sha256") == unanswered.sha256
            for event in record["events"]
        )
    else:
        assert len(held) == 1
        assert next(iter(held)).matches(unanswered.version, unanswered)


@pytest.mark.usefixtures("repairs_ready")
async def test_concrete_retry_refusal_keeps_earlier_unanswered_apk(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
) -> None:
    entity, _ = _stable_entity(hass)
    await _register_update(hass, entity, added)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None

    await async_record_apk_submission(hass, "entry-id", release.version, release)
    retry = await async_record_apk_submission(
        hass, "entry-id", release.version, release
    )
    await retry.refuse()
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        release.version,
        PanelInstallFailureError(
            "Test panel", "no_space", "The panel ran out of space"
        ),
        artifact=artifact_record(release),
        apk_attempt_scoped=True,
    )

    held = await async_unproven_app_builds(hass, ["entry-id", "missing"])
    assert set(held) == {"entry-id"}
    (build,) = held["entry-id"]
    assert build.matches(release.version, release)
    distinct = replace(
        release, descriptor=replace(release.descriptor, version_code=999)
    )
    assert not build.matches(release.version, distinct)
    assert not build.matches(release.version, replace(release, sha256="f" * 64))


@pytest.mark.usefixtures("repairs_ready")
async def test_saved_proof_settles_its_signed_apk_with_legacy_receipt_fallback(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
) -> None:
    entity, _ = _stable_entity(hass)
    await _register_update(hass, entity, added)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    distinct = replace(
        release,
        sha256="f" * 64,
        descriptor=replace(release.descriptor, apk_sha256="f" * 64),
    )
    for artifact in (release, distinct):
        await async_record_apk_submission(hass, "entry-id", artifact.version, artifact)

    async def prove(artifact: dict[str, Any]) -> None:
        await async_record_update_failure(
            hass,
            "entry-id",
            "Test panel",
            release.version,
            RuntimeError("WebView step unfinished"),
            artifact=artifact,
            app_verified=True,
            raise_issue=False,
        )

    await prove(artifact_record(release))
    held = await async_unproven_app_builds(hass, ["entry-id"])
    (remaining,) = held["entry-id"]
    assert remaining.matches(distinct.version, distinct)
    legacy = artifact_record(distinct)
    del legacy["sha256"]
    await prove(legacy)
    assert not await async_unproven_app_builds(hass, ["entry-id"])


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "interruption",
    ["lost-route", "newer-offer", "no-route", "download", "rollover", "newer-terminal"],
)
async def test_typed_target_survives_retry_without_submission(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
) -> None:
    before, target = "0.9.9", "0.9.10"
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    snapshot = coordinator.data
    initial_health = replace(snapshot.health, version=before)
    coordinator.data = replace(snapshot, health=initial_health)
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=coordinator.data.health)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    resolve_retry = AsyncMock(return_value=release)
    monkeypatch.setattr(repairs, "async_resolve_install_choice", resolve_retry)
    assert entity.latest_version == target
    operation = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"attempt_id":"01234567-89ab-cdef-0123-456789abcdef",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )

    async def commit(_token: str) -> str:
        client.async_get_panel_install_status.return_value = operation
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=operation, error=None
        )
        assert operation.attempt_id is not None
        return operation.attempt_id

    client.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError, match="storage full"):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    # The panel said the install failed: no build is left unproven, so this
    # stops no other panel's automatic update.
    assert not await async_unproven_app_builds(hass, [entry.entry_id])

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()

    if interruption in {"newer-offer", "newer-terminal"}:
        newer = replace(
            release,
            tag="v0.9.11",
            version="0.9.11",
            descriptor=replace(
                release.descriptor, version_name="0.9.11", version_code=103
            ),
        )
        catalogue._candidates[newer.tag, PACKAGE_ID] = newer
        entity.async_write_ha_state()
        assert entity.latest_version == newer.version

    client.async_stage_apk.side_effect = CannotConnectError("route lost")
    client.async_get_panel_install_status.return_value = PanelInstallStatus(
        component="APK", running=False, message="", awaiting_confirmation=False
    )
    entity._update_coordinator.data = PanelUpdateSnapshot(operation=None, error=None)
    # Enough Retries to pass the saved-event cap: each adds a failure and a hold.
    attempts = 8 if interruption == "rollover" else 1
    with monkeypatch.context() as route_patch:
        if interruption == "no-route":
            route_patch.setattr(
                entity,
                "_async_install_route",
                AsyncMock(return_value=(None, None, None)),
            )
        if interruption == "download":
            route_patch.setattr(
                update_staging,
                "async_download_build",
                AsyncMock(side_effect=BuildDownloadError("transfer failed")),
            )
        for _ in range(attempts):
            retry = await _retry(hass, admin, flow)
            assert retry.get("step_id") == "retry_error"
            assert (
                await admin.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
            ).status == 200
    client.async_commit_apk.assert_awaited_once()
    # Nor does a retry that failed before anything was sent.
    assert not await async_unproven_app_builds(hass, [entry.entry_id])

    saved = await async_failure_events(hass, issue_id)
    diagnostic = {
        "no-route": "update_unavailable",
        "download": "release_download_failed",
    }.get(interruption, "update_not_accepted")
    assert saved[-2]["translation_key"] == diagnostic
    assert saved[-1]["kind"] == "retry_hold"
    if interruption == "rollover":
        assert len(saved) == 16
    if interruption in {"newer-offer", "newer-terminal"}:
        assert saved[-2]["target_version"] == "0.9.11"
        resolve_retry.assert_not_awaited()
    # Load the historical sequence back from the private Store, with its last
    # two observations describing the route failure and the Retry hold.
    hass.data.pop(_DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    ready = PanelStatus(0, 0, home_ui={"state": "ready"}, install_capability="api")
    waiting = replace(ready, home_ui={"state": "waiting"})
    exact = replace(initial_health, version=release.version, version_code=102)
    for health, status in ((replace(exact, version_code=101), ready), (exact, waiting)):
        client.async_get_health.return_value = health
        client.async_get_status.return_value = status
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        report = await async_support_report(hass, issue_id)
        assert ".install_reason: no_space" in report
        assert diagnostic in report

    if interruption == "newer-offer":
        # With the newer offer gone, reopening Retry must use the actual
        # unresolved artifact, even though the latest error named 0.9.11.
        del catalogue._candidates[newer.tag, PACKAGE_ID]
        client.async_get_health.return_value = initial_health
        await coordinator.async_refresh()
        entity.async_write_ha_state()
        response = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert response.status == 200
        assert (await _retry(hass, admin, await response.json())).get(
            "step_id"
        ) == "retry_error"
        resolve_retry.assert_awaited_once_with(hass, release.tag)

    if interruption == "newer-terminal":
        client.async_get_health.return_value = initial_health
        await coordinator.async_refresh()
        entity.async_write_ha_state()
        client.async_stage_apk.side_effect = None
        client.async_stage_apk.return_value = replace(
            client.async_stage_apk.return_value, version=newer.version
        )
        operation = parse_panel_install_status(
            b'{"running":false,"component":"APK",'
            b'"message":"install failed: signer mismatch",'
            b'"attempt_id":"11234567-89ab-cdef-0123-456789abcdef",'
            b'"presentation":{"code":"install-retryable-failure",'
            b'"params":{"component":"apk","install_reason":"signature_mismatch"}}}'
        )
        response = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert response.status == 200
        assert (await _retry(hass, admin, await response.json())).get(
            "step_id"
        ) == "retry_error"
        updated = issues.async_get_issue(DOMAIN, issue_id)
        assert updated is not None
        assert (updated.data or {}).get("install_reason") == "signature_mismatch"
        assert client.async_commit_apk.await_count == 2
        client.async_get_health.return_value = exact
        client.async_get_status.return_value = ready
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        exact = replace(exact, version=newer.version, version_code=103)
    else:
        client.async_commit_apk.assert_awaited_once()

    if interruption == "no-route":
        response = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert response.status == 200
        clear_url = f"/api/repairs/issues/fix/{(await response.json())['flow_id']}"
        response = await admin.post(clear_url, json={"next_step_id": "clear_error"})
        assert (await response.json()).get("step_id") == "clear_error"
        result = await admin.post(clear_url, json={})
        assert (await result.json()).get("type") == "create_entry"
    else:
        client.async_get_health.return_value = exact
        client.async_get_status.return_value = ready
        await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert not await async_failure_events(hass, issue_id)
