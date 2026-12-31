"""Small read-only client for the ha-paneld health and status contracts."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import urlsplit

from aiohttp import (
    ClientConnectorError,
    ClientError,
    ClientRequest,
    ClientResponse,
    ClientSession,
    ClientTimeout,
)
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from yarl import URL

from .client_errors import (
    CannotConnectError,
    HandBackRefusedError,
    HaPaneldError,
    InvalidAddressError,
    InvalidResponseError,
    NoAnswerError,
    PanelSessionRequiredError,
    PanelStorageFullError,
    RequestRefusedError,
    StagingUnavailableError,
    UpdateApprovalRequiredError,
    UpdateBusyError,
    UpdateRejectedError,
    UploadDisabledError,
)
from .const import (
    APK_COMMIT_PATH,
    APK_DISCARD_PATH,
    APK_STAGE_PATH,
    APK_STAGE_TIMEOUT_SECONDS,
    BACKUP_PATH,
    BACKUP_TIMEOUT_SECONDS,
    CONFIG_PATH,
    DEFAULT_PORT,
    DEFAULT_TIMEOUT_SECONDS,
    DIAG_PATH,
    DISPLAY_PATH,
    HAND_BACK_HOME_PATH,
    HEALTH_PATH,
    INSTALL_STATUS_PATH,
    MAX_ANDROID_INTEGER,
    MAX_BACKUP_BYTES,
    MAX_HEALTH_RESPONSE_BYTES,
    MAX_INSTALL_RESPONSE_BYTES,
    MAX_STATUS_RESPONSE_BYTES,
    SETTING_HA_TRUSTED_CERTIFICATES,
    SETUP_PATH,
    STATUS_PATH,
)
from .release import (
    strict_json_hooks,
)
from .rest_api_fallback import HEX_32_BYTES, REST_CHALLENGE_FIELD, signed_headers
from .status import parse_status_response
from .wire_values import (
    MAX_VERSION_LENGTH,
    PACKAGE_NAME_PATTERN,
    VERSION_PATTERN,
    is_valid_adb_serial,
    is_valid_discovery_id,
    is_valid_panel_version,
)

if TYPE_CHECKING:
    from aiohttp.connector import Connection
    from homeassistant.core import HomeAssistant

    from .status import PanelStatus

_CONFIG_HASH_PATTERN = re.compile(r"^[0-9a-f]{8}\Z")
_HEALTH_FIELD_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*\Z")
_PANEL_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9_]*[a-z0-9])?\Z")
_INSTALL_TIME_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,18})\Z")
_VERSION_CODE_PATTERN = re.compile(r"^[1-9][0-9]{0,9}\Z")
_PROTOCOL_RANGE_PATTERN = re.compile(r"^([1-9][0-9]{0,2})-([1-9][0-9]{0,2})\Z")
_RESTART_PATTERN = re.compile(
    r"^(app|panel),(update|settings|recovery|reboot),([1-9][0-9]{0,5})\Z"
)
_MAX_ANDROID_LONG = 2**63 - 1
_SAVED_ACCOUNT_QUERY = "saved_account=1"
_SIGNED_READ_ROUTES = frozenset(
    {
        f"{CONFIG_PATH}?{_SAVED_ACCOUNT_QUERY}",
        STATUS_PATH,
        INSTALL_STATUS_PATH,
    }
)
_KNOWN_HEALTH_FIELDS = frozenset(
    {
        "panel",
        "build",
        "cfg",
        "did",
        "identity",
        "legacy_did",
        "pkg",
        "vc",
        "proto",
        "ha",
        "ha_signin",
        "ha_net",
        "ha_resp",
        "ha_net_p95",
        "ha_net_n",
        "ha_net_miss",
        "ha_net_age",
        "pa_restarting",
        "adb",
        "home_pending",
        REST_CHALLENGE_FIELD,
    }
)
_LIFECYCLE_STATES = frozenset(
    {"normal", "shutting_down", "starting", "back_online", "connection_lost"}
)


# CPython's bytes.join releases the GIL from this size (GIL_THRESHOLD in
# Objects/stringlib/join.h); below it the join is too quick to matter.
_EXECUTOR_JOIN_BYTES = 1024 * 1024


async def _async_join(chunks: list[bytes], size: int) -> bytes:
    """Assemble a reply from its chunks; a large one (a backup) in the executor."""
    if size < _EXECUTOR_JOIN_BYTES:
        return b"".join(chunks)
    return await asyncio.get_running_loop().run_in_executor(None, b"".join, chunks)


def home_proof_query(setup_foreground: bool) -> dict[str, str]:
    """The status query that asks the app for a fresh HOME proof.

    ``setup_foreground`` lets a fresh panel prove its setup screen is in front
    instead of owning HOME; the app honours it only before setup.
    """
    query = {"home_proof": "1"}
    if setup_foreground:
        query["setup_foreground"] = "1"
    return query


def refused_as_rest_off(error: RequestRefusedError | None) -> bool:
    """Recognize the panel's managed REST-off refusal in the bounded reason."""
    return (
        error is not None and error.status == 403 and '"rest_api_off"' in error.reason
    )


def check_vendor_brightness_restore(result: dict[str, Any]) -> None:
    """Keep failures retryable and disclose the limit of pre-record installations."""
    outcome = result.get("vendor_brightness")
    if outcome == "unknown":
        logging.getLogger(__name__).warning(
            "The original vendor automatic brightness setting was not recorded by "
            "the previous app; it was left unchanged. If your panel uses vendor "
            "automatic brightness, check it "
            "in the vendor settings after removal"
        )
    elif outcome is not None and outcome not in ("restored", "untouched"):
        raise HandBackRefusedError("vendor-brightness-unrestored")


def handed_back_launcher(result: dict[str, Any]) -> str:
    """Return the launcher an applied hand-back names as holding HOME now.

    Whichever carrier brought the answer, a success that does not name that
    launcher is a refusal.
    """
    check_vendor_brightness_restore(result)
    handed = result.get("home_handed_to")
    if not isinstance(handed, str) or PACKAGE_NAME_PATTERN.fullmatch(handed) is None:
        raise HandBackRefusedError.from_not_handed(result)
    return handed


@dataclass(frozen=True, slots=True)
class PanelHealth:
    """Parsed fields from the stable ha-paneld health line."""

    version: str
    panel_id: str
    build: str
    config_hash: str
    ha_state: str | None = None
    discovery_id: str | None = None
    legacy_discovery_id: str | None = None
    installation_identity: bool = False
    # The application id the panel is actually running. Absent from old-app
    # builds made before the move to the new id, so never assumed.
    package: str | None = None
    # The build number beside the version name. Absent from older builds.
    version_code: int | None = None
    # The native protocol range the app speaks, (min, max). Absent from every
    # build that speaks protocol 4 or older.
    protocol: tuple[int, int] | None = None
    restart: tuple[str, str, int] | None = None
    # Durable first-setup completion; absent or malformed never authorizes admin.
    setup_complete: bool = False
    # One initial HOME claim remains owned by setup, until native readback/handback.
    home_pending: bool = False
    # The serial in the panel's own `_adb._tcp` announcement (`adb-<serial>`),
    # heard by the app from its own Android. Absent from builds before 1.0.3
    # and whenever the panel's network ADB is not announced.
    adb_serial: str | None = None
    http_peer: tuple[str, str] | None = field(default=None, compare=False, repr=False)
    # Passive completion needs a valid HOME report even when no claim is pending.
    home_pending_known: bool = False
    # Home Assistant refused the sign-in the panel holds now. The app says so
    # only while it is true, and an older app never does.
    sign_in_refused: bool = False

    @property
    def app_build(self) -> tuple[str, str, int | None]:
        """The installed app identity that must stay fixed across an update retry."""
        return self.version, self.build, self.version_code

    def as_dict(
        self,
    ) -> dict[str, str | bool | int | tuple[int, int] | tuple[str, str, int] | None]:
        """Return a serializable diagnostics representation."""
        result = asdict(self)
        result.pop("http_peer")
        return result


@dataclass(frozen=True, slots=True)
class PanelInstallStatus:
    """Minimal progress facts retained from the panel-owned update operation."""

    running: bool
    component: str
    # The panel waits for its owner to tap Install in Android's own installer
    # prompt. Builds before the rootless self-update route never send it.
    awaiting_confirmation: bool = False
    # The finished operation's result line, such as "refused (<reason>)".
    message: str = ""
    # A finished restore that Android cut short; the app keeps reporting it
    # until a restore completes. Legacy apps report it in the latest result.
    restore_interrupted: bool = False
    restore_recovered: bool = False
    legacy_restore_status: bool = False
    install_reason: str | None = None
    attempt_id: str | None = None
    unrecognized_install_reason: bool = False
    restore_result: str | None = None


@dataclass(frozen=True, slots=True)
class PanelAddress:
    """Normalized host and port for a panel."""

    host: str
    port: int

    @property
    def stored_value(self) -> str:
        """Return the canonical config-entry representation."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        if self.port == DEFAULT_PORT:
            return host
        return f"{host}:{self.port}"

    @property
    def base_url(self) -> URL:
        """Return the panel's HTTP root URL."""
        return URL.build(scheme="http", host=self.host, port=self.port)


def normalize_address(value: str) -> PanelAddress:
    """Normalize a hostname or IP address, with an optional port."""
    candidate = value.strip()
    if not candidate or "://" in candidate:
        raise InvalidAddressError

    try:
        literal = ip_address(candidate)
    except ValueError:
        pass
    else:
        if literal.version == 6:
            candidate = f"[{literal}]"

    try:
        parsed = urlsplit(f"//{candidate}")
        host = parsed.hostname
        port = DEFAULT_PORT if parsed.port is None else parsed.port
    except ValueError as err:
        raise InvalidAddressError from err

    if (
        host is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or candidate.endswith(":")
        or any(character.isspace() for character in candidate)
        or not 1 <= port <= 65535
    ):
        raise InvalidAddressError

    address = PanelAddress(host=host.lower(), port=port)
    try:
        _ = address.base_url  # The host must also make a URL.
    except ValueError as err:
        raise InvalidAddressError from err
    return address


def parse_health_response(body: str) -> PanelHealth:
    """Parse the stable health line while ignoring future appended tokens."""
    if len(body) > MAX_HEALTH_RESPONSE_BYTES:
        raise InvalidResponseError
    line = body[:-1] if body.endswith("\n") else body
    if any(not " " <= character <= "~" for character in line):
        raise InvalidResponseError
    tokens = line.split(" ")
    if (
        len(tokens) < 5
        or tokens[0] != "ha-paneld"
        or not is_valid_panel_version(tokens[1])
    ):
        raise InvalidResponseError

    fields: dict[str, str] = {}
    for token in tokens[2:]:
        key, _, value = token.partition("=")
        if (
            not value
            or _HEALTH_FIELD_KEY_PATTERN.fullmatch(key) is None
            or (key in _KNOWN_HEALTH_FIELDS and key in fields)
        ):
            raise InvalidResponseError
        fields.setdefault(key, value)

    panel_id = fields.get("panel")
    build = fields.get("build")
    config_hash = fields.get("cfg")
    if (
        panel_id is None
        or _PANEL_ID_PATTERN.fullmatch(panel_id) is None
        or build is None
        or not (
            len(build) <= MAX_VERSION_LENGTH
            and (
                VERSION_PATTERN.fullmatch(build) is not None
                or (
                    _INSTALL_TIME_PATTERN.fullmatch(build) is not None
                    and int(build) <= _MAX_ANDROID_LONG
                )
            )
        )
        or config_hash is None
        or _CONFIG_HASH_PATTERN.fullmatch(config_hash) is None
    ):
        raise InvalidResponseError

    ha_state = fields.get("ha")
    if ha_state not in _LIFECYCLE_STATES:
        ha_state = None
    discovery_id = fields.get("did")
    if discovery_id is not None and not is_valid_discovery_id(discovery_id):
        raise InvalidResponseError
    if "identity" in fields and fields["identity"] != "install":
        raise InvalidResponseError
    if fields.get("identity") == "install" and discovery_id is None:
        raise InvalidResponseError
    legacy_discovery_id = fields.get("legacy_did")
    if legacy_discovery_id is not None and not is_valid_discovery_id(
        legacy_discovery_id
    ):
        raise InvalidResponseError
    package = fields.get("pkg")
    # Checked for shape only. Which application ids this integration accepts is
    # decided where an install or update is judged; an unfamiliar one here must
    # not make the whole health line unreadable and the panel unavailable.
    if package is not None and PACKAGE_NAME_PATTERN.fullmatch(package) is None:
        raise InvalidResponseError

    # Presentation only, so an unusable value is dropped rather than making the
    # whole health line, and with it the panel, unavailable.
    version_code_text = fields.get("vc")
    version_code = (
        int(version_code_text)
        if version_code_text is not None
        and _VERSION_CODE_PATTERN.fullmatch(version_code_text) is not None
        and int(version_code_text) <= MAX_ANDROID_INTEGER
        else None
    )

    protocol_match = _PROTOCOL_RANGE_PATTERN.fullmatch(fields.get("proto", ""))
    protocol = (
        (int(protocol_match[1]), int(protocol_match[2]))
        if protocol_match is not None
        and int(protocol_match[1]) <= int(protocol_match[2])
        else None
    )

    adb_serial = fields.get("adb")

    restart_match = _RESTART_PATTERN.fullmatch(fields.get("pa_restarting", ""))
    restart = (
        (restart_match[1], restart_match[2], int(restart_match[3]))
        if restart_match is not None and int(restart_match[3]) <= 300_000
        else None
    )

    home_pending = fields.get("home_pending")
    return PanelHealth(
        version=tokens[1],
        panel_id=panel_id,
        build=build,
        config_hash=config_hash,
        ha_state=ha_state,
        discovery_id=discovery_id,
        legacy_discovery_id=legacy_discovery_id,
        installation_identity=fields.get("identity") == "install",
        package=package,
        version_code=version_code,
        setup_complete=fields.get("setup_complete") == "1",
        home_pending=home_pending == "1",
        home_pending_known=home_pending in ("0", "1"),
        sign_in_refused=fields.get("ha_signin") == "rejected",
        protocol=protocol,
        restart=restart,
        # Discovery only, so an unusable value is dropped like `vc`.
        adb_serial=adb_serial if is_valid_adb_serial(adb_serial) else None,
    )


def _load_json_object(body: bytes) -> dict[str, Any]:
    try:
        document = json.loads(
            body.decode("utf-8"),
            **strict_json_hooks(InvalidResponseError),
        )
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
    ) as err:
        raise InvalidResponseError from err
    if not isinstance(document, dict):
        raise InvalidResponseError
    return document


def is_newer_stable_version(candidate: str, installed: str) -> bool:
    """Compare a stable candidate with current Android SemVer, including RCs."""
    candidate_key, installed_key = _version_key(candidate), _version_key(installed)
    return (
        candidate_key is not None
        and candidate_key[1]  # only a stable release is a candidate
        and installed_key is not None
        and candidate_key > installed_key
    )


def _prerelease_key(identifier: str) -> tuple[int, str, int]:
    """Order one pre-release identifier, ``rc10`` after ``rc9``."""
    if identifier.isdigit():
        return (0, "", int(identifier))
    stem = identifier.rstrip("0123456789")
    digits = identifier[len(stem) :]
    return (1, stem, int(digits) if digits else -1)


def _version_key(
    value: str,
) -> tuple[tuple[int, int, int], bool, tuple[tuple[int, str, int], ...]] | None:
    match = VERSION_PATTERN.fullmatch(value)
    if match is None:
        return None
    core = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    _, _, prerelease = value.partition("-")
    return (
        core,
        not prerelease,
        tuple(_prerelease_key(part) for part in prerelease.split(".") if part),
    )


def is_version_at_least(version: str, minimum: str) -> bool | None:
    """Return whether a panel's SemVer is the minimum or later, None if unknown.

    A release is later than its own release candidates. A free-form feed build
    name says nothing about its place in the release order, so it is unknown.
    """
    current, required = _version_key(version), _version_key(minimum)
    if current is None or required is None:
        return None
    return current >= required


_MAX_INSTALL_MESSAGE_LENGTH = 512
_INSTALL_ATTEMPT_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LEGACY_HELPER_FAILURE = "install failed: daemon install failed"
# Android's own code for an update its package verifier refused, in every app's
# failure message, and the cause Panel Assistant saves for it on a Meta Portal.
VERIFIER_REFUSAL = "INSTALL_FAILED_VERIFICATION_FAILURE"
PORTAL_VERIFIER = "portal_verifier"
PANEL_INSTALL_FAILURE_REASONS = frozenset(
    {
        "daemon_busy",
        "no_space",
        "staging_failed",
        "upload_failed",
        "signature_mismatch",
        "version_downgrade",
        "invalid_apk",
        "pm_failed",
        "unknown_reply",
    }
)
_CONFIRMATION_CANCELLED = (
    "update not installed: cancelled on the panel or refused by its package verifier"
)
# Android's installer uses these labels for terminal callbacks and known
# refusals. It also uses generic "install failed:" after commit.
_WRAPPED_INSTALL_FAILURE_LABELS = (
    "install failed",
    "install blocked on the panel",
    "install failed: insufficient storage",
    "install failed: could not open an installer session",
    "refused",
    _CONFIRMATION_CANCELLED,
)
_PRE_SUBMISSION_FAILURES = frozenset(
    {
        _CONFIRMATION_CANCELLED,
        "blocked: Guard DB maintenance owns package mutations",
        "install deferred: application state is still being saved",
        "install failed: could not claim helper staging",
        "install failed: daemon unreachable",
        "install failed: invalid APK input",
        "Panel Assistant must be online with update policy",
        "skipped: no permitted installer",
    }
)


def legacy_staged_install_refusal_label(message: str) -> str | None:
    """Recognize the fixed part of a definite legacy APK install failure."""
    if message in _PRE_SUBMISSION_FAILURES:
        return message
    if not message.endswith(")"):
        return None
    return next(
        (
            label
            for label in _WRAPPED_INSTALL_FAILURE_LABELS
            if message.startswith(f"{label} (")
        ),
        None,
    )


def _install_attempt_id(value: Any) -> str | None:
    return (
        value
        if isinstance(value, str) and _INSTALL_ATTEMPT_ID.fullmatch(value)
        else None
    )


def parse_panel_install_status(body: bytes) -> PanelInstallStatus:
    """Parse only the fixed progress fields needed to recover a self-update."""
    document = _load_json_object(body)
    running = document.get("running")
    component = document.get("component")
    if (
        not isinstance(running, bool)
        or not isinstance(component, str)
        or len(component) > MAX_VERSION_LENGTH
        or any(not " " <= character <= "~" for character in component)
    ):
        raise InvalidResponseError
    presentation = document.get("presentation")
    awaiting = (
        running
        and isinstance(presentation, dict)
        and presentation.get("code") == "install-awaiting-confirmation"
    )
    message = document.get("message")
    if not isinstance(message, str):
        message = ""
    elif len(message) > _MAX_INSTALL_MESSAGE_LENGTH or any(
        not " " <= character <= "~" for character in message
    ):
        label = (
            legacy_staged_install_refusal_label(message)
            if not running and component == "APK"
            else None
        )
        message = f"{label} (see the panel for details)" if label else ""
    result = document.get("result")
    custody = document.get("restore_interrupted")
    interrupted = custody is True or (
        not running and isinstance(result, dict) and result.get("interrupted") is True
    )
    install_reason = None
    unrecognized_install_reason = False
    if (
        not running
        and component == "APK"
        and isinstance(presentation, dict)
        and isinstance(params := presentation.get("params"), dict)
        and "install_reason" in params
    ):
        reason = params["install_reason"]
        if (
            presentation.get("code")
            in ("install-retryable-failure", "install-durable-rejection")
            and isinstance(reason, str)
            and reason in PANEL_INSTALL_FAILURE_REASONS
        ):
            install_reason = reason
        else:
            # Never reinterpret an unknown typed failure as a legacy helper ERR.
            unrecognized_install_reason = True
    return PanelInstallStatus(
        running=running,
        component=component,
        awaiting_confirmation=awaiting,
        message=message,
        install_reason=install_reason,
        unrecognized_install_reason=unrecognized_install_reason,
        attempt_id=_install_attempt_id(document.get("attempt_id")),
        restore_interrupted=interrupted,
        restore_recovered=not interrupted
        and (
            custody is False
            or (
                "restore_interrupted" not in document
                and not running
                and component == "Restore"
                and isinstance(result, dict)
                and result.get("status") == "succeeded"
            )
        ),
        legacy_restore_status="restore_interrupted" not in document,
        restore_result=status
        if not running
        and component == "Restore"
        and isinstance(result, dict)
        and (status := result.get("status")) in ("succeeded", "partial", "failed")
        else None,
    )


def parse_update_start_response(body: bytes) -> str | None:
    """Accept the only successful start outcome and its optional operation ID."""
    document = _load_json_object(body)
    status = document.get("status")
    if status == "started":
        return _install_attempt_id(document.get("attempt_id"))
    if status == "busy":
        raise UpdateBusyError
    raise InvalidResponseError


@dataclass(frozen=True, slots=True)
class PanelSetupState:
    """What the panel says about its own setup, including the handed-over URL.

    ``accepts_handover`` is the version gate. A panel too old to understand a
    handed-over Home Assistant URL simply does not advertise one, and its config
    admission would refuse the unknown key and drop the whole request with it.

    ``handover_url`` and ``handover_reason`` are set only while an address was
    handed over and did not answer from the panel's network, which is the state
    the panel's wizard renders as a correction rather than a blank question.

    ``complete`` means the wizard has no question left, which is enough to add
    the panel. Setup is finished only when the health line says so, once the
    panel has shown its dashboard. ``awaits_web_viewer`` is the gap between the
    two: every question is answered, and the panel's WebView is too old.
    """

    complete: bool
    needs_user: bool | None = None
    accepts_handover: bool = False
    # Whether the panel also takes every other address to try, as
    # ``ha_url_handover_alternates``; older panels refuse the unknown key.
    accepts_alternates: bool = False
    handover_url: str | None = None
    handover_reason: str | None = None
    awaits_web_viewer: bool = False


def _optional_string(value: Any) -> str | None:
    """A non-empty string from an untrusted document, or None."""
    return value if isinstance(value, str) and value else None


def parse_update_approval_response(
    body: bytes, *, unrecognized: type[HaPaneldError] = UpdateRejectedError
) -> NoReturn:
    """Recognize the legacy HTTP response that requires on-panel approval."""
    if _load_json_object(body).get("error") == "approval-required":
        raise UpdateApprovalRequiredError
    raise unrecognized


_MAX_SETUP_BYTES = 64 * 1024
_MAX_REFUSAL_REASON_BYTES = 256
_MAX_REFUSAL_REASON_CHARS = 120


async def _refusal_reason(response: ClientResponse) -> str:
    """Return the start of a refusal's body as one short line, or nothing."""
    body = bytearray()
    try:
        async for chunk in response.content.iter_chunked(_MAX_REFUSAL_REASON_BYTES):
            body.extend(chunk)
            if len(body) >= _MAX_REFUSAL_REASON_BYTES:
                break
    except ClientError, TimeoutError:
        return ""
    return " ".join(body.decode("utf-8", "replace").split())[:_MAX_REFUSAL_REASON_CHARS]


INSUFFICIENT_STORAGE = "insufficient-storage"
# The panel's staging refusal codes an owner can act on, in plain words; any
# other code is quoted as the panel sent it.
_STAGING_REFUSALS = {
    "blob-unavailable": "it could not download the update from Home Assistant",
    "blob-mismatch": "the update it downloaded did not match the signed release",
    INSUFFICIENT_STORAGE: "it does not have enough free storage",
    "not-an-apk": "it could not read the update file it received",
    "stale-or-missing": "it no longer has the downloaded update, so start the update "
    "again",
    "upload-staging-failed": "it could not prepare storage for the update",
}


# A commit refusal Android answers before it claims the staged upload, so the
# commit was not dispatched (commitApk: the token is unknown or was lost).
COMMIT_NOT_DISPATCHED = frozenset({"stale-or-missing"})


def refusal_code(body: object, key: str) -> str | None:
    """The short code a refusal body names in ``key``, if usable.

    Stage refusals name it as ``error``; commit refusals as ``status`` (for
    example ``{"status": "stale-or-missing"}``). A code that is missing, long
    or not printable ASCII is dropped, so the owner gets the generic refusal
    rather than whatever the panel sent.
    """
    code = body.get(key) if isinstance(body, dict) else None
    if (
        isinstance(code, str)
        and code
        and len(code) <= _MAX_REFUSAL_REASON_CHARS
        and all(" " <= character <= "~" for character in code)
    ):
        return code
    return None


def staging_refusal(code: str | None) -> UpdateRejectedError:
    """A stage or commit refusal carrying the panel's code, in plain words."""
    if code is None:
        return UpdateRejectedError()
    words = _STAGING_REFUSALS.get(code)
    refusal = (
        PanelStorageFullError if code == INSUFFICIENT_STORAGE else UpdateRejectedError
    )
    return refusal(f"{words} ({code})" if words else f'it answered "{code}"')


def _body_code(body: bytes, key: str) -> str | None:
    """[refusal_code] for an HTTP refusal body, which may not be JSON."""
    try:
        return refusal_code(_load_json_object(body), key)
    except InvalidResponseError:
        return None


_MAX_DISPLAY_BYTES = 16 * 1024
_MAX_DIAG_BYTES = 256 * 1024
# The panel verifies the address it is handed before answering, with its own
# bounded probe, so this waits out that probe rather than the default request.
_HANDOVER_TIMEOUT_SECONDS = 20.0
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._~-]{1,256}\Z")


@dataclass(frozen=True, slots=True)
class StagedApk:
    """What the panel says about an upload it has staged but not installed."""

    token: str
    package: str
    version: str
    signer: str


def parse_staged_apk(body: bytes) -> StagedApk:
    """Accept only the fixed preview fields, each short and printable."""
    document = _load_json_object(body)
    if document.get("ok") is not True:
        raise InvalidResponseError
    fields: list[str] = []
    for key in ("token", "package", "version", "signer"):
        value = document.get(key)
        if (
            not isinstance(value, str)
            or not 0 < len(value) <= 256
            or any(not " " < character <= "~" for character in value)
        ):
            raise InvalidResponseError
        fields.append(value)
    token, package, version, signer = fields
    if _TOKEN_PATTERN.fullmatch(token) is None:
        raise InvalidResponseError
    return StagedApk(token=token, package=package, version=version, signer=signer)


class _HealthPeerRequest(ClientRequest):
    """Keep the actual health socket peer on its own response."""

    async def send(self, conn: Connection) -> ClientResponse:
        transport = conn.transport
        peer = (
            transport.get_extra_info("peername")
            if transport is not None and self.url.path == HEALTH_PATH
            else None
        )
        response = await super().send(conn)
        if isinstance(peer, tuple) and peer and isinstance(peer[0], str):
            response._panel_health_peer = peer[0]  # type: ignore[attr-defined]
        return response


def async_panel_clientsession(hass: HomeAssistant) -> ClientSession:
    """Create a tracked entry session over Home Assistant's shared connector."""
    return async_create_clientsession(
        hass, connector_owner=False, request_class=_HealthPeerRequest
    )


class HaPaneldClient:
    """Bounded client for one ha-paneld panel's stable control-plane contracts."""

    def __init__(
        self,
        session: ClientSession,
        address: PanelAddress,
        *,
        rest_api_fallback: Callable[[], tuple[str, str] | None] | None = None,
        session_required: Callable[[], bool] | None = None,
    ) -> None:
        """Initialize the client with Home Assistant's shared web session."""
        self._session = session
        self._address = address
        self._rest_api_fallback = rest_api_fallback
        self._session_required = session_required
        self.address_revision = 0
        self.health_peer: tuple[str, str] | None = None

    @property
    def address(self) -> PanelAddress:
        """Return the current outbound endpoint."""
        return self._address

    @address.setter
    def address(self, address: PanelAddress) -> None:
        if address != self._address:
            self._address = address
            self.address_revision += 1
            self.health_peer = None

    @property
    def health_url(self) -> URL:
        """Return the canonical health endpoint."""
        return self.address.base_url.with_path(HEALTH_PATH)

    @property
    def status_url(self) -> URL:
        """Return the canonical status endpoint."""
        return self.address.base_url.with_path(STATUS_PATH)

    @property
    def install_status_url(self) -> URL:
        """Return the panel-owned component-operation status endpoint."""
        return self.address.base_url.with_path(INSTALL_STATUS_PATH)

    async def _async_read_headers(self, url: URL) -> dict[str, str]:
        """Use a fresh challenge for the allowed direct reads of a paired panel."""
        headers = {"Cache-Control": "no-cache"}
        credentials = self._rest_api_fallback
        target = url.raw_path_qs
        # Sign only the saved-account read on the config endpoint.
        route = target if url.path == CONFIG_PATH else url.path
        if (
            route not in _SIGNED_READ_ROUTES
            or credentials is None
            or (paired := credentials()) is None
        ):
            return headers

        revision = self.address_revision
        challenge_body = await self._async_get_bounded(
            url.with_path(HEALTH_PATH).with_query({REST_CHALLENGE_FIELD: "1"}),
            MAX_HEALTH_RESPONSE_BYTES,
        )
        if self.address_revision != revision or credentials() != paired:
            raise CannotConnectError

        try:
            body = challenge_body.decode("ascii")
        except UnicodeDecodeError as err:
            raise InvalidResponseError from err
        challenge = next(
            (
                token.partition("=")[2]
                for token in body.rstrip("\n").split(" ")
                if token.startswith(f"{REST_CHALLENGE_FIELD}=")
            ),
            None,
        )
        did, private_key = paired
        if parse_health_response(body).discovery_id != did:
            raise InvalidResponseError
        # The same panel can still answer the original request after a downgrade.
        if challenge is None:
            return headers
        if HEX_32_BYTES.fullmatch(challenge) is None:
            raise InvalidResponseError
        try:
            headers.update(signed_headers(private_key, challenge, "GET", target))
        except ValueError as err:
            raise InvalidResponseError from err
        return headers

    async def async_get_diag(self) -> str:
        """Read the panel's diagnostics dump, as its own Diagnostics page shows it."""
        body = await self._async_get_bounded(
            self.address.base_url.with_path(DIAG_PATH), _MAX_DIAG_BYTES
        )
        return body.decode("utf-8", errors="replace")

    async def _async_get_bounded(
        self,
        url: URL,
        maximum_bytes: int,
        *,
        on_peer: Callable[[str], None] | None = None,
        readd_setup_proof: str | None = None,
    ) -> bytes:
        headers = await self._async_read_headers(url)
        if readd_setup_proof is not None:
            if url != self.address.base_url.with_path(SETUP_PATH):
                raise InvalidResponseError
            headers["X-Panel-Readd-Setup-Proof"] = readd_setup_proof
        started = False
        try:
            async with self._session.get(
                url,
                allow_redirects=False,
                headers=headers,
                timeout=ClientTimeout(total=DEFAULT_TIMEOUT_SECONDS),
            ) as response:
                started = True
                if response.status != 200:
                    if 400 <= response.status < 500:
                        raise RequestRefusedError(
                            response.status,
                            await _refusal_reason(response)
                            if readd_setup_proof is None
                            else "",
                        )
                    raise CannotConnectError
                if on_peer is not None and isinstance(
                    peer := getattr(response, "_panel_health_peer", None), str
                ):
                    on_peer(peer)
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.content.iter_chunked(maximum_bytes + 1):
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > maximum_bytes:
                        break
        except CannotConnectError:
            raise
        except (ClientConnectorError, TimeoutError) as err:
            if started:
                raise CannotConnectError from err
            raise NoAnswerError from err
        except ClientError as err:
            raise CannotConnectError from err

        if size > maximum_bytes:
            raise InvalidResponseError
        return await _async_join(chunks, size)

    async def _async_post_bounded(
        self,
        url: URL,
        form: dict[str, str] | bytes,
        maximum_bytes: int,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> tuple[int, bytes]:
        if (self._session_required is not None and self._session_required()) or (
            self._rest_api_fallback is not None
            and self._rest_api_fallback() is not None
        ):
            raise PanelSessionRequiredError
        try:
            async with self._session.post(
                url,
                data=form,
                allow_redirects=False,
                headers={"Cache-Control": "no-cache"},
                timeout=ClientTimeout(total=timeout_seconds),
            ) as response:
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.content.iter_chunked(maximum_bytes + 1):
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > maximum_bytes:
                        break
                status = response.status
        except (ClientError, TimeoutError) as err:
            raise CannotConnectError from err
        if size > maximum_bytes:
            raise InvalidResponseError
        return status, await _async_join(chunks, size)

    async def async_get_health(self) -> PanelHealth:
        """Fetch and parse the bounded health response."""
        self.health_peer = None
        url = self.health_url
        revision = self.address_revision
        peer: tuple[str, str] | None = None

        def remember_peer(ip: str) -> None:
            nonlocal peer
            peer = (str(url), ip)

        body = await self._async_get_bounded(
            url, MAX_HEALTH_RESPONSE_BYTES, on_peer=remember_peer
        )
        try:
            health = parse_health_response(body.decode("utf-8"))
            if self.address_revision == revision:
                self.health_peer = peer
            return replace(health, http_peer=peer) if peer is not None else health
        except UnicodeDecodeError as err:
            raise InvalidResponseError from err

    async def async_get_status(
        self, *, home_proof: bool = False, setup_foreground: bool = False
    ) -> PanelStatus:
        """Fetch and parse the bounded, privacy-safe status response.

        ``setup_foreground`` lets a fresh panel prove its setup screen is in
        front instead of owning HOME; the app honours it only before setup.
        """

        body = await self._async_get_bounded(
            self.status_url.with_query(home_proof_query(setup_foreground))
            if home_proof
            else self.status_url,
            MAX_STATUS_RESPONSE_BYTES,
        )
        try:
            return parse_status_response(body.decode("utf-8"))
        except UnicodeDecodeError as err:
            raise InvalidResponseError from err

    async def async_get_panel_install_status(self) -> PanelInstallStatus:
        """Read fixed operation progress while an accepted update restarts the panel."""
        body = await self._async_get_bounded(
            self.install_status_url, MAX_INSTALL_RESPONSE_BYTES
        )
        return parse_panel_install_status(body)

    async def async_get_display(self) -> dict[str, Any]:
        """Read the panel's display geometry and its profile's sizing advice."""
        body = await self._async_get_bounded(
            self.address.base_url.with_path(DISPLAY_PATH), _MAX_DISPLAY_BYTES
        )
        return _load_json_object(body)

    async def async_get_webview(self) -> dict[str, Any]:
        """Read the optional panel-owned provider transaction without mutation."""
        body = await self._async_get_bounded(
            self.address.base_url.with_path("/api/v1/webview"), 16_384
        )
        return _load_json_object(body)

    async def async_install_webview(
        self, request_id: str, artifact_sha256: str
    ) -> dict[str, Any]:
        """Request one core-pinned provider; the panel owns durable execution."""
        status, body = await self._async_post_bounded(
            self.address.base_url.with_path("/api/v1/webview"),
            {"request_id": request_id, "artifact_sha256": artifact_sha256},
            16_384,
        )
        if status not in (200, 202, 409):
            raise InvalidResponseError
        return _load_json_object(body)

    async def async_ack_webview_ownership(
        self, revision: int, panel_id: str
    ) -> dict[str, Any]:
        """Acknowledge a mirrored WebView rollback ownership revision."""
        status, body = await self._async_post_bounded(
            self.address.base_url.with_path("/api/v1/webview/ownership-ack"),
            {"revision": str(revision), "panel_id": panel_id},
            16_384,
        )
        if status not in (200, 409):
            raise InvalidResponseError
        return _load_json_object(body)

    async def async_get_setup_complete(self) -> bool:
        """Whether the panel's own setup wizard reports itself finished."""
        return (await self.async_get_setup_state()).complete

    async def async_get_readd_setup_complete(self, proof: str) -> bool:
        """Read setup completion with the grant from the panel's new sign-in."""
        body = await self._async_get_bounded(
            self.address.base_url.with_path(SETUP_PATH),
            _MAX_SETUP_BYTES,
            readd_setup_proof=proof,
        )
        document = _load_json_object(body)
        return document.keys() == {"complete"} and document["complete"] is True

    async def async_get_configured_ha_url(self) -> str | None:
        """Read the saved server only when the panel reports a configured account."""
        url = self.address.base_url.with_path(CONFIG_PATH).with_query(
            _SAVED_ACCOUNT_QUERY
        )
        body = await self._async_get_bounded(url, _MAX_SETUP_BYTES)
        document = _load_json_object(body)
        auth = document.get("ha_auth")
        settings = document.get("settings")
        if not isinstance(auth, dict) or auth.get("configured") is not True:
            return None
        if not isinstance(settings, dict):
            return None
        value = settings.get("ha_url")
        return value if isinstance(value, str) else None

    async def async_get_setup_state(self) -> PanelSetupState:
        """Read the panel's setup state, including whether it accepts a handover."""
        body = await self._async_get_bounded(
            self.address.base_url.with_path(SETUP_PATH), _MAX_SETUP_BYTES
        )
        document = _load_json_object(body)
        complete = document.get("complete")
        if not isinstance(complete, bool):
            raise InvalidResponseError
        needs_user = document.get("needs_user", not complete)
        if not isinstance(needs_user, bool):
            raise InvalidResponseError
        steps = document.get("steps")
        awaits_web_viewer = complete and any(
            isinstance(step, dict)
            and step.get("stage") == "render_proof"
            and step.get("detail") == "webview_too_old"
            for step in (steps if isinstance(steps, list) else ())
        )
        # A panel older than the release that accepts a handover has no `handover`
        # object at all, and that absence IS the version gate: its config admission
        # refuses an unknown key, atomically, so posting the handover to it would
        # not merely fail to hand over — it would reject the whole request. Absence
        # therefore reads as "not supported" rather than as a malformed response.
        handover = document.get("handover")
        if not isinstance(handover, dict):
            return PanelSetupState(
                complete=complete,
                awaits_web_viewer=awaits_web_viewer,
                needs_user=needs_user,
                accepts_handover=False,
            )
        return PanelSetupState(
            complete=complete,
            awaits_web_viewer=awaits_web_viewer,
            needs_user=needs_user,
            accepts_handover=handover.get("supported") is True,
            accepts_alternates=handover.get("supported") is True
            and handover.get("alternates") is True,
            handover_url=_optional_string(handover.get("url")),
            handover_reason=_optional_string(handover.get("reason")),
        )

    async def async_hand_over_ha_url(
        self,
        ha_url: str | None,
        alternates: list[str] | None = None,
        *,
        certificates: str | None = None,
    ) -> None:
        """Tell the panel Home Assistant set it up, and where Home Assistant is.

        The panel decides whether the address answers from its own network; this
        only delivers it. A refusal to accept the address is not reported here,
        because it is not a delivery failure: the panel stores what it was given
        either way and reports the verdict on its setup state.

        With no address the marker still goes alone, so the panel's wizard skips
        the steps Home Assistant answers and asks only for the address. The
        address key is omitted rather than sent empty, because the panel stores
        whatever value it is handed.
        """

        form = {"ha_setup_handover": "true"}
        if ha_url is not None:
            form["ha_url_handover"] = ha_url
        # Only sent with a primary address and only to a panel that advertised
        # it: the panel tries them all and keeps the first that answers.
        if ha_url is not None and alternates:
            form["ha_url_handover_alternates"] = " ".join(alternates)
        if certificates is not None:
            # In the same POST, so the panel's probe of an HTTPS address can
            # already trust the certificate this Home Assistant serves. The
            # only LAN write a panel takes it in; a configured panel leaves it
            # out and says so, which is not a failure.
            form[SETTING_HA_TRUSTED_CERTIFICATES] = certificates
        status, _ = await self._async_post_bounded(
            self.address.base_url.with_path(CONFIG_PATH),
            form,
            _MAX_SETUP_BYTES,
            _HANDOVER_TIMEOUT_SECONDS,
        )
        if status == 200 or status == 202:
            return
        raise CannotConnectError

    async def async_set_voice_wake_words(self, wake_word_ids: list[str]) -> None:
        """Write the panel's active wake words through its own settings store.

        The panel validates them as it validates its Configure page, then
        reports the result on its session.
        """
        status, _ = await self._async_post_bounded(
            self.address.base_url.with_path(CONFIG_PATH),
            {"voice_wake_words": json.dumps(wake_word_ids)},
            _MAX_SETUP_BYTES,
        )
        if status != 200:
            raise CannotConnectError

    @property
    def setup_url(self) -> str:
        """The panel's own setup wizard."""
        return str(self.address.base_url.with_path("/setup"))

    async def async_backup_panel(self) -> bytes:
        """Take the panel's own settings backup before it is changed."""
        status, body = await self._async_post_bounded(
            self.address.base_url.with_path(BACKUP_PATH),
            {"allow_plaintext": "1", "include_companion": "false"},
            MAX_BACKUP_BYTES,
            BACKUP_TIMEOUT_SECONDS,
        )
        if status == 200 and body:
            return body
        if status == 202:
            parse_update_approval_response(body)
        if status == 409:
            raise UpdateBusyError
        if 400 <= status < 500:
            raise UpdateRejectedError
        raise CannotConnectError

    async def async_hand_back_home(self) -> str:
        """Give HOME back to another launcher; return the launcher's package.

        Only a readback the panel confirmed counts: a success that does not
        name the launcher now holding HOME is a refusal, because removing the
        app after it would leave the panel with no home screen.
        """
        status, body = await self._async_post_bounded(
            self.address.base_url.with_path(HAND_BACK_HOME_PATH),
            {},
            MAX_INSTALL_RESPONSE_BYTES,
        )
        if status == 202:
            parse_update_approval_response(body)
        if status in (404, 405):
            raise HandBackRefusedError("unsupported")
        if status == 409:
            refusal = _load_json_object(body)
            raise HandBackRefusedError.from_refusal(
                refusal.get("error"), refusal.get("original_home")
            )
        if status != 200:
            raise UpdateRejectedError if 400 <= status < 500 else CannotConnectError
        return handed_back_launcher(_load_json_object(body))

    async def async_stage_apk(self, apk: bytes) -> StagedApk:
        """Upload app bytes for the panel to inspect before anything installs."""
        url = self.address.base_url.with_path(APK_STAGE_PATH)
        status, body = await self._async_post_bounded(
            url,
            apk,
            MAX_INSTALL_RESPONSE_BYTES,
            APK_STAGE_TIMEOUT_SECONDS,
        )
        if status == 200:
            return parse_staged_apk(body)
        if status == 403:
            raise UploadDisabledError
        if status == 503:
            # No root to install with.
            raise StagingUnavailableError
        if status == 409:
            raise UpdateBusyError
        # Any other 4xx, and "no space" (507), are the panel saying no; so is
        # a server error that names a staging failure.
        code = _body_code(body, "error")
        if (
            400 <= status < 500
            or status == 507
            or (status >= 500 and code in _STAGING_REFUSALS)
        ):
            raise staging_refusal(code)
        raise CannotConnectError

    async def async_commit_apk(self, token: str) -> str | None:
        """Install the inspected upload and return its operation ID when available."""
        status, body = await self._async_post_bounded(
            self.address.base_url.with_path(APK_COMMIT_PATH),
            {"token": token},
            MAX_INSTALL_RESPONSE_BYTES,
        )
        if status == 200:
            return parse_update_start_response(body)
        if status == 202:
            parse_update_approval_response(body, unrecognized=InvalidResponseError)
        if status == 403:
            raise UploadDisabledError
        if 400 <= status < 500:
            raise staging_refusal(_body_code(body, "status"))
        raise CannotConnectError

    async def async_discard_apk(self, token: str) -> None:
        """Delete a staged upload that must not be installed."""
        await self._async_post_bounded(
            self.address.base_url.with_path(APK_DISCARD_PATH),
            {"token": token},
            MAX_INSTALL_RESPONSE_BYTES,
        )
