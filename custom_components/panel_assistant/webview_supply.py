"""Home Assistant downloads a panel's WebView update and hands it over its session.

A panel that may reach only Home Assistant cannot download its WebView update
itself. Home Assistant fetches the exact file the panel names, from the one
host that publishes them, checks its size and SHA-256, and offers it as a
one-use blob the panel fetches with its own credential. The panel checks the
same hash against the update compiled into it, so Home Assistant only carries
the bytes; it never chooses them.

Files are kept while a panel uses them and for an hour after, so panels that
update one after another download the file once.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import shutil
import struct
import tempfile
import zipfile
from collections.abc import AsyncIterator, Callable, Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

import aiohttp
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later

from .blob import async_get_blobs
from .const import DOMAIN
from .webview import (
    EMPTY_WEBVIEW_POLICY,
    WEBVIEW_HOST,
    WebViewPolicy,
    abis_compatible,
    parse_chromium_major,
)

_LOGGER = logging.getLogger(__name__)

DATA_SUPPLY: Final = "webview_supply"
APK_TYPE: Final = "application/vnd.android.package-archive"
# The largest WebView file a panel may name; the biggest published is 262 MB.
MAX_WEBVIEW_BYTES: Final = 512 * 1024 * 1024
# Room left on Home Assistant's disk after the file is written.
_FREE_MARGIN_BYTES: Final = 256 * 1024 * 1024
_KEEP_SECONDS: Final = 3600.0
_DOWNLOAD_SECONDS: Final = 1800.0
_CHUNK_BYTES: Final = 1024 * 1024
_DIRECTORY: Final = "panel_assistant_webview"


def webview_url(sha256: str) -> str:
    """The only address a WebView file is fetched from: fixed host, pinned hash."""
    return f"https://{WEBVIEW_HOST}/downloads/webview/{sha256}.apk"


class SupplyError(Exception):
    """Home Assistant could not supply the file; ``cause`` reads like the app's."""

    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


@dataclass(slots=True)
class _File:
    users: int = 0
    sweep: CALLBACK_TYPE | None = None


@dataclass(slots=True)
class WebViewSupply:
    """The WebView files Home Assistant holds for its panels."""

    hass: HomeAssistant
    directory: str
    files: dict[str, _File] = field(default_factory=dict)
    # One per file: fetching it and removing an expired copy never overlap.
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    swept: bool = False

    @contextlib.asynccontextmanager
    async def async_lease(self, sha256: str, size: int) -> AsyncIterator[str]:
        """Hold the verified file for one panel's update; raise SupplyError."""
        held = self.files.setdefault(sha256, _File())
        held.users += 1
        if held.sweep is not None:
            held.sweep()
            held.sweep = None
        try:
            # One panel at a time: the first downloads, the next finds the
            # file on disk and checks its hash again before using it.
            async with self.locks.setdefault(sha256, asyncio.Lock()):
                path = await self._async_fetch(sha256, size)
            yield path
        finally:
            held.users -= 1
            if held.users == 0:

                @callback
                def _expired(_now: datetime) -> None:
                    held.sweep = None
                    self.hass.async_create_background_task(
                        self._async_forget(sha256), f"{DOMAIN} forget WebView file"
                    )

                held.sweep = async_call_later(
                    self.hass,
                    _KEEP_SECONDS,
                    HassJob(_expired, cancel_on_shutdown=True),
                )

    async def _async_forget(self, sha256: str) -> None:
        """Remove an unused file; a panel that leases it meanwhile downloads anew."""
        async with self.locks.setdefault(sha256, asyncio.Lock()):
            held = self.files.get(sha256)
            if held is None or held.users:
                return
            del self.files[sha256]
            await self.hass.async_add_executor_job(self._remove, sha256)

    def _path(self, sha256: str) -> str:
        return os.path.join(self.directory, f"{sha256}.apk")

    def _remove(self, sha256: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.remove(self._path(sha256))

    def _prepare(self) -> None:
        """Make the private directory and clear a previous run's files."""
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        if not self.swept:
            self.swept = True
            for name in os.listdir(self.directory):
                if name.removesuffix(".part").removesuffix(".apk") not in self.files:
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(self.directory, name))

    def _has_room(self, size: int) -> bool:
        return shutil.disk_usage(self.directory).free >= size + _FREE_MARGIN_BYTES

    def _matches(self, path: str, sha256: str, size: int) -> bool:
        digest = hashlib.sha256()
        try:
            if os.path.getsize(path) != size:
                return False
            with open(path, "rb") as file:
                while chunk := file.read(_CHUNK_BYTES):
                    digest.update(chunk)
        except OSError:
            return False
        return digest.hexdigest() == sha256

    async def _async_fetch(self, sha256: str, size: int) -> str:
        """Download, check and keep the file; return its path."""
        if not 0 < size <= MAX_WEBVIEW_BYTES:
            raise SupplyError("too_large")
        path = self._path(sha256)
        partial = f"{path}.part"
        try:
            await self.hass.async_add_executor_job(self._prepare)
        except OSError as err:
            raise SupplyError("failed") from err
        if await self.hass.async_add_executor_job(self._matches, path, sha256, size):
            return path
        if not await self.hass.async_add_executor_job(self._has_room, size):
            raise SupplyError("no_space")
        writer = _Writer(partial)
        try:
            await self.hass.async_add_executor_job(writer.open)
            async with asyncio.timeout(_DOWNLOAD_SECONDS):
                await self._async_download(sha256, size, writer)
            await self.hass.async_add_executor_job(writer.close)
            if writer.size != size or writer.digest.hexdigest() != sha256:
                raise SupplyError("mismatch")
            await self.hass.async_add_executor_job(os.replace, partial, path)
        except TimeoutError as err:
            raise SupplyError("timed_out") from err
        except OSError as err:
            raise SupplyError("failed") from err
        finally:
            await self.hass.async_add_executor_job(writer.discard)
        return path

    async def _async_download(self, sha256: str, size: int, writer: _Writer) -> None:
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                webview_url(sha256),
                timeout=aiohttp.ClientTimeout(sock_connect=15, sock_read=60),
            ) as response:
                if response.status == 404:
                    raise SupplyError("not_found")
                if response.status != 200:
                    raise SupplyError(f"http_{response.status}")
                declared = response.headers.get(aiohttp.hdrs.CONTENT_LENGTH, "")
                if declared.isdigit() and int(declared) > size:
                    raise SupplyError("too_large")
                buffer = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    buffer.extend(chunk)
                    if writer.size + len(buffer) > size:
                        raise SupplyError("too_large")
                    if len(buffer) >= _CHUNK_BYTES:
                        await self.hass.async_add_executor_job(
                            writer.write, bytes(buffer)
                        )
                        buffer.clear()
                if buffer:
                    await self.hass.async_add_executor_job(writer.write, bytes(buffer))
        except aiohttp.ClientConnectorDNSError as err:
            raise SupplyError("unresolved") from err
        except aiohttp.ClientConnectorError as err:
            raise SupplyError("unreachable") from err
        except (TimeoutError, aiohttp.ServerTimeoutError) as err:
            raise SupplyError("timed_out") from err
        except aiohttp.ClientError as err:
            raise SupplyError("failed") from err


class _Writer:
    """The partial file, hashed as it is written; used only from the executor."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.digest = hashlib.sha256()
        self.size = 0
        self._file: Any = None

    def open(self) -> None:
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self._file = os.fdopen(descriptor, "wb")

    def write(self, data: bytes) -> None:
        self._file.write(data)
        self.digest.update(data)
        self.size += len(data)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def discard(self) -> None:
        self.close()
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.path)


async def async_get_webview_supply(hass: HomeAssistant) -> WebViewSupply:
    """Return the domain's WebView files."""
    data = hass.data.setdefault(DOMAIN, {})
    supply: WebViewSupply | None = data.get(DATA_SUPPLY)
    if supply is None:
        # Outside the configuration directory, so a backup taken while a
        # panel updates never carries a 262 MB WebView. One directory per
        # configuration, so a restart finds and clears its own leftovers.
        # The first gettempdir() in a process writes a probe file into each
        # candidate directory, so it runs in the executor.
        root = await hass.async_add_executor_job(tempfile.gettempdir)
        config = hashlib.sha256(hass.config.config_dir.encode()).hexdigest()[:16]
        # A caller that resolved it meanwhile has made the one supply.
        supply = data.setdefault(
            DATA_SUPPLY,
            WebViewSupply(hass, os.path.join(root, f"{_DIRECTORY}-{config}")),
        )
    return supply


def _read_axml_string_pool(data: bytes, offset: int, size: int) -> list[str]:
    """Decode the string pool chunk of an Android binary XML document."""
    if offset + 28 > len(data) or offset + size > len(data):
        return []
    string_count, _style_count, flags, strings_start, _styles_start = (
        struct.unpack_from("<IIIII", data, offset + 8)
    )
    utf8 = bool(flags & (1 << 8))
    offsets_base = offset + 28
    pool_base = offset + strings_start
    end = offset + size
    if offsets_base + string_count * 4 > end or pool_base > end:
        return []
    result: list[str] = []
    for index in range(string_count):
        rel = struct.unpack_from("<I", data, offsets_base + index * 4)[0]
        pos = pool_base + rel
        if pos >= end:
            result.append("")
            continue
        if utf8:
            first = data[pos]
            pos += 2 if (first & 0x80) else 1
            if pos >= end:
                result.append("")
                continue
            byte_len = data[pos]
            if byte_len & 0x80:
                if pos + 1 >= end:
                    result.append("")
                    continue
                byte_len = ((byte_len & 0x7F) << 8) | data[pos + 1]
                pos += 2
            else:
                pos += 1
            result.append(
                data[pos : min(pos + byte_len, end)].decode("utf-8", errors="replace")
            )
        else:
            if pos + 2 > end:
                result.append("")
                continue
            char_len = struct.unpack_from("<H", data, pos)[0]
            if char_len & 0x8000:
                if pos + 4 > end:
                    result.append("")
                    continue
                char_len = ((char_len & 0x7FFF) << 16) | struct.unpack_from(
                    "<H", data, pos + 2
                )[0]
                pos += 4
            else:
                pos += 2
            result.append(
                data[pos : min(pos + char_len * 2, end)].decode(
                    "utf-16le", errors="replace"
                )
            )
    return result


_ANDROID_NS = "http://schemas.android.com/apk/res/android"
_ATTR_VERSION_NAME_RES_ID = 0x0101021C


def inspect_webview_apk(path: str) -> tuple[str | None, frozenset[str], str | None]:
    """Read manifest package, native ELF ABI directories and versionName from an APK."""
    with zipfile.ZipFile(path) as archive:
        abis = frozenset(
            rel.split("/", 1)[0]
            for name in archive.namelist()
            if name.startswith("lib/") and name.endswith(".so")
            for rel in (name[4:],)
            if "/" in rel and rel.split("/", 1)[0]
        )
        manifest = archive.read("AndroidManifest.xml")
    if len(manifest) < 8:
        return None, abis, None
    chunk_type, header_size, total_size = struct.unpack_from("<HHI", manifest, 0)
    if chunk_type != 0x0003:
        return None, abis, None
    pos = header_size
    end = min(total_size, len(manifest))
    strings: list[str] = []
    res_ids: list[int] = []
    while pos + 8 <= end:
        c_type, c_hdr, c_size = struct.unpack_from("<HHI", manifest, pos)
        if c_size < 8 or pos + c_size > end:
            break
        if c_type == 0x0001 and not strings:
            strings = _read_axml_string_pool(manifest, pos, c_size)
        elif c_type == 0x0180 and not res_ids and c_hdr <= c_size:
            count = (c_size - c_hdr) // 4
            res_ids = list(struct.unpack_from(f"<{count}I", manifest, pos + c_hdr))
        elif c_type == 0x0102 and strings and pos + 30 <= pos + c_size:
            name_idx = struct.unpack_from("<i", manifest, pos + 20)[0]
            elem_name = strings[name_idx] if 0 <= name_idx < len(strings) else ""
            if elem_name == "manifest":
                attr_start, attr_size, attr_count = struct.unpack_from(
                    "<HHH", manifest, pos + 24
                )
                attr_pos = pos + c_hdr + attr_start
                package_name: str | None = None
                version_name: str | None = None
                for _ in range(attr_count):
                    if attr_size < 20 or attr_pos + attr_size > pos + c_size:
                        break
                    a_ns, a_name, a_raw, _v_size, _v_zero, v_type, v_data = (
                        struct.unpack_from("<iiiHBBi", manifest, attr_pos)
                    )
                    value: str | None = None
                    if 0 <= a_raw < len(strings):
                        value = strings[a_raw]
                    elif v_type == 0x03 and 0 <= v_data < len(strings):
                        value = strings[v_data]
                    if (
                        a_ns == -1
                        and 0 <= a_name < len(strings)
                        and strings[a_name] == "package"
                    ):
                        package_name = value
                    elif (
                        0 <= a_name < len(res_ids)
                        and res_ids[a_name] == _ATTR_VERSION_NAME_RES_ID
                    ) or (
                        0 <= a_name < len(strings)
                        and strings[a_name] == "versionName"
                        and (
                            a_ns == -1
                            or (
                                0 <= a_ns < len(strings)
                                and strings[a_ns] == _ANDROID_NS
                            )
                        )
                    ):
                        version_name = value
                    attr_pos += attr_size
                return package_name, abis, version_name
        pos += c_size
    return None, abis, None


def _inspected_apk_refusal(
    package_name: str | None,
    apk_abis: frozenset[str],
    version_name: str | None,
    policy: WebViewPolicy = EMPTY_WEBVIEW_POLICY,
    supported_abis: Collection[str] = (),
    expected_package: str | None = None,
) -> str | None:
    if not package_name:
        return "different_provider"
    if not policy.admits_package(package_name):
        return "different_provider"
    if expected_package is not None and package_name != expected_package:
        return "different_provider"
    if not abis_compatible(supported_abis, apk_abis, policy):
        return "unsupported_abi"
    if policy.max_major is not None and not policy.admits_major(
        parse_chromium_major(version_name)
    ):
        return "unsupported_sdk"
    return None


def apk_compatibility_refusal(
    path: str,
    policy: WebViewPolicy = EMPTY_WEBVIEW_POLICY,
    supported_abis: Collection[str] = (),
    expected_package: str | None = None,
) -> str | None:
    """Verify a downloaded WebView APK's package, ABIs and Chromium major."""
    try:
        package_name, apk_abis, version_name = inspect_webview_apk(path)
    except zipfile.BadZipFile, KeyError, OSError, struct.error:
        return "mismatch"
    return _inspected_apk_refusal(
        package_name,
        apk_abis,
        version_name,
        policy,
        supported_abis,
        expected_package,
    )


@contextlib.asynccontextmanager
async def async_offer_webview(
    hass: HomeAssistant,
    entry_id: str,
    sha256: str,
    size: int,
    *,
    policy: WebViewPolicy | None = None,
    policy_resolver: Callable[[], WebViewPolicy] | None = None,
    supported_abis: Collection[str] = (),
    expected_package: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield the blob reference a panel's ``webview.install`` carries.

    The file stays held until the caller's update step ends; the blob itself
    works once and expires, as every blob does.
    """
    supply = await async_get_webview_supply(hass)
    async with supply.async_lease(sha256, size) as path:
        initial_policy = (
            policy_resolver()
            if policy_resolver is not None
            else (policy or EMPTY_WEBVIEW_POLICY)
        )
        if (
            not initial_policy.is_empty
            or supported_abis
            or expected_package is not None
        ):
            try:
                (
                    package_name,
                    apk_abis,
                    version_name,
                ) = await hass.async_add_executor_job(inspect_webview_apk, path)
            except zipfile.BadZipFile, KeyError, OSError, struct.error:
                raise SupplyError("mismatch") from None
            live_policy = (
                policy_resolver() if policy_resolver is not None else initial_policy
            )
            if (
                not live_policy.is_empty
                or supported_abis
                or expected_package is not None
            ):
                refusal = _inspected_apk_refusal(
                    package_name,
                    apk_abis,
                    version_name,
                    live_policy,
                    supported_abis,
                    expected_package,
                )
                if refusal is not None:
                    raise SupplyError(refusal)
        _token, reference = async_get_blobs(hass).download_file(
            entry_id, path, size, sha256, APK_TYPE
        )
        yield reference
