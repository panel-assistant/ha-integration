"""Wake words kept once by Panel Assistant and installed on every panel.

This store is the one home of custom and community models. A model arrives
from three places: an import uploaded on the All panels Voice card, a
community model Panel Assistant downloads itself from the same pinned list
the app uses (``wake_word_downloads.json``, the app's
``wakeword-downloads.json``), or an import made on one panel's Configure page.
Removing a model asks each panel to delete the copy Panel Assistant sent
(``voice.wake_words.remove``); an owner's own model of that id stays.

The Configure path, unchanged:

An administrator imports a microWakeWord model on one panel's Configure page in
the sidebar. That request passes through the relay (``ui_relay.py``), and once
that panel has installed it, so its wake-word engine has accepted it, Panel
Assistant keeps the model and installs it on every other panel with a
microphone, and on each panel that connects later. A panel reports the
SHA-256 of each imported model it holds in its voice configuration, so Panel
Assistant sends a model only to a panel that does not already hold that copy.

The model moves as a blob the panel fetches and checks against its size and
SHA-256. A panel that holds a model of its owner's own under the same name
keeps it: only a copy Panel Assistant sent before (named in ``replaces``) is
replaced. A panel that cannot take the model is tried again on its next
session; a refusal the owner must act on is a Repair, anything else a warning.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import aiohttp
import yarl
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .blob import async_get_blobs
from .const import DOMAIN, help_url
from .panel_names import panel_display_name, sidebar_url
from .store_save import async_save_or_log
from .transport_protocol import OUTCOME_APPLIED
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage_outcome,
    session_manages,
)
from .wire_values import WAKE_WORD_ID

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)

DATA_SHARED_WAKE_WORDS: Final = "shared_wake_words"
STORAGE_KEY: Final = f"{DOMAIN}.wake_words"
STORAGE_VERSION: Final = 1
# The panel's Configure import, relayed from the sidebar.
OP_RELAYED_IMPORT: Final = "voice.wake_words.set"
# What Panel Assistant asks each other panel.
OP_SHARED_IMPORT: Final = "voice.wake_words.import"
# Delete the copy Panel Assistant sent; the panel keeps an owner's own model.
OP_SHARED_REMOVE: Final = "voice.wake_words.remove"
# The models shipped in every app; never imported or removed here.
BUNDLED: Final = {
    "okay_nabu": "Okay Nabu",
    "hey_jarvis": "Hey Jarvis",
    "hey_mycroft": "Hey Mycroft",
    "alexa": "Alexa",
}
SOURCE_OWN: Final = "own"
SOURCE_COMMUNITY: Final = "community"
DOWNLOADS: Final = Path(__file__).with_name("wake_word_downloads.json")
DOWNLOAD_TIMEOUT: Final = 60.0
MAX_PHRASE: Final = 64
MAX_LANGUAGES: Final = 16
_SHA256: Final = re.compile(r"^[0-9a-f]{64}\Z")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
IMPORT_TIMEOUT: Final = 60.0
MODEL_TYPE: Final = "application/octet-stream"
# The panel's own bounds (WakeWordCatalog); the panel checks them again.
MAX_MANIFEST_BYTES: Final = 16 * 1024
MAX_MODEL_BYTES: Final = 2 * 1024 * 1024
MAX_FEATURE_STEP_SIZE_MS: Final = 30
MAX_SLIDING_WINDOW_SIZE: Final = 1000
MAX_TENSOR_ARENA_SIZE: Final = 1048576
# Earlier copies a newer model of the same name may replace on a panel.
MAX_EARLIER: Final = 32
ISSUE_PREFIX: Final = "wake_word"
ISSUE_KEPT: Final = "wake_word_kept"
ISSUE_REFUSED: Final = "wake_word_refused"
CODE_UNKNOWN_COMMAND: Final = "unknown_command"
CODE_INVALID_VALUE: Final = "invalid_value"


def _decode_model(encoded: str) -> tuple[bytes, str] | None:
    """Decode a shared model and hash it, or None when it is not a valid one."""
    try:
        model = base64.b64decode(encoded, validate=True)
    except binascii.Error, ValueError:
        return None
    if not 0 < len(model) <= MAX_MODEL_BYTES:
        return None
    return model, hashlib.sha256(model).hexdigest()


@dataclass(frozen=True, slots=True)
class SharedWakeWord:
    """One model Panel Assistant installs on every panel."""

    id: str
    phrase: str
    manifest: str
    sha256: str
    # Copies sent before under this id, which this one may replace.
    earlier: tuple[str, ...] = ()
    # Where it came from: the owner's own model, or a community download.
    source: str = SOURCE_OWN

    @property
    def installable(self) -> bool:
        """Whether this model's manifest stays within current microfrontend bounds."""
        return _bounded_micro_params(self.manifest)


class WakeWordRefused(Exception):
    """A model Panel Assistant will not keep, with the reason for the log."""


class WakeWordNameRefused(WakeWordRefused):
    """An import whose file name gives an id that cannot be used or is taken."""


@dataclass(frozen=True, slots=True)
class CommunityWakeWord:
    """One entry of the pinned community list, as the app reads it."""

    id: str
    wake_word: str
    author: str
    license: str
    license_url: str
    source: str
    manifest_url: str
    manifest_sha256: str
    model_sha256: str
    model_bytes: int


def _community_entry(item: Any) -> CommunityWakeWord | None:
    """One well-formed entry, or None (the app's DownloadableWakeWord.parse)."""
    if not isinstance(item, dict):
        return None
    fields: dict[str, Any] = {}
    for key in (
        "id",
        "wake_word",
        "author",
        "license",
        "license_url",
        "source",
        "manifest_url",
        "manifest_sha256",
        "model_sha256",
    ):
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        fields[key] = value
    for key in ("license_url", "source", "manifest_url"):
        if not fields[key].startswith("https://"):
            return None
    if not all(
        _SHA256.match(fields[key]) for key in ("manifest_sha256", "model_sha256")
    ):
        return None
    size = item.get("model_bytes")
    if type(size) is not int or size <= 0 or not WAKE_WORD_ID.match(fields["id"]):
        return None
    return CommunityWakeWord(**fields, model_bytes=size)


def _load_catalogue() -> dict[str, CommunityWakeWord]:
    try:
        models = json.loads(DOWNLOADS.read_text()).get("models", [])
    except OSError, ValueError, AttributeError:
        return {}
    found: dict[str, CommunityWakeWord] = {}
    for item in models if isinstance(models, list) else []:
        entry = _community_entry(item)
        if entry is not None and entry.id not in BUNDLED and entry.id not in found:
            found[entry.id] = entry
    return found


# Read once, as the module is imported (off the event loop).
_CATALOGUE: Final = _load_catalogue()


def community_catalogue() -> dict[str, CommunityWakeWord]:
    """The pinned community list, minus any entry taking a bundled id."""
    return dict(_CATALOGUE)


def id_for(name: str) -> str | None:
    """The id an imported model takes from its file name (the app's idFor)."""
    stem = name.rsplit(".", 1)[0] if "." in name else name
    reduced = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")[:64]
    return reduced if WAKE_WORD_ID.match(reduced) else None


def parse_manifest(wake_word_id: str, manifest: str) -> dict[str, Any]:
    """A microWakeWord manifest the app would accept, or WakeWordRefused.

    Mirrors the app's MicroWakeWordModelConfig.parse and WakeWordCatalog.unfit,
    so a model kept here is one every panel can install.
    """
    if len(manifest.encode()) > MAX_MANIFEST_BYTES:
        raise WakeWordRefused("the .json file is too large")
    try:
        root = json.loads(manifest)
    except ValueError as err:
        raise WakeWordRefused("the .json file is not valid JSON") from err
    if not isinstance(root, dict) or root.get("type") != "micro":
        raise WakeWordRefused("the .json file is not a microWakeWord manifest")
    micro = root.get("micro")
    if not isinstance(micro, dict):
        raise WakeWordRefused("the manifest has no micro section")
    cutoff = micro.get("probability_cutoff")
    if (
        isinstance(cutoff, bool)
        or not isinstance(cutoff, (int, float))
        or not 0 <= cutoff <= 1
    ):
        raise WakeWordRefused("the manifest has an invalid probability_cutoff")
    step = micro.get("feature_step_size")
    if type(step) is not int or not 1 <= step <= MAX_FEATURE_STEP_SIZE_MS:
        raise WakeWordRefused("the manifest has an invalid feature_step_size")
    window = micro.get("sliding_window_size")
    if type(window) is not int or not 1 <= window <= MAX_SLIDING_WINDOW_SIZE:
        raise WakeWordRefused("the manifest has an invalid sliding_window_size")
    model = root.get("model")
    if not isinstance(model, str) or not model or "/" in model:
        raise WakeWordRefused("the manifest has an invalid model file")
    if model == f"{wake_word_id}.json":
        raise WakeWordRefused("the model file cannot share the manifest's name")
    if not _bounded_arena(manifest):
        raise WakeWordRefused("the manifest has an invalid tensor_arena_size")
    phrase = root.get("wake_word") or wake_word_id
    languages = root.get("trained_languages", [])
    if (
        not isinstance(phrase, str)
        or len(phrase) > MAX_PHRASE
        or _CONTROL.search(phrase)
    ):
        raise WakeWordRefused(
            f"the wake word phrase must be at most {MAX_PHRASE} plain characters"
        )
    if (
        not isinstance(languages, list)
        or len(languages) > MAX_LANGUAGES
        or any(
            not isinstance(item, str) or len(item) > 16 or _CONTROL.search(item)
            for item in languages
        )
    ):
        raise WakeWordRefused(
            "the manifest lists too many trained languages, or one that is too long"
        )
    return root


def _bounded_arena(manifest: str) -> bool:
    """Mirror the panel's 0..1 MiB arena bound before retaining native input."""
    try:
        arena = json.loads(manifest).get("micro", {}).get("tensor_arena_size", 0)
        return type(arena) is int and 0 <= arena <= MAX_TENSOR_ARENA_SIZE
    except AttributeError, TypeError, ValueError:
        return False


def _bounded_micro_params(manifest: str) -> bool:
    """Mirror the panel's step, window, and arena bounds before retaining or sharing."""
    try:
        micro = json.loads(manifest).get("micro")
        if not isinstance(micro, dict):
            return False
        step = micro.get("feature_step_size")
        window = micro.get("sliding_window_size")
        arena = micro.get("tensor_arena_size", 0)
        return (
            type(step) is int
            and 1 <= step <= MAX_FEATURE_STEP_SIZE_MS
            and type(window) is int
            and 1 <= window <= MAX_SLIDING_WINDOW_SIZE
            and type(arena) is int
            and 0 <= arena <= MAX_TENSOR_ARENA_SIZE
        )
    except AttributeError, TypeError, ValueError:
        return False


def issue_id(entry_id: str, wake_word_id: str) -> str:
    """One issue per panel and shared wake word."""
    return f"{ISSUE_PREFIX}_{entry_id}_{wake_word_id}"


class SharedWakeWords:
    """The shared models, their files, and each panel's convergence on them."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with nothing loaded."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # Beside the index Store, never at its own path.
        self._models = Path(hass.config.path(".storage", f"{DOMAIN}.wake_word_models"))
        self._words: dict[str, SharedWakeWord] | None = None
        # Per removed id, the copies Panel Assistant sent: a panel still holding
        # one (it was away at the removal) is asked to delete it when it reports.
        self._removed: dict[str, tuple[str, ...]] = {}
        self._load_lock = asyncio.Lock()
        # One record at a time, from reading the earlier copies to removing
        # unnamed files: two at once could each delete the other's new model.
        self._record_lock = asyncio.Lock()
        # Entries converging now, and those asked again meanwhile.
        self._running: set[str] = set()
        self._again: set[str] = set()
        # Per entry, the session tried and the (id, SHA-256) it sent: each
        # session gets one attempt per model.
        self._tried: dict[str, tuple[PanelSession, set[tuple[str, str]]]] = {}

    async def _async_words(self) -> dict[str, SharedWakeWord]:
        async with self._load_lock:
            if self._words is None:
                data = await self._store.async_load()
                self._words = {}
                removed = data.get("removed") if isinstance(data, dict) else None
                for key, shas in (removed if isinstance(removed, dict) else {}).items():
                    if WAKE_WORD_ID.match(str(key)) and isinstance(shas, list):
                        self._removed[key] = tuple(
                            sha
                            for sha in shas
                            if isinstance(sha, str) and _SHA256.match(sha)
                        )
                for item in data.get("words", []) if isinstance(data, dict) else []:
                    try:
                        word = SharedWakeWord(
                            id=item["id"],
                            phrase=item["phrase"],
                            manifest=item["manifest"],
                            sha256=item["sha256"],
                            earlier=tuple(item.get("earlier", ())),
                            # Kept before sources were recorded: an owner's import.
                            source=SOURCE_COMMUNITY
                            if item.get("source") == SOURCE_COMMUNITY
                            else SOURCE_OWN,
                        )
                    except KeyError, TypeError:
                        continue
                    if WAKE_WORD_ID.match(word.id):
                        self._words[word.id] = word
            return self._words

    def _model_path(self, sha256: str) -> Path:
        # Named by content: a file and the index entry that names it can never
        # disagree, whatever a crash or a later import of the id leaves behind.
        return self._models / f"{sha256}.tflite"

    async def async_record(
        self, source_entry_id: str, args: dict[str, Any], result: Any
    ) -> None:
        """Keep a model one panel installed from the sidebar, then share it.

        The panel it was imported on already holds it, so it is not asked; a
        report it sent while this was being kept is judged again here.
        """
        wake_word_id = result.get("id") if isinstance(result, dict) else None
        phrase = result.get("wake_word") if isinstance(result, dict) else None
        manifest = args.get("manifest")
        encoded = args.get("model")
        if (
            not isinstance(wake_word_id, str)
            or not WAKE_WORD_ID.match(wake_word_id)
            or not isinstance(phrase, str)
            or not isinstance(manifest, str)
            or len(manifest.encode()) > MAX_MANIFEST_BYTES
            or not _bounded_micro_params(manifest)
            or not isinstance(encoded, str)
        ):
            return
        # Decoding and hashing a model of up to 2 MiB runs in the executor.
        decoded = await self._hass.async_add_executor_job(_decode_model, encoded)
        if decoded is None:
            return
        model, sha256 = decoded
        async with self._record_lock:
            if not await self._async_keep(
                wake_word_id, phrase, manifest, model, sha256
            ):
                return
        _LOGGER.info("Wake word %s is now installed on every panel", wake_word_id)
        # The source's report of the new copy can arrive before the index named it.
        ir.async_delete_issue(
            self._hass, DOMAIN, issue_id(source_entry_id, wake_word_id)
        )
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            if entry.entry_id != source_entry_id:
                self.converge(entry.entry_id)

    async def _async_keep(
        self,
        wake_word_id: str,
        phrase: str,
        manifest: str,
        model: bytes,
        sha256: str,
        source: str = SOURCE_OWN,
    ) -> bool:
        """Write the model and the index naming it; False when already kept."""
        words = await self._async_words()
        held = words.get(wake_word_id)
        if held is not None and (held.sha256, held.manifest) == (sha256, manifest):
            return False
        # A removed id's sent copies are earlier copies of this one: a panel
        # that missed the removal has this replace them.
        previous = (
            (*held.earlier, held.sha256)
            if held is not None
            else self._removed.get(wake_word_id, ())
        )
        earlier = tuple(dict.fromkeys(item for item in previous if item != sha256))[
            -MAX_EARLIER:
        ]
        self._removed.pop(wake_word_id, None)
        await self._hass.async_add_executor_job(
            _write_atomically, self._model_path(sha256), model
        )
        words[wake_word_id] = SharedWakeWord(
            wake_word_id, phrase, manifest, sha256, earlier, source
        )
        await self._async_save(words)
        return True

    async def _async_save(self, words: dict[str, SharedWakeWord]) -> None:
        data = {
            "words": [
                {
                    "id": word.id,
                    "phrase": word.phrase,
                    "manifest": word.manifest,
                    "sha256": word.sha256,
                    "earlier": list(word.earlier),
                    "source": word.source,
                }
                for word in words.values()
            ],
            "removed": {key: list(shas) for key, shas in self._removed.items()},
        }
        await async_save_or_log(self._store, data)
        # Before 2027.1 Core only logs a failed write, so ask the disk: a model
        # the saved index still names stays until a later save replaces it. While
        # Core stops, the save is only queued, and reading it back proves nothing.
        if (
            self._hass.state is not CoreState.stopping
            and await self._store.async_load() == data
        ):
            await self._hass.async_add_executor_job(
                _remove_unnamed, self._models, {word.sha256 for word in words.values()}
            )

    async def async_words(self) -> list[SharedWakeWord]:
        """Every model kept, in the order they were added."""
        return list((await self._async_words()).values())

    async def async_import(
        self, name: str, manifest: str, encoded: str
    ) -> SharedWakeWord:
        """Keep a model uploaded on the All panels card and install it everywhere.

        Checked here as the app checks an import, since no panel installed it
        first; each panel's engine checks it again as it installs.
        """
        wake_word_id = id_for(name)
        if wake_word_id is None:
            raise WakeWordNameRefused(
                "the wake word needs a name made of letters or digits"
            )
        if wake_word_id in BUNDLED:
            raise WakeWordNameRefused(f'"{wake_word_id}" is a bundled wake word')
        root = parse_manifest(wake_word_id, manifest)
        decoded = await self._hass.async_add_executor_job(_decode_model, encoded)
        if decoded is None:
            raise WakeWordRefused("the .tflite file is empty or too large")
        model, sha256 = decoded
        phrase = root.get("wake_word") or wake_word_id
        async with self._record_lock:
            held = (await self._async_words()).get(wake_word_id)
            # No panel's engine has loaded these bytes yet, so they never
            # replace a word the panels already use: removing it comes first.
            if held is not None and (held.sha256, held.manifest) != (
                sha256,
                manifest,
            ):
                raise WakeWordNameRefused(
                    f'"{wake_word_id}" is already kept; remove it before'
                    " importing a new model with that name"
                )
            await self._async_keep(
                wake_word_id, phrase, manifest, model, sha256, SOURCE_OWN
            )
            word = (await self._async_words())[wake_word_id]
        self._converge_all()
        return word

    async def async_download(self, wake_word_id: str) -> SharedWakeWord:
        """Download one community model from the pinned list and install it everywhere.

        The same URLs, size bound and SHA-256 pins as the app's own download:
        bytes that differ from their pin are refused.
        """
        entry = community_catalogue().get(wake_word_id)
        if entry is None:
            raise WakeWordRefused(f'"{wake_word_id}" is not a community wake word')
        words = await self._async_words()
        held = words.get(wake_word_id)
        if held is not None and held.source == SOURCE_OWN:
            raise WakeWordRefused(f'"{wake_word_id}" is already one of your own')
        if held is not None and held.sha256 == entry.model_sha256:
            return held
        manifest_bytes = await self._async_fetch(
            entry.manifest_url, MAX_MANIFEST_BYTES, entry.manifest_sha256
        )
        try:
            manifest = manifest_bytes.decode()
        except UnicodeDecodeError as err:
            raise WakeWordRefused("the downloaded manifest is not text") from err
        root = parse_manifest(wake_word_id, manifest)
        if (
            root.get("wake_word") != entry.wake_word
            or root.get("author") != entry.author
        ):
            raise WakeWordRefused(
                "the downloaded manifest does not match the list entry"
            )
        model_url = str(yarl.URL(entry.manifest_url).join(yarl.URL(root["model"])))
        model = await self._async_fetch(
            model_url, entry.model_bytes, entry.model_sha256
        )
        async with self._record_lock:
            await self._async_keep(
                wake_word_id,
                entry.wake_word,
                manifest,
                model,
                entry.model_sha256,
                SOURCE_COMMUNITY,
            )
            word = (await self._async_words())[wake_word_id]
        self._converge_all()
        return word

    async def _async_fetch(self, url: str, max_bytes: int, sha256: str) -> bytes:
        session = async_get_clientsession(self._hass)
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT), session.get(url) as response:
                response.raise_for_status()
                # One read returns what has arrived so far, not the whole body.
                body = b""
                async for chunk in response.content.iter_chunked(64 * 1024):
                    body += chunk
                    if len(body) > max_bytes:
                        break
        except (TimeoutError, aiohttp.ClientError) as err:
            raise WakeWordRefused("the download did not complete") from err
        if len(body) > max_bytes:
            raise WakeWordRefused("the download is larger than the list says")
        if hashlib.sha256(body).hexdigest() != sha256:
            raise WakeWordRefused("the download does not match its pinned SHA-256")
        return body

    async def async_remove(self, wake_word_id: str) -> bool:
        """Forget one model and ask every panel to delete the copy it was sent."""
        async with self._record_lock:
            words = await self._async_words()
            word = words.pop(wake_word_id, None)
            if word is None:
                return False
            self._removed[wake_word_id] = tuple(
                dict.fromkeys(
                    (*self._removed.get(wake_word_id, ()), *word.earlier, word.sha256)
                )
            )[-MAX_EARLIER:]
            await self._async_save(words)
        # A panel that refused the word, or kept its own, holds no copy to delete:
        # its Repair ends here, and a corrected import is sent in this session.
        for _, tried in self._tried.values():
            tried.difference_update([key for key in tried if key[0] == wake_word_id])
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            ir.async_delete_issue(
                self._hass, DOMAIN, issue_id(entry.entry_id, wake_word_id)
            )
        self._converge_all()
        return True

    @callback
    def _converge_all(self) -> None:
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            self.converge(entry.entry_id)

    @callback
    def converge(self, entry_id: str) -> None:
        """Bring one panel to the shared models, in the background."""
        if entry_id in self._running:
            self._again.add(entry_id)
            return
        self._running.add(entry_id)
        self._hass.async_create_background_task(
            self._async_converge(entry_id), f"{DOMAIN} shared wake words"
        )

    async def _async_converge(self, entry_id: str) -> None:
        try:
            while True:
                self._again.discard(entry_id)
                await self._async_converge_once(entry_id)
                if entry_id not in self._again:
                    return
        finally:
            self._running.discard(entry_id)

    async def _async_converge_once(self, entry_id: str) -> None:
        session = async_get_sessions(self._hass).get(entry_id)
        voice = session.voice if session is not None else None
        if session is None or voice is None or not session_manages(session):
            return
        words = await self._async_words()
        if not words and not self._removed:
            return
        tried_session, tried = self._tried.get(entry_id, (None, set()))
        if tried_session is not session:
            tried = set()
            self._tried[entry_id] = (session, tried)
        reported = {word.id: word.sha256 for word in voice.wake_words}
        for wake_word_id, shas in list(self._removed.items()):
            held = reported.get(wake_word_id)
            if wake_word_id in words or held is None or held not in shas:
                continue
            if (wake_word_id, f"remove:{held}") in tried:
                continue
            tried.add((wake_word_id, f"remove:{held}"))
            if not await self._async_send_remove(session, wake_word_id):
                return
        # A copy: a model recorded while this awaits a panel must not break it.
        for word in list(words.values()):
            if not word.installable:
                continue
            if word.id in reported:
                held = reported[word.id]
                if held == word.sha256:
                    ir.async_delete_issue(
                        self._hass, DOMAIN, issue_id(entry_id, word.id)
                    )
                    continue
                if held is None:
                    # A bundled wake word of that name, or an app that does not
                    # report what it holds: nothing to compare, so nothing sent.
                    continue
                if held not in word.earlier:
                    self._raise(entry_id, word, ISSUE_KEPT)
                    continue
            if (word.id, word.sha256) in tried:
                continue
            tried.add((word.id, word.sha256))
            if not await self._async_send(session, word):
                return

    async def _async_send(self, session: PanelSession, word: SharedWakeWord) -> bool:
        """Ask the panel to install one model; False when it can take none now."""
        entry_id = session.entry_id
        try:
            model = await self._hass.async_add_executor_job(
                self._model_path(word.sha256).read_bytes
            )
        except OSError:
            _LOGGER.warning("The shared wake word %s could not be read", word.id)
            return True
        _LOGGER.debug(
            "Installing the shared wake word %s on panel %s", word.id, entry_id
        )
        blobs = async_get_blobs(self._hass)
        token, reference = await blobs.async_download(entry_id, model, MODEL_TYPE)
        try:
            outcome = await async_manage_outcome(
                self._hass,
                session,
                OP_SHARED_IMPORT,
                IMPORT_TIMEOUT,
                args={
                    "name": word.id,
                    "manifest": word.manifest,
                    "blob": reference,
                    "replaces": list(word.earlier),
                },
            )
        except HomeAssistantError:
            _LOGGER.warning(
                "Panel %s did not answer while installing the shared wake word %s;"
                " it is tried again when it next connects",
                entry_id,
                word.id,
            )
            return False
        finally:
            blobs.discard(token)
        if outcome.outcome == OUTCOME_APPLIED:
            ir.async_delete_issue(self._hass, DOMAIN, issue_id(entry_id, word.id))
            return True
        if outcome.code == CODE_UNKNOWN_COMMAND:
            _LOGGER.warning(
                "Panel %s cannot take shared wake words until its app is updated",
                entry_id,
            )
            return False
        reason = (
            outcome.result.get("error") if isinstance(outcome.result, dict) else None
        )
        if outcome.code == CODE_INVALID_VALUE and isinstance(reason, str):
            self._raise(entry_id, word, ISSUE_REFUSED, reason[:200])
            return True
        _LOGGER.warning(
            "Panel %s could not install the shared wake word %s (%s);"
            " it is tried again when it next connects",
            entry_id,
            word.id,
            outcome.code or outcome.outcome,
        )
        return True

    async def _async_send_remove(
        self, session: PanelSession, wake_word_id: str
    ) -> bool:
        """Ask the panel to delete the copy it was sent; False when it can take none."""
        try:
            outcome = await async_manage_outcome(
                self._hass,
                session,
                OP_SHARED_REMOVE,
                IMPORT_TIMEOUT,
                args={"id": wake_word_id},
            )
        except HomeAssistantError:
            return False
        if outcome.outcome == OUTCOME_APPLIED:
            ir.async_delete_issue(
                self._hass, DOMAIN, issue_id(session.entry_id, wake_word_id)
            )
            # {id, removed, reason}: a copy sent before the app marked what it
            # was sent is kept as the owner's ("kept"); "not_held" is gone.
            reply = outcome.result if isinstance(outcome.result, dict) else {}
            if reply.get("removed") is False and reply.get("reason") == "kept":
                _LOGGER.info(
                    "Panel %s kept its copy of the wake word %s as its own",
                    session.entry_id,
                    wake_word_id,
                )
            return True
        if outcome.code == CODE_UNKNOWN_COMMAND:
            _LOGGER.warning(
                "Panel %s cannot remove shared wake words until its app is updated",
                session.entry_id,
            )
            return True
        _LOGGER.warning(
            "Panel %s did not remove the wake word %s (%s)",
            session.entry_id,
            wake_word_id,
            outcome.code or outcome.outcome,
        )
        return True

    def _raise(
        self, entry_id: str, word: SharedWakeWord, key: str, reason: str = ""
    ) -> None:
        entry = self._hass.config_entries.async_get_entry(entry_id)
        # The answer can arrive after the word was removed or replaced.
        if entry is None or (self._words or {}).get(word.id) != word:
            return

        placeholders = {
            "panel": panel_display_name(self._hass, entry),
            "wake_word": word.phrase,
            "configure_url": sidebar_url(entry_id, "configure", "cfg-voice_wake_words"),
        }
        if key == ISSUE_REFUSED:
            placeholders["reason"] = reason
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            issue_id(entry_id, word.id),
            # A refusal states a failure, so it offers a report.
            is_fixable=key == ISSUE_REFUSED,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            learn_more_url=help_url("repair", issue=key),
            translation_placeholders={
                **placeholders,
                "learn_more_url": help_url("repair", issue=key),
            },
            data={"entry_id": entry_id},
        )


def _remove_unnamed(directory: Path, named: set[str]) -> None:
    for path in directory.glob("*.tflite"):
        if path.stem not in named:
            path.unlink(missing_ok=True)


def _write_atomically(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".partial")
    with temporary.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def async_get_shared_wake_words(hass: HomeAssistant) -> SharedWakeWords:
    """Return the domain's shared wake words."""
    data = hass.data.setdefault(DOMAIN, {})
    shared: SharedWakeWords | None = data.get(DATA_SHARED_WAKE_WORDS)
    if shared is None:
        shared = data[DATA_SHARED_WAKE_WORDS] = SharedWakeWords(hass)
    return shared


@callback
def async_delete_wake_word_issues(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Withdraw a panel's issues when it is unloaded or removed."""
    prefix = f"{ISSUE_PREFIX}_{entry.entry_id}_"
    for domain, key in list(ir.async_get(hass).issues):
        if domain == DOMAIN and key.startswith(prefix):
            ir.async_delete_issue(hass, DOMAIN, key)
