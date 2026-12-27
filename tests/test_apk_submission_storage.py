"""Exercise APK dispatch and Repair cleanup against real Core storage."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.file import WriteError

from custom_components.panel_assistant import failure_store
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.build_feed import (
    BuildDownloadError,
    feed_release_artifact,
)
from custom_components.panel_assistant.client import (
    normalize_address,
    parse_panel_install_status,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    UpdateRejectedError,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.failure_store import (
    _DATA_KEY,
    UpdateReportStorageError,
    _failure_store,
    async_unproven_app_builds,
)
from custom_components.panel_assistant.feed_coordinator import DATA_STABLE_RELEASE
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_clear_update_failure_if_installed,
    async_failure_events,
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.saved_updates import saved_apk_update
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .test_feed_update import _build, _entity, _restart_into
from .test_panel_install_failure_repair import (
    _register_update,
    _stable_entity,
    added,  # noqa: F401
    delivery,  # noqa: F401
    repairs_ready,  # noqa: F401
)


@pytest.fixture
def hass_storage():
    """Disable the plugin's mock so the real Store writes the test config directory."""
    return {}


def _atomic_writer(store):
    """Return the real filesystem boundary for either Core storage IO layout."""
    if hasattr(store, "_io"):
        return store._io, "_write"
    return store, "_write_prepared_data"


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize("failure", ["write-error", "read-only", "stopping"])
async def test_failed_store_write_prevents_commit(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    first_health = coordinator.data.health
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=first_health)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    original_terminal = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"attempt_id":"52fda16b-8cdd-4d5b-90da-967ae374d116",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )
    client.async_commit_apk.return_value = original_terminal.attempt_id
    client.async_get_panel_install_status.return_value = original_terminal

    async def install() -> None:
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )

    with pytest.raises(HomeAssistantError, match="storage full"):
        await install()
    client.async_commit_apk.assert_awaited_once()
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    newer = replace(
        release,
        tag="v0.9.11",
        version="0.9.11",
        descriptor=replace(release.descriptor, version_name="0.9.11", version_code=103),
    )
    catalogue._candidates[newer.tag, PACKAGE_ID] = newer
    entity.async_write_ha_state()
    assert entity.latest_version == newer.version
    client.async_stage_apk.return_value = replace(
        client.async_stage_apk.return_value, version=newer.version
    )

    store = _failure_store(hass).store
    target, name = _atomic_writer(store)
    write = getattr(target, name)
    attempted = asyncio.Event()

    def refuse_successor_marker(mode, data):
        events = json.loads(data)["data"][issue_id]["events"]
        if any(
            event.get("apk_submission") and event["target_version"] == newer.version
            for event in events
        ):
            raise WriteError("fixture failed to persist new APK target")
        write(mode, data)

    async def observe_commit(token):
        attempted.set()
        records = json.loads(
            await hass.async_add_executor_job(Path(store.path).read_text)
        )["data"]
        print(
            "DURABLE_GOAL_AT_COMMIT",
            saved_apk_update(records[issue_id]["events"])["target_version"],
        )
        raise UpdateRejectedError("fixture stops at the commit boundary")

    client.async_commit_apk.side_effect = observe_commit
    if failure == "write-error":
        monkeypatch.setattr(target, name, refuse_successor_marker)
    elif failure == "read-only":
        store.make_read_only()
    else:
        hass.set_state(CoreState.stopping)
    try:
        with pytest.raises(HomeAssistantError):
            await asyncio.wait_for(install(), 10)
    finally:
        if failure == "stopping":
            hass.set_state(CoreState.running)
    assert not attempted.is_set(), "APK commit attempted without a durable target"
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert (
        saved_apk_update(await async_failure_events(hass, issue_id))["target_version"]
        == release.version
    )
    assert (
        saved_apk_update(
            json.loads(await hass.async_add_executor_job(Path(store.path).read_text))[
                "data"
            ][issue_id]["events"]
        )["target_version"]
        == release.version
    )


def _pause_after_conditional_report_staging(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, report_path: str
) -> tuple[asyncio.Event, Event]:
    staged = asyncio.Event()
    resume = Event()
    stage = failure_store._stage_conditional_report

    def stage_then_pause(path: str, data: dict[str, Any]) -> str:
        temporary = stage(path, data)
        if path == report_path:
            hass.loop.call_soon_threadsafe(staged.set)
            assert resume.wait(10)
        return temporary

    monkeypatch.setattr(failure_store, "_stage_conditional_report", stage_then_pause)
    return staged, resume


@pytest.mark.usefixtures("repairs_ready")
@pytest.mark.parametrize("retirement", ["keep-report", "owner-clear", "cancel"])
async def test_retired_completion_during_staging_preserves_goal(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    retirement: str,
    added: list[Any],  # noqa: F811
) -> None:
    entity, _ = _stable_entity(hass)
    await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    catalogue = entity._offer.release
    assert catalogue is not None
    artifact = catalogue.artifact_for(PACKAGE_ID)
    assert artifact is not None and artifact.descriptor is not None
    await async_record_apk_submission(hass, entry.entry_id, artifact.version, artifact)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    await async_restore_update_failure(hass, entry.entry_id)
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None

    hass.data.pop(_DATA_KEY)
    original = await async_failure_events(hass, issue_id)
    staged, resume = _pause_after_conditional_report_staging(
        hass, monkeypatch, _failure_store(hass).store.path
    )
    valid_proof = True

    clear = asyncio.create_task(
        async_clear_update_failure_if_installed(
            hass,
            entry.entry_id,
            artifact.version,
            artifact.descriptor.version_code,
            installed_package=PACKAGE_ID,
            app_completed=True,
            is_current=lambda: valid_proof,
        )
    )
    explicit = None
    try:
        await asyncio.wait_for(staged.wait(), 10)
        valid_proof = False
        if retirement == "owner-clear":
            explicit = asyncio.create_task(async_clear_failure(hass, issue_id))
            await asyncio.sleep(0)
        elif retirement == "cancel":
            clear.cancel()
            await asyncio.sleep(0)
            assert not clear.done()
    finally:
        resume.set()
    if retirement == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await clear
    else:
        await clear
    if explicit is not None:
        await explicit
    else:
        assert registry.async_get_issue(DOMAIN, issue_id) is not None

    hass.data.pop(_DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    durable = await async_failure_events(hass, issue_id)
    if explicit is not None:
        assert durable == []
        assert registry.async_get_issue(DOMAIN, issue_id) is None
    else:
        assert durable == original
        assert registry.async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "change",
    [
        "before-publish-reachability",
        "before-publish-address",
        "after-publish",
        "publish-refused",
        "legacy-prepared",
    ],
)
async def test_conditional_repair_clear_at_atomic_publish(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    health = coordinator.data.health
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=health)
    catalogue = entity._offer.release
    assert catalogue is not None
    artifact = catalogue.artifact_for(PACKAGE_ID)
    assert artifact is not None and artifact.descriptor is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    original_terminal = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"attempt_id":"52fda16b-8cdd-4d5b-90da-967ae374d116",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )
    client.async_commit_apk.return_value = original_terminal.attempt_id
    client.async_get_panel_install_status.return_value = original_terminal
    with pytest.raises(HomeAssistantError, match="storage full"):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    client.async_commit_apk.assert_awaited_once()
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    registry = ir.async_get(hass)
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and (issue.data or {}).get("install_reason") == "no_space"

    client.async_get_health.return_value = replace(
        health, version=artifact.version, version_code=artifact.descriptor.version_code
    )
    ready = PanelStatus(0, 0, home_ui={"state": "ready"}, install_capability="api")
    client.async_get_status.return_value = ready
    original_data = dict(entry.data)
    original_events = await async_failure_events(hass, issue_id)
    store = _failure_store(hass).store
    report_path = store.path
    atomic_replace = failure_store.os.replace

    async def restart_report():
        hass.data.pop(_DATA_KEY)
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        await async_restore_update_failure(hass, entry.entry_id)
        return registry.async_get_issue(DOMAIN, issue_id)

    with monkeypatch.context() as patch:
        if change.startswith("before-publish"):
            staged, resume = _pause_after_conditional_report_staging(
                hass, patch, report_path
            )
            refresh = asyncio.create_task(coordinator.async_refresh())
            try:
                await asyncio.wait_for(staged.wait(), 10)
                if change == "before-publish-address":
                    hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_ADDRESS: "moved.local"}
                    )
                else:
                    coordinator.reachable = False
            finally:
                resume.set()
            await asyncio.wait_for(refresh, 10)
            if change == "before-publish-address":
                hass.config_entries.async_update_entry(entry, data=original_data)
        elif change == "legacy-prepared":
            # The previous format carried the sole valid report in this slot.
            records = json.loads(
                await hass.async_add_executor_job(Path(report_path).read_text)
            )["data"]
            records["_pending_conditional_clear"] = {
                "issue_id": issue_id,
                "record": records.pop(issue_id),
            }
            await store.async_save(records)
        else:
            attempted = False

            def observe_replace(source, destination, *args, **kwargs):
                nonlocal attempted
                if destination != report_path:
                    return atomic_replace(source, destination, *args, **kwargs)
                attempted = True
                if change == "publish-refused":
                    raise OSError("fixture blocks atomic report publication")
                atomic_replace(source, destination, *args, **kwargs)
                coordinator.reachable = False

            patch.setattr(failure_store.os, "replace", observe_replace)
            await coordinator.async_refresh()
            assert attempted, "the final report publish boundary was not reached"

        if change == "after-publish":
            assert registry.async_get_issue(DOMAIN, issue_id) is None
            assert await async_failure_events(hass, issue_id) == []
            assert await restart_report() is None, (
                "retiring proof revived the already cleared Repair"
            )
            assert await async_failure_events(hass, issue_id) == []
            client.async_commit_apk.assert_awaited_once()
            return
        assert registry.async_get_issue(DOMAIN, issue_id) is not None
        assert await async_failure_events(hass, issue_id) == original_events
        restored = await restart_report()
        assert restored is not None, "retired proof erased the durable APK Repair"
        assert (restored.data or {}).get("install_reason") == "no_space"
        goal = saved_apk_update(await async_failure_events(hass, issue_id))
        assert goal is not None and goal.get("target_version") == artifact.version
        descriptor = goal["artifact"]["descriptor"]
        assert descriptor["version_code"] == artifact.descriptor.version_code
        assert descriptor["package_id"] == PACKAGE_ID

    client.async_get_status.return_value = replace(ready, home_ui={"state": "waiting"})
    await coordinator.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    client.async_get_status.return_value = ready
    await coordinator.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    assert await restart_report() is None
    assert await async_failure_events(hass, issue_id) == []
    client.async_commit_apk.assert_awaited_once()


@pytest.mark.usefixtures("delivery", "repairs_ready")
async def test_a_restart_keeps_an_older_send_settled_beside_a_newer_failed_update(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
) -> None:
    """The panel runs a build between one it never answered and one that failed."""
    entity, client = _entity(hass)
    entity_id = await _register_update(hass, entity, added)
    issue_id = panel_failure_issue_id("update:entry-id")
    older, newer = (
        feed_release_artifact(replace(_build(code), version_name=name))
        for code, name in ((771, "0.9.7-rc3"), (800, "0.9.8"))
    )
    # The unclear answer stands in for the request: ending one ends both.
    await async_record_apk_submission(hass, "entry-id", "0.9.7-rc3 build 771", older)
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        "0.9.7-rc3 build 771",
        PanelInstallFailureError("Test panel", "unknown_reply", "No clear answer"),
        artifact=artifact_record(older),
        apk_attempt_scoped=True,
    )
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        "0.9.8 build 800",
        BuildDownloadError("transfer failed"),
        artifact=artifact_record(newer),
        apk_attempt_scoped=True,
    )
    assert await async_unproven_app_builds(hass, ["entry-id"])

    _restart_into(entity, client, 772)
    await hass.services.async_call(
        UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
    )
    assert entity.installed_version == "0.9.7-rc4 build 772"

    registry = ir.async_get(hass)
    for repair_was_saved in (True, False):
        hass.data.pop(_DATA_KEY)
        if not repair_was_saved:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
        await async_restore_update_failure(hass, "entry-id")
        assert not await async_unproven_app_builds(hass, ["entry-id"])
        assert registry.async_get_issue(DOMAIN, issue_id) is not None
        assert "0.9.8 build 800" in await async_support_report(hass, issue_id)


@pytest.mark.parametrize("persistent", [False, True], ids=["transient", "persistent"])
async def test_retracting_unsent_apk_handles_write_failure(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    added: list[Any],  # noqa: F811
    persistent: bool,
) -> None:
    entity, _ = _stable_entity(hass)
    await _register_update(hass, entity, added)
    catalogue = entity._offer.release
    assert catalogue is not None
    artifact = catalogue.artifact_for(PACKAGE_ID)
    assert artifact is not None
    issue_id = panel_failure_issue_id("update:entry-id")
    submission = await async_record_apk_submission(
        hass, "entry-id", artifact.version, artifact
    )
    store = _failure_store(hass).store
    target, name = _atomic_writer(store)
    write = getattr(target, name)
    failed_writes = 0

    def fail_retraction(mode, data):
        nonlocal failed_writes
        if persistent or not failed_writes:
            failed_writes += 1
            raise WriteError("could not retract pending target")
        write(mode, data)

    with monkeypatch.context() as patch:
        patch.setattr(target, name, fail_retraction)
        if persistent:
            with pytest.raises(UpdateReportStorageError, match="could not save"):
                await asyncio.wait_for(submission.discard(), 5)
        else:
            await asyncio.wait_for(submission.discard(), 5)
    hass.data.pop(_DATA_KEY)
    if persistent:
        assert failed_writes == 2
        assert saved_apk_update(await async_failure_events(hass, issue_id)) is not None
    else:
        assert failed_writes == 1
        assert await async_failure_events(hass, issue_id) == []


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize("ambiguous", [False, True], ids=["definite", "ambiguous"])
async def test_owner_clear_while_successor_submission_waits(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    hass_client: Any,
    ambiguous: bool,
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    first_health = coordinator.data.health
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=first_health)
    catalogue = entity._offer.release
    assert catalogue is not None
    release = catalogue.artifact_for(PACKAGE_ID)
    assert release is not None and release.descriptor is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    original_terminal = parse_panel_install_status(
        b'{"running":false,"component":"APK","message":"install failed: storage full",'
        b'"attempt_id":"52fda16b-8cdd-4d5b-90da-967ae374d116",'
        b'"presentation":{"code":"install-retryable-failure",'
        b'"params":{"component":"apk","install_reason":"no_space"}}}'
    )
    client.async_commit_apk.return_value = original_terminal.attempt_id
    client.async_get_panel_install_status.return_value = original_terminal

    async def install() -> None:
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )

    with pytest.raises(HomeAssistantError, match="storage full"):
        await install()
    client.async_commit_apk.assert_awaited_once()
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    newer = replace(
        release,
        tag="v0.9.11",
        version="0.9.11",
        descriptor=replace(release.descriptor, version_name="0.9.11", version_code=103),
    )
    catalogue._candidates[newer.tag, PACKAGE_ID] = newer
    entity.async_write_ha_state()
    assert entity.latest_version == newer.version
    client.async_stage_apk.return_value = replace(
        client.async_stage_apk.return_value, version=newer.version
    )

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = (await response.json())["flow_id"]
    url = f"/api/repairs/issues/fix/{flow}"
    response = await admin.post(url, json={"next_step_id": "clear_error"})
    assert response.status == 200
    assert (await response.json())["step_id"] == "clear_error"
    hold_transport = asyncio.Event()
    requested = asyncio.Event()

    async def hold_commit(_token):
        requested.set()
        await hold_transport.wait()
        if ambiguous:
            raise CannotConnectError("commit reply lost")
        raise UpdateRejectedError("panel refused the APK before it committed")

    client.async_commit_apk.side_effect = hold_commit
    pending = asyncio.create_task(install())
    try:
        await asyncio.wait_for(requested.wait(), 5)
        assert (
            saved_apk_update(await async_failure_events(hass, issue_id))[
                "target_version"
            ]
            == newer.version
        )
        response = await admin.post(url, json={})
        assert response.status == 200
        assert (await response.json())["type"] == "create_entry"
        assert issues.async_get_issue(DOMAIN, issue_id) is None
        live_store = hass.data.pop(_DATA_KEY)
        try:
            events = await async_failure_events(hass, issue_id)
            on_disk = saved_apk_update(events)
            assert on_disk is not None, (
                "manual clear dropped the target with commit waiting"
            )
            assert on_disk["target_version"] == newer.version
            assert events == [on_disk]
            assert "install_reason" not in on_disk
            await async_restore_update_failure(hass, entry.entry_id)
            assert issues.async_get_issue(DOMAIN, issue_id) is None
        finally:
            hass.data[_DATA_KEY] = live_store
    finally:
        hold_transport.set()
        with pytest.raises(HomeAssistantError):
            await pending

    hass.data.pop(_DATA_KEY)
    events = await async_failure_events(hass, issue_id)
    assert any(event.get("apk_submission") is True for event in events) is ambiguous
    assert all(event.get("install_reason") != "no_space" for event in events)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
