"""Check generated dashboards against a real enrolled panel's reported list."""

from typing import Any

import pytest
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.entity_filter_delivery_plan import (
    async_plan_panel_filter,
)
from tests import test_entity_filter_default_enrollment as enrolled
from tests.test_entity_filter_documents import (
    _config,
    _create_dashboard,
    _save,
    _settle,
)
from tests.test_transport import WsClientFactory

entry = enrolled.entry
yaml = enrolled.yaml
ready = enrolled.ready
runtime_owner = enrolled.runtime_owner
transport_entry = enrolled.transport_entry
forced_socket_cleanup = enrolled.forced_socket_cleanup
hass_storage = enrolled.hass_storage
pytestmark = [
    pytest.mark.parametrize("runtime_owner", [False], indirect=True),
    pytest.mark.parametrize("yaml", [None], indirect=True),
]


async def _status(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    return (await async_get_config_entry_diagnostics(hass, entry))["transport"][
        "filter_status"
    ]


@pytest.mark.parametrize("dashboard", ["lovelace", "dashboard-areas"])
async def test_areas_membership_can_outgrow_an_applied_list(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    runtime_owner: Any,
    dashboard: str,
) -> None:
    """Changing an area alone can add a card the filtered browser cannot discover."""
    area = ar.async_get(hass).async_create("Study")
    await _settle(hass)
    peer = await enrolled._served(
        hass, entry, hass_ws_client, hass_read_only_access_token, runtime_owner
    )
    assert "areas_coverage" not in await _status(hass, entry)
    registry = er.async_get(hass)
    shutter = registry.async_get_or_create("cover", "test", "shutter")
    entity_id = shutter.entity_id
    hass.states.async_set(entity_id, "closed")
    areas = {"strategy": {"type": "areas"}}
    if dashboard == "lovelace":
        await _save(hass, areas)
    else:
        admin = await hass_ws_client(hass)
        await _create_dashboard(hass, admin, dashboard, "light.second")
        await admin.close()
        await _save(hass, areas, dashboard)
        await _save(hass, _config("light.first", navigation=f"/{dashboard}"))
    await _settle(hass)
    await enrolled._drive(peer, clock=runtime_owner[1])
    plan = await async_plan_panel_filter(
        hass, entry.entry_id, require_published_readiness=True
    )
    assert plan.status == "diagnostic" and entity_id not in plan.entity_ids
    await peer.report_applied(hash=plan.filter_hash, count=len(plan.entity_ids))
    assert (await _status(hass, entry))["areas_coverage"] == {
        "status": "render_check_required",
        "candidates": 0,
        "missing": 0,
        "applied_matches": True,
    }
    registry.async_update_entity(entity_id, area_id=area.id)
    await _settle(hass)
    await enrolled._drive(peer, clock=runtime_owner[1])
    assert (await _status(hass, entry))["areas_coverage"] == {
        "status": "missing_candidates",
        "candidates": 1,
        "missing": 1,
        "applied_matches": True,
    }

    await enrolled._edit(peer, entity_id, "pinned")
    await _settle(hass)
    await enrolled._drive(peer, clock=runtime_owner[1])
    coverage = (await _status(hass, entry))["areas_coverage"]
    assert coverage["status"] == "not_applied"
    assert not coverage["applied_matches"] and coverage["missing"] == 0
    pinned = await async_plan_panel_filter(hass, entry.entry_id)
    assert entity_id in pinned.entity_ids
    await peer.report_applied(hash=pinned.filter_hash, count=len(pinned.entity_ids))
    assert (await _status(hass, entry))["areas_coverage"] == {
        "status": "render_check_required",
        "candidates": 1,
        "missing": 0,
        "applied_matches": True,
    }
    await peer.report_applied(pending="a" * 16)
    assert (await _status(hass, entry))["areas_coverage"]["status"] == "not_applied"
    await _save(hass, _config("light.first"))
    await _settle(hass)
    await enrolled._drive(peer, clock=runtime_owner[1])
    assert "areas_coverage" not in await _status(hass, entry)


async def test_areas_check_uses_only_current_readable_inputs(
    hass: HomeAssistant,
    ready: None,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    runtime_owner: Any,
) -> None:
    """Count inherited areas and overrides even before a first offer is possible."""
    areas = ar.async_get(hass)
    area = areas.async_create("Study")
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "controller")}
    )
    devices.async_update_device(device.id, area_id=area.id)
    registry = er.async_get(hass)
    for name in ("temperature", "humidity", "inherited", "private", "absent"):
        sensor = registry.async_get_or_create(
            "sensor",
            "test",
            name,
            suggested_object_id=name,
            device_id=None if name in ("temperature", "humidity") else device.id,
        )
        if name != "absent":
            attributes = (
                {"device_class": name} if name in ("temperature", "humidity") else {}
            )
            hass.states.async_set(sensor.entity_id, "20", attributes)
    areas.async_update(
        area.id,
        temperature_entity_id="sensor.temperature",
        humidity_entity_id="sensor.humidity",
    )
    await _save(hass, {"strategy": {"type": "areas"}})
    await _settle(hass)
    policy = {
        "sensor.temperature": True,
        "sensor.humidity": True,
        "sensor.inherited": True,
        "sensor.absent": True,
        "sensor.private": False,
    }
    hass_read_only_user.mock_policy({"entities": {"entity_ids": policy}})
    assert not hass_read_only_user.permissions.check_entity(
        "sensor.private", POLICY_READ
    )
    assert hass.states.get("sensor.absent") is None
    peer = await enrolled._panel(
        hass, entry, hass_ws_client, hass_read_only_access_token, enrolled._OFFERS
    )
    enrolled._configure_first_set(peer, "held")
    peer.first_set = True
    assert (await enrolled._drive(peer, clock=runtime_owner[1]))[id(peer)] == []
    await peer.report_applied(authority="panel", stream="held", hash="", count=0)
    assert (await _status(hass, entry))["areas_coverage"] == {
        "status": "missing_candidates",
        "candidates": 3,
        "missing": 3,
        "applied_matches": False,
    }
    assert (await peer.service.async_get_document("lovelace"))["seeded"] == []
    assert (await enrolled._drive(peer, clock=runtime_owner[1]))[id(peer)] == []
