"""Preserve authoritative manual intent through real Core entity renames."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_admin import (
    async_setup_filter_admin,
)
from custom_components.panel_assistant.entity_filter_documents import (
    async_setup_filter_documents,
)

WsFactory = Callable[..., Awaitable[Any]]
_PREFIX = "panel_assistant/entity_filter/document/"


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use actual Store files rather than the plugin's in-memory shortcut."""
    return {}


async def _request(client: Any, command: str, **payload: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": _PREFIX + command, **payload})
    response = await client.receive_json()
    assert response["success"], response
    return response["result"]


async def _current(client: Any) -> dict[str, Any]:
    return await _request(client, "get", dashboard="lovelace")


async def _edit(client: Any, entity_id: str, mode: str) -> dict[str, Any]:
    current = await _current(client)
    proof = next(
        (
            row.get("exclusion_confirmation")
            for row in current["entities"]["items"]
            if row["entity_id"] == entity_id
        ),
        None,
    )
    confirmation = {"exclusion_confirmation": proof} if proof is not None else {}
    return await _request(
        client,
        "set_mode",
        dashboard="lovelace",
        entity_id=entity_id,
        mode=mode,
        incarnation=current["document"]["incarnation"],
        edit_revision=current["document"]["edit_revision"],
        **confirmation,
    )


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done()
    await asyncio.sleep(0.08)
    await hass.async_block_till_done()


async def _setup(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, Any, str]:
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 0.01)
    entry = er.async_get(hass).async_get_or_create(
        "sensor", "test", "manual-rename", suggested_object_id="original"
    )
    hass.states.async_set(entry.entity_id, "1")
    hass.states.async_set("sensor.destination", "2")
    await (
        hass.data[LOVELACE_DATA]
        .dashboards[None]
        .async_save(
            {
                "views": [
                    {
                        "cards": [
                            {
                                "type": "entities",
                                "entities": [entry.entity_id, "sensor.destination"],
                            }
                        ]
                    }
                ]
            }
        )
    )
    await async_setup_filter_documents(hass)
    await async_setup_filter_admin(hass)
    service = hass.data[DOMAIN][documents.DATA_DOCUMENTS]
    await service.async_set_panel_scope("test-panel", "lovelace", None)
    await _settle(hass)
    client = await hass_ws_client(hass)
    await _edit(client, entry.entity_id, "pinned")
    return client, service, entry.entity_id


@pytest.mark.parametrize("destination_mode", ["excluded", "pinned", "automatic"])
async def test_manual_rename_conflict_preserves_both_intents_and_attribution(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    destination_mode: str,
) -> None:
    """A real rename cannot discard either row's mode or server attribution."""
    client, service, original_id = await _setup(hass, hass_ws_client, monkeypatch)
    if destination_mode == "automatic":
        await _edit(client, "sensor.destination", "pinned")
    await _edit(client, "sensor.destination", destination_mode)
    # Core refuses renames into a live registry or state ID. The spelling can
    # nevertheless retain attributed manual intent after its state disappears.
    hass.states.async_remove("sensor.destination")
    await _settle(hass)
    before = await service.async_get_document("lovelace")
    er.async_get(hass).async_update_entity(
        original_id, new_entity_id="sensor.destination"
    )
    await _settle(hass)
    current = await _current(client)
    assert current["document"]["unavailable"] == "manual_conflict"
    assert current["document"]["analysis_available"] is False
    retained = await service.async_get_document("lovelace")
    assert retained["manual_conflict"]["old"] == original_id
    assert retained["manual_conflict"]["new"] == "sensor.destination"
    assert {
        key: value for key, value in retained.items() if key != "manual_conflict"
    } == before
    assert retained["pins"] == before["pins"]
    assert retained["exclusions"] == before["exclusions"]
    assert retained["manual_entries"] == before["manual_entries"]
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        == retained
    )


async def test_ordinary_manual_rename_preserves_actor_and_increments_edit_revision(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-conflicting rename carries attribution through the actual refresh/store."""
    _client, service, original_id = await _setup(hass, hass_ws_client, monkeypatch)
    before = await service.async_get_document("lovelace")
    er.async_get(hass).async_update_entity(original_id, new_entity_id="sensor.renamed")
    await _settle(hass)
    current = await service.async_get_document("lovelace")
    assert current["pins"] == ["sensor.renamed"]
    assert current["manual_entries"] == {
        "sensor.renamed": before["manual_entries"][original_id]
    }
    assert current["edit_revision"] == before["edit_revision"] + 1
    assert (
        await Store[dict[str, Any]](
            hass, 1, documents.storage_key("lovelace")
        ).async_load()
        == current
    )
