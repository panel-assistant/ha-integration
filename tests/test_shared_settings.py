"""Shared settings reach each panel in its session (protocol section 25).

Driven through the real callers: the administrator's All panels Settings
command and panel hellos on the Home Assistant WebSocket.
"""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.gestures import DEFAULTS
from custom_components.panel_assistant.runtime import (
    async_get_log_router,
    async_get_shared_settings,
)
from custom_components.panel_assistant.shared_settings import (
    STORAGE_KEY,
    SharedSettings,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    session_diagnostics,
)
from tests.test_transport import DID, OTHER_DID, WsClientFactory, _hello, _send
from tests.test_transport import entry as entry
from tests.test_voice_stream import _second_entry

SET = "panel_assistant/fleet_log_policy/set"
APPLY = "shared_settings.apply"
LEGACY = "panel_assistant.panel_logs"
GESTURES = {"bindings": dict(DEFAULTS)}
POLICY = {
    "destination": {"protocol": "home_assistant"},
    "sources": {"app": 5},
}


def seed_log_policy(hass_storage: dict[str, Any], policy: dict[str, Any]) -> None:
    """Save a fleet log policy as Panel Assistant keeps it, before setup."""
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "installation": "f" * 32,
            "revision": 1,
            "settings": {"logs": policy},
        },
    }


class StandIn:
    """A panel holding its session: it records every event and answers applies."""

    def __init__(self, ws: Any, token: str) -> None:
        self.ws = ws
        self.token = token
        self.events: list[dict[str, Any]] = []
        self.answer: str = "applied"
        self.task = asyncio.get_running_loop().create_task(self._run())

    @property
    def applies(self) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("op") == APPLY]

    @property
    def closed(self) -> list[str]:
        return [e["reason"] for e in self.events if e.get("kind") == "session_closed"]

    async def _run(self) -> None:
        while True:
            message = await self.ws.receive_json()
            if message.get("type") != "event":
                continue
            event = message["event"]
            self.events.append(event)
            if event.get("op") != APPLY or self.answer == "silent":
                continue
            fields: dict[str, Any] = {"outcome": self.answer}
            if self.answer == "applied":
                fields["result"] = {
                    "id": event["args"]["id"],
                    "revision": event["args"]["revision"],
                }
            else:
                fields["code"] = "invalid_value"
            await self.ws.send_json_auto_id(
                {
                    "type": "panel_assistant/command_result",
                    "session": self.token,
                    "command_id": event["command_id"],
                    **fields,
                }
            )

    def stop(self) -> None:
        self.task.cancel()


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    *,
    did: str = DID,
    offer: dict[str, Any] | None = None,
    capabilities: tuple[str, ...] = ("state", "management", "logs"),
) -> StandIn:
    client = await hass_ws_client(hass, token)
    changes: dict[str, Any] = {"did": did, "capabilities": list(capabilities)}
    if offer is not None:
        changes["shared_settings"] = offer
    reply = await _send(client, _hello(**changes))
    assert reply["success"], reply
    panel = StandIn(client, reply["result"]["session"])
    await _settle(hass)
    return panel


async def _settle(hass: HomeAssistant) -> None:
    # Let the stand-ins read and answer, and Home Assistant take the answers.
    for _ in range(5):
        await hass.async_block_till_done(wait_background_tasks=True)
        await asyncio.sleep(0.05)


async def _set_policy(
    hass: HomeAssistant, hass_ws_client: WsClientFactory, **fields: Any
) -> None:
    admin = await hass_ws_client(hass)
    message = {
        "type": SET,
        "destination": "home_assistant",
        "app_level": 4,
        "system_level": 0,
    } | fields
    saved = await _send(admin, message)
    assert saved["success"], saved
    await _settle(hass)


@pytest.mark.parametrize("full_disk", [False, True])
async def test_one_change_reaches_two_panels_with_one_revision_each(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    fill_disk: Callable[[str], None],
    full_disk: bool,
) -> None:
    other = await _second_entry(hass, hass_read_only_user.id)
    alpha = await _connect(hass, hass_ws_client, hass_read_only_access_token, offer={})
    beta = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, did=OTHER_DID, offer={}
    )
    shared = async_get_shared_settings(hass)
    # A panel that has applied nothing receives the current revision at hello.
    assert [e["args"]["revision"] for e in alpha.applies] == [1]
    assert [e["args"]["revision"] for e in beta.applies] == [1]

    if full_disk:
        fill_disk(STORAGE_KEY)
    await _set_policy(hass, hass_ws_client, app_level=4, system_level=3)

    assert shared.revision == 2
    for panel in (alpha, beta):
        assert len(panel.applies) == 2, panel.events
        sent = panel.applies[-1]["args"]
        assert sent == {
            "id": shared.token,
            "revision": 2,
            "settings": {
                "gestures": GESTURES,
                "logs": {"sources": {"app": 4, "system": 3}},
            },
        }
        assert panel.closed == []
    sessions = async_get_sessions(hass)
    for entry_id in (entry.entry_id, other.entry_id):
        session = sessions.get(entry_id)
        assert session is not None
        assert session.shared_settings_applied == 2
        assert session.log_sources == {"app": 4, "system": 3}
        assert session_diagnostics(hass, entry_id)["shared_settings"] == {
            "offered": True,
            "applied_revision": 2,
        }

    # Saving the same values again is no change: no revision, nothing sent.
    await _set_policy(hass, hass_ws_client, app_level=4, system_level=3)
    assert shared.revision == 2
    assert (len(alpha.applies), len(beta.applies)) == (2, 2)
    alpha.stop()
    beta.stop()


async def test_a_reconnecting_panel_converges_on_the_current_revision(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    first = await _connect(hass, hass_ws_client, hass_read_only_access_token, offer={})
    held = {k: first.applies[-1]["args"][k] for k in ("id", "revision")}
    first.stop()
    # Offline while the policy changes: nothing is queued for it.
    await first.ws.close()
    await _settle(hass)
    await _set_policy(hass, hass_ws_client, app_level=6)
    shared = async_get_shared_settings(hass)
    assert shared.revision == 2

    behind = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, offer=held
    )
    assert [e["args"]["revision"] for e in behind.applies] == [2]
    assert behind.applies[0]["args"]["settings"] == {
        "gestures": GESTURES,
        "logs": {"sources": {"app": 6}},
    }
    current = {"id": shared.token, "revision": 2}
    behind.stop()

    converged = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, offer=current
    )
    assert converged.applies == []
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None and session.shared_settings_applied == 2

    # An id from another installation, at the same revision number, is not current.
    converged.stop()
    foreign = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        offer={"id": "elsewhere", "revision": 2},
    )
    assert [e["args"]["id"] for e in foreign.applies] == [shared.token]
    foreign.stop()


@pytest.mark.parametrize(
    ("capabilities", "closed"),
    [(("state", "management", "logs"), ["log_policy_changed"]), (("state",), [])],
)
async def test_a_panel_without_the_offer_keeps_the_reconnect_path(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    capabilities: tuple[str, ...],
    closed: list[str],
) -> None:
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, capabilities=capabilities
    )
    await _set_policy(hass, hass_ws_client)
    assert panel.applies == []
    assert panel.closed == closed
    panel.stop()


@pytest.mark.parametrize("answer", ["refused", "silent"])
async def test_a_panel_that_does_not_apply_reconnects_for_its_log_grant(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    answer: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.panel_assistant.shared_settings.COMMAND_TIMEOUT", 0.2
    )
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, offer={})
    panel.answer = answer
    await _set_policy(hass, hass_ws_client)
    await asyncio.sleep(0.3)
    await _settle(hass)
    assert len(panel.applies) == 2
    assert panel.closed == ["log_policy_changed"]
    panel.stop()


async def test_a_failed_apply_at_hello_keeps_the_session(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    reply = await _send(
        client,
        _hello(capabilities=["state", "management", "logs"], shared_settings={}),
    )
    panel = StandIn(client, reply["result"]["session"])
    panel.answer = "refused"
    await _settle(hass)
    assert len(panel.applies) == 1
    assert panel.closed == []
    # The hello's own grant is current, so nothing needed a reconnect.
    assert reply["result"]["logs"] == {"sources": {}}
    panel.stop()


async def test_a_malformed_offer_is_an_offer_of_nothing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        offer={"id": "", "revision": True},
    )
    assert [e["args"]["revision"] for e in panel.applies] == [1]
    panel.stop()


@pytest.fixture
def legacy_policy(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """The fleet log policy as Panel Assistant saved it before shared settings."""
    policy = {
        "destination": {"protocol": "udp", "host": "logs.local", "port": 5514},
        "sources": {"app": 4, "system": 3},
        "also_home_assistant": True,
    }
    hass_storage[LEGACY] = {
        "version": 1,
        "minor_version": 1,
        "key": LEGACY,
        "data": policy,
    }
    return policy


async def test_migration_keeps_the_saved_log_policy(
    hass: HomeAssistant,
    legacy_policy: dict[str, Any],
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    hass_ws_client: WsClientFactory,
) -> None:
    assert async_get_log_router(hass).policy == legacy_policy
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["revision"] == 1
    assert saved["settings"] == {"logs": legacy_policy, "gestures": GESTURES}
    # Kept until a later start reads the new Store back.
    assert hass_storage[LEGACY]["data"] == legacy_policy
    admin = await hass_ws_client(hass)
    shown = await _send(admin, {"type": "panel_assistant/fleet_log_policy"})
    assert shown["result"]["policy"] == {
        "destination": "udp",
        "host": "logs.local",
        "port": 5514,
        "app_level": 4,
        "system_level": 3,
        "also_home_assistant": True,
    }


@pytest.fixture
def interrupted_migration(
    hass_storage: dict[str, Any], legacy_policy: dict[str, Any]
) -> dict[str, Any]:
    """A restart between the migration's save and its removal of the old Store."""
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "installation": "a" * 32,
            "revision": 3,
            "settings": {"logs": POLICY},
        },
    }
    return legacy_policy


async def test_a_restart_mid_migration_keeps_the_new_store(
    hass: HomeAssistant,
    interrupted_migration: dict[str, Any],
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    shared = async_get_shared_settings(hass)
    assert (shared.revision, shared.logs) == (3, POLICY)
    assert LEGACY not in hass_storage


async def test_a_failed_migration_write_keeps_the_old_policy(
    hass: HomeAssistant,
    legacy_policy: dict[str, Any],
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup carries on with the owner's policy, and a later start migrates it."""
    write = Store._async_write_data

    async def refuse_new_store(self: Store, data: dict[str, Any]) -> None:
        if self.key == STORAGE_KEY:
            raise WriteError("injected write failure")
        await write(self, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_new_store)
        first = SharedSettings(hass)
        await first.async_load()
        await hass.async_block_till_done()
    assert first.logs == legacy_policy
    assert STORAGE_KEY not in hass_storage
    assert hass_storage[LEGACY]["data"] == legacy_policy

    # The next start migrates again from the old Store, and the start after
    # that, having read the new Store back, removes the old one.
    second = SharedSettings(hass)
    await second.async_load()
    assert second.logs == legacy_policy
    assert hass_storage[STORAGE_KEY]["data"]["settings"] == {
        "logs": legacy_policy,
        "gestures": GESTURES,
    }
    third = SharedSettings(hass)
    await third.async_load()
    assert third.logs == legacy_policy
    assert LEGACY not in hass_storage
