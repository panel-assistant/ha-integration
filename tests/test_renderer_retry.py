"""Exercise renderer admission through a real Repair and HA update service."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import repairs
from custom_components.panel_assistant.build_feed import feed_release_artifact
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .test_failure_repair_flow import repairs_ready as repairs_ready
from .test_feed_update import (
    _build,
    _entity,
    _feed_data,
    _restart_into,
)
from .test_feed_update import (
    delivery as delivery,
)
from .test_panel_install_failure_repair import _register_update
from .test_renderer_order import _webview
from .test_update_finished_proofs import added as added
from .test_webview_recovery_guidance import _retry


@pytest.mark.usefixtures("delivery", "repairs_ready")
@pytest.mark.parametrize("space_drops", [True, False])
async def test_gecko_retry_keeps_feed_apk(
    hass, hass_client, added, monkeypatch, space_drops
):
    """A changed selection at the same feed version needs fresh approval."""
    apk = b"verified gecko apk"
    gecko = replace(
        _build(772),
        renderer="gecko",
        abi="arm64-v8a",
        apk_size=len(apk),
        apk_sha256="d" * 64,
    )
    default = replace(_build(772), variants=(gecko,))
    entity, client = _entity(hass, feed=replace(_feed_data(772), builds=(default,)))
    coordinator = entity.coordinator
    webview = replace(
        _webview(profile_id="amazon-fire-hd-10-trona"),
        supported_abis=("arm64-v8a",),
        android_sdk=30,
    )
    coordinator.data = replace(
        coordinator.data, status=replace(coordinator.data.status, webview=webview)
    )
    storage = SimpleNamespace(available_bytes=2 * len(apk), max_app_update_bytes=None)
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(lambda _: storage),
    )
    entity._offer.feed._verified_apks[gecko.apk_sha256] = apk
    await _register_update(hass, entity, added)
    assert entity.offered_choice().chosen == "gecko"
    monkeypatch.setattr(
        repairs,
        "async_resolve_install_choice",
        AsyncMock(return_value=feed_release_artifact(default)),
    )
    issue_id = panel_failure_issue_id("update:entry-id")
    await async_record_update_failure(
        hass,
        "entry-id",
        "Test panel",
        default.label,
        PanelInstallFailureError(
            "Test panel", "no_space", "The panel ran out of space"
        ),
        artifact=artifact_record(feed_release_artifact(gecko)),
    )
    if space_drops:
        storage.available_bytes -= 1
        assert entity.offered_choice().chosen == "webview"
    _restart_into(entity, client, 772)
    client.async_get_status.return_value = replace(
        client.async_get_status.return_value,
        webview=replace(webview, renderer_engine="webview" if space_drops else "gecko"),
    )
    admin = await hass_client()
    response = await admin.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    retry = await _retry(hass, admin, await response.json())
    if space_drops:
        assert retry.get("errors") == {"base": "retry_release_changed"}
        client.async_stage_apk.assert_not_awaited()
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    else:
        client.async_stage_apk.assert_awaited_once_with(apk)
        assert retry["type"] == "create_entry"
