"""Connected route observation waits for a job before contacting the address."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)
from tests.test_update_adb_route import route as route


@pytest.fixture
def connected_route(route, hass):
    did = "a" * 64
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry-id",
        unique_id=did,
        data={CONF_ADDRESS: route.client.address.stored_value},
        title="Study display",
    )
    entry.add_to_hass(hass)
    coordinator = route.entity.coordinator
    coordinator._entry_id = entry.entry_id
    health = replace(coordinator.data.health, discovery_id=did)
    coordinator.data = replace(coordinator.data, health=health)
    route.client.async_get_health = AsyncMock(return_value=health)
    route.pinned_health.return_value = health
    session = PanelSession(
        entry.entry_id,
        did,
        "session-one",
        SimpleNamespace(subscriptions={}, send_message=MagicMock()),
        1,
        "user",
        5,
        health.version,
        771,
        "c" * 64,
        frozenset({"management"}),
        {},
        dt_util.utcnow(),
    )
    async_get_sessions(hass).open(session)
    return route


@pytest.mark.parametrize("reachable", [False, True])
@pytest.mark.parametrize("feed_failure", [False, True])
async def test_passive_connected_route_checks_do_not_contact_panel_address(
    connected_route, hass, reachable, feed_failure
):
    route = connected_route
    route.entity.coordinator.reachable = reachable
    verify = AsyncMock(
        side_effect=RuntimeError("feed unavailable") if feed_failure else None
    )
    route.entity._offer.feed.async_verify_build = verify

    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    verify.assert_awaited_once()
    route.client.async_get_health.assert_not_awaited()
    route.pinned_health.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    if not feed_failure:
        assert route.entity.latest_version == "0.9.7-rc4 build 772"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, no_update_route_issue_id("entry-id"))
        is None
    )


async def test_disconnected_passive_route_still_proves_the_panel_address(route, hass):
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    route.pinned_health.assert_awaited()
    route.probe_target.assert_awaited()


async def test_connected_offer_still_requires_verified_build_bytes(
    connected_route, hass
):
    route = connected_route
    route.entity._offer.feed._verified_apks.clear()
    route.entity._offer.feed.async_verify_build = AsyncMock(
        side_effect=RuntimeError("build verification failed")
    )

    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert route.entity.latest_version == route.entity.installed_version
    route.pinned_health.assert_not_awaited()
    route.client.async_get_health.assert_not_awaited()


@pytest.mark.parametrize("reachable", [False, True])
async def test_requested_connected_update_freshly_proves_address_before_delivery(
    connected_route, reachable
):
    route = connected_route
    route.entity.coordinator.reachable = reachable
    delivered = AsyncMock(side_effect=RuntimeError("delivery reached"))
    route.entity._delivery.async_deliver_adb = delivered

    with pytest.raises(RuntimeError, match="delivery reached"):
        await route.entity.async_install(None, False)

    route.client.async_get_health.assert_awaited_once()
    route.pinned_health.assert_awaited_once()
    route.revalidate.assert_awaited_once()
    delivered.assert_awaited_once()


async def test_requested_update_does_not_trust_old_address_proof(connected_route):
    route = connected_route
    route.entity.coordinator.reachable = True
    route.client.async_get_health.return_value = replace(
        route.entity.coordinator.data.health, discovery_id="b" * 64
    )
    delivered = AsyncMock()
    route.entity._delivery.async_deliver_adb = delivered

    with pytest.raises(HomeAssistantError) as error:
        await route.entity.async_install(None, False)

    assert error.value.translation_key == "update_unavailable"
    route.client.async_get_health.assert_awaited_once()
    route.pinned_health.assert_not_awaited()
    delivered.assert_not_awaited()
