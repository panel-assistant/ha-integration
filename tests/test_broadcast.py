"""A held-button broadcast from a dashboard connection to panels."""

import asyncio
import math
from array import array
from typing import Any

import pytest
from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import broadcast, voice_stream
from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import DOMAIN

from .test_transport import OTHER_DID, WsClientFactory
from .test_transport_commands import Panel as NativePanel
from .test_transport_commands import native  # noqa: F401  # the fixture
from .test_voice_stream import (
    LINGERING,
    Speaker,
    Wire,
    _native_voice_panel,
    _second_entry,
    _stream_command,
    wires,  # noqa: F401  # the fixture
)

FRAME_MS = 20
CHIME_SECONDS = len(broadcast.CHIME) / 2 / broadcast.RATE


def _speech(ms: int) -> bytes:
    count = broadcast.RATE * ms // 1000
    return array(
        "h",
        (
            int(8000 * math.sin(2 * math.pi * 440 * i / broadcast.RATE))
            for i in range(count)
        ),
    ).tobytes()


class Sender:
    """The Broadcast card's side of one dashboard connection."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.handler = b""

    async def rooms(self) -> list[dict[str, Any]]:
        await self.client.send_json_auto_id({"type": f"{DOMAIN}/broadcast/rooms"})
        rooms: list[dict[str, Any]] = (await self.client.receive_json())["result"]
        return rooms

    async def press(self, rooms: list[str]) -> None:
        await self.client.send_json_auto_id(
            {"type": f"{DOMAIN}/broadcast/start", "rooms": rooms}
        )
        reply = await self.client.receive_json()
        assert reply["success"], reply
        ready = (await self.client.receive_json())["event"]
        assert ready == {
            "kind": "ready",
            "handler": ready["handler"],
            "rate": 16_000,
            "max_seconds": 60,
        }
        self.handler = bytes([ready["handler"]])

    async def speak(self, ms: int) -> None:
        """Send speech as it is spoken, a frame every 20 ms."""
        frame = _speech(FRAME_MS)
        loop = asyncio.get_running_loop()
        start = loop.time()
        for index in range(ms // FRAME_MS):
            await asyncio.sleep(max(0, start + index * FRAME_MS / 1000 - loop.time()))
            await self.client.send_bytes(self.handler + frame)

    async def let_go(self) -> None:
        await self.client.send_bytes(self.handler)

    async def results(self) -> dict[str, str]:
        async with asyncio.timeout(15):
            end = (await self.client.receive_json())["event"]
        assert end["kind"] == "end", end
        rooms: dict[str, str] = end["rooms"]
        return rooms


async def _room(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    panel_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    **which: str,
) -> tuple[NativePanel, Speaker]:
    panel, _wire, speaker = await _native_voice_panel(
        hass, hass_ws_client, panel_token, wires, **which
    )
    return panel, speaker


def _absent_panel(hass: HomeAssistant, title: str) -> str:
    """A panel Home Assistant knows that is not connected."""
    absent = MockConfigEntry(domain=DOMAIN, title=title, unique_id=title)
    absent.add_to_hass(hass)
    return absent.entry_id


@LINGERING
async def test_a_held_button_plays_in_the_room_and_every_room_asked_for_gets_a_result(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    study = _absent_panel(hass, "Study")
    loft = MockConfigEntry(
        domain=DOMAIN,
        title="Loft",
        unique_id="Loft",
        disabled_by=ConfigEntryDisabler.USER,
    )
    loft.add_to_hass(hass)
    # Any signed-in user may broadcast, not only an administrator.
    sender = Sender(await hass_ws_client(hass, hass_read_only_access_token))

    rooms = {room["id"]: room for room in await sender.rooms()}
    assert rooms[native.entry_id]["available"] is True
    assert rooms[study] == {"id": study, "name": "Study", "available": False}
    # A panel the owner has disabled is not offered as a room.
    assert loft.entry_id not in rooms

    await sender.press([native.entry_id, study, "no such panel"])
    await sender.speak(1000)
    await sender.let_go()

    command = await _stream_command(panel)
    assert command["action"] == "play" and command["announce"] is True
    # Never the timer clip: a panel treats that address as a timer.
    assert command["url"] == "/panel_assistant/broadcast"
    assert await sender.results() == {
        native.entry_id: "played",
        study: "offline",
        "no such panel": "offline",
    }
    await speaker.ended(1)
    # The room heard the chime, then everything that was said.
    assert abs(speaker.seconds(0) - (CHIME_SECONDS + 1.0)) < 0.05


@LINGERING
async def test_a_broadcast_with_no_room_to_play_in_ends_at_once(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
) -> None:
    study = _absent_panel(hass, "Study")
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([study, native.entry_id])
    # While the button is still held: nothing was let go.
    assert await sender.results() == {study: "offline", native.entry_id: "offline"}


@LINGERING
async def test_a_sender_that_leaves_ends_the_broadcast_in_the_room(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only the connection going can end this one, not the sender's silence.
    monkeypatch.setattr(voice_stream, "LIVE_IDLE_TIMEOUT", 60)
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(400)
    await _stream_command(panel)
    await sender.client.close()

    async with asyncio.timeout(5):
        await speaker.ended(1)
    # Only what was said before the connection went: nothing replayed or added.
    assert abs(speaker.seconds(0) - (CHIME_SECONDS + 0.4)) < 0.05


@LINGERING
async def test_a_sender_that_goes_quiet_has_let_go(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(voice_stream, "LIVE_IDLE_TIMEOUT", 0.5)
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(400)
    await _stream_command(panel)

    assert await sender.results() == {native.entry_id: "played"}
    await speaker.ended(1)


@LINGERING
@pytest.mark.parametrize(
    "frame",
    [b"\x01\x02\x03", bytes(broadcast.RATE * 2 + 2)],
    ids=["half a sample", "more than a second"],
)
async def test_a_frame_the_card_never_sends_ends_the_broadcast(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    frame: bytes,
) -> None:
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.client.send_bytes(sender.handler + frame)
    await sender.speak(200)  # ignored: the broadcast is over
    await _stream_command(panel)

    assert await sender.results() == {native.entry_id: "played"}
    await speaker.ended(1)
    assert abs(speaker.seconds(0) - (CHIME_SECONDS + 0.2)) < 0.05


@LINGERING
async def test_a_panel_that_will_not_take_the_broadcast_did_not_play(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    command = await panel.command()
    assert (
        await panel.answer(command["command_id"], "failed", code="hardware_unavailable")
    )["success"]
    await sender.speak(200)
    await sender.let_go()

    assert await sender.results() == {native.entry_id: "failed"}


@LINGERING
async def test_a_second_broadcast_to_the_room_interrupts_the_first(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    first = Sender(await hass_ws_client(hass, hass_access_token))
    second = Sender(await hass_ws_client(hass, hass_access_token))
    await first.press([native.entry_id])
    await first.speak(200)
    await _stream_command(panel)
    await second.press([native.entry_id])
    await second.speak(200)
    await _stream_command(panel)
    await second.let_go()

    assert await first.results() == {native.entry_id: "interrupted"}
    assert await second.results() == {native.entry_id: "played"}


@LINGERING
async def test_two_rooms_hear_one_broadcast_and_a_room_taken_away_does_not_end_it(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    token = hass_read_only_access_token
    kitchen_panel, kitchen = await _room(hass, hass_ws_client, token, wires)
    study_entry = await _second_entry(hass, hass_read_only_user.id)
    study_panel, study = await _room(hass, hass_ws_client, token, wires, did=OTHER_DID)
    both = Sender(await hass_ws_client(hass, hass_access_token))
    other = Sender(await hass_ws_client(hass, hass_access_token))

    await both.press([native.entry_id, study_entry.entry_id])
    await both.speak(300)
    first = await _stream_command(kitchen_panel)
    assert (await _stream_command(study_panel))["stream_id"] == first["stream_id"]
    # Someone else takes the study while the first speaker is still talking.
    await other.press([study_entry.entry_id])
    await other.speak(200)
    await _stream_command(study_panel)
    await other.let_go()
    await both.speak(300)
    await both.let_go()

    # One end for the whole broadcast, once the kitchen has heard all of it.
    assert await both.results() == {
        native.entry_id: "played",
        study_entry.entry_id: "interrupted",
    }
    assert await other.results() == {study_entry.entry_id: "played"}
    await kitchen.ended(1)
    assert abs(kitchen.seconds(0) - (CHIME_SECONDS + 0.6)) < 0.05
    # The study heard the start of it before it was taken away.
    assert 0 < study.seconds(0) < kitchen.seconds(0)


async def test_the_broadcast_card_is_loaded_on_every_dashboard(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_client: Any,
) -> None:
    address = f"/panel_assistant/usb/broadcast-card.js?v={INTEGRATION_BUILD}"
    assert address in hass.data[frontend.DATA_EXTRA_MODULE_URL].urls
    client = await hass_client()
    response = await client.get(address)
    assert response.status == 200
    assert "panel-assistant-broadcast" in await response.text()
