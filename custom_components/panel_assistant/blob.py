"""One-use byte transfers between Panel Assistant and a panel it cannot reach.

A panel that holds its session but whose address Home Assistant cannot open
moves large bodies itself: it fetches an app Panel Assistant registered, and
uploads a backup Panel Assistant asked for, through the one view here, with its
own Home Assistant credential. Frames on the session are too small for either.

Each transfer is minted per request, belongs to one panel entry, is accepted
only from that entry's bound panel user, works once and expires after ten
minutes. Anything else is answered as if the token did not exist.

The sidebar's browser moves bytes to and from a panel the same way, through
the embed view rather than the view here: such a transfer is bound to the
administrator whose embed session minted it, and only the embed view can use
it (see ``embed.py``).
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from aiohttp import web
from homeassistant.components.http.const import KEY_HASS_REFRESH_TOKEN_ID
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.http import HomeAssistantView

from .const import DOMAIN
from .local_account_transport import panel_auth_matches

DATA_BLOBS: Final = "blobs"
BLOB_PATH: Final = "/api/panel_assistant/blob/"
BLOB_LIFETIME_SECONDS: Final = 600.0
# The largest backup the HTTP route receives into memory.
MAX_UPLOAD_BYTES: Final = 64 * 1024 * 1024
_CHUNK_BYTES: Final = 64 * 1024

# Read through the module, so a test can move the clock.
_now = time.monotonic


def sha256_hex(data: bytes) -> str:
    """Return the SHA-256 of ``data``; run it in the executor for large bodies."""
    return hashlib.sha256(data).hexdigest()


class BlobTransferError(Exception):
    """An upload that started and could not be received whole."""


@dataclass(slots=True)
class _FileUpload:
    path: Path
    size: int
    sha256: str
    received: asyncio.Future[str]


@dataclass(slots=True)
class _Transfer:
    entry_id: str
    expires: float
    data: bytes | None = None
    # A large download is sent from a file instead of memory.
    path: str | None = None
    received: asyncio.Future[bytes] | None = None
    file_upload: _FileUpload | None = None
    content_type: str = "application/octet-stream"
    max_bytes: int = 0
    used: bool = field(default=False)
    # Set for a browser's transfer: the administrator it belongs to.
    user_id: str | None = None
    # Forgets the transfer once it expires, whether or not anything else runs.
    sweep: CALLBACK_TYPE | None = None


class BlobRegistry:
    """The transfers Panel Assistant has minted and not yet seen finish."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._transfers: dict[str, _Transfer] = {}

    def _mint(self, transfer: _Transfer) -> str:
        token = secrets.token_urlsafe(32)

        @callback
        def _expired(_: datetime) -> None:
            transfer.sweep = None
            if self._transfers.get(token) is transfer:
                self.discard(token)

        self._transfers[token] = transfer
        transfer.sweep = async_call_later(
            self._hass,
            BLOB_LIFETIME_SECONDS,
            HassJob(_expired, cancel_on_shutdown=True),
        )
        return token

    @callback
    def download(
        self,
        entry_id: str,
        data: bytes,
        content_type: str,
        user_id: str | None = None,
        *,
        sha256: str,
    ) -> tuple[str, dict[str, Any]]:
        """Register bytes the panel may fetch once; return the token and reference.

        With ``user_id``, the bytes are for that administrator's browser. The
        caller supplies the SHA-256 of ``data``: hashing a body of up to
        hundreds of megabytes here would hold the event loop, so it is
        computed in the executor by ``async_download`` or known already.
        """
        token = self._mint(
            _Transfer(
                entry_id=entry_id,
                expires=_now() + BLOB_LIFETIME_SECONDS,
                data=data,
                content_type=content_type,
                user_id=user_id,
            )
        )
        return token, {
            "url": f"{BLOB_PATH}{token}",
            "size": len(data),
            "sha256": sha256,
            "type": content_type,
        }

    async def async_download(
        self,
        entry_id: str,
        data: bytes,
        content_type: str,
        user_id: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Hash ``data`` in the executor, then register it like ``download``."""
        digest = await self._hass.async_add_executor_job(sha256_hex, data)
        return self.download(entry_id, data, content_type, user_id, sha256=digest)

    @callback
    def download_file(
        self,
        entry_id: str,
        path: str,
        size: int,
        sha256: str,
        content_type: str,
    ) -> tuple[str, dict[str, Any]]:
        """Register a file the panel may fetch once, streamed from disk.

        The caller has checked its size and SHA-256 and keeps the file until
        the panel's operation ends.
        """
        token = self._mint(
            _Transfer(
                entry_id=entry_id,
                expires=_now() + BLOB_LIFETIME_SECONDS,
                path=path,
                content_type=content_type,
            )
        )
        return token, {
            "url": f"{BLOB_PATH}{token}",
            "size": size,
            "sha256": sha256,
            "type": content_type,
        }

    @callback
    def upload(
        self,
        entry_id: str,
        max_bytes: int = MAX_UPLOAD_BYTES,
        user_id: str | None = None,
    ) -> tuple[str, asyncio.Future[bytes]]:
        """Open a slot the panel may fill once; the future resolves with its bytes.

        With ``user_id``, the slot is for that administrator's browser.
        """
        received: asyncio.Future[bytes] = self._hass.loop.create_future()
        token = self._mint(
            _Transfer(
                entry_id=entry_id,
                expires=_now() + BLOB_LIFETIME_SECONDS,
                received=received,
                max_bytes=max_bytes,
                user_id=user_id,
            )
        )
        return token, received

    @callback
    def upload_file(
        self, entry_id: str, path: str | Path, size: int, sha256: str
    ) -> tuple[str, asyncio.Future[str]]:
        """Receive a verified upload into the caller's private, empty file.

        The caller owns the file and discards the token when the operation
        finishes. The future resolves with the path only after verification.
        """
        received: asyncio.Future[str] = self._hass.loop.create_future()
        token = self._mint(
            _Transfer(
                entry_id=entry_id,
                expires=_now() + BLOB_LIFETIME_SECONDS,
                file_upload=_FileUpload(Path(path), size, sha256, received),
            )
        )
        return token, received

    @callback
    def take(self, token: str, entry_id: str, user_id: str) -> bytes | None:
        """Return, once, the bytes a browser uploaded for one entry."""
        transfer = self._transfers.get(token)
        received = transfer.received if transfer is not None else None
        if (
            transfer is None
            or received is None
            or transfer.entry_id != entry_id
            or transfer.user_id != user_id
            or not received.done()
            or received.cancelled()
            or received.exception() is not None
        ):
            return None
        del self._transfers[token]
        # The pending sweep holds the transfer, and with it the bytes, until it fires.
        if transfer.sweep is not None:
            transfer.sweep()
            transfer.sweep = None
        return received.result()

    @callback
    def discard(self, token: str) -> None:
        """Forget a transfer whose caller finished or failed."""
        transfer = self._transfers.pop(token, None)
        if transfer is not None and transfer.sweep is not None:
            transfer.sweep()
            transfer.sweep = None
        if transfer is None:
            return
        received = (
            transfer.file_upload.received
            if transfer.file_upload is not None
            else transfer.received
        )
        if received is None:
            return
        if not received.done():
            received.cancel()
        elif not received.cancelled():
            # Mark a failed upload's error as seen; its caller already gave up.
            received.exception()

    def claim(
        self,
        token: str,
        user_id: str,
        *,
        upload: bool,
        entry_id: str | None = None,
        refresh_id: str | None = None,
    ) -> _Transfer | None:
        """Use a live transfer of the right direction, for its own user only.

        Without ``entry_id`` the caller is a panel, and the transfer must be
        its entry's; with it the caller is that entry's sidebar browser, and
        the transfer must be one minted for that browser's administrator.
        """
        transfer = self._transfers.get(token)
        if (
            transfer is None
            or transfer.used
            or transfer.expires <= _now()
            or (transfer.received is not None or transfer.file_upload is not None)
            != upload
        ):
            return None
        if entry_id is None:
            entry = self._hass.config_entries.async_get_entry(transfer.entry_id)
            if (
                transfer.user_id is not None
                or entry is None
                or not panel_auth_matches(self._hass, entry, user_id, refresh_id)
            ):
                return None
        elif transfer.user_id != user_id or transfer.entry_id != entry_id:
            return None
        transfer.used = True
        if not upload:
            # A download is sent once from the transfer returned here, so its
            # bytes need not stay behind.
            self.discard(token)
        return transfer


def _not_found() -> web.Response:
    return web.Response(status=404)


def send(transfer: _Transfer) -> web.StreamResponse:
    """Answer a claimed download with its bytes."""
    if transfer.path is not None:
        return web.FileResponse(
            transfer.path,
            headers={
                "Cache-Control": "no-store",
                "Content-Type": transfer.content_type,
            },
        )
    if transfer.data is None:
        return _not_found()
    return web.Response(
        body=transfer.data,
        content_type=transfer.content_type,
        headers={"Cache-Control": "no-store"},
    )


def _write_file_chunk(path: Path, offset: int, chunk: bytes) -> None:
    # Opening an existing file lets the caller unlink it on timeout even
    # while a write is queued. No executor job can recreate a discarded file.
    with path.open("r+b") as stream:
        stream.seek(offset)
        stream.write(chunk)


async def _receive_file(request: web.Request, upload: _FileUpload) -> web.Response:
    loop = asyncio.get_running_loop()
    received = upload.received
    size = 0
    digest = hashlib.sha256()
    try:
        async for chunk in request.content.iter_chunked(_CHUNK_BYTES):
            if received.cancelled():
                return _not_found()
            if size + len(chunk) > upload.size:
                raise web.HTTPRequestEntityTooLarge(
                    max_size=upload.size, actual_size=size + len(chunk)
                )
            await loop.run_in_executor(
                None, _write_file_chunk, upload.path, size, chunk
            )
            size += len(chunk)
            digest.update(chunk)
        if size != upload.size or digest.hexdigest() != upload.sha256:
            raise web.HTTPBadRequest(reason="Upload size or checksum mismatch")
    except asyncio.CancelledError:
        received.cancel()
        raise
    except web.HTTPClientError as err:
        if not received.done():
            received.set_exception(BlobTransferError(err.reason))
        return web.Response(status=err.status)
    except Exception as err:
        if received.cancelled():
            return _not_found()
        received.set_exception(BlobTransferError("upload interrupted"))
        raise web.HTTPBadRequest from err
    if received.cancelled():
        return _not_found()
    received.set_result(str(upload.path))
    return web.json_response({"size": size, "sha256": upload.sha256})


async def receive(request: web.Request, transfer: _Transfer) -> web.Response:
    """Receive one bounded upload into a claimed slot."""
    if transfer.file_upload is not None:
        return await _receive_file(request, transfer.file_upload)
    received = transfer.received
    if received is None:
        return _not_found()
    chunks: list[bytes] = []
    size = 0
    # Hashed a chunk at a time as it arrives, never the whole body at once.
    digest = hashlib.sha256()
    try:
        # Read in chunks: request.read() is capped by the server's own
        # request size limit, which a panel backup can exceed.
        async for chunk in request.content.iter_chunked(_CHUNK_BYTES):
            chunks.append(chunk)
            digest.update(chunk)
            size += len(chunk)
            if size > transfer.max_bytes:
                raise BlobTransferError("too large")
    except BlobTransferError as err:
        if not received.done():
            received.set_exception(err)
        return web.Response(status=413)
    except Exception as err:
        if not received.done():
            received.set_exception(BlobTransferError("upload interrupted"))
        raise web.HTTPBadRequest from err
    # Joined in the executor: bytes.join releases the GIL for a large body, so
    # assembling up to the browser upload limit never stalls the event loop.
    data = await asyncio.get_running_loop().run_in_executor(None, b"".join, chunks)
    del chunks
    if received.cancelled():
        # Its caller gave up while the bytes arrived.
        return _not_found()
    received.set_result(data)
    return web.json_response({"size": len(data), "sha256": digest.hexdigest()})


class BlobView(HomeAssistantView):
    """Serve or receive one transfer for the panel that owns it."""

    url = BLOB_PATH + "{token}"
    name = "api:panel_assistant:blob"
    requires_auth = True

    def __init__(self, registry: BlobRegistry) -> None:
        self.registry = registry

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        """Send registered bytes once."""
        transfer = self.registry.claim(
            token,
            request["hass_user"].id,
            upload=False,
            refresh_id=request.get(KEY_HASS_REFRESH_TOKEN_ID),
        )
        return _not_found() if transfer is None else send(transfer)

    async def put(self, request: web.Request, token: str) -> web.Response:
        """Receive one bounded upload into its waiting slot."""
        transfer = self.registry.claim(
            token,
            request["hass_user"].id,
            upload=True,
            refresh_id=request.get(KEY_HASS_REFRESH_TOKEN_ID),
        )
        return _not_found() if transfer is None else await receive(request, transfer)


@callback
def async_get_blobs(hass: HomeAssistant) -> BlobRegistry:
    """Return the domain's transfers, registering the view the first time."""
    data = hass.data.setdefault(DOMAIN, {})
    registry: BlobRegistry | None = data.get(DATA_BLOBS)
    if registry is None:
        registry = data[DATA_BLOBS] = BlobRegistry(hass)
        hass.http.register_view(BlobView(registry))
    return registry
