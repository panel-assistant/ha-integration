"""Registered update and Repair callers retain the exact APK transaction."""

import json
from asyncio import CancelledError, current_task, sleep
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import (
    repairs,
    update,
    update_progress,
    update_staging,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
    InstallOutcome,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    PanelInstallStatus,
    normalize_address,
    parse_panel_install_status,
    parse_update_start_response,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    UpdateApprovalRequiredError,
)
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.failure_store import (
    _DATA_KEY,
    async_setup_update_pending,
)
from custom_components.panel_assistant.feed_coordinator import DATA_STABLE_RELEASE
from custom_components.panel_assistant.identity import (
    accept_health,
    adopt_moved_identity,
)
from custom_components.panel_assistant.identity_records import (
    CONF_INSTALL_IDENTITY,
    CONF_LEGACY_DID,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update_coordinator import PanelUpdateSnapshot

from .test_panel_install_failure_repair import (
    _authorized_adb,
    _register_update,
    _retry,
    _stable_entity,
    added,  # noqa: F401
    delivery,  # noqa: F401
    repairs_ready,  # noqa: F401
)
from .test_update import _connection_refused


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "prior_pending", [False, True], ids=["first-attempt", "older-lost-reply"]
)
async def test_typed_refusal_only_settles_its_own_same_goal_submission(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    prior_pending: bool,
) -> None:
    entity, client = _stable_entity(hass)
    entity_id = await _register_update(hass, entity, added)
    entry_id = "entry-id"
    if prior_pending:
        client.async_commit_apk.side_effect = CannotConnectError("commit reply lost")
        with pytest.raises(HomeAssistantError, match="did not accept"):
            await hass.services.async_call(
                UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
            )
        assert await async_setup_update_pending(hass, entry_id)

    refusal = "install failed: signer mismatch"
    attempt_id = "9dd911c3-54a1-4203-9211-f388cb6961d6"

    async def commit(_token: str) -> str:
        client.async_get_panel_install_status.return_value = parse_panel_install_status(
            json.dumps(
                {
                    "component": "APK",
                    "running": False,
                    "message": refusal,
                    "attempt_id": attempt_id,
                    "presentation": {
                        "code": "install-retryable-failure",
                        "params": {
                            "component": "apk",
                            "install_reason": "signature_mismatch",
                        },
                    },
                }
            ).encode()
        )
        return attempt_id

    client.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError, match=refusal):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )

    assert client.async_commit_apk.await_count == 1 + prior_pending
    issue_id = panel_failure_issue_id(f"update:{entry_id}")
    assert ".install_reason: signature_mismatch" in await async_support_report(
        hass, issue_id
    )
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    menu = await response.json()
    assert "clear_error" in menu["menu_options"], menu
    url = f"/api/repairs/issues/fix/{menu['flow_id']}"
    response = await admin.post(url, json={"next_step_id": "clear_error"})
    assert (await response.json())["step_id"] == "clear_error"
    response = await admin.post(url, json={})
    assert (await response.json())["type"] == "create_entry"

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert await async_setup_update_pending(hass, entry_id) is prior_pending


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    ("response_mode", "first_code", "second_code", "disposition"),
    [
        ("interrupted-stage", 102, 103, "first"),
        ("interrupted-before-submission-save", 102, 103, "first"),
        ("interrupted-submission-save", 102, 103, "first"),
        ("interrupted-commit", 102, 103, "second"),
        ("interrupted-rejection-save", 102, 103, "first"),
        ("commit-denied", 103, 102, "first"),
        ("address-changed-before-commit", 103, 102, "first"),
        ("address-changed-while-staging", 103, 102, "first"),
        ("identity-mismatch", 102, 103, "first"),
        ("identity-rekey", 102, 103, "first"),
        ("adb-identity-mismatch", 102, 103, "first"),
        ("adb-identity-rekey", 102, 103, "first"),
        ("connect-not-sent", 103, 102, "first"),
        ("untyped", 102, 103, "second"),
        ("untyped", 103, 102, "second"),
        ("future-reason", 103, 102, "second"),
        ("unknown-reply", 102, 103, "second"),
        ("progress", 103, 102, "second"),
        ("awaiting", 102, 103, "second"),
        ("absent", 103, 102, "second"),
        ("lost-ack", 102, 103, "second"),
        ("lost-ack", 103, 102, "second"),
        ("malformed-ack", 103, 102, "second"),
        ("untyped", 102, 103, "clear"),
        ("untyped", 102, 103, "rollover"),
        ("adb-before-install", 102, 103, "first"),
        ("adb-result-lost", 102, 103, "second"),
        ("adb-manager-refused", 102, 103, "second"),
        ("stage-lost", 102, 103, "verified-successor"),
    ],
)
async def test_dispatched_repair_target(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    response_mode: str,
    first_code: int,
    second_code: int,
    disposition: str,
) -> None:
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    initial = coordinator.data
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    identity_changes = "identity-" in response_mode
    original_identity = "a" * 64
    next_identity = "b" * 64
    legacy_identity = "c" * 64
    if identity_changes:
        hass.config_entries.async_update_entry(
            entry,
            unique_id=original_identity,
            data={
                **entry.data,
                CONF_INSTALL_IDENTITY: True,
                CONF_LEGACY_DID: legacy_identity,
            },
        )
        initial = replace(
            initial,
            health=replace(
                initial.health,
                discovery_id=original_identity,
                legacy_discovery_id=legacy_identity,
                installation_identity=True,
            ),
        )
        coordinator.data = initial
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=initial.health)
    adb_install = None
    if response_mode.startswith("adb-"):
        adb_install = _authorized_adb(entity, client, monkeypatch)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: client.address.stored_value}
        )
    ready = PanelStatus(0, 0, home_ui={"state": "ready"}, install_capability="api")
    waiting = replace(ready, home_ui={"state": "waiting"})
    catalogue = entity._offer.release
    assert catalogue is not None
    first = catalogue.artifact_for(PACKAGE_ID)
    assert first is not None and first.descriptor is not None
    first = replace(
        first, descriptor=replace(first.descriptor, version_code=first_code)
    )
    catalogue._candidates[first.tag, PACKAGE_ID] = first
    second = replace(
        first,
        tag="v0.9.11",
        version="0.9.11",
        descriptor=replace(
            first.descriptor, version_name="0.9.11", version_code=second_code
        ),
    )
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    resolve_retry = AsyncMock(return_value=first)
    monkeypatch.setattr(repairs, "async_resolve_install_choice", resolve_retry)
    entity.async_write_ha_state()
    assert hass.states.get(entity_id).attributes["latest_version"] == first.version

    def status(
        message: str, reason: str | None = None, *, component: str = "APK"
    ) -> PanelInstallStatus:
        params = {"component": component.lower()}
        if reason is not None:
            params["install_reason"] = reason
        return parse_panel_install_status(
            json.dumps(
                {
                    "component": component,
                    "running": False,
                    "message": message,
                    "presentation": {
                        "code": "install-retryable-failure",
                        "params": params,
                    },
                }
            ).encode()
        )

    def observe(operation: PanelInstallStatus | None) -> None:
        if operation is None:
            client.async_get_panel_install_status.side_effect = CannotConnectError(
                "status absent"
            )
        else:
            client.async_get_panel_install_status.return_value = operation
            client.async_get_panel_install_status.side_effect = None
        entity._update_coordinator.data = PanelUpdateSnapshot(
            operation=operation, error=None
        )

    commit_tokens: list[str] = []

    async def commit(token: str) -> None:
        commit_tokens.append(token)
        observe(status("install failed: storage full", "no_space"))

    client.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError, match="storage full"):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)
    catalogue._candidates[second.tag, PACKAGE_ID] = second
    entity.async_write_ha_state()
    assert hass.states.get(entity_id).attributes["latest_version"] == second.version
    client.async_stage_apk.return_value = replace(
        client.async_stage_apk.return_value, token="second-apk", version=second.version
    )
    observe(None)
    monkeypatch.setattr(update_progress, "_ANDROID_CONFIRMATION_MAX_SECONDS", 0)

    async def second_commit(token: str) -> None:
        commit_tokens.append(token)
        if response_mode == "interrupted-commit":
            raise CancelledError("caller cancelled during dispatch")
        if response_mode in {"commit-denied", "interrupted-rejection-save"}:
            raise UpdateApprovalRequiredError("approval required")
        if response_mode == "connect-not-sent":
            raise _connection_refused()
        if identity_changes or response_mode in {
            "lost-ack",
            "address-changed-before-commit",
        }:
            raise CannotConnectError("commit response did not arrive")
        if response_mode == "malformed-ack":
            parse_update_start_response(b'{"status":"future-started"}')
            pytest.fail("An unknown acknowledgement must stop the request")
        if response_mode == "typed":
            observe(status("install failed: signer mismatch", "signature_mismatch"))
        elif response_mode == "untyped":
            observe(status("update not confirmed on the panel in time"))
        elif response_mode == "future-reason":
            observe(status("install failed: future failure", "future_helper_reason"))
        elif response_mode == "unknown-reply":
            observe(
                status("install outcome unknown: interrupted exchange", "unknown_reply")
            )
        elif response_mode in {"progress", "awaiting"}:
            observe(
                PanelInstallStatus(
                    component="APK",
                    running=True,
                    awaiting_confirmation=response_mode == "awaiting",
                )
            )
        elif response_mode == "mismatch":
            observe(
                status(
                    "install failed: signer mismatch",
                    "signature_mismatch",
                    component="WebView",
                )
            )
        elif response_mode != "absent":
            pytest.fail(f"Unexpected dispatch for {response_mode}")

    client.async_commit_apk.side_effect = second_commit
    if response_mode == "address-changed-before-commit":
        # The Store save can yield after stage and before the command is sent.
        record_submission = update_staging.async_record_apk_submission

        async def save_then_move(*args: Any) -> Any:
            discard = await record_submission(*args)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: "moved-panel.local"}
            )
            return discard

        monkeypatch.setattr(
            update_staging, "async_record_apk_submission", save_then_move
        )
    if response_mode == "address-changed-while-staging":

        async def stage_then_move(*_args: Any, **_kwargs: Any) -> Any:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: "moved-panel.local"}
            )
            return client.async_stage_apk.return_value

        client.async_stage_apk.side_effect = stage_then_move

    if identity_changes:
        storage = hass.data[_DATA_KEY].store
        save = storage.async_save
        identity_changed = False

        async def save_then_change_identity(records: dict[str, Any]) -> None:
            nonlocal identity_changed
            await save(records)
            event = records[issue_id]["events"][-1]
            if (
                identity_changed
                or not event.get("apk_submission")
                or event["target_version"] != second.version
            ):
                return
            identity_changed = True
            if response_mode.endswith("mismatch"):
                # A linked reinstallation is recognized but cannot take over
                # an entry while the original update still holds the panel.
                health = replace(initial.health, discovery_id=next_identity)
                assert not accept_health(hass, entry, health)
                assert coordinator.identity_mismatch
                assert entry.unique_id == original_identity
            else:
                assert adopt_moved_identity(hass, entry, next_identity, reload=False)
                assert not coordinator.identity_mismatch
                assert entry.unique_id == next_identity
            assert hass.config_entries.async_get_entry(entry.entry_id) is entry

        monkeypatch.setattr(storage, "async_save", save_then_change_identity)
    admin = await hass_client()

    async def open_repair() -> dict[str, Any]:
        result = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert result.status == 200
        return await result.json()

    package_commands = 0
    if adb_install is not None:
        no_lan = replace(ready, install_capability="none")
        coordinator.data = replace(coordinator.data, status=no_lan)
        client.async_get_status.return_value = no_lan
        await entity._async_refresh_route()
        entity.async_write_ha_state()

        async def adb_result(
            *_args: Any, before_install: Any, before_stage: Any = None
        ) -> InstallOutcome:
            nonlocal package_commands
            if before_stage is not None:
                before_stage()
            if response_mode == "adb-before-install":
                raise InstallAdbError(InstallAdbErrorCode.STAGE_VERIFICATION_FAILED)
            await before_install()
            package_commands += 1
            if response_mode == "adb-result-lost":
                raise InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
            return InstallOutcome.REFUSED

        adb_install.side_effect = adb_result
    if response_mode == "stage-lost":
        client.async_stage_apk.side_effect = CannotConnectError("staging route lost")
    interrupted_save = response_mode in {
        "interrupted-before-submission-save",
        "interrupted-submission-save",
    }
    interrupted_retraction = response_mode == "interrupted-rejection-save"
    if interrupted_save or interrupted_retraction:
        storage = hass.data[_DATA_KEY].store
        save = storage.async_save
        install_task = None

        async def stage(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal install_task
            install_task = current_task()
            return client.async_stage_apk.return_value

        async def save_with_cancellation(records: dict[str, Any]) -> None:
            nonlocal install_task
            events = records[issue_id]["events"]
            submitting_second = any(
                event.get("apk_submission")
                and event["target_version"] == second.version
                for event in events
            )
            if install_task is None or (interrupted_retraction and submitting_second):
                await save(records)
                return
            task, install_task = install_task, None
            assert submitting_second is not interrupted_retraction
            # Interrupt on either side of the real atomic write.
            if response_mode == "interrupted-submission-save":
                await save(records)
            task.cancel()
            await sleep(0)
            if response_mode != "interrupted-submission-save":
                await save(records)

        client.async_stage_apk.side_effect = stage
        monkeypatch.setattr(storage, "async_save", save_with_cancellation)
    if response_mode == "interrupted-stage":
        client.async_stage_apk.side_effect = CancelledError(
            "caller cancelled during staging"
        )
    if adb_install is not None:
        with pytest.raises(HomeAssistantError) as refused:
            await hass.services.async_call(
                UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
            )
    elif identity_changes or response_mode == "address-changed-while-staging":
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
            )
    elif response_mode.startswith("interrupted-"):
        with pytest.raises(CancelledError):
            await hass.services.async_call(
                UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
            )
    else:
        retry = await _retry(hass, admin, await open_repair())
        assert retry.get("step_id") == "retry_error"
    if response_mode.startswith("address-changed-"):
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: "panel.local"}
        )
    if identity_changes:
        assert identity_changed
        assert commit_tokens == ["token-1"]
        assert package_commands == 0
        client.async_discard_apk.assert_not_awaited()
        if entry.unique_id != original_identity:
            assert adopt_moved_identity(hass, entry, original_identity, reload=False)
        assert accept_health(hass, entry, initial.health)
    expected_tokens = (
        ["token-1"]
        if identity_changes
        or interrupted_save
        or response_mode.startswith("address-changed-")
        or response_mode in {"stage-lost", "interrupted-stage"}
        else ["token-1", "second-apk"]
    )
    if adb_install is not None:
        assert adb_install.await_count == 1, str(refused.value)
        assert commit_tokens == ["token-1"]
    elif response_mode == "connect-not-sent":
        assert commit_tokens == [*expected_tokens, "second-apk"]
    else:
        assert commit_tokens == expected_tokens
    report = await async_support_report(hass, issue_id)
    assert report and ".install_reason: no_space" in report
    if response_mode == "typed":
        assert ".install_reason: signature_mismatch" in report
    if response_mode == "untyped":
        assert "update not confirmed on the panel in time" in report
    if response_mode == "future-reason":
        assert "install failed: future failure" in report
    if response_mode == "unknown-reply":
        assert "install outcome unknown: interrupted exchange" in report
    if response_mode == "mismatch":
        assert ".install_reason: signature_mismatch" not in report
    if response_mode in {"progress", "awaiting", "absent", "mismatch"}:
        assert "update_not_complete" in report

    if disposition == "rollover":
        resolve_retry.return_value = second
        client.async_stage_apk.side_effect = CannotConnectError("later route lost")
        for _ in range(10):
            retry = await _retry(hass, admin, await open_repair())
            assert retry.get("step_id") == "retry_error"
        assert client.async_stage_apk.await_count == 12
        assert commit_tokens == ["token-1", "second-apk"]
        third = replace(
            second,
            tag="v0.9.12",
            version="0.9.12",
            descriptor=replace(
                second.descriptor, version_name="0.9.12", version_code=104
            ),
        )
        catalogue._candidates[third.tag, PACKAGE_ID] = third
        entity.async_write_ha_state()
        client.async_stage_apk.side_effect = None
        client.async_stage_apk.return_value = replace(
            client.async_stage_apk.return_value,
            token="third-apk",
            version=third.version,
        )
        client.async_commit_apk.side_effect = UpdateApprovalRequiredError
        retry = await _retry(hass, admin, await open_repair())
        assert retry.get("step_id") == "retry_error"
        assert client.async_commit_apk.await_args.args == ("third-apk",)
        assert len(await async_failure_events(hass, issue_id)) == 16
        report = await async_support_report(hass, issue_id)
        assert ".install_reason: no_space" in report
        assert "update_not_accepted" in report

    # Restore through the same entry point as integration reload and reset the
    # ephemeral panel operation before testing later independent health reads.
    observe(PanelInstallStatus(running=False, component="APK"))
    hass.data.pop(_DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    if disposition == "clear":
        flow = await open_repair()
        url = f"/api/repairs/issues/fix/{flow['flow_id']}"
        response = await admin.post(url, json={"next_step_id": "clear_error"})
        assert (await response.json()).get("step_id") == "clear_error"
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        response = await admin.post(url, json={})
        assert (await response.json()).get("type") == "create_entry"
    else:
        governing, other = (
            (first, second)
            if disposition in {"first", "verified-successor"}
            else (second, first)
        )
        tested_codes = (first_code, second_code)
        if disposition == "verified-successor":
            observations = ((second, second_code, ready, True),)
        else:
            other_code = (
                100
                if disposition == "first" and second_code > first_code
                else other.descriptor.version_code
            )
            observations = (
                (other, other_code, ready, False),
                (governing, 101, ready, False),
                (governing, governing.descriptor.version_code, waiting, False),
                (governing, governing.descriptor.version_code, ready, True),
            )
        for artifact, candidate_code, candidate_status, completed in observations:
            client.async_get_health.return_value = replace(
                initial.health,
                version=artifact.version,
                version_code=candidate_code,
                build=str(candidate_code),
            )
            client.async_get_status.return_value = candidate_status
            await coordinator.async_refresh()
            assert (issues.async_get_issue(DOMAIN, issue_id) is None) == completed, (
                response_mode,
                tested_codes,
                artifact.version,
                candidate_code,
                candidate_status.home_ui,
            )
            assert bool(await async_failure_events(hass, issue_id)) == (not completed)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert not await async_failure_events(hass, issue_id)
    if interrupted_save or interrupted_retraction:
        client.async_discard_apk.assert_awaited_once_with("second-apk")
    elif response_mode.startswith("address-changed-") or response_mode in {
        "interrupted-commit",
        "lost-ack",
    }:
        client.async_discard_apk.assert_not_awaited()


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    "scenario",
    [
        "interrupted-before-commit",
        "verified-app-awaiting-webview",
        "pending-webview-and-later-unstarted-app",
    ],
)
async def test_paired_bundle_restart_follows_app_evidence(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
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

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "paired-user"}
    )
    newer = replace(
        release,
        tag="v0.9.11",
        version="0.9.11",
        descriptor=replace(release.descriptor, version_name="0.9.11", version_code=103),
    )
    catalogue._candidates[newer.tag, PACKAGE_ID] = newer
    entity.async_write_ha_state()
    assert entity.latest_version == newer.version
    original_exact = replace(
        first_health, version=release.version, version_code=102, build="102"
    )
    ready = PanelStatus(0, 0, home_ui={"state": "ready"}, install_capability="api")
    waiting = replace(ready, home_ui={"state": "waiting"})
    if scenario == "interrupted-before-commit":
        original_stage = client.async_stage_apk.side_effect
        client.async_stage_apk.side_effect = CancelledError()
        with pytest.raises(CancelledError):
            await install()
        client.async_commit_apk.assert_awaited_once()
        client.async_stage_apk.side_effect = original_stage
    else:
        new_health = replace(
            first_health, version=newer.version, version_code=103, build="103"
        )

        async def committed(_token: str) -> None:
            client.async_get_health.return_value = new_health
            client.async_get_status.return_value = ready
            coordinator.data = replace(coordinator.data, health=new_health)

        client.async_stage_apk.return_value = replace(
            client.async_stage_apk.return_value, version=newer.version
        )
        client.async_commit_apk.side_effect = committed
        verify_provider = AsyncMock(return_value="webview_deferred")
        monkeypatch.setattr(update, "async_update_webview", verify_provider)
        with pytest.raises(HomeAssistantError, match="WebView update is unfinished"):
            await install()
        verify_provider.assert_awaited_once()
        assert client.async_commit_apk.await_count == 2
        client.async_get_health.return_value = new_health
        await coordinator.async_refresh()

    events = await async_failure_events(hass, issue_id)
    assert events[-1]["target_version"] == newer.version
    assert events[-1]["webview_pending"]
    hass.data.pop(_DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert ".install_reason: no_space" in await async_support_report(hass, issue_id)
    if scenario == "pending-webview-and-later-unstarted-app":
        later = replace(
            newer,
            tag="v0.9.12",
            version="0.9.12",
            descriptor=replace(
                newer.descriptor, version_name="0.9.12", version_code=104
            ),
        )
        catalogue._candidates[later.tag, PACKAGE_ID] = later
        entity.async_write_ha_state()
        assert entity.latest_version == later.version
        client.async_stage_apk.side_effect = CannotConnectError("stage unavailable")
        with pytest.raises(HomeAssistantError, match="did not accept"):
            await install()
        assert client.async_commit_apk.await_count == 2
        client.async_get_health.return_value = new_health
        client.async_get_status.return_value = ready
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        assert "webview_pending: True" in await async_support_report(hass, issue_id)
        return
    del catalogue._candidates[newer.tag, PACKAGE_ID]

    if scenario == "interrupted-before-commit":
        client.async_get_health.return_value = original_exact
        client.async_get_status.return_value = waiting
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None
        client.async_get_status.return_value = ready
        await coordinator.async_refresh()
        assert issues.async_get_issue(DOMAIN, issue_id) is None
        assert ".install_reason: no_space" not in await async_support_report(
            hass, issue_id
        )
        client.async_commit_apk.assert_awaited_once()
    else:
        entity.async_write_ha_state()
        recover_provider = AsyncMock(return_value=None)
        monkeypatch.setattr(repairs, "async_update_webview", recover_provider)
        admin = await hass_client()
        response = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        assert response.status == 200
        await _retry(hass, admin, await response.json())
        recover_provider.assert_awaited_once_with(
            hass, entry.entry_id, allow_legacy=True
        )
        assert issues.async_get_issue(DOMAIN, issue_id) is None
        assert ".install_reason: no_space" not in await async_support_report(
            hass, issue_id
        )
        assert client.async_commit_apk.await_count == 2


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("update not confirmed on the panel in time", None),
        ("install failed: storage full", "no_space"),
    ],
    ids=["confirmation-timeout", "typed"],
)
async def test_paired_refusal_before_the_app_installs_reports_only_the_refusal(
    hass: HomeAssistant,
    added: list[Any],  # noqa: F811
    message: str,
    reason: str | None,
) -> None:
    """A refused app leaves no WebView half: the report names only the refusal."""
    entity, client = _stable_entity(hass)
    coordinator = entity.coordinator
    entity_id = await _register_update(hass, entity, added)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    coordinator._entry_id = entry.entry_id
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "paired-user"}
    )
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(return_value=coordinator.data.health)
    catalogue = entity._offer.release
    assert catalogue is not None
    hass.data.setdefault(DOMAIN, {})[DATA_STABLE_RELEASE] = catalogue
    params: dict[str, str] = {"component": "apk"}
    if reason is not None:
        params["install_reason"] = reason
    terminal = parse_panel_install_status(
        json.dumps(
            {
                "component": "APK",
                "running": False,
                "message": message,
                "attempt_id": "52fda16b-8cdd-4d5b-90da-967ae374d116",
                "presentation": {
                    "code": "install-retryable-failure",
                    "params": params,
                },
            }
        ).encode()
    )
    client.async_commit_apk.return_value = terminal.attempt_id
    client.async_get_panel_install_status.return_value = terminal

    with pytest.raises(HomeAssistantError, match=message):
        await hass.services.async_call(
            UPDATE_DOMAIN, "install", {"entity_id": entity_id}, blocking=True
        )
    client.async_commit_apk.assert_awaited_once()
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    events = await async_failure_events(hass, issue_id)
    assert message in events[-1]["reason"]
    # The APK this attempt submitted stays on record as its goal.
    assert [event.get("apk_submission") for event in events[:-1]] == [True]
    assert not any(event.get("webview_pending") for event in events)
    report = await async_support_report(hass, issue_id)
    assert "WebView update is unfinished" not in report
    assert "webview_pending" not in report
