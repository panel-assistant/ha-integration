"""The voice house with a third panel, dashboards that broadcast, and one wake word.

Two panels stand in the office and share a wake word, so Panel Assistant decides
which of them heard it best; a third stands in the study. Anybody can hold the
Broadcast button: on a phone, whose page sends its own microphone, or on a
panel's dashboard, where the panel's app does.
"""

from __future__ import annotations

import asyncio
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

from homeassistant.helpers import area_registry as ar

from custom_components.panel_assistant import broadcast, voice_stream
from custom_components.panel_assistant.best_heard import ERR_DUPLICATE_WAKE_UP
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from ..test_native import DESCRIPTORS, _observations
from .voice_world import (
    USER_ID,
    WAKE_WORD_COOLDOWN,
    WORDS,
    Clip,
    Link,
    Panel,
    Radio,
    Refused,
    Script,
    Turn,
    VoiceWorld,
)

__all__ = ["USER_ID", "BroadcastWorld", "Card", "Press", "Room"]

BELL_TAG = 3
MEDIA = [item for item in DESCRIPTORS if item["channel"] == broadcast.MEDIA_CHANNEL]
FRAME = 0.1
# What Panel Assistant cuts from the two ends of what is said.
TRIMMED = broadcast.TRIM_START + broadcast.TRIM_END
# The rooms may play on for this long after the last word, or after a sender left.
PLAYS_OUT = 3.2
# So long one panel that cannot reserve its speaker holds up the rest.
JAMMED = 5.0
# The card gives up on a result after this long.
CARD_WAITS = 15.0


@dataclass
class Press:
    """The Broadcast button, held once."""

    clip: Clip  # what is said, as every room would hear it
    card: Card = field(repr=False)
    rooms: list[Room] = field(repr=False)
    asked: list[str]
    holds: float
    speaks: bool
    at: float
    touched: dict[str, int]
    # The rooms that nothing else kept from playing it as it began.
    free: set[str]
    offline: set[str]
    muted: set[str]
    plays_out: float
    run_id: int = 0
    spoken: float = 0.0
    refused: str | None = None
    result: dict[str, Any] | None = None
    results: int = 0
    over_at: float | None = None  # the finger lifted, or the sound ended
    done_at: float | None = None  # the card knows how it ended
    left: bool = False  # the page or its connection went away meanwhile
    microphone: bool = False  # the panel's own is open for it
    broke: bool = False  # the panel that listens lost its connection
    # The rooms where something else happened before its result came.
    disturbed: set[str] = field(default_factory=set)


class Card:
    """A dashboard with the Broadcast card, on a connection of its own."""

    def __init__(self, world: BroadcastWorld, name: str, source: Room | None) -> None:
        self.world = world
        self.name = name
        self.source = source
        self.latency = 0.02
        self.link: Link | None = None
        self.press: Press | None = None

    def told(self, _link: Link, _event: dict[str, Any]) -> None:
        """Only a press is told anything, and it listens for itself."""

    def connect(self) -> None:
        if self.link is None:
            self.link = Link(self, self.latency)  # type: ignore[arg-type]

    def leave(self, noticed_in: float = 0) -> None:
        """The page is closed, or its connection breaks."""
        link, self.link = self.link, None
        if self.press is not None:
            self.press.left = True
        if link is not None:
            link.lose(noticed_in)

    def give_up(self, press: Press) -> None:
        """The panel did not open its microphone: the card says so and forgets it."""
        press.left = True
        if self.link is not None and self.press is press:
            self.link.send("unsubscribe_events", subscription=press.run_id)
            self.link.runs[press.run_id].put_nowait({"kind": "lost"})

    def hold(self, press: Press) -> None:
        self.press = press
        work = self._hold(press)
        task = asyncio.get_running_loop().create_task(work)
        self.world.tasks.add(task)

        def done(task: asyncio.Task[None]) -> None:
            self.world.tasks.discard(task)
            press.done_at = self.world.now
            press.over_at = press.over_at or self.world.now
            if self.press is press:
                self.press = None
            if not task.cancelled() and (error := task.exception()) is not None:
                self.world.broken.append(f"{self.name}: {error!r}")

        task.add_done_callback(done)

    async def _hold(self, press: Press) -> None:
        link = self.link
        assert link is not None
        events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        lifts = asyncio.get_running_loop().time() + press.holds
        source = {} if self.source is None else {"source": self.source.entry_id}
        press.run_id, answer = link.send("broadcast/start", rooms=press.asked, **source)
        link.runs[press.run_id] = events
        link.events[press.run_id] = []
        try:
            await answer
        except Refused as err:
            press.refused = str(err)
            return
        ready = await events.get()
        speaking = None
        if ready["kind"] == "ready":
            speaking = asyncio.create_task(
                self._speak(press, link, ready["handler"], lifts)
                if self.source is None
                else self.source.speak(press, lifts)
            )
        try:
            async with asyncio.timeout_at(lifts + CARD_WAITS):
                while True:
                    event = ready if ready["kind"] != "ready" else await events.get()
                    if event["kind"] == "end":
                        press.result = event
                        press.results += 1
                        press.disturbed = {
                            room.name
                            for room in press.rooms
                            if room.touched != press.touched[room.name]
                        }
                    if event["kind"] in ("end", "lost"):
                        return
        except TimeoutError:
            link.send("unsubscribe_events", subscription=press.run_id)
        finally:
            if speaking is not None:
                speaking.cancel()

    async def _speak(
        self, press: Press, link: Link, handler: int, lifts: float
    ) -> None:
        """The page's own microphone, which takes a moment to open."""
        await self.world.speak(press, link, handler, lifts)


class Room(Panel):
    """A panel that can play a broadcast, and whose dashboard can send one."""

    world: BroadcastWorld

    def __init__(self, world: BroadcastWorld, index: int, name: str) -> None:
        super().__init__(world, index, name)
        self.word = WORDS[0]
        self.features = [*self.features, "wake_claim_v1"]
        self.channels = MEDIA
        self.observations = _observations(MEDIA)
        self.shares = False  # another panel in its room has its wake word
        self.level = 0.5  # how well it hears the person who speaks now
        self.press: Press | None = None  # its own Talk button's
        self.card = Card(world, f"{name}'s dashboard", self)

    @property
    def radios(self) -> list[Radio]:
        return self.world.radios if self.world.area_of(self) == self.world.area else []

    @property
    def announcing(self) -> bool:
        return super().announcing or any(
            press.done_at is None and self in press.rooms
            for press in self.world.presses
        )

    @property
    def listens(self) -> bool:
        return super().listens and self.press is None  # its microphone is taken

    def claim(self) -> dict[str, Any]:
        if not self.shares:
            return {}
        return {"wake_claim": {"level": self.level, "score": 0.98}}

    def forget(self) -> None:
        super().forget()
        self.shares = False
        self.press = None

    def lose_link(self, noticed_in: float = 0) -> None:
        super().lose_link(noticed_in)
        self.shares = False
        if self.press is not None:
            self.press.microphone = False
            self.press.broke = True

    def told(self, link: Link, event: dict[str, Any]) -> None:
        if link is self.link and event["kind"] == "command":
            link.send(
                "command_result", command_id=event["command_id"], outcome="applied"
            )
            if event["value"].get("stream"):
                self.spawn(self._broadcast(link, event["value"]["stream_id"]))
        elif link is self.link and event["kind"] == "voice_shared_wake_words":
            self.shares = bool(event["wake_words"])
        else:
            if event["kind"] == "voice_announce" and self.turn is not None:
                self.turn.clean = False
            super().told(link, event)

    async def _broadcast(self, link: Link, stream: str) -> None:
        """Play a broadcast, in place of whatever the panel was doing."""
        if not await self._take_over(stream):
            self._withdraw(link, stream)
            return
        self.start(self._play_stream(link, stream))

    async def speak(self, press: Press, lifts: float) -> None:
        """The app opens the microphone, once the card's start was taken."""
        link = self.link
        if link is None or not link.token or self.run is not None:
            press.over_at = self.world.now
            press.card.give_up(press)
            return
        self.press = press
        run_id, answer = link.send("broadcast_audio")
        link.runs[run_id] = asyncio.Queue()
        link.events[run_id] = []
        press.microphone = True
        handler = None
        waits: set[asyncio.Future[Any]] = set()
        try:
            async with asyncio.timeout_at(lifts):
                handler = (await answer)["handler_id"]
            closing = asyncio.ensure_future(link.runs[run_id].get())
            talking = asyncio.ensure_future(
                self.world.speak(press, link, handler, lifts)
            )
            waits = {closing, talking}
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        except Refused:
            press.card.give_up(press)
        except TimeoutError:
            # Let go before Panel Assistant took it: none of it leaves the panel.
            link.send("unsubscribe_events", subscription=run_id)
            press.card.give_up(press)
        finally:
            for wait in waits:
                wait.cancel()
            if handler is not None and press.over_at is None:
                link.audio(handler, b"")
            press.microphone = False
            press.over_at = press.over_at or self.world.now
            self.press = None


@dataclass
class Wake:
    """One wake word that a person said, and the turns it began."""

    at: float
    turns: list[Turn] = field(default_factory=list)
    levels: dict[int, float] = field(default_factory=dict)  # by turn
    fair: bool = False  # no panel was busy or ringing


class BroadcastWorld(VoiceWorld):
    """The house with three panels, two phones and everything said to them."""

    panels: list[Room]  # type: ignore[assignment]

    def __init__(self, config_dir: Path) -> None:
        super().__init__(config_dir, ("Attic", "Porch", "Study"))

    def __post_init__(self) -> None:
        super().__post_init__()
        self.presses: list[Press] = []
        self.wakes: list[Wake] = []
        self.tasks: set[asyncio.Task[None]] = set()
        self.panels = [Room(self, i, name) for i, name in enumerate(self.names)]  # type: ignore[assignment]
        self.phones = [Card(self, name, None) for name in ("Alex", "Sam")]
        self.clips[BELL_TAG] = Clip(BELL_TAG, len(broadcast.CHIME) / 2 / broadcast.RATE)
        self.study = ""
        self.tapping = False

    @property
    def cards(self) -> list[Card]:
        return [*self.phones, *(panel.card for panel in self.panels)]

    def __enter__(self) -> BroadcastWorld:
        bell = array("h", [BELL_TAG]) * (len(broadcast.CHIME) // 2)
        self._stack.enter_context(patch.object(broadcast, "CHIME", bell.tobytes()))
        super().__enter__()
        return self

    async def _add_house(self) -> None:
        await super()._add_house()
        self.study = ar.async_get(self.hass).async_create("Study").id

    def area_of(self, panel: Panel) -> str:
        return self.study if panel is self.panels[2] else self.area

    def restart(self, *, clean: bool, away: float) -> None:
        for card in self.cards:
            card.link = None
        super().restart(clean=clean, away=away)
        for press in self.presses:
            if press.done_at is None:
                press.left, press.done_at, press.microphone = True, self.now, False
                press.over_at = press.over_at or self.now
                press.card.press = None

    # What people do.

    def new_turn(
        self, panel: Panel, script: Script, link: Link, *, continued: bool
    ) -> Turn:
        turn = super().new_turn(panel, script, link, continued=continued)
        turn.tapped = self.tapping
        if turn.tapped:
            turn.ignored = False
        elif not continued:
            # All three have the same wake word: said twice within 2 s, anywhere,
            # it counts once, and panels in one room hear it together.
            if not self.wakes or self.now > self.wakes[-1].at + 1:
                self.wakes.append(Wake(self.now))
            self.wakes[-1].turns.append(turn)
            self.wakes[-1].levels[turn.number] = panel.level
            turn.ignored = len(self.wakes) > 1 and (
                self.now - self.wakes[-2].at < WAKE_WORD_COOLDOWN + 0.7
            )
        return turn

    def say_the_wake_word(self, script: Script, levels: Sequence[float]) -> None:
        """Both panels in the office hear it, each as well as its place allows."""

        fair = all(panel.free for panel in self.panels[:2])

        def heard() -> None:
            for panel, level in zip(self.panels[:2], levels, strict=True):
                # A panel in a turn, or playing, does not listen for the word.
                if panel.run is None:
                    panel.level = level
                    panel.begin(script)

        begun = len(self.wakes)
        self.call(heard)
        for wake in self.wakes[begun:]:
            wake.fair = fair

    def press(
        self, card: Card, rooms: list[Room], holds: float, *, speaks: bool
    ) -> Press | None:
        if card.press is not None:
            return None  # the button shows how the last one went first
        self.call(card.connect)
        asked = [room.entry_id for room in rooms]
        # A panel never plays what is said at it.
        rooms = [room for room in rooms if room is not card.source]
        press = Press(
            self.new_clip(0),
            card,
            rooms,
            asked,
            holds,
            speaks,
            self.now,
            {},
            {room.name for room in rooms if room.quiet and room.speaker_works},
            {room.name for room in rooms if not self._can_play(room)},
            {room.name for room in rooms if room.muted},
            PLAYS_OUT + (0 if all(room.speaker_works for room in rooms) else JAMMED),
        )
        for room in rooms:
            room.touched += 1
            press.touched[room.name] = room.touched
        if card.source is not None:
            card.source.touched += 1
        self.presses.append(press)
        self.call(lambda: card.hold(press))
        return press

    def _can_play(self, room: Room) -> bool:
        return room.link is not None and room.player_ready

    async def speak(self, press: Press, link: Link, handler: int, lifts: float) -> None:
        """Send what one microphone hears until the finger lifts."""
        loop = asyncio.get_running_loop()
        samples = round(broadcast.RATE * FRAME)
        frame = (
            array("h", [press.clip.tag if press.speaks else 0]) * samples
        ).tobytes()
        while loop.time() < lifts and link.open:
            link.audio(handler, frame)
            press.spoken += FRAME if press.speaks else 0
            await asyncio.sleep(FRAME)
        press.over_at = self.now
        link.audio(handler, b"")

    # What must hold.

    def wrongs(self, grace: float) -> list[str]:
        found = super().wrongs(grace)
        for press in self.presses:
            what = f"the broadcast of {press.at:.1f} s"
            plays_out = press.plays_out
            if any(room.touched != press.touched[room.name] for room in press.rooms):
                plays_out = PLAYS_OUT + JAMMED  # it may have broken meanwhile
            for panel in self.panels:
                heard = [s for s in panel.sounds if s.tag == press.clip.tag]
                if heard and panel not in press.rooms:
                    found.append(f"{panel.name} played {what}, meant for others")
                late = press.over_at is not None and [
                    s for s in heard if s.end > press.over_at + plays_out
                ]
                if late:
                    found.append(
                        f"{panel.name} played {what} until {late[0].end:.1f} s"
                    )
            if press.results > 1:
                found.append(f"{what} had {press.results} results")
            if (
                press.microphone
                and press.over_at is not None
                and self.now > press.over_at + 1
            ):
                found.append(f"the microphone stayed open after {what}")
            if press.result is not None:
                rooms = press.result["rooms"]
                if set(rooms) != {room.entry_id for room in press.rooms}:
                    found.append(f"{what} reported {rooms}")
                for room in press.rooms:
                    said = rooms.get(room.entry_id)
                    heard_for = self.heard(room, press.clip.tag)
                    whole = press.spoken - TRIMMED
                    # "Played" that no panel confirmed shows as "Sent" on the card,
                    # which is true unless Home Assistant itself told the panel that
                    # another sound cut it short. A panel cut in its last half
                    # second may still confirm.
                    least = whole - 0.5
                    if not press.broke:
                        least = max(least, min(0.1, whole - 0.1))
                    cut = any(
                        s.tag == press.clip.tag
                        and voice_stream.OUTCOME_PREEMPTED
                        in room.ends.get(s.stream or "", [])
                        for s in room.sounds
                    )
                    if (
                        said == "muted"
                        or room.entry_id in press.result["heard"]
                        or (said == "played" and cut)
                    ) and heard_for < least:
                        found.append(
                            f"{what} says {said} for {room.name}, which heard"
                            f" {heard_for:.1f} s of {whole:.1f} s"
                        )
                    if said in ("unheard", "offline") and heard_for:
                        found.append(
                            f"{what} says {said} for {room.name}, which heard it"
                        )
            elif press.done_at is not None and not press.left and press.refused is None:
                found.append(f"{what} never had a result")
        for wake in self.wakes:
            answered = [turn for turn in wake.turns if self._answered(turn)]
            if len(answered) > 1:
                found.append(f"both panels answered the wake word of {wake.at:.1f} s")
        return found

    def _answered(self, turn: Turn) -> bool:
        kinds = [event["kind"] for event in turn.link.events.get(turn.run_id, [])]
        return "listen_end" in kinds or "play" in kinds

    def missing(self) -> list[str]:
        found = []
        for wake in self.wakes:
            gave_way = [t for t in wake.turns if t.error == ERR_DUPLICATE_WAKE_UP]
            # Whether a word said again after about 2 s counts is a matter of luck.
            sure = not wake.turns[0].ignored
            if sure and len(gave_way) == len(wake.turns):
                found.append(f"nobody answered the wake word of {wake.at:.1f} s")
            if (
                sure
                and wake.fair
                and all(turn.clean and turn.at == wake.at for turn in wake.turns)
            ):
                best = max(wake.turns, key=lambda turn: wake.levels[turn.number])
                found.extend(
                    f"{turn.panel.name} answered at {wake.at:.1f} s, heard less well"
                    for turn in wake.turns
                    if turn is not best and turn not in gave_way
                )
            for turn in gave_way:
                turn.ignored = True
        found.extend(super().missing())
        for press in self.presses:
            if press.left or press.refused is not None or press.result is None:
                continue
            what = f"the broadcast of {press.at:.1f} s"
            results = press.result["rooms"]
            unheard = press.spoken < broadcast.MIN_SPEECH
            for room in press.rooms:
                said = results[room.entry_id]
                if unheard and said not in ("unheard", "offline"):
                    found.append(
                        f"{what} had no words, and says {said} for {room.name}"
                    )
                if room.name not in press.free - press.offline - press.disturbed:
                    continue
                want = (
                    "unheard"
                    if unheard
                    else "muted"
                    if room.name in press.muted
                    else "played"
                )
                if said != want:
                    found.append(f"{what} says {said} for {room.name}, not {want}")
                heard = self.heard(room, press.clip.tag)
                whole = 0 if unheard else press.spoken - TRIMMED
                # A connection that breaks takes the last words with it.
                short = 0.5 if press.broke else 0.15
                if not whole - short <= heard <= whole + 0.15:
                    found.append(
                        f"{room.name} heard {heard:.1f} s of {what}, not {whole:.1f} s"
                    )
        return found

    def left_over(self) -> list[str]:
        found = super().left_over()
        for panel in self.panels:
            session = async_get_sessions(self.hass).get(panel.entry_id)
            if session is not None and session.broadcast_start is not None:
                found.append(f"{panel.name} still waits for its microphone")
        found.extend(
            f"{card.name}'s button is still held" for card in self.cards if card.press
        )
        found.extend(
            f"{card.name} still has an open audio channel"
            for card in self.cards
            if card.link is not None and any(card.link.connection.binary_handlers)
        )
        return found
