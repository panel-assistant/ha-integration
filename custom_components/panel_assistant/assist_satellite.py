"""The panel's Assist satellite entity (see ``voice.py`` for the wire)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import Callable
from typing import Any, Final

from homeassistant.components.assist_pipeline import (
    PipelineEvent,
    PipelineEventType,
)
from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline
from homeassistant.components.assist_satellite import (
    AssistSatelliteAnnouncement,
    AssistSatelliteConfiguration,
    AssistSatelliteEntity,
    AssistSatelliteEntityFeature,
    AssistSatelliteWakeWord,
    SatelliteBusyError,
)
from homeassistant.components.assist_satellite.entity import AssistSatelliteState
from homeassistant.components.intent import (
    TimerEventType,
    TimerInfo,
    async_register_timer_handler,
)
from homeassistant.components.intent.const import TIMER_DATA
from homeassistant.components.media_player.browse_media import (
    async_process_play_media_url,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from yarl import URL

from .assist_pipelines import async_get_pipelines
from .browser_panel import STATIC_URL
from .calls import async_talking
from .client_errors import HaPaneldError, PanelSessionRequiredError
from .const import (
    CONF_FOLLOW_UP,
    CONF_TIMER_RING_MINUTES,
    DEFAULT_TIMER_RING_MINUTES,
    DOMAIN,
)
from .duck import FOLLOW_UP_LIMIT, RoomDuck
from .rest_api_fallback import paired_session_required
from .runtime import HaPaneldConfigEntry
from .shared_settings import async_shared_settings
from .transport_protocol import (
    CAPABILITY_VOICE,
    ERR_PANEL_UNAVAILABLE,
    FEATURE_VOICE_TIMERS,
    FEATURE_WAKE_CLAIM,
    MANAGE_SETTINGS,
)
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
    signal_observations,
    signal_session_changed,
)
from .voice import (
    EVENT_VOICE_ANNOUNCE,
    EVENT_VOICE_COLORS,
    EVENT_VOICE_SHARED_WAKE_WORDS,
    EVENT_VOICE_TIMERS,
    EVENT_VOICE_VERIFICATION,
    OUTCOME_STOPPED,
    PREFERRED_PIPELINE,
    VoiceConfiguration,
    VoiceRun,
    best_heard,
    panel_url,
    pipeline_colors,
    satellite_unique_id,
    satellites,
)
from .voice_stream import (
    OUTCOME_FAILED,
    OUTCOME_PLAYED,
    Listener,
    async_get_voice_stream,
)

# Remove this fallback when the minimum Core version reaches 2026.12.
try:
    from homeassistant.components import voice_support  # type: ignore[attr-defined]
except ImportError:
    voice_support = None

_LOGGER = logging.getLogger(__name__)

# How long an announcement may take to play before Home Assistant gives up.
ANNOUNCE_TIMEOUT: Final = 5 * 60.0

# The Voice Preview Edition's timer sound (see static/THIRD_PARTY.md).
TIMER_FINISHED_URL: Final = f"{STATIC_URL}/timer_finished.flac"
# A finished timer rings until the panel says the owner stopped it, or for as long
# as the panel's options say, with a pause between rings.
RING_PAUSE: Final = 2.0

# The owner's microphone mute, among the states a panel reports.
MICROPHONE_MUTE_CHANNEL: Final = "microphone_mute"


@callback
def wake_word_pipeline(
    hass: HomeAssistant,
    voice: VoiceConfiguration | None,
    wake_word_id: str | None = None,
    *,
    warn: bool = False,
) -> str | None:
    """Return the mapped pipeline, or None to use the preferred pipeline."""
    if voice is None:
        return None
    if wake_word_id is None and voice.active:
        wake_word_id = voice.active[0]
    pipeline_id = voice.pipelines.get(wake_word_id or "", "")
    if not pipeline_id:
        return None
    if any(pipeline.id == pipeline_id for pipeline in async_get_pipelines(hass)):
        return pipeline_id
    if warn:
        _LOGGER.warning(
            "Pipeline %s for wake word %s is gone; using the preferred one",
            pipeline_id,
            wake_word_id,
        )
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the panel's satellite; the platform loads only once it offers voice."""
    async_add_entities([PanelAssistSatellite(entry.entry_id)])


class _RingTooLate(SatelliteBusyError):
    """Somebody spoke to the panel, or took a call at it, before a ring was sent."""

    def __init__(self, state: str) -> None:
        super().__init__()
        self.state = state


class PanelAssistSatellite(AssistSatelliteEntity):
    """A panel that listens for its own wake words and speaks the replies.

    The panel owns its wake words and the pipeline each runs; this entity
    reads them from the panel's session and writes changes back to the
    panel's own settings, so there is one store.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = (
        AssistSatelliteEntityFeature.ANNOUNCE
        | AssistSatelliteEntityFeature.START_CONVERSATION
    )

    def __init__(self, entry_id: str) -> None:
        """Initialize the satellite of one panel entry."""
        self._entry_id = entry_id
        self._attr_unique_id = satellite_unique_id(entry_id)
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})
        self._run: VoiceRun | None = None
        # A reply being prepared for streaming; the turn ends after it is sent.
        self._reply: asyncio.Task[None] | None = None
        # The turn's reply was streamed, so its drain finished it.
        self._reply_streamed = False
        # A TTS reply starts at Core's tts_start_streaming, before TTS_END:
        # the stream URL from RUN_START, whether a reply has started, and the
        # listener whose follow-up INTENT_END decides.
        self._stream_url: str | None = None
        self._reply_started = False
        self._reply_listener: Listener | None = None
        # The reply started at tts_start_streaming, before INTENT_END.
        self._reply_early = False
        # The streamed reply has already ended for this run.
        self._reply_ended = False
        self._reply_run: VoiceRun | None = None
        # The session the turn's reply went to: its end settles the reply.
        self._reply_session: str | None = None
        # Announcements the panel has not finished, with the session each was
        # sent on: one that ends first cannot finish it.
        self._announcements: dict[str, tuple[str, asyncio.Future[bool]]] = {}
        self._continue_conversation = False
        # How the turn ended, sent on its "end" event when known.
        self._outcome: str | None = None
        self._code: str | None = None
        # The reply as the conversation agent writes it, and whose words the
        # latest chat log delta carries.
        self._reply_text = ""
        self._reply_role: str | None = None
        # Last wake word requests, by kind, and colours sent on the session.
        self._wake_words_sent: dict[str, tuple[str, dict[str, str] | list[str]]] = {}
        self._colors_sent: tuple[str, dict[str, str]] | None = None
        self._unregister_timers: Callable[[], None] | None = None
        # The session last told of a running timer: it is told when none is left.
        self._timers_shown: str | None = None
        # Set when the owner stops the timer ringing now, and the task ringing it.
        self._ring_stopped: asyncio.Event | None = None
        self._ring_task: asyncio.Task[None] | None = None
        # Every task still ringing: Core can lose the cancellation of one that a
        # later timer took over.
        self._rings: dict[asyncio.Task[Any] | None, asyncio.Event] = {}
        # The announcements this ring sent; only their stop answers it.
        self._ring_ids: set[str] = set()
        # Wake words heard here, while the panels settle which of them answers.
        self.claims: set[asyncio.Future[bool]] = set()
        # Until when the panel may start to listen for the answer to its question.
        self._answer_until = 0.0
        # The players this panel turns down while it holds a conversation.
        self._duck: RoomDuck

    @property
    def _session(self) -> PanelSession | None:
        session = async_get_sessions(self.hass).get(self._entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            return None
        return session

    @property
    def _voice(self) -> VoiceConfiguration | None:
        session = self._session
        return None if session is None else session.voice

    @property
    def available(self) -> bool:
        """Return whether the panel is connected with its voice assistant turned on."""
        voice = self._voice
        return voice is not None and voice.enabled

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Keep session-owned announcements and device timers through a rename."""
        # Core before 2026.11 has no hook and still removes/re-adds on rename.
        if changed := getattr(super(), "async_entity_id_changed", None):
            changed(old_entity_id)

    async def async_added_to_hass(self) -> None:
        """Follow the panel's session."""
        await super().async_added_to_hass()
        satellites(self.hass)[self._entry_id] = self
        self._duck = RoomDuck(self.hass, self._entry_id)
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_session_changed(self._entry_id), self._session_changed
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_observations(self._entry_id), self._observed
            )
        )
        if voice_support is not None:
            self.async_on_remove(
                voice_support.async_on_wake_words_changed(
                    self.hass, self._sync_verification
                )
            )
        self.async_on_remove(self._stop_timers)
        self._sync_timers()
        self._schedule_colors()
        self._sync_verification()
        best_heard(self.hass).sync()

    async def async_will_remove_from_hass(self) -> None:
        """Stop answering for the panel."""
        if satellites(self.hass).get(self._entry_id) is self:
            del satellites(self.hass)[self._entry_id]
            best_heard(self.hass).sync()
        self._fail_announcements()
        self._duck.release()
        await super().async_will_remove_from_hass()

    @callback
    def _session_changed(self) -> None:
        session = self._session
        self._fail_announcements(None if session is None else session.token)
        if self._reply_session is not None and (
            session is None or session.token != self._reply_session
        ):
            self._reply_lost()
        self.async_write_ha_state()
        self._sync_timers()
        self._schedule_colors()
        self._sync_verification()
        best_heard(self.hass).sync()

    @callback
    def _observed(self, channels: frozenset[str]) -> None:
        if MICROPHONE_MUTE_CHANNEL in channels:
            best_heard(self.hass).sync()

    @callback
    def _sync_verification(self) -> None:
        """Request wake audio only if Core can verify every listening word."""
        session = self._session
        if voice_support is None or session is None or session.voice is None:
            return
        voice = session.voice
        listening = voice.listening if voice.enabled else ()
        words = {w.id: w.phrase for w in voice.wake_words if w.id in listening}
        if not all(
            voice_support.async_verifies_wake_word(self.hass, phrase)
            for phrase in words.values()
        ):
            words = {}
        self._send_wake_words(EVENT_VOICE_VERIFICATION, session, words)

    @callback
    def _send_wake_words(
        self, kind: str, session: PanelSession, words: dict[str, str] | list[str]
    ) -> None:
        """Send one kind of wake word request when it changed on this session."""
        previous = self._wake_words_sent.get(kind)
        if previous == (session.token, words) or (
            not words and (previous is None or previous[0] != session.token)
        ):
            return
        self._wake_words_sent[kind] = (session.token, words)
        session.connection.send_message(
            event_message(session.subscription_id, {"kind": kind, "wake_words": words})
        )

    @property
    def claimable_phrases(self) -> frozenset[str]:
        """The phrases this panel would stay silent on for a better heard one."""
        session = self._session
        if session is None or FEATURE_WAKE_CLAIM not in session.features:
            return frozenset()
        mute = session.observations.get(MICROPHONE_MUTE_CHANNEL)
        if mute is not None and mute.value is True:
            return frozenset()  # it hears nothing, so nobody waits for it
        voice = session.voice
        if voice is None or not voice.enabled:
            return frozenset()
        return frozenset(filter(None, map(voice.phrase, voice.listening)))

    @property
    def in_turn(self) -> bool:
        """Whether the panel is in a conversation or speaking, so claims nothing.

        A turn left on a connection the panel has replaced does not count.
        """
        if self._run is None and self.state == AssistSatelliteState.IDLE:
            return False
        turn = self._run or self._reply_run
        return turn is None or (
            (session := self._session) is not None
            and turn.connection is session.connection
        )

    @callback
    def share_phrases(self, phrases: set[str]) -> None:
        """Tell the panel which of its wake words another in its area shares."""
        if (session := self._session) is None or (voice := session.voice) is None:
            return
        self._send_wake_words(
            EVENT_VOICE_SHARED_WAKE_WORDS,
            session,
            [
                word_id
                for word_id in voice.listening
                if voice.phrase(word_id) in phrases
            ],
        )

    @callback
    def _sync_timers(self) -> None:
        """Take Home Assistant's voice timers only while the panel can ring."""
        if not self.available:
            self._stop_timers()
        elif self.registry_entry is not None and self.registry_entry.device_id:
            # Registering again replaces the same handler.
            self._unregister_timers = async_register_timer_handler(
                self.hass, self.registry_entry.device_id, self._timer_event
            )
        self._send_timers()

    @callback
    def _send_timers(self) -> None:
        """Tell the panel which of its timers run, for the countdown it shows."""
        session = self._session
        if session is None or FEATURE_VOICE_TIMERS not in session.features:
            return
        timers = [
            {"name": timer.name, "seconds_left": timer.seconds_left}
            for timer in self.hass.data[TIMER_DATA].timers.values()
            if self._unregister_timers is not None
            and self.registry_entry is not None
            and timer.device_id == self.registry_entry.device_id
            and timer.is_active
            and not timer.conversation_command
            and timer.seconds_left > 0
        ]
        if not timers and self._timers_shown != session.token:
            return
        self._timers_shown = session.token if timers else None
        session.connection.send_message(
            event_message(
                session.subscription_id,
                {"kind": EVENT_VOICE_TIMERS, "timers": timers},
            )
        )

    @callback
    def _stop_timers(self) -> None:
        if self._unregister_timers is not None:
            self._unregister_timers()
            self._unregister_timers = None
        if self._ring_task is not None:
            self._ring_task.cancel()
        # Nothing tells this of a change from here on, so the panel shows none.
        self._send_timers()

    @callback
    def _timer_event(self, event_type: TimerEventType, timer: TimerInfo) -> None:
        """Show what runs and ring when one finishes; Home Assistant keeps the time."""
        self._send_timers()
        if event_type is TimerEventType.FINISHED:
            # A later timer takes over the ring.
            if self._ring_task is not None:
                self._ring_task.cancel()
            self._ring_stopped = asyncio.Event()
            self._ring_ids = set()
            self._ring_task = self.hass.async_create_background_task(
                self._async_ring(timer, self._ring_stopped),
                f"{self.entity_id}_timer_finished",
                # The ring knows itself by its task, which must be kept first.
                eager_start=False,
            )

    @callback
    def async_call_taken(self) -> None:
        """Whoever takes a call at the panel has heard a ringing timer."""
        if self._ring_stopped is not None and self._ring_ids:
            self._ring_stopped.set()

    @property
    def _turn(self) -> VoiceRun | None:
        """The turn that listens or thinks, or whose reply still plays, if any."""
        return self._run or (self._reply_run if self._reply_started else None)

    def _ring_waits(self, stopped: asyncio.Event) -> bool:
        """Whether a ring now would cut off what somebody says or hears.

        A turn that runs as the timer finishes ends for it, as in Core; one that
        began since does not, nor does one that may begin once the panels settle
        which of them answers, or once a question was asked. Nor does a broadcast
        or any other speech.
        """
        if self.claims or self.hass.loop.time() < self._answer_until:
            return True
        if (turn := self._turn) is not None:
            return turn.ring is stopped
        voice_stream = async_get_voice_stream(self.hass)
        return (
            voice_stream is not None
            and self._session is not None
            and voice_stream.playing(self._session.voice_stream_client_id)
        )

    async def _async_ring(self, timer: TimerInfo, stopped: asyncio.Event) -> None:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        minutes = (entry.options if entry else {}).get(
            CONF_TIMER_RING_MINUTES, DEFAULT_TIMER_RING_MINUTES
        )
        ring = asyncio.current_task()
        self._rings[ring] = stopped
        try:
            async with asyncio.timeout(minutes * 60.0) as limit:
                while self._ring_task is ring and not stopped.is_set():
                    try:
                        if self._ring_waits(stopped):
                            pass
                        elif self._ring_ids and async_talking(
                            self.hass, self._entry_id
                        ):
                            # Told once; the ringing waits until they hang up.
                            limit.reschedule(self.hass.loop.time() + minutes * 60.0)
                        elif timer.name:
                            await self.async_internal_announce(
                                message=timer.name,
                                preannounce_media_id=TIMER_FINISHED_URL,
                            )
                        else:
                            await self.async_internal_announce(
                                media_id=TIMER_FINISHED_URL, preannounce=False
                            )
                    except _RingTooLate as err:
                        # Core shows idle once an announcement is over; the turn
                        # it was not sent over still listens, thinks or speaks.
                        if self._turn is not None and (
                            err.state != AssistSatelliteState.RESPONDING
                            or self._reply_started
                        ):
                            self._set_state(AssistSatelliteState(err.state))
                    except SatelliteBusyError:
                        pass  # another announcement plays; ring after it
                    except HomeAssistantError as err:
                        if not self.available:
                            raise
                        _LOGGER.debug("The panel could not ring this time: %s", err)
                    # The panel reports a stop as it ends the sound, so wait for it.
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout(RING_PAUSE):
                            await stopped.wait()
        except TimeoutError:
            pass  # it rang for as long as the panel's options say
        except HomeAssistantError as err:  # the panel went away
            _LOGGER.warning("The panel could not ring for timer %s: %s", timer.id, err)
        finally:
            del self._rings[ring]
            # A later timer's ring may already have taken over.
            if self._ring_task is ring:
                self._ring_stopped = None
                self._ring_task = None

    @callback
    def _schedule_colors(self) -> None:
        if self._voice is not None:
            self.hass.async_create_task(
                self._async_send_colors(), f"{self.entity_id}_voice_colors"
            )

    async def _async_send_colors(self) -> None:
        """Tell the panel the colour of each wake word's pipeline, when it changed."""
        voice = self._voice
        if voice is None:
            return
        pipelines = {
            word.id: wake_word_pipeline(self.hass, voice, word.id)
            for word in voice.wake_words
        }
        preferred = async_get_pipeline(self.hass).id
        by_pipeline = await pipeline_colors(self.hass).async_colors(
            pipeline_id or preferred for pipeline_id in pipelines.values()
        )
        colors = {
            wake_word_id: by_pipeline[pipeline_id or preferred]
            for wake_word_id, pipeline_id in pipelines.items()
        }
        session = self._session
        if session is None or session.voice is not voice:
            return  # superseded; the newer configuration sends its own
        if self._colors_sent == (session.token, colors):
            return
        self._colors_sent = (session.token, colors)
        session.connection.send_message(
            event_message(
                session.subscription_id,
                {"kind": EVENT_VOICE_COLORS, "colors": colors},
            )
        )

    @callback
    def _fail_announcements(self, live_token: str | None = None) -> None:
        for token, future in self._announcements.values():
            if token != live_token and not future.done():
                future.set_result(False)

    @callback
    def async_get_configuration(self) -> AssistSatelliteConfiguration:
        """Return the panel's wake words as it last reported them."""
        voice = self._voice
        if voice is None:
            return AssistSatelliteConfiguration(
                available_wake_words=[], active_wake_words=[], max_active_wake_words=1
            )
        return AssistSatelliteConfiguration(
            available_wake_words=[
                AssistSatelliteWakeWord(
                    id=word.id,
                    wake_word=word.phrase,
                    trained_languages=list(word.languages),
                )
                for word in voice.wake_words
            ],
            # A central wake word still installing is not one it can listen for.
            active_wake_words=list(voice.listening),
            # Zero means no limit, but Core's selector compares against it, so
            # the limit is every wake word the panel has.
            max_active_wake_words=max(1, len(voice.wake_words)),
        )

    async def async_set_configuration(
        self, config: AssistSatelliteConfiguration
    ) -> None:
        """Write the active wake words to the panel's own settings.

        Refused while Panel Assistant holds central voice settings: every panel
        then listens for the words chosen in All panels.
        """
        entry = self.platform.config_entry
        assert entry is not None
        if (shared := async_shared_settings(self.hass)) is not None and shared.voice:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="voice_managed_centrally"
            )
        wake_words = list(config.active_wake_words)
        session = async_get_sessions(self.hass).get(entry.entry_id)
        try:
            if session_manages(session):
                assert session is not None
                await async_manage(
                    self.hass,
                    session,
                    MANAGE_SETTINGS,
                    settings={"voice_wake_words": json.dumps(wake_words)},
                )
            else:
                await entry.runtime_data.coordinator.client.async_set_voice_wake_words(
                    wake_words
                )
        except (HaPaneldError, HomeAssistantError) as err:
            retry = isinstance(err, PanelSessionRequiredError) or (
                isinstance(err, HomeAssistantError)
                and err.translation_key == ERR_PANEL_UNAVAILABLE
                and paired_session_required(entry)
                and session is not None
                and session.closed_at is not None
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=(
                    "panel_session_required" if retry else "voice_wake_words_rejected"
                ),
            ) from err

    @callback
    def _resolve_pipeline(self) -> str | None:
        """Return the requested pipeline or the one mapped to the wake word.

        With neither selection nor wake word, the first active wake word's
        pipeline speaks. A wake word's missing pipeline falls back to preferred.
        """
        if self._run is not None and (pipeline_id := self._run.pipeline_id) is not None:
            return None if pipeline_id == PREFERRED_PIPELINE else pipeline_id
        return wake_word_pipeline(
            self.hass,
            self._voice,
            self._run.wake_word_id if self._run is not None else None,
            warn=True,
        )

    @callback
    def has_pipeline(self, pipeline_id: str) -> bool:
        """Return whether Home Assistant offers this Assist pipeline."""
        return any(
            pipeline.id == pipeline_id for pipeline in async_get_pipelines(self.hass)
        )

    async def async_run(self, run: VoiceRun) -> None:
        """Run one conversation turn from the panel's audio."""
        # Core still needs the boundary to skip the prefix if verification
        # switched off while the panel was starting the turn.
        options: dict[str, Any] = {}
        if voice_support is not None and run.wake_word_audio_ms is not None:
            options["wake_word_audio_ms"] = run.wake_word_audio_ms
        # The owner speaking to the panel answers a timer that has rung, once Core
        # has accepted a wake word it checks. One yet to ring waits for the turn.
        if options or not self._ring_ids:
            run.ring = self._ring_stopped
        elif self._ring_stopped is not None:
            self._ring_stopped.set()
        if self._run is not None:
            # The turn this one cuts short leaves the room to it.
            self._duck.end(follow_up=False)
        self._run = run
        self._reply_run = run
        self._answer_until = 0.0
        self._reply_session = None
        self._reply_streamed = False
        self._stream_url = None
        self._reply_started = False
        self._reply_listener = None
        self._reply_early = False
        self._reply_ended = False
        self._continue_conversation = False
        self._prompted = False
        self._outcome = None
        self._code = None
        cancelled = False
        try:
            await self.async_accept_pipeline_from_satellite(
                run.stream(), wake_word_phrase=run.wake_word_phrase, **options
            )
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if self._run is run:
                self._run = None
            left = False
            if (reply := self._reply) is not None:
                self._reply = None
                if not cancelled:
                    try:
                        await asyncio.wait({reply})
                    except asyncio.CancelledError:
                        # Left while Core's run was over but the reply not
                        # yet started: it is still this turn's to stop.
                        left = True
                if cancelled or left:
                    # A turn the panel left plays nothing more of its reply,
                    # even audio Home Assistant has not finished speaking.
                    if self._reply_run is run:
                        self._reply_lost()
                    reply.cancel()
                    await asyncio.wait({reply})
            run.send(self._end_event())
            # A turn that speaks ends when its reply has played, and one that was
            # cut short may end after the next has turned the room down.
            if self._reply_run in (None, run) and (
                cancelled or left or self.state != AssistSatelliteState.RESPONDING
            ):
                self._duck.end(
                    follow_up=self._continue_conversation and not (cancelled or left)
                )
            if left:
                raise asyncio.CancelledError

    def _end_event(self) -> dict[str, Any]:
        """The end of the turn, saying how it ended when that is known."""
        end: dict[str, Any] = {"kind": "end"}
        if self._reply_early:
            # The reply began before the agent said whether it asks a question.
            end["continue_conversation"] = self._continue_conversation
        if self._outcome is not None:
            end["outcome"] = self._outcome
        if self._code is not None:
            end["code"] = self._code
        return end

    @callback
    def on_pipeline_event(self, event: PipelineEvent) -> None:
        """Tell the panel when to stop listening and what to play."""
        run = self._run
        if run is None:
            return
        data = event.data or {}
        if event.type is PipelineEventType.RUN_START:
            tts_output = data.get("tts_output") or {}
            if tts_output.get("stream_response") and isinstance(
                url := tts_output.get("url"), str
            ):
                self._stream_url = url
        elif event.type is PipelineEventType.WAKE_WORD_END:
            if run.ring is not None and self._ring_ids:
                run.ring.set()
        elif event.type is getattr(PipelineEventType, "WAKE_WORD_REJECTED", None):
            self._outcome = "wake_word_rejected"
        elif event.type is PipelineEventType.STT_START:
            # After Core's duplicate-wake check, so only the panel that won
            # the wake word turns the room down.
            self._duck.duck(self.entity_id)
        elif event.type in (PipelineEventType.STT_VAD_END, PipelineEventType.STT_END):
            run.send({"kind": "listen_end"})
            if event.type is PipelineEventType.STT_END and (
                text := (data.get("stt_output") or {}).get("text")
            ):
                run.send({"kind": "transcript", "text": text})
        elif event.type is PipelineEventType.INTENT_START:
            self._reply_text = ""
            self._reply_role = None
            self._prompted = data.get("intent_input") == ""
        elif event.type is PipelineEventType.INTENT_PROGRESS and data.get(
            "tts_start_streaming"
        ):
            # Core has started the spoken reply while the agent still writes:
            # play it now, as ESPHome satellites do, rather than at TTS_END.
            if self._stream_url is not None and not self._reply_started:
                self._async_start_reply(run, self._stream_url, early=True)
        elif event.type is PipelineEventType.INTENT_PROGRESS:
            # As Core's pipeline does: a delta naming a role starts that
            # role's message, and only the assistant's words are the reply.
            delta = data.get("chat_log_delta") or {}
            if role := delta.get("role"):
                self._reply_role = role
                # A later assistant message, after a tool call, starts apart
                # from the words before it.
                text = self._reply_text
                if role == "assistant" and text and not text[-1].isspace():
                    self._reply_text += " "
            if self._reply_role == "assistant" and (content := delta.get("content")):
                self._reply_text += content
                run.send({"kind": "reply", "text": self._reply_text, "final": False})
        elif event.type is PipelineEventType.INTENT_END:
            intent_output = data.get("intent_output") or {}
            # Home Assistant 2027.1 asks for the command when nobody spoke after
            # the wake word. The owner still has to be heard then.
            self._continue_conversation = bool(
                intent_output.get("continue_conversation")
            ) and (self._prompted or self._follows_up())
            # A reply already streaming learns its follow-up before it drains.
            if self._reply_listener is not None:
                self._reply_listener.listen_after = self._continue_conversation
            response = intent_output.get("response") or {}
            if isinstance(response_type := response.get("response_type"), str):
                self._outcome = response_type
            if isinstance(code := (response.get("data") or {}).get("code"), str):
                self._code = code
            speech = (
                ((intent_output.get("response") or {}).get("speech") or {}).get("plain")
                or {}
            ).get("speech")
            if speech:
                run.send({"kind": "reply", "text": speech, "final": True})
        elif event.type is PipelineEventType.TTS_START:
            if self._reply_ended:
                # An early reply already ended: Core's TTS_START must not
                # leave the satellite responding with nothing playing.
                self._set_state(AssistSatelliteState.IDLE)
        elif event.type is PipelineEventType.TTS_END:
            if (tts_output := data.get("tts_output")) and not self._reply_started:
                self._async_start_reply(run, tts_output["url"], early=False)
        elif event.type is PipelineEventType.ERROR:
            code = str(data.get("code", "error"))
            self._code = code
            run.send({"kind": "error", "code": code})

    def _follows_up(self) -> bool:
        """Whether this panel listens again after a reply that asks for more."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return entry is None or entry.options.get(CONF_FOLLOW_UP, True) is not False

    def _play(self, url: str) -> dict[str, Any]:
        return {
            "kind": "play",
            "url": panel_url(self.hass, url),
            "continue_conversation": self._continue_conversation,
        }

    @callback
    def _async_start_reply(self, run: VoiceRun, url: str, *, early: bool) -> None:
        """Start the turn's reply: streamed where the panel can, else by URL.

        An early start, at tts_start_streaming, comes before INTENT_END says
        whether the agent asked a question: the turn's end carries it then.
        """
        session = self._session
        self._reply_started = True
        if session is None or session.connection is not run.connection:
            self._reply_lost()
            return
        self._reply_early = early
        self._reply_session = session.token
        voice_stream = async_get_voice_stream(self.hass)
        if voice_stream is not None and voice_stream.ready(
            session.voice_stream_client_id
        ):
            self._reply = self.hass.async_create_task(
                self._async_stream_reply(run, url, session),
                f"{self.entity_id}_voice_reply",
            )
        else:
            run.send(self._play(url))

    async def _async_stream_reply(
        self, run: VoiceRun, url: str, session: PanelSession
    ) -> None:
        """Stream the reply to this panel alone, or send it by URL as before.

        A streamed reply is finished when its stream drains: the panel does
        not report it played.
        """
        voice_stream = async_get_voice_stream(self.hass)
        try:
            source = async_process_play_media_url(self.hass, url)
        except HomeAssistantError:
            source = None

        def _play(stream_id: str) -> bool:
            if self._reply_run is not run or self._session is not session:
                return False
            self._reply_streamed = True
            # What INTENT_END has said by now; the stream's end and the
            # turn's end say it again when it comes later.
            run.send(
                self._play(url)
                | {
                    "continue_conversation": listener.listen_after,
                    "stream": True,
                    "stream_id": stream_id,
                }
            )
            return True

        def _ended(outcome: str) -> None:
            if self._reply_run is run:
                self._reply_ended = True
                if outcome != OUTCOME_PLAYED:
                    self._continue_conversation = False
                self.tts_response_finished()

        listener = Listener(
            session.voice_stream_client_id,
            _play,
            listen_after=self._continue_conversation,
            ended=_ended,
        )
        self._reply_listener = listener
        if (
            voice_stream is not None
            and source is not None
            and await voice_stream.async_play_reply(listener, source)
        ) or self._session is not session:
            return
        if self._reply_listener is listener:
            self._reply_listener = None
        run.send(self._play(url))

    @callback
    def _reply_lost(self) -> None:
        """The panel left the turn or its connection: nobody will play its reply."""
        self._reply_ended = True
        self._continue_conversation = False
        self.tts_response_finished()

    @callback
    def tts_response_finished(self) -> None:
        """The turn's reply has played: hold the room for a follow-up, or let go."""
        self._reply_session = None
        self._reply_run = None
        self._duck.end(follow_up=self._continue_conversation)
        if self._continue_conversation:
            self._answer_until = self.hass.loop.time() + FOLLOW_UP_LIMIT
        super().tts_response_finished()

    @callback
    def async_played(self, announce_id: str | None, outcome: str | None) -> None:
        """The panel finished playing an announcement, or a turn's reply."""
        if (
            outcome == OUTCOME_STOPPED
            and announce_id in self._ring_ids
            and self._ring_stopped is not None
        ):
            self._ring_stopped.set()
        if announce_id is None:
            # A streamed reply was finished at drain; a panel may still say so.
            if not self._reply_streamed:
                # Played before Core's TTS_START: that must not reopen responding.
                self._reply_ended = True
                self.tts_response_finished()
            return
        pending = self._announcements.get(announce_id)
        if pending is not None and not pending[1].done():
            pending[1].set_result(True)

    async def async_announce(self, announcement: AssistSatelliteAnnouncement) -> None:
        """Play an announcement on the panel."""
        await self._announce(announcement, listen_after=False)

    async def async_start_conversation(
        self, start_announcement: AssistSatelliteAnnouncement
    ) -> None:
        """Play the opening and have the panel listen for the answer."""
        await self._announce(start_announcement, listen_after=True)

    async def _announce(
        self, announcement: AssistSatelliteAnnouncement, *, listen_after: bool
    ) -> None:
        session = self._session
        if session is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="voice_panel_not_connected"
            )
        if not self.available:
            # Also reached late: Core first waits for a turn in progress to end.
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="voice_assistant_off"
            )
        announce_id = secrets.token_urlsafe(12)
        ring = self._rings.get(asyncio.current_task())
        future: asyncio.Future[bool] = self.hass.loop.create_future()
        self._announcements[announce_id] = (session.token, future)
        preannounce = announcement.preannounce_media_id
        event: dict[str, Any] = {
            "kind": EVENT_VOICE_ANNOUNCE,
            "announce_id": announce_id,
            "url": panel_url(self.hass, announcement.media_id),
            "preannounce_url": (
                panel_url(self.hass, preannounce) if preannounce else None
            ),
            "message": announcement.message,
            "listen_after": listen_after,
        }

        def _wanted() -> bool:
            """Whether this may still be sent; only a ring may be too late by now."""
            return ring is None or (
                # A later timer may have taken over the ring.
                ring is self._ring_stopped
                and not ring.is_set()
                and not self._ring_waits(ring)
            )

        def _send(**stream: Any) -> bool:
            if not _wanted():
                return False
            if ring is not None:
                self._ring_ids.add(announce_id)
            session.connection.send_message(
                event_message(session.subscription_id, event | stream)
            )
            return True

        # Every panel this one call announces to plays one stream, in step.
        # A streamed panel is told to play before the stream's first frame,
        # and the announcement is finished when the stream ends for it.

        def _play(stream_id: str) -> bool:
            if self._session is not session or future.done():
                return False
            return _send(stream=True, stream_id=stream_id)

        def _ended(outcome: str) -> None:
            if not future.done():
                future.set_result(outcome != OUTCOME_FAILED)

        voice_stream = async_get_voice_stream(self.hass)
        listener = Listener(
            session.voice_stream_client_id, _play, listen_after, _ended, wanted=_wanted
        )
        played: bool | None = None
        try:
            streamed = voice_stream is not None and await voice_stream.async_announce(
                (
                    None if self._context is None else self._context.id,
                    announcement.original_media_id,
                    # Signed once per entity, so the signature can differ.
                    None
                    if preannounce is None
                    else str(URL(preannounce).with_query(None)),
                ),
                listener,
                (preannounce, announcement.media_id)
                if preannounce
                else (announcement.media_id,),
            )
            if streamed or _send():
                async with asyncio.timeout(ANNOUNCE_TIMEOUT):
                    played = await future
        except TimeoutError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="voice_announcement_timeout"
            ) from err
        finally:
            self._announcements.pop(announce_id, None)
            if not future.done():
                future.cancel()
            if voice_stream is not None:
                await voice_stream.async_withdraw(listener)
        if played is None:
            raise _RingTooLate(self.state or AssistSatelliteState.IDLE)
        if not played:
            self._ring_ids.discard(announce_id)  # nobody heard it
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="voice_announcement_disconnected",
            )
        if listen_after:
            self._answer_until = self.hass.loop.time() + FOLLOW_UP_LIMIT
