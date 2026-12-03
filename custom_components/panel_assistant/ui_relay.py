"""The sidebar's relay: a panel's own interface, carried over its session.

The sidebar frames a panel's pages without Home Assistant ever opening a
connection to the panel. The frame's page sends each request to the sidebar,
which calls ``panel_assistant/ui``; Panel Assistant sends it to the panel as a
``manage`` or ``command`` event on the panel's session, naming the
administrator and the browser connection it came from, and answers with the
panel's reply. A subscription's updates arrive as ``panel_assistant/ui_update``
and go to the one browser subscription that asked for them.

Bytes too large for a frame move as blobs: the panel uploads an answer's bytes
to Panel Assistant, which hands the browser a one-use ``blob/<id>`` under the
embed view, and a browser's upload is handed to the panel the same way in the
other direction.

The page bundle (the panel's scripts, styles and icons) is fetched from the
panel once per build and kept in memory while a loaded panel reports that
build, so two panels on two builds are each shown their own.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import mimetypes
import re
import secrets
import time
import zipfile
from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .blob import BLOB_PATH, async_get_blobs
from .const import DOMAIN
from .entity_filter_runtime import async_get_filter_runtime
from .transport_protocol import (
    CAPABILITY_UI_BUNDLE,
    CAPABILITY_UI_SUBSCRIBE,
    ERR_INVALID_VALUE,
    ERR_PANEL_UNAVAILABLE,
    ERR_SESSION_UNKNOWN,
    OUTCOME_APPLIED,
    OUTCOME_FAILED,
    OUTCOME_REFUSED,
    UI_UPDATE_SCHEMA,
    WAKE_CLIP_ID,
    _strict_int,
)
from .transport_sessions import (
    CommandOutcome,
    PanelSession,
    async_deliver,
    async_get_sessions,
    writes_catalog,
)
from .wake_clips import (
    DOWNLOAD_LINK,
    DOWNLOAD_URL,
    MAX_CLIPS_PER_PANEL,
    MAX_LIST_PAGE,
    async_get_wake_clips,
)
from .wake_words import OP_RELAYED_IMPORT, async_get_shared_wake_words

if TYPE_CHECKING:
    from .profile_library import CatalogMutation, ProfileLibrary

_LOGGER = logging.getLogger(__name__)

DATA_BUNDLES: Final = "ui_bundles"
ERR_NOT_FOUND: Final = "not_found"
ERR_NOT_LOADED: Final = "not_loaded"

OP_SUBSCRIBE: Final = "subscribe"
OP_UNSUBSCRIBE: Final = "unsubscribe"
OP_BLOB_UPLOAD: Final = "blob.upload"
OP_BUNDLE: Final = "bundle"

DEFAULT_DEADLINE_MS: Final = 10_000
MAX_DEADLINE_MS: Final = 120_000
# How long past its deadline an answer may take to arrive.
ANSWER_GRACE_SECONDS: Final = 5.0
# A bundle fetch that failed is not asked again for this long, so a frame's many
# file requests cannot each start a fresh upload from a panel that is too slow.
BUNDLE_RETRY_SECONDS: Final = 30.0
# The panel's approval window. The session also retains the request's response
# budget for expiry polling, approved work and final delivery.
APPROVAL_SECONDS: Final = 600.0
# The most a browser may upload for a panel: the panel's own app upload limit.
MAX_BROWSER_UPLOAD: Final = 256 * 1024 * 1024
MAX_PROFILE_RESPONSE_BYTES: Final = 8 * 1024 * 1024
MAX_PROFILE_YAML_BYTES: Final = 128 * 1024
# A bundle's zip, and everything inside it once expanded.
MAX_BUNDLE_BYTES: Final = 64 * 1024 * 1024
MAX_BUNDLE_FILES: Final = 4096

_OP = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_PROFILE_IMPORTS: Final = frozenset({"profiles.import", "profiles.save"})
_PROFILE_CAS_MUTATIONS: Final = frozenset(
    {
        "profiles.select",
        "profiles.activate",
        "profiles.rollback",
        "profiles.delete",
    }
)
_MANAGED_ACTIVATION_REFUSALS: Final = (
    "activation-device-mismatch",
    "activation-touchscreen-grab-forbidden",
)
_PROFILE_STATUS_REPLIES: Final = (
    _PROFILE_IMPORTS
    | _PROFILE_CAS_MUTATIONS
    | {"profiles.managed_status", "profiles.managed_apply"}
)
_COMMAND_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CHANNEL = re.compile(r"[a-z][a-z0-9_]{0,47}")
# A blob the browser holds: the base-relative path the embed view serves.
BROWSER_BLOB: Final = re.compile(r"blob/([A-Za-z0-9_-]{43})")
_MEDIA_TYPE = re.compile(
    r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}"
)
_CONTENT_TYPES: Final = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
_CONNECTION_KEY: Final = (DOMAIN, "ui")


def _matching(pattern: re.Pattern[str]) -> Callable[[Any], str]:
    def validate(value: Any) -> str:
        if type(value) is not str or pattern.fullmatch(value) is None:
            raise vol.Invalid("invalid format")
        return value

    return validate


def _request_consistent(request: dict[str, Any]) -> dict[str, Any]:
    if ("op" in request) != (request["kind"] == "manage") or ("channel" in request) != (
        request["kind"] == "command"
    ):
        raise vol.Invalid("a manage request names an op, a command a channel")
    return request


# A page never sets its origin: anything it sent is dropped here and replaced.
REQUEST_SCHEMA: Final = vol.All(
    vol.Schema(
        {
            vol.Required("kind"): vol.In(("manage", "command")),
            vol.Required("command_id"): _matching(_COMMAND_ID),
            vol.Optional("op"): _matching(_OP),
            vol.Optional("args", default=dict): dict,
            vol.Optional("channel"): _matching(_CHANNEL),
            vol.Optional("value"): object,
            vol.Optional("deadline_ms", default=DEFAULT_DEADLINE_MS): _strict_int(
                1, MAX_DEADLINE_MS
            ),
        },
        extra=vol.REMOVE_EXTRA,
    ),
    _request_consistent,
)


def media_type(value: Any) -> str:
    """Return a content type safe to send as a header, else bytes.

    Parameters such as a charset are dropped: the type before them is kept.
    """
    kind = value.split(";", 1)[0].strip().lower() if isinstance(value, str) else ""
    return kind if _MEDIA_TYPE.fullmatch(kind) else "application/octet-stream"


def content_type(path: str) -> str:
    """Return the content type a bundle file is served with."""
    suffix = PurePosixPath(path).suffix.lower()
    return (
        _CONTENT_TYPES.get(suffix)
        or mimetypes.guess_type(path)[0]
        or "application/octet-stream"
    )


# ---------------------------------------------------------------------------
# One request on the panel's session.


def live_ui_session(hass: HomeAssistant, entry_id: str) -> PanelSession | None:
    """Return the entry's live session when it can serve the sidebar."""
    session = async_get_sessions(hass).get(entry_id)
    if session is None or CAPABILITY_UI_BUNDLE not in session.capabilities:
        return None
    return session


async def async_manage(
    hass: HomeAssistant,
    session: PanelSession,
    op: str,
    args: dict[str, Any],
    origin: dict[str, str] | None,
    deadline_ms: int = DEFAULT_DEADLINE_MS,
    command_id: str | None = None,
    lent: tuple[str, ...] = (),
    *,
    authorize: Callable[[], Awaitable[bool]] | None = None,
    before_dispatch: Callable[[], Awaitable[None]] | None = None,
) -> tuple[CommandOutcome, bytes | None]:
    """Order filtering mode changes before the existing relayed request."""
    mode = args.get("dashboard_entity_learning")
    enabled: bool | None = None
    if type(mode) is bool:
        enabled = mode
    elif type(mode) is int and mode in (0, 1):
        enabled = mode == 1
    elif isinstance(mode, str):
        normalized = mode.strip().lower()
        if normalized in {"true", "1", "on", "yes"}:
            enabled = True
        elif normalized in {"false", "0", "off", "no"}:
            enabled = False
    owner = async_get_filter_runtime(hass)
    if (
        op == "settings"
        and enabled is not None
        and origin is not None
        and authorize is not None
        and owner is not None
    ):
        sent = False

        async def send(
            settled: asyncio.Future[CommandOutcome | None],
        ) -> tuple[CommandOutcome, bytes | None]:
            nonlocal sent
            sent = True
            try:
                return await _async_manage(
                    hass,
                    session,
                    op,
                    args,
                    origin,
                    deadline_ms,
                    command_id,
                    lent,
                    settled=settled,
                )
            except HomeAssistantError:
                raise
            except Exception:
                if not settled.done():
                    settled.set_result(None)
                raise

        try:
            result = await owner.async_settings(
                session, enabled, authorize=authorize, send=send
            )
        except BaseException:
            if not sent:
                for held in lent:
                    async_get_blobs(hass).discard(held)
            raise
        if result is not None:
            if not sent:
                for held in lent:
                    async_get_blobs(hass).discard(held)
            return result
    return await _async_manage(
        hass,
        session,
        op,
        args,
        origin,
        deadline_ms,
        command_id,
        lent,
        before_dispatch=before_dispatch,
    )


def _profile_refusal_unchanged(
    op: str,
    expected: Any,
    outcome: CommandOutcome,
    result: dict[str, Any],
    minimum_revision: int,
) -> bool:
    """Recognize native refusals with evidence that the catalogue did not change."""
    if (
        outcome.outcome != OUTCOME_REFUSED
        or not (
            outcome.status in (409, 422)
            or (outcome.status is None and outcome.code == OUTCOME_FAILED)
        )
        or result.get("ok") is not False
        or result.get("error") != "profile-mutation-rejected"
    ):
        return False
    revision = result.get("catalog_revision")
    status = result.get("status")
    issues = result.get("issues")
    if (
        type(revision) is not int
        or revision < 0
        or not isinstance(status, dict)
        or type(status.get("catalog_revision")) is not int
        or status["catalog_revision"] != revision
        or not isinstance(issues, list)
        or not all(
            isinstance(issue, dict)
            and issue.get("severity") in ("info", "warning", "error")
            and isinstance(issue.get("path"), str)
            and issue["path"].strip()
            and isinstance(issue.get("message"), str)
            and issue["message"].strip()
            for issue in issues
        )
        or not any(issue["severity"] == "error" for issue in issues)
    ):
        return False

    # Native plain mutations advance the revision before changing the
    # catalogue, or atomically with selection. Keep ambiguous storage
    # failures fenced even if their returned status has not advanced.
    if any(
        issue.get("presentation_code")
        in (
            "catalog-reservation-failed",
            "profile-delete-failed",
            "profile-store-failed",
            "selection-persist-failed",
        )
        for issue in issues
    ):
        return False
    if op in _PROFILE_CAS_MUTATIONS and type(expected) is int:
        return revision == expected or any(
            issue.get("severity") == "error"
            and issue.get("path") == "catalog_revision"
            and issue.get("presentation_code") == "catalog-stale"
            for issue in issues
        )
    return op in _PROFILE_IMPORTS and revision < minimum_revision


def _managed_profile_unchanged(args: dict[str, Any], result: dict[str, Any]) -> bool:
    """Recognize exact managed receipts that prove no catalogue advance."""
    expected = args.get("expected_catalog_revision")
    status = result.get("status")
    receipt = result.get("receipt")
    if (
        type(expected) is not int
        or expected < 0
        or not isinstance(status, dict)
        or type(status.get("catalog_revision")) is not int
        or status["catalog_revision"] != expected
        or not isinstance(receipt, dict)
        or type(receipt.get("sequence")) is not int
        or any(
            field not in args or receipt.get(field) != args[field]
            for field in ("assignment_id", "intent_id", "sequence")
        )
        or "ref" not in receipt
    ):
        return False

    ref = receipt["ref"]
    if ref is not None:
        from .profile_migration import _ref

        try:
            _, revision = _ref(ref)
            body = args.get("body")
            if (
                not isinstance(body, str)
                or hashlib.sha256(body.encode()).hexdigest() != revision
            ):
                return False
        except ValueError:
            return False

    ok = result.get("ok")
    state = receipt.get("state")
    error = receipt.get("error")
    if ok is False and state == "rejected" and result.get("error") == error:
        if error == "profile-incompatible":
            return True
        if ref is not None and error in _MANAGED_ACTIVATION_REFUSALS:
            return True

    activation = status.get("activation")
    active = status.get("active")
    selection = status.get("selection")
    if (
        ref is None
        or result.get("error") is not None
        or not isinstance(activation, dict)
        or activation.get("state") not in ("active", "rolled_back")
        or not isinstance(active, dict)
        or active.get("ref") != ref
        or not isinstance(selection, dict)
        or selection.get("mode") != "pinned"
        or selection.get("ref") != ref
    ):
        return False

    # An already pinned revision needs no restart, whether or not it is healthy.
    if ok is True:
        return state == "applied" and error is None and activation["state"] == "active"
    return ok is False and state == "rejected" and error == "profile-not-healthy"


async def _async_record_profile_reply(
    library: ProfileLibrary,
    session: PanelSession,
    op: str,
    args: dict[str, Any],
    outcome: CommandOutcome,
    data: bytes | None,
    *,
    inventory_epoch: int | None,
    mutation: CatalogMutation | None,
    read_preparation: int | None,
) -> None:
    """Keep exact deletion evidence from the authenticated native reply."""
    if (
        mutation is not None
        and outcome.outcome == OUTCOME_REFUSED
        and outcome.result is None
        and data is None
        and (
            (
                outcome.code in ("approval_denied", "approval_timeout")
                and outcome.status in (None, 400)
            )
            or (
                op == "profiles.managed_apply"
                and outcome.code == "expired"
                and outcome.status is None
            )
        )
    ):
        # The native approval or dispatch gate ended this attempt before it ran.
        try:
            await library.async_cancel_catalog_mutation(session, mutation)
        except HomeAssistantError, OSError:
            _LOGGER.debug("Could not clear the refused profile request", exc_info=True)
        return
    applied = outcome.outcome == OUTCOME_APPLIED and (
        outcome.status is None or 200 <= outcome.status < 300
    )
    result = outcome.result
    if op == "profiles.revision":
        if not applied:
            return
        if data is None and isinstance(result, str):
            try:
                data = result.encode()
            except UnicodeError:
                return
        revision = args.get("revision")
        if (
            data
            and len(data) <= MAX_PROFILE_YAML_BYTES
            and hashlib.sha256(data).hexdigest() == revision
        ):
            await library.async_record_catalog(
                session,
                {},
                allow_release=False,
                references=({"id": args.get("id"), "revision": revision},),
                read_preparation=read_preparation,
            )
        return
    if not applied and (
        op == "profiles"
        or (
            outcome.outcome != OUTCOME_REFUSED
            and (outcome.status is None or not 400 <= outcome.status < 600)
        )
    ):
        return
    if data is not None:
        try:
            if len(data) > MAX_PROFILE_RESPONSE_BYTES:
                raise ValueError("Profile response exceeds 8 MiB.")
            result = json.loads(data)
        except (ValueError, RecursionError) as err:
            if op == "profiles":
                raise HomeAssistantError(
                    "The panel returned an invalid profile response."
                ) from err
            return
    if not isinstance(result, dict):
        return
    if op == "profiles":
        catalog = result
        profiles = result.get("profiles")
        if args.get("include_matched_rule") == "1" and isinstance(profiles, list):
            # Match explanations are for display. Keep the same byte budget and
            # inventory evidence as a default catalogue when checking custody.
            catalog = {
                **result,
                "profiles": [
                    {key: value for key, value in row.items() if key != "matched_rule"}
                    if isinstance(row, dict) and "matched_rule" in row
                    else row
                    for row in profiles
                ],
            }
        if not await library.async_record_catalog(
            session,
            catalog,
            inventory_epoch=inventory_epoch,
            read_preparation=read_preparation,
        ):
            raise HomeAssistantError("The panel catalogue changed. Refresh and retry.")
        return
    status = result.get("status")
    catalogue = {"catalog_revision": result.get("catalog_revision")}
    if isinstance(status, dict):
        catalogue.update(status)
    references: tuple[Any, ...] = ()
    if applied and result.get("ok") is True:
        if op in _PROFILE_IMPORTS:
            references = (result.get("imported_ref"),)
        elif op in {"profiles.select", "profiles.activate"}:
            references = (result.get("ref"),)
    unchanged_mutation = None
    if mutation is not None:
        revision = catalogue["catalog_revision"]
        applied_unchanged = (
            applied
            and result.get("ok") is True
            and result.get("restart_required") is False
            and (
                (
                    op in _PROFILE_CAS_MUTATIONS
                    and result.get("presentation_code") == "profile-selection-unchanged"
                )
                or (
                    op in _PROFILE_IMPORTS
                    and result.get("presentation_code") == "profile-imported"
                    and type(revision) is int
                    and revision < mutation.minimum_revision
                )
            )
        )
        managed_unchanged = (
            op == "profiles.managed_apply"
            and applied
            and _managed_profile_unchanged(args, result)
        )
        if managed_unchanged and result.get("error") in _MANAGED_ACTIVATION_REFUSALS:
            # Runtime activation checks only run for a compatible imported revision.
            references = (result["receipt"]["ref"],)
        if (
            applied_unchanged
            or managed_unchanged
            or _profile_refusal_unchanged(
                op,
                args.get("expected_catalog_revision"),
                outcome,
                result,
                mutation.minimum_revision,
            )
        ):
            unchanged_mutation = mutation
    await library.async_record_catalog(
        session,
        catalogue,
        allow_release=False,
        references=references,
        unchanged_mutation=unchanged_mutation,
        read_preparation=read_preparation,
    )


async def _async_manage(
    hass: HomeAssistant,
    session: PanelSession,
    op: str,
    args: dict[str, Any],
    origin: dict[str, str] | None,
    deadline_ms: int,
    command_id: str | None,
    lent: tuple[str, ...],
    *,
    settled: asyncio.Future[CommandOutcome | None] | None = None,
    before_dispatch: Callable[[], Awaitable[None]] | None = None,
) -> tuple[CommandOutcome, bytes | None]:
    """Ask one ``manage`` request with a fresh upload slot, and return its answer.

    An answer the panel moved as a blob comes back with its bytes. The slot,
    and any download ``lent`` to the panel for the request, are discarded once
    the panel has answered or never can: a wait that ends first leaves them for
    a panel still moving the bytes. A relayed request (one with an origin) is
    waited for through the panel's approval window. Profile reply evidence is
    recorded even if the browser stops waiting.
    """
    blobs = async_get_blobs(hass)
    if async_get_sessions(hass).get(session.entry_id) is not session:
        if settled is not None and not settled.done():
            settled.set_result(None)
        for held in lent:
            blobs.discard(held)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=ERR_PANEL_UNAVAILABLE
        )
    library: ProfileLibrary | None = None
    if op in {"profiles", "profiles.revision"} or op in _PROFILE_STATUS_REPLIES:
        from .profile_library import DATA_PROFILES

        library = hass.data.get(DOMAIN, {}).get(DATA_PROFILES)
    token, received = blobs.upload(session.entry_id)
    if command_id is None:
        command_id = secrets.token_urlsafe(24)
    mutation = library is not None and writes_catalog(op)
    admitted = False
    dispatched = False
    inventory_epoch: int | None = None
    prepared_mutation: CatalogMutation | None = None
    read_preparation: int | None = None
    reply: tuple[CommandOutcome, bytes | None] | None = None
    recorded: asyncio.Task[HomeAssistantError | None] | None = None

    def finish_request() -> None:
        nonlocal admitted
        if admitted and library is not None:
            admitted = False
            library.end_catalog_request(
                session,
                mutation=mutation,
                mutation_epoch=inventory_epoch,
                read_preparation=read_preparation,
            )

    def release() -> None:
        nonlocal recorded
        for held in (token, *lent):
            blobs.discard(held)
        if settled is not None and not settled.done():
            settled.set_result(None)
        if recorded is not None:
            return
        if dispatched and library is not None and read_preparation is not None:
            # No authenticated outcome arrived before the read's final cleanup.
            recorded = hass.async_create_task(record(library, None, None))
        else:
            finish_request()

    def response(outcome: CommandOutcome) -> tuple[CommandOutcome, bytes | None]:
        result = outcome.result
        reference = result.get("blob") if isinstance(result, dict) else None
        if not isinstance(reference, dict):
            return outcome, None
        url = reference.get("url")
        if (
            not isinstance(url, str)
            or not url.endswith(BLOB_PATH + token)
            or not received.done()
            or received.cancelled()
            or received.exception() is not None
        ):
            return CommandOutcome(OUTCOME_FAILED, OUTCOME_FAILED), None
        return outcome, received.result()

    async def record(
        library: ProfileLibrary, outcome: CommandOutcome | None, data: bytes | None
    ) -> HomeAssistantError | None:
        try:
            if outcome is not None:
                await _async_record_profile_reply(
                    library,
                    session,
                    op,
                    args,
                    outcome,
                    data,
                    inventory_epoch=inventory_epoch,
                    mutation=prepared_mutation,
                    read_preparation=read_preparation,
                )
            if read_preparation is not None:
                await library.async_finish_catalog_read(session, read_preparation)
        except HomeAssistantError as err:
            # The browser may have gone away before the final outcome arrived.
            return err
        finally:
            finish_request()
        return None

    def outcome_received(outcome: CommandOutcome) -> None:
        nonlocal reply, recorded
        if settled is not None and not settled.done():
            settled.set_result(outcome)
        if admitted and library is not None:
            # Capture blob bytes before a late result releases its upload slot.
            reply = response(outcome)
            recorded = hass.async_create_task(record(library, *reply))

    fields: dict[str, Any] = {"op": op, "args": {**args, "blob_token": token}}
    if origin is not None:
        fields["origin"] = origin
    try:
        if library is not None:
            inventory_epoch = library.begin_catalog_request(session, mutation=mutation)
            admitted = True
            if mutation:
                assert inventory_epoch is not None
                expected = (
                    None
                    if op in _PROFILE_IMPORTS
                    else args.get("expected_catalog_revision")
                )
                prepared_mutation = await library.async_prepare_catalog_mutation(
                    session,
                    expected_catalog_revision=expected,
                    mutation_epoch=inventory_epoch,
                )
            else:
                read_preparation = await library.async_prepare_catalog_read(session)
        if before_dispatch is not None:
            await before_dispatch()
        if (library is not None or before_dispatch is not None) and (
            async_get_sessions(hass).get(session.entry_id) is not session
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=ERR_PANEL_UNAVAILABLE,
            )
        dispatched = True
        outcome = await async_deliver(
            hass,
            session,
            f"manage:{op}",
            fields,
            deadline_ms / 1000 + ANSWER_GRACE_SECONDS,
            kind="manage",
            command_id=command_id,
            deadline_ms=deadline_ms,
            approval_seconds=APPROVAL_SECONDS if origin is not None else 0,
            on_settled=release,
            on_outcome=outcome_received,
        )
        if recorded is None:
            return response(outcome)
    finally:
        try:
            if not dispatched and library is not None:
                if prepared_mutation is not None:
                    await library.async_cancel_catalog_mutation(
                        session, prepared_mutation
                    )
                if read_preparation is not None:
                    await library.async_finish_catalog_read(session, read_preparation)
        except HomeAssistantError:
            _LOGGER.debug("Could not clear the unsent profile request", exc_info=True)
        finally:
            # A command still kept for its late answer releases them then.
            if command_id not in session.late:
                release()
    if error := await asyncio.shield(recorded):
        raise error
    assert reply is not None
    return reply


def _frame(command_id: str, outcome: CommandOutcome) -> dict[str, Any]:
    """Return a panel's answer as the page reads it, under the page's own ID."""
    frame: dict[str, Any] = {"command_id": command_id, "outcome": outcome.outcome}
    for key, value in (
        ("code", outcome.code),
        ("result", outcome.result),
        ("status", outcome.status),
        ("headers", outcome.headers),
    ):
        if value is not None:
            frame[key] = value
    return frame


def _refused(command_id: str, **result: Any) -> dict[str, Any]:
    return {
        "command_id": command_id,
        "outcome": OUTCOME_REFUSED,
        "code": ERR_INVALID_VALUE,
        **({"result": result} if result else {}),
    }


# ---------------------------------------------------------------------------
# The browser side: ``panel_assistant/ui``.


class _ConnectionRelay:
    """One browser connection's relay ID, and its requests still in flight.

    Kept among the connection's subscriptions, which Core calls when the
    connection closes: a request the browser can no longer receive stops
    waiting then.
    """

    def __init__(self) -> None:
        self.id = secrets.token_urlsafe(16)
        self.tasks: set[asyncio.Task[Any]] = set()
        self.closed = False

    def __call__(self) -> None:
        self.closed = True
        for task in self.tasks:
            task.cancel()


def _connection_relay(connection: ActiveConnection) -> _ConnectionRelay:
    relay = connection.subscriptions.get(_CONNECTION_KEY)
    if not isinstance(relay, _ConnectionRelay):
        relay = connection.subscriptions[_CONNECTION_KEY] = _ConnectionRelay()
    return relay


def _browser_authorizer(
    hass: HomeAssistant, connection: ActiveConnection, relay: _ConnectionRelay
) -> Callable[[], Awaitable[bool]]:
    async def authorized() -> bool:
        if relay.closed:
            return False
        user = await hass.auth.async_get_user(connection.user.id)
        return (
            not relay.closed and user is not None and user.is_active and user.is_admin
        )

    return authorized


async def async_browser_manage(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    op: str,
    args: dict[str, Any],
    *,
    before_dispatch: Callable[[], Awaitable[None]] | None = None,
    deadline_ms: int | None = None,
) -> tuple[CommandOutcome, bytes | None]:
    """Carry a sidebar operation with its actual administrator and connection."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise HomeAssistantError("No such panel.")
    if entry.state is not ConfigEntryState.LOADED:
        raise HomeAssistantError("The panel is not loaded.")
    session = live_ui_session(hass, entry_id)
    if session is None:
        raise HomeAssistantError("The panel cannot be reached now.")
    relay = _connection_relay(connection)
    task = asyncio.current_task()
    assert task is not None
    relay.tasks.add(task)
    try:
        return await async_manage(
            hass,
            session,
            op,
            args,
            {"user": connection.user.id, "connection": relay.id},
            DEFAULT_DEADLINE_MS if deadline_ms is None else deadline_ms,
            authorize=_browser_authorizer(hass, connection, relay),
            before_dispatch=before_dispatch,
        )
    finally:
        relay.tasks.discard(task)


class _Subscription:
    """One browser subscription relayed to one panel subscription."""

    def __init__(
        self,
        hass: HomeAssistant,
        connection: ActiveConnection,
        msg_id: int,
        browser_id: str,
        session: PanelSession,
        origin: dict[str, str],
        panel_id: str,
    ) -> None:
        self.hass = hass
        self.connection = connection
        self.msg_id = msg_id
        self.browser_id = browser_id
        self.session = session
        self.origin = origin
        self.panel_id = panel_id
        self.applied = False
        self.ended = False
        # Updates that arrived before the answer was forwarded, in order.
        self.held: list[dict[str, Any]] | None = []
        session.ui_relays.setdefault(panel_id, []).append(self)

    def _send(self, event: dict[str, Any]) -> None:
        self.connection.send_message(event_message(self.msg_id, event))

    @callback
    def answered(self, frame: dict[str, Any]) -> None:
        """Forward the subscribe's answer as the first event, then any held."""
        self.applied = frame["outcome"] == OUTCOME_APPLIED
        result = frame.get("result")
        panel_id = result.get("subscription") if isinstance(result, dict) else None
        if self.applied and isinstance(panel_id, str) and panel_id != self.panel_id:
            # The panel shares one subscription per origin and family.
            self._leave()
            self.panel_id = panel_id
            self.session.ui_relays.setdefault(panel_id, []).append(self)
        if self.applied:
            frame = {**frame, "result": {"subscription": self.browser_id}}
        if self.ended:
            self._unsubscribe()
            return
        self._send(frame)
        held, self.held = self.held or [], None
        for update in held:
            self._send(update)
        if not self.applied:
            self.ended = True
            self._leave()
            self.connection.subscriptions.pop(self.msg_id, None)

    @callback
    def update(self, observations: list[dict[str, Any]]) -> None:
        """Forward one ``ui_update`` to this browser subscription only."""
        if self.ended:
            return
        event = {"subscription": self.browser_id, "observations": observations}
        if self.held is not None:
            self.held.append(event)
        else:
            self._send(event)

    @callback
    def session_ended(self) -> None:
        """Tell the browser its subscription ended with the panel's session."""
        if self.ended:
            return
        self.ended = True
        self.connection.subscriptions.pop(self.msg_id, None)
        self._send({"closed": True})

    @callback
    def browser_ended(self) -> None:
        """Unsubscribe from the panel once the browser stops listening."""
        if self.ended:
            return
        self.ended = True
        if self.held is None:
            self._unsubscribe()

    def _leave(self) -> bool:
        """Leave the panel subscription; return whether no relay is left on it."""
        group = self.session.ui_relays.get(self.panel_id, [])
        if self in group:
            group.remove(self)
        if group:
            return False
        self.session.ui_relays.pop(self.panel_id, None)
        return True

    def _unsubscribe(self, *, pending: bool = False) -> None:
        if not self._leave() or not (self.applied or pending):
            return
        session = self.session
        if async_get_sessions(self.hass).get(session.entry_id) is not session:
            return

        async def unsubscribe() -> None:
            try:
                await async_manage(
                    self.hass,
                    session,
                    OP_UNSUBSCRIBE,
                    {"subscription": self.panel_id},
                    self.origin,
                )
            except HomeAssistantError:
                _LOGGER.debug("A relayed subscription ended without its answer")

        self.hass.async_create_background_task(
            unsubscribe(), f"{DOMAIN} relayed unsubscribe"
        )


async def _async_blob_reference(
    hass: HomeAssistant, entry_id: str, user_id: str, data: bytes, reference: Any
) -> dict[str, Any]:
    """Hand the browser a panel's blob, once, under the embed view."""
    reference = reference if isinstance(reference, dict) else {}
    kind = media_type(reference.get("type"))
    token, minted = await async_get_blobs(hass).async_download(
        entry_id, data, kind, user_id
    )
    return {**reference, **minted, "url": f"blob/{token}"}


async def _async_relay(
    hass: HomeAssistant,
    session: PanelSession,
    request: dict[str, Any],
    origin: dict[str, str],
    authorize: Callable[[], Awaitable[bool]],
) -> dict[str, Any]:
    """Send one page request to the panel and return its answer as a frame."""
    command_id = request["command_id"]
    deadline_ms = request["deadline_ms"]
    user_id = origin["user"]
    entry_id = session.entry_id
    blobs = async_get_blobs(hass)
    if request["kind"] == "command":
        outcome = await async_deliver(
            hass,
            session,
            request["channel"],
            {
                "channel": request["channel"],
                "value": request.get("value"),
                "origin": origin,
            },
            deadline_ms / 1000 + ANSWER_GRACE_SECONDS,
            deadline_ms=deadline_ms,
            approval_seconds=APPROVAL_SECONDS,
        )
        return _frame(command_id, outcome)

    args = dict(request["args"])
    sent: str | None = None
    if "blob" in args:
        # Only an upload this browser made for this panel is handed on.
        reference = args["blob"]
        url = reference.get("url") if isinstance(reference, dict) else None
        match = BROWSER_BLOB.fullmatch(url) if isinstance(url, str) else None
        data = blobs.take(match[1], entry_id, user_id) if match else None
        if data is None:
            return _refused(command_id)
        assert isinstance(reference, dict)
        sent, minted = await blobs.async_download(
            entry_id, data, media_type(reference.get("type"))
        )
        args["blob"] = {**reference, "url": minted["url"]}
    outcome, data = await async_manage(
        hass,
        session,
        request["op"],
        args,
        origin,
        deadline_ms,
        lent=() if sent is None else (sent,),
        authorize=authorize,
    )
    if (
        request["op"] == OP_RELAYED_IMPORT
        and outcome.outcome == OUTCOME_APPLIED
        and "model" in args
        and "download" not in args
    ):
        # A wake word imported here goes to every panel (wake_words.py).
        hass.async_create_background_task(
            async_get_shared_wake_words(hass).async_record(
                entry_id, args, outcome.result
            ),
            f"{DOMAIN} share a wake word",
        )
    frame = _frame(command_id, outcome)
    if data is not None:
        assert isinstance(outcome.result, dict)
        frame["result"] = {
            **outcome.result,
            "blob": await _async_blob_reference(
                hass, entry_id, user_id, data, outcome.result["blob"]
            ),
        }
    return frame


_clip_id = _matching(WAKE_CLIP_ID)
# The sidebar's wake clip ops (protocol section 29): answered here, from the
# clips Panel Assistant keeps, and never sent to the panel.
_WAKE_CLIP_ARGS: Final[dict[str, Callable[[Any], Any]]] = {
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


async def _async_wake_clips(
    hass: HomeAssistant,
    connection: ActiveConnection,
    entry_id: str,
    request: dict[str, Any],
) -> dict[str, Any]:
    """Answer one wake clip op as the page reads a panel's answer."""
    op = request["op"]
    try:
        args = _WAKE_CLIP_ARGS[op](request["args"])
    except vol.Invalid:
        return _refused(request["command_id"])
    clips = async_get_wake_clips(hass)
    result: dict[str, Any]
    if op == "voice.wake_clips.list":
        result = await clips.async_list(entry_id, args["offset"], args["limit"])
    elif op == "voice.wake_clips.get":
        if (wav := await clips.async_get(entry_id, args["clip"])) is None:
            return _refused(request["command_id"])
        result = {"clip": args["clip"], "wav": base64.b64encode(wav).decode()}
    elif op == "voice.wake_clips.delete":
        deleted = await clips.async_delete(entry_id, args.get("clips"))
        result = {"deleted": deleted}
    else:
        result = {
            "url": async_sign_path(
                hass,
                DOWNLOAD_URL.format(entry_id=entry_id),
                DOWNLOAD_LINK,
                refresh_token_id=connection.refresh_token_id,
            )
        }
    return {
        "command_id": request["command_id"],
        "outcome": OUTCOME_APPLIED,
        "result": result,
    }


def _blob_upload(
    hass: HomeAssistant, entry_id: str, user_id: str, request: dict[str, Any]
) -> dict[str, Any]:
    """Answer ``blob.upload`` here: where the browser puts the bytes it will name."""
    size = request["args"].get("size")
    if size is not None and (type(size) is not int or size < 0):
        return _refused(request["command_id"])
    limit = MAX_BROWSER_UPLOAD if size is None else size
    if limit > MAX_BROWSER_UPLOAD:
        return _refused(
            request["command_id"], error="too-large", max_size=MAX_BROWSER_UPLOAD
        )
    token, _ = async_get_blobs(hass).upload(entry_id, limit, user_id)
    return {
        "command_id": request["command_id"],
        "outcome": OUTCOME_APPLIED,
        "result": {"url": f"blob/{token}", "max_size": limit},
    }


async def _async_subscribe(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg_id: int,
    session: PanelSession,
    request: dict[str, Any],
    origin: dict[str, str],
) -> None:
    """Relay ``subscribe``; the answer arrives as the subscription's first event."""
    command_id = secrets.token_urlsafe(24)
    subscription = _Subscription(
        hass,
        connection,
        msg_id,
        request["command_id"],
        session,
        origin,
        command_id,
    )
    connection.subscriptions[msg_id] = subscription.browser_ended
    connection.send_result(msg_id)
    try:
        outcome, _ = await async_manage(
            hass,
            session,
            OP_SUBSCRIBE,
            request["args"],
            origin,
            request["deadline_ms"],
            command_id,
        )
    except (HomeAssistantError, asyncio.CancelledError) as err:
        # Subscribe and unsubscribe share one FIFO session. The command ID is
        # the native handle, even when its answer misses our bounded wait.
        # Abandon it now rather than retaining cleanup in the bounded late map.
        subscription._unsubscribe(pending=True)
        if isinstance(err, asyncio.CancelledError):
            subscription.browser_ended()
            raise
        outcome = CommandOutcome(OUTCOME_FAILED, OUTCOME_FAILED)
    subscription.answered(_frame(request["command_id"], outcome))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/ui",
        vol.Required("entry_id"): str,
        vol.Required("request"): REQUEST_SCHEMA,
    }
)
@async_response
async def ws_ui(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Relay one request from a sidebar's frame to its panel."""
    from .profile_library import ProfileConflict

    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], ERR_NOT_FOUND, "No such panel.")
        return
    if entry.state is not ConfigEntryState.LOADED:
        connection.send_error(msg["id"], ERR_NOT_LOADED, "The panel is not loaded.")
        return
    request: dict[str, Any] = msg["request"]
    if request.get("op") in _WAKE_CLIP_ARGS:
        connection.send_result(
            msg["id"],
            await _async_wake_clips(hass, connection, entry.entry_id, request),
        )
        return
    session = live_ui_session(hass, entry.entry_id)
    if session is None or (
        request.get("op") == OP_SUBSCRIBE
        and CAPABILITY_UI_SUBSCRIBE not in session.capabilities
    ):
        connection.send_error(
            msg["id"], ERR_PANEL_UNAVAILABLE, "The panel cannot be reached now."
        )
        return
    relay = _connection_relay(connection)
    origin = {"user": connection.user.id, "connection": relay.id}
    if request.get("op") == OP_BLOB_UPLOAD:
        connection.send_result(
            msg["id"], _blob_upload(hass, entry.entry_id, origin["user"], request)
        )
        return
    if request.get("op") == OP_SUBSCRIBE:
        await _async_subscribe(hass, connection, msg["id"], session, request, origin)
        return
    task = asyncio.current_task()
    assert task is not None
    relay.tasks.add(task)
    try:
        frame = await _async_relay(
            hass,
            session,
            request,
            origin,
            _browser_authorizer(hass, connection, relay),
        )
    except ProfileConflict as err:
        connection.send_error(msg["id"], "profile_conflict", str(err))
        return
    except HomeAssistantError:
        connection.send_error(
            msg["id"], ERR_PANEL_UNAVAILABLE, "The panel did not answer."
        )
        return
    finally:
        relay.tasks.discard(task)
    connection.send_result(msg["id"], frame)


# ---------------------------------------------------------------------------
# The panel side: ``panel_assistant/ui_update``.


@callback
@websocket_command(vol.All(UI_UPDATE_SCHEMA))
def ws_ui_update(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Forward one subscription's update to the browser that subscribed."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None or CAPABILITY_UI_SUBSCRIBE not in session.capabilities:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    for relay in list(session.ui_relays.get(msg["subscription"], ())):
        relay.update(msg["observations"])
    connection.send_result(msg["id"])


# ---------------------------------------------------------------------------
# Page bundles, one per build.


def reported_build(entry: ConfigEntry) -> str | None:
    """Return the build token the entry's panel last reported."""
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    health = getattr(getattr(coordinator, "data", None), "health", None)
    build = getattr(health, "build", None)
    return build if isinstance(build, str) and build else None


def _unzip(data: bytes) -> dict[str, bytes] | None:
    """Return a bundle's files by relative path, or nothing for a bad bundle."""
    files: dict[str, bytes] = {}
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            if len(members) > MAX_BUNDLE_FILES:
                return None
            for info in members:
                parts = PurePosixPath(info.filename).parts
                total += info.file_size
                if (
                    not parts
                    or info.filename.startswith("/")
                    or "\\" in info.filename
                    or any(part in ("", ".", "..") for part in parts)
                    or total > MAX_BUNDLE_BYTES
                ):
                    return None
                files["/".join(parts)] = archive.read(info)
    except zipfile.BadZipFile, ValueError, OSError:
        return None
    return files


class BundleStore:
    """The page bundles of the builds loaded panels report, in memory.

    Keyed by entry and build: a bundle comes from one panel's session and serves
    only that panel, so a session naming another panel's build cannot replace it.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._bundles: dict[tuple[str, str], dict[str, bytes]] = {}
        self._fetching: dict[
            tuple[str, str, str], asyncio.Task[dict[str, bytes] | None]
        ] = {}
        # A page or bundle can name a newer install before health catches up.
        # Keep that page's token across socket reconnects; only a live response
        # may replace it, so delayed answers from retired sessions cannot win.
        self._answered: dict[str, tuple[str | None, str]] = {}
        # When a fetch of a build last failed (monotonic seconds).
        self._failed: dict[tuple[str, str], float] = {}

    def _build(self, entry: ConfigEntry) -> str | None:
        """Return the build whose bundle serves the entry's pages now."""
        reported = reported_build(entry)
        answered = self._answered.get(entry.entry_id)
        if answered is None:
            return reported
        if answered[0] == reported:
            return answered[1]
        # The entry has caught up, or moved on: what it reports is current.
        del self._answered[entry.entry_id]
        return reported

    def observe_build(
        self, entry: ConfigEntry, session: PanelSession, build: str
    ) -> None:
        """Use a live page's install token before its first script or style GET."""
        if live_ui_session(self._hass, entry.entry_id) is session:
            self._answered[entry.entry_id] = (reported_build(entry), build)

    def _prune(self) -> None:
        kept = {
            (entry.entry_id, build)
            for entry in self._hass.config_entries.async_loaded_entries(DOMAIN)
            if (build := self._build(entry)) is not None
        }
        for key in set(self._bundles) - kept:
            del self._bundles[key]

    async def async_file(
        self, entry: ConfigEntry, session: PanelSession, path: str
    ) -> bytes | None:
        """Return one file of the entry's build, fetching its bundle once."""
        reported = reported_build(entry)
        build = self._build(entry)
        if reported is None or build is None:
            return None
        self._prune()
        files = self._bundles.get((entry.entry_id, build))
        if files is None:
            key = (entry.entry_id, build, session.token)
            fetch = self._fetching.get(key)
            failed = self._failed.get((entry.entry_id, build))
            if (
                fetch is None
                and failed is not None
                and time.monotonic() - failed < BUNDLE_RETRY_SECONDS
            ):
                return None
            if fetch is None:
                fetch = self._fetching[key] = self._hass.async_create_task(
                    self._fetch(entry.entry_id, session, build),
                    f"{DOMAIN} fetch page bundle",
                )
                fetch.add_done_callback(lambda _: self._fetching.pop(key, None))
            files = await asyncio.shield(fetch)
        return None if files is None else files.get(path)

    async def _fetch(
        self, entry_id: str, session: PanelSession, build: str
    ) -> dict[str, bytes] | None:
        files = await self._fetch_once(entry_id, session, build)
        if live_ui_session(self._hass, entry_id) is not session:
            return None
        if files is None:
            self._failed[(entry_id, build)] = time.monotonic()
        else:
            self._failed.pop((entry_id, build), None)
        return files

    async def _fetch_once(
        self, entry_id: str, session: PanelSession, build: str
    ) -> dict[str, bytes] | None:
        try:
            # A panel on slow Wi-Fi needs time to upload the bundle once.
            outcome, data = await async_manage(
                self._hass,
                session,
                OP_BUNDLE,
                {"build": build},
                None,
                deadline_ms=MAX_DEADLINE_MS,
            )
        except HomeAssistantError:
            return None
        answered = (
            outcome.result.get("build") if isinstance(outcome.result, dict) else None
        )
        if (
            outcome.outcome != OUTCOME_APPLIED
            or data is None
            or not isinstance(answered, str)
        ):
            return None
        files = await self._hass.async_add_executor_job(_unzip, data)
        if live_ui_session(self._hass, entry_id) is not session:
            return None
        if (
            files is not None
            and (entry := self._hass.config_entries.async_get_entry(entry_id))
            is not None
        ):
            self._bundles[(entry_id, answered)] = files
            self.observe_build(entry, session, answered)
            self._prune()
        return files


@callback
def async_get_bundles(hass: HomeAssistant) -> BundleStore:
    """Return the domain's bundle store."""
    domain_data: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    store: BundleStore = domain_data.setdefault(DATA_BUNDLES, BundleStore(hass))
    return store


@callback
def async_setup_ui_relay(hass: HomeAssistant) -> None:
    """Register the relay's commands once for the domain."""
    websocket_api.async_register_command(hass, ws_ui)
    websocket_api.async_register_command(hass, ws_ui_update)
