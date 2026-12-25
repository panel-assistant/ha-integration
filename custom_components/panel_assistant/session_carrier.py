"""The calls Panel Assistant makes to a panel, carried by the panel's own session.

A panel whose session grants management is asked the same things Panel
Assistant would ask over HTTP, as ``manage`` requests named after the REST paths
they mirror. Large bodies move through the blob view, opened by the panel.
Answers are the HTTP bodies, so the same parsers and the same refusals apply;
only the carrier differs.

The native session is the management route for a panel that negotiated it.
Older panels retain direct HTTP when a call can safely fall back. An unanswered
install commit or HOME hand-back is never repeated, since it may have run.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Final, Protocol, TypeVar

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from . import transport_protocol, transport_sessions
from .blob import BLOB_PATH, async_get_blobs, sha256_hex
from .client import (
    COMMIT_NOT_DISPATCHED,
    HaPaneldClient,
    PanelHealth,
    PanelInstallStatus,
    StagedApk,
    handed_back_launcher,
    parse_health_response,
    parse_panel_install_status,
    parse_staged_apk,
    parse_update_start_response,
    refusal_code,
    staging_refusal,
)
from .client_errors import (
    CannotConnectError,
    HandBackRefusedError,
    HaPaneldError,
    InvalidResponseError,
    PanelSessionRequiredError,
    RequestRefusedError,
    StagingUnavailableError,
    UpdateApprovalRequiredError,
    UpdateBusyError,
    UpdateRejectedError,
    UploadDisabledError,
)
from .const import (
    APK_STAGE_TIMEOUT_SECONDS,
    BACKUP_TIMEOUT_SECONDS,
    DOMAIN,
    MAX_BACKUP_BYTES,
    MAX_HEALTH_RESPONSE_BYTES,
    MAX_INSTALL_RESPONSE_BYTES,
    MAX_STATUS_RESPONSE_BYTES,
)
from .repairs_restore import async_reconcile_restore_status, restore_issue_id
from .rest_api_fallback import paired_session_required
from .status import PanelStatus, parse_backup_fingerprint, parse_status_response

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")

APK_TYPE: Final = "application/vnd.android.package-archive"
OP_STATUS: Final = "status"
OP_BACKUP: Final = "backup"
OP_AUTOMATIC_BACKUP: Final = "backup.automatic"
OP_RESTORE: Final = "restore"
OP_STAGE: Final = "install.apk"
OP_COMMIT: Final = "install.apk.commit"
OP_DISCARD: Final = "install.apk.discard"
OP_HEALTH: Final = "health"
OP_INSTALL_STATUS: Final = "install.status"
OP_HAND_BACK_HOME: Final = "hand_back_home"
HAND_BACK_WAIT_SECONDS: Final = 30.0
# A request the panel asks its owner to approve on its screen waits this long
# for them: the panel keeps a pending approval ten minutes
# (LocalApprovalBroker.DEFAULT_TTL_MS). The panel binds the approval to this
# request's own blob or staged token, so a retry is a new request to approve:
# only waiting lets an approved backup, commit or hand-back go through.
APPROVAL_SECONDS: Final = 600.0
# A refusal that says the panel's build cannot take the call over a session, so
# nothing ran and HTTP may carry it instead: a name it does not serve, or a
# command its dispatcher admits only from its own pages, which it refuses with
# no body (app 1.0.0 to 1.0.2 refuse the HOME hand-back so). A route's own
# refusal carries the route's body, under the same codes, and is the panel's
# answer.
_NOT_SERVED: Final = "unknown_command"
_NOT_COMMANDABLE: Final = "not_commandable"

# Which carrier a call went over, for the update entity's route attribute.
CARRIED_BY_SESSION: Final = "session"
CARRIED_BY_HTTP: Final = "http"


class SessionNotServedError(CannotConnectError):
    """The session could not carry the call, and the panel did nothing with it.

    No session grants management, or the panel's build does not serve the name
    over a session. HTTP may carry the same call.
    """


class _UnverifiedBackupError(InvalidResponseError):
    """The session applied the backup request but its archive could not be confirmed."""


# Restore refusal codes in plain words; any other reason is shown as sent.
_RESTORE_REFUSALS: Final = {
    "blob-unavailable": "it could not download the backup from Home Assistant. "
    "Try again in a few minutes.",
    "blob-mismatch": "the backup did not arrive complete. Try again.",
}


class PanelRestoreRefusedError(HaPaneldError):
    """The panel refused the archive; its reason, or empty when it gave none."""


class SessionUnknownCommandError(SessionNotServedError):
    """The managing session explicitly did not recognize the operation."""


class SessionApprovalPendingError(UpdateApprovalRequiredError):
    """The sent APK command can still resume after physical approval."""


class SessionUnansweredError(CannotConnectError):
    """The session carried the call but no answer came back in time.

    The panel may have acted on it, so only a call that is harmless to repeat
    may be sent again over HTTP.
    """


class UpdateCarrier(Protocol):
    """The panel calls one update transaction makes, over whichever carrier."""

    async def async_backup_panel(self) -> bytes:
        """Return the panel's own settings backup."""

    async def async_stage_apk(self, apk: bytes) -> StagedApk:
        """Hand the panel app bytes to inspect before anything installs."""

    async def async_commit_apk(self, token: str) -> str | None:
        """Install exactly the staged upload and return its attempt ID if provided."""

    async def async_discard_apk(self, token: str) -> None:
        """Delete a staged upload."""

    async def async_get_status(self, *, home_proof: bool = False) -> PanelStatus:
        """Read the panel's status."""


def _body(result: object) -> bytes:
    return json.dumps(result or {}).encode()


def _compact(result: object, maximum_bytes: int) -> bytes:
    """The JSON body as the app wrote it, with the bound HTTP applies."""
    body = json.dumps(result, separators=(",", ":")).encode()
    if len(body) > maximum_bytes:
        raise InvalidResponseError
    return body


def _text(result: object, maximum_bytes: int) -> bytes:
    """A plain-text body; HTTP's bound applies."""
    if not isinstance(result, str):
        raise InvalidResponseError
    body = result.encode()
    if len(body) > maximum_bytes:
        raise InvalidResponseError
    return body


def _refusal(result: object, key: str) -> object:
    return result.get(key) if isinstance(result, dict) else None


class SessionCarrier:
    """Ask the entry's current session, whichever session that is at each call.

    The app replaces itself during an update, so the session that staged the
    build is not the one that proves it.
    """

    def __init__(
        self, hass: HomeAssistant, entry_id: str, *, did: str | None = None
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        # When set, only a session from the panel with this identity is asked.
        self._did = did
        #: The fingerprint the panel reported for the last backup it sent.
        self.backup_fingerprint: str | None = None
        self.backup_did: str | None = None

    def _managing_session(self) -> transport_sessions.PanelSession:
        """The entry's session, or the refusal that sends the call to HTTP."""
        session = transport_sessions.async_get_sessions(self._hass).get(self._entry_id)
        if (
            session is None
            or not transport_sessions.session_manages(session)
            or (self._did is not None and session.did != self._did)
        ):
            raise SessionNotServedError
        return session

    @property
    def supports_unattended_backup(self) -> bool:
        """Whether the current session has proved it can back up without approval."""
        try:
            return self._managing_session().backup_approval_free
        except SessionNotServedError:
            return False

    async def _request(
        self,
        op: str,
        wait_seconds: float,
        args: dict[str, Any],
        *,
        approval_seconds: float = 0,
        wait_for_approval: bool = True,
        session: transport_sessions.PanelSession | None = None,
    ) -> transport_sessions.CommandOutcome:
        session = self._managing_session() if session is None else session
        try:
            outcome = await transport_sessions.async_manage_outcome(
                self._hass,
                session,
                op,
                wait_seconds,
                args=args,
                approval_seconds=approval_seconds,
                wait_for_approval=wait_for_approval,
            )
        except HomeAssistantError as err:
            if err.translation_key == transport_protocol.ERR_APPROVAL_PENDING:
                if op == OP_COMMIT:
                    raise SessionApprovalPendingError from err
                raise UpdateApprovalRequiredError from err
            # Sent on a session that was current a moment ago: it timed out or
            # the session ended, so the panel may have acted on it.
            raise SessionUnansweredError from err
        if outcome.outcome == transport_protocol.OUTCOME_REFUSED:
            if outcome.code == _NOT_SERVED:
                raise SessionUnknownCommandError
            if outcome.code == _NOT_COMMANDABLE and outcome.result is None:
                raise SessionNotServedError
            # Each caller maps the HTTP error body it carries.
            return outcome
        if outcome.outcome != transport_protocol.OUTCOME_APPLIED:
            raise SessionUnansweredError
        return outcome

    async def _read(
        self, op: str, *, session: transport_sessions.PanelSession | None = None
    ) -> Any:
        """One read's result; a refusal reads as HTTP's 4xx does."""
        outcome = await self._request(
            op, transport_protocol.MANAGE_TIMEOUT, {}, session=session
        )
        if outcome.outcome != transport_protocol.OUTCOME_APPLIED:
            raise RequestRefusedError(outcome.status or 400, outcome.code or "")
        return outcome.result

    async def async_get_health(self) -> PanelHealth:
        """Read the health line, with the bound HTTP applies."""
        body = _text(await self._read(OP_HEALTH), MAX_HEALTH_RESPONSE_BYTES)
        return parse_health_response(body.decode())

    async def async_get_panel_install_status(self) -> PanelInstallStatus:
        """Read the panel's install progress."""
        return parse_panel_install_status(
            _compact(await self._read(OP_INSTALL_STATUS), MAX_INSTALL_RESPONSE_BYTES)
        )

    async def async_hand_back_home(
        self, *, require_brightness_proof: bool = False
    ) -> str:
        """Give HOME back to another launcher; return the launcher's package.

        The same readback rule as over HTTP: a success that does not name the
        launcher now holding HOME is a refusal.
        """
        outcome = await self._request(
            OP_HAND_BACK_HOME,
            HAND_BACK_WAIT_SECONDS,
            {},
            approval_seconds=APPROVAL_SECONDS,
        )
        result = outcome.result if isinstance(outcome.result, dict) else {}
        if outcome.outcome != transport_protocol.OUTCOME_APPLIED:
            raise HandBackRefusedError.from_refusal(
                result.get("error"), result.get("original_home")
            )
        if require_brightness_proof and result.get("vendor_brightness") is None:
            # An incomplete acknowledgement cannot release brightness custody.
            raise InvalidResponseError
        return handed_back_launcher(result)

    async def async_get_status(
        self,
        *,
        home_proof: bool = False,
        session: transport_sessions.PanelSession | None = None,
    ) -> PanelStatus:
        """Read the status body, with the bound HTTP applies before parsing."""
        outcome = await self._request(
            OP_STATUS,
            transport_protocol.MANAGE_TIMEOUT,
            {"home_proof": True} if home_proof else {},
            session=session,
        )
        if outcome.outcome != transport_protocol.OUTCOME_APPLIED:
            raise UpdateRejectedError
        body = json.dumps(outcome.result or {})
        if len(body.encode()) > MAX_STATUS_RESPONSE_BYTES:
            raise InvalidResponseError
        return parse_status_response(body)

    async def async_backup_panel(self, *, unattended: bool = False) -> bytes:
        """Have the panel upload its backup, and keep it only if it is the one named."""
        session = self._managing_session()
        if unattended and not session.backup_approval_free:
            raise SessionNotServedError
        result = await self._async_backup(
            OP_BACKUP,
            approval_seconds=0 if unattended else APPROVAL_SECONDS,
            wait_for_approval=not unattended,
            session=session,
        )
        assert result is not None
        return result

    async def async_automatic_backup_with_fingerprint(
        self,
    ) -> tuple[bytes, str | None] | None:
        """Require the authenticated panel to check restore custody as it captures."""
        # A watch installed while the panel was offline can predate DID adoption.
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        runtime = getattr(entry, "runtime_data", None)
        if entry is None or runtime is None:
            return None
        try:
            session = self._managing_session()
            if entry.unique_id != session.did:
                return None
            try:
                data = await self._async_backup(
                    OP_AUTOMATIC_BACKUP,
                    approval_seconds=0,
                    wait_for_approval=False,
                    session=session,
                )
            except SessionUnknownCommandError:
                data = await self._async_legacy_change_backup(session)
            if (
                data is None
                or self._managing_session() is not session
                or self._hass.config_entries.async_get_entry(self._entry_id)
                is not entry
                or getattr(entry, "runtime_data", None) is not runtime
                or entry.unique_id != session.did
            ):
                return None
        except SessionNotServedError:
            return None
        return data, self.backup_fingerprint

    async def _async_legacy_change_backup(
        self, session: transport_sessions.PanelSession
    ) -> bytes | None:
        # The native fingerprint and approval-free session backup shipped together.
        # Resolve neither the capability nor the backup through another connection.
        try:
            status = await self.async_get_status(home_proof=True, session=session)
            if (
                status.backup_fingerprint is None
                or not await self._async_legacy_restore_clear(session)
            ):
                return None
            data = await self._async_backup(
                OP_BACKUP, approval_seconds=0, wait_for_approval=False, session=session
            )
            if (
                self.backup_fingerprint is None
                or not await self._async_legacy_restore_clear(session)
            ):
                return None
            return data
        except (
            CannotConnectError,
            InvalidResponseError,
            UpdateRejectedError,
            UpdateBusyError,
        ):
            return None

    async def _async_legacy_restore_clear(
        self, session: transport_sessions.PanelSession
    ) -> bool:
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        runtime = getattr(entry, "runtime_data", None)
        if entry is None or runtime is None or entry.unique_id != session.did:
            return False
        entry_data = entry.data
        async with runtime.update_coordinator.restore_status_order.sample():
            if self._managing_session() is not session:
                return False
            operation = parse_panel_install_status(
                _compact(
                    await self._read(OP_INSTALL_STATUS, session=session),
                    MAX_INSTALL_RESPONSE_BYTES,
                )
            )
            if (
                self._managing_session() is not session
                or self._hass.config_entries.async_get_entry(self._entry_id)
                is not entry
                or getattr(entry, "runtime_data", None) is not runtime
                or entry.unique_id != session.did
                or entry.data is not entry_data
            ):
                return False
            async_reconcile_restore_status(self._hass, entry, operation)
            return (
                not operation.running
                and operation.legacy_restore_status
                and not operation.restore_interrupted
                and ir.async_get(self._hass).async_get_issue(
                    DOMAIN, restore_issue_id(self._entry_id)
                )
                is None
            )

    async def _async_backup(
        self,
        op: str,
        *,
        approval_seconds: float,
        wait_for_approval: bool,
        session: transport_sessions.PanelSession | None = None,
    ) -> bytes | None:
        self.backup_fingerprint = None
        self.backup_did = None
        # No transfer is opened for a session that cannot carry the request.
        session = self._managing_session() if session is None else session
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        runtime = getattr(entry, "runtime_data", None)
        blobs = async_get_blobs(self._hass)
        token, received = blobs.upload(self._entry_id, MAX_BACKUP_BYTES)
        try:
            outcome = await self._request(
                op,
                BACKUP_TIMEOUT_SECONDS,
                {
                    "allow_plaintext": "1",
                    "include_companion": "false",
                    "blob_token": token,
                },
                approval_seconds=approval_seconds,
                wait_for_approval=wait_for_approval,
                session=session,
            )
            if outcome.outcome != transport_protocol.OUTCOME_APPLIED:
                error = _refusal(outcome.result, "error")
                if op == OP_AUTOMATIC_BACKUP and error in (
                    "restore-interrupted",
                    "restore-custody-unavailable",
                ):
                    return None
                if error == "busy":
                    raise UpdateBusyError
                raise HaPaneldError
            reference = _refusal(outcome.result, "blob")
            if (
                not isinstance(reference, dict)
                or not received.done()
                or received.cancelled()
                or received.exception() is not None
            ):
                raise _UnverifiedBackupError
            data = received.result()
            fingerprint = (outcome.result or {}).get("fingerprint")
            if (
                reference.get("url") != f"{BLOB_PATH}{token}"
                or reference.get("size") != len(data)
                or reference.get("sha256")
                != await self._hass.async_add_executor_job(sha256_hex, data)
            ):
                raise _UnverifiedBackupError
            self.backup_fingerprint = parse_backup_fingerprint(
                {"fingerprint": fingerprint}
            )
            if (
                entry is not None
                and self._hass.config_entries.async_get_entry(self._entry_id) is entry
                and getattr(entry, "runtime_data", None) is runtime
                and entry.unique_id == session.did
                and transport_sessions.async_get_sessions(self._hass).get(
                    self._entry_id
                )
                is session
            ):
                self.backup_did = session.did
            return data
        finally:
            blobs.discard(token)

    async def async_unattended_backup(self) -> tuple[bytes, str | None]:
        """Back up over the proved session only, with the fingerprint it supplies."""
        data = await self.async_backup_panel(unattended=True)
        return data, self.backup_fingerprint

    async def async_restore_panel(
        self,
        archive: bytes,
        *,
        dry_run: bool,
        session: transport_sessions.PanelSession | None = None,
    ) -> dict[str, Any]:
        """Have the panel fetch a kept archive and preview or apply it.

        Only ``session``, or else the one current now, is ever sent the request.
        """
        session = self._managing_session() if session is None else session
        blobs = async_get_blobs(self._hass)
        token, reference = await blobs.async_download(
            self._entry_id, archive, "application/zip"
        )
        try:
            if self._managing_session() is not session:
                raise SessionNotServedError
            outcome = await self._request(
                OP_RESTORE,
                BACKUP_TIMEOUT_SECONDS,
                {"blob": reference, "dry_run": "1" if dry_run else "0"},
                session=session,
            )
        finally:
            blobs.discard(token)
        if outcome.outcome == transport_protocol.OUTCOME_APPLIED and isinstance(
            outcome.result, dict
        ):
            return outcome.result
        if _refusal(outcome.result, "status") == "busy":
            # Another operation holds the panel; nothing was fetched or changed.
            raise UpdateBusyError
        error = _refusal(outcome.result, "error")
        raise PanelRestoreRefusedError(
            _RESTORE_REFUSALS.get(error, error) if isinstance(error, str) else ""
        )

    async def async_stage_apk(
        self, apk: bytes, *, before_dispatch: Callable[[], None] | None = None
    ) -> StagedApk:
        """Offer the exact verified bytes for the panel to fetch and inspect."""
        self._managing_session()
        blobs = async_get_blobs(self._hass)
        token, reference = await blobs.async_download(self._entry_id, apk, APK_TYPE)
        try:
            if before_dispatch is not None:
                before_dispatch()
            outcome = await self._request(
                OP_STAGE,
                APK_STAGE_TIMEOUT_SECONDS,
                {"blob": reference},
            )
        finally:
            blobs.discard(token)
        if outcome.outcome == transport_protocol.OUTCOME_APPLIED:
            return parse_staged_apk(_body(outcome.result))
        error = _refusal(outcome.result, "error")
        if error == "disabled":
            raise UploadDisabledError
        if error == "upload-busy":
            raise UpdateBusyError
        if error in ("no-root", "stopping"):
            raise StagingUnavailableError
        raise staging_refusal(refusal_code(outcome.result, "error"))

    async def async_commit_apk(self, token: str) -> str | None:
        """Install the staged upload, after the panel's approval where it asks."""
        outcome = await self._request(
            OP_COMMIT,
            transport_protocol.COMMAND_TIMEOUT,
            {"token": token},
            approval_seconds=APPROVAL_SECONDS,
        )
        if outcome.outcome == transport_protocol.OUTCOME_APPLIED:
            if _refusal(outcome.result, "status") not in ("started", "busy"):
                raise InvalidResponseError
            return parse_update_start_response(_body(outcome.result))
        if _refusal(outcome.result, "status") == "disabled":
            raise UploadDisabledError
        code = refusal_code(outcome.result, "status")
        # A native reply carries no route status, so only a code Android sends
        # before claiming the upload proves the commit was not dispatched; any
        # other refusal may have acted and keeps its submission receipt.
        if code not in COMMIT_NOT_DISPATCHED and (
            outcome.status is None or outcome.status >= 500
        ):
            raise SessionUnansweredError
        raise staging_refusal(code)

    async def async_discard_apk(self, token: str) -> None:
        """Delete a staged upload that must not be installed."""
        await self._request(
            OP_DISCARD, transport_protocol.COMMAND_TIMEOUT, {"token": token}
        )


class SessionFirst:
    """Ask the entry's session first, with a fallback for legacy panels.

    The HTTP client is looked up at each call, because the entry's address can
    move while a long update runs. ``carried_by`` names the carrier of the last
    call, so an update can say which way its commit went.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        http: Callable[[], HaPaneldClient],
        *,
        did: str | None = None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._session = SessionCarrier(hass, entry_id, did=did)
        self._http = http
        self._session_required = False
        self.carried_by: str | None = None

    @property
    def requires_session(self) -> bool:
        """Keep the native route if the entry negotiated it during this transaction."""
        if not self._session_required:
            entry = self._hass.config_entries.async_get_entry(self._entry_id)
            self._session_required = paired_session_required(entry)
        return self._session_required

    @property
    def backup_did(self) -> str | None:
        return (
            self._session.backup_did if self.carried_by == CARRIED_BY_SESSION else None
        )

    async def _first(
        self,
        name: str,
        over_session: Callable[[], Awaitable[_T]],
        over_http: Callable[[HaPaneldClient], Awaitable[_T]],
        *,
        repeatable: bool = True,
    ) -> _T:
        session_required = self.requires_session
        try:
            result = await over_session()
        except (
            SessionNotServedError,
            SessionUnansweredError,
            InvalidResponseError,
        ) as err:
            if session_required or self.requires_session:
                raise PanelSessionRequiredError from err
            if isinstance(err, _UnverifiedBackupError) or (
                not repeatable and not isinstance(err, SessionNotServedError)
            ):
                raise
            _LOGGER.debug(
                "%s could not complete over the session; asking over HTTP", name
            )
        else:
            self.carried_by = CARRIED_BY_SESSION
            return result
        result = await over_http(self._http())
        self.carried_by = CARRIED_BY_HTTP
        return result

    async def async_backup_panel(
        self, *, before_http: Callable[[], None] | None = None
    ) -> bytes:
        """Return the panel's own settings backup."""

        async def backup_over_http(client: HaPaneldClient) -> bytes:
            if before_http is not None:
                before_http()
            return await client.async_backup_panel()

        return await self._first(
            "backup", self._session.async_backup_panel, backup_over_http
        )

    async def async_backup_with_fingerprint(
        self, *, before_http: Callable[[], None] | None = None
    ) -> tuple[bytes, str | None]:
        """The backup, with the fingerprint the panel reported for it, if any."""
        data = await self.async_backup_panel(before_http=before_http)
        if self.carried_by != CARRIED_BY_SESSION:
            return data, None
        return data, self._session.backup_fingerprint

    async def async_stage_apk(
        self, apk: bytes, *, before_dispatch: Callable[[], None] | None = None
    ) -> StagedApk:
        """Hand the panel app bytes to inspect; a second stage only replaces it."""

        async def stage_over_http(client: HaPaneldClient) -> StagedApk:
            if before_dispatch is not None:
                before_dispatch()
            return await client.async_stage_apk(apk)

        return await self._first(
            "install.apk",
            lambda: self._session.async_stage_apk(apk, before_dispatch=before_dispatch),
            stage_over_http,
        )

    async def async_commit_apk(
        self,
        token: str,
        *,
        before_http: Callable[[], Awaitable[None]] | None = None,
    ) -> str | None:
        """Install exactly the staged upload; never send it twice.

        Both carriers share the staged token. The HTTP caller may recheck its
        authority after the session definitively did not serve the command.
        """

        async def commit_over_http(client: HaPaneldClient) -> str | None:
            if before_http is not None:
                await before_http()
            return await client.async_commit_apk(token)

        return await self._first(
            "install.apk.commit",
            lambda: self._session.async_commit_apk(token),
            commit_over_http,
            repeatable=False,
        )

    async def async_discard_apk(self, token: str) -> None:
        """Delete a staged upload; deleting it twice changes nothing."""
        await self._first(
            "install.apk.discard",
            lambda: self._session.async_discard_apk(token),
            lambda client: client.async_discard_apk(token),
        )

    async def async_get_status(self, *, home_proof: bool = False) -> PanelStatus:
        """Read the panel's status."""
        return await self._first(
            "status",
            lambda: self._session.async_get_status(home_proof=home_proof),
            lambda client: client.async_get_status(home_proof=home_proof),
        )

    async def async_get_health(self) -> PanelHealth:
        """Read the panel's health line."""
        return await self._first(
            "health",
            self._session.async_get_health,
            lambda client: client.async_get_health(),
        )

    async def async_get_panel_install_status(self) -> PanelInstallStatus:
        """Read the panel's install progress."""
        return await self._first(
            "install.status",
            self._session.async_get_panel_install_status,
            lambda client: client.async_get_panel_install_status(),
        )

    async def async_hand_back_home(self) -> str:
        """Give HOME back; never sent twice, since a repeat cannot confirm it."""
        return await self._first(
            "hand_back_home",
            lambda: self._session.async_hand_back_home(
                require_brightness_proof=self.requires_session
            ),
            lambda client: client.async_hand_back_home(),
            repeatable=False,
        )
