"""The central voice settings in the sidebar's All panels Voice card.

The card reads and sets the wake words every panel with a microphone listens
for, each word's Assist pipeline and the stop word (kept in
``shared_settings.py``), and adds and removes the custom and community models
Panel Assistant installs on every panel (kept in ``wake_words.py``). Its first
read seeds unseeded settings from the panels that can follow them.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable, Container
from typing import Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .panel_names import panel_display_name
from .runtime import async_get_shared_settings
from .shared_settings import (
    MAX_PIPELINE_ID,
    MAX_VOICE_WAKE_WORDS,
    VOICE_TOPIC,
    LastWakeWord,
)
from .transport_protocol import CAPABILITY_VOICE
from .transport_sessions import async_get_sessions, async_sidebar_changed
from .voice_platform import satellite_known
from .wake_words import (
    BUNDLED,
    MAX_MANIFEST_BYTES,
    MAX_MODEL_BYTES,
    WakeWordNameRefused,
    WakeWordRefused,
    async_get_shared_wake_words,
    community_catalogue,
)
from .wire_values import WAKE_WORD_ID

_LOGGER = logging.getLogger(__name__)

# The card's own errors, each with a plain message.
ERR_REFUSED: Final = "wake_word_refused"
ERR_NAME: Final = "wake_word_name"
ERR_DOWNLOAD: Final = "wake_word_download_failed"
ERR_LAST_WORD: Final = "last_wake_word"
ERR_INVALID: Final = "invalid_voice"
ERR_UNAVAILABLE: Final = "wake_word_unavailable"
_WORD_ID: Final = vol.All(str, vol.Match(WAKE_WORD_ID))


def _status(
    hass: HomeAssistant, phrases: dict[str, str], available: Container[str]
) -> dict[str, Any]:
    """Which connected panels with a microphone follow the settings, which cannot.

    A word a panel lacks is installing when it is ``available`` (bundled, or a
    copy Panel Assistant can send); no panel is ever sent any other word.
    """
    sessions = async_get_sessions(hass)
    following: list[str] = []
    installing: list[dict[str, Any]] = []
    no_copy: list[dict[str, Any]] = []
    cannot: list[str] = []
    waiting: list[str] = []
    microphones = 0
    for entry in hass.config_entries.async_entries(DOMAIN):
        session = sessions.get(entry.entry_id)
        if session is None or CAPABILITY_VOICE not in session.capabilities:
            continue
        voice = session.voice
        if voice is None or (
            voice.microphone is not None and voice.microphone.presence == "absent"
        ):
            continue
        microphones += 1
        name = panel_display_name(hass, entry)
        if not session.voice_central:
            cannot.append(name)
        elif not voice.central:
            # With voice off there is nothing to wait for.
            if voice.enabled:
                waiting.append(name)
        else:
            following.append(name)
            for rows, sendable in ((installing, True), (no_copy, False)):
                if missing := [
                    phrases.get(word, word)
                    for word in voice.missing
                    if (word in available) is sendable
                ]:
                    rows.append({"panel": name, "words": missing})
    return {
        "microphones": microphones,
        "following": sorted(following, key=str.casefold),
        "waiting": sorted(waiting, key=str.casefold),
        "installing": sorted(installing, key=lambda row: row["panel"].casefold()),
        "no_copy": sorted(no_copy, key=lambda row: row["panel"].casefold()),
        "cannot_follow": sorted(cannot, key=str.casefold),
    }


def _pipelines(hass: HomeAssistant) -> list[dict[str, str]]:
    if "assist_pipeline" not in hass.config.components:
        return []
    from homeassistant.components.assist_pipeline import async_get_pipelines

    return [
        {"id": pipeline.id, "name": pipeline.name}
        for pipeline in async_get_pipelines(hass)
        if len(pipeline.id) <= MAX_PIPELINE_ID
    ]


async def _async_view(hass: HomeAssistant, *, seed: bool = True) -> dict[str, Any]:
    shared = async_get_shared_settings(hass)
    if seed and shared.voice is None:
        await shared.async_seed_voice()
    # Read together, before anything is awaited: the revision names exactly
    # the settings shown.
    voice, revision = shared.voice, shared.revision
    kept = await async_get_shared_wake_words(hass).async_words()
    words: list[dict[str, Any]] = [
        {"id": word_id, "phrase": phrase, "source": "bundled"}
        for word_id, phrase in BUNDLED.items()
    ]
    words += [
        {"id": word.id, "phrase": word.phrase, "source": word.source}
        for word in kept
        if word.id not in BUNDLED
    ]
    listed = {word["id"] for word in words}
    # A chosen community word Panel Assistant keeps no copy of stays on offer,
    # so adding it can still reach the panels that lack it.
    retained = set(listed)
    # A chosen word Panel Assistant does not keep: a panel's own model, named
    # as a panel reports it.
    reported: dict[str, str] = {}
    sessions = async_get_sessions(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        session = sessions.get(entry.entry_id)
        voice_report = session.voice if session is not None else None
        for word in voice_report.wake_words if voice_report is not None else ():
            reported.setdefault(word.id, word.phrase)
    for word_id in voice["wake_words"] if voice is not None else ():
        if word_id not in listed:
            words.append(
                {
                    "id": word_id,
                    "phrase": reported.get(word_id, word_id),
                    "source": "panel",
                }
            )
            listed.add(word_id)
    community = [
        {
            "id": entry.id,
            "phrase": entry.wake_word,
            "author": entry.author,
            "license": entry.license,
            "license_url": entry.license_url,
        }
        for entry in community_catalogue().values()
        if entry.id not in retained
    ]
    phrases = {word["id"]: word["phrase"] for word in words}
    status = _status(
        hass, phrases, {*BUNDLED, *(word.id for word in kept if word.installable)}
    )
    known = any(
        satellite_known(hass, entry)
        for entry in hass.config_entries.async_entries(DOMAIN)
    )
    return {
        # Rises with every change to the shared settings: the card shows no
        # view older than one it has shown.
        "revision": revision,
        "seeded": voice is not None,
        "wake_words": voice["wake_words"] if voice is not None else [],
        "pipelines": voice["pipelines"] if voice is not None else {},
        "stop_word": voice["stop_word"] if voice is not None else True,
        "words": words,
        "community": community,
        "assist_pipelines": _pipelines(hass),
        "status": status,
        "differed": [
            {
                **row,
                "gains": [phrases.get(word, word) for word in row["gains"]],
                "loses": [phrases.get(word, word) for word in row["loses"]],
            }
            for row in shared.voice_differed
        ],
        # Hidden when no panel has a microphone.
        "visible": voice is not None or status["microphones"] > 0 or known,
    }


def _one_at_a_time(
    handler: Callable[
        [HomeAssistant, ActiveConnection, dict[str, Any]], Awaitable[None]
    ],
) -> Callable[[HomeAssistant, ActiveConnection, dict[str, Any]], Awaitable[None]]:
    """Run a Voice card command whole under the fleet voice command lock."""

    @functools.wraps(handler)
    async def run(
        hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
    ) -> None:
        async with async_get_shared_settings(hass).voice_command_lock:
            await handler(hass, connection, msg)

    return run


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/voice"})
@async_response
async def ws_voice(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Show the central voice settings, the words to choose from and who follows."""
    connection.send_result(msg["id"], await _async_view(hass))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/voice/set",
        vol.Exclusive("wake_words", "change"): vol.All(
            [_WORD_ID], vol.Length(max=MAX_VOICE_WAKE_WORDS)
        ),
        # One word chosen or dropped, applied to the words kept at the time.
        vol.Exclusive("enable", "change"): _WORD_ID,
        vol.Exclusive("disable", "change"): _WORD_ID,
        vol.Exclusive("wake_word", "change"): _WORD_ID,
        vol.Optional("pipeline"): vol.All(str, vol.Length(max=MAX_PIPELINE_ID)),
        vol.Exclusive("stop_word", "change"): bool,
    }
)
@async_response
@_one_at_a_time
async def ws_voice_set(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Change the active wake words, one word's pipeline or the stop word."""
    shared = async_get_shared_settings(hass)
    if "wake_words" in msg and not msg["wake_words"]:
        connection.send_error(
            msg["id"], ERR_LAST_WORD, "Every panel needs at least one wake word."
        )
        return
    # A word newly chosen must have a model every panel can be sent: bundled,
    # or kept by Panel Assistant. Checked under the command lock, so a word
    # removed by another card meanwhile is refused; words already chosen, such
    # as a panel's own seeded from it, stay without being checked again.
    voice = shared.voice
    chosen = set(voice["wake_words"]) if voice is not None else set()
    asked = msg.get("wake_words") or ([msg["enable"]] if "enable" in msg else [])
    if new := [word for word in asked if word not in chosen and word not in BUNDLED]:
        kept = {
            word.id
            for word in await async_get_shared_wake_words(hass).async_words()
            if word.installable
        }
        if missing := [word for word in new if word not in kept]:
            connection.send_error(
                msg["id"],
                ERR_UNAVAILABLE,
                f"{', '.join(missing)} is no longer kept by Panel Assistant; "
                "reload to see the wake words there are.",
            )
            return
    pipeline = None
    if "wake_word" in msg:
        pipeline = (msg["wake_word"], msg.get("pipeline", ""))
    try:
        changed = await shared.async_set_voice(
            wake_words=msg.get("wake_words"),
            enable=msg.get("enable"),
            disable=msg.get("disable"),
            pipeline=pipeline,
            stop_word=msg.get("stop_word"),
        )
    except LastWakeWord as err:
        connection.send_error(msg["id"], ERR_LAST_WORD, str(err))
        return
    except vol.Invalid as err:
        connection.send_error(msg["id"], ERR_INVALID, str(err))
        return
    if changed:
        async_sidebar_changed(hass, VOICE_TOPIC)
    connection.send_result(msg["id"], await _async_view(hass, seed=False))


async def _async_choose(hass: HomeAssistant, word_id: str) -> None:
    """Tick a newly added word, when there is room for it."""
    shared = async_get_shared_settings(hass)
    voice = shared.voice
    chosen = voice["wake_words"] if voice is not None else []
    if word_id not in chosen and len(chosen) < MAX_VOICE_WAKE_WORDS:
        try:
            await shared.async_set_voice(enable=word_id)
        except vol.Invalid:
            # Chosen elsewhere up to the limit meanwhile: added, not chosen.
            return


@require_admin
@websocket_command(
    {vol.Required("type"): f"{DOMAIN}/voice/add", vol.Required("wake_word"): _WORD_ID}
)
@async_response
@_one_at_a_time
async def ws_voice_add(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Download a community wake word, install it on every panel and choose it."""
    try:
        word = await async_get_shared_wake_words(hass).async_download(msg["wake_word"])
    except WakeWordRefused as err:
        _LOGGER.warning("Wake word %s was not added: %s", msg["wake_word"], err)
        connection.send_error(msg["id"], ERR_DOWNLOAD, str(err))
        return
    await _async_choose(hass, word.id)
    async_sidebar_changed(hass, VOICE_TOPIC)
    connection.send_result(msg["id"], await _async_view(hass, seed=False))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/voice/import",
        # The .json file's name gives the id, as on a panel's own import.
        vol.Required("name"): vol.All(str, vol.Length(min=1, max=255)),
        vol.Required("manifest"): vol.All(str, vol.Length(max=MAX_MANIFEST_BYTES)),
        # Base64 of the .tflite file.
        vol.Required("model"): vol.All(
            str, vol.Length(min=1, max=(MAX_MODEL_BYTES + 2) // 3 * 4)
        ),
    }
)
@async_response
@_one_at_a_time
async def ws_voice_import(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Keep a wake word uploaded on the card, install it everywhere, choose it."""
    try:
        word = await async_get_shared_wake_words(hass).async_import(
            msg["name"], msg["manifest"], msg["model"]
        )
    except WakeWordRefused as err:
        _LOGGER.warning("Wake word file %r was not imported: %s", msg["name"], err)
        code = ERR_NAME if isinstance(err, WakeWordNameRefused) else ERR_REFUSED
        connection.send_error(msg["id"], code, str(err))
        return
    await _async_choose(hass, word.id)
    async_sidebar_changed(hass, VOICE_TOPIC)
    connection.send_result(msg["id"], await _async_view(hass, seed=False))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/voice/remove",
        vol.Required("wake_word"): _WORD_ID,
    }
)
@async_response
@_one_at_a_time
async def ws_voice_remove(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove a kept wake word from every panel and from the chosen words."""
    word_id = msg["wake_word"]
    store = async_get_shared_wake_words(hass)
    if word_id not in {word.id for word in await store.async_words()}:
        connection.send_error(
            msg["id"], ERR_UNAVAILABLE, "Panel Assistant keeps no such wake word."
        )
        return
    # Dropped from the chosen words as they are when the change is made, so
    # a choice made meanwhile stays.
    try:
        await async_get_shared_settings(hass).async_set_voice(disable=word_id)
    except LastWakeWord as err:
        connection.send_error(msg["id"], ERR_LAST_WORD, str(err))
        return
    await store.async_remove(word_id)
    async_sidebar_changed(hass, VOICE_TOPIC)
    connection.send_result(msg["id"], await _async_view(hass, seed=False))


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/voice/dismiss"})
@async_response
@_one_at_a_time
async def ws_voice_dismiss(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Stop showing which panels listened for other words before."""
    await async_get_shared_settings(hass).async_dismiss_voice_differed()
    connection.send_result(msg["id"], await _async_view(hass, seed=False))


@callback
def async_setup_voice_settings(hass: HomeAssistant) -> None:
    """Register the sidebar's voice commands."""
    for command in (
        ws_voice,
        ws_voice_set,
        ws_voice_add,
        ws_voice_import,
        ws_voice_remove,
        ws_voice_dismiss,
    ):
        websocket_api.async_register_command(hass, command)
