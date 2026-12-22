"""A pending APK needs proof of the running engine at its exact build."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_apk_submission,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import DATA_BUILD_FEED

from .test_feed_update import _build, _entity, _feed_data
from .test_renderer_order import _webview


@pytest.mark.parametrize("submitted", [True, False])
@pytest.mark.parametrize(
    ("target", "code", "engine", "pending"),
    [
        ("gecko", 772, "webview", True),
        ("gecko", 772, "gecko", False),
        ("gecko", 773, "webview", False),
        ("webview", 772, "gecko", True),
        ("webview", 772, "webview", False),
        ("webview", 773, "gecko", False),
    ],
)
async def test_pending_renderer_repair_after_reinstall(
    hass, submitted, target, code, engine, pending
):
    build = _build(772)
    if target == "gecko":
        build = replace(build, renderer="gecko", abi="arm64-v8a", apk_sha256="d" * 64)
    entity, client = _entity(hass, feed=_feed_data(code))
    entry = hass.config_entries.async_get_entry("entry-id")
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    coordinator = entity.coordinator
    coordinator._entry_id = "entry-id"
    hass.data.setdefault(DOMAIN, {})[DATA_BUILD_FEED] = entity._offer.feed
    client.address = normalize_address("panel.local")
    client.async_get_health = AsyncMock(
        return_value=replace(coordinator.data.health, version_code=code)
    )
    client.async_get_status.return_value = replace(
        client.async_get_status.return_value,
        webview=replace(_webview(), renderer_engine=engine),
    )
    issue = panel_failure_issue_id("update:entry-id")
    artifact = feed_release_artifact(build)
    if submitted:
        await async_record_apk_submission(hass, "entry-id", build.label, artifact)
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        build.label,
        RuntimeError(
            "restart timed out"
            if submitted
            else "transfer interrupted before submission"
        ),
        apk_attempt_scoped=True,
        artifact=artifact_record(artifact),
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is not None
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert (ir.async_get(hass).async_get_issue(DOMAIN, issue) is not None) is pending
    assert bool(await async_failure_events(hass, issue)) is pending
