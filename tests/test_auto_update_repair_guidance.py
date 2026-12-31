"""The update Repair explains an active automatic fleet hold."""

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_store import _failure_store
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id

from .test_panel_updates import _choice, _three
from .test_panel_updates import paired_version as paired_version
from .test_update_candidate_selection import real_release_reader as real_release_reader


@pytest.mark.parametrize("superseded", [False, True])
async def test_update_repair_explains_only_a_current_hold(
    hass: HomeAssistant,
    hass_client: Any,
    hass_storage: dict[str, Any],
    superseded: bool,
) -> None:
    _choice(hass_storage, True)
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    _, (_, garage, porch) = await _three(hass, hass_storage, "unproven")
    assert not garage.installs and not porch.installs
    if superseded:
        for panel in (garage, porch):
            panel._attr_latest_version = "1.1.1"
            panel.async_write_ha_state()
        await hass.async_block_till_done()
        assert garage.installs == porch.installs == ["1.1.1"]

    issue_id = panel_failure_issue_id("update:a")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    key = f"component.{DOMAIN}.issues.{issue.translation_key}.fix_flow.step.init"
    description = strings[f"{key}.description"].format(
        **{
            **(issue.translation_placeholders or {}),
            **flow["description_placeholders"],
        }
    )
    assert (
        "Automatic updates to this build are paused on other panels." in description
    ) is not superseded
    if not superseded:
        assert "Try again to verify this panel, or Clear error" in description


async def test_a_retry_of_the_same_apk_keeps_the_settled_hold_reported(
    hass: HomeAssistant,
    hass_client: Any,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
) -> None:
    _choice(hass_storage, True)
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    _, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    issue_id = panel_failure_issue_id("update:a")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None

    # The owner retries the identical APK on Attic and it is still installing.
    attic.outcome, attic.gate = "in-flight", asyncio.Event()
    retry = hass.async_create_task(
        hass.services.async_call(
            "update", "install", {"entity_id": attic.entity_id}, blocking=True
        )
    )
    store = _failure_store(hass)
    for _ in range(100):
        if (pending := store.submissions.get(issue_id)) and not pending[1].done():
            break
        await asyncio.sleep(0)
    else:
        pytest.fail("the retry never recorded its delivery")

    # The earlier delivery is still unanswered: the others wait, and both views
    # still say which panel holds them.
    assert (garage.installs, porch.installs) == ([], [])
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "stopped_by": ["Attic"],
    }
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    assert (
        "Automatic updates to this build are paused on other panels."
        in (flow["description_placeholders"]["stopped_guidance"])
    )

    attic.gate.set()
    await retry
    await hass.async_block_till_done()
