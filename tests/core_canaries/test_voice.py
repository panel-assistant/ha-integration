"""The private parts of Home Assistant behind Assist voice control.

A turn here runs through Home Assistant's real voice pipeline; only the speech
engines and the conversation agent, which owners install, are made up.
"""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.components import conversation, labs, stt, tts
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent, llm
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

from . import core_part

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


type Connect = Callable[[], Awaitable[SimpleNamespace]]


@pytest.fixture
def connect(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    hass_read_only_user: Any,
) -> Connect:
    """Connect a panel to the real pipeline; called where a failure is explained."""

    async def _connect() -> SimpleNamespace:
        from homeassistant.components import assist_pipeline
        from homeassistant.helpers.entity_component import DATA_INSTANCES

        from custom_components.panel_assistant.voice import satellites
        from tests import test_native, test_voice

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


async def _write_with_agent(hass: HomeAssistant) -> None:
    from homeassistant.components import assist_pipeline

    await assist_pipeline.async_update_pipeline(
        hass,
        assist_pipeline.async_get_pipelines(hass)[0],
        conversation_engine="conversation.agent",
    )


async def test_what_was_heard(connect: Connect) -> None:
    with core_part(
        "assist_pipeline event STT_END data stt_output.text",
        used_in="assist_satellite.py",
        owners_lose="their words shown on the panel during Assist voice control",
    ):
        panel = await connect()
        events = await panel.say("tell me a joke")
        assert {"kind": "transcript", "text": "tell me a joke"} in events


async def test_how_the_turn_ended(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "assist_pipeline event INTENT_END data intent_output",
        used_in="assist_satellite.py",
        owners_lose="the reply's text on the panel, whether the request worked,"
        " and answering a question without the wake word",
    ):
        panel = await connect()
        events = await panel.say("tell me a joke")
        final = [event for event in events if event.get("final")]
        assert len(final) == 1 and final[0]["text"]
        assert events[-1]["outcome"] == "error" and events[-1]["code"]
        await _write_with_agent(hass)
        events = await panel.say("is everything shut", continued=True)
        assert events[-1]["continue_conversation"] is True


async def test_the_spoken_reply(connect: Connect) -> None:
    with core_part(
        "assist_pipeline event TTS_END data tts_output.url",
        used_in="assist_satellite.py",
        owners_lose="every spoken reply from Assist voice control",
    ):
        panel = await connect()
        events = await panel.say("tell me a joke")
        plays = [event for event in events if event["kind"] == "play"]
        assert len(plays) == 1
        assert plays[0]["url"].startswith("/api/tts_proxy/")


async def test_the_reply_being_written(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "assist_pipeline event INTENT_PROGRESS data chat_log_delta",
        used_in="assist_satellite.py",
        owners_lose="an AI agent's reply appearing on the panel as it is written",
    ):
        panel = await connect()
        await _write_with_agent(hass)
        events = await panel.say("is everything shut")
        assert {"kind": "reply", "text": LONG_REPLY, "final": False} in events


async def test_the_reply_spoken_early(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "assist_pipeline events RUN_START data tts_output.stream_response and"
        " INTENT_PROGRESS data tts_start_streaming",
        used_in="assist_satellite.py",
        owners_lose="long AI replies being spoken before they are fully written",
    ):
        panel = await connect()
        await _write_with_agent(hass)
        events = await panel.say("is everything shut")
        kinds = [(event["kind"], event.get("final")) for event in events]
        assert kinds.index(("play", None)) < kinds.index(("reply", True))


async def test_why_the_turn_failed(connect: Connect) -> None:
    with core_part(
        "assist_pipeline event ERROR data code",
        used_in="assist_satellite.py",
        owners_lose="the panel saying why it could not answer",
    ):
        panel = await connect()
        events = await panel.say(None)
        assert {"kind": "error", "code": "stt-no-text-recognized"} in events


async def test_the_state_while_replying(connect: Connect) -> None:
    with core_part(
        "assist_satellite.entity.AssistSatelliteState",
        used_in="assist_satellite.py",
        owners_lose="Assist voice control; without the right state, the room's"
        " music turned down until the reply has played",
    ):
        from homeassistant.components.assist_satellite.entity import (
            AssistSatelliteState,
        )

        panel = await connect()
        await panel.say("tell me a joke")
        assert panel.entity.state == AssistSatelliteState.RESPONDING


async def test_a_reply_already_ended(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "AssistSatelliteEntity._set_state",
        used_in="assist_satellite.py",
        owners_lose="the panel going back to idle after a reply it finished early",
    ):
        from homeassistant.components.assist_satellite.entity import (
            AssistSatelliteState,
        )

        panel = await connect()
        for state in (AssistSatelliteState.RESPONDING, AssistSatelliteState.IDLE):
            panel.entity._set_state(state)
            assert hass.states.get(panel.entity_id).state == state


async def test_the_assistant_of_the_wake_word(
    hass: HomeAssistant, connect: Connect
) -> None:
    with core_part(
        "AssistSatelliteEntity._resolve_pipeline",
        used_in="assist_satellite.py",
        owners_lose="a different assistant for each wake word",
    ):
        from homeassistant.components import assist_pipeline

        panel = await connect()
        german = await assist_pipeline.async_create_default_pipeline(
            hass, "stt.ears", "tts.mouth", "German"
        )
        assert german is not None
        await assist_pipeline.async_update_pipeline(hass, german, stt_language="de")
        await panel.say("hallo", pipeline_id=german.id)
        assert panel.ears.language == "de"


def test_our_names_leave_the_base_class_alone() -> None:
    with core_part(
        "the underscore names of AssistSatelliteEntity",
        used_in="assist_satellite.py",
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
    with core_part(
        "AssistSatelliteEntity.async_internal_announce",
        used_in="assist_satellite.py",
        owners_lose="voice timers ringing on the panel",
    ):
        from homeassistant.components.intent import TimerEventType, TimerInfo

        panel = await connect()
        timer = TimerInfo(
            id="1",
            name="pasta",
            seconds=1,
            device_id=None,
            start_hours=None,
            start_minutes=None,
            start_seconds=1,
            created_at=0,
            updated_at=0,
            language="en",
        )
        panel.entity._timer_event(TimerEventType.FINISHED, timer)
        async with asyncio.timeout(5):
            event = (await panel.panel.receive())["event"]
        assert (event["kind"], event["message"]) == ("voice_announce", "pasta")
        assert event["url"].startswith("/api/tts_proxy/")
        assert "timer_finished.flac" in event["preannounce_url"]


async def test_one_announcement_to_several_panels(
    hass: HomeAssistant, connect: Connect
) -> None:
    with core_part(
        "Entity._context",
        used_in="assist_satellite.py and media_player.py",
        owners_lose="one announcement playing in step on several panels",
    ):
        panel = await connect()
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
        async with asyncio.timeout(5):
            event = (await panel.panel.receive())["event"]
        assert panel.entity._context.id == context.id
        panel.entity.async_played(event["announce_id"], None)
        await call


@pytest.mark.skipif(CORE < (2026, 11), reason="Home Assistant re-adds the entity")
async def test_renaming_the_entity(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "Entity.async_entity_id_changed",
        used_in="assist_satellite.py",
        owners_lose="announcements and timers in progress when they rename the"
        " panel's Assist entity",
    ):
        from homeassistant.helpers.entity import Entity

        assert callable(Entity.async_entity_id_changed)
        panel = await connect()
        renamed = "assist_satellite.renamed"
        er.async_get(hass).async_update_entity(panel.entity_id, new_entity_id=renamed)
        await hass.async_block_till_done()
        assert panel.entity.entity_id == renamed
        assert hass.states.get(renamed).state == "idle"


async def _add_voice_app(hass: HomeAssistant) -> TestServer:
    """Home Assistant's voice app, which knows "Hey Jarvis" and never hears it."""

    async def info(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "name": "app",
                "version": "1",
                "api_version": 1,
                "wake_words": [{"id": "hey_jarvis"}],
            }
        )

    async def run(request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.receive()
        await socket.send_json({"type": "wake-word-rejected", "wake_word_output": {}})
        async for _ in socket:
            pass
        return socket

    app = web.Application()
    app.add_routes([web.get("/info", info), web.get("/run", run)])
    server = TestServer(app)
    await server.start_server()
    assert await async_setup_component(hass, "labs", {})
    await labs.async_update_preview_feature(
        hass, "voice_support", "next_generation_voice", True
    )
    entry = MockConfigEntry(
        domain="voice_support", data={"host": server.host, "port": server.port}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return server


@pytest.mark.skipif(CORE < (2026, 12), reason="Home Assistant has no voice app")
async def test_which_wake_words_are_checked(
    hass: HomeAssistant, connect: Connect
) -> None:
    with core_part(
        "voice_support.async_on_wake_words_changed and async_verifies_wake_word",
        used_in="assist_satellite.py",
        owners_lose="Home Assistant checking the wake word a panel heard",
    ):
        panel = await connect()
        await panel.panel.configure(active=["hey_jarvis"])
        server = await _add_voice_app(hass)
        await panel.say("hello")
        await server.close()
        assert panel.panel.verification == [{"hey_jarvis": "Hey Jarvis"}]


@pytest.mark.skipif(CORE < (2026, 12), reason="Home Assistant has no voice app")
async def test_a_wake_word_nobody_said(hass: HomeAssistant, connect: Connect) -> None:
    with core_part(
        "PipelineEventType.WAKE_WORD_REJECTED and the wake_word_audio_ms argument"
        " of async_accept_pipeline_from_satellite",
        used_in="assist_satellite.py",
        owners_lose="false wake-ups ending quietly instead of listening on",
    ):
        panel = await connect()
        server = await _add_voice_app(hass)
        events = await panel.say("hello", wake_word_audio_ms=100)
        await server.close()
        assert events == [{"kind": "end", "outcome": "wake_word_rejected"}]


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


@pytest.mark.skipif(CORE < (2026, 11), reason="Home Assistant takes a plain reply")
async def test_the_reply_to_an_agent(hass: HomeAssistant) -> None:
    with core_part(
        "helpers.llm.ToolResult",
        used_in="llm.py",
        owners_lose="AI agents running panel commands, refused from 2027.11",
    ):
        from custom_components.panel_assistant.llm import PanelCommandTool
        from custom_components.panel_assistant.voice_commands import (
            async_setup_voice_commands,
        )

        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "conversation", {})
        await async_setup_voice_commands(hass)
        result = await PanelCommandTool("back").async_call(
            hass,
            llm.ToolInput(tool_name="panel_assistant__back", tool_args={}),
            llm.LLMContext(
                platform="test",
                context=Context(),
                language="en",
                assistant="conversation",
                device_id=None,
            ),
        )
        assert isinstance(result, llm.ToolResult)
        assert result.data["success"] is False
