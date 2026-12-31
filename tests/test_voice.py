"""The panel as an Assist satellite, over its own session."""

import asyncio
from collections.abc import AsyncIterable, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.assist_pipeline import PipelineEvent, PipelineEventType
from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline
from homeassistant.components.assist_satellite.const import DATA_COMPONENT
from homeassistant.components.assist_satellite.entity import AssistSatelliteAnnouncement
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    flush_store,
)

from custom_components.panel_assistant.client_errors import HaPaneldError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.identity_records import CONF_INSTALL_IDENTITY
from custom_components.panel_assistant.panel_names import panel_display_name
from custom_components.panel_assistant.runtime import async_get_shared_settings
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.voice import (
    PIPELINE_COLORS,
    PipelineColors,
)
from tests.test_repair_links import assert_repair_links

from .test_native import _setup
from .test_transport import DID, WsClientFactory, _receive, _send

PIPELINES = [SimpleNamespace(id="pipeline_a"), SimpleNamespace(id="pipeline_b")]
WAKE_WORDS = [
    {"id": "okay_nabu", "wake_word": "Okay Nabu", "trained_languages": ["en"]},
    {"id": "hey_jarvis", "wake_word": "Hey Jarvis", "trained_languages": ["en"]},
]


def _hello(capabilities: list[str]) -> dict[str, Any]:
    return {
        "type": "panel_assistant/hello",
        "protocol": {"min": 5, "max": 5},
        "did": DID,
        "app": {"version": "0.9.9-rc1", "version_code": 990},
        "contract_digest": "c" * 64,
        "capabilities": capabilities,
        "channels": [],
    }


def _configuration(token: str, **changes: Any) -> dict[str, Any]:
    return {
        "type": "panel_assistant/voice_configuration",
        "session": token,
        "enabled": True,
        "wake_words": WAKE_WORDS,
        "active": ["okay_nabu", "hey_jarvis"],
        "pipelines": {"hey_jarvis": "pipeline_b", "okay_nabu": "gone"},
    } | changes


class FakePipeline:
    """Stands in for Core's audio pipeline: records what it was given, emits events."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.cancelled = False
        # Called while a run is being cut off.
        self.on_cancel: Callable[[], object] | None = None
        self.audio: list[bytes] = []
        self.events: list[Any] = [
            PipelineEvent(PipelineEventType.STT_START),
            PipelineEvent(PipelineEventType.STT_VAD_END),
            PipelineEvent(PipelineEventType.STT_END, {"stt_output": {"text": "hi"}}),
            PipelineEvent(PipelineEventType.INTENT_START),
            PipelineEvent(
                PipelineEventType.INTENT_END,
                {"intent_output": {"continue_conversation": True}},
            ),
            PipelineEvent(PipelineEventType.TTS_START, {"tts_input": "hello"}),
            PipelineEvent(
                PipelineEventType.TTS_END,
                {"tts_output": {"url": "/api/tts_proxy/reply.mp3"}},
            ),
            PipelineEvent(PipelineEventType.RUN_END),
        ]

    async def __call__(self, hass: HomeAssistant, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        callback: Callable[[PipelineEvent], None] = kwargs["event_callback"]
        # As in Core, the run and listening start before any audio is read.
        events = list(self.events)
        while events and events[0].type in (
            PipelineEventType.RUN_START,
            PipelineEventType.STT_START,
        ):
            callback(events.pop(0))
        stream: AsyncIterable[bytes] = kwargs["stt_stream"]
        try:
            async for chunk in stream:
                self.audio.append(chunk)
        except asyncio.CancelledError:
            self.cancelled = True
            # As in Core, a run that is cut off still says that it is over.
            callback(PipelineEvent(PipelineEventType.RUN_END))
            if self.on_cancel is not None:
                self.on_cancel()
            raise
        for event in events:
            # A test paces the run with a coroutine function between events.
            if callable(event):
                await event()
            else:
                callback(event)


@pytest.fixture
def pipeline() -> Any:
    fake = FakePipeline()
    with (
        patch(
            "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
            fake,
        ),
        patch(
            "custom_components.panel_assistant.assist_satellite.async_get_pipelines",
            return_value=PIPELINES,
        ),
    ):
        yield fake


class Panel:
    """One signed-in panel connection with an open session."""

    def __init__(self, client: Any, hello: dict[str, Any]) -> None:
        self.client = client
        self.subscription = hello["id"]
        self.result = hello["result"]
        self.token: str = hello["result"]["session"]
        # Every voice_colors event, in order; the other tests read past them.
        self.colors: list[dict[str, str]] = []
        self.verification: list[dict[str, str]] = []

    async def receive(self) -> dict[str, Any]:
        while True:
            message = await _receive(self.client)
            event = message.get("event") or {}
            if event.get("kind") == "voice_verification":
                assert message["id"] == self.subscription
                self.verification.append(event["wake_words"])
                continue
            if message.get("type") != "event" or event.get("kind") != "voice_colors":
                return message
            self.colors.append(event["colors"])

    async def send(self, message: dict[str, Any]) -> dict[str, Any]:
        await self.client.send_json_auto_id(message)
        return await self.receive()

    async def configure(self, **changes: Any) -> dict[str, Any]:
        return await self.send(_configuration(self.token, **changes))


async def _connect(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    capabilities: list[str] | None = None,
) -> Panel:
    client = await hass_ws_client(hass, token)
    await client.send_json_auto_id(
        _hello(["state", "events", "voice"] if capabilities is None else capabilities)
    )
    hello = await _receive(client)
    assert hello["success"], hello
    return Panel(client, hello)


def _satellite(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "assist_satellite", DOMAIN, f"{entry.entry_id}_assist_satellite"
    )


@pytest.fixture
async def entry(hass: HomeAssistant, hass_read_only_user: Any) -> MockConfigEntry:
    """A bound panel entry.

    Home Assistant always runs its own core integration, which the Assist
    stack depends on; the test harness does not start it unasked.
    """
    assert await async_setup_component(hass, "homeassistant", {})
    entry = await _setup(hass, hass_read_only_user.id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_INSTALL_IDENTITY: True}
    )
    return entry


async def _ready(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> tuple[Panel, str]:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    entity_id = _satellite(hass, entry)
    assert entity_id is not None
    return panel, entity_id


async def test_voice_is_granted_and_the_satellite_joins_the_panel_device(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    hass_admin_user: Any,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert "voice" in panel.result["capabilities"]
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()

    entity_id = _satellite(hass, entry)
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "idle"
    device = er.async_get(hass).async_get(entity_id).device_id
    devices = {
        item.device_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }
    assert devices == {device}


async def test_a_panel_that_offers_no_voice_has_no_satellite(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, ["state", "events"]
    )
    assert "voice_run_pipeline" not in panel.result
    refused = await panel.configure()
    assert refused["error"]["code"] == "voice_unavailable"
    await hass.async_block_till_done()
    assert _satellite(hass, entry) is None


async def test_the_selector_reads_the_panels_wake_words_and_writes_them_back(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    _panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    admin = await hass_ws_client(hass)
    configuration = await _send(
        admin, {"type": "assist_satellite/get_configuration", "entity_id": entity_id}
    )
    # Core 2026.12 adds the satellite's timer list; the panel names none.
    assert configuration["result"].pop("timer_list_entity_id", None) is None
    assert configuration["result"] == {
        "available_wake_words": WAKE_WORDS,
        "active_wake_words": ["okay_nabu", "hey_jarvis"],
        # Every wake word the panel has may be active at once; Core refuses a
        # selection larger than this number, so it is never zero.
        "max_active_wake_words": 2,
        "pipeline_entity_id": None,
        "vad_entity_id": None,
    }
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_set_voice_wake_words",
        AsyncMock(),
    ) as written:
        response = await _send(
            admin,
            {
                "type": "assist_satellite/set_wake_words",
                "entity_id": entity_id,
                "wake_word_ids": ["hey_jarvis"],
            },
        )
    assert response["success"], response
    written.assert_awaited_once_with(["hey_jarvis"])


async def test_wake_words_are_written_over_a_managing_session_without_http(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        ["state", "events", "voice", "management"],
    )
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    entity_id = _satellite(hass, entry)
    admin = await hass_ws_client(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_set_voice_wake_words",
        AsyncMock(side_effect=HaPaneldError("unreachable")),
    ) as over_http:
        await admin.send_json_auto_id(
            {
                "type": "assist_satellite/set_wake_words",
                "entity_id": entity_id,
                "wake_word_ids": ["hey_jarvis"],
            }
        )
        message = await panel.receive()
        event = message["event"]
        assert event["kind"] == "manage", event
        assert event["op"] == "settings"
        assert event["settings"] == {"voice_wake_words": '["hey_jarvis"]'}
        answered = await panel.send(
            {
                "type": "panel_assistant/command_result",
                "session": panel.token,
                "command_id": event["command_id"],
                "outcome": "applied",
            }
        )
        assert answered["success"], answered
        response = await _receive(admin)
    assert response["success"], response
    over_http.assert_not_awaited()


async def test_paired_wake_words_require_reconnection_before_a_write(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    websocket = await hass_ws_client(hass, hass_read_only_access_token)
    hello = await _send(
        websocket,
        {
            **_hello(["state", "events", "voice", "management", "rest_api_optional"]),
            "rest_api_fallback": 1,
        },
    )
    assert hello["success"], hello
    assert "rest_api_fallback_key" in hello["result"]
    panel = Panel(websocket, hello)
    assert (await panel.configure())["success"]
    await hass.async_block_till_done()
    entity_id = _satellite(hass, entry)
    await websocket.close()
    await hass.async_block_till_done()
    assert async_get_sessions(hass).get(entry.entry_id) is None

    admin = await hass_ws_client(hass)
    # The panel's own client refuses the write; nothing reaches its address.
    http = MagicMock()
    with patch.object(entry.runtime_data.coordinator.client, "_session", http):
        # Core invokes the setter for an empty selection even when the current
        # session supplying the list of available wake words has disappeared.
        response = await _send(
            admin,
            {
                "type": "assist_satellite/set_wake_words",
                "entity_id": entity_id,
                "wake_word_ids": [],
            },
        )
    assert http.mock_calls == []
    assert response["success"] is False
    assert response["error"]["translation_domain"] == DOMAIN
    assert response["error"]["translation_key"] == "panel_session_required"


async def test_rejected_wake_words_return_a_translatable_error_to_the_selector(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)
    admin = await hass_ws_client(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_set_voice_wake_words",
        AsyncMock(side_effect=HaPaneldError("rejected")),
    ):
        response = await _send(
            admin,
            {
                "type": "assist_satellite/set_wake_words",
                "entity_id": _satellite(hass, entry),
                "wake_word_ids": ["hey_jarvis"],
            },
        )
    assert response["success"] is False
    assert response["error"]["translation_domain"] == DOMAIN
    assert response["error"]["translation_key"] == "voice_wake_words_rejected"


async def _run(
    panel: Panel, wake_word_id: str | None, **fields: Any
) -> tuple[int, int]:
    response = await panel.send(
        {
            "type": "panel_assistant/voice_run",
            "session": panel.token,
            "wake_word_id": wake_word_id,
            **fields,
        },
    )
    assert response["success"], response
    handler: int = response["result"]["handler_id"]
    return response["id"], handler


async def _turn_events(panel: Panel, run_id: int) -> list[dict[str, Any]]:
    events = []
    while True:
        message = await panel.receive()
        assert message["id"] == run_id, message
        events.append(message["event"])
        if message["event"]["kind"] == "end":
            return events


@pytest.mark.parametrize("selection", ["named", "preferred"])
async def test_a_dashboard_turn_uses_the_requested_assist_pipeline(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    selection: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    await hass.async_block_till_done()

    preferred = async_get_pipeline(hass)
    fields = preferred.to_json()
    del fields["id"]
    admin = await hass_ws_client(hass)
    created = await _send(
        admin, {**fields, "type": "assist_pipeline/pipeline/create", "name": "Other"}
    )
    assert created["success"], created
    other = created["result"]["id"]
    if selection == "named":
        requested, expected, fallback = other, other, preferred.id
    else:
        requested, expected, fallback = "preferred", preferred.id, other
    assert (await panel.configure(pipelines={"okay_nabu": fallback}))["success"]
    await hass.async_block_till_done()

    pipeline = FakePipeline()
    with patch(
        "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
        pipeline,
    ):
        for continued in (False, True):
            run_id, handler = await _run(
                panel, None, pipeline_id=requested, continued=continued
            )
            await panel.client.send_bytes(bytes([handler]))
            await _turn_events(panel, run_id)
            played = await panel.send(
                {"type": "panel_assistant/voice_played", "session": panel.token}
            )
            assert played["success"], played

    assert [
        async_get_pipeline(hass, call["pipeline_id"]).id for call in pipeline.calls
    ] == [
        expected,
        expected,
    ]
    assert all(call["wake_word_phrase"] is None for call in pipeline.calls)
    assert panel.result["voice_run_pipeline"] is True


@pytest.mark.parametrize(
    ("pipeline_id", "error"),
    [
        ("missing-assistant", "pipeline_not_found"),
        ("p" * 65, "invalid_format"),
        (" ", "invalid_format"),
        ("bad\nselector", "invalid_format"),
        (None, "invalid_format"),
    ],
)
async def test_an_invalid_dashboard_pipeline_is_refused_before_allocating_audio(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
    pipeline_id: str | None,
    error: str,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    response = await panel.send(
        {
            "type": "panel_assistant/voice_run",
            "session": panel.token,
            "pipeline_id": pipeline_id,
        }
    )
    assert response["success"] is False, response
    assert response["error"]["code"] == error
    assert not _connection_of(hass, entry).binary_handlers
    assert pipeline.calls == []


async def test_a_reply_by_url_starts_while_the_agent_is_still_speaking(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    """A panel without the voice stream gets the reply at tts_start_streaming.

    The play cannot know yet that the agent asks a question; the turn's end does.
    """
    url = "/api/tts_proxy/streaming.mp3"
    pipeline.events = [
        PipelineEvent(
            PipelineEventType.RUN_START,
            {"tts_output": {"url": url, "stream_response": True}},
        ),
        PipelineEvent(PipelineEventType.STT_START),
        PipelineEvent(PipelineEventType.STT_END, {"stt_output": {"text": "hi"}}),
        PipelineEvent(PipelineEventType.INTENT_START),
        PipelineEvent(PipelineEventType.INTENT_PROGRESS, {"tts_start_streaming": True}),
        PipelineEvent(
            PipelineEventType.INTENT_END,
            {"intent_output": {"continue_conversation": True}},
        ),
        PipelineEvent(PipelineEventType.TTS_START, {"tts_input": "hello"}),
        PipelineEvent(PipelineEventType.TTS_END, {"tts_output": {"url": url}}),
        PipelineEvent(PipelineEventType.RUN_END),
    ]
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))

    events = await _turn_events(panel, run_id)

    assert events[-2:] == [
        {"kind": "play", "url": url, "continue_conversation": False},
        {"kind": "end", "continue_conversation": True},
    ]


async def test_only_verifiable_listening_words_request_audio(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    support = pytest.importorskip("homeassistant.components.voice_support")
    client = MagicMock()
    client.supports_wake_word.side_effect = {"Okay Nabu"}.__contains__
    hass.data[support.DATA_CLIENT] = client
    panel, _ = await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)

    async def drain(active: list[str] | None = None) -> None:
        if active is not None:
            assert (await panel.configure(active=active, missing=["installing"]))[
                "success"
            ]
        await hass.async_block_till_done()
        # Drain preceding events, including any duplicate subscription.
        assert (
            await panel.send(
                {"type": "panel_assistant/voice_played", "session": panel.token}
            )
        )["success"]

    await drain(["okay_nabu"])
    assert panel.verification == []  # Labs off
    wanted = {"okay_nabu": "Okay Nabu"}
    with patch.object(support, "async_is_enabled", return_value=True):
        support._async_wake_words_changed(hass)
        await drain()
        assert panel.verification == [wanted]
        await drain(["okay_nabu", "installing"])
        assert panel.verification == [wanted]
        await drain(["okay_nabu", "hey_jarvis"])
        assert panel.verification == [wanted, {}]
        await drain(["okay_nabu"])
        assert panel.verification == [wanted, {}, wanted]
        await panel.client.close()
        panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
        await drain(["okay_nabu"])
        assert panel.verification == [wanted]
    support._async_wake_words_changed(hass)
    await drain()
    assert panel.verification == [wanted, {}]


async def test_rejected_wake_returns_quietly_to_idle(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    pytest.importorskip("homeassistant.components.voice_support")
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    pipeline.events = [
        PipelineEvent(PipelineEventType.WAKE_WORD_REJECTED),
        PipelineEvent(PipelineEventType.RUN_END),
    ]
    # Even if support switches off in flight, Core needs the boundary to
    # skip the wake audio before speech-to-text.
    run_id, handler = await _run(panel, "hey_jarvis", wake_word_audio_ms=3000)
    pre_roll = b"\x01\x02" * 48000
    command = b"\x03\x04" * 160
    for frame in (pre_roll, command, b""):
        await panel.client.send_bytes(bytes([handler]) + frame)
    assert await _turn_events(panel, run_id) == [
        {"kind": "end", "outcome": "wake_word_rejected"}
    ]
    assert pipeline.calls[-1]["wake_word_audio_ms"] == 3000
    assert pipeline.calls[-1]["wake_word_phrase"] == "Hey Jarvis"
    assert pipeline.audio == [pre_roll, command]
    assert hass.states.get(entity_id).state == "idle"


async def test_invalid_wake_audio_is_refused_before_streaming(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _ = await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)
    for fields in [
        {"wake_word_audio_ms": 0},
        {"wake_word_audio_ms": 3001},
        {"wake_word_audio_ms": True},
        {"continued": True},
        {"wake_word_id": None},
        {"wake_word_id": "unknown"},
    ]:
        result = await panel.send(
            {
                "type": "panel_assistant/voice_run",
                "session": panel.token,
                "wake_word_id": "hey_jarvis",
                "wake_word_audio_ms": 1500,
                **fields,
            }
        )
        assert not result["success"], fields
    assert not pipeline.calls


async def test_a_wake_word_turn_streams_to_the_pipeline_the_panel_named(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]) + b"\x01\x02" * 160)
    await panel.client.send_bytes(bytes([handler]) + b"\x03\x04" * 160)
    await panel.client.send_bytes(bytes([handler]))

    events = await _turn_events(panel, run_id)

    call = pipeline.calls[-1]
    assert call["pipeline_id"] == "pipeline_b"
    assert call["wake_word_phrase"] == "Hey Jarvis"
    assert call.get("wake_word_audio_ms") is None
    assert pipeline.audio == [b"\x01\x02" * 160, b"\x03\x04" * 160]
    assert events == [
        {"kind": "listen_end"},
        {"kind": "listen_end"},
        {"kind": "transcript", "text": "hi"},
        {
            "kind": "play",
            "url": "/api/tts_proxy/reply.mp3",
            "continue_conversation": True,
        },
        {"kind": "end"},
    ]
    # Held responding until the panel says it has played the reply.
    assert hass.states.get(entity_id).state == "responding"
    played = await panel.send(
        {"type": "panel_assistant/voice_played", "session": panel.token}
    )
    assert played["success"]
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "idle"
    # The turn's binary handler was released with the turn.
    assert all(slot is None for slot in _connection_of(hass, entry).binary_handlers)


async def test_the_panel_is_sent_what_was_heard_and_the_reply_as_it_is_written(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    def progress(delta: dict[str, Any]) -> PipelineEvent:
        return PipelineEvent(
            PipelineEventType.INTENT_PROGRESS, {"chat_log_delta": delta}
        )

    # An AI agent that speaks, calls a tool, then speaks again.
    pipeline.events = [
        PipelineEvent(PipelineEventType.STT_VAD_END),
        PipelineEvent(PipelineEventType.STT_END, {"stt_output": {"text": "Lights on"}}),
        PipelineEvent(PipelineEventType.INTENT_START),
        progress({"role": "assistant", "content": "Turning"}),
        progress({"content": " on"}),
        progress({"thinking_content": "which lights?"}),
        progress({"tool_calls": [{"id": "1", "tool_name": "HassTurnOn"}]}),
        progress(
            {
                "role": "tool_result",
                "agent_id": "conversation.agent",
                "tool_call_id": "1",
                "tool_name": "HassTurnOn",
                "tool_result": {"success": True},
            }
        ),
        # Not a shape Core sends: only the assistant's words are the reply.
        progress({"role": "tool_result", "content": "not the reply"}),
        # A later message is kept apart from the words before it.
        progress({"role": "assistant"}),
        progress({"content": "the lights."}),
        PipelineEvent(
            PipelineEventType.INTENT_END,
            {
                "intent_output": {
                    "response": {
                        "speech": {"plain": {"speech": "Turning on the lights."}}
                    },
                    "continue_conversation": False,
                }
            },
        ),
        PipelineEvent(PipelineEventType.RUN_END),
    ]
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))

    assert await _turn_events(panel, run_id) == [
        {"kind": "listen_end"},
        {"kind": "listen_end"},
        {"kind": "transcript", "text": "Lights on"},
        {"kind": "reply", "text": "Turning", "final": False},
        {"kind": "reply", "text": "Turning on", "final": False},
        {"kind": "reply", "text": "Turning on the lights.", "final": False},
        {"kind": "reply", "text": "Turning on the lights.", "final": True},
        {"kind": "end"},
    ]

    # A continued turn starts its reply afresh; with nothing heard and no
    # reply, the panel is sent no text at all.
    pipeline.events = [
        PipelineEvent(PipelineEventType.STT_END, {"stt_output": {"text": ""}}),
        PipelineEvent(PipelineEventType.INTENT_START),
        progress({"role": "assistant", "content": "Hmm.\n"}),
        # Already apart: nothing is added between the messages.
        progress({"role": "assistant", "content": "Yes?"}),
        PipelineEvent(PipelineEventType.INTENT_END, {"intent_output": {}}),
        PipelineEvent(PipelineEventType.RUN_END),
    ]
    run_id, handler = await _run(panel, "hey_jarvis", continued=True)
    await panel.client.send_bytes(bytes([handler]))

    assert await _turn_events(panel, run_id) == [
        {"kind": "listen_end"},
        {"kind": "reply", "text": "Hmm.\n", "final": False},
        {"kind": "reply", "text": "Hmm.\nYes?", "final": False},
        {"kind": "end"},
    ]


async def test_a_continued_turn_keeps_the_pipeline_without_the_wake_phrase(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis", continued=True)
    await panel.client.send_bytes(bytes([handler]))
    await _turn_events(panel, run_id)

    call = pipeline.calls[-1]
    assert call["pipeline_id"] == "pipeline_b"
    assert call["wake_word_phrase"] is None


async def test_a_pipeline_that_no_longer_exists_falls_back_to_the_preferred(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "okay_nabu")
    await panel.client.send_bytes(bytes([handler]))
    await _turn_events(panel, run_id)

    assert pipeline.calls[-1]["pipeline_id"] is None


def _connection_of(hass: HomeAssistant, entry: MockConfigEntry) -> Any:

    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    return session.connection


async def test_an_announcement_plays_on_the_panel_and_waits_for_it(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    call = asyncio.ensure_future(
        hass.services.async_call(
            "assist_satellite",
            "announce",
            {
                "entity_id": entity_id,
                "media_id": "/local/doorbell.mp3",
                "preannounce": False,
            },
            blocking=True,
        )
    )
    message = await panel.receive()
    assert message["id"] == panel.subscription
    event = message["event"]
    assert event["kind"] == "voice_announce"
    assert event["listen_after"] is False
    assert event["preannounce_url"] is None
    assert event["url"].startswith("/local/doorbell.mp3")
    await asyncio.sleep(0)
    assert not call.done()
    played = await panel.send(
        {
            "type": "panel_assistant/voice_played",
            "session": panel.token,
            "announce_id": event["announce_id"],
        },
    )
    assert played["success"]
    async with asyncio.timeout(5):
        await call


async def test_starting_a_conversation_asks_the_panel_to_listen_after_speaking(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    satellite = hass.data[DATA_COMPONENT].get_entity(entity_id)
    assert satellite is not None
    call = asyncio.ensure_future(
        satellite.async_start_conversation(
            AssistSatelliteAnnouncement(
                "", "/local/doorbell.mp3", "/local/doorbell.mp3", None, "url"
            )
        )
    )
    message = await panel.receive()
    assert message["id"] == panel.subscription
    event = message["event"]
    assert event["kind"] == "voice_announce"
    assert event["listen_after"] is True
    assert event["preannounce_url"] is None
    assert event["url"].startswith("/local/doorbell.mp3")
    await asyncio.sleep(0)
    assert not call.done()
    played = await panel.send(
        {
            "type": "panel_assistant/voice_played",
            "session": panel.token,
            "announce_id": event["announce_id"],
        },
    )
    assert played["success"]
    async with asyncio.timeout(5):
        await call


async def test_an_announcement_fails_when_its_session_ends(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    call = asyncio.ensure_future(
        hass.services.async_call(
            "assist_satellite",
            "announce",
            {"entity_id": entity_id, "media_id": "/local/a.mp3", "preannounce": False},
            blocking=True,
        )
    )
    message = await panel.receive()
    assert message["event"]["kind"] == "voice_announce"
    # The panel reconnects: the first session is superseded, and nothing it was
    # asked to play can finish on the new one.
    await _connect(hass, hass_ws_client, hass_read_only_access_token)
    with pytest.raises(HomeAssistantError) as raised:
        async with asyncio.timeout(5):
            await call
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "voice_announcement_disconnected"


async def test_an_announcement_timeout_returns_a_translatable_service_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.assist_satellite.ANNOUNCE_TIMEOUT", 0.01
    )
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            "assist_satellite",
            "announce",
            {"entity_id": entity_id, "media_id": "/local/a.mp3", "preannounce": False},
            blocking=True,
        )
    assert (await panel.receive())["event"]["kind"] == "voice_announce"
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == "voice_announcement_timeout"


@pytest.mark.parametrize("connected", [True, False])
async def test_unavailable_announcement_returns_the_specific_translatable_error(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    connected: bool,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    satellite = hass.data[DATA_COMPONENT].get_entity(entity_id)
    assert satellite is not None
    if connected:
        assert (await panel.configure(enabled=False))["success"]
    else:
        await panel.client.close()
    await hass.async_block_till_done()
    # Core can call this hook after waiting for a previous turn; availability
    # may have changed since the service was admitted.
    with pytest.raises(HomeAssistantError) as raised:
        await satellite.async_announce(
            AssistSatelliteAnnouncement("", "/local/a.mp3", "/local/a.mp3", None, "url")
        )
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == (
        "voice_assistant_off" if connected else "voice_panel_not_connected"
    )


async def _colors(panel: Panel) -> dict[str, str]:
    """The next colours the panel was sent, read past or not."""
    if not panel.colors:
        message = await _receive(panel.client)
        assert message["event"]["kind"] == "voice_colors", message
        panel.colors.append(message["event"]["colors"])
    return panel.colors.pop(0)


async def test_each_wake_word_is_sent_the_colour_of_the_pipeline_it_runs(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await hass.async_block_till_done()
    # okay_nabu names a pipeline that is gone, so it runs, and looks like, the
    # preferred one; hey_jarvis runs pipeline_b.
    colors = await _colors(panel)
    assert set(colors) == {"okay_nabu", "hey_jarvis"}
    assert colors["okay_nabu"] != colors["hey_jarvis"]

    assert (
        await panel.configure(pipelines={"okay_nabu": "pipeline_b", "hey_jarvis": ""})
    )["success"]
    await hass.async_block_till_done()
    assert await _colors(panel) == {
        "okay_nabu": colors["hey_jarvis"],
        "hey_jarvis": colors["okay_nabu"],
    }

    # Nothing changed, so nothing is sent again.
    assert (
        await panel.configure(
            enabled=False, pipelines={"okay_nabu": "pipeline_b", "hey_jarvis": ""}
        )
    )["success"]
    await hass.async_block_till_done()
    assert panel.colors == []


async def test_a_pipeline_keeps_its_colour_for_every_panel_and_across_restarts(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    first = PipelineColors(hass)
    colors = await first.async_colors(["p1", "p2"])
    assert colors == {"p1": PIPELINE_COLORS[0], "p2": PIPELINE_COLORS[1]}
    again = await first.async_colors(["p3", "p2"])
    assert again == {"p3": PIPELINE_COLORS[2], "p2": PIPELINE_COLORS[1]}

    await flush_store(first._store)
    assert hass_storage["panel_assistant.voice_colors"]["data"] == {
        "pipelines": {"p1": 0, "p2": 1, "p3": 2}
    }

    restarted = PipelineColors(hass)
    assert await restarted.async_colors(["p3", "p1"]) == {
        "p3": PIPELINE_COLORS[2],
        "p1": PIPELINE_COLORS[0],
    }
    # Once every colour is taken, a new pipeline shares the least used one.
    more = [f"q{index}" for index in range(len(PIPELINE_COLORS) - 3)]
    await restarted.async_colors(more)
    assert (await restarted.async_colors(["late"]))["late"] == PIPELINE_COLORS[0]


async def test_a_turn_is_refused_to_another_connection_and_to_a_panel_without_voice(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    # The session token is bound to the panel's own connection.
    other = await hass_ws_client(hass, hass_read_only_access_token)
    stolen = await _send(
        other,
        {"type": "panel_assistant/voice_run", "session": panel.token},
    )
    assert stolen["error"]["code"] == "session_unknown"

    # A session that was not granted voice cannot start a turn.
    await panel.client.close()
    await hass.async_block_till_done()
    silent = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, ["state", "events"]
    )
    refused = await silent.send(
        {"type": "panel_assistant/voice_run", "session": silent.token}
    )
    assert refused["error"]["code"] == "voice_unavailable"
    assert pipeline.calls == []


async def test_a_reply_played_by_url_before_tts_start_leaves_the_satellite_idle(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    """The panel finished an early reply before Core said it started speaking."""
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    url = "/api/tts_proxy/streaming.mp3"
    played = asyncio.Event()
    pipeline.events = [
        PipelineEvent(
            PipelineEventType.RUN_START,
            {"tts_output": {"url": url, "stream_response": True}},
        ),
        PipelineEvent(PipelineEventType.STT_START),
        PipelineEvent(PipelineEventType.STT_END, {"stt_output": {"text": "hi"}}),
        PipelineEvent(PipelineEventType.INTENT_START),
        PipelineEvent(PipelineEventType.INTENT_PROGRESS, {"tts_start_streaming": True}),
        played.wait,
        PipelineEvent(PipelineEventType.INTENT_END, {"intent_output": {}}),
        PipelineEvent(PipelineEventType.TTS_START, {"tts_input": "hello"}),
        PipelineEvent(PipelineEventType.TTS_END, {"tts_output": {"url": url}}),
        PipelineEvent(PipelineEventType.RUN_END),
    ]
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))
    async with asyncio.timeout(5):
        while (await panel.receive())["event"]["kind"] != "play":
            pass
        ack = await panel.send(
            {"type": "panel_assistant/voice_played", "session": panel.token}
        )
        assert ack["success"]
        assert hass.states.get(entity_id).state == "idle"
        played.set()
        await _turn_events(panel, run_id)
    assert hass.states.get(entity_id).state == "idle"


async def test_leaving_a_turn_cancels_the_pipeline_and_releases_its_handler(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]) + b"\x01\x02" * 160)
    await hass.async_block_till_done()
    assert pipeline.calls, "the turn never reached the pipeline"
    left = await panel.send({"type": "unsubscribe_events", "subscription": run_id})
    assert left["success"], left
    await hass.async_block_till_done()
    assert all(slot is None for slot in _connection_of(hass, entry).binary_handlers)
    assert run_id not in _connection_of(hass, entry).subscriptions
    assert pipeline.cancelled


async def test_the_end_of_the_audio_survives_a_full_queue(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
) -> None:
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    gate = asyncio.Event()
    stream_audio = pipeline.__call__

    async def held(hass: HomeAssistant, **kwargs: Any) -> None:
        await gate.wait()
        await stream_audio(hass, **kwargs)

    with (
        patch("custom_components.panel_assistant.voice.MAX_QUEUED_FRAMES", 2),
        patch(
            "homeassistant.components.assist_satellite.entity.async_pipeline_from_audio_stream",
            held,
        ),
    ):
        run_id, handler = await _run(panel, "hey_jarvis")
        for frame in (b"\x01", b"\x02", b"\x03", b"\x04"):
            await panel.client.send_bytes(bytes([handler]) + frame * 320)
        await panel.client.send_bytes(bytes([handler]))
        await hass.async_block_till_done()
        gate.set()
        # Well inside the five-second idle timeout that a lost end would cost.
        async with asyncio.timeout(2):
            events = await _turn_events(panel, run_id)
    assert events[-1] == {"kind": "end"}
    assert pipeline.audio == [b"\x02" * 320]


def _microphone_issue(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"voice_microphone_{entry.entry_id}"
    )


async def test_a_silent_microphone_check_raises_a_repair_until_a_check_passes(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel, _ = await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)
    updates = async_capture_events(hass, ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED)
    silent = {"presence": "unproven", "check": "silent"}

    assert (await panel.configure(microphone=silent))["success"]
    issue = _microphone_issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == "voice_microphone_silent"
    assert_repair_links(issue)
    assert {
        "panel": panel_display_name(hass, entry)
    }.items() <= issue.translation_placeholders.items()
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.is_fixable
    raised = len(updates)

    assert (await panel.configure(microphone=silent))["success"]
    await hass.async_block_till_done()
    assert len(updates) == raised
    assert _microphone_issue(hass, entry) == issue

    passed = {"presence": "unproven", "check": "passed"}
    assert (await panel.configure(microphone=passed))["success"]
    assert _microphone_issue(hass, entry) is None


async def test_a_microphone_that_delivered_no_audio_names_what_the_panel_reported(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel, _ = await _ready(hass, hass_ws_client, hass_read_only_access_token, entry)
    no_audio = {"presence": "unproven", "check": "no_audio"}

    detail = "AudioRecord failed to start"
    assert (await panel.configure(microphone=no_audio | {"detail": detail}))["success"]
    issue = _microphone_issue(hass, entry)
    assert issue.translation_key == "voice_microphone_no_audio_detail"
    assert_repair_links(issue)
    assert {
        "panel": panel_display_name(hass, entry),
        "detail": detail,
    }.items() <= issue.translation_placeholders.items()

    assert (await panel.configure(microphone=no_audio))["success"]
    issue = _microphone_issue(hass, entry)
    assert issue.translation_key == "voice_microphone_no_audio"
    assert_repair_links(issue)
    assert {
        "panel": panel_display_name(hass, entry)
    }.items() <= issue.translation_placeholders.items()

    # The owner turning the voice assistant off is not a fault to report.
    assert (await panel.configure(enabled=False, microphone=no_audio))["success"]
    assert _microphone_issue(hass, entry) is None
    assert (await panel.configure(microphone=no_audio))["success"]
    assert _microphone_issue(hass, entry) is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _microphone_issue(hass, entry) is None


@pytest.mark.parametrize(
    "microphone",
    [
        None,
        {"presence": "unproven", "check": "recalibrating"},
        {"presence": "borrowed", "check": "silent", "detail": 7},
        "silent",
        {"presence": [], "check": {}},
        {"presence": {"proven": 1}, "check": ["silent"]},
    ],
    ids=[
        "old_panel",
        "future_check",
        "future_presence",
        "not_an_object",
        "unhashable_members",
        "unhashable_members_with_known_values_inside",
    ],
)
async def test_a_microphone_report_never_refuses_the_configuration(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    microphone: Any,
) -> None:
    panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    message = _configuration(panel.token)
    if microphone is not None:
        message["microphone"] = microphone
    assert (await panel.send(message))["success"]
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "idle"
    if isinstance(microphone, dict) and microphone.get("check") == "silent":
        # A presence this integration does not know still reports the check.
        assert _microphone_issue(hass, entry) is not None
    else:
        assert _microphone_issue(hass, entry) is None


@pytest.mark.parametrize(
    ("events", "tail"),
    [
        (
            [
                PipelineEvent(
                    PipelineEventType.INTENT_END,
                    {
                        "intent_output": {
                            "response": {
                                "response_type": "action_done",
                                "speech": {"plain": {"speech": "Done."}},
                            }
                        }
                    },
                ),
            ],
            {"kind": "end", "outcome": "action_done"},
        ),
        (
            [
                PipelineEvent(
                    PipelineEventType.INTENT_END,
                    {
                        "intent_output": {
                            "response": {
                                "response_type": "error",
                                "data": {"code": "no_intent_match"},
                            }
                        }
                    },
                ),
            ],
            {"kind": "end", "outcome": "error", "code": "no_intent_match"},
        ),
        (
            [
                PipelineEvent(
                    PipelineEventType.ERROR, {"code": "stt-no-text-recognized"}
                )
            ],
            {"kind": "end", "code": "stt-no-text-recognized"},
        ),
    ],
)
async def test_the_end_event_says_how_the_turn_ended(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
    pipeline: FakePipeline,
    events: list[PipelineEvent],
    tail: dict[str, Any],
) -> None:
    pipeline.events = [*events, PipelineEvent(PipelineEventType.RUN_END)]
    panel, _entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    run_id, handler = await _run(panel, "hey_jarvis")
    await panel.client.send_bytes(bytes([handler]))

    assert (await _turn_events(panel, run_id))[-1] == tail


async def test_central_voice_settings_refuse_the_satellites_own_wake_word_choice(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    _panel, entity_id = await _ready(
        hass, hass_ws_client, hass_read_only_access_token, entry
    )
    await async_get_shared_settings(hass).async_set_voice(wake_words=["okay_nabu"])
    admin = await hass_ws_client(hass)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_set_voice_wake_words",
        AsyncMock(),
    ) as written:
        response = await _send(
            admin,
            {
                "type": "assist_satellite/set_wake_words",
                "entity_id": entity_id,
                "wake_word_ids": ["hey_jarvis"],
            },
        )
    assert response["success"] is False, response
    # Translated, and names where the words are chosen instead.
    assert "All panels" in response["error"]["message"], response
    written.assert_not_awaited()


async def test_a_central_word_still_installing_is_not_offered_as_active(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    reported = await panel.configure(
        active=["okay_nabu", "nocturna"], central=True, missing=["nocturna"]
    )
    assert reported["success"], reported
    # A word neither held nor installing is still refused.
    refused = await panel.configure(active=["okay_nabu", "nocturna"], missing=[])
    assert refused["success"] is False
    assert (
        await panel.configure(
            active=["okay_nabu", "nocturna"], central=True, missing=["nocturna"]
        )
    )["success"]
    await hass.async_block_till_done()
    voice = async_get_sessions(hass).get(entry.entry_id).voice
    assert (voice.central, voice.missing) == (True, ("nocturna",))
    admin = await hass_ws_client(hass)
    configuration = await _send(
        admin,
        {
            "type": "assist_satellite/get_configuration",
            "entity_id": _satellite(hass, entry),
        },
    )
    assert configuration["result"]["active_wake_words"] == ["okay_nabu"]


async def test_the_support_report_shows_the_voice_setting_panel_assistant_holds(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    entry: MockConfigEntry,
) -> None:
    """A report says whether the panel's voice setting arrived, and what it said.

    The permissions Repair judges the microphone by this setting; a report
    without it cannot tell voice on from a setting that never arrived.
    """
    from custom_components.panel_assistant.panel_report import panel_report_copy

    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token)
    assert "panel.transport.voice: null" in panel_report_copy(hass, entry).splitlines()
    assert (
        await panel.configure(
            enabled=False,
            microphone={"presence": "unproven", "check": "no_audio", "detail": "EIO"},
        )
    )["success"]
    lines = panel_report_copy(hass, entry).splitlines()
    for line in (
        "panel.transport.voice.enabled: False",
        "panel.transport.voice.microphone.presence: unproven",
        "panel.transport.voice.microphone.check: no_audio",
    ):
        assert line in lines, line
    # The capture error is the panel's own text: only its Repair says it.
    assert not any("EIO" in line for line in lines)
