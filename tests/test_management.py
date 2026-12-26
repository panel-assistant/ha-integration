"""Management over the panel's own session.

A panel whose session grants management is read and written on that session,
so Panel Assistant needs no route back to the panel. HTTP stays the carrier
for a panel that does not offer it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_store import _failure_store
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_backup_reclaim import _Pass
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import async_get_panel_backups
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    signal_session_changed,
)

from .test_availability import STATUS_ENTITY, _load, _state
from .test_transport import DID, HEALTH, HELLO, STATUS, WsClientFactory, _receive, _send

STATUS_BODY = (Path(__file__).parent / "fixtures" / "status.json").read_text()
# The panel's own health line, as /health serves it, at a build HTTP never saw.
HEALTH_LINE = (
    f"ha-paneld 0.9.11-rc1 panel=alpha build=2000 cfg=1a2b3c4d did={DID}"
    " identity=install vc=1200 proto=5-5\n"
)
MANAGED = [*HELLO["capabilities"], "management"]


class Panel:
    """A panel's session as the panel sees it."""

    def __init__(self, client: Any, hello: dict[str, Any]) -> None:
        self.client = client
        self.result = hello["result"]
        self.token: str = hello["result"]["session"]

    async def manage(self) -> dict[str, Any]:
        """Receive the next event, which must be a management request."""
        message = await _receive(self.client)
        assert message["type"] == "event", message
        event: dict[str, Any] = message["event"]
        assert event["kind"] == "manage", event
        assert event["session"] == self.token
        return event

    async def reply(self, event: dict[str, Any], outcome: str, **fields: Any) -> None:
        """Answer without reading the acknowledgement.

        A panel serving several requests at once must not take the next
        message for its acknowledgement: it may be another request.
        """
        await self.client.send_json_auto_id(
            {
                "type": "panel_assistant/command_result",
                "session": self.token,
                "command_id": event["command_id"],
                "outcome": outcome,
                **fields,
            }
        )

    async def answer(self, event: dict[str, Any], outcome: str, **fields: Any) -> Any:
        return await _send(
            self.client,
            {
                "type": "panel_assistant/command_result",
                "session": self.token,
                "command_id": event["command_id"],
                "outcome": outcome,
                **fields,
            },
        )


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    capabilities: list[str],
    **hello_fields: Any,
) -> Panel:
    client = await hass_ws_client(hass, token)
    await client.send_json_auto_id(
        {**HELLO, "capabilities": capabilities, **hello_fields}
    )
    hello = await _receive(client)
    assert hello["success"], hello
    return Panel(client, hello)


def _http_answers(health: Any = None) -> Any:
    """The panel's stored address answers as it always has."""
    return patch.multiple(
        HaPaneldClient,
        async_get_health=health
        or AsyncMock(return_value=dataclasses.replace(HEALTH, version_code=1200)),
        async_get_status=AsyncMock(return_value=STATUS),
    )


def _http_blocked() -> Any:
    """Home Assistant cannot open a connection to the panel at any address."""
    return patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(side_effect=CannotConnectError),
        async_get_status=AsyncMock(side_effect=CannotConnectError),
    )


async def test_health_and_status_arrive_over_the_session_with_http_blocked(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    with _http_blocked():
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        assert "management" in panel.result["capabilities"]
        # The session opening while the address fails asks for a read at once.
        request = await panel.manage()
        assert request["op"] == "snapshot"
        answered = await panel.answer(
            request,
            "applied",
            result={"health": HEALTH_LINE, "status": STATUS_BODY},
        )
        assert answered["success"], answered
        await hass.async_block_till_done()

    assert coordinator.last_update_success
    assert coordinator.data.health.build == "2000"
    assert coordinator.data.health.version_code == 1200
    assert coordinator.data.status is not None
    assert coordinator.data.status.warning_count == 1
    # The address still does not answer, which the operations HTTP carries need.
    assert not coordinator.reachable
    assert _state(hass, STATUS_ENTITY) == "connected"
    assert hass.states.get(STATUS_ENTITY).attributes["build"] == "2000"


async def test_backup_reclaim_database_operations_have_the_longer_panel_deadline(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    with _http_blocked():
        await entry.runtime_data.coordinator.async_refresh()
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        snapshot = await panel.manage()
        assert snapshot["op"] == "snapshot"
        assert snapshot["deadline_ms"] == 10_000
        await panel.answer(
            snapshot, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        await hass.async_block_till_done()

        store = async_get_panel_backups(hass)
        session = async_get_sessions(hass).get(entry.entry_id)
        reclaim = _Pass(hass, store, entry, session)
        artifact = {
            "id": "superseded-v2-" + ("a" * 64),
            "sha256": "b" * 64,
            "size": 4096,
        }
        for op, args, deadline, result in (
            ("backup_reclaim_inventory", {}, 60_000, {"artifacts": [artifact]}),
            ("backup_reclaim_read", artifact, 60_000, {"blob": {}}),
            ("backup_reclaim_commit", artifact, 60_000, {"status": "reclaimed"}),
            ("backup_reclaim_preview", {"blob": {}}, 10_000, {"ok": True}),
        ):
            task = asyncio.create_task(reclaim._ask(op, args))
            try:
                frame = await panel.manage()
                assert frame["op"] == op
                assert frame["args"] == args
                assert frame["deadline_ms"] == deadline
                await panel.answer(frame, "applied", result=result)
                assert await task == result
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task


async def test_a_session_read_that_fails_never_falls_back_to_http_data(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    with _http_answers():
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(request, "failed", code="failed")
        await refresh

    assert not coordinator.last_update_success
    # The address answered, so HTTP-carried operations still may run.
    assert coordinator.reachable
    assert coordinator.available


async def test_a_replacement_during_snapshot_keeps_polling_over_management(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """The new connection answers the poll and a late old reply stays retired."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    old = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    health = AsyncMock(side_effect=CannotConnectError)
    with _http_answers(health):
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        old_request = await old.manage()
        assert old_request["op"] == "snapshot"
        new = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
        request = await asyncio.wait_for(new.manage(), timeout=1)
        assert request["op"] == "snapshot"
        reply = await new.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
        )
        assert reply["success"], reply
        await refresh
    health.assert_not_awaited()
    assert coordinator.last_update_success
    assert hass.states.get(STATUS_ENTITY).attributes["build"] == "2000"
    previous = coordinator.data
    assert (await _receive(old.client))["event"]["kind"] == "session_closed"
    late = await old.answer(
        old_request, "applied", result={"health": HEALTH_LINE, "status": STATUS_BODY}
    )
    assert not late["success"]
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert coordinator.data is previous


@pytest.mark.parametrize("address_answers", [True, False])
async def test_snapshot_timeouts_preserve_only_verified_http_health(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    address_answers: bool,
) -> None:
    """Slow optional diagnostics cannot hide health that this panel just answered."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.01
    )
    health = AsyncMock(
        return_value=HEALTH,
        side_effect=None if address_answers else CannotConnectError,
    )
    status = AsyncMock(return_value=STATUS)
    with patch.multiple(
        HaPaneldClient, async_get_health=health, async_get_status=status
    ):
        for _ in range(2):
            refresh = asyncio.ensure_future(coordinator.async_refresh())
            request = await panel.manage()
            assert request["op"] == "snapshot"
            # No answer: exercise the actual management deadline twice.
            await refresh
            assert coordinator.last_update_success is address_answers
            if address_answers:
                assert coordinator.data.health == HEALTH
                assert coordinator.data.status is None
                assert coordinator.data.status_error == "unavailable"

    if address_answers:
        assert "Unable to read panel health" not in caplog.text
    else:
        assert "Unable to read panel health" in caplog.text
    assert health.await_count >= 2
    status.assert_not_awaited()


@pytest.mark.parametrize("retired_by", ["address", "identity", "repair"])
async def test_a_snapshot_timeout_cannot_publish_a_retired_health_probe(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    retired_by: str,
) -> None:
    """A good probe loses authority when its address, identity or session retires."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.01
    )
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    saved_events: list[dict[str, Any]] = []
    if retired_by == "repair":
        await async_record_update_failure(
            hass, entry.entry_id, entry.title, "0.9.8-rc1 build 1", RuntimeError()
        )

        saved_events = await async_failure_events(hass, issue_id)
        assert saved_events
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

        async def health_after_address_edit() -> Any:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: "192.168.1.77"}
            )
            await asyncio.sleep(0)
            return dataclasses.replace(HEALTH, version_code=1200)

        health_read = AsyncMock(side_effect=health_after_address_edit)
    with _http_answers(health_read if retired_by == "repair" else None):
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        await panel.manage()
        # The snapshot deadline has yet to initiate an outbound read.
        if retired_by == "address":
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: "192.168.1.77"}
            )
        elif retired_by == "identity":
            hass.config_entries.async_update_entry(entry, unique_id="b" * 64)
        await refresh

    assert not coordinator.last_update_success
    if retired_by == "repair":
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
        assert await async_failure_events(hass, issue_id) == saved_events


@pytest.mark.parametrize(
    "retired_by", ["address", "identity", "session", pytest.param(None, id="current")]
)
async def test_a_timeout_probe_can_clear_a_repair_only_while_current_at_the_store(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    retired_by: str | None,
) -> None:
    """A probe waiting to save cannot resolve a Repair after losing its panel."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.01
    )
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "0.9.11-rc1 build 1200", RuntimeError()
    )
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    saved_events = await async_failure_events(hass, issue_id)
    assert saved_events
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    health_answered = asyncio.Event()

    async def read_health() -> Any:
        health_answered.set()
        return dataclasses.replace(HEALTH, version_code=1200)

    health_read = AsyncMock(side_effect=read_health)
    store = _failure_store(hass)
    await store.lock.acquire()
    try:
        with _http_answers(health_read):
            refresh = asyncio.ensure_future(coordinator.async_refresh())
            await panel.manage()
            # Let the real snapshot deadline pass and the healthy HTTP probe
            # reach its health read; its Repair clear then waits on this lock.
            await asyncio.wait_for(health_answered.wait(), timeout=1)
            assert not refresh.done()
            if retired_by == "address":
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_ADDRESS: "192.168.1.77"}
                )
            elif retired_by == "identity":
                hass.config_entries.async_update_entry(entry, unique_id="b" * 64)
            elif retired_by == "session":
                sessions = async_get_sessions(hass)
                live = sessions.get(entry.entry_id)
                assert live is not None
                sessions.open(dataclasses.replace(live, token="newer-session"))
            store.lock.release()
            await refresh
    finally:
        if store.lock.locked():
            store.lock.release()

    if retired_by is None:
        assert coordinator.last_update_success
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
        assert await async_failure_events(hass, issue_id) == []
    else:
        assert not coordinator.last_update_success
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
        assert await async_failure_events(hass, issue_id) == saved_events


@pytest.mark.parametrize("health_line", ["invalid", HEALTH_LINE.replace(DID, "b" * 64)])
async def test_a_rejected_snapshot_health_cannot_use_the_address_probe(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    health_line: str,
) -> None:
    """A deadline is recoverable; corrupt or different-panel health stays refused."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    original = entry.data[CONF_ADDRESS]
    with _http_answers():
        panel = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            MANAGED,
            addresses=["192.0.2.42"],
            http_port=8890,
        )
        request = await panel.manage()
        await panel.answer(
            request, "applied", result={"health": health_line, "status": STATUS_BODY}
        )
        await hass.async_block_till_done()

    assert not coordinator.last_update_success
    assert entry.data[CONF_ADDRESS] == original


async def _probe_answering_after(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    panel: Panel,
    change: Any,
) -> None:
    """Refresh once while the address probe's health read is still in flight
    when ``change`` happens; the stale health then answers as this panel."""

    async def health_after_change(_client: HaPaneldClient) -> Any:
        change()
        await asyncio.sleep(0)
        return HEALTH

    with patch.multiple(
        HaPaneldClient,
        async_get_health=health_after_change,
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(request, "failed", code="failed")
        await refresh
        await hass.async_block_till_done()


async def test_an_address_edited_during_the_probe_is_not_called_reachable(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)

    await _probe_answering_after(
        hass,
        entry,
        panel,
        lambda: hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: "192.168.1.77"}
        ),
    )

    coordinator = entry.runtime_data.coordinator
    # The failed session read triggers a probe; its old address proof is void.
    assert not coordinator.last_update_success
    assert not coordinator.reachable


async def test_a_status_body_over_the_http_bound_is_refused(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    oversized = STATUS_BODY.replace("{", '{"padding": "' + "x" * 70_000 + '",', 1)
    with _http_answers():
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": oversized}
        )
        await refresh

    assert not coordinator.last_update_success


async def test_a_panel_without_management_is_still_polled_over_http(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, HELLO["capabilities"]
    )
    assert "management" not in panel.result["capabilities"]
    with _http_blocked():
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert not coordinator.last_update_success
    assert not coordinator.reachable
    # Nothing was asked on the session: the next message answers a request.
    response = await _send(
        panel.client,
        {
            "type": "panel_assistant/report_state",
            "session": panel.token,
            "sync": "delta",
            "observations": [],
        },
    )
    assert response["type"] == "result", response
    assert response["success"], response


@pytest.mark.parametrize(
    ("webview", "reason", "settled"),
    [
        ("installed", "current", True),
        # The panel reports the candidate current, so the uncertain send landed.
        ("submitted_unknown", "current", True),
        ("submitted_unknown", None, False),
    ],
)
async def test_a_session_snapshot_ends_an_update_repair_once_its_webview_settles(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    webview: str,
    reason: str | None,
    settled: bool,
) -> None:
    """A managed panel never reaches the HTTP status read, so its snapshot clears."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    record = asyncio.ensure_future(
        async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            "0.9.11-rc1 build 1200",
            RuntimeError(),
            webview_pending=True,
        )
    )
    # The failure report first asks the managed panel why its WebView is unfinished.
    observe = await panel.manage()
    assert observe["op"] == "webview.observe"
    pending = {
        "schema": 1,
        "supported": True,
        "eligible": True,
        "reason": "eligible",
        "candidate": {"sha256": "c" * 64},
        "transaction": {
            "state": "submitted_unknown",
            "request_id": "r",
            "reason": None,
        },
    }
    answered = await panel.answer(observe, "applied", result=pending)
    assert answered["success"], answered
    await record
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    events = await async_failure_events(hass, issue_id)
    assert events[-1]["webview"]["transaction_state"] == "submitted_unknown"
    status_body = json.dumps(
        {
            **json.loads(STATUS_BODY),
            "webview": {
                "schema": 1,
                "supported": True,
                "eligible": False,
                "reason": reason,
                "candidate": {"sha256": "c" * 64},
                "transaction": {"state": webview, "request_id": "r", "reason": None},
            },
        }
    )
    with _http_answers():
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        assert request["op"] == "snapshot"
        answered = await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": status_body}
        )
        assert answered["success"], answered
        await refresh

    assert coordinator.last_update_success
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert (issue is None) is settled


async def _until_closed(hass: HomeAssistant, entry_id: str) -> None:
    closed = asyncio.Event()

    @callback  # asyncio.Event is not safe to set from a worker thread.
    def changed() -> None:
        if async_get_sessions(hass).get(entry_id) is None:
            closed.set()

    unsubscribe = async_dispatcher_connect(
        hass, signal_session_changed(entry_id), changed
    )
    try:
        changed()
        await closed.wait()
    finally:
        unsubscribe()


@pytest.mark.parametrize("address_answers", [True, False])
async def test_a_session_that_ends_mid_poll_finishes_the_poll_over_http(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    caplog: pytest.LogCaptureFixture,
    address_answers: bool,
) -> None:
    """A panel still answering health is no outage when its session ends."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    ended = asyncio.Event()

    async def health_after_the_session_ends(_client: HaPaneldClient) -> Any:
        await ended.wait()
        if not address_answers:
            raise CannotConnectError
        return HEALTH

    with (
        _http_answers() if address_answers else _http_blocked(),
        patch.object(HaPaneldClient, "async_get_health", health_after_the_session_ends),
    ):
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        await panel.manage()
        # The session ends while both reads are still out.
        await panel.client.close()
        await asyncio.wait_for(_until_closed(hass, entry.entry_id), timeout=1)
        ended.set()
        await refresh
        # Before anything else polls: this poll alone decides availability.
        polled_available = coordinator.available
        await hass.async_block_till_done()

    assert async_get_sessions(hass).get(entry.entry_id) is None
    errors = [
        r
        for r in caplog.records
        if r.levelname == "ERROR" and "panel_assistant" in r.getMessage()
    ]
    assert polled_available is address_answers
    if address_answers:
        assert _state(hass, STATUS_ENTITY) != "unavailable"
        assert not errors
        assert coordinator.last_update_success
        assert coordinator.data.health == HEALTH
        assert coordinator.data.status == STATUS
    else:
        assert _state(hass, STATUS_ENTITY) == "unavailable"
        assert not coordinator.last_update_success


@pytest.mark.parametrize("previously_reachable", [True, False])
async def test_a_day_of_connected_polls_never_requests_the_panel_port(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
    previously_reachable: bool,
) -> None:
    """All 2,880 half-minute polls use the session, even with a changed port."""
    from aiohttp import ClientSession

    from custom_components.panel_assistant import coordinator as module

    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    coordinator.reachable = previously_reachable
    now = [1000.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        MANAGED,
        http_port=9999,
        addresses=["192.168.1.40"],
    )
    snapshots = 0
    snapshot_fails = False

    async def serve() -> None:
        nonlocal snapshots
        while True:
            message = await _receive(panel.client, None)
            request = message.get("event") or {}
            if message.get("type") != "event" or request.get("kind") != "manage":
                continue
            if request["op"] == "snapshot":
                snapshots += 1
                if snapshot_fails:
                    await panel.reply(request, "failed", code="failed")
                else:
                    await panel.reply(
                        request,
                        "applied",
                        result={"health": HEALTH_LINE, "status": STATUS_BODY},
                    )
            elif request["op"] == "health":
                await panel.reply(request, "applied", result=HEALTH_LINE)
            else:
                await panel.reply(request, "refused", code="unknown_command")

    serving = asyncio.ensure_future(serve())
    try:
        # Observe the real HTTP boundary, including clients made for candidate
        # addresses, rather than replacing the coordinator's probe helper.
        with patch.object(
            ClientSession,
            "_request",
            AsyncMock(side_effect=AssertionError("unexpected outbound request")),
        ) as outbound:
            await hass.async_block_till_done()
            first = snapshots
            for _ in range(24 * 60 * 2):
                now[0] += 30
                await coordinator.async_refresh()
                outbound.assert_not_called()
                assert coordinator.last_update_success
            assert snapshots == first + 2880
            outbound.assert_not_called()
            assert coordinator.connected
            assert coordinator.available
            assert coordinator.data.health.version_code == 1200

        # A failed session read is the explicit exception: the fallback is
        # checked immediately, without waiting for a probe interval.
        health = AsyncMock(return_value=HEALTH)
        with patch.object(HaPaneldClient, "async_get_health", health):
            snapshot_fails = True
            await coordinator.async_refresh()
            health.assert_awaited_once()
            assert coordinator.reachable
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)


@pytest.mark.parametrize(
    ("offer", "granted"),
    [({"version": 1}, {"version": 1}), ({"version": 2}, None), (None, None)],
    ids=["offered", "unknown-version", "not-offered"],
)
async def test_hello_result_grants_only_the_offered_managed_profiles_version(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    offer: dict[str, int] | None,
    granted: dict[str, int] | None,
) -> None:
    await _load(hass, hass_read_only_user.id)
    fields = {} if offer is None else {"managed_profiles": offer}
    with _http_answers():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED, **fields
        )
    assert panel.result.get("managed_profiles") == granted
