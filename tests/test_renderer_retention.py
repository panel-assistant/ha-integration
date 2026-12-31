"""A signed catalogue can outlive hundreds of individual update offers."""

import asyncio
import hashlib
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.build_feed import BuildFeedError
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.feed_coordinator import BuildFeedCoordinator

from .test_feed_update import APK, FEED_URL, FETCH, _build, _entity, _feed_data
from .test_renderer_order import _webview


async def test_refresh_retains_only_active_verified_offers(hass: HomeAssistant) -> None:
    """Keep both ABI downloads offline, but retire them when the offer changes."""
    coordinator = BuildFeedCoordinator(hass, FEED_URL)
    history = []
    with (
        patch(FETCH, AsyncMock()) as fetch,
        patch(
            "custom_components.panel_assistant.feed_coordinator.async_download_build",
            AsyncMock(return_value=APK),
        ) as download,
    ):
        for code in range(770, 780):
            head = _build(code)
            variants = tuple(
                replace(
                    _build(code + offset),
                    version_code=code,
                    renderer="gecko",
                    abi=abi,
                )
                for offset, abi in ((100, "arm64-v8a"), (200, "armeabi-v7a"))
            )
            history.insert(0, replace(head, variants=variants))
            fetch.return_value = replace(_feed_data(), builds=tuple(history))
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            for variant in variants:
                assert await coordinator.async_verify_build(variant) == APK
            download.reset_mock()
            await coordinator.async_refresh()
            download.assert_not_awaited()
            for variant in variants:
                assert coordinator.verified_apk(variant) == APK
            for old in history[1:]:
                assert coordinator.data.contains(old)
                for expired in old.variants:
                    assert coordinator.verified_apk(expired) is None

        # A failed transfer must release the digest for the next attempt.
        old_variant = history[-1].variants[0]
        download.side_effect = [BuildFeedError, APK]
        assert await coordinator.async_verify_build(old_variant) is None
        assert await coordinator.async_verify_build(old_variant) == APK
        assert coordinator.verified_apk(old_variant) is None


@pytest.mark.parametrize("cancel_first", [False, True])
async def test_panels_share_cold_gecko_offer(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, cancel_first: bool
) -> None:
    """Refreshing two panels uses one APK even when the first goes away."""
    variant = replace(
        _build(772),
        renderer="gecko",
        abi="arm64-v8a",
        apk_sha256=hashlib.sha256(APK).hexdigest(),
    )
    head = replace(_build(772), variants=(variant,))
    feed = replace(_feed_data(), builds=(head,))
    first, _ = _entity(hass, feed=feed)
    second, _ = _entity(hass, with_feed=False, entry_id="second")
    second._offer.feed = first._offer.feed
    webview = replace(
        _webview(profile_id="amazon-fire-hd-10-trona"),
        supported_abis=("arm64-v8a",),
        android_sdk=30,
    )
    monkeypatch.setattr(
        HaPaneldDataUpdateCoordinator,
        "reported_storage_usage",
        property(
            lambda _: SimpleNamespace(
                available_bytes=2 * len(APK), max_app_update_bytes=None
            )
        ),
    )
    for panel in (first, second):
        data = panel.coordinator.data
        panel.coordinator.data = replace(
            data, status=replace(data.status, webview=webview)
        )
        assert panel.offered_choice().chosen == "gecko"
        assert panel.latest_version == panel.installed_version

    started, release = asyncio.Event(), asyncio.Event()

    async def held_download(*args, **kwargs):
        started.set()
        await release.wait()
        return APK

    with (
        patch(FETCH, return_value=feed),
        patch(
            "custom_components.panel_assistant.build_feed._async_fetch_bounded",
            side_effect=held_download,
        ) as fetch,
    ):
        a = hass.async_create_task(first.async_update(), eager_start=True)
        await asyncio.wait_for(started.wait(), 5)
        b = hass.async_create_task(second.async_update(), eager_start=True)
        if cancel_first:
            a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await a
        release.set()
        await b
        if not cancel_first:
            await a
        assert second.latest_version == head.label
        assert first.latest_version == head.label
        assert fetch.await_count == 1
