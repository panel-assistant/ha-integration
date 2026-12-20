"""Verified recovery uploads through the panel's authenticated HTTP route."""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.blob import (
    BLOB_PATH,
    MAX_UPLOAD_BYTES,
    BlobRegistry,
    BlobTransferError,
    async_get_blobs,
)
from custom_components.panel_assistant.const import CONF_TRANSPORT_USER_ID, DOMAIN


@pytest.fixture
async def upload_slot(
    hass: HomeAssistant, hass_read_only_user: Any
) -> tuple[BlobRegistry, str]:
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_TRANSPORT_USER_ID: hass_read_only_user.id}
    )
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, "http", {})
    return async_get_blobs(hass), entry.entry_id


async def test_file_upload_streams_before_eof_and_accepts_only_its_panel_once(
    upload_slot: tuple[BlobRegistry, str],
    hass_client: Any,
    hass_read_only_access_token: str,
    tmp_path: Path,
) -> None:
    blobs, entry_id = upload_slot
    first = b"a" * (64 * 1024)
    last = b"tail"
    digest = hashlib.sha256(first + last).hexdigest()
    path = tmp_path / "raw.sqlite3"
    await asyncio.to_thread(path.touch)
    token, received = blobs.upload_file(entry_id, path, len(first + last), digest)
    url = BLOB_PATH + token
    other = await hass_client()
    panel = await hass_client(hass_read_only_access_token)
    assert (await other.put(url, data=first + last)).status == 404
    assert (await panel.get(url)).status == 404

    finish = asyncio.Event()

    async def body() -> AsyncIterator[bytes]:
        yield first
        await finish.wait()
        yield last

    async with asyncio.TaskGroup() as tasks:

        async def upload() -> Any:
            return await panel.put(url, data=body())

        response = tasks.create_task(upload())
        try:
            async with asyncio.timeout(5):
                while await asyncio.to_thread(path.read_bytes) != first:
                    pass
            assert not received.done()
        finally:
            finish.set()

    assert response.result().status == 200
    assert await response.result().json() == {
        "size": len(first + last),
        "sha256": digest,
    }
    assert await received == str(path)
    assert (await panel.put(url, data=first + last)).status == 404
    assert await asyncio.to_thread(path.read_bytes) == first + last
    blobs.discard(token)


@pytest.mark.parametrize(
    ("body", "advertised_body", "status"),
    [
        pytest.param(b"abc", b"abc", 400, id="short"),
        pytest.param(b"right!", b"right!", 413, id="oversize"),
        pytest.param(b"wrong", b"right", 400, id="checksum"),
    ],
)
async def test_file_upload_rejects_wrong_length_or_digest(
    upload_slot: tuple[BlobRegistry, str],
    hass_client: Any,
    hass_read_only_access_token: str,
    tmp_path: Path,
    body: bytes,
    advertised_body: bytes,
    status: int,
) -> None:
    blobs, entry_id = upload_slot
    path = tmp_path / "raw.sqlite3"
    await asyncio.to_thread(path.touch)
    token, received = blobs.upload_file(
        entry_id, path, 5, hashlib.sha256(advertised_body).hexdigest()
    )
    panel = await hass_client(hass_read_only_access_token)
    url = BLOB_PATH + token
    assert (await panel.put(url, data=body)).status == status
    with pytest.raises(BlobTransferError):
        await received
    assert (await panel.put(url, data=b"right")).status == 404
    blobs.discard(token)


async def test_recovery_upload_accepts_more_than_the_in_memory_upload_limit(
    upload_slot: tuple[BlobRegistry, str],
    hass_client: Any,
    hass_read_only_access_token: str,
    tmp_path: Path,
) -> None:
    blobs, entry_id = upload_slot
    chunk = b"x" * (64 * 1024)
    count = MAX_UPLOAD_BYTES // len(chunk) + 1
    digest = hashlib.sha256()
    for _ in range(count):
        digest.update(chunk)
    path = tmp_path / "raw.sqlite3"
    await asyncio.to_thread(path.touch)
    token, received = blobs.upload_file(
        entry_id, path, len(chunk) * count, digest.hexdigest()
    )

    async def body() -> AsyncIterator[bytes]:
        for _ in range(count):
            yield chunk

    panel = await hass_client(hass_read_only_access_token)
    response = await panel.put(BLOB_PATH + token, data=body())

    assert response.status == 200
    assert await received == str(path)
    assert (await asyncio.to_thread(path.stat)).st_size == len(chunk) * count
    blobs.discard(token)
