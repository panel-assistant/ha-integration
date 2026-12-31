"""Exercise renderer selection through Home Assistant's update entity."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_store import async_unproven_app_builds
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)
from custom_components.panel_assistant.repairs_failure import async_failure_events

from .test_feed_update import (
    APK,
    BACKUP,
    _build,
    _entity,
    _feed_data,
    _restart_into,
)
from .test_feed_update import (
    delivery as delivery,
)
from .test_renderer_order import _webview

GECKO_APK = b"verified gecko apk"


def _renderer_panel(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch):
    gecko = replace(
        _build(772),
        renderer="gecko",
        abi="arm64-v8a",
        apk_size=len(GECKO_APK),
        apk_sha256="d" * 64,
    )
    default = replace(_build(772), variants=(gecko,), renderer_manifest=b"signed")
    entity, client = _entity(hass, feed=replace(_feed_data(772), builds=(default,)))
    entry = hass.config_entries.async_get_entry("entry-id")
    coordinator = entity.coordinator
    webview = replace(
        _webview(profile_id="tpa10"), supported_abis=("arm64-v8a",), android_sdk=30
    )
    coordinator.data = replace(
        coordinator.data, status=replace(coordinator.data.status, webview=webview)
    )
    entity._offer.feed._verified_apks[gecko.apk_sha256] = GECKO_APK
    storage = SimpleNamespace(
        available_bytes=2 * len(GECKO_APK), max_app_update_bytes=None
    )
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(lambda _: storage),
    )
    return entity, client, entry, default, webview, storage


def _restart_into_gecko(entity, client, webview):
    _restart_into(entity, client, 772)
    client.async_get_status.return_value = replace(
        client.async_get_status.return_value,
        webview=replace(webview, renderer_engine="gecko"),
    )


@pytest.mark.parametrize(
    "request_kind", ["automatic_install", "specific_version", "pin_changed"]
)
async def test_bound_renderer_reaches_staging(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,
    request_kind: str,
) -> None:
    entity, client, entry, default, webview, storage = _renderer_panel(
        hass, monkeypatch
    )
    set_renderer_preference(hass, entry, "gecko", ("webview", "gecko"))
    storage.available_bytes -= 1
    assert entity.offered_choice().blocked_reason == "insufficient_storage"
    with pytest.raises(HomeAssistantError):
        await entity.async_install(default.label, False)
    client.async_stage_apk.assert_not_awaited()
    storage.available_bytes += 1
    assert entity.offered_choice().chosen == "gecko"
    if request_kind == "pin_changed":

        async def change_pin() -> bytes:
            set_renderer_preference(hass, entry, "webview", ("webview", "gecko"))
            return BACKUP

        client.async_backup_panel.side_effect = change_pin
        with pytest.raises(HomeAssistantError):
            await entity.async_install(None, False)
        client.async_stage_apk.assert_not_awaited()
        return
    _restart_into_gecko(entity, client, webview)
    await entity.async_install(
        default.label if request_kind == "specific_version" else None, False
    )
    client.async_stage_apk.assert_awaited_once_with(GECKO_APK)
    client.async_commit_apk.assert_awaited_once()
    delivery.download.assert_not_awaited()


@pytest.mark.parametrize("submitted", [False, True])
async def test_renderer_switch_after_interruption(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,
    submitted: bool,
) -> None:
    entity, client, entry, default, webview, _ = _renderer_panel(hass, monkeypatch)
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    set_renderer_preference(hass, entry, "webview", ("webview", "gecko"))
    interrupted = client.async_commit_apk if submitted else client.async_stage_apk
    interrupted.side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError, match="interrupted"):
        await entity.async_install(default.label, False)
    interrupted.side_effect = None
    client.async_stage_apk.assert_awaited_once_with(APK)
    issue = panel_failure_issue_id("update:entry-id")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is not None
    assert bool(await async_unproven_app_builds(hass, [entry.entry_id])) is submitted

    set_renderer_preference(hass, entry, "gecko", ("webview", "gecko"))
    _restart_into_gecko(entity, client, webview)
    await entity.async_install(default.label, False)
    client.async_stage_apk.assert_awaited_with(GECKO_APK)
    assert client.async_commit_apk.await_count == (2 if submitted else 1)
    assert (ir.async_get(hass).async_get_issue(DOMAIN, issue) is not None) is submitted
    assert bool(await async_failure_events(hass, issue)) is submitted
    assert bool(await async_unproven_app_builds(hass, [entry.entry_id])) is submitted


@pytest.mark.parametrize("fails", [False, True])
async def test_a_1_0_app_is_sent_the_bundled_engine_once(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,
    fails: bool,
) -> None:
    """Its storage check is all it says of its room; a failed update waits."""
    entity, client, entry, _, webview, _ = _renderer_panel(hass, monkeypatch)
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    coordinator = entity.coordinator
    webview = replace(webview, reason="signer_mismatch")
    room = {"usable_bytes": 2 * len(GECKO_APK), "total_bytes": 0}
    coordinator.data = replace(
        coordinator.data,
        status=replace(coordinator.data.status, webview=webview, storage_health=room),
    )
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(lambda _: None),
    )
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "_current_status",
        lambda self: self.data.status,
    )
    if fails:
        client.async_stage_apk.side_effect = RuntimeError("interrupted")
        with pytest.raises(RuntimeError, match="interrupted"):
            await entity.async_install(None, False)
        client.async_commit_apk.assert_not_awaited()
        # The app it had still runs, and the Repair holds the automatic updates.
        assert (
            ir.async_get(hass).async_get_issue(
                DOMAIN, panel_failure_issue_id("update:entry-id")
            )
            is not None
        )
    else:
        _restart_into_gecko(entity, client, webview)
        await entity.async_install(None, False)
        client.async_commit_apk.assert_awaited_once()
    client.async_stage_apk.assert_awaited_once_with(GECKO_APK)
