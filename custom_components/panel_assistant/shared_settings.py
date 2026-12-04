"""Settings Panel Assistant keeps once for every panel, with a revision.

One Store holds the shared values and a revision that rises on each change.
A panel that offers ``shared_settings`` in its hello receives the current
revision in its session through the ``shared_settings.apply`` management
request and answers with the revision it applied; nothing is queued for an
offline panel, which converges at its next hello. A panel that makes no offer
keeps the older path: a change of the log policy ends its session, so its
next hello is granted the new floors. Native transport protocol section 25.

Three settings are shared: the fleet log policy, the fleet gesture map and the
central voice settings. The
log policy moved here from its own Store, ``panel_assistant.panel_logs``, by a
one-way migration that keeps its values. The gesture map was added later: a
saved document without it holds the defaults, and a change to it only ever
reaches panels in their sessions, because a panel that cannot take it in its
session has nothing to take it with at a reconnect either.

The voice settings (active wake words, each word's pipeline, the stop word)
start unseeded: nothing is sent, and every panel keeps its own. They are
seeded once, from what the panels that can follow them use (``seed_voice``),
at the first of the All panels card's first read and ten minutes after Home
Assistant starts with such a panel connected. From then on every panel
offering ``voice_central`` receives them in each apply; a panel that cannot
follow them is sent none and keeps its own.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

import voluptuous as vol
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .gestures import (
    DEFAULTS,
    normalized_bindings,
    runs_in_home_assistant,
    valid_action,
)
from .transport_protocol import (
    CAPABILITY_VOICE_CENTRAL,
    COMMAND_TIMEOUT,
    MANAGE_TIMEOUT,
    OUTCOME_APPLIED,
)
from .transport_sessions import (
    CommandOutcome,
    async_get_sessions,
    async_manage_outcome,
    async_sidebar_changed,
    session_manages,
)

if TYPE_CHECKING:
    from .transport_sessions import PanelSession

DATA_SHARED_SETTINGS: Final = "shared_settings"
STORAGE_KEY: Final = f"{DOMAIN}.shared_settings"
STORAGE_VERSION: Final = 1
# The Store the fleet log policy lived in before shared settings; read once.
LEGACY_LOGS_KEY: Final = f"{DOMAIN}.panel_logs"
OP_APPLY: Final = "shared_settings.apply"
# Why a panel that cannot take the change in its session is asked to reconnect.
REASON_LOG_POLICY_CHANGED: Final = "log_policy_changed"
DEFAULT_LOGS: Final[dict[str, Any]] = {"destination": None, "sources": {"app": 5}}
# When unseeded voice settings seed themselves without the card being read.
VOICE_SEED_DELAY: Final = 600.0
VOICE_TOPIC: Final = "voice"
MAX_VOICE_WAKE_WORDS: Final = 32
MAX_PIPELINE_ID: Final = 64
_CONFIG_VALUES: Final = "config.values"
_LOGGER = logging.getLogger(__name__)


def _wake_word_id(value: Any) -> bool:
    from .wake_words import WAKE_WORD_ID

    return isinstance(value, str) and WAKE_WORD_ID.match(value) is not None


def valid_voice(value: Any) -> dict[str, Any]:
    """The wire shape of the central voice settings, or ``vol.Invalid``.

    1..32 distinct wake word ids in order; a pipeline per word (a key not in
    the list is dropped, a blank one means the preferred pipeline); the stop
    word as a boolean.
    """
    if not isinstance(value, dict):
        raise vol.Invalid("expected voice settings")
    words = value.get("wake_words")
    if (
        not isinstance(words, list)
        or not 1 <= len(words) <= MAX_VOICE_WAKE_WORDS
        or not all(_wake_word_id(word) for word in words)
        or len(set(words)) != len(words)
    ):
        raise vol.Invalid("expected 1 to 32 distinct wake words")
    pipelines = value.get("pipelines", {})
    if not isinstance(pipelines, dict) or not all(
        isinstance(item, str) and len(item) <= MAX_PIPELINE_ID
        for item in pipelines.values()
    ):
        raise vol.Invalid("expected a map of wake word to pipeline")
    stop_word = value.get("stop_word")
    if type(stop_word) is not bool:
        raise vol.Invalid("expected the stop word on or off")
    return {
        "wake_words": list(words),
        "pipelines": {
            word: pipelines[word]
            for word in words
            if isinstance(pipelines.get(word), str) and pipelines[word].strip()
        },
        "stop_word": stop_word,
    }


@dataclass(frozen=True, slots=True)
class VoicePanel:
    """What one panel that can follow central voice settings uses itself."""

    entry_id: str
    panel: str
    active: tuple[str, ...]
    pipelines: dict[str, str]
    # None when the panel could not be asked.
    stop_word: bool | None


def seed_voice(
    panels: Iterable[VoicePanel],
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
    """The first central voice settings, and per panel what it gains and loses.

    The one place the seeding policy lives. For now
    it is the union of every panel's active wake words, in the order the
    panels list them (by name); a word's pipeline is the first non-blank one a
    panel holding it maps; the stop word is on when any panel has it on. None
    when no panel listens for anything: nothing is seeded then.
    """
    panels = sorted(panels, key=lambda each: (each.panel.casefold(), each.entry_id))
    words: list[str] = []
    pipelines: dict[str, str] = {}
    for panel in panels:
        for word in panel.active:
            if word not in words:
                words.append(word)
            if not pipelines.get(word) and (pipeline := panel.pipelines.get(word)):
                pipelines[word] = pipeline
    words = words[:MAX_VOICE_WAKE_WORDS]
    if not words:
        return None, {}
    voice = valid_voice(
        {
            "wake_words": words,
            "pipelines": pipelines,
            "stop_word": any(panel.stop_word is True for panel in panels),
        }
    )
    return voice, {
        panel.entry_id: change
        for panel in panels
        if (change := differs(panel.panel, panel.active, voice["wake_words"]))
    }


def differs(
    panel: str, own: Iterable[str], central: list[str]
) -> dict[str, Any] | None:
    """What a panel gains and loses by following the central wake words."""
    own = list(own)
    gains = [word for word in central if word not in own]
    loses = [word for word in own if word not in central]
    if not gains and not loses:
        return None
    return {"panel": panel, "gains": gains, "loses": loses}


def _saved_voice(value: Any) -> dict[str, Any] | None:
    """Saved voice settings, or None (unseeded) when there are none or they are bad."""
    if value is None:
        return None
    voice = valid_voice(value)
    differed = value.get("differed")
    voice["seeded_at"] = (
        value["seeded_at"] if isinstance(value.get("seeded_at"), str) else None
    )
    voice["differed"] = {
        entry_id: {
            "panel": row["panel"],
            "gains": [w for w in row.get("gains", []) if isinstance(w, str)],
            "loses": [w for w in row.get("loses", []) if isinstance(w, str)],
            "dismissed": row.get("dismissed") is True,
        }
        for entry_id, row in (differed if isinstance(differed, dict) else {}).items()
        if isinstance(entry_id, str)
        and isinstance(row, dict)
        and isinstance(row.get("panel"), str)
    }
    return voice


def _valid_logs(value: Any) -> dict[str, Any]:
    from .panel_logs import validate_policy

    return validate_policy(value)


def _held(saved: Any) -> dict[str, dict[str, set[str]]]:
    """Per panel entry and trigger, the Home Assistant actions it acknowledged."""
    held: dict[str, dict[str, set[str]]] = {}
    for entry_id, triggers in (saved if isinstance(saved, dict) else {}).items():
        if not isinstance(entry_id, str) or not isinstance(triggers, dict):
            continue
        for trigger, actions in triggers.items():
            if trigger not in DEFAULTS or not isinstance(actions, list):
                continue
            found = {
                choice
                for choice in actions
                if valid_action(choice) and runs_in_home_assistant(choice)
            }
            if found:
                held.setdefault(entry_id, {})[trigger] = found
    return held


class SharedSettings:
    """The Store, its revision, and each live panel's convergence on it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with the defaults; ``async_load`` replaces them."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._installation = uuid4().hex
        self._revision = 0
        self._logs: dict[str, Any] = deepcopy(DEFAULT_LOGS)
        self._gestures: dict[str, str] = normalized_bindings(None)
        # Per panel entry and trigger, every Home Assistant action of a map that
        # panel acknowledged. A panel holds the last map it took (a later one
        # refused, or a gesture queued before the change) and reports what that
        # map chose; only what it took may run.
        self._held: dict[str, dict[str, set[str]]] = {}
        # None while unseeded: then no panel is sent voice settings.
        self._voice: dict[str, Any] | None = None
        self._seed_lock = asyncio.Lock()
        # Set once the delay after start has passed: a panel reporting its
        # voice from then on seeds unseeded settings.
        self._seed_due = False

    @property
    def revision(self) -> int:
        """The current revision; 1 once anything was saved or migrated."""
        return self._revision

    @property
    def token(self) -> str:
        """The ``id`` a panel echoes: the installation, revision and values.

        A digest rather than the installation alone, so a Home Assistant
        restored from an older backup and edited back up to a revision number
        a panel already holds still sends an ``id`` that panel does not hold.
        """
        material = json.dumps(
            [self._installation, self._revision, self._settings()],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(material.encode()).hexdigest()[:32]

    @property
    def logs(self) -> dict[str, Any]:
        """The fleet log policy (section 22), a copy."""
        return deepcopy(self._logs)

    @property
    def gestures(self) -> dict[str, Any]:
        """The fleet gesture map, every trigger bound, a copy."""
        return {"bindings": dict(self._gestures)}

    @property
    def voice(self) -> dict[str, Any] | None:
        """The central voice settings as sent to a panel; None while unseeded."""
        if self._voice is None:
            return None
        return {
            key: deepcopy(self._voice[key])
            for key in ("wake_words", "pipelines", "stop_word")
        }

    @property
    def voice_differed(self) -> list[dict[str, Any]]:
        """Panels that listened for other words before seeding, not yet dismissed."""
        if self._voice is None:
            return []
        return [
            {"entry_id": entry_id, **{k: v for k, v in row.items() if k != "dismissed"}}
            for entry_id, row in self._voice["differed"].items()
            if not row["dismissed"]
        ]

    def granted(self, entry_id: str, trigger: str, action: str) -> bool:
        """Return whether a panel acknowledged a map binding a trigger to an action."""
        return action in self._held.get(entry_id, {}).get(trigger, ())

    @callback
    def _took(self, entry_id: str, bindings: dict[str, str]) -> None:
        """Record that a panel acknowledged a map holding these bindings."""
        held = self._held.setdefault(entry_id, {})
        changed = False
        for trigger, action in bindings.items():
            if runs_in_home_assistant(action) and action not in held.get(trigger, ()):
                held.setdefault(trigger, set()).add(action)
                changed = True
        if changed:
            self._store.async_delay_save(self._data, 1)

    def _settings(self) -> dict[str, Any]:
        settings: dict[str, Any] = {
            "logs": self._logs,
            "gestures": {"bindings": self._gestures},
        }
        # Only what a panel is sent; when it was seeded and who differed are not.
        if (voice := self.voice) is not None:
            settings["voice"] = voice
        return settings

    async def async_load(self) -> None:
        """Load the Store, migrating the old log policy Store the first time."""
        raw = await self._store.async_load()
        if isinstance(raw, dict) and self._adopt(raw):
            # The new Store was read back from disk, so the old one is no
            # longer needed. Removed here, never in the run that migrated:
            # Home Assistant logs a failed write and returns, so only a
            # later read proves the new Store exists.
            await Store(self._hass, 1, LEGACY_LOGS_KEY).async_remove()
            return
        if raw is not None:
            _LOGGER.warning("Ignoring invalid saved shared settings")
        legacy = Store[dict[str, Any]](self._hass, 1, LEGACY_LOGS_KEY)
        old = await legacy.async_load()
        logs = deepcopy(DEFAULT_LOGS)
        if old is not None:
            try:
                logs = _valid_logs(old)
            except vol.Invalid, AttributeError, TypeError:
                _LOGGER.warning("Ignoring invalid saved panel log policy")
        self._logs = logs
        self._revision = 1
        await self._async_save()

    def _adopt(self, raw: dict[str, Any]) -> bool:
        installation, revision = raw.get("installation"), raw.get("revision")
        settings = raw.get("settings")
        if (
            not isinstance(installation, str)
            or len(installation) != 32
            or type(revision) is not int
            or revision < 1
            or not isinstance(settings, dict)
        ):
            return False
        try:
            logs = _valid_logs(settings.get("logs"))
        except vol.Invalid, AttributeError, TypeError:
            return False
        gestures = settings.get("gestures")
        self._gestures = normalized_bindings(
            gestures.get("bindings") if isinstance(gestures, dict) else None
        )
        self._held = _held(raw.get("gesture_grants"))
        try:
            self._voice = _saved_voice(settings.get("voice"))
        except vol.Invalid:
            _LOGGER.warning("Ignoring invalid saved voice settings; they are unseeded")
            self._voice = None
        self._installation, self._revision, self._logs = installation, revision, logs
        return True

    def _data(self) -> dict[str, Any]:
        settings = deepcopy(self._settings())
        if self._voice is not None:
            settings["voice"] = deepcopy(self._voice)
        return {
            "installation": self._installation,
            "revision": self._revision,
            "settings": settings,
            # Never delivered: only Panel Assistant checks a reported action.
            "gesture_grants": {
                entry_id: {
                    trigger: sorted(actions) for trigger, actions in triggers.items()
                }
                for entry_id, triggers in self._held.items()
            },
        }

    async def _async_save(self) -> None:
        await self._store.async_save(self._data())

    async def async_set_logs(self, policy: dict[str, Any]) -> bool:
        """Save a new fleet log policy and deliver it; False when unchanged."""
        policy = _valid_logs(policy)
        if policy == self._logs:
            return False
        self._logs = policy
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=True)
        return True

    async def async_set_gesture(self, trigger: str, action: str) -> bool:
        """Bind one trigger for every panel and deliver it; False when unchanged."""
        bindings = normalized_bindings({**self._gestures, trigger: action})
        if bindings == self._gestures:
            return False
        self._gestures = bindings
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=False)
        return True

    async def async_set_voice(
        self,
        *,
        wake_words: list[str] | None = None,
        pipeline: tuple[str, str] | None = None,
        stop_word: bool | None = None,
    ) -> bool:
        """Change the central voice settings and deliver them; False when unchanged.

        Unseeded settings are seeded by the owner's first choice: the words
        chosen, the preferred pipeline, the stop word on.
        """
        current = self.voice or {"wake_words": [], "pipelines": {}, "stop_word": True}
        changed = deepcopy(current)
        if wake_words is not None:
            changed["wake_words"] = list(wake_words)
        if pipeline is not None:
            word, pipeline_id = pipeline
            if word not in changed["wake_words"]:
                raise vol.Invalid("the wake word is not chosen")
            changed["pipelines"][word] = pipeline_id
        if stop_word is not None:
            changed["stop_word"] = stop_word
        changed = valid_voice(changed)
        if self._voice is not None and changed == current:
            return False
        await self._async_adopt_voice(changed, {})
        return True

    async def _async_adopt_voice(
        self, voice: dict[str, Any], differed: dict[str, dict[str, Any]]
    ) -> None:
        if self._voice is None:
            self._voice = {
                **voice,
                "seeded_at": dt_util.utcnow().isoformat(),
                "differed": {
                    entry_id: {**row, "dismissed": False}
                    for entry_id, row in differed.items()
                },
            }
        else:
            self._voice.update(voice)
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=False)
        async_sidebar_changed(self._hass, VOICE_TOPIC)

    async def async_dismiss_voice_differed(self) -> bool:
        """Stop showing which panels listened for other words before seeding."""
        if self._voice is None or not self.voice_differed:
            return False
        for row in self._voice["differed"].values():
            row["dismissed"] = True
        await self._async_save()
        async_sidebar_changed(self._hass, VOICE_TOPIC)
        return True

    @callback
    def schedule_voice_seed(self) -> None:
        """Seed unseeded voice settings once the delay after start has passed."""

        @callback
        def due(_now: Any) -> None:
            self._seed_due = True
            self._request_voice_seed()

        cancel = async_call_later(self._hass, VOICE_SEED_DELAY, due)

        @callback
        def stopping(_event: Any) -> None:
            cancel()

        self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stopping)

    @callback
    def _request_voice_seed(self) -> None:
        if self._voice is None:
            self._hass.async_create_background_task(
                self.async_seed_voice(), f"{DOMAIN} voice seed"
            )

    @callback
    def voice_reported(self, session: PanelSession) -> None:
        """A panel reported its voice configuration."""
        if self._voice is None:
            if self._seed_due and _follows_voice(session):
                self._request_voice_seed()
            return
        voice = session.voice
        entry = self._hass.config_entries.async_get_entry(session.entry_id)
        if (
            voice is not None
            and entry is not None
            and not voice.central
            and voice.enabled
            and _follows_voice(session)
            and session.entry_id not in self._voice["differed"]
        ):
            # A panel first seen after seeding: what following changes for it.
            from .device import panel_display_name

            change = differs(
                panel_display_name(self._hass, entry),
                voice.active,
                self._voice["wake_words"],
            )
            if change is not None:
                self._voice["differed"][session.entry_id] = {
                    **change,
                    "dismissed": False,
                }
                self._store.async_delay_save(self._data, 1)
        async_sidebar_changed(self._hass, VOICE_TOPIC)

    async def async_seed_voice(self) -> bool:
        """Seed the voice settings from the panels that can follow them, once.

        False when already seeded, or when no such panel listens for anything.
        """
        async with self._seed_lock:
            if self._voice is not None:
                return False
            from .device import panel_display_name

            sessions = async_get_sessions(self._hass)
            found: list[tuple[str, str, PanelSession]] = []
            for entry in self._hass.config_entries.async_entries(DOMAIN):
                session = sessions.get(entry.entry_id)
                if session is None or not _follows_voice(session):
                    continue
                voice = session.voice
                if voice is None or not voice.enabled:
                    continue
                found.append(
                    (entry.entry_id, panel_display_name(self._hass, entry), session)
                )
            stop_words = await asyncio.gather(
                *(_async_stop_word(self._hass, session) for _, _, session in found)
            )
            panels = [
                VoicePanel(
                    entry_id,
                    name,
                    session.voice.active,
                    dict(session.voice.pipelines),
                    stop_word,
                )
                for (entry_id, name, session), stop_word in zip(
                    found, stop_words, strict=True
                )
                if session.voice is not None
            ]
            seeded, differed = seed_voice(panels)
            if seeded is None or self._voice is not None:
                return False
            _LOGGER.info(
                "Central voice settings seeded from %d panels: %s",
                len(panels),
                ", ".join(seeded["wake_words"]),
            )
            await self._async_adopt_voice(seeded, differed)
            return True

    @callback
    def _deliver(self, *, logs_changed: bool) -> None:
        """Give every live panel the current revision, or a reconnect.

        Only a log policy change reconnects a panel: its log grant is the one
        value a hello also carries. A gesture change reaches panels that offer
        shared settings and leaves every other session alone.
        """
        from .panel_logs import async_get_log_router

        sources = async_get_log_router(self._hass).sources()
        sessions = async_get_sessions(self._hass)
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            session = sessions.get(entry.entry_id)
            if session is None:
                continue
            if logs_changed and "logs" in session.capabilities:
                # Batches are filtered against the new floors from now on.
                session.log_sources = dict(sources)
            if _served(session):
                self._send(session, reconnect_on_failure=logs_changed)
            elif logs_changed and "logs" in session.capabilities:
                sessions.close(session, REASON_LOG_POLICY_CHANGED)

    @callback
    def converge(self, session: PanelSession) -> None:
        """After hello: send the current revision when the panel's differs."""
        offer = session.shared_settings_offer
        if offer is None or not _served(session):
            return
        if offer.get("id") == self.token and offer.get("revision") == self._revision:
            session.shared_settings_applied = self._revision
            self._took(session.entry_id, self._gestures)
            return
        # The hello's own log grant is already current, so a failure here
        # needs no reconnect: the panel tries again at its next hello.
        self._send(session, reconnect_on_failure=False)

    @callback
    def _send(self, session: PanelSession, *, reconnect_on_failure: bool) -> None:
        args: dict[str, Any] = {
            "id": self.token,
            "revision": self._revision,
            # A panel ignores a key it does not know, so every panel is sent
            # the gesture map; only a panel holding logs is sent its grant.
            "settings": {"gestures": self.gestures},
        }
        if "logs" in session.capabilities:
            args["settings"]["logs"] = {"sources": dict(session.log_sources)}
        # Only to a panel that follows them; absence tells it to use its own.
        if (voice := self.voice) is not None and CAPABILITY_VOICE_CENTRAL in (
            session.capabilities
        ):
            args["settings"]["voice"] = voice
        self._hass.async_create_background_task(
            self._async_send(session, args, reconnect_on_failure),
            f"{DOMAIN} shared settings",
        )

    async def _async_send(
        self,
        session: PanelSession,
        args: dict[str, Any],
        reconnect_on_failure: bool,
    ) -> None:
        def accepted(outcome: CommandOutcome) -> bool:
            return (
                outcome.outcome == OUTCOME_APPLIED
                and isinstance(outcome.result, dict)
                and outcome.result.get("id") == args["id"]
                and outcome.result.get("revision") == args["revision"]
            )

        @callback
        def answered(outcome: CommandOutcome) -> None:
            # As the panel's answer arrives, before any gesture it sends next
            # can be handled: the map it took is its grant from then on.
            if accepted(outcome):
                self._took(session.entry_id, args["settings"]["gestures"]["bindings"])

        applied = False
        try:
            outcome: CommandOutcome | None = await async_manage_outcome(
                self._hass,
                session,
                OP_APPLY,
                COMMAND_TIMEOUT,
                on_outcome=answered,
                args=args,
            )
        except HomeAssistantError:
            outcome = None
        if outcome is not None and accepted(outcome):
            applied = True
            if args["revision"] > (session.shared_settings_applied or 0):
                session.shared_settings_applied = args["revision"]
        if (
            applied
            or session.shared_settings_applied == self._revision
            # A newer revision was sent after this one; its answer decides.
            or args["revision"] != self._revision
        ):
            return
        _LOGGER.debug(
            "Panel %s did not apply shared settings revision %s",
            session.entry_id,
            args["revision"],
        )
        sessions = async_get_sessions(self._hass)
        if (
            reconnect_on_failure
            and sessions.get(session.entry_id) is session
            and "logs" in session.capabilities
        ):
            sessions.close(session, REASON_LOG_POLICY_CHANGED)


def _served(session: PanelSession) -> bool:
    return session.shared_settings_offer is not None and session_manages(session)


def _follows_voice(session: PanelSession) -> bool:
    """Whether the panel takes central voice settings in its session."""
    return _served(session) and CAPABILITY_VOICE_CENTRAL in session.capabilities


async def _async_stop_word(hass: HomeAssistant, session: PanelSession) -> bool | None:
    """The panel's own stop word, from its setting values; None when unread."""
    try:
        outcome = await async_manage_outcome(
            hass, session, _CONFIG_VALUES, MANAGE_TIMEOUT
        )
    except HomeAssistantError:
        return None
    result = outcome.result
    if outcome.outcome != OUTCOME_APPLIED or not isinstance(result, dict):
        return None
    settings = result.get("settings")
    value = settings.get("voice_stop_word") if isinstance(settings, dict) else None
    if isinstance(value, str):
        value = {"true": True, "false": False}.get(value.lower())
    return value if type(value) is bool else None


@callback
def async_get_shared_settings(hass: HomeAssistant) -> SharedSettings:
    """Return the installation's shared settings, loaded at domain setup."""
    shared: SharedSettings = hass.data[DOMAIN][DATA_SHARED_SETTINGS]
    return shared


@callback
def async_shared_settings(hass: HomeAssistant) -> SharedSettings | None:
    """The installation's shared settings, or None before domain setup."""
    shared: SharedSettings | None = hass.data.get(DOMAIN, {}).get(DATA_SHARED_SETTINGS)
    return shared


async def async_setup_shared_settings(hass: HomeAssistant) -> None:
    """Load (or migrate) shared settings before any hello is answered."""
    shared = SharedSettings(hass)
    await shared.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_SHARED_SETTINGS] = shared
    shared.schedule_voice_seed()
