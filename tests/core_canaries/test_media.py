"""The private parts of Home Assistant behind panel media and notifications."""

from types import SimpleNamespace
from typing import Any

from homeassistant.components import media_player, tts
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN

from . import core_part


class _Speaker(media_player.MediaPlayerEntity):
    _attr_name = "speaker"
    _attr_state = media_player.MediaPlayerState.PLAYING
    _attr_supported_features = media_player.MediaPlayerEntityFeature.VOLUME_SET
    _attr_volume_level = 0.5
    _attr_volume_step = 0.1


async def test_the_music_put_back_after_a_conversation(hass: HomeAssistant) -> None:
    with core_part(
        "media_player.DATA_COMPONENT",
        used_in="duck.py",
        owners_lose="the room's music returning to its volume after they talk to"
        " a panel",
    ):
        from custom_components.panel_assistant.duck import DATA_COMPONENT, RoomDuck

        assert await async_setup_component(hass, "media_player", {})
        await hass.data[DATA_COMPONENT].async_add_entities([_Speaker()])
        duck = RoomDuck(hass, "entry")
        # Half the player's own volume step still counts as the same level.
        assert duck._at_level("media_player.speaker", 0.46)
        assert not duck._at_level("media_player.speaker", 0.4)


class _Voice(tts.TextToSpeechEntity):
    _attr_name = "voice"
    _attr_default_language = "en"
    _attr_supported_languages = ("en",)
    # Takes the gain itself, so Home Assistant has no audio to convert.
    _attr_supported_options = (tts.ATTR_VOICE, "preferred_gain")

    def get_tts_audio(
        self, message: str, language: str, options: dict[str, Any]
    ) -> tts.TtsAudioType:
        return "mp3", f"{message} {options[tts.ATTR_VOICE]}".encode()


async def test_a_spoken_notification(hass: HomeAssistant, hass_client: Any) -> None:
    with core_part(
        "tts.async_create_stream and the stream it returns",
        used_in="notifications.py",
        owners_lose="notifications the panel speaks aloud",
    ):
        from homeassistant.components import assist_pipeline
        from homeassistant.helpers.entity_component import DATA_INSTANCES

        from custom_components.panel_assistant.notifications import _speech_path

        assert await async_setup_component(hass, "homeassistant", {})
        assert await async_setup_component(hass, "assist_pipeline", {})
        await hass.data[DATA_INSTANCES]["tts"].async_add_entities([_Voice()])
        await assist_pipeline.async_update_pipeline(
            hass,
            assist_pipeline.async_get_pipelines(hass)[0],
            tts_engine="tts.voice",
            tts_language="en",
            tts_voice="Lily",
        )
        path = _speech_path(hass, SimpleNamespace(voice=None), "Laundry")
        assert path is not None
        response = await (await hass_client()).get(path)
        assert await response.read() == b"Laundry Lily"


async def test_a_notify_action_for_each_panel(hass: HomeAssistant) -> None:
    with core_part(
        "notify.legacy.BaseNotificationService, set up by hand",
        used_in="notifications.py",
        owners_lose="sending notifications to a panel",
    ):
        from custom_components.panel_assistant.notifications import (
            async_add_notify_target,
            async_remove_notify_target,
        )

        entry = MockConfigEntry(
            domain=DOMAIN, data={"notification_service_slug": "attic"}
        )
        entry.add_to_hass(hass)
        await async_add_notify_target(hass, entry)
        for service, target in (("attic", {}), ("", {"target": [entry.entry_id]})):
            # Refused without a tag, or unless it names exactly one panel.
            await hass.services.async_call(
                "notify",
                f"{DOMAIN}_{service}".rstrip("_"),
                {"message": "clear_notification", "data": {"tag": "door"}, **target},
                blocking=True,
            )
        async_remove_notify_target(hass, entry.entry_id)
        assert "notify" not in hass.services.async_services()
