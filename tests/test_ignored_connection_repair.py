"""An ignored connection Repair stays ignored while its cause has not changed.

A panel can answer Home Assistant and never connect: nobody signed it in, it
cannot reach Home Assistant, or it refuses the certificate. An owner who means
to leave it so ignores the Repair.
"""

import json
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientError
from freezegun.api import FrozenDateTimeFactory
from homeassistant import loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_fire_time_changed,
    async_test_home_assistant,
)

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import NoAnswerError
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN
from custom_components.panel_assistant.status import parse_status_response

from .test_transport import (
    STATUS,
    _open,
    entry,  # noqa: F401
)

SAVED = "https://192.0.2.50:8123"
REFUSES_CERTIFICATE = parse_status_response(
    json.dumps(
        {
            "warnings": [],
            "capabilities": [],
            "panel_assistant_transport": {
                "phase": "waiting",
                "refusal": "transport_failure",
            },
            "renderer": {
                "mode": "builtin",
                "state": "blocked",
                "outcome": "transport_failed",
                "fault": "tls_trust",
                "fault_detail": "CertificateException",
                "transport": "https",
                "rendered": False,
            },
        }
    )
)


@pytest.fixture(
    params=["not_signed_in", "cannot_reach_home_assistant", "ha_certificate_untrusted"]
)
def repair(request: pytest.FixtureRequest, aioclient_mock: Any) -> Any:
    """Serve the panel answers behind one Repair, for the whole test."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    saved = None if request.param == "not_signed_in" else SAVED
    status = (
        REFUSES_CERTIFICATE if request.param == "ha_certificate_untrusted" else STATUS
    )
    with (
        patch.object(
            HaPaneldClient, "async_get_configured_ha_url", AsyncMock(return_value=saved)
        ),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=status)
        ),
    ):
        yield request.param


async def _polls(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    for _ in range(count):
        freezer.tick(timedelta(seconds=31))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def _ignored_repair(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_client: Any,
    hass_ws_client: Any,
    issue_id: str,
) -> None:
    """Let the Repair appear, and ignore it the way its dialog offers."""
    assert await async_setup_component(hass, "repairs", {})
    await _polls(hass, freezer, 6)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.active and issue.dismissed_version is None
    if issue.is_fixable:
        client = await hass_client()
        response = await client.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        flow_id = (await response.json())["flow_id"]
        response = await client.post(
            f"/api/repairs/issues/fix/{flow_id}", json={"next_step_id": "ignore"}
        )
        assert (await response.json())["reason"] == "ignored"
    else:
        socket = await hass_ws_client(hass)
        await socket.send_json_auto_id(
            {
                "type": "repairs/ignore_issue",
                "domain": DOMAIN,
                "issue_id": issue_id,
                "ignore": True,
            }
        )
        assert (await socket.receive_json())["success"]
    _assert_listed_as_ignored(hass, issue_id)


def _assert_listed_as_ignored(hass: HomeAssistant, issue_id: str) -> None:
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.active, "the Repair is not listed"
    assert issue.dismissed_version is not None, "the owner's Ignore was forgotten"


@pytest.mark.parametrize("event", ["none", "missed_poll", "reload"])
async def test_an_ignored_connection_repair_stays_ignored(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    hass_client: Any,
    hass_ws_client: Any,
    repair: str,
    event: str,
) -> None:
    """One missed poll, or a reload, does not bring the Repair back as new."""
    issue_id = f"{repair}_{entry.entry_id}"
    await _ignored_repair(hass, freezer, hass_client, hass_ws_client, issue_id)

    if event == "missed_poll":
        with patch.object(
            HaPaneldClient, "async_get_health", AsyncMock(side_effect=NoAnswerError())
        ) as health:
            await _polls(hass, freezer, 1)
        assert health.await_count
    elif event == "reload":
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    await _polls(hass, freezer, 6)

    _assert_listed_as_ignored(hass, issue_id)


async def test_a_panel_that_connects_ends_the_ignored_repair(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    hass_client: Any,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    repair: str,
) -> None:
    """The Ignore was for that fault, so a later one is shown again."""
    issue_id = f"{repair}_{entry.entry_id}"
    await _ignored_repair(hass, freezer, hass_client, hass_ws_client, issue_id)

    await _open(await hass_ws_client(hass, hass_read_only_access_token))
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_an_ignored_connection_repair_stays_ignored_after_a_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    hass_client: Any,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    repair: str,
) -> None:
    """Home Assistant keeps the Ignore over a restart; setting up must too."""
    issue_id = f"{repair}_{entry.entry_id}"
    await _ignored_repair(hass, freezer, hass_client, hass_ws_client, issue_id)
    await hass.async_stop()
    # The test registry does not write itself; this is what Core would save.
    saved = ir.async_get(hass)._data_to_save()
    # That process is gone, and its timers with it.
    assert await hass.config_entries.async_unload(entry.entry_id)

    async with async_test_home_assistant(
        config_dir=hass.config.config_dir
    ) as restarted:
        try:
            hass_storage[ir.STORAGE_KEY] = {
                "version": ir.STORAGE_VERSION_MAJOR,
                "minor_version": ir.STORAGE_VERSION_MINOR,
                "key": ir.STORAGE_KEY,
                "data": json.loads(json.dumps(saved)),
            }
            restarted.data.pop(loader.DATA_CUSTOM_COMPONENTS)
            restarted.data.pop(ir.DATA_REGISTRY)
            await ir.async_load(restarted)
            # Control: Core itself still knows the owner ignored this Repair.
            loaded = ir.async_get(restarted).async_get_issue(DOMAIN, issue_id)
            assert loaded is not None and loaded.dismissed_version is not None

            MockUser(id=entry.data[CONF_TRANSPORT_USER_ID]).add_to_hass(restarted)
            again = MockConfigEntry(
                domain=DOMAIN,
                title=entry.title,
                entry_id=entry.entry_id,
                unique_id=entry.unique_id,
                data=dict(entry.data),
                options=dict(entry.options),
                version=entry.version,
                minor_version=entry.minor_version,
            )
            again.add_to_hass(restarted)
            assert await restarted.config_entries.async_setup(again.entry_id)
            await restarted.async_block_till_done()
            assert again.state is ConfigEntryState.LOADED
            await _polls(restarted, freezer, 6)

            _assert_listed_as_ignored(restarted, issue_id)
        finally:
            await restarted.config_entries.async_unload(entry.entry_id)
            await restarted.async_stop(force=True)
