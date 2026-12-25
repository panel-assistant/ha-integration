"""The native Repair stays usable when HA cannot save its update report."""

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from custom_components.panel_assistant import repairs
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_store import _failure_store
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.update_errors import PanelInstallFailureError
from tests.test_support_report_send import report_field

from .test_panel_install_failure_repair import (
    _build,
    _entity,
    _register_update,
    _retry,
    added,  # noqa: F401
    delivery,  # noqa: F401
    repairs_ready,  # noqa: F401
)


@pytest.mark.usefixtures("delivery", "repairs_ready")
async def test_read_only_update_report_keeps_repair_and_support_report_available(
    hass: HomeAssistant,
    hass_client: Any,
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity, panel = _entity(hass)
    await _register_update(hass, entity, added)
    build = _build(772)
    artifact = feed_release_artifact(build)
    monkeypatch.setattr(
        repairs, "async_resolve_install_choice", AsyncMock(return_value=artifact)
    )
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        build.label,
        PanelInstallFailureError("Test panel", "no_space", "Panel storage was full"),
        artifact=artifact_record(artifact),
    )
    issue_id = panel_failure_issue_id("update:entry-id")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    prefix = f"component.{DOMAIN}.issues.{issue.translation_key}.fix_flow.step"
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})

    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    url = f"/api/repairs/issues/fix/{flow['flow_id']}"
    await admin.post(url, json={"next_step_id": "support"})
    response = await admin.post(url, json={"how_to_report": "manual"})
    assert response.status == 200
    original_report = report_field(await response.json())
    assert ".install_reason: no_space" in original_report
    assert (await admin.post(url, json={})).status == 200

    _failure_store(hass).store.make_read_only()
    retry = await _retry(hass, admin, flow)
    assert retry["step_id"] == "support_report"
    assert not retry["errors"]
    placeholders = {
        **(issue.translation_placeholders or {}),
        **retry["description_placeholders"],
    }
    description = strings[f"{prefix}.support_report.description"].format(**placeholders)
    message = (
        "Home Assistant could not save the panel update report. "
        "Check the Home Assistant logs, then try again."
    )
    assert report_field(retry) == original_report
    assert message in description
    panel.async_commit_apk.assert_not_awaited()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is issue

    response = await admin.post(url, json={})
    assert response.status == 200
    assert (await response.json())["menu_options"] == [
        "retry",
        "support",
        "clear_error",
    ]
    await admin.post(url, json={"next_step_id": "support"})
    response = await admin.post(url, json={"how_to_report": "manual"})
    assert response.status == 200
    report = report_field(await response.json())
    assert report == original_report

    assert (await admin.post(url, json={})).status == 200
    response = await admin.post(url, json={"next_step_id": "clear_error"})
    assert response.status == 200
    cleared = await admin.post(url, json={})
    assert cleared.status == 200
    assert (await cleared.json())["step_id"] == "support_report"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is issue
