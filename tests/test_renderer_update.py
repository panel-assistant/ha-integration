"""Exercise renderer selection through Home Assistant's update entity."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)

from .test_feed_update import (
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


@pytest.mark.parametrize(
    "request_kind", ["automatic_install", "specific_version", "pin_changed"]
)
async def test_bound_renderer_reaches_staging(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,
    request_kind: str,
) -> None:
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
    set_renderer_preference(hass, entry, "gecko", ("webview", "gecko"))
    coordinator = entity.coordinator
    webview = replace(
        _webview(profile_id="tpa10"), supported_abis=("arm64-v8a",), android_sdk=30
    )
    coordinator.data = replace(
        coordinator.data, status=replace(coordinator.data.status, webview=webview)
    )
    storage = SimpleNamespace(available_bytes=2 * len(GECKO_APK) - 1)
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(lambda _: storage),
    )
    assert entity.offered_choice().blocked_reason == "insufficient_storage"
    with pytest.raises(HomeAssistantError):
        await entity.async_install(default.label, False)
    client.async_stage_apk.assert_not_awaited()
    storage.available_bytes += 1
    entity._offer.feed._verified_apks[gecko.apk_sha256] = GECKO_APK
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
    _restart_into(entity, client, 772)
    client.async_get_status.return_value = replace(
        client.async_get_status.return_value,
        webview=replace(webview, renderer_engine="gecko"),
    )
    await entity.async_install(
        default.label if request_kind == "specific_version" else None, False
    )
    client.async_stage_apk.assert_awaited_once_with(GECKO_APK)
    client.async_commit_apk.assert_awaited_once()
    delivery.download.assert_not_awaited()
