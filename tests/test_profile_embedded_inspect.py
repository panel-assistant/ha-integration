"""A rollback shown by embedded Profiles also protects central profile bytes."""

# ruff: noqa: F401, F811 -- shared HA and authenticated native-session fixtures.

import json
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.profile_convergence import (
    async_get_profile_convergence,
)

from .test_device_profiles import YAML, _ok, _request, _save, admin, library
from .test_embed import (
    SessionPanel,
    WsClientFactory,
    _open_session,
    _ui,
    entry,
    live,
    panel,
    session_panels,
)


@pytest.mark.parametrize("use_blob", [False, True], ids=["inline", "blob"])
async def test_embedded_profiles_read_keeps_exact_rollback_bytes(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    admin: Any,
    entry: MockConfigEntry,
    live: SessionPanel,
    use_blob: bool,
) -> None:
    if worker := async_get_profile_convergence(hass):
        await worker.async_stop()

    saved = await _save(admin)
    original = saved["profile"]
    key = original["key"]
    await _ok(
        admin,
        "save",
        yaml=YAML + "# a newer revision\n",
        edit_key=key,
        expected_generation=saved["generation"],
    )
    before = await _ok(admin, "list")
    assert next(p["can_delete"] for p in before["profiles"] if p["key"] == key)

    catalog = {
        "catalog_revision": 7,
        "profiles": [],
        "selection": {"mode": "auto"},
        "active": None,
        "activation": {
            "state": "active",
            "generation": 7,
            "previous": None,
            "desired": None,
        },
        "rollback_ref": original["ref"],
        "rollback_auto": False,
        "issues": [],
    }

    async def answer(event: dict[str, Any]) -> dict[str, Any]:
        result = catalog
        if use_blob:
            blob = await live.upload(event, json.dumps(catalog).encode())
            result = {"blob": {**blob, "type": "application/json"}}
        return {"outcome": "applied", "result": result}

    live.answers["profiles"] = answer
    ws = await hass_ws_client(hass)
    _, url = await _open_session(ws, entry.entry_id)
    reply = await _ui(
        ws,
        entry.entry_id,
        {"kind": "manage", "command_id": "embedded-profiles", "op": "profiles"},
    )
    assert reply["success"], reply
    panel_reply = reply["result"]
    assert panel_reply["outcome"] == "applied", panel_reply
    observed = panel_reply["result"]
    if use_blob:
        browser = await hass_client_no_auth()
        response = await browser.get(url + observed["blob"]["url"])
        assert response.status == 200
        observed = json.loads(await response.read())
    assert observed["rollback_ref"] == original["ref"]

    after = await _ok(admin, "list")
    assert after["generation"] == before["generation"]
    can_delete = next(p["can_delete"] for p in after["profiles"] if p["key"] == key)
    deleted = await _request(
        admin, "delete", key=key, expected_generation=after["generation"]
    )
    remaining = await _request(admin, "get", key=key)
    assert not deleted["success"], (can_delete, remaining)
    assert deleted["error"]["code"] == "profile_invalid"
    assert not can_delete
    assert remaining["success"], remaining
    assert remaining["result"]["profile"]["yaml"] == YAML
