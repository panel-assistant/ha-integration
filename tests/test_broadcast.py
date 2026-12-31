"""A held-button broadcast from a dashboard connection to panels."""

import asyncio
import math
from array import array
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import DATA_DISPATCHER
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import broadcast, voice_stream
from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import DOMAIN

from .test_native import DESCRIPTORS
from .test_transport import OTHER_DID, WsClientFactory, _receive, _send
from .test_transport_commands import Panel as NativePanel
from .test_transport_commands import (
    _connect,
    native,  # noqa: F401  # the fixture
)
from .test_voice_stream import (
    CAPABILITY,
    LINGERING,
    Speaker,
    Wire,
    _native_voice_panel,
    _ready,
    _second_entry,
    _speaker_ready,
    _stream_command,
    _until,
    wires,  # noqa: F401  # the fixture
)

FRAME_MS = 20
RECEIPT = {"playback_receipt": True}
CHIME_SECONDS = len(broadcast.CHIME) / 2 / broadcast.RATE


def _played(spoken: float) -> float:
    """Seconds a room plays of ``spoken`` seconds: the chime, and no click."""
    return CHIME_SECONDS + spoken - broadcast.TRIM_START - broadcast.TRIM_END


def _speech(ms: int) -> bytes:
    count = broadcast.RATE * ms // 1000
    return array(
        "h",
        (
            # The offset keeps its ends off zero, which would be silence.
            int(8000 * math.sin(2 * math.pi * 440 * i / broadcast.RATE + 1))
            for i in range(count)
        ),
    ).tobytes()


def _silence(ms: int) -> bytes:
    """What a microphone gives that has not started yet, or never does."""
    return bytes(broadcast.RATE * ms // 1000 * 2)


def _listen_to(speaker: Speaker) -> list[tuple[int, array[int]]]:
    """What a room is given to play from now on: when, and which samples."""
    played: list[tuple[int, array[int]]] = []
    assert speaker.client is not None
    speaker.client.add_audio_chunk_listener(
        lambda ts, data, _fmt, _ahead: played.append((ts, array("h", bytes(data))))
    )
    return played


def _without_silence(samples: array[int]) -> array[int]:
    """``samples`` up to the last that can be heard."""
    last = max(index for index, sample in enumerate(samples) if abs(sample) > 50)
    return samples[: last + 1]


def _until_silent(played: list[tuple[int, array[int]]]) -> array[int]:
    """What plays before the first break or 60 ms of silence after the speech."""
    samples = array("h")
    quiet = 0
    due = played[0][0]
    for ts, pcm in played:
        rate = len(pcm) * 40  # 25 ms to a chunk
        if abs(ts - due) > 2_000:
            break
        due = ts + 25_000
        samples.extend(pcm)
        quiet = 0 if max(map(abs, pcm)) > 50 else quiet + 1
        if quiet > 2 and len(samples) > (CHIME_SECONDS + 0.1) * rate:
            break
    return _without_silence(samples)


def _frames(pcm: bytes) -> list[bytes]:
    """Sound as the card cuts it, 40 ms to a frame."""
    size = broadcast.RATE * 40 // 1000 * 2
    return [pcm[start : start + size] for start in range(0, len(pcm), size)]


class Sender:
    """The Broadcast card's side of one dashboard connection."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.handler = b""

    async def rooms(self) -> list[dict[str, Any]]:
        await self.client.send_json_auto_id({"type": f"{DOMAIN}/broadcast/rooms"})
        rooms: list[dict[str, Any]] = (await self.client.receive_json())["result"]
        return rooms

    async def start(
        self, rooms: list[str], source: str | None = None
    ) -> dict[str, Any]:
        self.start_message: dict[str, Any] = {
            "type": f"{DOMAIN}/broadcast/start",
            "rooms": rooms,
        } | ({} if source is None else {"source": source})
        await self.client.send_json_auto_id(self.start_message)
        reply: dict[str, Any] = await self.client.receive_json()
        return reply

    async def press(self, rooms: list[str]) -> None:
        reply = await self.start(rooms)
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

    async def send(self, pcm: bytes) -> None:
        for frame in _frames(pcm):
            await self.client.send_bytes(self.handler + frame)

    async def let_go(self) -> None:
        await self.client.send_bytes(self.handler)

    async def stop(self) -> None:
        """Take the start back, as the card does when it wants no more of it."""
        await self.client.send_json_auto_id(
            {
                "type": "unsubscribe_events",
                "subscription": self.start_message["id"],
            }
        )

    async def end(self) -> dict[str, Any]:
        async with asyncio.timeout(15):
            end: dict[str, Any] = (await self.client.receive_json())["event"]
        assert end.pop("kind") == "end", end
        return end

    async def results(self) -> dict[str, str]:
        rooms: dict[str, str] = (await self.end())["rooms"]
        return rooms


async def _room(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    panel_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    **which: Any,
) -> tuple[NativePanel, Speaker]:
    panel, _wire, speaker = await _native_voice_panel(
        hass, hass_ws_client, panel_token, wires, **which
    )
    return panel, speaker


class Microphone:
    """A press on a panel's own Talk button, as the panel app sends its sound."""

    def __init__(self, panel: NativePanel) -> None:
        self.panel = panel
        self.id = 0
        self.handler = b""

    async def ask(self) -> dict[str, Any]:
        return await _send(
            self.panel.client,
            {"type": f"{DOMAIN}/broadcast_audio", "session": self.panel.token},
        )

    async def refused(self) -> None:
        reply = await self.ask()
        assert not reply["success"], reply
        assert reply["error"]["code"] == "not_found"

    async def open(self) -> None:
        reply = await self.ask()
        assert reply["success"], reply
        assert reply["result"].keys() == {"handler_id"}
        self.id = reply["id"]
        self.handler = bytes([reply["result"]["handler_id"]])

    async def speak(self, ms: int) -> None:
        """Send 10 ms frames, as many as ``ms`` of speech holds, at once."""
        for _ in range(ms // 10):
            await self.panel.client.send_bytes(self.handler + _speech(10))

    async def send(self, pcm: bytes) -> None:
        for frame in _frames(pcm):
            await self.panel.client.send_bytes(self.handler + frame)

    async def let_go(self) -> None:
        await self.panel.client.send_bytes(self.handler)

    async def withdraw(self) -> None:
        """The finger lifted before Panel Assistant answered."""
        reply = await _send(
            self.panel.client, {"type": "unsubscribe_events", "subscription": self.id}
        )
        assert reply["type"] == "result" and reply["success"], reply

    async def closed(self) -> None:
        """Panel Assistant told the panel to close its microphone."""
        message = await _receive(self.panel.client)
        assert message["id"] == self.id, message
        assert message["event"] == {"kind": "end"}


@dataclass
class Home:
    """A panel that sends, its dashboard's card, and another room that listens."""

    source: str  # the sending panel's entry
    panel: NativePanel
    speaker: Speaker  # the sending panel's own
    card: Sender
    token: str  # that dashboard's sign-in
    kitchen: str
    kitchen_panel: NativePanel
    kitchen_speaker: Speaker

    async def press(self, rooms: list[str] | None = None) -> None:
        """The card's start is taken: only now does it ask its app to talk."""
        reply = await self.card.start(rooms or [self.kitchen], self.source)
        assert reply["success"], reply
        # No handler: this sound never comes from the card's page.
        assert (await self.card.client.receive_json())["event"] == {
            "kind": "ready",
            "rate": 16_000,
            "max_seconds": 60,
        }

    async def refused(self, card: Sender, code: str) -> None:
        """This card's start is refused."""
        reply = await card.start([self.kitchen], self.source)
        assert not reply["success"], reply
        assert reply["error"]["code"] == code

    async def silent(self) -> None:
        """No room was asked to play anything, not even the chime."""
        await self.kitchen_panel.nothing_sent()
        assert self.kitchen_speaker.streams == []


@pytest.fixture
async def home(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> Home:
    token = hass_read_only_access_token
    panel, speaker = await _room(hass, hass_ws_client, token, wires, also=["voice"])
    kitchen = await _second_entry(hass, hass_read_only_user.id)
    kitchen_panel, kitchen_speaker = await _room(
        hass, hass_ws_client, token, wires, did=OTHER_DID
    )
    # The dashboard on the panel is signed in with the panel's own account.
    card = Sender(await hass_ws_client(hass, token))
    return Home(
        native.entry_id,
        panel,
        speaker,
        card,
        token,
        kitchen.entry_id,
        kitchen_panel,
        kitchen_speaker,
    )


async def _report(
    panel: NativePanel, stream_id: str, outcome: str, client: Any = None
) -> dict[str, Any]:
    """The panel's own word on a stream, from its session unless ``client`` says."""
    return await _send(
        client or panel.client,
        {
            "type": f"{DOMAIN}/voice_stream_result",
            "session": panel.token,
            "stream_id": stream_id,
            "outcome": outcome,
        },
    )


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
    assert rooms[study] == {
        "id": study,
        "name": "Study",
        "area": None,
        "available": False,
    }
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
    assert abs(speaker.seconds(0) - _played(1.0)) < 0.05


async def _watch_rooms(client: Any) -> None:
    reply = await _send(
        client, {"type": f"{DOMAIN}/broadcast/rooms", "subscribe": True}
    )
    assert reply["success"] and reply["result"] is None, reply


async def _next_rooms(client: Any) -> dict[str, dict[str, Any]]:
    message = await _receive(client)
    assert message["type"] == "event" and message["id"] == 1, message
    return {room["id"]: room for room in message["event"]}


async def test_open_rooms_follow_moves_and_area_changes(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    study = _absent_panel(hass, "Study")
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=study, identifiers={(DOMAIN, study)}, name="Study panel"
    )
    areas = ar.async_get(hass)
    upstairs = areas.async_create("Upstairs")
    downstairs = areas.async_create("Downstairs")
    await hass.async_block_till_done()
    card = await hass_ws_client(hass, hass_read_only_access_token)
    await _watch_rooms(card)
    assert (await _next_rooms(card))[study]["area"] is None
    devices.async_update_device(device.id, area_id=upstairs.id)
    assert (await _next_rooms(card))[study]["area"] == {
        "id": upstairs.id,
        "name": "Upstairs",
    }
    # An app update must not repeat the list. The next event is the move.
    devices.async_update_device(device.id, sw_version="2.0.0")
    await hass.async_block_till_done()
    devices.async_update_device(device.id, area_id=downstairs.id)
    devices.async_update_device(device.id, name_by_user="Desk")
    room = (await _next_rooms(card))[study]
    assert room["area"] == {"id": downstairs.id, "name": "Downstairs"}
    assert room["name"] == "Desk"
    areas.async_update(downstairs.id, name="Ground floor")
    assert (await _next_rooms(card))[study]["area"] == {
        "id": downstairs.id,
        "name": "Ground floor",
    }
    areas.async_delete(downstairs.id)
    assert (await _next_rooms(card))[study]["area"] is None


async def test_open_rooms_follow_panel_entries(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
) -> None:
    card = await hass_ws_client(hass)
    await _watch_rooms(card)
    original = await _next_rooms(card)
    entries = hass.config_entries
    # Use Core's add notification without loading a device for the new entry.
    study = MockConfigEntry(domain=DOMAIN, title="Study", unique_id="study")
    with patch.object(entries, "async_setup", return_value=True):
        await entries.async_add(study)
    assert (await _next_rooms(card))[study.entry_id]["name"] == "Study"
    entries.async_update_entry(study, title="Library")
    assert (await _next_rooms(card))[study.entry_id]["name"] == "Library"
    await entries.async_remove(study.entry_id)
    assert await _next_rooms(card) == original
    await entries.async_set_disabled_by(native.entry_id, ConfigEntryDisabler.USER)
    assert await _next_rooms(card) == {}


async def test_open_rooms_follow_sessions_even_without_a_player(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    card = await hass_ws_client(hass)
    await _watch_rooms(card)
    offline = await _next_rooms(card)
    assert native.entry_id in offline
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        channels=[item for item in DESCRIPTORS if item["channel"] != "media"],
    )
    assert await _next_rooms(card) == {}
    await panel.client.close()
    assert await _next_rooms(card) == offline


@LINGERING
async def test_open_rooms_follow_a_player_ready_after_hello_and_its_return(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    card = await hass_ws_client(hass)
    await _watch_rooms(card)
    assert (await _next_rooms(card))[native.entry_id]["available"] is False
    panel, wire, speaker = await _native_voice_panel(
        hass, hass_ws_client, hass_read_only_access_token, wires, connect=False
    )
    # The session and its initial sync have finished before Sendspin starts.
    await speaker.connect(wire, panel.result[CAPABILITY])
    await _ready(hass, speaker)
    assert (await _next_rooms(card))[native.entry_id]["available"] is True
    await panel.client.close()
    assert wire.socket is not None
    await wire.socket.close()
    assert (await _next_rooms(card))[native.entry_id]["available"] is False
    _, returning = await _room(hass, hass_ws_client, hass_read_only_access_token, wires)
    assert (await _next_rooms(card))[native.entry_id]["available"] is True

    # The player can drop while the panel session is still open.
    server = voice_stream.async_get_voice_stream(hass)
    assert server is not None
    client = server.server.get_client(returning.client_id)
    assert client is not None and client.connection is not None
    await client.connection.disconnect(retry_connection=False)
    assert (await _next_rooms(card))[native.entry_id]["available"] is False


@LINGERING
async def test_open_rooms_do_not_offer_a_reset_player_before_its_new_handshake(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    card = await hass_ws_client(hass)
    await _watch_rooms(card)
    assert (await _next_rooms(card))[native.entry_id]["available"] is True
    server = voice_stream.async_get_voice_stream(hass)
    assert server is not None
    await server.async_reset(panel.token)
    # The old player has not yet processed the close.
    assert not server.ready(speaker.client_id)
    assert (await _next_rooms(card))[native.entry_id]["available"] is False


async def test_ending_rooms_notifies_the_card_and_removes_its_listeners(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
) -> None:
    card = await hass_ws_client(hass)

    def listeners() -> tuple[dict[Any, int], dict[str, int]]:
        return hass.bus.async_listeners(), {
            key: len(targets) for key, targets in hass.data[DATA_DISPATCHER].items()
        }

    before = listeners()
    await _watch_rooms(card)
    await _next_rooms(card)
    await card.send_json_auto_id({"type": "unsubscribe_events", "subscription": 1})
    last = await _receive(card)
    assert (last["id"], last["event"]) == (1, {"kind": "ended"})
    assert (await _receive(card))["success"]
    assert listeners() == before


@LINGERING
async def test_a_broadcast_with_no_room_to_play_in_ends_at_once(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not once the wait for a sound is over.
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 60)
    study = _absent_panel(hass, "Study")
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([study, native.entry_id])
    # While the button is still held: nothing was let go.
    assert await sender.results() == {study: "offline", native.entry_id: "offline"}


@LINGERING
@pytest.mark.parametrize("from_panel", [False, True])
@pytest.mark.parametrize(
    "sent",
    [
        _silence(1000),
        _speech(180),
        _silence(600) + _speech(180),
        # The frame in which it starts, or is let go, is part silence.
        _silence(30) + _speech(170),
        _speech(170) + _silence(30),
        _speech(170) + _silence(110),
    ],
    ids=[
        "nothing",
        "a tap",
        "late",
        "late within a frame",
        "a filled last frame",
        "a tap, then silence",
    ],
)
async def test_a_press_that_sent_no_voice_plays_nothing_and_says_so(
    home: Home,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    sent: bytes,
    from_panel: bool,
) -> None:
    # The let-go ends it, not the wait for a sound.
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 60)
    study = _absent_panel(hass, "Study")
    sender: Sender | Microphone
    if from_panel:
        await home.press([home.kitchen, study])
        sender = Microphone(home.panel)
        await sender.open()
    else:
        sender = home.card
        await sender.press([home.kitchen, study])
    await sender.send(sent)
    await sender.let_go()

    assert await home.card.end() == {
        "rooms": {home.kitchen: "unheard", study: "offline"},
        "heard": [],
    }
    # Not even the chime.
    await home.silent()


@LINGERING
async def test_a_microphone_that_starts_late_chimes_with_its_first_sound(
    home: Home,
) -> None:
    played = bytearray()
    assert home.kitchen_speaker.client is not None
    home.kitchen_speaker.client.add_audio_chunk_listener(
        lambda _ts, data, _fmt, _ahead: played.extend(data)
    )
    await home.card.press([home.kitchen])
    await home.card.send(_silence(600))
    await home.silent()
    # It starts within a frame, on a sample whose low byte alone is zero.
    first = array("h", [256]).tobytes()
    await home.card.client.send_bytes(
        home.card.handler + _silence(500) + first + _speech(400)
    )
    await home.card.let_go()

    await _stream_command(home.kitchen_panel)
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    # All of the speech, whole, and none of the silence before it.
    assert abs(home.kitchen_speaker.seconds(0) - _played(0.4)) < 0.05
    assert max(map(abs, array("h", bytes(played)))) < 10_000


@LINGERING
@pytest.mark.parametrize("from_panel", [False, True])
@pytest.mark.parametrize("filled", [0, 30], ids=["whole", "a filled last frame"])
async def test_the_finger_on_the_button_is_not_heard_and_the_first_word_is(
    home: Home, from_panel: bool, filled: int
) -> None:
    played = bytearray()
    formats = set()

    def _hear(_ts: int, data: bytes, fmt: Any, _ahead: Any) -> None:
        played.extend(data)
        formats.add(fmt.pcm_format.sample_rate)

    assert home.kitchen_speaker.client is not None
    home.kitchen_speaker.client.add_audio_chunk_listener(_hear)
    # Someone who speaks from the first moment to the last, over the panel's
    # touch sound in the first 100 ms and a finger lifting in the last 50 ms.
    click = array("h", [32_000, -32_000] * (broadcast.RATE // 40)).tobytes()
    said = click * 2 + _speech(400) + click
    sender: Sender | Microphone = home.card
    if from_panel:
        await home.press()
        sender = Microphone(home.panel)
        await sender.open()
    else:
        await home.card.press([home.kitchen])
    await sender.send(said + _silence(filled))
    await sender.let_go()

    await _stream_command(home.kitchen_panel)
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    samples = array("h", bytes(played))
    (rate,) = formats
    chime = round(CHIME_SECONDS * rate)
    assert max(map(abs, samples)) < 10_000
    # The speech is at its full level within 40 ms of the click's end, and until
    # 30 ms before the other's; all of it plays but for that.
    voice = samples[chime:]
    loud = [index for index, sample in enumerate(voice) if abs(sample) > 7_000]
    assert loud[0] < 0.03 * rate
    assert loud[-1] - loud[0] > 0.33 * rate
    # Faded out, not cut off, before the silence that fills the last frame.
    assert max(map(abs, _without_silence(samples)[-rate // 1000 :])) < 2_000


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
    assert abs(speaker.seconds(0) - _played(0.4)) < 0.05


@LINGERING
@pytest.mark.parametrize("ms", [200, 400])
async def test_a_sender_that_goes_quiet_has_let_go(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    ms: int,
) -> None:
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    played = _listen_to(speaker)
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(ms)
    await _stream_command(panel)

    assert await sender.results() == {native.entry_id: "played"}
    await speaker.ended(1)
    # All of it plays without a break, and fades out.
    voice = _until_silent(played)
    assert abs(len(voice) / speaker.rate - _played(ms / 1000)) < 0.005
    assert max(map(abs, voice[-speaker.rate // 1000 :])) < 2_000


@LINGERING
async def test_a_sender_that_stalls_goes_on_where_it_stopped(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    played = _listen_to(speaker)
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(400)
    await _stream_command(panel)
    await asyncio.sleep(broadcast.STALL + 0.2)
    await sender.speak(400)
    await sender.let_go()

    assert await sender.results() == {native.entry_id: "played"}
    await speaker.ended(1)
    first = _until_silent(played)
    assert abs(len(first) / speaker.rate - _played(0.4)) < 0.005
    # What follows the stall is whole but for its own end.
    rest = array("h", (sample for _, pcm in played for sample in pcm))[len(first) :]
    start = next(index for index, sample in enumerate(rest) if abs(sample) > 50)
    second = _without_silence(rest[start:])
    assert abs(len(second) / speaker.rate - (0.4 - broadcast.TRIM_END)) < 0.005
    for end in (first, second):
        assert max(map(abs, end[-speaker.rate // 1000 :])) < 2_000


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
    assert abs(speaker.seconds(0) - _played(0.2)) < 0.05


@LINGERING
async def test_a_panel_that_will_not_take_the_broadcast_did_not_play(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A panel that played nothing has nothing to report, and is not waited for.
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires, offer=RECEIPT
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    command = await panel.command()
    assert (
        await panel.answer(command["command_id"], "failed", code="hardware_unavailable")
    )["success"]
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
    assert abs(kitchen.seconds(0) - _played(0.6)) < 0.05
    # The study heard the start of it before it was taken away.
    assert 0 < study.seconds(0) < kitchen.seconds(0)


@LINGERING
@pytest.mark.parametrize(
    ("reported", "result", "heard"),
    [
        ("played", "played", True),
        ("silent", "muted", False),
        ("failed", "failed", False),
    ],
)
async def test_a_room_whose_panel_reports_gets_the_panels_own_result(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    reported: str,
    result: str,
    heard: bool,
) -> None:
    # The end comes because the panel answered, not because the wait ran out.
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    # As the app offers it: it also says when its speaker is ready.
    panel, _speaker = await _room(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        wires,
        offer=RECEIPT | {"speaker_ready": True},
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.let_go()
    stream_id = (await _stream_command(panel))["stream_id"]
    await _speaker_ready(panel, stream_id)
    await _until(lambda: bool(wires[0][0].ends))
    assert (await _report(panel, stream_id, reported))["success"]

    assert await sender.end() == {
        "rooms": {native.entry_id: result},
        "heard": [native.entry_id] if heard else [],
    }


@LINGERING
async def test_a_panel_that_was_not_asked_to_report_is_not_waited_for(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.let_go()
    await _stream_command(panel)

    assert await sender.end() == {"rooms": {native.entry_id: "played"}, "heard": []}


@LINGERING
async def test_two_silent_panels_are_waited_for_together_and_a_late_report_is_ignored(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 1.5)
    token = hass_read_only_access_token
    kitchen, _ = await _room(hass, hass_ws_client, token, wires, offer=RECEIPT)
    study_entry = await _second_entry(hass, hass_read_only_user.id)
    study, _ = await _room(
        hass, hass_ws_client, token, wires, did=OTHER_DID, offer=RECEIPT
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id, study_entry.entry_id])
    await sender.speak(200)
    await sender.let_go()
    stream_id = (await _stream_command(kitchen))["stream_id"]
    await _stream_command(study)
    await _until(lambda: all(wire.ends for wire, _speaker in wires))
    loop = asyncio.get_running_loop()
    ended = loop.time()

    assert await sender.end() == {
        "rooms": {native.entry_id: "played", study_entry.entry_id: "played"},
        "heard": [],
    }
    assert 1 < loop.time() - ended < 2.5
    assert (await _report(kitchen, stream_id, "failed"))["success"]


@LINGERING
async def test_the_rooms_share_one_deadline_from_the_last_sound_and_keep_their_results(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A wait that alone outlasts the card's patience: only the deadline ends it.
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60.0)
    monkeypatch.setattr(broadcast, "END_TIMEOUT", 4.0)
    token = hass_read_only_access_token
    # The kitchen is asked to report and never does; the study is not asked.
    await _room(hass, hass_ws_client, token, wires, offer=RECEIPT)
    study_entry = await _second_entry(hass, hass_read_only_user.id)
    await _room(hass, hass_ws_client, token, wires, did=OTHER_DID)
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id, study_entry.entry_id])
    await sender.speak(200)
    await sender.let_go()
    loop = asyncio.get_running_loop()
    let_go = loop.time()

    async with asyncio.timeout(15):
        end = await sender.end()
    # Both rooms keep what Home Assistant saw; neither is confirmed.
    assert end == {
        "rooms": {native.entry_id: "played", study_entry.entry_id: "played"},
        "heard": [],
    }
    assert loop.time() - let_go < 6


@LINGERING
async def test_the_deadline_runs_from_the_let_go_not_from_when_the_rooms_started(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(voice_stream, "SPEAKER_READY_TIMEOUT", 3.0)
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60.0)
    monkeypatch.setattr(broadcast, "END_TIMEOUT", 4.0)
    token = hass_read_only_access_token
    # The kitchen never says its speaker is ready, so the start waits for it
    # long after the sender has let go. The study plays, and never reports.
    await _room(hass, hass_ws_client, token, wires, offer={"speaker_ready": True})
    study_entry = await _second_entry(hass, hass_read_only_user.id)
    await _room(hass, hass_ws_client, token, wires, did=OTHER_DID, offer=RECEIPT)
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id, study_entry.entry_id])
    await sender.speak(200)
    await sender.let_go()
    loop = asyncio.get_running_loop()
    let_go = loop.time()

    async with asyncio.timeout(15):
        end = await sender.end()
    # Every room has a result, 4 s after the let-go: not 3 s of waiting plus 4.
    assert set(end["rooms"]) == {native.entry_id, study_entry.entry_id}
    assert loop.time() - let_go < 5.5


@LINGERING
@pytest.mark.parametrize(
    ("reported", "result", "heard"),
    [("silent", "muted", False), ("played", "played", True)],
)
async def test_a_report_that_has_come_counts_when_the_deadline_ends_the_wait(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    reported: str,
    result: str,
    heard: bool,
) -> None:
    # The study never reports, so only the deadline ends the wait.
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60.0)
    monkeypatch.setattr(broadcast, "END_TIMEOUT", 4.0)
    token = hass_read_only_access_token
    kitchen, _ = await _room(hass, hass_ws_client, token, wires, offer=RECEIPT)
    study_entry = await _second_entry(hass, hass_read_only_user.id)
    study, _ = await _room(
        hass, hass_ws_client, token, wires, did=OTHER_DID, offer=RECEIPT
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id, study_entry.entry_id])
    await sender.speak(200)
    await sender.let_go()
    stream_id = (await _stream_command(kitchen))["stream_id"]
    await _stream_command(study)
    await _until(lambda: all(wire.ends for wire, _speaker in wires))
    assert (await _report(kitchen, stream_id, reported))["success"]

    # The kitchen's word came in time: it is not lost with the study's.
    assert await sender.end() == {
        "rooms": {native.entry_id: result, study_entry.entry_id: "played"},
        "heard": [native.entry_id] if heard else [],
    }


@LINGERING
async def test_only_the_panels_own_first_report_on_the_stream_counts(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    token = hass_read_only_access_token
    kitchen, _ = await _room(hass, hass_ws_client, token, wires, offer=RECEIPT)
    await _second_entry(hass, hass_read_only_user.id)
    study, _ = await _room(
        hass, hass_ws_client, token, wires, did=OTHER_DID, offer=RECEIPT
    )
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.let_go()
    stream_id = (await _stream_command(kitchen))["stream_id"]
    await _until(lambda: bool(wires[0][0].ends))

    # Another stream, another panel, and a stranger using this panel's session.
    assert (await _report(kitchen, "another_stream", "failed"))["success"]
    assert (await _report(study, stream_id, "failed"))["success"]
    stranger = await hass_ws_client(hass, hass_access_token)
    refused = await _report(kitchen, stream_id, "failed", client=stranger)
    assert refused["error"]["code"] == "session_unknown", refused

    assert (await _report(kitchen, stream_id, "played"))["success"]
    assert (await _report(kitchen, stream_id, "failed"))["success"]
    assert await sender.end() == {
        "rooms": {native.entry_id: "played"},
        "heard": [native.entry_id],
    }


@LINGERING
async def test_a_panel_still_reports_after_its_player_reconnects(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    panel, speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires, offer=RECEIPT
    )
    wire = wires[0][0]
    await speaker.close()
    reset: dict[str, Any] = {
        "type": f"{DOMAIN}/voice_stream_reset",
        "session": panel.token,
    }
    await panel.client.send_json_auto_id(reset)
    async with asyncio.timeout(5):
        while (reply := await panel.client.receive_json()).get("id") != reset["id"]:
            pass
    assert reply["success"], reply
    await speaker.connect(wire, panel.result[CAPABILITY])
    await _ready(hass, speaker)
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.let_go()
    stream_id = (await _stream_command(panel))["stream_id"]
    await _until(lambda: bool(wire.ends))
    assert (await _report(panel, stream_id, "played"))["success"]

    assert (await sender.end())["heard"] == [native.entry_id]


@LINGERING
@pytest.mark.parametrize(
    ("name", "sender_name"),
    [
        ("  Alex ", {"sender": "Alex"}),
        ("\N{PARTY POPPER}" * 70, {"sender": "\N{PARTY POPPER}" * 64}),
        ("  ", {}),
        (None, {}),
    ],
    ids=["a name", "a long name", "a blank name", "no name"],
)
async def test_the_panel_is_told_who_is_speaking_and_nothing_else_about_them(
    hass: HomeAssistant,
    native: MockConfigEntry,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_access_token: str,
    hass_admin_user: Any,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    name: str | None,
    sender_name: dict[str, str],
) -> None:
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    hass_admin_user.name = name
    sender = Sender(await hass_ws_client(hass, hass_access_token))
    await sender.press([native.entry_id])
    await sender.speak(200)
    await sender.let_go()

    command = await _stream_command(panel)
    assert command == {
        "action": "play",
        "url": "/panel_assistant/broadcast",
        "announce": True,
        "stream": True,
        "stream_id": command["stream_id"],
        **sender_name,
    }
    assert await sender.results() == {native.entry_id: "played"}


@LINGERING
async def test_a_panel_speaks_to_the_other_rooms_with_its_own_microphone(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 1.5)
    assert home.panel.result["broadcast_audio"] is True
    rooms = {room["id"]: room for room in await home.card.rooms()}
    microphone = Microphone(home.panel)
    await home.press([home.source, home.kitchen])
    await microphone.open()
    # No room chimes before someone is heard.
    await home.silent()
    # Once heard it lasts for as long as the button is held: longer than the
    # wait for a sound, with sound flowing as it does from an open microphone.
    for _ in range(19):
        await microphone.speak(100)
        await asyncio.sleep(0.1)
    await microphone.speak(400)
    await microphone.let_go()

    command = await _stream_command(home.kitchen_panel)
    assert command["announce"] is True
    # The other rooms are told which room is speaking, by the name the card lists.
    assert command["sender"] == rooms[home.source]["name"]
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    assert abs(home.kitchen_speaker.seconds(0) - _played(2.3)) < 0.05
    # Never in the room that spoke, though the card named it.
    assert home.speaker.streams == []


@LINGERING
async def test_a_delayed_start_never_gets_another_presss_sound(
    home: Home,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    did = "f" * 64
    study = await _second_entry(hass, hass_read_only_user.id, did, "study")
    study_panel, study_speaker = await _room(
        hass, hass_ws_client, home.token, wires, did=did
    )
    # A press for the kitchen was let go before its start got here. The next
    # press, for the study, is taken and spoken into.
    late = Sender(await hass_ws_client(hass, home.token))
    microphone = Microphone(home.panel)
    await home.press([study.entry_id])
    await microphone.open()
    # The late start gets here before the study's sound, and again during it.
    await home.refused(late, "busy")
    await microphone.speak(200)
    await home.refused(late, "busy")
    await microphone.let_go()

    await _stream_command(study_panel)
    assert await home.card.results() == {study.entry_id: "played"}
    await study_speaker.ended(1)
    assert abs(study_speaker.seconds(0) - _played(0.2)) < 0.05
    await home.silent()


@LINGERING
async def test_a_panel_that_drops_off_while_speaking_ends_its_broadcast(
    home: Home,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    microphone = Microphone(home.panel)
    await home.press()
    await microphone.open()
    await microphone.speak(300)
    await _stream_command(home.kitchen_panel)
    # No end frame: the panel's app or its connection just went.
    await home.panel.client.close()
    wire = next(wire for wire, speaker in wires if speaker is home.speaker)
    assert wire.socket is not None
    await wire.socket.close()

    # The room hears what was said, and the card is told how it ended.
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    assert abs(home.kitchen_speaker.seconds(0) - _played(0.3)) < 0.05


@LINGERING
async def test_a_panel_without_voice_cannot_send_a_broadcast(
    home: Home, hass: HomeAssistant, hass_ws_client: WsClientFactory
) -> None:
    assert "broadcast_audio" not in home.kitchen_panel.result
    audio = {"type": f"{DOMAIN}/broadcast_audio"}
    refused = await _send(
        home.kitchen_panel.client, audio | {"session": home.kitchen_panel.token}
    )
    assert refused["error"]["code"] == "voice_unavailable", refused
    # Nor can anyone else speak as the panel that has it.
    refused = await _send(home.card.client, audio | {"session": home.panel.token})
    assert refused["error"]["code"] == "session_unknown", refused


async def _never_opens(_microphone: Microphone) -> None:
    pass


async def _stays_silent(microphone: Microphone) -> None:
    await microphone.open()
    await microphone.send(_silence(100))


async def _lets_go_unheard(microphone: Microphone) -> None:
    await microphone.open()
    await microphone.let_go()


@LINGERING
@pytest.mark.parametrize("panel", [_never_opens, _stays_silent, _lets_go_unheard])
async def test_a_start_no_panel_speaks_into_ends_with_nothing_played(
    home: Home,
    monkeypatch: pytest.MonkeyPatch,
    panel: Callable[[Microphone], Awaitable[None]],
) -> None:
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 0.5)
    microphone = Microphone(home.panel)
    await home.press()
    await panel(microphone)

    assert await home.card.end() == {"rooms": {home.kitchen: "unheard"}, "heard": []}
    if microphone.id:
        await microphone.closed()
    await home.silent()
    # Sound that comes now is too late, and the next press starts afresh.
    await microphone.refused()
    await home.press()


@LINGERING
async def test_a_panel_cannot_speak_without_a_waiting_start(home: Home) -> None:
    microphone = Microphone(home.panel)
    await microphone.refused()
    # What was refused is not kept for a start that comes later.
    await home.press()
    await microphone.open()
    # That start has its microphone, before and after it is heard: it takes no other.
    await Microphone(home.panel).refused()
    await microphone.speak(200)
    await _stream_command(home.kitchen_panel)
    await Microphone(home.panel).refused()
    await microphone.let_go()
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    assert abs(home.kitchen_speaker.seconds(0) - _played(0.2)) < 0.05


@LINGERING
async def test_a_second_start_for_the_panel_is_refused_not_swapped_in(
    home: Home, hass: HomeAssistant, hass_ws_client: WsClientFactory
) -> None:
    second = Sender(await hass_ws_client(hass, home.token))
    microphone = Microphone(home.panel)
    await home.press()
    await home.refused(second, "busy")
    await microphone.open()
    await microphone.speak(200)
    await _stream_command(home.kitchen_panel)
    await home.refused(second, "busy")
    await microphone.let_go()
    # The first card's broadcast is whole, and reported to the first card.
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    assert abs(home.kitchen_speaker.seconds(0) - _played(0.2)) < 0.05


@LINGERING
async def test_a_withdrawn_press_plays_nothing_and_leaves_the_start_waiting(
    home: Home,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 2)
    second = Sender(await hass_ws_client(hass, home.token))
    microphone = Microphone(home.panel)
    await home.press()
    await microphone.open()
    await microphone.withdraw()
    # The start still holds the panel, until it ends as one nobody spoke into,
    # and it takes no other sound: one press, one start.
    await Microphone(home.panel).refused()
    await home.refused(second, "busy")
    assert await home.card.results() == {home.kitchen: "unheard"}
    await home.silent()
    # The panel closed its microphone itself, so it is told nothing.
    await home.panel.nothing_sent()


@LINGERING
async def test_only_the_panels_own_account_can_start_for_it(
    home: Home,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
) -> None:
    # Even an administrator, when it is another account.
    await home.refused(
        Sender(await hass_ws_client(hass, hass_access_token)), "not_found"
    )
    # The stranger's start holds nothing, and the panel's own opens nothing on it.
    await home.press()
    await home.panel.nothing_sent()
    # A panel that is not connected has no microphone to wait for.
    reply = await home.card.start([home.kitchen], _absent_panel(hass, "Study"))
    assert reply["error"]["code"] == "not_found", reply


async def _card_stops(home: Home) -> None:
    await home.card.stop()


async def _card_goes(home: Home) -> None:
    await home.card.client.close()


@LINGERING
@pytest.mark.parametrize("leave", [_card_stops, _card_goes])
@pytest.mark.parametrize("said", [0, 200])
async def test_a_card_that_leaves_ends_the_panels_broadcast(
    home: Home,
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    leave: Callable[[Home], Awaitable[None]],
    said: int,
) -> None:
    # Only the card leaving can end it, not the panel's silence.
    monkeypatch.setattr(voice_stream, "LIVE_IDLE_TIMEOUT", 60)
    monkeypatch.setattr(broadcast, "CLAIM_TIMEOUT", 60)
    microphone = Microphone(home.panel)
    await home.press()
    await microphone.open()
    if said:
        await microphone.speak(said)
        await _stream_command(home.kitchen_panel)

    await leave(home)
    await microphone.closed()
    if said:
        # The room hears what was said until then.
        async with asyncio.timeout(5):
            await home.kitchen_speaker.ended(1)
        heard = home.kitchen_speaker.seconds(0)
        assert abs(heard - _played(said / 1000)) < 0.05
    else:
        await home.silent()
    # The panel is free for the next press at once.
    home.card = Sender(await hass_ws_client(hass, home.token))
    await home.press()


async def _bad_frame(microphone: Microphone) -> None:
    await microphone.panel.client.send_bytes(microphone.handler + b"\x01\x02\x03")


async def _limit(_microphone: Microphone) -> None:
    pass


@LINGERING
@pytest.mark.parametrize("stop", [_bad_frame, _limit])
async def test_a_broadcast_panel_assistant_ends_closes_the_panels_microphone(
    home: Home,
    monkeypatch: pytest.MonkeyPatch,
    stop: Callable[[Microphone], Awaitable[None]],
) -> None:
    # Only what happens here can end it, not the panel's silence.
    monkeypatch.setattr(voice_stream, "LIVE_IDLE_TIMEOUT", 60)
    if stop is _limit:
        monkeypatch.setattr(broadcast, "MAX_SECONDS", 1)
    played = _listen_to(home.kitchen_speaker)
    microphone = Microphone(home.panel)
    await home.card.start([home.kitchen], home.source)
    await home.card.client.receive_json()
    await microphone.open()
    await microphone.speak(200)
    await _stream_command(home.kitchen_panel)

    await stop(microphone)
    await microphone.closed()
    # At once, not when the rooms have finished playing.
    assert home.kitchen_speaker.ends == 0
    assert await home.card.results() == {home.kitchen: "played"}
    await home.kitchen_speaker.ended(1)
    heard = len(_until_silent(played)) / home.kitchen_speaker.rate
    assert abs(heard - _played(0.2)) < 0.005
    # Told once, however many ways it ended.
    await home.panel.nothing_sent()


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
