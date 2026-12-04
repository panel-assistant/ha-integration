"""Wake clips a panel hands over, kept in Home Assistant (protocol section 29).

Each clip is ``<clip>.wav`` and ``<clip>.json`` (its metadata and
``received_at``) in the panel's folder under ``.cache``, which no Home
Assistant backup includes. The JSON is written last: a clip exists once its
JSON does. Only the sidebar reads clips, through ``ui_relay``.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Any, Final

import voluptuous as vol
from aiohttp import web
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.http.decorators import require_admin
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView
from homeassistant.util import dt as dt_util

from .blob import BLOB_LIFETIME_SECONDS, BLOB_PATH, async_get_blobs
from .const import DOMAIN
from .transport_protocol import (
    MAX_WAKE_CLIP_BYTES,
    WAKE_CLIP_ID,
    _pattern,
    _strict_int,
    verify_wake_clip,
)

_LOGGER = logging.getLogger(__name__)

DATA_WAKE_CLIPS: Final = "wake_clips"
# Clips kept per panel: 7 days x 296 (2,072), the busiest panel-day of wakes in
# 60 days of production history, rounded up (protocol section 29, 2026-12-03).
# The oldest by ``received_at`` go after each store.
MAX_CLIPS_PER_PANEL: Final = 2_100
# How long a clip is kept after Panel Assistant received it: a starting value,
# to change if it proves wrong (protocol section 29, 2026-12-03).
RETENTION: Final = timedelta(days=30)
# A write cut short leaves a ``.partial`` file or a WAV without its JSON: no
# clip, but space. The daily sweep deletes such files once they are this old,
# well past any store still in progress.
LEFTOVER_AGE: Final = timedelta(hours=1)
# The most clips one sidebar list page carries.
MAX_LIST_PAGE: Final = 50
# How long a download link the sidebar asked for stays valid.
DOWNLOAD_LINK: Final = timedelta(seconds=60)
DOWNLOAD_URL: Final = "/api/panel_assistant/wake_clips/{entry_id}"
# One clip's audio, for the sidebar to play through a signed link: clip bytes
# never ride a WebSocket frame Home Assistant could log.
CLIP_URL: Final = "/api/panel_assistant/wake_clips/{entry_id}/{clip}"
# How often expiry runs, on its own timer rather than the panel backup slot.
EXPIRY_INTERVAL: Final = timedelta(days=1)
_LISTED: Final = (
    "clip",
    "recorded_at",
    "received_at",
    "wake_word",
    "phrase",
    "score",
    "cutoff",
    "command_followed",
)
_CSV_COLUMNS: Final = (*_LISTED, "version_code", "sha256")
_CHUNK: Final = 1024 * 1024
# How long the second report waits for an upload still arriving; the panel
# sends it after its upload was answered, so this only covers a race.
UPLOAD_WAIT_SECONDS: Final = 5.0


class WakeClipUploadFailed(Exception):
    """No whole upload is waiting for the clip; the panel starts over."""


@dataclass(slots=True)
class _PendingUpload:
    token: str
    received: asyncio.Future[bytes]
    metadata: dict[str, Any]
    size: int
    expires: float
    release: CALLBACK_TYPE | None = None


class WakeClipStore:
    """Every panel's clips, written one at a time per panel.

    A clip arrives in three steps, so its audio never rides a WebSocket frame
    Home Assistant could log: the panel reports it, uploads the WAV to the
    one-use blob slot the answer names, then reports it again with that path.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self.root = Path(hass.config.path(".cache", DOMAIN, "wake_clips"))
        self._locks: dict[str, asyncio.Lock] = {}
        self._pending: dict[tuple[str, str], _PendingUpload] = {}

    async def async_offer(
        self, entry_id: str, metadata: dict[str, Any], size: int
    ) -> dict[str, Any]:
        """Answer a held clip as a duplicate, or open one upload slot for it."""
        clip = metadata["clip"]
        if await self.async_store(entry_id, metadata, None):
            return {"clip": clip, "stored": True, "duplicate": True}
        now = time.monotonic()
        key = (entry_id, clip)
        for held, pending in list(self._pending.items()):
            if held == key or pending.expires <= now:
                self._drop(held)
        token, received = async_get_blobs(self._hass).upload(
            entry_id, MAX_WAKE_CLIP_BYTES
        )
        slot = _PendingUpload(
            token, received, metadata, size, now + BLOB_LIFETIME_SECONDS
        )
        self._pending[key] = slot

        @callback
        def release(_now: datetime) -> None:
            # An upload whose final report never comes: its bytes go with the slot.
            if self._pending.get(key) is slot:
                self._drop(key)

        slot.release = async_call_later(self._hass, BLOB_LIFETIME_SECONDS, release)
        return {"clip": clip, "upload": f"{BLOB_PATH}{token}"}

    @callback
    def _drop(self, key: tuple[str, str]) -> None:
        """Forget an upload slot, its timer and any bytes put there."""
        pending = self._pending.pop(key, None)
        if pending is None:
            return
        if pending.release is not None:
            pending.release()
        async_get_blobs(self._hass).discard(pending.token)

    @callback
    def async_release_uploads(self, entry_id: str | None = None) -> None:
        """Drop the open upload slots of one panel, or of every panel."""
        for key in [k for k in self._pending if entry_id in (None, k[0])]:
            self._drop(key)

    async def async_finish(
        self, entry_id: str, metadata: dict[str, Any], size: int, upload: str
    ) -> bool:
        """Keep the clip uploaded to ``upload``; True when it was already held.

        Raises ``WakeClipUploadFailed`` when no whole upload waits there and
        ``vol.Invalid`` when the upload is not the clip reported.
        """
        key = (entry_id, metadata["clip"])
        pending = self._pending.get(key)
        if pending is None or f"{BLOB_PATH}{pending.token}" != upload:
            raise WakeClipUploadFailed
        self._drop(key)
        received = pending.received
        try:
            if pending.expires <= time.monotonic():
                raise WakeClipUploadFailed
            await asyncio.wait((received,), timeout=UPLOAD_WAIT_SECONDS)
            if (
                not received.done()
                or received.cancelled()
                or received.exception() is not None
            ):
                raise WakeClipUploadFailed
            wav = received.result()
        finally:
            async_get_blobs(self._hass).discard(pending.token)
        # The first report is the record: a repeat may not change any of it.
        if (metadata, size) != (pending.metadata, pending.size):
            raise vol.Invalid("the clip changed between its reports")
        return await self.async_store(
            entry_id, metadata, verify_wake_clip(wav, metadata["sha256"], size)
        )

    def _lock(self, entry_id: str) -> asyncio.Lock:
        return self._locks.setdefault(entry_id, asyncio.Lock())

    def _folder(self, entry_id: str) -> Path:
        return self.root / entry_id

    async def async_store(
        self, entry_id: str, metadata: dict[str, Any], wav: bytes | None
    ) -> bool:
        """Keep one clip durably; True when it was already held.

        Without ``wav`` only a clip already held is finished; nothing is written
        for one that is not.
        """
        record = {**metadata, "received_at": dt_util.utcnow().isoformat()}
        async with self._lock(entry_id):
            # Removal runs after Core forgets the entry and takes this lock, so a
            # session that outlived its panel cannot recreate the folder.
            if not self._known(entry_id):
                raise LookupError(entry_id)
            return await self._hass.async_add_executor_job(
                _store, self.root, self._folder(entry_id), record, wav
            )

    def _known(self, entry_id: str) -> bool:
        entry = self._hass.config_entries.async_get_entry(entry_id)
        return entry is not None and entry.domain == DOMAIN

    async def async_expire(self) -> None:
        """Delete old clips, leftovers, and folders of removed panels."""
        await self._async_each_folder(dt_util.utcnow() - RETENTION)

    async def _async_each_folder(self, cutoff: datetime | None) -> None:
        """Expire each panel's folder (with a cutoff) and delete unowned ones.

        Each folder is judged under its own lock when its turn comes, so a panel
        added meanwhile keeps what it stored; one folder's failure is logged and
        the rest still run.
        """
        folders = await self._hass.async_add_executor_job(_folders, self.root)
        for folder in folders:
            async with self._lock(folder.name):
                known = self._known(folder.name)
                try:
                    if not known:
                        await self._hass.async_add_executor_job(_remove_folder, folder)
                    elif cutoff is not None:
                        await self._hass.async_add_executor_job(_expire, folder, cutoff)
                except OSError as err:
                    _LOGGER.warning(
                        "Wake clips in %s could not be cleared: %r", folder, err
                    )

    async def async_remove(self, entry_id: str, *, everything: bool) -> None:
        """Delete a removed panel's clips, and with the last one any unowned."""
        self.async_release_uploads(entry_id)
        async with self._lock(entry_id):
            await self._hass.async_add_executor_job(
                _remove_folder, self._folder(entry_id)
            )
        if everything:
            await self._async_each_folder(None)

    @callback
    def async_remove_later(self, entry_id: str, *, everything: bool) -> None:
        """Delete a removed panel's clips in the background."""

        async def remove() -> None:
            try:
                await self.async_remove(entry_id, everything=everything)
            except OSError:
                _LOGGER.warning("The removed panel's wake clips could not be deleted")

        self._hass.async_create_background_task(remove(), f"{DOMAIN} remove wake clips")

    async def async_list(
        self, entry_id: str, offset: int, limit: int
    ) -> dict[str, Any]:
        """Count, size and one page of the panel's clips, newest first."""
        records, size = await self._hass.async_add_executor_job(
            _records, self._folder(entry_id)
        )
        records.reverse()
        return {
            "count": len(records),
            "bytes": size,
            "clips": [
                {key: record.get(key) for key in _LISTED}
                for record in records[offset : offset + limit]
            ],
        }

    async def async_has(self, entry_id: str, clip: str) -> bool:
        """Whether the panel holds this clip."""
        return await self._hass.async_add_executor_job(
            _has_clip, self._folder(entry_id), clip
        )

    async def async_get(self, entry_id: str, clip: str) -> bytes | None:
        """One clip's WAV, or None when the panel holds no such clip."""
        return await self._hass.async_add_executor_job(
            _read_clip, self._folder(entry_id), clip
        )

    async def async_delete(self, entry_id: str, clips: Iterable[str] | None) -> int:
        """Delete the listed clips, or all of them for None; return how many."""
        async with self._lock(entry_id):
            return await self._hass.async_add_executor_job(
                _delete, self._folder(entry_id), clips
            )

    async def async_zip(self, entry_id: str) -> IO[bytes]:
        """An unnamed temporary file holding the panel's clips as a ZIP."""
        async with self._lock(entry_id):
            return await self._hass.async_add_executor_job(
                _zip, self.root, self._folder(entry_id)
            )


# --- on disk, in the executor ---------------------------------------------------


def _write(path: Path, data: bytes) -> None:
    partial = path.with_name(f".{path.name}.partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)


def _fsync_directory(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _store(root: Path, folder: Path, record: dict[str, Any], wav: bytes | None) -> bool:
    clip = record["clip"]
    # A resend after a store that failed past its JSON (directory sync) finishes
    # that store: the sync and the cap run again before the answer.
    duplicate = (folder / f"{clip}.json").exists()
    if not duplicate:
        if wav is None:
            return False
        # wake_clips/ and the panel's folder: owner-only, whatever the umask.
        for directory in (root, folder):
            directory.mkdir(parents=True, exist_ok=True)
            directory.chmod(0o700)
        # Room first: a clip the cap cannot make room for is never published, so a
        # failed store leaves the panel within the cap, and the panel retries it.
        _rotate(folder, MAX_CLIPS_PER_PANEL - 1)
        _write(folder / f"{clip}.wav", wav)
        _write(folder / f"{clip}.json", json.dumps(record).encode())
    _fsync_directory(folder)
    _rotate(folder, MAX_CLIPS_PER_PANEL, keep=clip)
    return duplicate


def _rotate(folder: Path, limit: int, keep: str | None = None) -> None:
    """Delete the oldest clips down to ``limit``; raise if one cannot go."""
    records, _ = _records(folder)
    excess = len(records) - limit
    if excess <= 0:
        return
    # Never the clip this store acknowledges, whatever the clock said: equal or
    # earlier received_at values would otherwise sort it among the oldest.
    older = [r["clip"] for r in records if r["clip"] != keep]
    _remove(folder, older[:excess])
    if len(_records(folder)[0]) > limit:
        raise OSError(f"wake clips over the cap of {MAX_CLIPS_PER_PANEL}")


def _records(folder: Path) -> tuple[list[dict[str, Any]], int]:
    """A panel's readable clip records, oldest first, and their size on disk."""
    records: list[dict[str, Any]] = []
    size = 0
    for path in folder.glob("*.json") if folder.is_dir() else ():
        try:
            record = json.loads(path.read_bytes())
            wav_size = path.with_suffix(".wav").stat().st_size
            size += path.stat().st_size + wav_size
        except OSError, ValueError:
            continue
        if isinstance(record, dict) and record.get("clip") == path.stem:
            records.append(record)
    records.sort(key=lambda r: (str(r.get("received_at")), r["clip"]))
    return records, size


def _remove(folder: Path, clips: Iterable[str]) -> int:
    removed = 0
    for clip in clips:
        json_path = folder / f"{clip}.json"
        # The JSON first: a clip whose WAV is left behind no longer exists. One
        # clip that cannot be removed leaves the rest to go; the next pass retries.
        try:
            held = json_path.exists()
            json_path.unlink(missing_ok=True)
            (folder / f"{clip}.wav").unlink(missing_ok=True)
        except OSError as err:
            _LOGGER.warning("Wake clip %s could not be deleted: %r", clip, err)
            continue
        removed += held
    return removed


def _remove_folder(folder: Path) -> None:
    # Errors propagate: the caller logs them and the next expiry pass retries a
    # folder no panel owns.
    if folder.exists():
        shutil.rmtree(folder)


def _folders(root: Path) -> list[Path]:
    return [path for path in root.iterdir() if path.is_dir()] if root.is_dir() else []


def _expire(folder: Path, cutoff: datetime) -> None:
    expired = []
    for path in folder.glob("*.json"):
        try:
            received = dt_util.parse_datetime(
                json.loads(path.read_bytes())["received_at"]
            )
        except OSError, ValueError, KeyError, TypeError:
            received = None
        if received is None or received < cutoff:
            expired.append(path.stem)
    _remove(folder, expired)
    stale = (dt_util.utcnow() - LEFTOVER_AGE).timestamp()
    for path in folder.iterdir():
        if path.suffix == ".json" or (
            path.suffix == ".wav" and path.with_suffix(".json").exists()
        ):
            continue
        try:
            if path.is_file() and path.stat().st_mtime < stale:
                path.unlink()
        except OSError:
            continue


def _has_clip(folder: Path, clip: str) -> bool:
    return (folder / f"{clip}.json").is_file() and (folder / f"{clip}.wav").is_file()


def _read_clip(folder: Path, clip: str) -> bytes | None:
    if not (folder / f"{clip}.json").exists():
        return None
    try:
        return (folder / f"{clip}.wav").read_bytes()
    except OSError:
        return None


def _delete(folder: Path, clips: Iterable[str] | None) -> int:
    if clips is not None:
        return _remove(folder, clips)
    if not folder.is_dir():
        return 0
    # Everything: the clips, and any audio an interrupted store left behind.
    removed = _remove(folder, [path.stem for path in folder.glob("*.json")])
    for path in folder.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)
    return removed


def _zip(root: Path, folder: Path) -> IO[bytes]:
    records, _ = _records(folder)
    root.mkdir(parents=True, exist_ok=True)
    # Unnamed, so nothing is left behind however the download ends.
    handle = tempfile.TemporaryFile(dir=root)  # noqa: SIM115
    try:
        with zipfile.ZipFile(handle, "w", zipfile.ZIP_STORED) as archive:
            table = io.StringIO()
            writer = csv.writer(table)
            writer.writerow(_CSV_COLUMNS)
            for record in records:
                wav = folder / f"{record['clip']}.wav"
                if not wav.is_file():
                    continue
                archive.write(wav, wav.name)
                writer.writerow([record.get(key) for key in _CSV_COLUMNS])
            archive.writestr("metadata.csv", table.getvalue())
        handle.seek(0)
    except BaseException:
        handle.close()
        raise
    return handle


# --- the integration's one store ------------------------------------------------


def async_get_wake_clips(hass: HomeAssistant) -> WakeClipStore:
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    store: WakeClipStore = domain_data.setdefault(DATA_WAKE_CLIPS, WakeClipStore(hass))
    return store


def async_setup_wake_clips(hass: HomeAssistant) -> None:
    """Create the store, serve its audio, and expire old clips now and daily."""
    store = async_get_wake_clips(hass)
    if getattr(hass, "http", None) is not None:
        hass.http.register_view(WakeClipDownloadView(store))
        hass.http.register_view(WakeClipAudioView(store))

    @callback
    def expire(_now: datetime | None = None) -> None:
        hass.async_create_background_task(
            _async_expire_logged(store), f"{DOMAIN} expire wake clips"
        )

    expire()
    async_track_time_interval(hass, expire, EXPIRY_INTERVAL, cancel_on_shutdown=True)

    @callback
    def release(_event: Event) -> None:
        store.async_release_uploads()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, release)


async def _async_expire_logged(store: WakeClipStore) -> None:
    try:
        await store.async_expire()
    except OSError as err:
        _LOGGER.warning("Old wake clips could not be deleted: %r", err)


class WakeClipAudioView(HomeAssistantView):
    """Give an administrator one clip's WAV, for the sidebar to play."""

    url = CLIP_URL
    name = "api:panel_assistant:wake_clip"
    requires_auth = True

    def __init__(self, store: WakeClipStore) -> None:
        self._store = store

    @require_admin
    async def get(self, request: web.Request, entry_id: str, clip: str) -> web.Response:
        if WAKE_CLIP_ID.fullmatch(clip) is None:
            return web.Response(status=404)
        wav = await self._store.async_get(entry_id, clip)
        if wav is None:
            return web.Response(status=404)
        return web.Response(
            body=wav, content_type="audio/wav", headers={"Cache-Control": "no-store"}
        )


class WakeClipDownloadView(HomeAssistantView):
    """Give an administrator a panel's clips as a ZIP with a metadata CSV."""

    url = DOWNLOAD_URL
    name = "api:panel_assistant:wake_clips"
    requires_auth = True

    def __init__(self, store: WakeClipStore) -> None:
        self._store = store

    @require_admin
    async def get(self, request: web.Request, entry_id: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app[KEY_HASS]
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            return web.Response(status=404)
        handle = await self._store.async_zip(entry_id)
        try:
            response = web.StreamResponse(
                headers={
                    "Content-Type": "application/zip",
                    "Content-Disposition": 'attachment; filename="wake-clips.zip"',
                    "Cache-Control": "no-store",
                }
            )
            await response.prepare(request)
            while chunk := await hass.async_add_executor_job(handle.read, _CHUNK):
                await response.write(chunk)
            await response.write_eof()
            return response
        finally:
            await hass.async_add_executor_job(handle.close)


_clip_id = _pattern(WAKE_CLIP_ID)
# The sidebar's wake clip ops and their arguments (protocol section 29).
WAKE_CLIP_OPS: Final[dict[str, Callable[[Any], Any]]] = {
    "voice.wake_clips.list": vol.Schema(
        {
            vol.Optional("offset", default=0): _strict_int(0, MAX_CLIPS_PER_PANEL),
            vol.Optional("limit", default=MAX_LIST_PAGE): _strict_int(1, MAX_LIST_PAGE),
        },
        extra=vol.REMOVE_EXTRA,
    ),
    "voice.wake_clips.get": vol.Schema(
        {vol.Required("clip"): _clip_id}, extra=vol.REMOVE_EXTRA
    ),
    "voice.wake_clips.delete": vol.Any(
        vol.Schema(
            {
                vol.Required("clips"): vol.All(
                    [_clip_id], vol.Length(max=MAX_CLIPS_PER_PANEL)
                )
            },
            extra=vol.REMOVE_EXTRA,
        ),
        vol.Schema({vol.Required("all"): True}, extra=vol.REMOVE_EXTRA),
    ),
    "voice.wake_clips.download": vol.Schema({}, extra=vol.REMOVE_EXTRA),
}


async def async_answer_wake_clip_op(
    hass: HomeAssistant,
    refresh_token_id: str | None,
    entry_id: str,
    request: dict[str, Any],
) -> dict[str, Any] | None:
    """One sidebar wake clip op's result, or None to refuse it."""
    op = request["op"]
    try:
        args = WAKE_CLIP_OPS[op](request["args"])
    except vol.Invalid:
        return None
    clips = async_get_wake_clips(hass)
    if op == "voice.wake_clips.list":
        return await clips.async_list(entry_id, args["offset"], args["limit"])
    if op == "voice.wake_clips.get":
        if not await clips.async_has(entry_id, args["clip"]):
            return None
        path = CLIP_URL.format(entry_id=entry_id, clip=args["clip"])
        return {"clip": args["clip"], "url": _sign(hass, path, refresh_token_id)}
    if op == "voice.wake_clips.delete":
        return {"deleted": await clips.async_delete(entry_id, args.get("clips"))}
    return {
        "url": _sign(hass, DOWNLOAD_URL.format(entry_id=entry_id), refresh_token_id)
    }


def _sign(hass: HomeAssistant, path: str, refresh_token_id: str | None) -> str:
    return async_sign_path(hass, path, DOWNLOAD_LINK, refresh_token_id=refresh_token_id)
