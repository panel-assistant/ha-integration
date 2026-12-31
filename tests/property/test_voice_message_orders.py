"""The order in which a panel and Panel Assistant speak to each other about voice.

``connection_messages_v5.json`` holds the shape of every message; this holds
their order, as a panel sees it: what it sends the moment it sends it, and what
Home Assistant sends the moment it arrives. This side records it from the real
integration, with the panel played by ``voice_world.py``. The app's repository
replays the same bytes to the real app, which must send exactly what the played
panel sent. So the two suites, each of which plays the other half, cannot drift
apart unnoticed.

When it changes: check that the app should do so too, put what the failing test
prints in the fixture, copy the file to the app's repository and update both pins.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from .broadcast_world import BroadcastWorld, Room
from .voice_world import CLIPS, Link, PlayedClient, Script

FIXTURE = Path(__file__).parents[1] / "fixtures" / "voice_message_orders.json"
SHA256 = "c3ae78b80c635618acde57cc5c46feef1074e1dd7564ce48acadb4f2c2c2fac4"

# Sound, settings and receipts: when they pass says nothing about a conversation.
LEFT_OUT = {
    "command_result",
    "hello",
    "report_state",
    "sendspin",
    "voice_colors",
    "voice_configuration",
    "voice_shared_wake_words",
    "voice_stream_frame",
    "voice_stream_progress",
    "voice_timers",
}

type Step = float | tuple[str | None, Callable[[BroadcastWorld, Room], Any]]


def wake(**script: Any) -> Step:
    return "wake word", lambda world, room: world.call(
        lambda: room.begin(Script(**script))
    )


def announce(seconds: float) -> Step:
    return None, lambda world, room: world.announce([room], seconds, chime=False)


stop_word: Step = ("stop word", lambda world, room: world.call(room.stop))
tap: Step = ("tap", lambda world, room: world.call(room.stop))
lost: Step = ("connection lost", lambda world, room: world.call(room.lose_link))
back: Step = ("connected again", lambda world, room: world.call(room.connect))
timer: Step = (None, lambda world, room: world.start_timer(room, 1, None))
broadcast: Step = (
    None,
    lambda world, room: world.press(world.phones[0], [room], 2.0, speaks=True),
)


def _streams(on: bool) -> Step:
    """Whether the panel's app plays streamed speech, or fetches each clip."""

    def change(world: BroadcastWorld, room: Room) -> None:
        world.call(room.lose_link)
        room.streams = on
        world.call(room.connect)
        world.home.pass_time(5)

    return None, change


# What happens, and how many seconds pass. A turn's reply begins after about 2 s.
ORDERS: dict[str, list[Step]] = {
    "a command and its spoken reply": [wake(), 8.0],
    "a reply that begins early and asks something, and the answer": [
        wake(early=True, question=True, then=Script()),
        16.0,
    ],
    "a command that was not understood": [wake(hears="nothing"), 5.0],
    "the stop word during a reply": [wake(reply=6.0), 4.0, stop_word, 5.0],
    "a tap while the agent thinks": [wake(thinks=5.0), 3.0, tap, 8.0],
    "an announcement during a turn": [wake(thinks=5.0), 3.0, announce(2.0), 10.0],
    "an announcement during a reply": [wake(reply=6.0), 4.0, announce(2.0), 10.0],
    "a timer that rings, and the stop word": [timer, 3.0, stop_word, 10.0],
    "a broadcast during a turn": [wake(thinks=5.0), 3.0, broadcast, 10.0],
    "the connection lost during a reply": [
        wake(reply=6.0),
        4.0,
        lost,
        0.5,
        back,
        10.0,
    ],
    "a reply the panel fetches": [_streams(False), wake(), 8.0],
    "an announcement during a reply the panel fetches": [
        wake(reply=6.0),
        4.0,
        announce(2.0),
        10.0,
    ],
    "the connection lost during a reply the panel fetches": [
        wake(reply=6.0),
        4.0,
        lost,
        0.5,
        back,
        10.0,
        _streams(True),
    ],
}


class Record:
    """What one panel sends and is told, with names in place of what is random."""

    def __init__(self, room: Room) -> None:
        self._room = room
        self.messages: list[dict[str, Any]] = []
        self._names: dict[str, str] = {}

    def begin(self) -> None:
        self.messages, self._names = [], {}

    def note(self, side: str, message: dict[str, Any]) -> None:
        self.messages.append({"from": side, **message})

    def _named(self, fields: dict[str, Any]) -> dict[str, Any]:
        named = {}
        for key, value in fields.items():
            if key in ("stream_id", "announce_id"):
                value = self._name(key[0], value)
            elif isinstance(value, str) and value.startswith(CLIPS):
                value = self._name(CLIPS, value)
            named[key] = value
        return named

    def _name(self, prefix: str, value: str) -> str:
        count = sum(name.startswith(prefix) for name in self._names.values())
        return self._names.setdefault(value, f"{prefix}{count + 1}")

    def sent(self, link: Link, kind: str, fields: dict[str, Any]) -> None:
        if link.panel is self._room and link.open and kind not in LEFT_OUT:
            fields = {k: v for k, v in fields.items() if k != "subscription"}
            self.note("panel", {"type": kind, **self._named(fields)})

    def told(self, link: Link, message: Any) -> None:
        if link.panel is not self._room:
            return
        if isinstance(message, bytes | str):
            message = json.loads(message)
        turn = message["id"] in link.events
        if message["type"] == "result":
            if turn:
                self.note("home", {"on": "turn", "started": message["success"]})
            return
        event = message["event"]
        if event["kind"] in LEFT_OUT:
            return
        if event["kind"] == "command":
            event = {"kind": "broadcast", "stream_id": event["value"]["stream_id"]}
        self.note("home", {"on": "turn" if turn else "session", **self._named(event)})


def _lines(orders: dict[str, list[dict[str, Any]]]) -> str:
    """The fixture's own layout: one message a line."""
    blocks = (
        f"  {json.dumps(name)}: [\n"
        + ",\n".join(f"    {json.dumps(message)}" for message in messages)
        + "\n  ]"
        for name, messages in orders.items()
    )
    return "{\n" + ",\n".join(blocks) + "\n}\n"


def _record(config_dir: Path) -> dict[str, list[dict[str, Any]]]:
    world = BroadcastWorld(config_dir)
    room = world.panels[2]  # alone in its room, so no other answers for it
    record = Record(room)
    send, receive = Link.send, Link._receive

    def sent(link: Link, kind: str, **fields: Any) -> Any:
        record.sent(link, kind, fields)
        return send(link, kind, **fields)

    def received(link: Link, message: Any) -> None:
        record.told(link, message)
        receive(link, message)

    orders = {}
    with (
        patch.object(Link, "send", sent),
        patch.object(Link, "_receive", received),
        patch.object(PlayedClient, "drains_in", 0.01),  # a random house may set it
        world,
    ):
        for name, steps in ORDERS.items():
            record.begin()
            for step in steps:
                if isinstance(step, float):
                    world.home.pass_time(step)
                    continue
                what, do = step
                if what is not None:
                    record.note("owner", {"does": what})
                do(world, room)
            orders[name] = record.messages
            world.home.pass_time(30)
        assert not world.wrongs(1.5) + world.left_over()
    return orders


def test_messages_pass_in_the_order_the_app_is_tested_with(tmp_path: Path) -> None:
    found = _lines(_record(tmp_path))
    if found != FIXTURE.read_text():
        print(found)
    assert found == FIXTURE.read_text()
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == SHA256
