"""Panel notification audio through the notify service and live transport."""

import asyncio
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from homeassistant.components import tts
from homeassistant.components.assist_pipeline import async_update_pipeline
from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline
from homeassistant.components.assist_satellite import const as assist_satellite_const
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .test_ha_facts import _pipelines
from .test_native import _setup
from .test_notifications import ACTIONS_PANEL, _assert_rejected_payload, _service
from .test_transport import WsClientFactory, _receive, _send
from .test_transport_commands import _call, _connect
from .test_voice import _configuration


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"message": "x", "data": {"sound": "default"}}, "unsupported"),
        ({"message": "x", "data": {"tts_text": "text"}}, "unsupported"),
        ({"message": "TTS"}, "invalid"),
        ({"message": "TTS", "data": {"tts_text": "   "}}, "invalid"),
        ({"message": "TTS", "data": {"tts_text": "🙂" * 513}}, "invalid"),
        ({"message": "x", "data": {"push": {"sound": ["default"]}}}, "invalid"),
        ({"message": "x", "data": {"push": {"sound": "a" * 129}}}, "invalid"),
        ({"message": "x", "data": {"push": {"sound": "/api/tts_proxy/x"}}}, "invalid"),
        (
            {"message": "x", "data": {"push": {"sound": "https://example.com/x"}}},
            "invalid",
        ),
        (
            {
                "message": "x",
                "data": {"push": {"sound": {"name": "default", "volume": 2}}},
            },
            "invalid",
        ),
    ],
)
async def test_invalid_audio_payloads_never_leave_ha(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    payload: dict[str, Any],
    error: str,
) -> None:
    await _assert_rejected_payload(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        payload,
        error,
    )


@pytest.mark.parametrize(
    ("options", "hello_audio", "rich", "chime"),
    [
        ({}, True, True, False),
        ({"sound": "default"}, True, True, True),
        ({"sound": "Door Bell.caf"}, True, True, True),
        ({"sound": {"name": "default", "critical": 1}}, True, True, True),
        ({"interruption-level": "time-sensitive"}, True, True, True),
        ({"interruption-level": "critical"}, True, True, True),
        (
            {
                "interruption-level": "critical",
                "sound": {
                    "name": "default",
                    "critical": 1,
                    "volume": 0.4,
                },
            },
            True,
            True,
            True,
        ),
        ({"interruption-level": "critical"}, False, True, False),
        ({"interruption-level": "critical"}, True, False, False),
    ],
)
async def test_audio_uses_the_live_rich_panel_opt_in_and_keeps_the_existing_card(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    options: dict[str, Any],
    hello_audio: bool,
    rich: bool,
    chime: bool,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=ACTIONS_PANEL if rich else ["state", "notifications_v2"],
        **({"notification_audio": True} if hello_audio else {}),
    )
    card = {
        "message": "Front door",
        "prominence": options.get("interruption-level", "passive"),
    }
    call = _call(
        hass,
        "notify",
        _service(entry),
        {"message": "Front door", "data": {"push": options, "ttl": 1}},
    )
    event = (await _receive(panel.client))["event"]
    assert event["kind"] == "notification"
    assert event["session"] == panel.token
    assert 0 < event["deadline_ms"] <= 1000
    assert event["notification"] == {"id": event["command_id"], **card}
    if chime:
        assert event["audio"] == {"type": "chime"}
    else:
        assert "audio" not in event
    await panel.answer(event["command_id"], "applied")
    await call

    viewer = await hass_ws_client(hass)
    pending = (await _send(viewer, {"type": "persistent_notification/get"}))["result"]
    assert [(record["notification_id"], record["message"]) for record in pending] == [
        (event["command_id"], "Front door")
    ]


@pytest.mark.parametrize("selection", ["selected", "gone", "no_engine"])
async def test_spoken_notify_uses_first_active_wake_words_pipeline_and_has_no_card(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    selection: str,
    tmp_path: Path,
) -> None:
    # Home Assistant converts through an ffmpeg program the CI image does not
    # carry; stand in for that one external program only.
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.write_text(
        """#!/bin/sh
case "$*" in
  -version) echo "ffmpeg version 7.0" ;;
  *"-f flac "*"-f mp3 "*) cat > /dev/null; printf "converted mp3" ;;
  *) exit 1 ;;
esac
"""
    )
    ffmpeg.chmod(0o755)
    assert await async_setup_component(
        hass, "ffmpeg", {"ffmpeg": {"ffmpeg_bin": str(ffmpeg)}}
    )
    await _pipelines(hass)
    entry = await _setup(hass, hass_read_only_user.id)
    admin = await hass_ws_client(hass)
    preferred = async_get_pipeline(hass)
    await async_update_pipeline(
        hass, preferred, tts_engine="tts.default", tts_language="en", tts_voice="Lily"
    )
    fields = async_get_pipeline(hass).to_json()
    del fields["id"]
    created = await _send(
        admin,
        {
            **fields,
            "type": "assist_pipeline/pipeline/create",
            "name": "Kitchen",
            "tts_engine": None if selection == "no_engine" else "tts.kitchen",
            "tts_language": "fr",
            "tts_voice": "Camille",
        },
    )
    assert created["success"], created
    kitchen = created["result"]["id"]
    panel = await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=[*ACTIONS_PANEL, "voice"],
        notification_audio=True,
    )
    # Only the first active wake word's mapping applies, even with voice off.
    await panel.client.send_json_auto_id(
        _configuration(
            panel.token,
            enabled=False,
            pipelines={
                "okay_nabu": "gone" if selection == "gone" else kitchen,
                "hey_jarvis": preferred.id,
            },
        ),
    )
    # The voice configuration can send color updates before its acknowledgement.
    while (reply := await _receive(panel.client))["type"] != "result":
        assert reply["event"]["kind"] == "voice_colors", reply
    assert reply["success"], reply
    await hass.async_block_till_done()
    await panel.client.send_json_auto_id({"type": "ping"})
    while (reply := await _receive(panel.client))["type"] != "pong":
        assert reply["event"]["kind"] == "voice_colors", reply

    # Replace only the synthesis provider. Core creates, signs via the
    # integration's request, transcodes and serves the real proxy stream.
    sample_path = (
        Path(__file__).parents[1]
        / "custom_components/panel_assistant/static/timer_finished.flac"
    )
    sample = await hass.async_add_executor_job(sample_path.read_bytes)
    synthesis_started = asyncio.Event()
    release_synthesis = asyncio.Event()

    async def synthesize(*_: Any) -> tuple[str, bytes]:
        synthesis_started.set()
        if selection == "selected":
            async with asyncio.timeout(5):
                await release_synthesis.wait()
        return "flac", sample

    class Provider(tts.Provider):
        supported_languages: ClassVar[list[str]] = ["en", "fr"]
        supported_options: ClassVar[list[str]] = [tts.ATTR_VOICE]

        def __init__(self, name: str) -> None:
            self.name = name
            self.synthesize = AsyncMock(side_effect=synthesize)

        async def async_get_tts_audio(
            self, message: str, language: str, options: dict[str, Any]
        ) -> Any:
            return await self.synthesize(message, language, options)

    providers = {name: Provider(name) for name in ("tts.default", "tts.kitchen")}
    expected_pending: list[str] = []

    with patch.object(
        tts, "get_engine_instance", side_effect=lambda _, e: providers.get(e)
    ):
        call = _call(
            hass,
            "notify",
            _service(entry),
            {
                "message": "TTS",
                "title": "Ignored visual title",
                "data": {
                    "tts_text": "The laundry is ready",
                    "push": {"interruption-level": "critical"},
                    "ttl": 1,
                },
            },
        )
        if selection == "no_engine":
            await call
            await panel.nothing_sent()
            for provider in providers.values():
                provider.synthesize.assert_not_called()
        else:
            event = (await _receive(panel.client))["event"]
            assert event["kind"] == "notification"
            assert 0 < event["deadline_ms"] <= 1000
            assert event["notification"] == {
                "id": event["command_id"],
                "prominence": "critical",
            }
            assert event["audio"]["type"] == "speech"
            path = event["audio"]["path"]
            assert "laundry" not in str(event)
            parsed = urlsplit(path)
            assert parsed.scheme == parsed.netloc == ""
            assert parsed.path.startswith("/api/tts_proxy/")
            assert parsed.path.endswith(".mp3")
            # As loud as Home Assistant makes the panel's own voice replies.
            stream = tts.async_get_stream(hass, parsed.path.rsplit("/", 1)[1])
            assert stream is not None
            assert stream.options.get("preferred_gain") == getattr(
                assist_satellite_const, "SPEECH_GAIN_DB", None
            )
            claims = jwt.decode(
                parse_qs(parsed.query)["authSig"][0],
                options={"verify_signature": False},
            )
            session_claims = jwt.decode(
                hass_read_only_access_token,
                options={"verify_signature": False},
            )
            assert claims["path"] == parsed.path
            assert claims["iss"] == session_claims["iss"]
            assert claims["exp"] - claims["iat"] == 1
            if selection == "selected":
                async with asyncio.timeout(5):
                    await synthesis_started.wait()
                latest = _call(
                    hass,
                    "notify",
                    _service(entry),
                    {"message": "Newer alert", "data": {"push": {"sound": "default"}}},
                )
                newer = (await _receive(panel.client))["event"]
                assert newer["notification"]["message"] == "Newer alert"
                assert newer["audio"] == {"type": "chime"}
                await panel.answer(newer["command_id"], "applied")
                await latest
                expected_pending.append(newer["command_id"])
                release_synthesis.set()
            http = await hass_client_no_auth()
            async with http.get(path) as response:
                assert response.status == 200
                assert response.content_type == "audio/mpeg"
                assert await response.read() == b"converted mp3"
            expected = (
                ("tts.default", "en", "Lily")
                if selection == "gone"
                else ("tts.kitchen", "fr", "Camille")
            )
            providers[expected[0]].synthesize.assert_awaited_once_with(
                "The laundry is ready",
                expected[1],
                {tts.ATTR_VOICE: expected[2]},
            )
            await panel.answer(event["command_id"], "applied")
            await call
    pending = (await _send(admin, {"type": "persistent_notification/get"}))["result"]
    assert [record["notification_id"] for record in pending] == expected_pending


async def test_unsynced_and_disconnected_speech_never_replays_on_replacement_session(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _pipelines(hass)
    entry = await _setup(hass, hass_read_only_user.id)
    speech = {"message": "TTS", "data": {"tts_text": "One live attempt", "ttl": 0}}
    with patch.object(tts, "async_create_stream") as create:
        await _call(hass, "notify", _service(entry), speech)
        panel = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            capabilities=ACTIONS_PANEL,
            sync=False,
            notification_audio=True,
        )
        await _call(hass, "notify", _service(entry), speech)
        await panel.sync(hass)
        await panel.nothing_sent()
        await panel.client.close()
        await hass.async_block_till_done()
        await _call(hass, "notify", _service(entry), speech)
        replacement = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            capabilities=ACTIONS_PANEL,
            notification_audio=True,
        )
        await replacement.nothing_sent()
        create.assert_not_called()

    viewer = await hass_ws_client(hass)
    assert (await _send(viewer, {"type": "persistent_notification/get"}))[
        "result"
    ] == []
