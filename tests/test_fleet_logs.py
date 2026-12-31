"""The All panels Logs tab: a bounded in-memory ring fed by report_log.

Records reach the ring only through the panel's real WebSocket session and leave
it only through the administrator's sidebar subscription; nothing is stored.
"""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.test_shared_settings import seed_log_policy
from tests.test_transport import WsClientFactory, _hello, _receive, _send
from tests.test_transport import entry as entry

RECORD = {
    "timestamp": "2026-11-11T12:34:56.123Z",
    "source": "app",
    "priority": 5,
    "tag": "Transport",
    "pid": 1234,
    "message": "A redacted warning",
}


@pytest.fixture(autouse=True)
def log_policy(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """Forwarding to Home Assistant's log asks panels for app WARNING and above."""
    policy = {"destination": {"protocol": "home_assistant"}, "sources": {"app": 5}}
    seed_log_policy(hass_storage, policy)
    return policy


def _batch(token: str, *records: dict[str, Any], dropped: int = 0) -> dict[str, Any]:
    return {
        "type": "panel_assistant/report_log",
        "session": token,
        "records": list(records),
        "dropped": dropped,
    }


async def _panel(hass: HomeAssistant, factory: WsClientFactory, token: str) -> Any:
    client = await factory(hass, token)
    granted = await _send(client, _hello(capabilities=["logs"]))
    assert granted["success"], granted
    return client, granted["result"]["session"]


async def _subscribe(admin: Any) -> tuple[int, dict[str, Any]]:
    await admin.send_json_auto_id({"type": "panel_assistant/fleet_logs"})
    result = await _receive(admin)
    assert result["success"], result
    backlog = await _receive(admin)
    assert backlog["id"] == result["id"]
    return result["id"], backlog["event"]


async def test_open_tab_receives_backlog_then_live_records(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_storage: dict[str, Any],
) -> None:
    stored = set(hass_storage)
    panel, session = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    first = await _send(
        panel,
        _batch(
            session,
            {**RECORD, "priority": 4, "message": "below the grant"},
            {**RECORD, "message": "first"},
        ),
    )
    assert first["success"], first

    admin = await hass_ws_client(hass)
    sub_id, backlog = await _subscribe(admin)
    assert backlog["kind"] == "backlog"
    assert backlog["records"] == [
        {
            "entry_id": entry.entry_id,
            "panel": "alpha",
            "sequence": 1,
            **{**RECORD, "message": "first"},
        }
    ]

    second = await _send(
        panel, _batch(session, {**RECORD, "priority": 6, "message": "second"})
    )
    assert second["success"], second
    live = await _receive(admin)
    assert live["id"] == sub_id
    assert live["event"]["kind"] == "records"
    assert [r["message"] for r in live["event"]["records"]] == ["second"]
    assert live["event"]["records"][0]["panel"] == "alpha"

    # A tab opened later sees both, from memory only.
    later = await hass_ws_client(hass)
    _, again = await _subscribe(later)
    assert [r["message"] for r in again["records"]] == ["first", "second"]
    assert set(hass_storage) == stored


async def test_ring_keeps_the_newest_records_within_count_and_bytes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    from custom_components.panel_assistant.panel_logs import (
        RING_BYTES,
        RING_RECORDS,
    )

    panel, session = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    total = RING_RECORDS + 150
    for start in range(0, total, 200):
        answer = await _send(
            panel,
            _batch(
                session,
                *(
                    {**RECORD, "message": f"line {n}"}
                    for n in range(start, min(start + 200, total))
                ),
            ),
        )
        assert answer["success"], answer
    admin = await hass_ws_client(hass)
    _, backlog = await _subscribe(admin)
    messages = [r["message"] for r in backlog["records"]]
    assert len(messages) == RING_RECORDS
    assert messages[-1] == f"line {total - 1}"
    assert messages[0] == f"line {total - RING_RECORDS}"
    assert [r["sequence"] for r in backlog["records"]] == list(
        range(total - RING_RECORDS + 1, total + 1)
    )

    big = "x" * 8000
    for _ in range(3):
        answer = await _send(
            panel, _batch(session, *({**RECORD, "message": big} for _ in range(20)))
        )
        assert answer["success"], answer
    _, backlog = await _subscribe(await hass_ws_client(hass))
    held = sum(len(r["message"].encode()) for r in backlog["records"])
    assert held <= RING_BYTES
    assert held > RING_BYTES - 8000
    assert all(r["message"] == big for r in backlog["records"])


async def test_fleet_logs_need_an_administrator(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    user = await hass_ws_client(hass, hass_read_only_access_token)
    refused = await _send(user, {"type": "panel_assistant/fleet_logs"})
    assert refused["error"]["code"] == "unauthorized"
    refused = await _send(user, {"type": "panel_assistant/fleet_log_policy"})
    assert refused["error"]["code"] == "unauthorized"


async def test_a_failing_viewer_never_blocks_the_panels_next_batch(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    from custom_components.panel_assistant.runtime import async_get_log_router

    def broken(records: list[dict[str, Any]]) -> None:
        raise RuntimeError("viewer gone wrong")

    remove = async_get_log_router(hass).listen(broken)
    panel, session = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    first = await _send(panel, _batch(session, RECORD))
    assert first["error"]["code"] == "log_delivery_failed"
    remove()
    second = await _send(panel, _batch(session, RECORD))
    assert second["success"], second


async def test_receipt_cursor_distinguishes_replay_duplicates_and_older_panel_clocks(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Clear can compare reception order even after leaving the Logs tab."""
    panel, session = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    assert (await _send(panel, _batch(session, RECORD)))["success"]
    admin = await hass_ws_client(hass)
    sub_id, before = await _subscribe(admin)
    assert isinstance(before["epoch"], str) and before["epoch"]
    cutoff = before["records"][-1]["sequence"]
    last = await _send(admin, {"type": "unsubscribe_events", "subscription": sub_id})
    assert (last["id"], last["event"]) == (sub_id, {"kind": "ended"})
    assert (await admin.receive_json())["success"]

    # Identical payloads and a slower panel clock are new receipts, not replays.
    slow = {**RECORD, "timestamp": "2026-11-10T00:00:00.000Z", "message": "slow clock"}
    assert (await _send(panel, _batch(session, RECORD, slow)))["success"]
    _, reopened = await _subscribe(admin)
    assert reopened["epoch"] == before["epoch"]
    received = reopened["records"]
    assert received[0] == before["records"][0]
    assert [record["sequence"] for record in received] == list(
        range(cutoff, cutoff + 3)
    )
    assert [
        record["message"] for record in received if record["sequence"] > cutoff
    ] == [
        RECORD["message"],
        "slow clock",
    ]

    # A live receipt retains its identity in the next subscriber's backlog.
    assert (await _send(panel, _batch(session, RECORD)))["success"]
    live = (await _receive(admin))["event"]
    assert live["epoch"] == before["epoch"]
    assert live["records"][0]["sequence"] == cutoff + 3
    _, later = await _subscribe(await hass_ws_client(hass))
    assert later["records"][-1] == live["records"][0]


async def test_new_router_epoch_does_not_reuse_the_previous_clear_boundary(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """A rebuilt in-memory router may restart receipt order without ambiguity."""
    from custom_components.panel_assistant.const import DOMAIN
    from custom_components.panel_assistant.panel_logs import PanelLogRouter
    from custom_components.panel_assistant.runtime import DATA_PANEL_LOGS

    panel, session = await _panel(hass, hass_ws_client, hass_read_only_access_token)
    assert (await _send(panel, _batch(session, RECORD, RECORD)))["success"]
    _, old = await _subscribe(await hass_ws_client(hass))

    router = PanelLogRouter(hass)
    await router.async_load()
    hass.data[DOMAIN][DATA_PANEL_LOGS] = router
    assert (await _send(panel, _batch(session, RECORD)))["success"]
    _, fresh = await _subscribe(await hass_ws_client(hass))
    assert fresh["epoch"] != old["epoch"]
    assert fresh["records"][0]["sequence"] == old["records"][0]["sequence"] == 1
    assert len(fresh["records"]) == 1
