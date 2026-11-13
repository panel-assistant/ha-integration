"""Dormant browser report callers, registered explicitly in disposable Core only."""

import asyncio
import json
from typing import Any

import pytest
from homeassistant.components import websocket_api
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_transport import (
    ws_browser_filter_report,
    ws_filter_context,
)
from tests.test_entity_filter_context import _browser_context
from tests.test_entity_filter_observation_policy import (
    _policy,
    _refresh_reload,
    _restore_existing_policy,
)
from tests.test_entity_filter_observations import Core, _binding, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import Native, _context, _send
from tests.test_entity_filter_transport import native as native
from tests.test_transport import entry as entry

REPORT = "panel_assistant/browser_filter_report"


def _report(**changes: Any) -> dict[str, Any]:
    return {
        "type": REPORT,
        "dashboard": "lovelace",
        "view": "room",
        "read": [],
        "missing": [],
        "dropped": 0,
        "complete": False,
        **changes,
    }


@pytest.fixture
async def browser(core: Core) -> Core:
    # No production command registration or frontend lifecycle claim is made.
    websocket_api.async_register_command(core.hass, ws_browser_filter_report)
    websocket_api.async_register_command(core.hass, ws_filter_context)
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    return core


async def test_browser_report_persists_raw_only_through_reload(browser: Core) -> None:
    before = await _restore_existing_policy(browser)
    registry = er.async_get(browser.hass)
    missing = registry.async_get_or_create(
        "sensor", "test", "missing", suggested_object_id="missing"
    ).entity_id
    response = await _send(
        browser.admin,
        _report(read=["sensor.new_q"], missing=[missing], dropped=2),
    )
    assert response["success"], response
    assert response["result"] == {
        "accepted": 2,
        "audit": {"status": "incomplete", "reason": "evidence_only"},
    }
    saved = await _wait_saved(browser.hass, "lovelace", {"sensor.new_q", missing})
    raw = saved["raw_observations"]
    assert set(raw["ids"]) == {"sensor.new_q", missing}
    assert raw["dropped"]["client"] == 2
    for row in raw["ids"].values():
        assert row["observer"] == "browser" and row["stream"] == "unfiltered"
        assert row["context_status"] == "absent"
    assert _policy(saved) == _policy(before)
    restored = await _refresh_reload(browser)
    assert restored["raw_observations"] == raw
    assert _policy(restored) == _policy(before)


@pytest.mark.parametrize("array", ["read", "missing"])
async def test_browser_checks_both_arrays_against_core_permissions(
    browser: Core,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    array: str,
) -> None:
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"sensor.allowed": {"read": True}}}}
    )
    for name in ("allowed", "denied"):
        if array == "read":
            browser.hass.states.async_set(f"sensor.{name}", "1")
        else:
            entity = er.async_get(browser.hass).async_get_or_create(
                "sensor", "test", name, suggested_object_id=name
            )
            assert entity.entity_id == f"sensor.{name}"
    client = await browser.clients(browser.hass, hass_read_only_access_token)
    response = await _send(
        client,
        _report(
            **{
                array: [
                    "sensor.allowed",
                    "sensor.denied",
                    "sensor.absent",
                    "sensor.allowed",
                ]
            }
        ),
    )
    assert response["success"] and response["result"]["accepted"] == 1
    saved = await _wait_saved(browser.hass, "lovelace", {"sensor.allowed"})
    raw = saved["raw_observations"]
    assert set(raw["ids"]) == {"sensor.allowed"}
    assert raw["dropped"]["denied"] == raw["dropped"]["unknown"] == 1
    assert saved["observed"] == {} and saved["report_day"] == 0


@pytest.mark.parametrize(
    "dashboard", ["dashboard-private", "dashboard-absent", "config"]
)
async def test_browser_unknown_or_inaccessible_dashboard_creates_no_document(
    browser: Core, hass_read_only_access_token: str, dashboard: str
) -> None:
    await browser.dashboard("dashboard-private", admin_only=True)
    client = await browser.clients(browser.hass, hass_read_only_access_token)
    response = await _send(client, _report(dashboard=dashboard, read=["light.static"]))
    assert response["success"] and response["result"]["accepted"] == 0
    await browser.service.async_refresh()
    await browser.reload()
    assert await browser.service.async_get_document(dashboard) is None
    assert (
        await Store(browser.hass, 1, documents.storage_key(dashboard)).async_load()
        is None
    )


async def test_browser_quiet_source_bound_completion_is_still_unqualified(
    browser: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _restore_existing_policy(browser)
    clock = [100.0]
    monkeypatch.setattr(browser.service.observations, "_now", lambda: clock[0])
    response = await _send(browser.admin, _browser_context())
    assert response["success"] and response["result"]["audit_eligible"] is False
    context = response["result"]
    first = await _send(
        browser.admin, _report(read=["sensor.new_q"], **_binding(context))
    )
    assert first["success"] and first["result"]["accepted"] == 1
    # A mature, clean completion cannot upgrade this diagnostic foundation.
    clock[0] += 61
    response = await _send(
        browser.admin,
        _report(complete=True, **_binding(context)),
    )
    assert response["success"]
    assert response["result"] == {
        "accepted": 0,
        "audit": {"status": "incomplete", "reason": "promotion_unqualified"},
    }
    saved = await _wait_saved(browser.hass, "lovelace", {"sensor.new_q"})
    assert (
        saved["raw_observations"]["ids"]["sensor.new_q"]["context_status"] == "current"
    )
    assert _policy(saved) == _policy(before)
    assert _policy(await _refresh_reload(browser)) == _policy(before)


async def test_browser_envelope_dashboard_is_independent_of_unknown_context(
    browser: Core,
) -> None:
    await browser.dashboard("dashboard-second")
    response = await _send(browser.admin, _browser_context())
    assert response["success"]
    binding = _binding(response["result"])
    binding["context"] = "unknown_context"
    for dashboard in ("lovelace", "dashboard-second"):
        response = await _send(
            browser.admin,
            _report(
                dashboard=dashboard, read=["light.static"], complete=True, **binding
            ),
        )
        assert response["success"] and response["result"]["accepted"] == 1
        assert response["result"]["audit"]["reason"] == "unknown_context"
        saved = await _wait_saved(browser.hass, dashboard, {"light.static"})
        row = saved["raw_observations"]["ids"]["light.static"]
        assert row["observer"] == "browser" and row["context_status"] == "unknown"
        assert saved["observed"] == {} and saved["report_day"] == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"session": "native_token"},
        {"applied": {"hash": "", "count": 0}},
        {"observer": "panel"},
        {"user_id": "another_user"},
        {"stream": "filtered"},
        {"complete": 1},
        {"dropped": True},
        {"dropped": -1},
        {"read": ["INVALID"]},
        {"missing": ["light.static"] * 1025},
        {"context": "partial"},
        {"loaded_source": {"version": "pa-lovelace-source-v1", "hash": "a" * 64}},
    ],
)
async def test_browser_schema_rejects_authority_claims_and_invalid_values(
    browser: Core, changes: dict[str, Any]
) -> None:
    before = await browser.service.async_get_document("lovelace")
    response = await _send(browser.admin, _report(**changes))
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert await browser.service.async_get_document("lovelace") == before


async def test_browser_message_id_cannot_be_boolean(browser: Core) -> None:
    await browser.admin.send_json({"id": True, **_report()})
    async with asyncio.timeout(5):
        response = await browser.admin.receive_json()
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert "raw_observations" not in await browser.service.async_get_document(
        "lovelace"
    )


def _sized_report(size: int, message_id: int) -> dict[str, Any]:
    message = {"id": message_id, **_report(view="café", read=["light.static"])}

    def length() -> int:
        return len(
            json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        )

    while size - length() > 258:
        message["read"].append("sensor." + "a" * 248)
    remaining = size - length()
    if remaining < 11:
        message["read"][-1] = message["read"][-1][:-20]
        remaining += 20
    message["read"].append("sensor." + "b" * (remaining - 10))
    assert length() == size
    return message


async def test_browser_caps_entire_utf8_envelope_including_core_id(
    browser: Core,
) -> None:
    await browser.admin.send_json(_sized_report(66560, (1 << 53) - 2))
    async with asyncio.timeout(5):
        response = await browser.admin.receive_json()
    assert response["success"] and response["result"]["accepted"] == 1
    saved = await _wait_saved(browser.hass, "lovelace", {"light.static"})
    assert set(saved["raw_observations"]["ids"]) == {"light.static"}
    await browser.admin.send_json(_sized_report(66561, (1 << 53) - 1))
    async with asyncio.timeout(5):
        response = await browser.admin.receive_json()
    assert not response["success"] and response["error"]["code"] == "invalid_format"
    assert (await browser.service.async_get_document("lovelace"))[
        "raw_observations"
    ] == saved["raw_observations"]


async def test_browser_report_on_native_socket_does_not_acquire_native_authority(
    native: Native,
) -> None:
    websocket_api.async_register_command(native.core.hass, ws_browser_filter_report)
    context = await _send(native.client, _context(native.token))
    assert context["success"]
    response = await _send(
        native.client,
        _report(read=["light.static"], complete=True, **_binding(context["result"])),
    )
    assert response["success"] and response["result"]["accepted"] == 1
    assert response["result"]["audit"]["reason"] == "unknown_context"
    assert native.session.filter_status is None
    saved = await _wait_saved(native.core.hass, "lovelace", {"light.static"})
    row = saved["raw_observations"]["ids"]["light.static"]
    assert row["observer"] == "browser" and row["stream"] == "unfiltered"
    assert row["context_status"] == "unknown"
    assert saved["observed"] == {} and saved["report_day"] == 0


async def test_browser_report_remains_unregistered_in_production(
    core: Core, entry: Any
) -> None:
    response = await _send(core.admin, _report(read=["light.static"]))
    assert not response["success"] and response["error"]["code"] == "unknown_command"
    assert "raw_observations" not in await core.service.async_get_document("lovelace")
