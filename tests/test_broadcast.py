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

from .test_transport import OTHER_DID, WsClientFactory, _send
from .test_transport_commands import Panel as NativePanel
from .test_transport_commands import native  # noqa: F401  # the fixture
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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A panel that played nothing has nothing to report, and is not waited for.
    monkeypatch.setattr(broadcast, "RECEIPT_WAIT", 60)
    panel, _speaker = await _room(
        hass, hass_ws_client, hass_read_only_access_token, wires, offer=RECEIPT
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
