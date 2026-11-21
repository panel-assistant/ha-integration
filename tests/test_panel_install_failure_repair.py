"""A panel-owned APK failure gives the owner a reason they can act on."""

import json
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
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import repairs
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.client import parse_panel_install_status
from custom_components.panel_assistant.const import DOMAIN, update_unique_id
from custom_components.panel_assistant.repairs_failure import (
    async_restore_update_failure,
    async_support_report,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.update_coordinator import PanelUpdateSnapshot

from .test_failure_repair_flow import repairs_ready  # noqa: F401
from .test_feed_update import (  # noqa: F401
    _authorized_adb,
    _build,
    _entity,
    _restart_into,
    delivery,
)
from .test_update_finished_proofs import added  # noqa: F401
from .test_update_terminal_results import update_clock  # noqa: F401
from .test_webview_recovery_guidance import _retry


@pytest.mark.usefixtures("delivery")
async def test_storage_failure_reaches_repair_report_and_verified_retry(
    hass: HomeAssistant,
    hass_client: Any,
    repairs_ready: None,  # noqa: F811 - request the imported pytest fixture
    added: list[Any],  # noqa: F811 - request the imported pytest fixture
    monkeypatch: pytest.MonkeyPatch,
    update_clock: SimpleNamespace,  # noqa: F811 - request the imported pytest fixture
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        title="Test panel",
        data={CONF_ADDRESS: "panel.local"},
    )
    entry.add_to_hass(hass)
    entity, client = _entity(hass)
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
    added.append(entity)
    entity_id = entity.entity_id
    assert entity_id is not None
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

    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "installer_failure_update_panel"
    # Startup can find the saved report before the registry has flushed the issue.
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    restored = issues.async_get_issue(DOMAIN, issue_id)
    assert restored is not None and restored.translation_key == issue.translation_key

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    assert flow["menu_options"] == ["retry", "support_report", "clear_error"]
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{restored.translation_key}"
    placeholders = {
        **(restored.translation_placeholders or {}),
        **flow["description_placeholders"],
    }
    description = strings[f"{prefix}.fix_flow.step.init.description"].format(
        **placeholders
    )
    assert "Free some internal storage" in description

    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    response = await admin.post(url, json={"next_step_id": "support_report"})
    assert response.status == 200
    report = (await response.json())["description_placeholders"]["report"]
    assert message in report
    assert ".install_reason: no_space" in report

    assert (await admin.post(url, json={})).status == 200
    retry = await _retry(hass, admin, flow)
    assert retry["step_id"] == "retry_error"
    assert retry["errors"] == {"base": "retry_failed"}
    assert (
        "Free some internal storage"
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
