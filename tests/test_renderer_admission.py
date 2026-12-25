"""Check renderer continuity across offer, staging and final admission."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)

from .test_feed_update import _build, _entity, _feed_data, _restart_into
from .test_feed_update import delivery as delivery
from .test_renderer_order import _webview


async def test_webview_refusal_does_not_withdraw_automatic_updates(
    hass: HomeAssistant, delivery: SimpleNamespace
) -> None:
    entity, client = _entity(hass, feed=_feed_data(772))
    coord = entity.coordinator
    coord.data = replace(
        coord.data,
        status=replace(coord.data.status, webview=_webview("signer_mismatch")),
    )
    choice = entity.offered_choice()
    assert choice.passed_over == (("webview", "signer_mismatch"),)
    assert choice.blocked_reason is None
    _restart_into(entity, client, 772)
    await entity.async_install(None, False)
    client.async_commit_apk.assert_awaited_once()


@pytest.mark.parametrize("capability", ["api", "none"])
async def test_staged_space_only_counts_for_selected_abi(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delivery: SimpleNamespace,
    capability: str,
) -> None:
    large = replace(
        _build(772),
        renderer="gecko",
        abi="arm64-v8a",
        apk_size=220,
        apk_sha256="c" * 64,
    )
    small = replace(large, abi="armeabi-v7a", apk_size=178, apk_sha256="d" * 64)
    build = replace(_build(772), variants=(large, small))
    entity, client = _entity(hass, feed=replace(_feed_data(772), builds=(build,)))
    coord = entity.coordinator
    webview = replace(
        _webview(profile_id="tpa10"),
        android_sdk=30,
        supported_abis=(large.abi, small.abi),
    )
    coord.data = replace(
        coord.data,
        status=replace(
            coord.data.status, webview=webview, install_capability=capability
        ),
    )
    storage = SimpleNamespace(available_bytes=410, max_app_update_bytes=None)
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(lambda _: storage),
    )
    entry = hass.config_entries.async_get_entry("entry-id")
    set_renderer_preference(hass, entry, "gecko", ("webview", "gecko"))
    if capability == "none":
        assert entity._offer.adb_artifact() is None
        assert entity.offered_choice().blocked_reason == "insufficient_storage"
        storage.available_bytes = 440
        assert entity._offer.adb_artifact().abi == large.abi
        return

    artifact = entity._offer.host_release()
    assert artifact.abi == small.abi
    apk = b"a" * small.apk_size
    entity._offer.feed._verified_apks[small.apk_sha256] = apk
    preview = client.async_stage_apk.return_value

    async def stage(body: bytes):
        assert body == apk
        storage.available_bytes -= len(body)
        return preview

    client.async_stage_apk.side_effect = stage
    _restart_into(entity, client, 772)
    client.async_get_status.return_value = replace(
        client.async_get_status.return_value,
        webview=replace(webview, renderer_engine="gecko"),
    )
    await entity.async_install(None, False)
    client.async_commit_apk.assert_awaited_once()
    client.async_discard_apk.assert_not_awaited()
