"""The durable store of first-install job receipts and the manager that advances them.

This module deliberately owns state only.  What a receipt is lives in
``install_receipt``; network, ADB, download, and package installation work belongs
to ``install_executor``, which must advance these receipts with revision
compare-and-swap operations.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import stat
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
from typing import Any

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.storage import Store

from .client import normalize_address
from .client_errors import InvalidAddressError
from .const import DOMAIN
from .failure_issues import clear_install_failure, record_install_failure
from .install_network import (
    InstallNetworkError,
    _resolver_hostname,
    is_allowed_install_address,
)
from .install_receipt import (
    _CANCELLABLE_PHASES,
    _CLEANUP_BARRIER_CANCEL_POLARITY,
    _HEX_32,
    _MAX_ATTEMPTS,
    _MAX_EXECUTOR_GENERATION,
    _MUTATION_BARRIERS,
    _NEXT_PHASE,
    _PANEL_UNTOUCHED_PHASES,
    _PREFLIGHT_ROOT_MODES,
    _RECOVERY_CODES,
    _RESTART_INTERRUPTED_PHASES,
    _SUBCODE,
    _TERMINAL_PHASES,
    InstallArtifact,
    InstallEndReason,
    InstallJobCapacityError,
    InstallJobCleanupRequiredError,
    InstallJobConflictError,
    InstallJobNotFoundError,
    InstallJobReceipt,
    InstallJobRevisionError,
    InstallJobStoreError,
    InstallJobTransitionError,
    InstallPhase,
    InstallResultCode,
    InstallTarget,
    _integer,
    _is_config_entry_id,
    _now_timestamp,
    _parse_artifact,
    _parse_receipt,
    _parse_target,
    _safe_text,
    _serialize_receipt,
    _timestamp,
    _validate_receipt_invariants,
    install_plan_sha256,
)
from .release import (
    _MAX_RENDERER_APK_BYTES,
    _SHA256_PATTERN,
    unique_json_object,
)
from .wire_values import is_package_name

_LOGGER = logging.getLogger(__name__)
_STORE_VERSION = 1
_STORE_KEY = f"{DOMAIN}.install_jobs"
_DETAIL_STORE_KEY = f"{_STORE_KEY}.details"
_MANAGER_DATA_KEY = f"{DOMAIN}.install_job_manager"
_LOCK_DATA_KEY = f"{DOMAIN}.install_job_store_lock"
_FORMAT = "ha-paneld-install-jobs-v1"
_DETAIL_FORMAT = "ha-paneld-install-job-details-v1"
_MAX_STORE_BYTES = 128 * 1024
_MAX_ACTIVE_JOBS = 4
_MAX_UNFINISHED_JOBS = 16
_MAX_TERMINAL_JOBS = 32
_MAX_DETAIL_JOBS = 2 * _MAX_TERMINAL_JOBS
_TERMINAL_RETENTION = timedelta(days=7)
# A healthy install its owner let go, or never came back to, is not a fault of
# the panel: it is ended and logged, and raises no Repair.
_QUIET_END_SUBCODES = frozenset(
    {
        f"job:{InstallEndReason.UNCLAIMED_EXPIRED}",
        f"job:{InstallEndReason.OWNER_CANCELLED}",
    }
)
_DetailKey = tuple[str, int, str]


def _over_capacity(jobs: Mapping[str, InstallJobReceipt]) -> bool:
    """Reserve room for each active install to finish and wait for setup."""
    active = terminal = 0
    for job in jobs.values():
        if job.is_terminal:
            terminal += 1
        elif job.phase is not InstallPhase.HEALTHY_UNCLAIMED:
            active += 1
    return (
        active > _MAX_ACTIVE_JOBS
        or len(jobs) - terminal > _MAX_UNFINISHED_JOBS
        or terminal > _MAX_TERMINAL_JOBS
    )


def _parse_document(value: object) -> dict[str, InstallJobReceipt]:
    if not isinstance(value, dict) or value.keys() != {"format", "jobs"}:
        raise InstallJobStoreError
    jobs = value["jobs"]
    if value["format"] != _FORMAT or not isinstance(jobs, list):
        raise InstallJobStoreError
    if len(jobs) > _MAX_UNFINISHED_JOBS + _MAX_TERMINAL_JOBS:
        raise InstallJobStoreError
    parsed: dict[str, InstallJobReceipt] = {}
    active_addresses: set[str] = set()
    active_pins: set[str] = set()
    active_serials: set[str] = set()
    for raw_job in jobs:
        receipt = _parse_receipt(raw_job)
        if receipt.job_id in parsed:
            raise InstallJobStoreError
        parsed[receipt.job_id] = receipt
        if not receipt.is_terminal:
            if (
                receipt.target.address in active_addresses
                or receipt.target.pinned_address in active_pins
                or receipt.target.adb_serial in active_serials
            ):
                raise InstallJobStoreError
            active_addresses.add(receipt.target.address)
            active_pins.add(receipt.target.pinned_address)
            active_serials.add(receipt.target.adb_serial)
    if _over_capacity(parsed):
        raise InstallJobStoreError
    return parsed


def _serialize_document(
    jobs: Mapping[str, InstallJobReceipt],
) -> dict[str, Any]:
    return {
        "format": _FORMAT,
        "jobs": [
            _serialize_receipt(receipt)
            for receipt in sorted(
                jobs.values(), key=lambda item: (item.created_at, item.job_id)
            )
        ],
    }


def _validated_document_for_save(
    jobs: dict[str, InstallJobReceipt],
) -> dict[str, Any]:
    """Strictly round-trip the exact candidate before Store may write it."""
    document = _serialize_document(jobs)
    wrapped = {
        "version": _STORE_VERSION,
        "minor_version": 1,
        "key": _STORE_KEY,
        "data": document,
    }
    try:
        body = json.dumps(
            wrapped,
            ensure_ascii=True,
            allow_nan=False,
            indent=2,
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as err:
        raise InstallJobStoreError from err
    if not 1 <= len(body) <= _MAX_STORE_BYTES:
        raise InstallJobStoreError
    verified = _parse_store_document(body)
    if (
        verified
        != {
            job_id: replace(receipt, failure_stage=None, result_subcode=None)
            for job_id, receipt in jobs.items()
        }
        or _serialize_document(verified) != document
    ):
        raise InstallJobStoreError
    return document


@dataclass(frozen=True, slots=True)
class _ReceiptDetail:
    job_id: str
    revision: int
    receipt_sha256: str
    failure_stage: InstallPhase
    result_subcode: str | None


def _receipt_digest(receipt: InstallJobReceipt) -> str:
    """Bind a detail to the exact V1 receipt an old binary can read."""
    body = json.dumps(
        _serialize_receipt(receipt),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")
    return sha256(body).hexdigest()


def _detail_for(receipt: InstallJobReceipt) -> _ReceiptDetail | None:
    if receipt.failure_stage is None:
        return None
    return _ReceiptDetail(
        receipt.job_id,
        receipt.revision,
        _receipt_digest(receipt),
        receipt.failure_stage,
        receipt.result_subcode,
    )


def _detail_key(detail: _ReceiptDetail) -> _DetailKey:
    return detail.job_id, detail.revision, detail.receipt_sha256


def _serialize_detail_document(
    details: Mapping[_DetailKey, _ReceiptDetail],
) -> dict[str, Any]:
    return {
        "format": _DETAIL_FORMAT,
        "details": [
            {
                "job_id": detail.job_id,
                "revision": detail.revision,
                "receipt_sha256": detail.receipt_sha256,
                "failure_stage": detail.failure_stage.value,
                "result_subcode": detail.result_subcode,
            }
            for detail in sorted(details.values(), key=_detail_key)
        ],
    }


def _parse_detail_document(value: object) -> dict[_DetailKey, _ReceiptDetail]:
    if not isinstance(value, dict) or value.keys() != {"format", "details"}:
        raise InstallJobStoreError
    entries = value["details"]
    if value["format"] != _DETAIL_FORMAT or not isinstance(entries, list):
        raise InstallJobStoreError
    if len(entries) > _MAX_DETAIL_JOBS:
        raise InstallJobStoreError
    details: dict[_DetailKey, _ReceiptDetail] = {}
    for raw in entries:
        if not isinstance(raw, dict) or raw.keys() != {
            "job_id",
            "revision",
            "receipt_sha256",
            "failure_stage",
            "result_subcode",
        }:
            raise InstallJobStoreError
        job_id = _safe_text(raw["job_id"], 32)
        digest = _safe_text(raw["receipt_sha256"], 64)
        subcode = raw["result_subcode"]
        if (
            _HEX_32.fullmatch(job_id) is None
            or _SHA256_PATTERN.fullmatch(digest) is None
            or (
                subcode is not None
                and (
                    not isinstance(subcode, str)
                    or len(subcode) > 96
                    or _SUBCODE.fullmatch(subcode) is None
                )
            )
        ):
            raise InstallJobStoreError
        try:
            stage = InstallPhase(raw["failure_stage"])
        except (TypeError, ValueError) as err:
            raise InstallJobStoreError from err
        if stage in _TERMINAL_PHASES:
            raise InstallJobStoreError
        detail = _ReceiptDetail(
            job_id,
            _integer(raw["revision"], 0, 2**63 - 1),
            digest,
            stage,
            subcode,
        )
        key = _detail_key(detail)
        if key in details:
            raise InstallJobStoreError
        details[key] = detail
    return details


def _validated_detail_document(
    details: dict[_DetailKey, _ReceiptDetail],
) -> dict[str, Any]:
    document = _serialize_detail_document(details)
    body = json.dumps(
        {
            "version": _STORE_VERSION,
            "minor_version": 1,
            "key": _DETAIL_STORE_KEY,
            "data": document,
        },
        ensure_ascii=True,
        allow_nan=False,
        indent=2,
    ).encode("ascii")
    if not 1 <= len(body) <= _MAX_STORE_BYTES:
        raise InstallJobStoreError
    if _parse_detail_store_document(body) != details:
        raise InstallJobStoreError
    return document


def _join_details(
    jobs: dict[str, InstallJobReceipt], details: Mapping[_DetailKey, _ReceiptDetail]
) -> dict[str, InstallJobReceipt]:
    joined = jobs.copy()
    for job_id, receipt in jobs.items():
        detail = details.get((job_id, receipt.revision, _receipt_digest(receipt)))
        if detail is None:
            continue
        if receipt.failure_stage is not None and (
            receipt.failure_stage != detail.failure_stage
            or receipt.result_subcode != detail.result_subcode
        ):
            raise InstallJobStoreError
        joined[job_id] = replace(
            receipt,
            failure_stage=detail.failure_stage,
            result_subcode=detail.result_subcode,
        )
        _validate_receipt_invariants(joined[job_id])
    return joined


def _store_presence(path_text: str) -> tuple[bool, bool]:
    path = Path(path_text)
    try:
        exists = os.path.lexists(path)
        if exists:
            metadata = path.lstat()
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_IMODE(metadata.st_mode) != 0o600
                or metadata.st_uid != os.geteuid()
                or metadata.st_nlink != 1
                or metadata.st_size > _MAX_STORE_BYTES
            ):
                raise InstallJobStoreError
        corrupt = path.parent.exists() and any(
            candidate.name.startswith(f"{path.name}.corrupt.")
            for candidate in path.parent.iterdir()
        )
    except OSError as err:
        raise InstallJobStoreError from err
    return exists, corrupt


def _metadata_identity(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_uid,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _bytes_unchanged(file_fd: int, body: bytes | bytearray) -> bool:
    """Re-read the open file: a same-size overwrite within one timestamp tick
    leaves every metadata field unchanged, so only the bytes can show it."""
    current = bytearray()
    while chunk := os.pread(file_fd, len(body) + 1 - len(current), len(current)):
        current.extend(chunk)
        if len(current) > len(body):
            return False
    return current == body


def _parse_store_body(body: bytes, key: str) -> object:
    try:
        document = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_json_object(InstallJobStoreError),
        )
    except InstallJobStoreError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, TypeError) as err:
        raise InstallJobStoreError from err
    if not isinstance(document, dict) or document.keys() != {
        "version",
        "minor_version",
        "key",
        "data",
    }:
        raise InstallJobStoreError
    if (
        type(document["version"]) is not int
        or document["version"] != _STORE_VERSION
        or type(document["minor_version"]) is not int
        or document["minor_version"] != 1
        or document["key"] != key
    ):
        raise InstallJobStoreError
    return document["data"]


def _parse_store_document(body: bytes) -> dict[str, InstallJobReceipt]:
    return _parse_document(_parse_store_body(body, _STORE_KEY))


def _parse_detail_store_document(body: bytes) -> dict[_DetailKey, _ReceiptDetail]:
    return _parse_detail_document(_parse_store_body(body, _DETAIL_STORE_KEY))


def _read_durable_document[ReadValue](
    path_text: str, parse: Callable[[bytes], ReadValue]
) -> ReadValue:
    """Read one exact private Store inode for external mutation authority."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        file_fd = os.open(path_text, flags)
    except OSError as err:
        raise InstallJobStoreError from err
    try:
        before = os.fstat(file_fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or not 1 <= before.st_size <= _MAX_STORE_BYTES
        ):
            raise InstallJobStoreError
        body = bytearray()
        while chunk := os.read(file_fd, min(4096, _MAX_STORE_BYTES + 1 - len(body))):
            body.extend(chunk)
            if len(body) > _MAX_STORE_BYTES:
                raise InstallJobStoreError
        after = os.fstat(file_fd)
        path_after = os.lstat(path_text)
        if (
            _metadata_identity(before) != _metadata_identity(after)
            or _metadata_identity(after) != _metadata_identity(path_after)
            or len(body) != before.st_size
        ):
            raise InstallJobStoreError
        value = parse(bytes(body))
        if not _bytes_unchanged(file_fd, body):
            raise InstallJobStoreError
        final = os.fstat(file_fd)
        final_path = os.lstat(path_text)
        if _metadata_identity(after) != _metadata_identity(final) or _metadata_identity(
            final
        ) != _metadata_identity(final_path):
            raise InstallJobStoreError
        return value
    except InstallJobStoreError:
        raise
    except OSError as err:
        raise InstallJobStoreError from err
    finally:
        os.close(file_fd)


def _read_durable_jobs(path_text: str) -> dict[str, InstallJobReceipt]:
    return _read_durable_document(path_text, _parse_store_document)


def _read_durable_details(path_text: str) -> dict[_DetailKey, _ReceiptDetail]:
    return _read_durable_document(path_text, _parse_detail_store_document)


class InstallJobManager:
    """Serialize and verify all changes to bounded durable install receipts."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        now: Callable[[], str] = _now_timestamp,
    ) -> None:
        self._hass = hass
        self._now = now
        self._store: Store[dict[str, Any]] = Store(
            hass,
            _STORE_VERSION,
            _STORE_KEY,
            private=True,
            atomic_writes=True,
        )
        self._detail_store: Store[dict[str, Any]] = Store(
            hass,
            _STORE_VERSION,
            _DETAIL_STORE_KEY,
            private=True,
            atomic_writes=True,
        )
        lock = hass.data.get(_LOCK_DATA_KEY)
        if lock is None:
            lock = asyncio.Lock()
            hass.data[_LOCK_DATA_KEY] = lock
        if not isinstance(lock, asyncio.Lock):
            raise InstallJobStoreError
        self._lock = lock
        self._jobs: dict[str, InstallJobReceipt] | None = None
        self._claimed_jobs: dict[str, int] = {}
        # Claimed jobs as last verified, while the store has to be read again.
        self._waiting_claims: dict[str, InstallJobReceipt] = {}

    def _invalidate_cache(self, *named: str) -> None:
        """Forget the receipts, and the claims of the jobs a change named.

        Any other claim waits: the next verified read gives it back only if it
        shows that job's receipt unchanged.
        """
        jobs = self._jobs or {}
        self._waiting_claims |= {job_id: jobs[job_id] for job_id in self._claimed_jobs}
        for job_id in named:
            self._waiting_claims.pop(job_id, None)
        self._jobs = None
        self._claimed_jobs = {}

    def _reconcile_claims(self, jobs: dict[str, InstallJobReceipt]) -> None:
        claims = self._claimed_jobs | {
            job_id: receipt.executor_generation
            for job_id, receipt in self._waiting_claims.items()
            if jobs.get(job_id) == receipt
        }
        self._waiting_claims = {}
        self._claimed_jobs = {
            job_id: generation
            for job_id, generation in claims.items()
            if (receipt := jobs.get(job_id)) is not None
            and not receipt.is_terminal
            and receipt.phase != InstallPhase.HEALTHY_UNCLAIMED
            and receipt.executor_generation == generation
        }

    async def _async_read_details(
        self, *, cold: bool = False
    ) -> dict[_DetailKey, _ReceiptDetail]:
        existed, corrupt = await self._hass.async_add_executor_job(
            _store_presence, self._detail_store.path
        )
        if corrupt:
            raise InstallJobStoreError
        if not existed:
            return {}
        verified = await self._hass.async_add_executor_job(
            _read_durable_details, self._detail_store.path
        )
        if cold and (data := await self._detail_store.async_load()) is not None:
            if (entries := _parse_detail_document(data)) != verified:
                raise InstallJobStoreError
            return entries
        return verified

    async def _async_load_locked(
        self, *, refresh: bool = False
    ) -> dict[str, InstallJobReceipt]:
        if self._jobs is not None and not refresh:
            return self._jobs
        try:
            existed, corrupt = await self._hass.async_add_executor_job(
                _store_presence, self._store.path
            )
            if corrupt:
                raise InstallJobStoreError
            if not existed:
                loaded: dict[str, InstallJobReceipt] = {}
            else:
                loaded = await self._hass.async_add_executor_job(
                    _read_durable_jobs, self._store.path
                )
            # Validate private files before Core can quarantine or migrate them.
            # Cold loads may see an empty preload for an existing legacy file.
            cold = refresh and self._jobs is None
            if (
                cold
                and existed
                and (data := await self._store.async_load()) is not None
            ):
                if (jobs := _parse_document(data)) != loaded:
                    raise InstallJobStoreError
                loaded = jobs
            loaded = _join_details(loaded, await self._async_read_details(cold=cold))
            if self._jobs is not None and any(
                loaded.get(job_id) != self._jobs.get(job_id)
                for job_id in self._claimed_jobs
            ):
                raise InstallJobStoreError
            self._jobs = loaded
        except asyncio.CancelledError:
            # Nothing was read, so nothing changed: a dialog that closes while it
            # reads the progress must not take the running worker's claim.
            raise
        except Exception as err:
            self._invalidate_cache()
            raise InstallJobStoreError from err
        self._reconcile_claims(loaded)
        return loaded

    async def _async_save_locked(self, jobs: dict[str, InstallJobReceipt]) -> None:
        previous_jobs = self._jobs or {}
        named = [
            job_id
            for job_id, receipt in jobs.items()
            if receipt != previous_jobs.get(job_id)
        ]
        try:
            document = _validated_document_for_save(jobs)
            if self._jobs is None or any(
                candidate.updated_at < previous.updated_at
                for job_id, previous in self._jobs.items()
                if (candidate := jobs.get(job_id)) is not None
            ):
                raise InstallJobStoreError
            cancellation: asyncio.CancelledError | None = None
            retained_details = {
                _detail_key(detail): detail
                for receipt in jobs.values()
                if (detail := _detail_for(receipt)) is not None
            }
            details = {
                _detail_key(detail): detail
                for receipt in self._jobs.values()
                if (detail := _detail_for(receipt)) is not None
            }
            # Retain the current primary's details until its replacement is
            # verified. An aborted write must not strand an old receipt.
            details.update(retained_details)
            stale_details = not details and bool(await self._async_read_details())
            compact_document = (
                _validated_detail_document(retained_details)
                if details != retained_details or stale_details
                else None
            )
            if details:
                detail_document = _validated_detail_document(details)
                _detail_save, failure, cancellation = await self._async_drain_operation(
                    lambda: self._async_detail_store_save(detail_document),
                    name=f"{DOMAIN}-install-job-detail-save",
                    cancellation=cancellation,
                )
                (
                    verified_details,
                    read_error,
                    cancellation,
                ) = await self._async_drain_operation(
                    self._async_read_details,
                    name=f"{DOMAIN}-install-job-detail-readback",
                    cancellation=cancellation,
                )
                if cancellation is not None:
                    raise cancellation from (failure or read_error)
                if failure is not None or read_error is not None:
                    raise InstallJobStoreError from (failure or read_error)
                if verified_details != details:
                    raise InstallJobStoreError
            else:
                verified_details = {}
            _save_result, failure, cancellation = await self._async_drain_operation(
                lambda: self._async_store_save(document),
                name=f"{DOMAIN}-install-job-store-save",
                cancellation=cancellation,
            )
            presence, presence_error, cancellation = await self._async_drain_operation(
                lambda: self._hass.async_add_executor_job(
                    _store_presence, self._store.path
                ),
                name=f"{DOMAIN}-install-job-store-presence",
                cancellation=cancellation,
            )
            if failure is None:
                failure = presence_error

            verified: dict[str, InstallJobReceipt] | None = None
            if presence_error is None:
                existed, corrupt = presence
                if not existed or corrupt:
                    if failure is None:
                        failure = InstallJobStoreError()
                else:
                    (
                        verified_result,
                        read_error,
                        cancellation,
                    ) = await self._async_drain_operation(
                        lambda: self._hass.async_add_executor_job(
                            _read_durable_jobs, self._store.path
                        ),
                        name=f"{DOMAIN}-install-job-store-readback",
                        cancellation=cancellation,
                    )
                    if failure is None:
                        failure = read_error
                    if read_error is None:
                        if details:
                            (
                                reread_details,
                                detail_error,
                                cancellation,
                            ) = await self._async_drain_operation(
                                self._async_read_details,
                                name=f"{DOMAIN}-install-job-detail-final-readback",
                                cancellation=cancellation,
                            )
                            if failure is None:
                                failure = detail_error
                            if detail_error is None and reread_details != details:
                                failure = InstallJobStoreError()
                        verified = _join_details(verified_result, verified_details)
                        if (
                            verified != jobs
                            or _serialize_document(verified_result) != document
                        ) and failure is None:
                            failure = InstallJobStoreError()

            if failure is not None and verified == jobs:
                # The disk holds these endings although the save reported an
                # error. No later read tells of them: they have already ended.
                self._announce_endings(jobs)
            if cancellation is not None and (failure is not None or verified is None):
                raise cancellation from failure
            if failure is not None:
                if isinstance(failure, asyncio.CancelledError):
                    raise InstallJobStoreError from failure
                raise failure
            if verified is None:
                raise InstallJobStoreError
        except asyncio.CancelledError:
            self._invalidate_cache(*named)
            raise
        except Exception as err:
            self._invalidate_cache(*named)
            raise InstallJobStoreError from err
        self._announce_endings(verified)
        self._jobs = verified
        self._reconcile_claims(verified)
        # A cancelled caller may still have committed a verified terminal
        # receipt. Emit its warning, then revoke cached/claimed authority.
        if cancellation is not None:
            self._invalidate_cache(*named)
            raise cancellation
        if compact_document is not None:
            # Primary authority has committed. Cleanup is best-effort: an
            # interrupted cleanup leaves at most 64 digest-bound stale entries
            # (and at most 128 KiB), never a detail on the wrong receipt.
            _compacted, cleanup_error, cancellation = await self._async_drain_operation(
                lambda: self._async_detail_store_save(compact_document),
                name=f"{DOMAIN}-install-job-detail-compact",
                cancellation=None,
            )
            readback, read_error, cancellation = await self._async_drain_operation(
                self._async_read_details,
                name=f"{DOMAIN}-install-job-detail-compact-readback",
                cancellation=cancellation,
            )
            cleanup_error = cleanup_error or read_error
            if cleanup_error is not None or readback != retained_details:
                _LOGGER.debug("Panel Assistant install detail cleanup deferred")
            if cancellation is not None:
                self._invalidate_cache(*named)
                raise cancellation from cleanup_error

    def _announce_endings(self, saved: dict[str, InstallJobReceipt]) -> None:
        """Raise or clear the Repair of each install these saved receipts end."""
        for job_id, receipt in saved.items():
            previous = self._jobs.get(job_id) if self._jobs is not None else None
            if (
                receipt.phase in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}
                and (previous is None or not previous.is_terminal)
                and not (
                    receipt.failure_stage is InstallPhase.HEALTHY_UNCLAIMED
                    and receipt.result_subcode in _QUIET_END_SUBCODES
                )
            ):
                record_install_failure(self._hass, receipt)
                _LOGGER.warning(
                    "Panel Assistant install failure panel=%s stage=%s "
                    "subcode=%s result=%s job=%s",
                    receipt.target.address,
                    receipt.failure_stage.value if receipt.failure_stage else "unknown",
                    receipt.result_subcode or "unknown",
                    receipt.result_code.value if receipt.result_code else "unknown",
                    receipt.job_id,
                )
            elif receipt.phase is InstallPhase.CONSUMED and (
                previous is None or previous.phase is not InstallPhase.CONSUMED
            ):
                clear_install_failure(self._hass, receipt)

    async def _async_store_save(self, document: dict[str, Any]) -> None:
        """Enter Store's immediate-write path without an intervening yield."""
        if self._hass.state in {CoreState.stopping, CoreState.final_write}:
            raise InstallJobStoreError
        await self._store.async_save(document)

    async def _async_detail_store_save(self, document: dict[str, Any]) -> None:
        if self._hass.state in {CoreState.stopping, CoreState.final_write}:
            raise InstallJobStoreError
        await self._detail_store.async_save(document)

    async def _async_drain_operation(
        self,
        operation_factory: Callable[[], Awaitable[Any]],
        *,
        name: str,
        cancellation: asyncio.CancelledError | None,
    ) -> tuple[Any, BaseException | None, asyncio.CancelledError | None]:
        """Drain one authority operation despite repeated caller cancellation."""
        operation_task = self._hass.async_create_task(
            self._async_operation_outcome(operation_factory),
            name,
            eager_start=False,
        )
        while not operation_task.done():
            try:
                await asyncio.shield(operation_task)
            except asyncio.CancelledError as err:
                if cancellation is None:
                    cancellation = err
        result, error = operation_task.result()
        return result, error, cancellation

    @staticmethod
    async def _async_operation_outcome(
        operation_factory: Callable[[], Awaitable[Any]],
    ) -> tuple[Any, BaseException | None]:
        """Capture an operation result so cancelled shield wrappers stay quiet."""
        try:
            return await operation_factory(), None
        except asyncio.CancelledError as err:
            return None, err
        except Exception as err:
            return None, err

    async def _async_load_durable_locked(
        self, job_id: str
    ) -> dict[str, InstallJobReceipt]:
        """Load two equal, independently verified snapshots to authorize one job."""
        snapshots: list[dict[str, InstallJobReceipt]] = []
        try:
            for _ in range(2):
                existed, corrupt = await self._hass.async_add_executor_job(
                    _store_presence, self._store.path
                )
                if not existed or corrupt:
                    raise InstallJobStoreError
                snapshots.append(
                    _join_details(
                        await self._hass.async_add_executor_job(
                            _read_durable_jobs, self._store.path
                        ),
                        await self._async_read_details(),
                    )
                )
            if snapshots[0] != snapshots[1]:
                raise InstallJobStoreError
        except asyncio.CancelledError:
            self._invalidate_cache(job_id)
            raise
        except Exception as err:
            self._invalidate_cache(job_id)
            raise InstallJobStoreError from err
        self._jobs = snapshots[1]
        self._reconcile_claims(self._jobs)
        return self._jobs

    def _prune(self, jobs: dict[str, InstallJobReceipt], now: str) -> None:
        cutoff = datetime.fromisoformat(now) - _TERMINAL_RETENTION
        terminal = sorted(
            (receipt for receipt in jobs.values() if receipt.is_terminal),
            key=lambda item: (item.updated_at, item.job_id),
            reverse=True,
        )
        retained_ids = {
            receipt.job_id
            for receipt in terminal[:_MAX_TERMINAL_JOBS]
            if datetime.fromisoformat(receipt.updated_at) >= cutoff
        }
        for receipt in terminal:
            if receipt.job_id not in retained_ids:
                jobs.pop(receipt.job_id, None)

    async def async_create_or_join(
        self,
        target: InstallTarget,
        artifact: InstallArtifact,
        plan_sha256: str,
        adb_credential_id: str,
    ) -> tuple[InstallJobReceipt, bool]:
        """Create a receipt, or join an exactly matching active target job.

        The boolean is true only when this call created and durably verified a
        new receipt.
        """
        target = _parse_target(asdict(target))
        artifact = _parse_artifact(asdict(artifact))
        expected_plan_sha256 = install_plan_sha256(target, artifact, adb_credential_id)
        if (
            plan_sha256 != expected_plan_sha256
            or _SHA256_PATTERN.fullmatch(adb_credential_id) is None
            or target.primary_abi not in artifact.supported_abis
            or target.android_sdk < artifact.min_sdk
        ):
            raise InstallJobTransitionError
        async with self._lock:
            jobs = (await self._async_load_locked(refresh=True)).copy()
            now = _timestamp(self._now())
            self._prune(jobs, now)
            for receipt in jobs.values():
                if receipt.is_terminal:
                    continue
                if (
                    receipt.target.address == target.address
                    or receipt.target.pinned_address == target.pinned_address
                    or receipt.target.adb_serial == target.adb_serial
                ):
                    if (
                        receipt.target == target
                        and receipt.artifact == artifact
                        and receipt.plan_sha256 == plan_sha256
                        and receipt.adb_credential_id == adb_credential_id
                    ):
                        return receipt, False
                    raise InstallJobConflictError(receipt)
            job_id = token_hex(16)
            while job_id in jobs:
                job_id = token_hex(16)
            receipt = InstallJobReceipt(
                job_id=job_id,
                revision=0,
                executor_generation=0,
                created_at=now,
                updated_at=now,
                phase=InstallPhase.APPROVED,
                cancel_requested=False,
                attempt=0,
                target=target,
                artifact=artifact,
                plan_sha256=plan_sha256,
                adb_credential_id=adb_credential_id,
            )
            jobs[job_id] = receipt
            if _over_capacity(jobs):
                raise InstallJobCapacityError
            await self._async_save_locked(jobs)
            return self._jobs[job_id], True  # type: ignore[index]

    async def async_get(self, job_id: str) -> InstallJobReceipt:
        """Return one immutable receipt snapshot."""
        if _HEX_32.fullmatch(job_id) is None:
            raise InstallJobNotFoundError
        async with self._lock:
            receipt = (await self._async_load_locked(refresh=True)).get(job_id)
            if receipt is None:
                raise InstallJobNotFoundError
            return receipt

    async def async_list(self) -> tuple[InstallJobReceipt, ...]:
        """Return bounded receipt snapshots in deterministic order.

        One failed read is read again, afresh: only a start resumes installs,
        and every later look ends them.
        """
        async with self._lock:
            try:
                jobs = await self._async_load_locked(refresh=True)
            except InstallJobStoreError as err:
                jobs = await self._async_load_locked(refresh=True)
                _LOGGER.warning(
                    "Panel Assistant read its saved installs at the second try: "
                    "cause=%s",
                    type(err.__cause__ or err).__name__,
                )
            return tuple(
                sorted(jobs.values(), key=lambda item: (item.created_at, item.job_id))
            )

    async def async_find_active(
        self, address: str, pinned_address: str
    ) -> InstallJobReceipt | None:
        """Find an exact active target without contacting the panel."""
        try:
            original = normalize_address(address)
            pinned = normalize_address(pinned_address)
            pinned_ip = ipaddress.ip_address(pinned.host)
            if (
                original.stored_value != address
                or pinned.stored_value != pinned_address
                or pinned.host != str(pinned_ip)
                or pinned.port != original.port
                or not is_allowed_install_address(pinned_ip)
            ):
                raise InstallJobStoreError
            try:
                original_ip = ipaddress.ip_address(original.host)
            except ValueError:
                _resolver_hostname(original.host)
            else:
                if original_ip != pinned_ip:
                    raise InstallJobStoreError
        except (InstallNetworkError, InvalidAddressError, ValueError) as err:
            raise InstallJobStoreError from err
        async with self._lock:
            jobs = await self._async_load_locked(refresh=True)
            for receipt in jobs.values():
                if receipt.is_terminal:
                    continue
                if (
                    receipt.target.address == address
                    or receipt.target.pinned_address == pinned_address
                ):
                    if (
                        receipt.target.address == address
                        and receipt.target.pinned_address == pinned_address
                    ):
                        return receipt
                    raise InstallJobConflictError(receipt)
            return None

    async def async_request_cancel(
        self, job_id: str, expected_revision: int
    ) -> InstallJobReceipt:
        """Durably request cancellation without claiming that it has happened."""
        async with self._lock:
            jobs = (await self._async_load_locked(refresh=True)).copy()
            current = self._checked_current(jobs, job_id, expected_revision)
            if current.phase not in _CANCELLABLE_PHASES:
                raise InstallJobTransitionError
            if current.cancel_requested:
                return current
            updated = replace(
                current,
                revision=current.revision + 1,
                updated_at=_timestamp(self._now()),
                cancel_requested=True,
            )
            jobs[job_id] = updated
            await self._async_save_locked(jobs)
            return self._jobs[job_id]  # type: ignore[index]

    async def async_end(
        self,
        job_id: str,
        expected_revision: int,
        reason: InstallEndReason,
        *,
        cleanup_confirmed_revision: int,
    ) -> InstallJobReceipt:
        """End an unfinished receipt nobody is advancing, naming why.

        The caller proves that no worker or finalizer of this process holds the
        job, and that receipt-local artifact custody was cleaned against the
        exact current revision. What the panel may hold decides the outcome,
        as it does after a restart: before anything was sent it failed (or was
        cancelled, when its owner asked) and the panel is as it was; once a
        copy began it failed with nothing installed; after that the panel may
        have changed and needs checking. A healthy install nobody claimed is
        only let go: the app stays on the panel and is added like any other.
        """
        if not isinstance(reason, InstallEndReason):
            raise InstallJobTransitionError
        async with self._lock:
            jobs = (await self._async_load_locked(refresh=True)).copy()
            current = self._checked_current(jobs, job_id, expected_revision)
            if (
                isinstance(cleanup_confirmed_revision, bool)
                or not isinstance(cleanup_confirmed_revision, int)
                or cleanup_confirmed_revision != current.revision
            ):
                raise InstallJobRevisionError
            # A job that already ended falls through to the last branch, where
            # the receipt invariants refuse an ended stage as a failure stage.
            ended = replace(
                current,
                revision=current.revision + 1,
                updated_at=_timestamp(self._now()),
            )
            subcode = f"job:{reason}"
            if (
                reason is InstallEndReason.OWNER_CANCELLED or current.cancel_requested
            ) and current.phase in _PANEL_UNTOUCHED_PHASES:
                ended = replace(
                    ended,
                    phase=InstallPhase.CANCELLED,
                    cancel_requested=True,
                    result_code=InstallResultCode.CANCELLED_BY_USER,
                )
            elif current.phase is InstallPhase.APPROVED:
                # No failure is defined for a job that never started, so its
                # receipt carries the result alone; the log names the reason.
                ended = replace(
                    ended,
                    phase=InstallPhase.FAILED,
                    result_code=InstallResultCode.TRANSPORT_FAILED,
                )
            elif current.phase in _CANCELLABLE_PHASES:
                ended = replace(
                    ended,
                    phase=InstallPhase.FAILED,
                    result_code=InstallResultCode.TRANSPORT_FAILED,
                    failure_stage=current.phase,
                    result_subcode=subcode,
                )
            else:
                ended = replace(
                    ended,
                    phase=InstallPhase.RECOVERY_REQUIRED,
                    result_code=InstallResultCode.VERIFICATION_REQUIRED,
                    failure_stage=current.phase,
                    result_subcode=subcode,
                    health_checked_at=None,
                )
            try:
                _validate_receipt_invariants(ended)
            except InstallJobStoreError as err:
                raise InstallJobTransitionError from err
            jobs[job_id] = ended
            self._prune(jobs, ended.updated_at)
            await self._async_save_locked(jobs)
            return self._jobs[job_id]  # type: ignore[index]

    async def async_claim(
        self,
        job_id: str,
        expected_revision: int,
        *,
        cleanup_confirmed_revision: int | None = None,
    ) -> InstallJobReceipt:
        """Durably claim safe work for this manager generation.

        A new manager has no in-memory claims. An interrupted copy fails safely;
        a package install or launch requires recovery instead of replaying the
        operation. A claim which would become terminal requires proof that
        receipt-local artifact custody was cleaned against the exact current
        durable revision.
        """
        async with self._lock:
            jobs = (await self._async_load_locked(refresh=True)).copy()
            current = self._checked_current(jobs, job_id, expected_revision)
            if current.is_terminal or current.phase == InstallPhase.HEALTHY_UNCLAIMED:
                raise InstallJobTransitionError
            if cleanup_confirmed_revision is not None and (
                isinstance(cleanup_confirmed_revision, bool)
                or not isinstance(cleanup_confirmed_revision, int)
                or cleanup_confirmed_revision != current.revision
            ):
                raise InstallJobRevisionError
            if self._claimed_jobs.get(job_id) == current.executor_generation:
                return current
            exhausted = (
                current.executor_generation >= _MAX_EXECUTOR_GENERATION
                or current.attempt >= _MAX_ATTEMPTS
            )
            terminalizing = exhausted or current.phase in _RESTART_INTERRUPTED_PHASES
            if terminalizing and cleanup_confirmed_revision is None:
                raise InstallJobCleanupRequiredError
            if exhausted:
                exhausted_receipt = replace(
                    current,
                    revision=current.revision + 1,
                    updated_at=_timestamp(self._now()),
                    phase=InstallPhase.RECOVERY_REQUIRED,
                    result_code=InstallResultCode.VERIFICATION_REQUIRED,
                    failure_stage=current.phase,
                    result_subcode="job:attempts_exhausted",
                )
                jobs[job_id] = exhausted_receipt
                self._prune(jobs, exhausted_receipt.updated_at)
                await self._async_save_locked(jobs)
                return self._jobs[job_id]  # type: ignore[index]
            phase = current.phase
            result_code = None
            subcode = None
            if phase is InstallPhase.STAGING:
                phase = InstallPhase.FAILED
                result_code = InstallResultCode.TRANSPORT_FAILED
                subcode = "job:interrupted_staging"
            elif phase in _RESTART_INTERRUPTED_PHASES:
                phase = InstallPhase.RECOVERY_REQUIRED
                result_code = InstallResultCode.VERIFICATION_REQUIRED
                subcode = "job:interrupted_mutation"
            updated = replace(
                current,
                revision=current.revision + 1,
                executor_generation=current.executor_generation + 1,
                updated_at=_timestamp(self._now()),
                phase=phase,
                attempt=current.attempt + 1,
                result_code=result_code,
                failure_stage=current.phase if result_code is not None else None,
                result_subcode=subcode,
            )
            jobs[job_id] = updated
            self._prune(jobs, updated.updated_at)
            await self._async_save_locked(jobs)
            persisted = self._jobs[job_id]  # type: ignore[index]
            if not persisted.is_terminal:
                self._claimed_jobs[job_id] = persisted.executor_generation
            return persisted

    async def async_transition(
        self,
        job_id: str,
        expected_revision: int,
        phase: InstallPhase,
        *,
        preflight_root_mode: str | None = None,
        actual_apk_bytes: int | None = None,
        health_checked_at: str | None = None,
        result_code: InstallResultCode | None = None,
        result_subcode: str | None = None,
        consumed_entry_id: str | None = None,
        home_claim_deferred: bool | None = None,
        home_launcher: str | None = None,
        display_settled: bool = False,
        installed_by_job: bool = False,
    ) -> InstallJobReceipt:
        """Advance one receipt with an explicit revision compare-and-swap."""
        if not isinstance(phase, InstallPhase) or not isinstance(
            installed_by_job, bool
        ):
            raise InstallJobTransitionError
        if result_code is not None and not isinstance(result_code, InstallResultCode):
            raise InstallJobTransitionError
        if result_subcode is not None and (
            not isinstance(result_subcode, str)
            or len(result_subcode) > 96
            or _SUBCODE.fullmatch(result_subcode) is None
        ):
            raise InstallJobTransitionError
        try:
            parsed_preflight_root_mode = (
                None
                if preflight_root_mode is None
                else _safe_text(preflight_root_mode, 16)
            )
            if (
                parsed_preflight_root_mode is not None
                and parsed_preflight_root_mode not in _PREFLIGHT_ROOT_MODES
            ):
                raise InstallJobStoreError
            parsed_actual = (
                None
                if actual_apk_bytes is None
                else _integer(actual_apk_bytes, 1, _MAX_RENDERER_APK_BYTES)
            )
            parsed_health = (
                None if health_checked_at is None else _timestamp(health_checked_at)
            )
            parsed_entry_id = (
                None if consumed_entry_id is None else _safe_text(consumed_entry_id, 32)
            )
            if parsed_entry_id is not None and not _is_config_entry_id(parsed_entry_id):
                raise InstallJobStoreError
        except InstallJobStoreError as err:
            raise InstallJobTransitionError from err
        async with self._lock:
            jobs = (await self._async_load_locked(refresh=True)).copy()
            current = self._checked_current(jobs, job_id, expected_revision)
            if phase not in _NEXT_PHASE.get(current.phase, frozenset()):
                raise InstallJobTransitionError
            if current.cancel_requested and phase not in {
                InstallPhase.CANCELLED,
                InstallPhase.FAILED,
                InstallPhase.RECOVERY_REQUIRED,
            }:
                raise InstallJobTransitionError
            if (
                not (
                    current.phase == InstallPhase.HEALTHY_UNCLAIMED
                    and phase in {InstallPhase.CONSUMED, InstallPhase.RECOVERY_REQUIRED}
                )
                and self._claimed_jobs.get(job_id) != current.executor_generation
            ):
                raise InstallJobTransitionError

            if installed_by_job and (
                current.phase is not InstallPhase.INSTALLING
                or phase is not InstallPhase.INSTALLED
            ):
                raise InstallJobTransitionError

            learns_preflight_root_mode = current.phase == InstallPhase.PREFLIGHT and (
                phase in {InstallPhase.DOWNLOADING, InstallPhase.INSTALLED}
            )
            if learns_preflight_root_mode:
                if (
                    parsed_preflight_root_mode is None
                    or current.preflight_root_mode is not None
                ):
                    raise InstallJobTransitionError
            elif parsed_preflight_root_mode is not None:
                raise InstallJobTransitionError

            # A downloaded artifact learns its size at ARTIFACT_READY. An
            # already-satisfied target learns it from the APK measured on the
            # panel, which is the only artifact that job ever has.
            learns_actual_apk_bytes = phase == InstallPhase.ARTIFACT_READY or (
                current.phase == InstallPhase.PREFLIGHT
                and phase == InstallPhase.INSTALLED
            )
            if learns_actual_apk_bytes:
                if parsed_actual is None or current.actual_apk_bytes is not None:
                    raise InstallJobTransitionError
            elif parsed_actual is not None:
                raise InstallJobTransitionError

            if phase == InstallPhase.HEALTHY_UNCLAIMED:
                if parsed_health is None or current.health_checked_at is not None:
                    raise InstallJobTransitionError
            elif parsed_health is not None:
                raise InstallJobTransitionError

            # Each launch's HOME claim decides the proof that follows it: the
            # first enters HEALTH_CHECK, a display-settlement relaunch is
            # recorded with the health it led to.
            if home_claim_deferred is not None and phase not in {
                InstallPhase.HEALTH_CHECK,
                InstallPhase.HEALTHY_UNCLAIMED,
            }:
                raise InstallJobTransitionError
            if home_launcher is not None and not is_package_name(home_launcher):
                raise InstallJobTransitionError

            if phase == InstallPhase.CANCELLED:
                expected_cancel_result = (
                    InstallResultCode.CANCELLED_AFTER_STAGING_CLEANUP
                    if current.phase == InstallPhase.STAGING
                    else InstallResultCode.CANCELLED_BY_USER
                )
                if (
                    not current.cancel_requested
                    or result_code != expected_cancel_result
                    or parsed_entry_id is not None
                ):
                    raise InstallJobTransitionError
            elif phase == InstallPhase.FAILED:
                if parsed_entry_id is not None:
                    raise InstallJobTransitionError
            elif phase == InstallPhase.RECOVERY_REQUIRED:
                if result_code not in _RECOVERY_CODES or parsed_entry_id is not None:
                    raise InstallJobTransitionError
            elif phase == InstallPhase.CONSUMED:
                if (
                    result_code != InstallResultCode.ENTRY_CREATED
                    or parsed_entry_id is None
                ):
                    raise InstallJobTransitionError
            elif result_code is not None or parsed_entry_id is not None:
                raise InstallJobTransitionError

            updated = replace(
                current,
                revision=current.revision + 1,
                updated_at=_timestamp(self._now()),
                phase=phase,
                preflight_root_mode=(
                    current.preflight_root_mode
                    if parsed_preflight_root_mode is None
                    else parsed_preflight_root_mode
                ),
                actual_apk_bytes=(
                    current.actual_apk_bytes if parsed_actual is None else parsed_actual
                ),
                health_checked_at=(
                    None
                    if current.phase == InstallPhase.HEALTHY_UNCLAIMED
                    and phase == InstallPhase.RECOVERY_REQUIRED
                    else (
                        current.health_checked_at
                        if parsed_health is None
                        else parsed_health
                    )
                ),
                result_code=result_code,
                failure_stage=(
                    current.phase
                    if phase in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}
                    else None
                ),
                result_subcode=(
                    result_subcode
                    if phase in {InstallPhase.FAILED, InstallPhase.RECOVERY_REQUIRED}
                    and result_code is not None
                    else None
                ),
                consumed_entry_id=parsed_entry_id,
                home_claim_deferred=(
                    current.home_claim_deferred
                    if home_claim_deferred is None
                    else home_claim_deferred
                ),
                home_launcher=home_launcher or current.home_launcher,
                display_settled=display_settled,
                installed_by_job=current.installed_by_job or installed_by_job,
            )
            try:
                _validate_receipt_invariants(updated)
            except InstallJobStoreError as err:
                raise InstallJobTransitionError from err
            jobs[job_id] = updated
            self._prune(jobs, updated.updated_at)
            await self._async_save_locked(jobs)
            return self._jobs[job_id]  # type: ignore[index]

    async def async_verify_mutation_barrier(
        self,
        job_id: str,
        expected_revision: int,
        phase: InstallPhase,
    ) -> InstallJobReceipt:
        """Freshly re-read a persisted mutation barrier before external action."""
        if phase not in _MUTATION_BARRIERS:
            raise InstallJobTransitionError
        async with self._lock:
            in_memory = self._checked_current(
                await self._async_load_locked(), job_id, expected_revision
            )
            receipt = self._checked_current(
                await self._async_load_durable_locked(job_id), job_id, expected_revision
            )
            if (
                receipt != in_memory
                or receipt.phase != phase
                or receipt.cancel_requested
                or self._claimed_jobs.get(job_id) != receipt.executor_generation
            ):
                self._invalidate_cache(job_id)
                raise InstallJobTransitionError
            return receipt

    async def async_verify_cleanup_barrier(
        self,
        job_id: str,
        expected_revision: int,
        phase: InstallPhase,
    ) -> InstallJobReceipt:
        """Freshly verify the narrowly allowed remote-cleanup authority."""
        expected_cancel_requested = _CLEANUP_BARRIER_CANCEL_POLARITY.get(phase)
        if expected_cancel_requested is None:
            raise InstallJobTransitionError
        async with self._lock:
            in_memory = self._checked_current(
                await self._async_load_locked(), job_id, expected_revision
            )
            receipt = self._checked_current(
                await self._async_load_durable_locked(job_id), job_id, expected_revision
            )
            if (
                receipt != in_memory
                or receipt.phase != phase
                or receipt.cancel_requested is not expected_cancel_requested
                or self._claimed_jobs.get(job_id) != receipt.executor_generation
            ):
                self._invalidate_cache(job_id)
                raise InstallJobTransitionError
            return receipt

    @staticmethod
    def _checked_current(
        jobs: Mapping[str, InstallJobReceipt], job_id: str, expected_revision: int
    ) -> InstallJobReceipt:
        if _HEX_32.fullmatch(job_id) is None:
            raise InstallJobNotFoundError
        current = jobs.get(job_id)
        if current is None:
            raise InstallJobNotFoundError
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or current.revision != expected_revision
        ):
            raise InstallJobRevisionError
        return current


async def async_get_install_job_manager(hass: HomeAssistant) -> InstallJobManager:
    """Return the config-flow-independent process-wide receipt authority."""
    manager = hass.data.get(_MANAGER_DATA_KEY)
    if manager is None:
        manager = InstallJobManager(hass)
        hass.data[_MANAGER_DATA_KEY] = manager
    if not isinstance(manager, InstallJobManager):
        raise InstallJobStoreError
    return manager
