"""Home Assistant's voice timers, set at a panel and rung on it."""

import asyncio
import contextlib
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType
from homeassistant.components.assist_satellite import AssistSatelliteAnnouncement
from homeassistant.components.assist_satellite.const import DATA_COMPONENT
from homeassistant.components.intent.timers import (
    TimerEventType,
    TimersNotSupportedError,
    async_register_timer_handler,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import assist_satellite, best_heard
from custom_components.panel_assistant.const import DOMAIN

from .test_best_heard import AddPanel, add_panel  # noqa: F401  (fixture)
from .test_broadcast import Sender
from .test_calls import CALLS, CHANNELS, OFFERS, Caller, _hang_up
from .test_transport import OTHER_DID, WsClientFactory, _receive, _send
from .test_transport_commands import _report, _result
from .test_voice import (  # noqa: F401  (fixtures)
    FakePipeline,
    Panel,
    _configuration,
    _connect,
    _hello,
    _ready,
    _run,
    _satellite,
    _turn_events,
    entry,
    pipeline,
)
from .test_voice_stream import (  # noqa: F401  (fixtures)
    CLIPS,
    LINGERING,
    Speaker,
    Wire,
    _clip,
    _ClipView,
    _fetched,
    _native_voice_panel,
    _pcm,
    _second_entry,
    _stream_command,
    _until,
    _voice_panel,
    _whole,
    base,
    wires,
)


def _device(hass: HomeAssistant, entity_id: str) -> str:
    device_id = er.async_get(hass).async_get(entity_id).device_id
    assert device_id is not None
    return device_id


async def _timer(
    hass: HomeAssistant, device_id: str, name: str | None = None, seconds: int = 1
) -> None:
    slots: dict[str, Any] = {"seconds": {"value": seconds}}
    if name is not None:
        slots["name"] = {"value": name}
    await intent.async_handle(
        hass, "test", intent.INTENT_START_TIMER, slots, device_id=device_id
    )


async def _announcement(panel: Panel, seconds: float = 5) -> dict[str, Any]:
    async with asyncio.timeout(seconds):
        message = await panel.receive()
    assert message["id"] == panel.subscription, message
    event = message["event"]
    assert event["kind"] == "voice_announce", event
    return event


async def _next_ring(panel: Panel) -> dict[str, Any]:
    """The next announcement, past anything else the panel is sent."""
    async with asyncio.timeout(5):
        while (event := (await panel.receive()).get("event") or {}).get(
            "kind"
        ) != "voice_announce":
            pass
    return event


async def _nothing_announced(panel: Panel) -> list[dict[str, Any]]:
    """Return the events sent so far, asserting none rings the panel.

    The connection keeps order, so everything sent before the pong arrives first.
    """
    await panel.client.send_json_auto_id({"type": "ping"})
    events: list[dict[str, Any]] = []
    async with asyncio.timeout(5):
        while (message := await panel.receive())["type"] != "pong":
            events.append(message.get("event") or {})
    assert all(event.get("kind") != "voice_announce" for event in events), events
    return events


async def _played(
    panel: Panel, event: dict[str, Any], outcome: str | None = None
) -> None:
    message = {
        "type": "panel_assistant/voice_played",
        "session": panel.token,
        "announce_id": event["announce_id"],
    }
    if outcome is not None:
        message["outcome"] = outcome
    played = await panel.send(message)
    assert played["success"], played


@pytest.fixture(autouse=True)
def _no_ring_pause() -> Any:
    satellite = "custom_components.panel_assistant.assist_satellite"
    with (
        patch(f"{satellite}.RING_PAUSE", 0.1),
        patch(f"{satellite}.FOLLOW_UP_LIMIT", 0),
    ):
        yield


async def test_a_timer_set_at_the_panel_rings_it_when_it_finishes(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))

    event = await _announcement(panel)
    assert event["url"].startswith("/panel_assistant/usb/timer_finished.flac")
    assert event["preannounce_url"] is None
    assert event["listen_after"] is False
    await _played(panel, event, outcome="stopped")
    # Past the pause before another ring.
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert hass.states.get(entity_id).state == "idle"


async def test_a_named_timer_rings_then_says_its_name(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    spoken: list[str] = []
    stream = SimpleNamespace(
        token="t", url="/api/tts_proxy/t.mp3", async_set_message=spoken.append
    )
    tts = "homeassistant.components.assist_satellite.entity.tts"
    with (
        patch(f"{tts}.async_resolve_engine", return_value="tts.test"),
        patch(f"{tts}.async_create_stream", return_value=stream),
        patch(f"{tts}.generate_media_source_id", return_value="media-source://t"),
    ):
        await _timer(hass, _device(hass, entity_id), name="pasta")
        event = await _announcement(panel)
    assert spoken == ["pasta"]
    assert event["message"] == "pasta"
    assert event["preannounce_url"].startswith(
        "/panel_assistant/usb/timer_finished.flac"
    )
    assert event["url"].startswith("/api/tts_proxy/t.mp3")
    await _played(panel, event, outcome="stopped")


async def test_a_cancelled_timer_does_not_ring(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    await _timer(hass, device_id)
    await intent.async_handle(
        hass, "test", intent.INTENT_CANCEL_TIMER, {}, device_id=device_id
    )
    # Well past when the one-second timer would have finished.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    # A ring would still be waiting for the panel to play it, once sent.
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(1):
            await hass.async_block_till_done()
    await _nothing_announced(panel)


async def test_a_panel_takes_timers_only_while_its_voice_assistant_is_on(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    await _timer(hass, device_id, seconds=60)
    # A reconfiguration that leaves voice on keeps the one registration.
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    await _timer(hass, device_id, seconds=60)

    assert (await panel.configure(enabled=False))["success"]
    await hass.async_block_till_done()
    with pytest.raises(TimersNotSupportedError):
        await _timer(hass, device_id, seconds=60)

    assert (await panel.configure(enabled=True))["success"]
    await hass.async_block_till_done()
    # The satellite was disabled while voice was off; Core adds it back by
    # reloading the entry, and the panel reconnects.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    await _timer(hass, device_id, seconds=60)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(TimersNotSupportedError):
        await _timer(hass, device_id, seconds=60)


async def test_a_ring_waiting_on_a_turn_is_dropped_when_voice_turns_off(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A ring first cancels the turn in progress; voice can go off meanwhile."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    started, cancelling, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow_to_cancel(hass: HomeAssistant, **kwargs: Any) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelling.set()
            await release.wait()
            raise

    events: list[dict[str, Any]] = []
    with patch(
        "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
        slow_to_cancel,
    ):
        await _run(panel, "hey_jarvis")
        async with asyncio.timeout(5):
            await started.wait()
        await _timer(hass, _device(hass, entity_id))
        # The one-second timer finishes.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
        async with asyncio.timeout(5):
            await cancelling.wait()
        await panel.client.send_json_auto_id(_configuration(panel.token, enabled=False))
        while (message := await panel.receive())["type"] != "result":
            events.append(message["event"])
        assert message["success"], message
        assert hass.states.get(entity_id) is None
        release.set()
        # A ring would still be waiting for the panel to play it, once sent.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(1):
                await hass.async_block_till_done()

    events.extend(await _nothing_announced(panel))
    assert all(event.get("kind") != "voice_announce" for event in events), events
    assert "The panel could not ring for timer" in caplog.text  # it gave up


async def test_a_finished_timer_rings_again_until_the_panel_stops_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))

    first = await _announcement(panel)
    await _played(panel, first)
    second = await _announcement(panel)
    # The same sound, its signature made afresh.
    assert second["url"].split("?")[0] == first["url"].split("?")[0]
    assert second["announce_id"] != first["announce_id"]
    await _played(panel, second, outcome="stopped")
    # Past the pause before another ring.
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert hass.states.get(entity_id).state == "idle"


async def test_a_ring_stops_after_its_time_is_up(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "voice"}
    )
    (ring,) = (key for key in flow["data_schema"].schema if key == "timer_ring_minutes")
    assert ring.default() == 15
    done = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"timer_ring_minutes": 2.0}
    )
    assert done["data"]["timer_ring_minutes"] == 2

    await _timer(hass, _device(hass, entity_id))
    first = await _announcement(panel)
    clock = hass.loop.time
    # The second ring ends just before the two minutes, the third just after.
    with patch.object(hass.loop, "time", lambda: clock() + 118):
        await _played(panel, first)
        second = await _announcement(panel)
    with patch.object(hass.loop, "time", lambda: clock() + 121):
        await _played(panel, second)
        await asyncio.sleep(0.3)
    await _nothing_announced(panel)


class _Line:
    """The panel under test and another, which call each other as their cards do."""

    def __init__(self, panel: Panel, entry_id: str, other: Panel, other_id: str):
        self.panel = panel
        self.ends = [(panel, entry_id), (other, other_id)]

    async def call(self, *, from_panel: bool = False) -> tuple[Panel, int]:
        """One panel calls and the other answers; return who can hang up, and how."""
        ends = self.ends if from_panel else self.ends[::-1]
        (calling, source), (called, room) = ends
        await Caller(calling.client).rings(room, source=source)
        event = (await called.receive())["event"]
        assert event["kind"] == "notification", event
        await called.send(_result(called.token, event["command_id"], "applied"))
        answer = {
            "type": f"{DOMAIN}/call/answer",
            "call": event["notification"]["call"],
        }
        answered = await called.send(answer)
        assert answered["success"], answered
        assert (await called.receive())["event"]["kind"] == "talking"
        for kind in ("ringing", "answered"):
            assert (await calling.receive())["event"]["kind"] == kind
        return called, answered["id"]

    async def hang_up(self, held: tuple[Panel, int]) -> None:
        """The panel that answered hangs up, and the other is told."""
        called, subscription = held
        await _hang_up(called.client, subscription)
        (calling,) = (panel for panel, _ in self.ends if panel is not called)
        assert (await calling.receive())["event"]["kind"] == "end"


@pytest.fixture
async def line(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
    entry: MockConfigEntry,  # noqa: F811
) -> _Line:
    """The panel, its voice assistant on, and another; both can call."""
    hass_read_only_user.mock_policy({"entities": True})
    other = await _second_entry(hass, hass_read_only_user.id)
    ends = []
    for did, capabilities in (({}, ["events", "voice"]), ({"did": OTHER_DID}, [])):
        client = await hass_ws_client(hass, hass_read_only_access_token)
        offers = {"channels": CHANNELS, "features": CALLS}
        await client.send_json_auto_id(_hello([*OFFERS, *capabilities]) | offers | did)
        panel = Panel(client, await _receive(client))
        for sync in ("full_begin", "full_end"):
            assert (await _send(client, _report(panel.token, sync, [])))["success"]
        ends.append(panel)
    assert (await ends[0].configure())["success"]
    await hass.async_block_till_done()
    return _Line(ends[0], entry.entry_id, ends[1], other.entry_id)


async def test_a_timer_that_finishes_in_a_call_rings_once_and_goes_on_after_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
) -> None:
    panel = line.panel
    # Six rings' worth, which the call outlasts.
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "timer_ring_minutes": 0.01}
    )
    held = await line.call()
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    await _played(panel, await _announcement(panel))
    await asyncio.sleep(1)
    await _nothing_announced(panel)
    await line.hang_up(held)
    await _played(panel, await _announcement(panel))
    await _played(panel, await _announcement(panel), outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


@pytest.mark.parametrize("from_panel", [False, True], ids=["answers", "calls"])
async def test_taking_a_call_at_the_panel_answers_a_ringing_timer(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    from_panel: bool,
) -> None:
    panel = line.panel
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    ringing = await _announcement(panel)
    held = await line.call(from_panel=from_panel)
    await _played(panel, ringing)
    await asyncio.sleep(0.3)
    await line.hang_up(held)
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


@pytest.mark.parametrize("in_a_call", [False, True], ids=["first call", "next call"])
async def test_a_call_taken_between_two_rings_answers_the_timer(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    in_a_call: bool,
) -> None:
    """However short the call, and however soon after another it comes."""
    panel = line.panel
    with patch("custom_components.panel_assistant.assist_satellite.RING_PAUSE", 1.0):
        earlier = await line.call() if in_a_call else None
        await _timer(hass, _device(hass, _satellite(hass, entry)))
        await _played(panel, await _announcement(panel))
        if earlier is not None:
            await line.hang_up(earlier)
        held = await line.call()
        if earlier is not None:
            # Past when the next ring was due.
            await asyncio.sleep(1.3)
        await line.hang_up(held)
        await asyncio.sleep(1.3)
        await _nothing_announced(panel)


async def test_no_ring_starts_once_its_time_is_up_in_the_pause(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "timer_ring_minutes": 1}
    )
    clock = hass.loop.time
    with patch("custom_components.panel_assistant.assist_satellite.RING_PAUSE", 2.0):
        await _timer(hass, _device(hass, entity_id))
        first = await _announcement(panel)
        # It ends within the minute, which passes before the next is due.
        with patch.object(hass.loop, "time", lambda: clock() + 50):
            await _played(panel, first)
            await asyncio.sleep(0.2)
        with patch.object(hass.loop, "time", lambda: clock() + 63):
            await asyncio.sleep(0.3)
            await _nothing_announced(panel)


async def test_a_reply_stopped_while_no_timer_rings_changes_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    """An older or newer panel's outcome on an ordinary reply is accepted."""
    panel, _ = await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)
    played = await panel.send(
        {
            "type": "panel_assistant/voice_played",
            "session": panel.token,
            "outcome": "stopped",
        }
    )
    assert played["success"], played


@contextlib.contextmanager
def _spoken() -> Any:
    """A voice that can say a timer's name."""
    stream = SimpleNamespace(
        token="t", url="/api/tts_proxy/t.mp3", async_set_message=lambda _: None
    )
    tts = "homeassistant.components.assist_satellite.entity.tts"
    with (
        patch(f"{tts}.async_resolve_engine", return_value="tts.test"),
        patch(f"{tts}.async_create_stream", return_value=stream),
        patch(f"{tts}.generate_media_source_id", return_value="media-source://t"),
    ):
        yield


async def test_a_later_timer_takes_over_the_ring_and_stop_ends_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    with _spoken():
        await _timer(hass, device_id, name="eggs")
        await _timer(hass, device_id, name="tea", seconds=2)
        # The first rings until the second finishes and takes over.
        while (event := await _announcement(panel))["message"] == "eggs":
            eggs = event
            await _played(panel, event)
        assert event["message"] == "tea"
        # A late stop for the first ring's sound leaves the second ringing.
        await _played(panel, eggs, outcome="stopped")
        await _played(panel, event)
        event = await _announcement(panel)
        assert event["message"] == "tea"
        await _played(panel, event, outcome="stopped")
        await asyncio.sleep(0.3)
        await _nothing_announced(panel)


async def test_two_timers_that_finish_as_a_turn_is_stopped_leave_one_ring(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    """Core stops the turn for the first ring, and loses that the second replaced it."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    started = asyncio.Event()

    async def talking(hass: HomeAssistant, **kwargs: Any) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.2)  # a turn takes a moment to stop

    core = "homeassistant.components.assist_satellite.entity"
    with (
        _spoken(),
        patch(f"{core}.async_pipeline_from_audio_stream", talking),
    ):
        await _run(panel, "hey_jarvis")
        async with asyncio.timeout(5):
            await started.wait()
        await _timer(hass, device_id, name="eggs")
        await _timer(hass, device_id, name="tea")
        # The turn's end may come before the first ring or after it: a panel stops
        # its turn for a ring by itself.
        kinds = []
        rings = []
        while rings[-2:] != ["tea", "tea"]:
            assert len(rings) < 8, rings
            async with asyncio.timeout(5):
                message = await panel.receive()
            if message["type"] == "result":
                assert message["success"], message
                continue
            event = message["event"]
            kinds.append(event["kind"])
            if event["kind"] == "voice_announce":
                rings.append(event["message"])
                await panel.client.send_json_auto_id(
                    {
                        "type": "panel_assistant/voice_played",
                        "session": panel.token,
                        "announce_id": event["announce_id"],
                        "outcome": "stopped"
                        if rings[-2:] == ["tea", "tea"]
                        else "played",
                    }
                )
        assert kinds.count("end") == 1, kinds
        await asyncio.sleep(0.3)
        await _nothing_announced(panel)


async def test_speaking_to_the_panel_answers_a_ringing_timer(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    started = asyncio.Event()

    async def listening(hass: HomeAssistant, **kwargs: Any) -> None:
        started.set()
        await asyncio.Event().wait()

    with (
        patch("custom_components.panel_assistant.assist_satellite.RING_PAUSE", 1.0),
        patch(
            "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
            listening,
        ),
    ):
        await _timer(hass, _device(hass, entity_id))
        await _played(panel, await _announcement(panel))
        await _run(panel, "hey_jarvis")
        async with asyncio.timeout(5):
            await started.wait()
        await asyncio.sleep(1.3)
        events = await _nothing_announced(panel)
    assert all(event.get("kind") != "voice_announce" for event in events), events


class _WakeCheck:
    """Core's pipeline while it checks the wake word that starts a turn's audio."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.verdict: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self.cancelled = asyncio.Event()

    async def __call__(self, hass: HomeAssistant, **kwargs: Any) -> None:
        callback = kwargs["event_callback"]
        self.started.set()
        try:
            verdict = await asyncio.shield(self.verdict)
        except asyncio.CancelledError:
            self.cancelled.set()
            # The answer can still arrive while the turn is being cancelled.
            callback(PipelineEvent(PipelineEventType(await self.verdict)))
            raise
        callback(PipelineEvent(PipelineEventType(verdict)))
        if verdict == PipelineEventType.WAKE_WORD_END:
            await asyncio.Event().wait()
        callback(PipelineEvent(PipelineEventType.RUN_END))


@pytest.fixture
async def wake_check() -> Any:
    pytest.importorskip("homeassistant.components.voice_support")
    check = _WakeCheck()
    with patch(
        "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
        check,
    ):
        yield check


async def _wake_between_rings(panel: Panel, check: _WakeCheck) -> None:
    """Say a wake word Core has yet to check, once the ring's sound has ended."""
    await _played(panel, await _announcement(panel))
    await _run(panel, "hey_jarvis", wake_word_audio_ms=1500)
    async with asyncio.timeout(5):
        await check.started.wait()
    # Past when the next ring was due: it would cut the check short.
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not check.cancelled.is_set()


async def test_a_rejected_wake_leaves_the_timer_ringing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    wake_check: _WakeCheck,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))
    await _wake_between_rings(panel, wake_check)

    wake_check.verdict.set_result(PipelineEventType.WAKE_WORD_REJECTED)
    async with asyncio.timeout(5):
        ended = (await panel.receive())["event"]
    assert ended == {"kind": "end", "outcome": "wake_word_rejected"}
    await _played(panel, await _announcement(panel), outcome="stopped")


async def test_an_accepted_wake_answers_the_ringing_timer(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    wake_check: _WakeCheck,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))
    await _wake_between_rings(panel, wake_check)

    wake_check.verdict.set_result(PipelineEventType.WAKE_WORD_END)
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not wake_check.cancelled.is_set()


async def test_an_accepted_wake_leaves_a_later_timer_ringing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    wake_check: _WakeCheck,
) -> None:
    """The wake word answers the timer that rang before it, not one after it."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    await _timer(hass, device_id)
    await _wake_between_rings(panel, wake_check)

    # The later timer's ring cancels the turn, as the check accepts its wake word.
    await _timer(hass, device_id)
    async with asyncio.timeout(5):
        await wake_check.cancelled.wait()
    wake_check.verdict.set_result(PipelineEventType.WAKE_WORD_END)
    async with asyncio.timeout(5):
        while (event := (await panel.receive())["event"])["kind"] != "voice_announce":
            pass
    await _played(panel, event)
    # It rings again, so the wake word did not answer it.
    await _played(panel, await _announcement(panel), outcome="stopped")


class _Preparing:
    """Rings whose sound takes Home Assistant a while to make ready."""

    def __init__(self, *, streamed: bool) -> None:
        self.streamed = streamed
        self.began = asyncio.Event()
        self.done = asyncio.Event()

    async def announce(self, _key: Any, listener: Any, _urls: Any) -> bool:
        self.listener = listener
        self.began.set()
        await self.done.wait()
        return self.streamed and listener.play("stream")

    async def hold(self) -> None:
        """Wait until the next ring is being made ready, and keep it there."""
        self.began.clear()
        self.done.clear()
        async with asyncio.timeout(5):
            await self.began.wait()


@pytest.fixture(params=[False, True], ids=["fetched", "streamed"])
async def preparing(request: pytest.FixtureRequest) -> Any:
    preparing = _Preparing(streamed=request.param)
    preparing.done.set()
    with patch(
        "custom_components.panel_assistant.voice_stream.VoiceStream.async_announce",
        lambda _stream, *args: preparing.announce(*args),
    ):
        yield preparing


async def _end_turn(panel: Panel, run: int) -> None:
    await panel.send({"type": "unsubscribe_events", "subscription": run})


async def test_a_turn_begun_as_the_next_ring_is_prepared_answers_the_timer(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
) -> None:
    """The panel ends a turn for a ring, so one that comes late costs the command."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))
    await _played(panel, await _announcement(panel))
    await preparing.hold()
    run, _ = await _run(panel, "hey_jarvis")
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not pipeline.cancelled
    assert hass.states.get(entity_id).state == "listening"

    await _end_turn(panel, run)
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert hass.states.get(entity_id).state == "idle"


@pytest.mark.parametrize("after_another", [False, True])
async def test_a_timer_nobody_has_heard_yet_rings_once_the_turn_is_over(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
    after_another: bool,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    if after_another:
        await _timer(hass, device_id)
        await _played(panel, await _announcement(panel))
        await preparing.hold()
    await _timer(hass, device_id)
    await preparing.hold()
    run, _ = await _run(panel, "hey_jarvis")
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not pipeline.cancelled

    await _end_turn(panel, run)
    event = await _next_ring(panel)
    await _played(panel, event, outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


async def test_a_ring_being_prepared_waits_for_a_wake_word_to_be_checked(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    wake_check: _WakeCheck,
    preparing: _Preparing,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))
    await _played(panel, await _announcement(panel))
    await preparing.hold()
    await _run(panel, "hey_jarvis", wake_word_audio_ms=1500)
    async with asyncio.timeout(5):
        await wake_check.started.wait()
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not wake_check.cancelled.is_set()

    # It was not the wake word after all: nobody has answered the timer.
    wake_check.verdict.set_result(PipelineEventType.WAKE_WORD_REJECTED)
    async with asyncio.timeout(5):
        ended = (await panel.receive())["event"]
    assert ended == {"kind": "end", "outcome": "wake_word_rejected"}
    # And goes on until somebody does.
    await _played(panel, await _announcement(panel))
    await _played(panel, await _announcement(panel), outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


@pytest.mark.parametrize("rung", [False, True])
async def test_a_ring_waits_while_the_panels_settle_which_of_them_answers(
    hass: HomeAssistant,
    add_panel: AddPanel,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
    monkeypatch: pytest.MonkeyPatch,
    rung: bool,
) -> None:
    """Only the panel with the timer hears the wake word, so the window runs out."""
    monkeypatch.setattr(best_heard, "CLAIM_WINDOW", 1.5)
    panel = await add_panel()
    await add_panel(OTHER_DID)
    await _timer(hass, _device(hass, panel.satellite))
    if rung:
        await _played(panel, await _announcement(panel))
    await preparing.hold()
    run = await panel.hears(20.0)
    # The prepared round and those after it all come up before the verdict.
    await panel.told()
    preparing.done.set()
    await asyncio.sleep(0.4)
    await _nothing_announced(panel)
    async with asyncio.timeout(5):
        started = await panel.receive()
    assert started["id"] == run and started["success"], started

    await panel.client.send_bytes(bytes([started["result"]["handler_id"]]))
    assert [event["kind"] for event in await _turn_events(panel, run)][-2:] == [
        "play",
        "end",
    ]
    assert not pipeline.cancelled
    played = {"type": "panel_assistant/voice_played", "session": panel.token}
    assert (await panel.send(played))["success"]
    if not rung:  # nobody had heard the timer yet
        await _played(panel, await _announcement(panel), outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


@pytest.mark.parametrize("left", [False, True])
async def test_a_timer_rings_on_once_the_panel_does_not_answer_the_wake_word(
    hass: HomeAssistant,
    add_panel: AddPanel,  # noqa: F811
    preparing: _Preparing,
    monkeypatch: pytest.MonkeyPatch,
    left: bool,
) -> None:
    """Another panel heard it better, or this one gave way before that."""
    monkeypatch.setattr(best_heard, "CLAIM_WINDOW", 60)
    panel, other = await add_panel(), await add_panel(OTHER_DID)
    await _timer(hass, _device(hass, panel.satellite))
    await _played(panel, await _announcement(panel))
    await preparing.hold()
    run = await panel.hears(20.0)
    await panel.told()
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)

    if left:
        await _end_turn(panel, run)
    else:
        await other.hears(30.0)
        assert await other.verdict()
    assert not await panel.verdict()
    await _played(panel, await _announcement(panel))
    await _played(panel, await _announcement(panel), outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    if left:
        await other.hears(30.0)
        assert await other.verdict()


async def test_a_panel_lost_while_the_panels_settle_rings_for_its_next_timer(
    hass: HomeAssistant,
    add_panel: AddPanel,  # noqa: F811
    preparing: _Preparing,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(best_heard, "CLAIM_WINDOW", 60)
    panel, other = await add_panel(), await add_panel(OTHER_DID)
    await _timer(hass, _device(hass, panel.satellite))
    await _played(panel, await _announcement(panel))
    await preparing.hold()
    await panel.hears(20.0)
    await panel.told()
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    await panel.client.close()
    await other.hears(30.0)
    assert await other.verdict()

    back = await add_panel()
    await _timer(hass, _device(hass, back.satellite))
    await _played(back, await _announcement(back), outcome="stopped")


async def test_a_ring_being_prepared_is_not_heard_in_a_call_taken_meanwhile(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    preparing: _Preparing,
) -> None:
    panel, entity_id = line.panel, _satellite(hass, entry)
    await _timer(hass, _device(hass, entity_id))
    await _played(panel, await _announcement(panel))
    await preparing.hold()
    held = await line.call()
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    await line.hang_up(held)
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert hass.states.get(entity_id).state == "idle"


async def test_a_timer_nobody_has_heard_yet_still_rings_in_a_call_taken_meanwhile(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    preparing: _Preparing,
) -> None:
    """Once, as when it finishes in a call, and on once they hang up."""
    panel = line.panel
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    await preparing.hold()
    held = await line.call()
    preparing.done.set()
    await _played(panel, await _announcement(panel))
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    await line.hang_up(held)
    await _played(panel, await _announcement(panel), outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


async def test_a_ring_that_a_later_timer_took_over_is_not_sent_for_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    preparing: _Preparing,
) -> None:
    """The first one's sound is ready just as the second finishes."""
    panel, entity_id = line.panel, _satellite(hass, entry)
    await _timer(hass, _device(hass, entity_id))
    await preparing.hold()
    earlier = preparing.listener
    satellite = hass.data[DATA_COMPONENT].get_entity(entity_id)
    assert isinstance(satellite, assist_satellite.PanelAssistSatellite)
    # In one step: the earlier ring's task has yet to hear that it is cancelled.
    later: Any = SimpleNamespace(name=None)
    satellite._timer_event(TimerEventType.FINISHED, later)
    assert not earlier.play("stream")

    await preparing.hold()
    held = await line.call()
    preparing.done.set()
    # Nobody has heard the second one, so taking a call does not answer it.
    await _played(panel, await _announcement(panel))
    await line.hang_up(held)
    await _played(panel, await _announcement(panel), outcome="stopped")


async def test_a_ring_taken_over_while_it_ends_a_turn_leaves_the_next_command(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
) -> None:
    """Core loses the cancellation of the earlier ring, which then goes on."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    satellite = hass.data[DATA_COMPONENT].get_entity(entity_id)
    assert isinstance(satellite, assist_satellite.PanelAssistSatellite)
    later: Any = SimpleNamespace(name=None)
    # The turn is over by then, and the earlier ring is about to go on.
    pipeline.on_cancel = lambda: hass.loop.call_soon(
        satellite._timer_event, TimerEventType.FINISHED, later
    )
    await _run(panel, "hey_jarvis")
    await _timer(hass, _device(hass, entity_id))
    await preparing.hold()
    assert pipeline.cancelled
    pipeline.on_cancel, pipeline.cancelled = None, False
    await _nothing_announced(panel)

    run, _ = await _run(panel, "hey_jarvis")
    preparing.done.set()
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    assert not pipeline.cancelled

    await _end_turn(panel, run)
    event = await _next_ring(panel)
    await _played(panel, event, outcome="stopped")


async def test_a_timer_first_rings_once_the_reply_is_over(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
) -> None:
    """The reply plays on when Core is done with the turn, and so does its state."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id))
    await preparing.hold()
    run, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))
    assert [event["kind"] for event in await _turn_events(panel, run)][-2:] == [
        "play",
        "end",
    ]
    preparing.done.set()
    # Past the next rounds too.
    await asyncio.sleep(0.4)
    await _nothing_announced(panel)
    assert hass.states.get(entity_id).state == "responding"

    played = {"type": "panel_assistant/voice_played", "session": panel.token}
    assert (await panel.send(played))["success"]
    await _played(panel, await _announcement(panel), outcome="stopped")


@pytest.mark.parametrize("answered", [False, True])
@pytest.mark.parametrize("opening", [False, True])
async def test_a_ring_waits_for_the_answer_to_a_question(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    opening: bool,
    answered: bool,
) -> None:
    """A reply asks something, or an automation does; the timer has not rung yet."""
    monkeypatch.setattr(assist_satellite, "FOLLOW_UP_LIMIT", 3.0)
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    device_id = _device(hass, entity_id)
    if opening:
        satellite = hass.data[DATA_COMPONENT].get_entity(entity_id)
        assert satellite is not None
        sound = "/local/question.mp3"
        question = hass.async_create_task(
            satellite.async_start_conversation(
                AssistSatelliteAnnouncement("", sound, sound, None, "url")
            )
        )
        await _played(panel, await _announcement(panel))
        await question
    else:
        run, handler = await _run(panel, "hey_jarvis")
        await panel.client.send_bytes(bytes([handler]))
        assert (await _turn_events(panel, run))[-2]["continue_conversation"]
        played = {"type": "panel_assistant/voice_played", "session": panel.token}
        assert (await panel.send(played))["success"]
    asked = hass.loop.time()
    await _timer(hass, device_id)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    await asyncio.sleep(0.4)
    await _nothing_announced(panel)
    if answered:
        run, _ = await _run(panel, None, continued=True)
        await asyncio.sleep(0.4)
        await _nothing_announced(panel)
        assert not pipeline.cancelled
        await panel.client.send_json_auto_id(
            {"type": "unsubscribe_events", "subscription": run}
        )
    event = await _next_ring(panel)
    # The answer ends the wait, however soon that turn is over.
    assert (hass.loop.time() - asked < 3.0) is answered
    await _played(panel, event, outcome="stopped")
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)


async def test_a_timer_that_waited_for_a_turn_still_sounds_once_in_a_call(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    line: _Line,
    pipeline: FakePipeline,  # noqa: F811
    preparing: _Preparing,
) -> None:
    panel = line.panel
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    await preparing.hold()
    run, _ = await _run(panel, "hey_jarvis")
    preparing.done.set()
    # Some rounds pass by while they speak.
    await asyncio.sleep(0.4)
    held = await line.call()
    await _end_turn(panel, run)
    event = await _next_ring(panel)
    await _played(panel, event)
    await asyncio.sleep(0.3)
    await _nothing_announced(panel)
    await line.hang_up(held)
    await _played(panel, await _announcement(panel), outcome="stopped")


@pytest.fixture
def ringtone(
    hass: HomeAssistant,
    base: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> asyncio.Event:
    """A timer's sound that Home Assistant can stream, once this is set."""
    url = f"{base}/test_voice_stream/chime"
    monkeypatch.setattr(assist_satellite, "TIMER_FINISHED_URL", url)
    held: asyncio.Event = hass.data[_ClipView.name].held.setdefault(
        "chime", asyncio.Event()
    )
    return held


@LINGERING
async def test_a_streamed_reply_is_heard_whole_before_a_timer_first_rings(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    base: str,  # noqa: F811
    ringtone: asyncio.Event,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The panel has one player: a ring too late to be sent must not empty it."""
    monkeypatch.setitem(CLIPS, "spoken", _clip(2.0))
    pipeline.events[-2] = PipelineEvent(
        PipelineEventType.TTS_END,
        {"tts_output": {"url": f"{base}/test_voice_stream/spoken"}},
    )
    panel, wire, speaker = await _voice_panel(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    entity_id = _satellite(hass, entry)
    await _timer(hass, _device(hass, entity_id))
    await _until(lambda: "chime" in _fetched(hass))
    run, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))
    await _turn_events(panel, run)
    await _until(lambda: bool(speaker.streams and speaker.streams[0].chunks))
    ringtone.set()
    await asyncio.sleep(0.5)
    assert hass.states.get(entity_id).state == "responding"

    ringing = await _announcement(panel)
    assert wire.ends[0]["outcome"] == "played"
    assert speaker.seconds(0) == _whole(_pcm("spoken"))
    await _played(panel, ringing, outcome="stopped")
    await _until(lambda: len(wire.ends) == 2)


@LINGERING
@pytest.mark.parametrize("spoken_to", [False, True])
async def test_a_timer_rings_again_after_a_ring_that_failed(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    pipeline: FakePipeline,  # noqa: F811
    ringtone: asyncio.Event,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    spoken_to: bool,
) -> None:
    """Nobody heard it, so what is said to the panel next does not answer it."""
    monkeypatch.setattr(assist_satellite, "RING_PAUSE", 1.0)
    panel, _, _ = await _voice_panel(
        hass, hass_ws_client, hass_read_only_access_token, wires
    )
    ringtone.set()
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    await _announcement(panel)
    reset = {"type": "panel_assistant/voice_stream_reset", "session": panel.token}
    await panel.client.send_json_auto_id(reset)
    if spoken_to:
        await asyncio.sleep(0.2)
        await _nothing_announced(panel)
        run, _ = await _run(panel, "hey_jarvis")
        await panel.client.send_json_auto_id(
            {"type": "unsubscribe_events", "subscription": run}
        )
    event = await _next_ring(panel)
    await _played(panel, event, outcome="stopped")


@LINGERING
async def test_a_broadcast_is_heard_whole_between_two_rings(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
    ringtone: asyncio.Event,
    wires: list[tuple[Wire, Speaker]],  # noqa: F811
) -> None:
    room, wire, _ = await _native_voice_panel(
        hass, hass_ws_client, hass_read_only_access_token, wires, also=["voice"]
    )
    panel = Panel(room.client, {"id": room.subscription, "result": room.result})
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    ringtone.set()
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    await _announcement(panel)
    ringtone.clear()
    await _until(lambda: len(wire.ends) == 1)

    sender = Sender(await hass_ws_client(hass, hass_read_only_access_token))
    await sender.press([entry.entry_id])
    await sender.speak(400)
    await _stream_command(room)
    ringtone.set()
    await sender.speak(1000)
    await sender.let_go()
    assert await sender.results() == {entry.entry_id: "played"}
    ringing = await _announcement(panel)
    assert len(wire.ends) >= 2
    await _played(panel, ringing, outcome="stopped")
    await _until(lambda: len(wire.ends) == 3)


async def _countdown(panel: Panel) -> list[tuple[str | None, int]]:
    """The timers the panel is told to show next, past anything else it is sent."""
    async with asyncio.timeout(5):
        while True:
            event = (await panel.receive()).get("event") or {}
            if event.get("kind") == "voice_timers":
                assert set(event) == {"kind", "timers"}
                return [(t["name"], t["seconds_left"]) for t in event["timers"]]


async def test_the_panel_is_told_which_of_its_timers_run(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    async def connect() -> Panel:
        client = await hass_ws_client(hass, hass_read_only_access_token)
        hello = _hello(["state", "events", "voice"]) | {"features": ["voice_timers_v1"]}
        await client.send_json_auto_id(hello)
        panel = Panel(client, await _receive(client))
        await client.send_json_auto_id(_configuration(panel.token))
        return panel

    async def say(intent_type: str, **slots: Any) -> None:
        await intent.async_handle(
            hass,
            "test",
            intent_type,
            {key: {"value": value} for key, value in slots.items()},
            device_id=device_id,
        )

    panel = await connect()
    await hass.async_block_till_done()
    device_id = _device(hass, _satellite(hass, entry))
    # Neither rings this panel: another device's timer, and one that runs a command.
    async_register_timer_handler(hass, "elsewhere", lambda *_: None)
    await _timer(hass, "elsewhere", "laundry", 60)
    later = {"seconds": 60, "conversation_command": "turn off the light"}
    await say(intent.INTENT_START_TIMER, **later)
    await _timer(hass, device_id, "pasta", 600)
    assert await _countdown(panel) == [("pasta", 600)]
    await _timer(hass, device_id, seconds=90)
    [pasta, unnamed] = await _countdown(panel)
    assert pasta[0] == "pasta" and 595 <= pasta[1] <= 600
    assert unnamed == (None, 90)

    await say(intent.INTENT_PAUSE_TIMER, name="pasta")
    assert [name for name, _ in await _countdown(panel)] == [None]
    await say(intent.INTENT_UNPAUSE_TIMER, name="pasta")
    assert [name for name, _ in await _countdown(panel)] == ["pasta", None]

    # A panel that comes back is told again; Home Assistant kept the time.
    panel = await connect()
    assert [name for name, _ in await _countdown(panel)] == ["pasta", None]
    await say(intent.INTENT_CANCEL_TIMER, name="pasta")
    assert [name for name, _ in await _countdown(panel)] == [None]

    # With voice off no change can reach the panel, so it stops counting.
    await panel.client.send_json_auto_id(_configuration(panel.token, enabled=False))
    assert await _countdown(panel) == []


async def test_a_finished_timer_leaves_the_countdown_as_it_rings(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = _hello(["state", "events", "voice"]) | {"features": ["voice_timers_v1"]}
    await client.send_json_auto_id(hello)
    panel = Panel(client, await _receive(client))
    await client.send_json_auto_id(_configuration(panel.token))
    await hass.async_block_till_done()
    await _timer(hass, _device(hass, _satellite(hass, entry)))
    assert await _countdown(panel) == [(None, 1)]
    assert await _countdown(panel) == []
    await _played(panel, await _announcement(panel), outcome="stopped")


async def test_the_countdown_goes_when_the_voice_entity_is_disabled(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    """The panel's voice stays on, but no change to a timer can reach it."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    hello = _hello(["state", "events", "voice"]) | {"features": ["voice_timers_v1"]}
    await client.send_json_auto_id(hello)
    panel = Panel(client, await _receive(client))
    await client.send_json_auto_id(_configuration(panel.token))
    await hass.async_block_till_done()
    entity_id = _satellite(hass, entry)
    await _timer(hass, _device(hass, entity_id), "pasta", 600)
    assert await _countdown(panel) == [("pasta", 600)]
    er.async_get(hass).async_update_entity(
        entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    assert await _countdown(panel) == []


async def test_an_older_app_is_sent_no_countdown(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,  # noqa: F811
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await _timer(hass, _device(hass, entity_id), seconds=60)
    events = await _nothing_announced(panel)
    assert all(event.get("kind") != "voice_timers" for event in events), events
