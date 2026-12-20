"""A signed catalogue can outlive hundreds of individual update offers."""

from dataclasses import replace
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.feed_coordinator import BuildFeedCoordinator

from .test_feed_update import APK, FEED_URL, FETCH, _build, _feed_data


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

        # A late result for a build still listed in history may be used by
        # its caller, but must not repopulate the shared cache.
        old_variant = history[-1].variants[0]
        assert await coordinator.async_verify_build(old_variant) == APK
        assert coordinator.verified_apk(old_variant) is None
