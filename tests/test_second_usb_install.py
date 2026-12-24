"""A second panel installs over USB straight after the first one was added."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.panel_assistant import browser_delivery, browser_release_cache
from custom_components.panel_assistant.client import HaPaneldClient, PanelSetupState
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.release import (
    InstallReleaseBundle,
    SignedReleaseMetadata,
)

from .config_flow_helpers import DISCOVERY_HEALTH
from .http_fakes import FakeSession
from .test_install_artifacts import _BODY, _FakeResponse, _release

URL = "/api/panel_assistant/usb"


@pytest.mark.parametrize(
    "first_panel_added", [False, True], ids=["control", "first-panel-added"]
)
async def test_second_usb_install_gets_the_app_after_the_first_panel_is_added(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    monkeypatch: pytest.MonkeyPatch,
    first_panel_added: bool,
) -> None:
    """Adding the first panel must not break the app download of the next one."""
    # The release server answers every download, so a fresh one always works.
    monkeypatch.setattr(
        browser_delivery,
        "async_get_clientsession",
        lambda _hass: FakeSession([_FakeResponse() for _ in range(4)]),
    )
    monkeypatch.setattr(
        browser_release_cache,
        "async_resolve_install_bundle_choice",
        AsyncMock(
            return_value=InstallReleaseBundle(
                replace(_release(), protocol_min=5, protocol_max=5),
                SignedReleaseMetadata(b"checksum", b"sig", b"{}", b"sig"),
            )
        ),
    )
    # The panel answers as an installed app whose own setup is finished.
    for method, answer in (
        ("async_get_health", DISCOVERY_HEALTH),
        ("async_get_setup_state", PanelSetupState(complete=True, needs_user=False)),
        ("async_get_status", None),
    ):
        monkeypatch.setattr(HaPaneldClient, method, AsyncMock(return_value=answer))

    # What the added panel then does in Home Assistant plays no part here.
    for hook in ("async_setup_entry", "async_unload_entry"):
        monkeypatch.setattr(
            f"custom_components.panel_assistant.{hook}", AsyncMock(return_value=True)
        )

    async def open_add_dialog() -> None:
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

    async def fetch_app() -> tuple[int, bytes]:
        """Make the requests the Home Assistant page makes for one install."""
        prepared = await client.post(f"{URL}/release", json={})
        assert prepared.status == 200, await prepared.text()
        bundle_id = (await prepared.json())["id"]
        served = await client.get(f"{URL}/release/{bundle_id}/apk")
        return served.status, await served.read()

    assert not hass.config_entries.async_entries(DOMAIN)
    assert DOMAIN not in hass.config.components
    await open_add_dialog()
    client = await hass_client()
    assert await fetch_app() == (200, _BODY)

    if first_panel_added:
        handover = await client.post(
            f"{URL}/handover", json={"address": "192.168.1.23"}
        )
        assert handover.status == 200, await handover.text()
        assert (await handover.json())["registration"] == "added"
        await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(DOMAIN)) == first_panel_added

    await open_add_dialog()
    # The owner presses Continue, then Continue again if it did not work.
    attempts = [await fetch_app() for _ in range(2)]

    assert attempts == [(200, _BODY), (200, _BODY)]
