"""The private parts of Home Assistant behind Assist voice control.

A turn here runs through Home Assistant's real voice pipeline; only the speech
engines and the conversation agent, which owners install, are made up.
"""

import asyncio
import time
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import conversation, labs, stt, tts
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

from . import core_part

voice_part = partial(core_part, used_in="assist_satellite.py")
CORE = (MAJOR_VERSION, MINOR_VERSION)
# Longer than the 60 characters after which Home Assistant speaks a reply early.
LONG_REPLY = f"{'The garage door has been open since noon today. ' * 2}Close it?"


class _Ears(stt.SpeechToTextEntity):
    """Hears whatever the test says, in English or German."""

    _attr_name = "ears"
    supported_languages = ("en", "de")
    supported_formats = (stt.AudioFormats.WAV,)
    supported_codecs = (stt.AudioCodecs.PCM,)
    supported_bit_rates = (stt.AudioBitRates.BITRATE_16,)
    supported_sample_rates = (stt.AudioSampleRates.SAMPLERATE_16000,)
    supported_channels = (stt.AudioChannels.CHANNEL_MONO,)
    heard: str | None = None
    language: str | None = None

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> stt.SpeechResult:
        self.language = metadata.language
        async for _ in stream:
            pass
        return stt.SpeechResult(self.heard, stt.SpeechResultState.SUCCESS)


class _Mouth(tts.TextToSpeechEntity):
    """Speaks while the agent is still writing."""

    _attr_name = "mouth"
    _attr_default_language = "en"
    _attr_supported_languages = ("en",)

    async def async_stream_tts_audio(
        self, request: tts.TTSAudioRequest
    ) -> tts.TTSAudioResponse:
        raise NotImplementedError  # nothing here fetches the audio


class _Agent(conversation.ConversationEntity):
    """Writes a long reply piece by piece, ending in a question."""

    _attr_name = "agent"
    _attr_supports_streaming = True
    supported_languages = "*"

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        async def deltas() -> AsyncIterator[Any]:
            yield {"role": "assistant"}
            yield {"content": LONG_REPLY}

        async for _ in chat_log.async_add_delta_content_stream(
            self.entity_id, deltas()
        ):
            pass
        return conversation.async_get_result_from_chat_log(user_input, chat_log)


type Connect = Callable[..., Awaitable[SimpleNamespace]]


@pytest.fixture
def connect(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> Connect:
    """Connect a panel to the real pipeline, answered by the agent if asked."""

    async def _connect(**pipeline: str) -> SimpleNamespace:
        from homeassistant.components import assist_pipeline
        from homeassistant.helpers.entity_component import DATA_INSTANCES

        from custom_components.panel_assistant.voice import satellites
        from tests import test_native, test_voice

        # Its five seconds for each message are too few on a busy machine.
        patient = partial(test_voice._receive, receive_timeout=30)
        monkeypatch.setattr(test_voice, "_receive", patient)
        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "assist_pipeline", {})
        ears = _Ears()
        engines = {"stt": ears, "tts": _Mouth(), "conversation": _Agent()}
        for domain, engine in engines.items():
            await hass.data[DATA_INSTANCES][domain].async_add_entities([engine])
        await assist_pipeline.async_update_pipeline(
            hass,
            assist_pipeline.async_get_pipelines(hass)[0],
            stt_engine="stt.ears",
            stt_language="en",
            tts_engine="tts.mouth",
            tts_language="en",
            **pipeline,
        )
        entry = await test_native._setup(hass, hass_read_only_user.id)
        panel, entity_id = await test_voice._ready(
            hass, hass_ws_client, hass_read_only_access_token, entry
        )

        async def say(heard: str | None, **run: Any) -> list[dict[str, Any]]:
            """Say it to the panel; return what the panel is told of the turn."""
            ears.heard = heard
            run_id, handler = await test_voice._run(panel, "hey_jarvis", **run)
            for frame in (bytes(3200), b""):
                await panel.client.send_bytes(bytes([handler]) + frame)
            return await test_voice._turn_events(panel, run_id)

        return SimpleNamespace(
            say=say,
            ears=ears,
            panel=panel,
            entity=satellites(hass)[entry.entry_id],
            entity_id=entity_id,
        )

    return _connect


async def test_what_was_heard(connect: Connect) -> None:
    panel = await connect()
    with voice_part(
        "assist_pipeline event STT_END data stt_output.text",
        owners_lose="their words shown on the panel during Assist voice control",
    ):
        events = await panel.say("tell me a joke")
        assert {"kind": "transcript", "text": "tell me a joke"} in events


async def test_how_the_turn_ended(connect: Connect) -> None:
    panel = await connect()
    with voice_part(
        "assist_pipeline event INTENT_END data intent_output.response",
        owners_lose="the reply's text on the panel and whether the request worked",
    ):
        events = await panel.say("tell me a joke")
        [final] = [event for event in events if event.get("final")]
        assert final["text"]
        assert events[-1]["outcome"] == "error" and events[-1]["code"]


async def test_a_question_back(connect: Connect) -> None:
    panel = await connect(conversation_engine="conversation.agent")
    with voice_part(
        "assist_pipeline event INTENT_END data intent_output.continue_conversation",
        owners_lose="answering a question without the wake word",
    ):
        events = await panel.say("is everything shut")
        assert events[-1]["continue_conversation"] is True


async def test_the_spoken_reply(connect: Connect) -> None:
    panel = await connect()
    with voice_part(
        "assist_pipeline event TTS_END data tts_output.url",
        owners_lose="every spoken reply that Home Assistant does not start early,"
        " such as any short one",
    ):
        events = await panel.say("tell me a joke")
        [play] = [event for event in events if event["kind"] == "play"]
        assert play["url"].startswith("/api/tts_proxy/")


async def test_the_reply_being_written(connect: Connect) -> None:
    panel = await connect(conversation_engine="conversation.agent")
    with voice_part(
        "assist_pipeline event INTENT_PROGRESS data chat_log_delta",
        owners_lose="an AI agent's reply appearing on the panel as it is written",
    ):
        events = await panel.say("is everything shut")
        assert {"kind": "reply", "text": LONG_REPLY, "final": False} in events


async def test_the_reply_spoken_early(connect: Connect) -> None:
    panel = await connect(conversation_engine="conversation.agent")
    with voice_part(
        "assist_pipeline events RUN_START data tts_output.stream_response and"
        " INTENT_PROGRESS data tts_start_streaming",
        owners_lose="long AI replies being spoken before they are fully written",
    ):
        events = await panel.say("is everything shut")
        kinds = [(event["kind"], event.get("final")) for event in events]
        assert kinds.index(("play", None)) < kinds.index(("reply", True))


async def test_why_the_turn_failed(connect: Connect) -> None:
    panel = await connect()
    with voice_part(
        "assist_pipeline event ERROR data code",
        owners_lose="the panel saying why it could not answer",
    ):
        events = await panel.say(None)
        assert {"kind": "error", "code": "stt-no-text-recognized"} in events


async def test_the_state_of_the_assist_entity(
    hass: HomeAssistant, connect: Connect
) -> None:
    with voice_part(
        "assist_satellite.entity.AssistSatelliteState and"
        " AssistSatelliteEntity._set_state",
        owners_lose="Assist voice control; without the right state, the room's"
        " music staying down until the reply has played, or the panel going back to"
        " idle after it",
    ):
        from homeassistant.components.assist_satellite.entity import (
            AssistSatelliteState,
        )

        panel = await connect()
        await panel.say("tell me a joke")
        assert panel.entity.state == AssistSatelliteState.RESPONDING
        panel.entity._set_state(AssistSatelliteState.IDLE)
        assert hass.states.get(panel.entity_id).state == "idle"


async def test_the_assistant_of_the_wake_word(
    hass: HomeAssistant, connect: Connect
) -> None:
    from homeassistant.components import assist_pipeline

    panel = await connect()
    german = await assist_pipeline.async_create_default_pipeline(
        hass, "stt.ears", "tts.mouth", "German"
    )
    assert german is not None
    await assist_pipeline.async_update_pipeline(hass, german, stt_language="de")
    with voice_part(
        "AssistSatelliteEntity._resolve_pipeline",
        owners_lose="a different assistant for each wake word",
    ):
        await panel.say("hallo", pipeline_id=german.id)
        assert panel.ears.language == "de"


def test_our_names_leave_the_base_class_alone() -> None:
    with voice_part(
        "the underscore names of AssistSatelliteEntity",
        owners_lose="Assist voice control, once Home Assistant takes a name used here",
    ):
        from homeassistant.components.assist_satellite import AssistSatelliteEntity

        from custom_components.panel_assistant.assist_satellite import (
            PanelAssistSatellite,
        )

        ours = {*vars(PanelAssistSatellite), *vars(PanelAssistSatellite("entry"))}
        shared = {
            name
            for name in ours & set(dir(AssistSatelliteEntity))
            if name.startswith("_")
            and "__" not in name
            and not name.startswith(("_attr_", "_abc_"))
        }
        assert shared == {"_resolve_pipeline"}


async def test_a_ringing_timer(connect: Connect) -> None:
    panel = await connect()
    with voice_part(
        "AssistSatelliteEntity.async_internal_announce",
        owners_lose="voice timers ringing on the panel",
    ):
        from homeassistant.components.intent import TimerEventType

        timer = SimpleNamespace(id="1", name="pasta")
        panel.entity._timer_event(TimerEventType.FINISHED, timer)
        event = (await panel.panel.receive())["event"]
        assert (event["kind"], event["message"]) == ("voice_announce", "pasta")
        assert event["url"].startswith("/api/tts_proxy/")
        assert "timer_finished.flac" in event["preannounce_url"]


async def test_a_running_timer(hass: HomeAssistant, connect: Connect) -> None:
    await connect()
    with voice_part(
        "TimerManager.timers and TimerInfo",
        owners_lose="the countdown of a voice timer on the panel",
    ):
        from homeassistant.components.intent import TimerInfo
        from homeassistant.components.intent.const import TIMER_DATA

        assert hass.data[TIMER_DATA].timers == {}
        timer = TimerInfo(
            id="1",
            name="pasta",
            seconds=60,
            device_id="device",
            start_hours=None,
            start_minutes=1,
            start_seconds=None,
            created_at=time.monotonic_ns(),
            updated_at=time.monotonic_ns(),
            language="en",
        )
        assert timer.is_active and not timer.conversation_command
        assert timer.seconds_left == 60


async def test_one_announcement_to_several_panels(
    hass: HomeAssistant, connect: Connect
) -> None:
    panel = await connect()
    with core_part(
        "Entity._context",
        used_in="assist_satellite.py and media_player.py",
        owners_lose="one announcement playing in step on several panels",
    ):
        context = Context()
        call = hass.async_create_task(
            hass.services.async_call(
                "assist_satellite",
                "announce",
                {
                    "entity_id": panel.entity_id,
                    "media_id": "http://example.com/bell.mp3",
                    "preannounce": False,
                },
                blocking=True,
                context=context,
            )
        )
        event = (await panel.panel.receive())["event"]
        assert panel.entity._context.id == context.id
        panel.entity.async_played(event["announce_id"], None)
        await call


async def _add_voice_app(hass: HomeAssistant) -> None:
    """Turn on Home Assistant's voice app, which rejects every wake word."""
    from homeassistant.components import voice_support

    async def start(_request: Any, audio: AsyncIterable[bytes]) -> SimpleNamespace:
        async def verdict() -> voice_support.WakeWordRejected:
            async for _ in audio:
                pass
            return voice_support.WakeWordRejected()

        return SimpleNamespace(
            async_stream=lambda: audio,
            async_wake_word=verdict,
            wake_word_timed_out=False,
            async_close=AsyncMock(),
        )

    hass.data[voice_support.DATA_CLIENT] = SimpleNamespace(
        info=None,
        supports_wake_word=lambda phrase: phrase == "Hey Jarvis",
        async_start_run=start,
    )
    assert await async_setup_component(hass, "labs", {})
    await labs.async_update_preview_feature(
        hass, "voice_support", "next_generation_voice", True
    )
    await hass.async_block_till_done()


@pytest.mark.skipif(CORE < (2026, 12), reason="Home Assistant has no voice app")
async def test_which_wake_words_are_checked(
    hass: HomeAssistant, connect: Connect
) -> None:
    with voice_part(
        "voice_support.async_on_wake_words_changed and async_verifies_wake_word",
        owners_lose="Assist voice control entirely without the first, as the panel's"
        " Assist entity does not load; without the second, wake words being checked,"
        " and Assist voice control when it is turned on later",
    ):
        panel = await connect()
        await panel.panel.configure(active=["hey_jarvis"])
        # Only the change after this reaches a panel that is already connected.
        await _add_voice_app(hass)
        # Its answer comes after the events already sent to the panel.
        await panel.panel.send(
            {"type": "panel_assistant/voice_played", "session": panel.panel.token}
        )
        assert panel.panel.verification == [{"hey_jarvis": "Hey Jarvis"}]


@pytest.mark.skipif(CORE < (2026, 12), reason="Home Assistant has no voice app")
async def test_a_wake_word_nobody_said(hass: HomeAssistant, connect: Connect) -> None:
    panel = await connect()
    await _add_voice_app(hass)
    with voice_part(
        "PipelineEventType.WAKE_WORD_REJECTED and the wake_word_audio_ms argument"
        " of async_accept_pipeline_from_satellite",
        owners_lose="the panel being told that a wake-up was a false one; without the"
        " argument, every turn whose wake word Home Assistant checks",
    ):
        events = await panel.say("hello", wake_word_audio_ms=100)
        assert events == [{"kind": "end", "outcome": "wake_word_rejected"}]


@pytest.mark.skipif(CORE < (2026, 12), reason="Home Assistant has no voice app")
async def test_a_wake_word_somebody_said(hass: HomeAssistant, connect: Connect) -> None:
    panel = await connect()
    ring = asyncio.Event()
    panel.entity._ring_stopped = ring
    panel.entity._ring_ids.add("ring")
    with voice_part(
        "PipelineEventType.WAKE_WORD_END for a wake word a panel heard",
        owners_lose="a ringing timer stopping when they speak to the panel",
    ):
        await panel.say("hello", wake_word_audio_ms=100)
        assert ring.is_set()


async def test_the_preferred_assistant(hass: HomeAssistant) -> None:
    with core_part(
        "assist_pipeline.pipeline.async_get_pipeline",
        used_in="assist_satellite.py, ha_facts.py and notifications.py",
        owners_lose="Assist voice control, spoken notifications and the panel's"
        " list of assistants",
    ):
        from custom_components.panel_assistant.ha_facts import _pipelines

        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "assist_pipeline", {})
        facts = _pipelines(hass)
        assert facts["preferred_pipeline"] == facts["pipelines"][0]["id"]


class _Live(conversation.ConversationEntity):
    """An agent that takes the owner's voice and answers in its own."""

    _attr_name = "live"
    _attr_supported_features = conversation.ConversationEntityFeature(2 | 4)
    supported_languages = "*"

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        raise NotImplementedError


@pytest.mark.skipif(CORE < (2027, 1), reason="Home Assistant offers no such assistant")
async def test_an_assistant_that_hears_and_speaks_by_itself(
    hass: HomeAssistant,
) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "assist_pipeline", {})
    await hass.data[conversation.DATA_COMPONENT].async_add_entities([_Live()])
    with core_part(
        "assist_pipeline.pipeline.async_get_conversation_entity_pipelines",
        used_in="assist_pipelines.py",
        owners_lose="live voice assistants on a panel's Assist buttons and wake words",
    ):
        from custom_components.panel_assistant.assist_satellite import (
            wake_word_pipeline,
        )
        from custom_components.panel_assistant.ha_facts import _pipelines
        from custom_components.panel_assistant.notifications import _speech_pipeline
        from custom_components.panel_assistant.voice_settings import (
            _pipelines as card_pipelines,
        )

        live = "conversation.live"
        assert live in [row["id"] for row in _pipelines(hass)["pipelines"]]
        assert live in [row["id"] for row in card_pipelines(hass)]
        voice: Any = SimpleNamespace(active=("word",), pipelines={"word": live})
        assert wake_word_pipeline(hass, voice) == live
        # It has no voice to lend: a spoken notification takes the preferred one's.
        preferred = _pipelines(hass)["preferred_pipeline"]
        assert _speech_pipeline(hass, voice).id == preferred


async def test_the_panels_own_voice_commands(hass: HomeAssistant) -> None:
    with core_part(
        "conversation.agent_manager.get_agent_manager and its register_trigger",
        used_in="voice_commands.py",
        owners_lose="the panel's own voice commands, such as \"show the cameras"
        ' page" and "go to sleep"',
    ):
        from custom_components.panel_assistant.voice_commands import (
            async_setup_voice_commands,
        )

        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "conversation", {})
        await async_setup_voice_commands(hass)
        result = await conversation.async_converse(
            hass,
            "show the cameras page on the attic panel",
            None,
            Context(),
            language="en",
        )
        speech = result.response.speech["plain"]["speech"]
        assert speech == "No panel is called attic"


async def test_the_screen_by_name(hass: HomeAssistant) -> None:
    with core_part(
        "entity_registry.COMPUTED_NAME",
        used_in="voice_commands.py",
        owners_lose='"turn off the screen" said to the panel',
    ):
        from custom_components.panel_assistant.voice_commands import async_alias_screen

        entity = er.async_get(hass).async_get_or_create(
            "light", DOMAIN, "screen", original_name="Screen"
        )
        er.async_get(hass).async_update_entity(entity.entity_id, name="Attic light")
        hass.states.async_set(entity.entity_id, "on")
        async_alias_screen(hass, entity.entity_id)
        for name in ("Screen", "Attic light"):
            found = intent.async_match_targets(
                hass, intent.MatchTargetsConstraints(name=name)
            )
            assert [state.entity_id for state in found.states] == [entity.entity_id]


async def test_panels_an_agent_may_use(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.exposed_entities.async_should_expose",
        used_in="voice_commands.py",
        owners_lose="AI agents controlling a panel exposed to Assist",
    ):
        from homeassistant.components.homeassistant.exposed_entities import (
            async_expose_entity,
        )

        from custom_components.panel_assistant.voice_commands import panel_exposed

        assert await async_setup_component(hass, "homeassistant", {})
        entry = MockConfigEntry(domain=DOMAIN)
        entry.add_to_hass(hass)
        entity = er.async_get(hass).async_get_or_create(
            "light", DOMAIN, "screen", config_entry=entry
        )
        for exposed in (True, False):
            async_expose_entity(hass, "conversation", entity.entity_id, exposed)
            assert panel_exposed(hass, entry.entry_id, "conversation") is exposed
