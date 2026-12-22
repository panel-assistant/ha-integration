"""The address Repair follows the panel's session.

It says the panel is connected but its stored address does not answer. A
panel switched off is not connected, so its Repair goes when the session
does, and a session that has stopped answering never raises one.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import update_coordinator

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    NoAnswerError,
    RequestRefusedError,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_availability import MOVED, STORED, _issue, _load, _poll
from .test_availability import _connect as _connect_unmanaged
from .test_management import MANAGED, STATUS_BODY, Panel
from .test_management import _connect as _connect_managed
from .test_transport import HEALTH, STATUS, WsClientFactory

HEALTH_LINE = (
    "ha-paneld 0.9.11-rc1 panel=alpha build=2000 cfg=1a2b3c4d"
    f" did={HEALTH.discovery_id} identity=install vc=1200 proto=5-5\n"
)


async def test_session_end_withdraws_the_address_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """A panel switched off goes unavailable with nothing left in Repairs."""
    entry = await _load(hass, hass_read_only_user.id)
    client = await _connect_unmanaged(
        hass, hass_ws_client, hass_read_only_access_token, entry, None
    )
    await _poll(hass, entry, {"panel.local": CannotConnectError()})
    assert _issue(hass, entry) is not None

    await client.close()
    await hass.async_block_till_done()

    assert _issue(hass, entry) is None


def _http_blocked(
    calls: list[str], error: type[CannotConnectError] = CannotConnectError
) -> Any:
    async def _get_health(self: HaPaneldClient) -> Any:
        calls.append(self.address.host)
        raise error

    return patch.multiple(
        HaPaneldClient,
        async_get_health=_get_health,
        async_get_status=AsyncMock(return_value=STATUS),
    )


async def _connected(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    user_id: str,
    token: str,
) -> tuple[Any, Panel]:
    entry = await _load(hass, user_id)
    with patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(return_value=HEALTH),
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        panel = await _connect_managed(hass, hass_ws_client, token, MANAGED)
        await hass.async_block_till_done()
    # The test socket connects from loopback, which is never an address to
    # try; a real panel connects from its LAN address.
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    session.remote = MOVED
    return entry, panel


async def _probed(calls: list[str]) -> None:
    """Wait until the stored address and the session's own have both failed."""
    for _ in range(50):
        await asyncio.sleep(0)
    assert len(calls) >= 2


async def test_a_power_cut_never_leaves_an_address_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The session outlives the power by a heartbeat; it answers nothing then."""
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.05
    )
    calls: list[str] = []
    with _http_blocked(calls):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        assert (await panel.manage())["op"] == "snapshot"
        # The panel has no power: neither its address nor its session answers.
        await refresh
    assert len(calls) >= 2
    assert _issue(hass, entry) is None

    # The heartbeat then closes the session.
    await panel.client.close()
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None


async def test_a_connected_answering_panel_never_checks_its_dead_address(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """A working session needs no address Repair or outbound address proof."""
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    calls: list[str] = []
    with _http_blocked(calls):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        await refresh
        await hass.async_block_till_done()

    assert not calls
    assert _issue(hass, entry) is None
    assert entry.runtime_data.coordinator.connected


async def test_a_session_ending_during_the_probe_raises_nothing_after_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """A late failed probe cannot put back the Repair the session end withdrew."""
    entry = await _load(hass, hass_read_only_user.id)
    client = await _connect_unmanaged(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    probing = asyncio.Event()
    release = asyncio.Event()

    async def _get_health(self: HaPaneldClient) -> Any:
        if self.address.host != "panel.local":
            probing.set()
            await release.wait()
        raise CannotConnectError

    with patch.multiple(
        HaPaneldClient,
        async_get_health=_get_health,
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        await probing.wait()
        await client.close()
        await hass.async_block_till_done(wait_background_tasks=False)
        release.set()
        await refresh
        await hass.async_block_till_done()

    assert _issue(hass, entry) is None


async def test_a_power_cut_is_logged_at_info_where_home_assistant_offers_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Neither the session nor the address answers: an unreachable panel.

    Home Assistant 2026.12 logs an unreachable device once at info level;
    earlier versions log the same failure as an error.
    """
    caplog.set_level(logging.INFO)
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.05
    )
    with _http_blocked([], NoAnswerError):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        assert (await panel.manage())["op"] == "snapshot"
        await refresh
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success is False
    failures = [
        record
        for record in caplog.records
        if record.name == coordinator.logger.name
        and (
            "Error fetching" in record.getMessage()
            or "is unavailable" in record.getMessage()
        )
    ]
    assert len(failures) == 1, failures
    if hasattr(update_coordinator, "UpdateFailedUnreachable"):
        assert failures[0].levelno == logging.INFO
    else:
        assert failures[0].levelno == logging.ERROR


@pytest.mark.parametrize(
    ("result", "http_answers"),
    [({"health": 1, "status": 2}, True), ([1, 2], False)],
    ids=["bad-fields-http-up", "list-reply-http-down"],
)
async def test_a_session_that_answers_nonsense_is_still_an_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
    result: Any,
    http_answers: bool,
) -> None:
    """A panel that answers, but not with a snapshot, is not unreachable."""
    caplog.set_level(logging.INFO)
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    http = (
        patch.multiple(
            HaPaneldClient,
            async_get_health=AsyncMock(return_value=HEALTH),
            async_get_status=AsyncMock(return_value=STATUS),
        )
        if http_answers
        else _http_blocked([], NoAnswerError)
    )
    with http:
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(request, "applied", result=result)
        await refresh
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success is False
    failures = [
        record
        for record in caplog.records
        if record.name == coordinator.logger.name
        and (
            "Error fetching" in record.getMessage()
            or "is unavailable" in record.getMessage()
        )
    ]
    assert [record.levelno for record in failures] == [logging.ERROR], failures


OTHER_PANEL = replace(HEALTH, discovery_id="f" * 64)
# Home Assistant 2026.12 logs an unreachable device once at info level.
SILENT_LEVEL = (
    logging.INFO
    if hasattr(update_coordinator, "UpdateFailedUnreachable")
    else logging.ERROR
)


def _failure_levels(caplog: pytest.LogCaptureFixture, coordinator: Any) -> list[int]:
    return [
        record.levelno
        for record in caplog.records
        if record.name == coordinator.logger.name
        and (
            "Error fetching" in record.getMessage()
            or "is unavailable" in record.getMessage()
        )
    ]


@pytest.mark.parametrize(
    ("moved", "level"),
    [
        (RequestRefusedError(403, "Forbidden"), logging.ERROR),
        (OTHER_PANEL, logging.ERROR),
        (NoAnswerError(), SILENT_LEVEL),
    ],
    ids=["http-403", "another-panel", "no-answer"],
)
async def test_a_recovery_candidate_that_answers_makes_the_poll_an_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
    moved: Any,
    level: int,
) -> None:
    """The stored address is silent, but the address the panel talks from answers."""
    caplog.set_level(logging.INFO)
    entry = await _load(hass, hass_read_only_user.id)
    await _connect_unmanaged(hass, hass_ws_client, hass_read_only_access_token, entry)
    caplog.clear()

    await _poll(hass, entry, {STORED: NoAnswerError(), MOVED: moved})

    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success is False
    assert _failure_levels(caplog, coordinator) == [level]


@pytest.mark.parametrize(
    ("http", "level"),
    [
        (RequestRefusedError(403, "Forbidden"), logging.ERROR),
        (OTHER_PANEL, logging.ERROR),
        (NoAnswerError(), SILENT_LEVEL),
    ],
    ids=["http-403", "another-panel", "no-answer"],
)
async def test_an_address_that_answers_a_silent_session_makes_it_an_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    http: Any,
    level: int,
) -> None:
    """The session never answers; the outbound fallback hears something."""
    caplog.set_level(logging.INFO)
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.05
    )
    caplog.clear()

    # Only the stored address answers; the address the session came from is silent.
    answers = {STORED: http, MOVED: NoAnswerError()}

    async def _get_health(self: HaPaneldClient) -> Any:
        answer = answers[self.address.host]
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch.multiple(
        HaPaneldClient,
        async_get_health=_get_health,
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        assert (await panel.manage())["op"] == "snapshot"
        await refresh

    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success is False
    assert _failure_levels(caplog, coordinator) == [level]


async def test_a_session_that_answered_then_left_keeps_the_poll_an_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The session answers nonsense, then disconnects while every address is silent."""
    caplog.set_level(logging.INFO)
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    caplog.clear()
    probing = asyncio.Event()
    release = asyncio.Event()

    async def _get_health(self: HaPaneldClient) -> Any:
        probing.set()
        await release.wait()
        raise NoAnswerError

    with patch.multiple(
        HaPaneldClient,
        async_get_health=_get_health,
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        try:
            request = await panel.manage()
            await panel.answer(request, "applied", result=[1, 2])
            await asyncio.wait_for(probing.wait(), timeout=5)
            await panel.client.close()
            await hass.async_block_till_done(wait_background_tasks=False)
            assert async_get_sessions(hass).get(entry.entry_id) is None
        finally:
            release.set()
            await refresh

    assert coordinator.last_update_success is False
    assert _failure_levels(caplog, coordinator) == [logging.ERROR]


@pytest.mark.parametrize(
    ("answer", "level"),
    [(None, SILENT_LEVEL), ("pending_approval", logging.ERROR)],
    ids=["nothing", "pending-approval"],
)
async def test_a_session_that_only_said_pending_and_left_is_still_an_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
    answer: str | None,
    level: int,
) -> None:
    """An interim answer is an answer: the panel was there when it left."""
    caplog.set_level(logging.INFO)
    entry, panel = await _connected(
        hass, hass_ws_client, hass_read_only_user.id, hass_read_only_access_token
    )
    coordinator = entry.runtime_data.coordinator
    caplog.clear()
    with _http_blocked([], NoAnswerError):
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        if answer is not None:
            assert (await panel.answer(request, answer))["success"]
        await panel.client.close()
        await refresh

    assert coordinator.last_update_success is False
    assert _failure_levels(caplog, coordinator) == [level]


async def test_a_managed_session_opening_during_a_failed_poll_gets_no_address_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """The HTTP poll fails after the panel connected: no address Repair."""
    entry = await _load(hass, hass_read_only_user.id, address="192.168.1.225")
    probing = asyncio.Event()
    release = asyncio.Event()

    async def _get_health(self: HaPaneldClient) -> Any:
        probing.set()
        await release.wait()
        raise CannotConnectError

    with patch.multiple(
        HaPaneldClient,
        async_get_health=_get_health,
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        refresh = asyncio.create_task(entry.runtime_data.coordinator.async_refresh())
        await probing.wait()
        panel = await _connect_managed(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        release.set()
        await refresh
        await hass.async_block_till_done()
        assert _issue(hass, entry) is None
        await panel.client.close()
