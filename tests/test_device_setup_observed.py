"""Native status can settle pending device setup without another setup pass."""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import device_setup
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
)
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.repairs_failure import (
    async_record_apk_submission,
)
from custom_components.panel_assistant.status import parse_status_response

from .test_device_setup_trigger import (
    SESSION_HEALTH,
    _issue,
    _owed,
    _prepare,
    _set_up,
    panel,  # noqa: F401
    sent,  # noqa: F401
)
from .test_management import MANAGED, STATUS_BODY, _connect
from .test_transport import WsClientFactory, _receive


@pytest.mark.parametrize(
    "unconfirmed",
    [
        None,
        {"admin_active": False, "vendor_setup_required": False},
        {"admin_active": True, "vendor_setup_required": True},
        {"admin_active": True},
        {"admin_active": 1, "vendor_setup_required": False},
        {"admin_active": True, "vendor_setup_required": 0},
    ],
    ids=[
        "legacy",
        "admin-inactive",
        "vendor-pending",
        "missing-key",
        "numeric-admin",
        "numeric-vendor",
    ],
)
async def test_current_panel_report_settles_owed_setup(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    unconfirmed: dict[str, object] | None,
) -> None:
    """Require affirmative proof from a settled, currently managed panel."""
    _prepare(panel, "updated_elsewhere")
    entry = panel.entry
    recorded = entry.data[CONF_DEVICE_SETUP]
    complete = {"admin_active": True, "vendor_setup_required": False}
    http_body = json.dumps({**json.loads(STATUS_BODY), "device_setup": complete})
    monkeypatch.setattr(
        HaPaneldClient,
        "async_get_status",
        AsyncMock(return_value=parse_status_response(http_body)),
    )
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL},
    )
    await _set_up(hass, entry)
    assert _owed(entry) == device_setup.OWED_INSTALL
    assert _issue(hass, entry) is not None

    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    coordinator = entry.runtime_data.coordinator
    body = json.loads(STATUS_BODY)
    if unconfirmed is not None:
        body["device_setup"] = unconfirmed
    health = SESSION_HEALTH.format(vc=panel.state.health.version_code, pending=0)
    snapshots = 0
    request_started = asyncio.Event()
    reply_allowed = asyncio.Event()
    reply_allowed.set()
    other_ops: list[str] = []

    async def respond() -> None:
        nonlocal snapshots
        while True:
            message = await _receive(connected.client)
            event = message.get("event", {})
            if event.get("kind") != "manage":
                continue
            if event["op"] != "snapshot":
                other_ops.append(event["op"])
                await connected.reply(event, "refused", code="unknown_command")
                continue
            snapshots += 1
            request_started.set()
            await reply_allowed.wait()
            await connected.reply(
                event, "applied", result={"health": health, "status": json.dumps(body)}
            )

    async def refresh() -> None:
        before = snapshots
        await asyncio.wait_for(coordinator.async_refresh(), 10)
        assert snapshots > before
        assert coordinator.last_update_success

    responder = asyncio.create_task(respond())
    try:
        await hass.async_block_till_done()
        await refresh()
        assert _owed(entry) == device_setup.OWED_INSTALL
        assert _issue(hass, entry) is not None

        body["device_setup"] = complete
        health = health.replace("home_pending=0", "home_pending=1")
        await refresh()
        assert _owed(entry) == device_setup.OWED_INSTALL
        assert _issue(hass, entry) is not None

        health = health.replace("home_pending=1", "home_pending=0").replace(
            "setup_complete=1", "setup_complete=0"
        )
        await refresh()
        assert _owed(entry) == device_setup.OWED_INSTALL
        assert _issue(hass, entry) is not None

        health = health.replace("setup_complete=0", "setup_complete=1")
        assert claim_panel_operation(hass, entry.entry_id)
        try:
            await refresh()
            assert _owed(entry) == device_setup.OWED_INSTALL
            assert _issue(hass, entry) is not None
        finally:
            release_panel_operation(hass, entry.entry_id)

        request_started.clear()
        reply_allowed.clear()
        stale = asyncio.create_task(refresh())
        await asyncio.wait_for(request_started.wait(), 10)
        assert claim_panel_operation(hass, entry.entry_id)
        device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
        release_panel_operation(hass, entry.entry_id)
        reply_allowed.set()
        await stale
        assert _owed(entry) == device_setup.OWED_INSTALL
        assert _issue(hass, entry) is not None

        if unconfirmed is None:
            build = ReleaseArtifact(
                "build-9001",
                "1.0.0",
                "panel.apk",
                "https://example.test/panel.apk",
                "0" * 64,
            )
            await async_record_apk_submission(
                hass, entry.entry_id, "1.0.0 build 9001", build
            )
            await refresh()
            assert _owed(entry) == device_setup.OWED_INSTALL
            assert _issue(hass, entry) is not None
            health = SESSION_HEALTH.format(vc=9001, pending=0)

        await refresh()
        assert CONF_DEVICE_SETUP_OWED not in entry.data
        assert _issue(hass, entry) is None
        assert entry.data[CONF_DEVICE_SETUP] == recorded
        assert sent == other_ops == []
    finally:
        responder.cancel()
        with suppress(asyncio.CancelledError):
            await responder
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("home_token", "setup_cleared"),
    [
        ("", False),
        (" home_pending=unknown", False),
        (" home_pending=0 home_pending=1", False),
        (" home_pending=0", True),
    ],
    ids=["missing-home", "malformed-home", "duplicate-home", "additive-status"],
)
async def test_authenticated_report_needs_explicit_home_resolution(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
    home_token: str,
    setup_cleared: bool,
) -> None:
    """Only explicit HOME resolution and positive setup evidence clear the Repair."""
    _prepare(panel, "no_record")
    entry = panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE},
    )
    await _set_up(hass, entry)
    assert _owed(entry) == device_setup.OWED_UPDATE
    assert _issue(hass, entry) is not None

    connected = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, MANAGED
    )
    coordinator = entry.runtime_data.coordinator
    health = SESSION_HEALTH.format(vc=panel.state.health.version_code, pending=0)
    health = health.replace(" home_pending=0", home_token)
    setup = {"admin_active": True, "vendor_setup_required": False}
    if setup_cleared:
        setup["additional_field"] = True
    status = json.dumps({**json.loads(STATUS_BODY), "device_setup": setup})

    refresh = asyncio.create_task(coordinator.async_refresh())
    try:
        request = await connected.manage()
        assert request["op"] == "snapshot"
        await connected.reply(
            request, "applied", result={"health": health, "status": status}
        )
        await refresh
        if setup_cleared:
            assert CONF_DEVICE_SETUP_OWED not in entry.data
            assert _issue(hass, entry) is None
        else:
            assert _owed(entry) == device_setup.OWED_UPDATE
            assert _issue(hass, entry) is not None
        assert sent == []
    finally:
        refresh.cancel()
        with suppress(asyncio.CancelledError):
            await refresh
        await hass.config_entries.async_unload(entry.entry_id)


async def test_retired_session_cannot_clear_owed_setup(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    panel: Any,  # noqa: F811
    sent: list[str],  # noqa: F811
) -> None:
    """A positive reply from the replaced connection cannot settle a debt."""
    _prepare(panel, "no_record")
    entry = panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_DEVICE_SETUP_OWED: device_setup.OWED_UPDATE},
    )
    await _set_up(hass, entry)
    coordinator = entry.runtime_data.coordinator
    old = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    health = SESSION_HEALTH.format(vc=panel.state.health.version_code, pending=0)
    complete = json.dumps(
        {
            **json.loads(STATUS_BODY),
            "device_setup": {"admin_active": True, "vendor_setup_required": False},
        }
    )
    refresh = asyncio.create_task(coordinator.async_refresh())
    try:
        old_request = await old.manage()
        assert old_request["op"] == "snapshot"
        new = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
        current_request = await new.manage()
        assert current_request["op"] == "snapshot"
        assert (await _receive(old.client))["event"]["kind"] == "session_closed"
        obsolete = await old.answer(
            old_request, "applied", result={"health": health, "status": complete}
        )
        assert not obsolete["success"]
        current = await new.answer(
            current_request, "applied", result={"health": health, "status": STATUS_BODY}
        )
        assert current["success"]
        await refresh
        assert coordinator.last_update_success
        assert _owed(entry) == device_setup.OWED_UPDATE
        assert _issue(hass, entry) is not None
        assert sent == []
        assert CONF_DEVICE_SETUP not in entry.data
    finally:
        refresh.cancel()
        with suppress(asyncio.CancelledError):
            await refresh
        await hass.config_entries.async_unload(entry.entry_id)
