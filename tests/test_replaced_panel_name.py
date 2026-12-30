"""A panel that replaced another one can still be renamed on its own page.

The add window, the panel's own connection and Core's registries are the real
ones. Only the panel is played: it answers what it is asked, and keeps a
Friendly name it is sent, as the app does.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Any

import pytest
from homeassistant.helpers import device_registry as dr

from custom_components.panel_assistant import transport_sessions
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.panel_names import panel_display_name
from custom_components.panel_assistant.status import PanelDevice, PanelStatus

from .config_flow_helpers import install_network_pin as install_network_pin
from .config_flow_helpers import install_release_catalog as install_release_catalog
from .replaced_panel_helpers import BROKEN, DEVICES, CoreFile, Home, Panel, until
from .test_local_account_transport import hass_storage as hass_storage
from .test_management import HEALTH_LINE, STATUS_BODY
from .test_reinstalled_panel import network as network
from .test_replace_question import NEXT, _add_by_address, _send, _silent
from .test_replace_question import add_window as add_window
from .test_replaced_panel import _loaded
from .test_replaced_panel import expected_lingering_timers as expected_lingering_timers
from .test_replaced_panel import home as home
from .test_transport import DID
from .test_transport import forced_socket_cleanup as forced_socket_cleanup

pytestmark = pytest.mark.usefixtures("hass_storage", "forced_socket_cleanup")

type Names = dict[str, str]


@asynccontextmanager
async def _connected(
    home: Home, panel: Panel, names: Names, *, refuse_name: bool = False
) -> AsyncGenerator[asyncio.Event]:
    """The panel's connection, open and answering for as long as this lasts."""
    client, answer = await home.connect(panel, states=False)
    assert answer == "accepted"
    name_answered = asyncio.Event()

    def reply(asked: dict[str, Any]) -> dict[str, Any]:
        if asked["op"] == "snapshot":
            status = json.loads(STATUS_BODY)
            status["panel_assistant_device"] = {"name": names[panel.address]}
            health = HEALTH_LINE.replace(DID, panel.did)
            result = {"health": health, "status": json.dumps(status)}
            return {"outcome": "applied", "result": result}
        if asked["op"] == "settings" and not refuse_name:
            names[panel.address] = asked["settings"]["friendly_name"]
            return {"outcome": "applied"}
        return {"outcome": "failed", "code": "failed"}

    async def serve() -> None:
        name_id = None
        while True:
            message = await client.receive_json()
            if message["type"] == "result" and message["id"] == name_id:
                assert message["success"]
                name_answered.set()
            asked = message.get("event", {})
            if asked.get("kind") == "manage":
                response = {
                    "type": "panel_assistant/command_result",
                    "session": asked["session"],
                    "command_id": asked["command_id"],
                    **reply(asked),
                }
                await client.send_json_auto_id(response)
                if asked["op"] == "settings":
                    name_id = response["id"]

    serving = asyncio.create_task(serve())
    try:
        await home.hass.async_block_till_done()
        yield name_answered
        assert not serving.done(), "the panel lost its connection"
    finally:
        serving.cancel()
        with suppress(asyncio.CancelledError):
            await serving
        await client.close()
        await home.hass.async_block_till_done()


async def _replace(home: Home, entry_id: str, panel: Panel) -> None:
    """The owner adds the new panel and answers that it replaces the old one."""
    home.switch_off(BROKEN)
    await home.poll(entry_id)
    await _silent(home, entry_id)
    question = await _add_by_address(home, panel)
    consent = await _send(home, question, replaces=entry_id)
    end = await _send(home, consent)
    assert end["reason"] == "replacement_successful"
    assert await home.call(panel) == "accepted"


@pytest.mark.parametrize(
    "scenario",
    [
        "never replaced",
        "replaced",
        "renamed before next poll",
        "late reply",
        "retry after refusal",
        "named in Home Assistant",
        "renamed back in Home Assistant",
        "delayed-device-save",
        "move-in-progress",
    ],
)
async def test_a_new_name_from_the_panels_own_page_reaches_home_assistant(
    home: Home,
    scenario: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only an explicit rename in Home Assistant overrides the panel's own name."""
    names = {BROKEN.address: "Kitchen wall", NEXT.address: "Factory name"}

    async def status(client: HaPaneldClient, **_: Any) -> PanelStatus:
        name = names.get(client.address.host)
        return PanelStatus(0, 0, panel_assistant_device=PanelDevice(name=name))

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    entry_id, _ = await home.add(BROKEN)
    owner_named = scenario == "named in Home Assistant"
    if owner_named:
        home.customise(entry_id)
    inherited = "Study wall" if owner_named else "Kitchen wall"
    panel = BROKEN
    slow = None
    if scenario == "move-in-progress":
        slow = CoreFile(monkeypatch, DEVICES)
        slow.full = True
    if scenario != "never replaced":
        await _replace(home, entry_id, NEXT)
        if slow is None:
            await home.saved(entry_id)
        panel = NEXT
    if scenario == "renamed back in Home Assistant":
        devices = dr.async_get(home.hass)
        device = devices.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
        assert device is not None
        devices.async_update_device(device.id, name_by_user="Study wall")
        devices.async_update_device(device.id, name_by_user=inherited)
        owner_named = True

    def shown() -> str:
        return panel_display_name(home.hass, home.entry(entry_id))

    before = home.files() if scenario == "delayed-device-save" else {}
    if scenario == "retry after refusal":
        async with _connected(home, panel, names, refuse_name=True) as answered:
            await until(answered.is_set, "the panel refused the inherited name")
            await home.poll(entry_id)
            assert names[panel.address] == "Factory name"
            assert shown() == inherited

    if scenario == "late reply":
        # Expire the wait before the next socket turn. The same session can
        # still acknowledge the settings command after that deadline.
        monkeypatch.setattr(transport_sessions, "COMMAND_TIMEOUT", 0)
    async with _connected(home, panel, names) as answered:
        if scenario in {
            "renamed before next poll",
            "retry after refusal",
            "late reply",
        }:
            # Core has accepted the settings reply. No status read has to follow
            # before the owner saves a new name on the panel.
            await until(answered.is_set, "Core accepted the settings reply")
            assert names[panel.address] == inherited
        else:
            await until(lambda: names[panel.address] == inherited, "the name moved")
            await home.poll(entry_id)
            assert shown() == inherited

        names[panel.address] = "Hall"  # saved on the panel's Configure page
        await home.poll(entry_id)
        after_saving = shown()

    if slow is not None:
        slow.full = False
        await home.saved(entry_id)
    if before:
        # Core saved the entry after the panel took its name, but the device
        # registry on disk is still the one from before that connection.
        await home.flush()
        await home.start(home.files() | {DEVICES: before[DEVICES]})
        await _loaded(home, entry_id)

    # The panel's Wi-Fi drops, and it connects again.
    async with _connected(home, panel, names):
        if owner_named:
            await until(lambda: names[panel.address] == inherited, "the owner rename")
        await home.poll(entry_id)
        await home.poll(entry_id)
        after_reconnecting = shown()

    expected = inherited if owner_named else "Hall"
    assert {
        "Home Assistant, once saved": after_saving,
        "Home Assistant, once reconnected": after_reconnecting,
        "the panel's own Friendly name": names[panel.address],
    } == {
        "Home Assistant, once saved": expected,
        "Home Assistant, once reconnected": expected,
        "the panel's own Friendly name": expected,
    }
