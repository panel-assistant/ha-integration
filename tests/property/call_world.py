"""The house with three panels, whose people also call one another.

The Broadcast card at either end holds a call: on a phone, or on a panel's own
dashboard. The sound itself goes past Panel Assistant, so what is played here is
who rings, who talks, and what each end is told.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback

from custom_components.panel_assistant import broadcast, calls
from custom_components.panel_assistant.const import DOMAIN

from ..test_native import DESCRIPTORS, _observations
from .broadcast_world import BroadcastWorld, Card, Press, Room
from .voice_world import TIMER_TAG, USER_ID, Link, Refused

CHANNELS = [
    item
    for item in DESCRIPTORS
    if item["channel"] in ("camera_enabled", "intercom", broadcast.MEDIA_CHANNEL)
]
# The owner's limit on a ring, and what the two connections add to it.
RINGS = 30
ON_THE_WAY = 1.0


@dataclass
class End:
    """One end of a call: a card that holds it open."""

    card: Card
    link: Link
    run_id: int
    at: float  # when Call or Answer was pressed
    # Whether nothing kept the panel from it, and its count then.
    sure: bool
    touched: int
    began: float | None = None  # it was told that somebody is there
    refused: str | None = None
    # It hung up, was told that the call is over, or Home Assistant noticed that
    # its connection is gone.
    over_at: float | None = None
    told: int = 0  # how often it was told so
    left: bool = False  # it hung up, or its page or connection went away

    @property
    def undisturbed(self) -> bool:
        """Whether its panel was free for it, and nothing else happened there."""
        room = self.card.source
        return self.sure and (room is None or room.touched == self.touched)


@dataclass
class HouseCall:
    """One press on Call."""

    caller: End
    rooms: list[CallRoom]
    answers: list[End] = field(default_factory=list)  # presses on Answer
    results: dict[str, str] | None = None
    answered: str | None = None  # the room the caller was told of

    @property
    def at(self) -> float:
        return self.caller.at

    @property
    def talks(self) -> list[End]:
        """The panels that were let in."""
        return [end for end in self.answers if end.began is not None]

    @property
    def over_at(self) -> float | None:
        """When the first end that could end it was over, or it rang for too long."""
        ends = [e.over_at for e in (self.caller, *self.talks) if e.over_at is not None]
        if not self.talks and self.answered is None:
            ends.append(self.at + RINGS + ON_THE_WAY)
        return min(ends, default=None)

    def goes_on(self, now: float) -> bool:
        return self.over_at is None or self.over_at > now

    def ring_in(self, room: CallRoom) -> Ringing | None:
        return next((ring for ring in room.rings if ring.call is self), None)


@dataclass
class Ringing:
    """The card of a call on a panel that was asked to show it."""

    id: str
    token: str
    call: HouseCall
    touched: int  # the panel's count as it came
    pressed: bool = False
    declined: bool = False


@dataclass
class Finished:
    """The last timer that finished at a panel."""

    at: float
    touched: int
    free: bool  # nothing else kept the panel from ringing


class CallRoom(Room):
    """A panel that can be called, and called from."""

    world: CallWorld

    def __init__(self, world: CallWorld, index: int, name: str) -> None:
        super().__init__(world, index, name)
        self.features = [*self.features, *("calls_v1", "talk_back_v1")]
        self.capabilities = ("notifications_v2", "notification_rich_v1")
        self.channels = CHANNELS
        self.observations = _observations(CHANNELS)
        self.rings: list[Ringing] = []
        self.finished: Finished | None = None

    @property
    def talk(self) -> tuple[HouseCall, End] | None:
        """The call it is in, as the caller or as the called, and its end of it."""
        now = self.world.now
        return next(
            (
                (call, end)
                for call, end in self.world.ends()
                if end.card is self.card
                and (end.over_at is None or end.over_at > now)
                and call.goes_on(now)
            ),
            None,
        )

    @property
    def ringing(self) -> Ringing | None:
        """The card on its screen, which goes when Home Assistant's list drops it."""
        return next((r for r in self.rings if r.id not in self.world.gone), None)

    @property
    def callable(self) -> bool:
        """Whether it can ring, and call, now."""
        return (
            self.link is not None
            and bool(self.link.token)
            and self.talk is None
            and self.ringing is None
            # Nor may the ring of another call be on its way.
            and not any(
                self in call.rooms and self.world.now < call.at + ON_THE_WAY
                for call in self.world.house_calls
            )
        )

    @property
    def free(self) -> bool:
        # A timer that finished in a call rings on the moment it is over.
        return super().free and self.talk is None

    @property
    def listens(self) -> bool:
        # The call has its microphone, from Answer on or once somebody answered.
        talk = self.talk
        return super().listens and (
            talk is None or (talk[1] is talk[0].caller and talk[1].began is None)
        )

    def timer_finishes(self) -> None:
        super().timer_finishes()
        self.finished = Finished(self.world.now, self.touched, super().free)

    def forget(self) -> None:
        super().forget()
        self.finished = None
        for ring in self.rings:
            self.world.gone.setdefault(ring.id, self.world.now)

    def silence(self) -> None:
        """Whatever the panel says or hears makes way for the call."""
        self.touched += 1
        self.stop()

    def told(self, link: Link, event: dict[str, Any]) -> None:
        if link is self.link and event["kind"] == "notification":
            self._ring(event["notification"])
            link.send(
                "command_result", command_id=event["command_id"], outcome="applied"
            )
        else:
            super().told(link, event)

    def _ring(self, shown: dict[str, Any]) -> None:
        if shown["id"] in self.world.gone:
            return  # it was over before it could ring here
        talk, now = self.talk, self.world.now
        # One that calls just as somebody calls it rings: neither knew of the other.
        crossed = (
            talk is not None
            and talk[1] is talk[0].caller
            and now < talk[1].at + 2 * self.latency + 0.1
        )
        if (talk is not None and not crossed) or self.ringing is not None:
            self.world.broken.append(f"{self.name} was rung in a call at {now:.1f} s")
        if (call := self.world.call_of(shown["call"])) is None:
            self.world.broken.append(f"{self.name} was rung for no call at {now:.1f} s")
        else:
            ring = Ringing(shown["id"], shown["call"], call, self.touched)
            self.rings.append(ring)


class CallWorld(BroadcastWorld):
    """The house, its phones, and every call between them."""

    panels: list[CallRoom]  # type: ignore[assignment]

    def __post_init__(self) -> None:
        super().__post_init__()
        self.house_calls: list[HouseCall] = []
        self.gone: dict[str, float] = {}  # when Home Assistant dropped a ring
        self.panels = [CallRoom(self, i, name) for i, name in enumerate(self.names)]

    def __init__(self, config_dir: Path) -> None:
        super().__init__(config_dir)

    async def _setup(self, hass: HomeAssistant) -> None:
        await super()._setup(hass)
        # A panel's account may control it, so may call from it.
        hass.auth._store._users[USER_ID].mock_policy({"entities": True})  # type: ignore[attr-defined]

        @callback
        def changed(kind: persistent_notification.UpdateType, which: Any) -> None:
            if kind is persistent_notification.UpdateType.REMOVED:
                for ring in which:
                    self.gone.setdefault(ring, self.now)

        persistent_notification.async_register_callback(hass, changed)

    def restart(self, *, clean: bool, away: float) -> None:
        for _call, end in self.ends():
            if end.over_at is None or end.over_at > self.now:
                end.left, end.over_at = True, self.now
        super().restart(clean=clean, away=away)

    def ends(self) -> Iterator[tuple[HouseCall, End]]:
        """Every end of every call, also one that was not let in."""
        for call in self.house_calls:
            for end in (call.caller, *call.answers):
                yield call, end

    def call_of(self, token: str) -> HouseCall | None:
        """The press on Call behind a ring, by Home Assistant's own record."""
        return next(
            (
                call
                for record in calls._calls(self.hass)
                if any(ring.token == token for ring in record.rings.values())
                for call in self.house_calls
                if call.caller.link.connection is record.connection
                and call.caller.run_id == record.msg_id
            ),
            None,
        )

    # What people do.

    def _hold(
        self, end: End, answer: asyncio.Future[Any], tell: Callable[..., None]
    ) -> None:
        """Listen at one end until it is over there."""
        events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        end.link.runs[end.run_id] = events
        end.link.events[end.run_id] = []

        async def listen() -> None:
            try:
                await answer
                event: dict[str, Any] = {"kind": "taken"}
                while event["kind"] != "lost":
                    if event["kind"] == "end":
                        end.told += 1
                        end.over_at = end.over_at or self.now
                    tell(event)
                    # Listen on a little after the end: it must be the last word.
                    async with asyncio.timeout(5 if end.told else None):
                        event = await events.get()
            except TimeoutError:
                return
            except Refused as err:
                if end.link.open:
                    end.refused, end.over_at = str(err), end.over_at or self.now
                    tell({"kind": "refused"})
                    return
            if end.over_at is None:
                end.left, end.over_at = True, end.link.gone_at

        def done(task: asyncio.Task[None]) -> None:
            self.tasks.discard(task)
            if not task.cancelled() and (error := task.exception()) is not None:
                self.broken.append(f"{end.card.name}: {error!r}")

        task = asyncio.get_running_loop().create_task(listen())
        self.tasks.add(task)
        task.add_done_callback(done)

    def press(
        self, card: Card, rooms: list[Any], holds: float, *, speaks: bool
    ) -> Press | None:
        if any(end.card is card and end.over_at is None for _call, end in self.ends()):
            return None  # one conversation at a time
        return super().press(card, rooms, holds, speaks=speaks)

    def place(self, card: Card, rooms: list[CallRoom]) -> HouseCall | None:
        """Press Call for the chosen rooms."""
        if card.press is not None or any(
            call.caller.card is card and call.caller.over_at is None
            for call in self.house_calls
        ):
            return None  # its button says Hang up
        placed: HouseCall = self.call(lambda: self._place(card, rooms))
        return placed

    def _place(self, card: Card, chosen: list[CallRoom]) -> HouseCall:
        card.connect()
        assert card.link is not None
        room = card.source
        assert room is None or isinstance(room, CallRoom)
        during = None if room is None else room.talk
        rooms = [other for other in chosen if other is not room]
        ready = {other.name: other.touched for other in rooms if other.callable}
        sure = room is None or room.callable
        run_id, answer = card.link.send(
            "call/start",
            rooms=[other.entry_id for other in chosen],
            **({} if room is None else {"source": room.entry_id}),
        )
        touched = 0 if room is None else room.touched
        end = End(card, card.link, run_id, self.now, sure, touched)
        call = HouseCall(end, rooms)

        def tell(event: dict[str, Any]) -> None:
            if event["kind"] == "taken":
                if during is not None and during[0].goes_on(self.now):
                    self.broken.append(f"{card.name} called at {call.at:.1f} s, busy")
            elif event["kind"] == "refused":
                if end.undisturbed:
                    self.broken.append(
                        f"{card.name} could not call at {call.at:.1f} s: {end.refused}"
                    )
            elif event["kind"] == "answered":
                call.answered, end.began = event["room"], self.now
                if room is not None:
                    room.silence()
            elif event["kind"] == "end":
                call.results = event["rooms"]

        def rung() -> None:
            if call.answers or not call.goes_on(self.now):
                return
            self.broken.extend(
                f"the call of {call.at:.1f} s never rang at {other.name}"
                for other in rooms
                if ready.get(other.name) == other.touched
                and call.ring_in(other) is None
            )

        self._hold(end, answer, tell)
        self.house_calls.append(call)
        asyncio.get_running_loop().call_later(ON_THE_WAY, rung)
        return call

    def answer_call(self, room: CallRoom) -> None:
        """Press Answer on the card that rings, once."""
        ring = room.ringing
        # Its microphone may be open for a broadcast.
        if ring is not None and not ring.pressed and room.press is None:
            ring.pressed = True
            self.call(lambda: self._answer(room, ring))

    def _answer(self, room: CallRoom, ring: Ringing) -> None:
        room.silence()
        room.card.connect()
        link, call = room.card.link, ring.call
        assert link is not None
        # Home Assistant refuses it while the app connects again: the card stays,
        # and Answer can be pressed once more.
        sure = room.link is not None and bool(room.link.token)
        run_id, answer = link.send("call/answer", call=ring.token)
        end = End(room.card, link, run_id, self.now, sure, room.touched)

        def tell(event: dict[str, Any]) -> None:
            if event["kind"] == "talking":
                end.began = self.now
            elif event["kind"] == "refused" and (
                end.undisturbed
                and call.goes_on(self.now)
                and not call.talks
                and call.answered is None
            ):
                self.broken.append(
                    f"{room.name} answered at {end.at:.1f} s, and was not let in:"
                    f" {end.refused}"
                )

        self._hold(end, answer, tell)
        call.answers.append(end)

    def decline(self, room: CallRoom) -> None:
        """Swipe the ringing card away."""
        if (ring := room.ringing) is not None and not ring.pressed:
            ring.declined = True
            self.call(lambda: persistent_notification.async_dismiss(self.hass, ring.id))

    def hang_up(self, card: Card) -> None:
        for _call, end in self.ends():
            if end.card is card and end.over_at is None:
                end.over_at, end.left = self.now, True
                unsubscribe = partial(end.link.send, "unsubscribe_events")
                self.call(partial(unsubscribe, subscription=end.run_id))

    # What must hold.

    def wrongs(self, grace: float) -> list[str]:
        found = super().wrongs(grace)
        for call in self.house_calls:
            what = f"the call of {call.at:.1f} s"
            ends, over = [call.caller, *call.talks], call.over_at
            if len(call.talks) > 1:
                found.append(f"{what} was answered in {len(call.talks)} rooms")
            if over is not None and self.now > over + grace:
                found.extend(
                    f"{end.card.name} is still in {what}, over since {over:.1f} s"
                    for end in ends
                    if end.over_at is None
                )
            found.extend(
                f"{end.card.name} was told {end.told} times that {what} is over"
                for end in ends
                if end.told > 1
            )
            if (
                call.talks
                and not call.goes_on(self.now)
                and not any(end.left for end in ends)
            ):
                found.append(f"{what} ended, though nobody hung up")
            for room in call.rooms:
                if (ring := call.ring_in(room)) is not None:
                    found.extend(self._wrong_ring(call, room, ring, grace))
            if call.results is not None:
                found.extend(self._wrong_results(call, call.results))
        for room in self.panels:
            found.extend(self._wrong_timers(room, grace))
        return found

    def _wrong_ring(
        self, call: HouseCall, room: CallRoom, ring: Ringing, grace: float
    ) -> Iterator[str]:
        """The chosen panels ring until one answers, or until nobody waits."""
        what = f"the call of {call.at:.1f} s"
        ends = (call.caller, *call.talks)
        stops = [end.began for end in ends if end.began is not None]
        if call.over_at is not None:
            stops.append(call.over_at)
        if (gone := self.gone.get(ring.id)) is None:
            if stops and self.now > min(stops) + grace:
                yield f"{room.name} still rings for {what}, over at {min(stops):.1f} s"
            return
        # Only a press on Answer, or the caller, may stop it sooner than its limit.
        stops = [end.at for end in call.answers if end.refused is None]
        if call.caller.left and call.caller.over_at is not None:
            stops.append(call.caller.over_at)
        if (
            not ring.declined
            and gone < call.at + RINGS - 0.1
            and self.now > gone + ON_THE_WAY
            and min(stops, default=1e12) > gone + ON_THE_WAY
            # Its connection may have broken before it could say that it rings.
            and room.touched == ring.touched
        ):
            yield f"{room.name} stopped ringing for {what} at {gone:.1f} s"

    def _wrong_results(self, call: HouseCall, results: dict[str, str]) -> Iterator[str]:
        what = f"the call of {call.at:.1f} s"
        if set(results) != {room.entry_id for room in call.rooms}:
            yield f"{what} reported {results}"
            return
        if calls.ROOM_RINGING in results.values():
            yield f"{what} is over, and says that a room still rings"
        said = [room for room, how in results.items() if how == calls.ROOM_ANSWERED]
        if said != ([] if call.answered is None else [call.answered]):
            yield f"{what} says {said} answered, not {call.answered}"
        for room in call.rooms:
            ring, how = call.ring_in(room), results[room.entry_id]
            declined = ring is not None and ring.declined
            if declined != (how == calls.ROOM_DECLINED):
                yield f"{what} says {how} for {room.name}, declined: {declined}"

    def _wrong_timers(self, room: CallRoom, grace: float) -> Iterator[str]:
        """One that finishes in a call sounds once in it, and rings on after it."""
        rings = [s.start for s in room.sounds if s.tag == TIMER_TAG]
        dues = [due for _, due in room.timers_set]
        # The last one, if nothing else happened to the panel since. A connection
        # that breaks counts as such: the panel never rings on after it, which is a
        # known fault (see the funnel).
        last = room.finished
        if last is not None and not (last.free and last.touched == room.touched):
            last = None
        for call in self.house_calls:
            ends = (call.caller, *call.talks[:1])
            if not call.talks or not any(end.card is room.card for end in ends):
                continue
            # Both ends talk from the moment one panel was let in.
            began, over = call.talks[0].began, min(call.over_at or 1e12, self.now)
            assert began is not None
            inside = [at for at in rings if began + grace < at < over]
            # One that waited for a turn or a broadcast, and that nobody has heard
            # yet, rings in the call as if it finished there. Its own first round
            # takes a moment to prepare; one that starts sooner is an older timer's.
            since = max([d for d in dues if d < began - 0.5], default=0)
            if any(since + 0.2 <= at < began for at in rings):
                since = began - 0.5
            due = [d for d in dues if since <= d < over]
            if len(inside) > len(due):
                yield (
                    f"{room.name}'s timers rang {len(inside)} times into the call of"
                    f" {began:.1f} s, and {len(due)} finished in it"
                )
            # Whoever answered heard it ring; one more round may be on its way.
            until = min([d for d in dues if d >= since], default=1e12)
            again = [at for at in rings if max(over, began + grace) < at < until]
            if again:
                yield (
                    f"{room.name} rang again at {again[0]:.1f} s for a timer that the"
                    f" call of {began:.1f} s had answered"
                )
            waited = last is not None and began < last.at < over < self.now - 9
            if waited and max(rings, default=0) < over:
                yield (
                    f"{room.name} rang no more once the call of {began:.1f} s was over"
                )

    def left_over(self) -> list[str]:
        found = super().left_over()
        found.extend(
            f"a call is still kept: {call.rooms}"
            for call in self.hass.data[DOMAIN].get(calls.DATA_CALLS, ())
        )
        found.extend(
            f"{room.name} still shows a ringing card"
            for room in self.panels
            if room.ringing is not None
        )
        found.extend(
            f"{end.card.name} is still in the call of {call.at:.1f} s"
            for call, end in self.ends()
            if end.over_at is None
        )
        return found
