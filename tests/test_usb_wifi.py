"""Admin-only Home Assistant storage for USB onboarding Wi-Fi credentials."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import browser_delivery as delivery
from custom_components.panel_assistant import usb_wifi_store
from custom_components.panel_assistant.usb_wifi_store import SavedWifi

URL = "/api/panel_assistant/usb/wifi"


async def _endpoint(hass: HomeAssistant, hass_client: Any) -> Any:
    assert await async_setup_component(hass, "http", {})
    delivery.async_register_browser_delivery(hass)
    return await hass_client()


async def test_admin_can_save_read_and_forget_wifi_without_logging_password(
    hass: HomeAssistant, hass_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "SuperSecretPass!99"
    caplog.set_level(logging.DEBUG)
    client = await _endpoint(hass, hass_client)

    empty = await client.get(URL)
    assert empty.status == 200
    assert empty.headers.get("Cache-Control") == "no-store"
    assert await empty.json() == {"saved": None}

    saved = await client.post(
        URL, json={"ssid": "Home IoT", "security": "wpa2", "password": secret}
    )
    assert saved.status == 200
    assert await saved.json() == {"saved": True}

    loaded = await client.get(URL)
    assert loaded.status == 200
    assert await loaded.json() == {
        "saved": {"ssid": "Home IoT", "security": "wpa2", "password": secret}
    }

    # Open network overwrites previous WPA2 entry cleanly with empty password.
    open_saved = await client.post(
        URL, json={"ssid": "Guest", "security": "open", "password": ""}
    )
    assert open_saved.status == 200
    assert await (await client.get(URL)).json() == {
        "saved": {"ssid": "Guest", "security": "open", "password": ""}
    }

    cleared = await client.delete(URL)
    assert cleared.status == 200
    assert await cleared.json() == {"saved": False}
    assert await (await client.get(URL)).json() == {"saved": None}

    non_fixture_logs = "\n".join(
        record.getMessage()
        for record in caplog.records
        if not record.name.startswith("pytest_homeassistant_custom_component")
    )
    assert secret not in non_fixture_logs
    assert secret not in repr(SavedWifi("Home IoT", "wpa2", secret))


async def test_only_an_admin_may_access_saved_wifi(
    hass: HomeAssistant,
    hass_client: Any,
    hass_client_no_auth: Any,
    hass_read_only_access_token: str,
) -> None:
    await _endpoint(hass, hass_client)
    client = await hass_client_no_auth()
    for headers in ({}, {"Authorization": f"Bearer {hass_read_only_access_token}"}):
        assert (await client.get(URL, headers=headers)).status == 401
        assert (
            await client.post(
                URL,
                headers=headers,
                json={"ssid": "Net", "security": "open", "password": ""},
            )
        ).status == 401
        assert (await client.delete(URL, headers=headers)).status == 401


@pytest.mark.parametrize(
    "payload",
    [
        {"ssid": "", "security": "open", "password": ""},
        {"ssid": "a" * 33, "security": "open", "password": ""},
        {"ssid": "bad\nname", "security": "open", "password": ""},
        {"ssid": "Net", "security": "wep", "password": "password123"},
        {"ssid": "Net", "security": "open", "password": "nonempty"},
        {"ssid": "Net", "security": "wpa2", "password": "short"},
        {"ssid": "Net", "security": "wpa3", "password": "a" * 64},
        {"ssid": "Net", "security": "wpa2", "password": "bad\x00password"},
        {"ssid": "Net", "security": "wpa2", "password": "validpass", "extra": True},
    ],
)
async def test_invalid_wifi_payloads_are_rejected(
    hass: HomeAssistant, hass_client: Any, payload: dict[str, Any]
) -> None:
    client = await _endpoint(hass, hass_client)
    response = await client.post(URL, json=payload)
    assert response.status == 400
    assert await response.json() == {"error": "browser_wifi_invalid_request"}


async def test_store_failure_reports_503_without_leaking_password(
    hass: HomeAssistant, hass_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "NeverLeakThis99!"
    caplog.set_level(logging.DEBUG)
    client = await _endpoint(hass, hass_client)
    with patch.object(
        usb_wifi_store,
        "_store",
        side_effect=OSError("disk full"),
    ):
        assert (await client.get(URL)).status == 503
        post = await client.post(
            URL, json={"ssid": "Home", "security": "wpa2", "password": secret}
        )
        assert post.status == 503
        assert secret not in await post.text()
        assert (await client.delete(URL)).status == 503
    assert secret not in caplog.text


async def test_corrupt_store_record_returns_none(
    hass: HomeAssistant, hass_client: Any
) -> None:
    client = await _endpoint(hass, hass_client)
    fake_store = AsyncMock()
    fake_store.async_load = AsyncMock(return_value={"ssid": "", "security": "bad"})
    with patch.object(usb_wifi_store, "_store", return_value=fake_store):
        response = await client.get(URL)
    assert response.status == 200
    assert await response.json() == {"saved": None}
