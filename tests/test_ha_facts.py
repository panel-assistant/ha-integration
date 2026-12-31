"""Panel Assistant tells each panel the Home Assistant facts it used to read itself.

The accepted hello carries them as ``ha``; a session that grants management is
sent each section again when its value changes: the Area as ``ha_area.refresh``
(an older panel reads its Area again, as before), anything else as
``ha_facts.update``.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.assist_pipeline import (
    async_get_pipelines,
    async_update_pipeline,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.const import CONF_INSTALL_AREA_PENDING, DOMAIN
from custom_components.panel_assistant.device import async_refresh_panel_device
from custom_components.panel_assistant.voice import (
    COMMAND_VOICE_CONFIGURATION,
    VOICE_CONFIGURATION_SCHEMA,
)

from .test_availability import HEALTH, _load
from .test_device_name import _device
from .test_management import MANAGED, Panel, _connect, _http_answers
from .test_transport import DID, HELLO, OTHER_DID, WsClientFactory, _receive

_PUSHES = ("ha_area.refresh", "ha_facts.update", "snapshot")


def _queued(panel: Panel) -> deque[dict[str, Any]]:
    """Events that arrived while an answer's acknowledgement was awaited."""
    queued: deque[dict[str, Any]] = vars(panel).setdefault("queued", deque())
    return queued


async def _answer(
    hass: HomeAssistant,
    panel: Panel,
    event: dict[str, Any],
    outcome: str,
    **fields: Any,
) -> None:
    """Answer a request, then let its sender take the outcome."""
    await panel.client.send_json_auto_id(
        {
            "type": "panel_assistant/command_result",
            "session": panel.token,
            "command_id": event["command_id"],
            "outcome": outcome,
            **fields,
        }
    )
    while (message := await _receive(panel.client))["type"] != "result":
        _queued(panel).append(message)
    assert message["success"], message
    await hass.async_block_till_done()


async def _next(hass: HomeAssistant, panel: Panel) -> dict[str, Any]:
    """The next facts push or snapshot read; other management is declined."""
    while True:
        queued = _queued(panel)
        message = queued.popleft() if queued else await _receive(panel.client)
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "manage", event
        if event["op"] in _PUSHES:
            return event
        await _answer(hass, panel, event, "refused", code="unknown_command")


async def _pipelines(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "assist_pipeline", {})


async def _area_push(hass: HomeAssistant, panel: Panel) -> dict[str, Any]:
    request = await _next(hass, panel)
    assert request["op"] == "ha_area.refresh", request
    await _answer(hass, panel, request, "applied")
    area: dict[str, Any] = request["args"]["ha"]["area"]
    return area


async def _nothing_until_the_next_area_push(
    hass: HomeAssistant, panel: Panel, name: str
) -> None:
    """Prove silence on the wire: the next event is the push a new area causes."""
    await hass.async_block_till_done()
    ar.async_get(hass).async_create(name)
    area = await _area_push(hass, panel)
    assert name in [row["name"] for row in area["areas"]]


async def test_hello_carries_each_section(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await hass.config.async_update(
        latitude=51.50735, longitude=-0.12776, elevation=11, time_zone="Europe/London"
    )
    await _pipelines(hass)
    entry = await _load(hass, hass_admin_user.id)
    areas = ar.async_get(hass)
    kitchen = areas.async_create("Kitchen", icon="mdi:fridge")
    hall = areas.async_create("Hall")
    device = _device(hass, entry)
    dr.async_get(hass).async_update_device(device.id, area_id=kitchen.id)
    (pipeline,) = async_get_pipelines(hass)

    panel = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        HELLO["capabilities"],
        app={"version": "1.1.0-rc1", "version_code": 2679},
        features=["ha_facts_panels_v1"],
    )

    assert panel.result["ha"] == {
        "device_id": device.id,
        "area": {
            "id": kitchen.id,
            "name": "Kitchen",
            "admin": True,
            "areas": [
                {"area_id": kitchen.id, "name": "Kitchen", "icon": "mdi:fridge"},
                {"area_id": hall.id, "name": "Hall", "icon": None},
            ],
        },
        "site": {
            "latitude": 51.51,
            "longitude": -0.13,
            "elevation": 11,
            "time_zone": "Europe/London",
        },
        "pipelines": {
            "preferred_pipeline": pipeline.id,
            "pipelines": [
                {
                    "id": pipeline.id,
                    "name": pipeline.name,
                    "tts_language": pipeline.tts_language,
                }
            ],
        },
        # Alone, the roster is the panel itself (``test_panel_roster.py``).
        "panels": [{"id": DID, "addresses": [], "port": 8888, "self": True}],
        "relay_labels": {},
    }


async def test_the_panel_is_offered_only_assistants_it_may_send_back(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    """One assistant too long to report would cost the panel every wake word."""
    await _pipelines(hass)
    await _load(hass, hass_admin_user.id)
    (saved,) = async_get_pipelines(hass)
    longest = "conversation." + "a" * 51
    live = [replace(saved, id=pipeline_id) for pipeline_id in (longest, longest + "a")]
    with patch(
        "homeassistant.components.assist_pipeline.pipeline"
        ".async_get_conversation_entity_pipelines",
        return_value=live,
        create=True,
    ):
        panel = await _connect(hass, hass_ws_client, hass_access_token, MANAGED)

    offered = [row["id"] for row in panel.result["ha"]["pipelines"]["pipelines"]]
    assert offered == [saved.id, longest]
    for pipeline_id in offered:
        VOICE_CONFIGURATION_SCHEMA(
            {
                "id": 1,
                "type": COMMAND_VOICE_CONFIGURATION,
                "session": panel.token,
                "enabled": True,
                "wake_words": [{"id": "okay_nabu", "wake_word": "Okay Nabu"}],
                "active": ["okay_nabu"],
                "pipelines": {"okay_nabu": pipeline_id},
            }
        )


async def test_hello_before_the_device_exists_states_neither_device_nor_area(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    registry = dr.async_get(hass)
    registry.async_remove_device(_device(hass, entry).id)
    await hass.async_block_till_done()

    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    facts = panel.result["ha"]
    assert "device_id" not in facts
    assert "pipelines" not in facts  # assist_pipeline is not loaded
    assert facts["area"] == {"id": None, "name": None, "admin": False, "areas": []}

    # The device arriving is a new fact; its Area, still none, is not. Core
    # restores a removed device and announces it as an update, not a create.
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Sonoff",
    )
    request = await _next(hass, panel)
    assert request["op"] == "ha_facts.update"
    assert request["args"] == {"ha": {"device_id": device.id}}
    await _answer(hass, panel, request, "applied")
    await _nothing_until_the_next_area_push(hass, panel, "Loft")


async def test_area_changes_push_the_area_section(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    areas = ar.async_get(hass)
    study = areas.async_create("Study")
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    registry = dr.async_get(hass)
    device = _device(hass, entry)

    # A new area reaches every panel's list.
    kitchen = areas.async_create("Kitchen")
    area = await _area_push(hass, panel)
    assert area["id"] is None
    assert [row["name"] for row in area["areas"]] == ["Study", "Kitchen"]

    # Moving the device names its new Area.
    registry.async_update_device(device.id, area_id=kitchen.id)
    area = await _area_push(hass, panel)
    assert (area["id"], area["name"]) == (kitchen.id, "Kitchen")

    # Renaming its Area does too.
    areas.async_update(kitchen.id, name="Galley")
    area = await _area_push(hass, panel)
    assert (area["id"], area["name"]) == (kitchen.id, "Galley")
    assert study.id in [row["area_id"] for row in area["areas"]]

    # A device change that is not an Area move sends nothing.
    registry.async_update_device(device.id, configuration_url="http://panel.test/")
    await _nothing_until_the_next_area_push(hass, panel, "Attic")


async def _choose_area(
    panel: Panel, area_id: str | None, **fields: Any
) -> dict[str, Any]:
    """Send the panel's chosen Area; return Home Assistant's answer."""
    await panel.client.send_json_auto_id(
        {
            "type": "panel_assistant/area",
            "session": panel.token,
            "area_id": area_id,
            **fields,
        }
    )
    while (message := await _receive(panel.client))["type"] != "result":
        _queued(panel).append(message)
    return message


async def test_a_panel_moves_its_own_device_between_existing_areas(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """Without an administrator account: Panel Assistant does the move."""
    entry = await _load(hass, hass_read_only_user.id)
    areas = ar.async_get(hass)
    office = areas.async_create("Office")
    kitchen = areas.async_create("Kitchen")
    dr.async_get(hass).async_update_device(_device(hass, entry).id, area_id=office.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    assert panel.result["area_command"] is True
    assert panel.result["ha"]["area"]["name"] == "Office"

    assert (await _choose_area(panel, kitchen.id))["success"]
    assert _device(hass, entry).area_id == kitchen.id
    area = await _area_push(hass, panel)
    assert (area["id"], area["name"]) == (kitchen.id, "Kitchen")

    # "No area" clears it.
    assert (await _choose_area(panel, None))["success"]
    assert _device(hass, entry).area_id is None
    assert (await _area_push(hass, panel))["id"] is None


async def test_no_area_chosen_after_an_install_is_not_filled_in_later(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """The one-time install default must not undo what the person chose."""
    entry = await _load(hass, hass_read_only_user.id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_INSTALL_AREA_PENDING: True}
    )
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    assert (await _choose_area(panel, None))["success"]
    async_refresh_panel_device(
        hass,
        entry.entry_id,
        DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, suggested_area="Living Room"
        ),
    )

    assert _device(hass, entry).area_id is None


async def test_an_area_deleted_meanwhile_is_refused_and_never_created(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    areas = ar.async_get(hass)
    office = areas.async_create("Office")
    kitchen = areas.async_create("Kitchen")
    dr.async_get(hass).async_update_device(_device(hass, entry).id, area_id=office.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    areas.async_delete(kitchen.id)

    refused = await _choose_area(panel, kitchen.id)

    assert refused["error"]["code"] == "invalid_value"
    assert _device(hass, entry).area_id == office.id
    assert [area.id for area in areas.async_list_areas()] == [office.id]
    # The panel's list no longer offers it.
    area = await _area_push(hass, panel)
    assert [row["area_id"] for row in area["areas"]] == [office.id]


async def test_a_panel_cannot_move_another_panels_device(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """Not by naming its session, and not by naming its device."""
    own = await _load(hass, hass_read_only_user.id, unique_id=DID)
    theirs = await _load(
        hass,
        hass_admin_user.id,
        unique_id=OTHER_DID,
        address="192.168.1.31",
        health=replace(HEALTH, discovery_id=OTHER_DID),
    )
    areas = ar.async_get(hass)
    office = areas.async_create("Office")
    kitchen = areas.async_create("Kitchen")
    registry = dr.async_get(hass)
    for entry in (own, theirs):
        registry.async_update_device(_device(hass, entry).id, area_id=office.id)
    other = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, did=OTHER_DID
    )
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    assert other.result["entry_id"] == theirs.entry_id
    assert panel.result["entry_id"] == own.entry_id

    refused = await _choose_area(panel, kitchen.id, session=other.token)
    assert refused["error"]["code"] == "session_unknown"
    assert _device(hass, own).area_id == office.id

    moved = await _choose_area(
        panel,
        kitchen.id,
        device_id=_device(hass, theirs).id,
        entry_id=theirs.entry_id,
    )
    assert moved["success"]
    assert _device(hass, own).area_id == kitchen.id
    assert _device(hass, theirs).area_id == office.id


async def test_a_site_change_is_pushed_as_a_facts_update(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _load(hass, hass_read_only_user.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    await hass.config.async_update(latitude=48.8566, longitude=2.3522)
    request = await _next(hass, panel)
    assert request["op"] == "ha_facts.update"
    assert request["args"]["ha"].keys() == {"site"}
    site = request["args"]["ha"]["site"]
    assert (site["latitude"], site["longitude"]) == (48.86, 2.35)
    await _answer(hass, panel, request, "applied")

    # An update that changes nothing the panel is told sends nothing.
    await hass.config.async_update(latitude=48.8571)
    await _nothing_until_the_next_area_push(hass, panel, "Cellar")


async def test_an_older_panel_never_gets_facts_updates_again_but_still_area_pushes(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _load(hass, hass_read_only_user.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    await hass.config.async_update(latitude=40.0)
    request = await _next(hass, panel)
    assert request["op"] == "ha_facts.update"
    await _answer(hass, panel, request, "refused", code="unknown_command")
    await hass.async_block_till_done()

    await hass.config.async_update(latitude=41.0)
    await _nothing_until_the_next_area_push(hass, panel, "Porch")

    # The oldest panels refuse the Area request too: the same Area is not sent
    # again, and the refusal does not bring the facts update back.
    ar.async_get(hass).async_create("Shed")
    request = await _next(hass, panel)
    assert request["op"] == "ha_area.refresh"
    await _answer(hass, panel, request, "refused", code="unknown_command")
    await hass.config.async_update(latitude=42.0)
    await _nothing_until_the_next_area_push(hass, panel, "Barn")


async def test_a_pipeline_change_is_noticed_at_the_next_coordinator_cycle(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _pipelines(hass)
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    async def cycle() -> list[dict[str, Any]]:
        """Run one coordinator cycle; return the pushes it sent besides its read."""
        pushes: list[dict[str, Any]] = []
        with _http_answers():
            refresh = asyncio.ensure_future(coordinator.async_refresh())
            while True:
                request = await _next(hass, panel)
                await _answer(hass, panel, request, "applied", result={})
                if request["op"] == "snapshot":
                    break
                pushes.append(request)
            await refresh
            await hass.async_block_till_done()
        return pushes

    # Unchanged facts send nothing.
    assert await cycle() == []

    (pipeline,) = async_get_pipelines(hass)
    await async_update_pipeline(hass, pipeline, name="Kitchen voice")
    pushes = await cycle()
    if not pushes:  # sent in the background, after the cycle's own read
        pushes = [await _next(hass, panel)]
        await _answer(hass, panel, pushes[0], "applied")
    (push,) = pushes
    assert push["op"] == "ha_facts.update"
    assert push["args"]["ha"]["pipelines"]["pipelines"][0]["name"] == "Kitchen voice"


async def test_a_session_without_management_is_sent_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _load(hass, hass_read_only_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, HELLO["capabilities"]
    )
    assert "area" in panel.result["ha"]

    ar.async_get(hass).async_create("Kitchen")
    await hass.config.async_update(latitude=40.0)
    await hass.async_block_till_done()
    with pytest.raises(TimeoutError):
        await _receive(panel.client, 0.5)


async def test_the_area_list_is_bounded_and_drops_over_long_rows(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _load(hass, hass_read_only_user.id)
    areas = ar.async_get(hass)
    areas.async_create("x" * 256)
    for number in range(257):
        areas.async_create(f"Room {number}")

    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    names = [row["name"] for row in panel.result["ha"]["area"]["areas"]]
    assert names == [f"Room {number}" for number in range(256)]


async def test_a_session_without_management_is_told_in_its_hello_only(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id)
    panel = await _connect(
        hass, hass_ws_client, hass_access_token, HELLO["capabilities"]
    )
    assert "area" in panel.result["ha"]

    ar.async_get(hass).async_create("Kitchen")
    await hass.config.async_update(latitude=10.0, longitude=20.0)
    await hass.async_block_till_done()

    # Pushes are management requests, which this session never granted.
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(panel.client.receive_json(), 0.5)
