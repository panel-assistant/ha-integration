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
seeded from what the panels that can follow them use (``seed_voice``), at the
first of the All panels card's first read and ten minutes after Home
Assistant starts with such a panel connected. Panels update one at a time, so
until the owner first changes them each further panel that can follow them
adds what it uses once (``grow_voice``): it is sent none until it has reported
its own, and is sent them from then on. A panel that holds them reports them
rather than its own, so this is the one moment its own can be read. Once the
owner has changed them, every panel sending the hello field ``voice_central``
receives them in each apply and adds nothing. A panel that cannot follow them
is sent none and keeps its own.


Each group of central settings (``central_settings``: the built-in renderer
settings, ``renderer``, and the System settings, ``system``) starts unseeded:
nothing is sent, and every panel keeps its own. A group is seeded once from
the values most panels that can follow it use, at the first of its All panels
card's first read and such a panel's hello once ten minutes have passed since
Home Assistant started. Only a panel sending the group's hello field
(``renderer_central``, ``system_central``) is sent it; it keeps any value it
chose itself. Every group rides the one revision, so a refused delivery is
sent again the same way whichever group changed.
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
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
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
# When an unseeded group of central settings may seed itself from a panel's hello.
SEED_DELAY: Final = 600.0
RENDERER_SEED_DELAY: Final = SEED_DELAY
# When unseeded voice settings seed themselves without the card being read.
VOICE_SEED_DELAY: Final = 600.0
VOICE_TOPIC: Final = "voice"
MAX_VOICE_WAKE_WORDS: Final = 32
MAX_PIPELINE_ID: Final = 64
_CONFIG_VALUES: Final = "config.values"
# A panel that did not take the current revision is sent it again in its
# session, after this many seconds, doubling up to the cap.
RETRY_FIRST: Final = 5.0
RETRY_MAX: Final = 300.0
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


class LastWakeWord(vol.Invalid):
    """Turning off the only chosen wake word: every panel needs one."""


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
            pipeline = panel.pipelines.get(word)
            if word not in pipelines and isinstance(pipeline, str) and pipeline.strip():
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


def grow_voice(voice: dict[str, Any], panel: VoicePanel) -> dict[str, Any]:
    """The central voice settings with what one further panel uses added.

    The seeding policy applied to a panel that reports after seeding: its
    active words not yet chosen are added after the chosen ones; a word's
    pipeline stays the one already set, and the panel's fills only a word
    that has none; the stop word turns on when the panel has it on. Panels
    that already follow therefore change nothing they listen for.
    """
    words = list(voice["wake_words"])
    pipelines = dict(voice["pipelines"])
    for word in panel.active:
        if word not in words:
            words.append(word)
        pipeline = panel.pipelines.get(word)
        if word not in pipelines and isinstance(pipeline, str) and pipeline.strip():
            pipelines[word] = pipeline
    return valid_voice(
        {
            "wake_words": words[:MAX_VOICE_WAKE_WORDS],
            "pipelines": pipelines,
            "stop_word": voice["stop_word"] or panel.stop_word is True,
        }
    )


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
    # Settings saved before panels could add to them count as the owner's:
    # nothing is withheld from a panel and nothing more is added.
    voice["growing"] = value.get("growing") is True
    contributed = value.get("contributed")
    voice["contributed"] = [
        entry_id
        for entry_id in (contributed if isinstance(contributed, list) else [])
        if isinstance(entry_id, str)
    ]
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
        # Per group of central settings (``central_settings``), its values;
        # None while unseeded, when none are sent.
        self._central: dict[str, dict[str, Any] | None] = {}
        self._seeded_at: dict[str, str | None] = {}
        self._seed_locks: dict[str, asyncio.Lock] = {}
        # None while unseeded: then no panel is sent voice settings.
        self._voice: dict[str, Any] | None = None
        self._seed_lock = asyncio.Lock()
        # Every change to the voice settings (a choice, a pipeline, the stop
        # word, seeding, dismissing who differed) reads what it changes and
        # writes it under this, so changes made at once all apply.
        self._voice_lock = asyncio.Lock()
        # Each Voice card command (choose, pipeline, stop word, import, add,
        # remove, dismiss) and seeding runs whole under this, across the kept
        # wake word models and these settings, so commands made at once end as
        # some one-after-another order would. Invariant: a word a command
        # chooses has its model kept or bundled while it stays chosen, and
        # removing a kept word drops it from the chosen words with its model.
        # Taken before the locks above; panels are sent the result after.
        self.voice_command_lock = asyncio.Lock()
        # Set once the delay after start has passed: a following panel's hello
        # from then on seeds its unseeded groups.
        self._seed_due = False
        # Per panel entry, the pending resend of the current revision and how
        # many have gone before it.
        self._retry: dict[str, CALLBACK_TYPE] = {}
        self._retries: dict[str, int] = {}
        self._retry_stop_listening = False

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

    @property
    def renderer(self) -> dict[str, Any] | None:
        """The built-in renderer settings as sent; None while unseeded."""
        return self.central("renderer")

    def central(self, name: str) -> dict[str, Any] | None:
        """A group's central settings as sent; None while unseeded."""
        values = self._central.get(name)
        return None if values is None else dict(values)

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
        for name, values in self._central.items():
            if values is not None:
                settings[name] = dict(values)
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
        self._adopt_central(settings, raw)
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
            # Never delivered: when each group was seeded.
            **{
                f"{name}_seeded_at": self._seeded_at.get(name)
                for name, values in self._central.items()
                if values is not None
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
        enable: str | None = None,
        disable: str | None = None,
        pipeline: tuple[str, str] | None = None,
        stop_word: bool | None = None,
    ) -> bool:
        """Change the central voice settings and deliver them; False when unchanged.

        ``enable`` and ``disable`` choose or drop one word from the words kept
        when the change is made, so a change made from an older view never
        undoes another. Unseeded settings are seeded by the owner's first
        choice: the words chosen, the preferred pipeline, the stop word on.
        """
        async with self._voice_lock:
            return await self._async_set_voice(
                wake_words, enable, disable, pipeline, stop_word
            )

    async def _async_set_voice(
        self,
        wake_words: list[str] | None,
        enable: str | None,
        disable: str | None,
        pipeline: tuple[str, str] | None,
        stop_word: bool | None,
    ) -> bool:
        current = self.voice or {"wake_words": [], "pipelines": {}, "stop_word": True}
        changed = deepcopy(current)
        if wake_words is not None:
            changed["wake_words"] = list(wake_words)
        if enable is not None and enable not in changed["wake_words"]:
            changed["wake_words"].append(enable)
        if disable is not None and disable in changed["wake_words"]:
            if changed["wake_words"] == [disable]:
                raise LastWakeWord("Every panel needs at least one wake word.")
            changed["wake_words"].remove(disable)
        elif disable is not None and changed == current:
            # Dropping a word that is not chosen changes nothing, and seeds
            # nothing while unseeded.
            return False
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
        if self._voice is not None:
            # The owner's change wins: no later panel adds to it.
            self._voice["growing"] = False
        await self._async_adopt_voice(changed, {})
        return True

    async def _async_adopt_voice(
        self,
        voice: dict[str, Any],
        differed: dict[str, dict[str, Any]],
        contributed: list[str] | None = None,
    ) -> None:
        """Save and deliver voice settings.

        ``contributed`` lists the panels seeded from; None when the owner's
        choice seeds them, which no later panel adds to.
        """
        if self._voice is None:
            self._voice = {
                **voice,
                "seeded_at": dt_util.utcnow().isoformat(),
                "growing": contributed is not None,
                "contributed": list(contributed or []),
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
        async with self._voice_lock:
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

    def _adopt_central(self, settings: dict[str, Any], raw: dict[str, Any]) -> None:
        from .central_settings import groups

        for group in groups():
            saved = settings.get(group.name)
            if saved is None:
                continue
            try:
                self._central[group.name] = group.valid(saved)
            except vol.Invalid:
                _LOGGER.warning(
                    "Ignoring invalid saved %s settings; they are unseeded", group.name
                )
                continue
            seeded_at = raw.get(f"{group.name}_seeded_at")
            self._seeded_at[group.name] = (
                seeded_at if isinstance(seeded_at, str) else None
            )

    async def async_set(self, name: str, key: str, value: Any) -> bool:
        """Set one value of a group for every panel and deliver it.

        False when unchanged. Unseeded settings are seeded by the owner's
        first choice: the defaults with that value.
        """
        from .central_settings import group

        each = group(name)
        values = self._central.get(name)
        current = values if values is not None else dict(each.defaults)
        changed = each.valid({**current, key: value})
        if changed == values:
            # Saving the same value again resends it to any panel that has
            # not taken the current revision, such as one that refused it.
            self._redeliver_unconfirmed()
            return False
        await self._async_adopt(name, changed)
        return True

    async def _async_adopt(self, name: str, values: dict[str, Any]) -> None:
        if self._central.get(name) is None:
            self._seeded_at[name] = dt_util.utcnow().isoformat()
        self._central[name] = values
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=False)
        async_sidebar_changed(self._hass, name)

    async def async_seed(self, name: str) -> bool:
        """Seed a group from the panels that can follow it, once.

        False when already seeded, or when no such panel is connected.
        """
        from .central_settings import async_read_panels, group

        each = group(name)
        async with self._seed_locks.setdefault(name, asyncio.Lock()):
            if self._central.get(name) is not None:
                return False
            panels = await async_read_panels(self._hass, each)
            seeded = each.seed(panels)
            if seeded is None or self._central.get(name) is not None:
                return False
            _LOGGER.info("Central %s settings seeded from %d panels", name, len(panels))
            await self._async_adopt(name, seeded)
            return True

    @callback
    def schedule_seed(self) -> None:
        """Let a following panel seed its unseeded groups after the delay."""

        @callback
        def due(_now: Any) -> None:
            self._seed_due = True
            self._request_seed()

        cancel = async_call_later(self._hass, SEED_DELAY, due)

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

    def _withheld(self, entry_id: str) -> bool:
        """Whether a following panel is sent no voice settings until it adds its own."""
        return (
            self._voice is not None
            and self._voice["growing"]
            and entry_id not in self._voice["contributed"]
        )

    @callback
    def voice_reported(self, session: PanelSession) -> None:
        """A panel reported its voice configuration."""
        if self._voice is None:
            if self._seed_due and _follows_voice(session):
                self._request_voice_seed()
            return
        voice = session.voice
        if (
            self._withheld(session.entry_id)
            and voice is not None
            and voice.enabled
            and not voice.central
            and _follows_voice(session)
        ):
            self._hass.async_create_background_task(
                self.async_grow_voice(session.entry_id), f"{DOMAIN} voice grow"
            )
            async_sidebar_changed(self._hass, VOICE_TOPIC)
            return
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
        # The voice lock is held while the panels are read, so a choice made
        # meanwhile waits and applies to the seeded words rather than seeding
        # alone in their place.
        async with self.voice_command_lock, self._seed_lock, self._voice_lock:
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
            await self._async_adopt_voice(
                seeded, differed, [panel.entry_id for panel in panels]
            )
            return True

    async def async_grow_voice(self, entry_id: str) -> bool:
        """Add what one further following panel uses, once, before any owner change.

        False when the panel has already added its own, the owner has changed
        the settings, or the panel is not reporting its own voice settings.
        """
        async with self.voice_command_lock, self._seed_lock, self._voice_lock:
            if not self._withheld(entry_id):
                return False
            session = async_get_sessions(self._hass).get(entry_id)
            entry = self._hass.config_entries.async_get_entry(entry_id)
            voice = None if session is None else session.voice
            if (
                session is None
                or entry is None
                or voice is None
                or not voice.enabled
                or voice.central
                or not _follows_voice(session)
            ):
                return False
            from .device import panel_display_name

            panel = VoicePanel(
                entry_id,
                panel_display_name(self._hass, entry),
                voice.active,
                dict(voice.pipelines),
                await _async_stop_word(self._hass, session),
            )
            current = self.voice
            if current is None or not self._withheld(entry_id):
                return False
            assert self._voice is not None
            grown = grow_voice(current, panel)
            self._voice["contributed"].append(entry_id)
            change = differs(panel.panel, panel.active, grown["wake_words"])
            if change is not None and entry_id not in self._voice["differed"]:
                self._voice["differed"][entry_id] = {**change, "dismissed": False}
            _LOGGER.info(
                "Central voice settings took the wake words of panel %s: %s",
                panel.panel,
                ", ".join(grown["wake_words"]),
            )
            # A new revision even when nothing was added: the panel took the
            # current one without voice settings, and is sent them only now.
            await self._async_adopt_voice(grown, {})
            return True

    @callback
    def _request_seed(self) -> None:
        from .central_settings import groups

        sessions = async_get_sessions(self._hass)
        for each in groups():
            if self._central.get(each.name) is None and any(
                each.follows(sessions.get(entry.entry_id))
                for entry in self._hass.config_entries.async_entries(DOMAIN)
            ):
                self._hass.async_create_background_task(
                    self.async_seed(each.name), f"{DOMAIN} {each.name} seed"
                )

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
        if self._seed_due:
            self._request_seed()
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
    def _redeliver_unconfirmed(self) -> None:
        sessions = async_get_sessions(self._hass)
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            session = sessions.get(entry.entry_id)
            if (
                session is not None
                and _served(session)
                and session.shared_settings_applied != self._revision
            ):
                self._send(session, reconnect_on_failure=False)

    async def async_bring_current(self, session: PanelSession) -> bool:
        """Send the current revision to a panel that has not taken it.

        True once the panel holds the current revision, so a change that
        relies on it (a renderer Reset) never acts on older values.
        """
        if not _served(session):
            return False
        if session.shared_settings_applied == self._revision:
            return True
        await self._async_send(session, self._args(session), False)
        return session.shared_settings_applied == self._revision

    @callback
    def _send(self, session: PanelSession, *, reconnect_on_failure: bool) -> None:
        self._hass.async_create_background_task(
            self._async_send(session, self._args(session), reconnect_on_failure),
            f"{DOMAIN} shared settings",
        )

    def _args(self, session: PanelSession) -> dict[str, Any]:
        args: dict[str, Any] = {
            "id": self.token,
            "revision": self._revision,
            # A panel ignores a key it does not know, so every panel is sent
            # the gesture map; only a panel holding logs is sent its grant.
            "settings": {"gestures": self.gestures},
        }
        if "logs" in session.capabilities:
            args["settings"]["logs"] = {"sources": dict(session.log_sources)}
        # Only to a panel that follows them; absence tells it to use its own,
        # which it then reports, so it can add them first.
        if (
            (voice := self.voice) is not None
            and session.voice_central
            and not self._withheld(session.entry_id)
        ):
            args["settings"]["voice"] = voice
        # Each group only to a panel that follows it; absence tells it to use
        # its own values.
        from .central_settings import groups

        for each in groups():
            values = self._central.get(each.name)
            if values is not None and getattr(session, each.status_key) is True:
                args["settings"][each.name] = dict(values)
        return args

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
            # Only taking the current revision ends its resends: an older
            # answer arriving late leaves the current one's retry in place.
            if session.shared_settings_applied == self._revision:
                self._cancel_retry(session.entry_id)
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
        elif sessions.get(session.entry_id) is session:
            self._schedule_retry(session)

    @callback
    def _cancel_retry(self, entry_id: str) -> None:
        self._retries.pop(entry_id, None)
        if (cancel := self._retry.pop(entry_id, None)) is not None:
            cancel()

    @callback
    def _schedule_retry(self, session: PanelSession) -> None:
        """Send the current revision again later, so a refusal recovers in session."""
        entry_id = session.entry_id
        if (cancel := self._retry.pop(entry_id, None)) is not None:
            cancel()
        tries = self._retries.get(entry_id, 0)
        self._retries[entry_id] = tries + 1

        @callback
        def due(_now: Any) -> None:
            self._retry.pop(entry_id, None)
            if (
                async_get_sessions(self._hass).get(entry_id) is not session
                or not _served(session)
                or session.shared_settings_applied == self._revision
            ):
                self._retries.pop(entry_id, None)
                return
            self._send(session, reconnect_on_failure=False)

        self._retry[entry_id] = async_call_later(
            self._hass, min(RETRY_FIRST * 2**tries, RETRY_MAX), due
        )
        if not self._retry_stop_listening:
            self._retry_stop_listening = True

            @callback
            def stopping(_event: Any) -> None:
                for cancel in self._retry.values():
                    cancel()
                self._retry.clear()

            self._hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stopping)


def _served(session: PanelSession) -> bool:
    return session.shared_settings_offer is not None and session_manages(session)


def _follows_voice(session: PanelSession) -> bool:
    """Whether the panel takes central voice settings in its session."""
    return _served(session) and session.voice_central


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
    shared.schedule_seed()
