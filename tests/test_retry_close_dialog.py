"""Closing the Repair dialog while Try again runs: what the retrying copy promises."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.helpers.translation import async_get_translations

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from tests.test_failure_repair_flow import repairs_ready  # noqa: F401
from tests.test_retry_during_running_update import (  # noqa: F401
    ISSUE_ID,
    _panel,
    platforms,
)


async def _open_retry(admin: Any) -> tuple[str, dict[str, Any]]:
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE_ID}
    )
    menu = await response.json()
    assert menu["type"] == "menu"
    response = await admin.post(
        f"/api/repairs/issues/fix/{menu['flow_id']}", json={"next_step_id": "retry"}
    )
    return menu["flow_id"], await response.json()


async def test_closing_the_retrying_dialog_stops_the_retry_and_keeps_the_repair(
    hass: HomeAssistant,
    repairs_ready: None,  # noqa: F811
    hass_client: Any,
    monkeypatch: pytest.MonkeyPatch,
    platforms: list[EntityPlatform],  # noqa: F811
) -> None:
    entity, client, staging, release = await _panel(hass, monkeypatch, platforms)
    await async_record_update_failure(
        hass, "entry-id", "Kitchen", "0.9.10", RuntimeError("download timed out")
    )
    admin = await hass_client()
    flow_id, result = await _open_retry(admin)
    assert result["type"] == "progress"
    assert result["progress_action"] == "retrying"
    # The frontend fills a progress step from the issue's placeholders.
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID)
    assert issue is not None and issue.translation_placeholders is not None
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    shown = strings[
        f"component.{DOMAIN}.issues.{issue.translation_key}.fix_flow.progress.retrying"
    ].format(**issue.translation_placeholders)
    assert "on Kitchen" in shown
    assert "If you close it, Home Assistant stops following the retry" in shown
    await asyncio.wait_for(staging.wait(), 5)
    assert hass.states.get(entity.entity_id).attributes["in_progress"]

    # The frontend deletes a flow that is not finished when its dialog closes.
    response = await admin.delete(f"/api/repairs/issues/fix/{flow_id}")
    assert response.status == 200
    # Not async_block_till_done: a retry that kept running would hang it.
    for _ in range(5):
        await asyncio.sleep(0)

    # The retry stopped before the panel was asked to install anything.
    client.async_commit_apk.assert_not_awaited()
    assert not hass.states.get(entity.entity_id).attributes["in_progress"]
    # The Repair stays, so the owner can open it and try again.
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID) is not None

    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": ISSUE_ID}
    )
    menu = await response.json()
    assert menu["type"] == "menu"
    assert "retry" in menu["menu_options"]
    release.set()
