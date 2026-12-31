"""Dormant transport for an owner's already authorized panel filter intent.

Production setup does not construct this adapter. Its future caller owns seed
admission, publication timing and the original source/permission fence. Native
acceptance here records storage and pending state, not document registration.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .blob import async_get_blobs
from .const import DOMAIN
from .entity_filter_analyzer import MAX_ENTITY_IDS
from .entity_filter_shadow import filter_hash
from .transport_protocol import COMMAND_TIMEOUT, OUTCOME_APPLIED
from .transport_sessions import (
    DATA_TRANSPORT,
    CommandOutcome,
    PanelSession,
    async_deliver,
    session_manages,
)

INLINE_BYTES = 256 * 1024
_APPLY = "entity_filter.apply"
_RELEASE = "entity_filter.release"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class FilterDeliveryResult:
    """One management outcome, without an embodied-set or hydration claim."""

    status: Literal["applied", "unavailable", "already_sent"]
    reason: str | None = None
    filter_hash: str | None = None
    pending: bool | None = None


@dataclass(frozen=True)
class FilterApplyAttempt:
    """Immutable custody of an offered apply, without current authorization."""

    session: PanelSession
    token: str
    connection: Any
    user_id: str
    filter_hash: str
    offered_at: float


@dataclass(frozen=True)
class FilterApplyOutcome:
    """A failed wait or terminal answer belonging to one exact apply attempt."""

    attempt: FilterApplyAttempt
    result: FilterDeliveryResult


def _apply_result(outcome: CommandOutcome, digest: str | None) -> FilterDeliveryResult:
    if outcome.code == "unknown_command":
        return FilterDeliveryResult("unavailable", "unknown_command", digest)
    if outcome.outcome != OUTCOME_APPLIED:
        return FilterDeliveryResult(
            "unavailable", outcome.code or outcome.outcome, digest
        )
    result = outcome.result
    if (
        not isinstance(result, dict)
        or set(result) != {"pending"}
        or type(result["pending"]) is not bool
    ):
        return FilterDeliveryResult("unavailable", "invalid_result", digest)
    return FilterDeliveryResult(
        "applied", filter_hash=digest, pending=result["pending"]
    )


def _apply_payload(
    entity_ids: tuple[str, ...],
    first_set_target: tuple[str, str, str] | None = None,
    consumption: str | None = None,
    legacy_add_policy: tuple[bool, bool] | None = None,
) -> tuple[str, dict[str, Any], bytes]:
    """Normalize and encode potentially large sets outside the event loop."""
    if any(not isinstance(entity_id, str) for entity_id in entity_ids):
        raise ValueError("invalid_entity_ids")
    normalized = sorted({value.strip() for value in entity_ids if value.strip()})
    digest = filter_hash(normalized)
    args: dict[str, Any] = {"hash": digest, "entity_ids": normalized}
    if consumption is not None:
        if (
            first_set_target is None
            or not isinstance(consumption, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", consumption) is None
        ):
            raise ValueError("invalid_consumption")
        args["consumption"] = consumption
    if legacy_add_policy is not None:
        if (
            not isinstance(legacy_add_policy, tuple)
            or len(legacy_add_policy) != 2
            or any(type(flag) is not bool for flag in legacy_add_policy)
        ):
            raise ValueError("invalid_add_policy")
        args["legacy_add_policy"] = {
            "auto_static": legacy_add_policy[0],
            "auto_runtime": legacy_add_policy[1],
        }
    if first_set_target is not None:
        instance, path, custody_hash = first_set_target
        args["first_set_target"] = {
            "instance": instance,
            "path": path,
            "custody_hash": custody_hash,
        }
    # Android JSONObject escapes '/' when admitting the complete inline object.
    encoded = json.dumps(args, separators=(",", ":")).replace("/", "\\/").encode()
    if len(encoded) <= INLINE_BYTES:
        return digest, args, b""
    return (
        digest,
        {
            key: value
            for key, value in args.items()
            if key in {"first_set_target", "consumption", "legacy_add_policy"}
        },
        json.dumps(normalized, separators=(",", ":")).encode(),
    )


class EntityFilterDelivery:
    """Send on one captured accepted session, with one outstanding operation.

    ``current`` is a synchronous check of the caller's original authorization
    and publication capture. It runs after preparation awaits and immediately
    before enqueue. Capturing a new fence for an old plan does not satisfy it.
    An optional ``authorize`` hook performs the owner's final asynchronous
    checks after payload preparation. No await follows it before enqueue.
    Repeated reconciliation of the same desired operation/hash is suppressed
    after emission. A changed intent can be attempted on this same session.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        session: PanelSession,
        *,
        on_apply_outcome: Callable[[FilterApplyOutcome], None] | None = None,
        on_answer: Callable[[], None] | None = None,
    ) -> None:
        self._hass = hass
        self._session = session
        self._sessions = hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT)
        self._token = session.token
        self._connection = session.connection
        self._user_id = session.user_id
        self._active: object | None = None
        self._closed = False
        self._unsupported = False
        self._last_key: (
            tuple[
                str,
                str | None,
                tuple[str, str, str] | None,
                str | None,
                tuple[bool, bool] | None,
            ]
            | None
        ) = None
        self._release_result: FilterDeliveryResult | None = None
        self._offer_count = 0
        self._last_offered_at: float | None = None
        self._on_apply_outcome = on_apply_outcome
        self._on_answer = on_answer

    def _observe_apply(
        self, attempt: FilterApplyAttempt, result: FilterDeliveryResult
    ) -> None:
        if self._on_apply_outcome is not None:
            try:
                self._on_apply_outcome(FilterApplyOutcome(attempt, result))
            except Exception:
                # Facts-only observers cannot interrupt transport custody.
                _LOGGER.exception("Filter apply outcome observer failed")

    @property
    def offer_count(self) -> int:
        """Count conservative management offers, including uncertain outcomes."""
        return self._offer_count

    @property
    def last_offered_at(self) -> float | None:
        """Return the monotonic time of the last management offer."""
        return self._last_offered_at

    def close(self) -> None:
        """Refuse further work without claiming cancellation of emitted work."""
        self._closed = True

    def is_bound_to(self, session: PanelSession) -> bool:
        """Identify the exact accepted lifetime retained by this adapter."""
        return self._session is session

    def _current(self, current: Callable[[], bool]) -> bool:
        session = self._session
        return (
            not self._closed
            and self._hass.data.get(DOMAIN, {}).get(DATA_TRANSPORT) is self._sessions
            and self._sessions is not None
            and self._sessions.get(session.entry_id) is session
            and self._sessions.for_request(self._token, self._connection) is session
            and session.closed_at is None
            and session.token == self._token
            and session.connection is self._connection
            and session.user_id == self._user_id
            and session_manages(session)
            and "entity_filter" in session.capabilities
            and current() is True
        )

    def can_resume(self, session: PanelSession) -> bool:
        """Refuse an uncertain or retired command lifetime before resuming."""
        return (
            self.is_bound_to(session)
            and self._current(lambda: True)
            and self._active is None
        )

    def release_confirmed(self, session: PanelSession) -> bool:
        """Identify a terminal accepted release on the current command lifetime."""
        return (
            self.can_resume(session)
            and self._last_key == (_RELEASE, None, None, None, None)
            and self._release_result is not None
            and self._release_result.status == "applied"
        )

    async def async_apply(
        self,
        entity_ids: Sequence[str],
        *,
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]] | None = None,
        first_set_target: tuple[str, str, str] | None = None,
        consumption: str | None = None,
        legacy_add_policy: tuple[bool, bool] | None = None,
    ) -> FilterDeliveryResult:
        """Offer one bounded set; cancellation leaves emitted-command custody."""
        if isinstance(entity_ids, str | bytes) or len(entity_ids) > MAX_ENTITY_IDS:
            return FilterDeliveryResult("unavailable", "invalid_entity_ids")
        return await self._send(
            _APPLY,
            tuple(entity_ids),
            current,
            authorize,
            first_set_target,
            consumption,
            legacy_add_policy,
        )

    async def async_release(
        self,
        *,
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]] | None = None,
    ) -> FilterDeliveryResult:
        """Request panel authority through the existing no-argument operation."""
        return await self._send(_RELEASE, (), current, authorize)

    async def _send(
        self,
        op: str,
        entity_ids: tuple[str, ...],
        current: Callable[[], bool],
        authorize: Callable[[], Awaitable[bool]] | None,
        first_set_target: tuple[str, str, str] | None = None,
        consumption: str | None = None,
        legacy_add_policy: tuple[bool, bool] | None = None,
    ) -> FilterDeliveryResult:
        if self._closed:
            return FilterDeliveryResult("unavailable", "closed")
        if self._unsupported:
            return FilterDeliveryResult("unavailable", "unknown_command")
        if self._active:
            return FilterDeliveryResult("unavailable", "busy")
        if not self._current(current):
            return FilterDeliveryResult("unavailable", "identity_or_permission_changed")

        attempt = self._active = object()
        digest = None
        token = None
        blobs = None
        emitted = settled = False
        offered: FilterApplyAttempt | None = None
        try:
            args: dict[str, Any] = {}
            if op == _APPLY:
                try:
                    digest, args, data = await self._hass.async_add_executor_job(
                        _apply_payload,
                        entity_ids,
                        first_set_target,
                        consumption,
                        legacy_add_policy,
                    )
                except ValueError as err:
                    reason = (
                        str(err)
                        if str(err) in {"invalid_consumption", "invalid_add_policy"}
                        else "invalid_entity_ids"
                    )
                    return FilterDeliveryResult("unavailable", reason)
                if not self._current(current):
                    return FilterDeliveryResult(
                        "unavailable", "identity_or_permission_changed", digest
                    )
                if data:
                    blobs = async_get_blobs(self._hass)
                    token, reference = await blobs.async_download(
                        self._session.entry_id, data, "application/json"
                    )
                    args = {"hash": digest, "blob": reference, **args}

            key = (op, digest, first_set_target, consumption, legacy_add_policy)
            if not self._current(current):
                return FilterDeliveryResult(
                    "unavailable", "identity_or_permission_changed", digest
                )
            if self._last_key == key:
                return FilterDeliveryResult("already_sent", filter_hash=digest)
            if authorize is not None:
                authorized = await authorize()
                if authorized is not True or not self._current(current):
                    return FilterDeliveryResult(
                        "unavailable", "identity_or_permission_changed", digest
                    )

            def finish_attempt() -> None:
                if self._active is attempt:
                    self._active = None
                if blobs is not None and token is not None:
                    blobs.discard(token)

            def observe_outcome(outcome: CommandOutcome) -> None:
                nonlocal settled
                settled = True
                if outcome.code == "unknown_command":
                    self._unsupported = True
                finish_attempt()
                if op == _RELEASE:
                    self._release_result = _apply_result(outcome, None)
                if offered is not None:
                    self._observe_apply(
                        offered, _apply_result(outcome, offered.filter_hash)
                    )
                if self._on_answer is not None:
                    self._on_answer()

            def finish_unanswered() -> None:
                if not settled:
                    # Forgetting a late record cannot establish what the panel
                    # did. Retire this adapter before admitting another command.
                    self.close()
                finish_attempt()

            # async_deliver enqueues synchronously before its first await. This
            # final owner/session check and enqueue have no yielding gap.
            self._last_key = key
            emitted = True
            # This marker includes a send_message failure. Budget accounting
            # conservatively charges it without claiming physical delivery.
            self._offer_count += 1
            self._last_offered_at = monotonic()
            if op == _APPLY and digest is not None:
                offered = FilterApplyAttempt(
                    self._session,
                    self._token,
                    self._connection,
                    self._user_id,
                    digest,
                    self._last_offered_at,
                )
            outcome = await async_deliver(
                self._hass,
                self._session,
                f"manage:{op}",
                {"op": op, "args": args},
                COMMAND_TIMEOUT,
                kind="manage",
                on_settled=finish_unanswered,
                on_outcome=observe_outcome,
            )
            settled = True
            if not self._current(current):
                return FilterDeliveryResult(
                    "unavailable", "identity_or_permission_changed", digest
                )
            # Release shares the existing strict result shape.
            return _apply_result(outcome, digest)
        except HomeAssistantError:
            settled = self._session.closed_at is not None
            if (
                offered is not None
                and not settled
                and self._current(current)
                and any(
                    command.on_outcome is observe_outcome
                    for command in self._session.late.values()
                )
            ):
                # Only a real unanswered wait was moved to late custody. A
                # pre-enqueue/send_message exception is not a panel refusal.
                self._observe_apply(
                    offered,
                    FilterDeliveryResult("unavailable", "panel_unavailable", digest),
                )
            return FilterDeliveryResult("unavailable", "panel_unavailable", digest)
        finally:
            if (not emitted or settled) and self._active is attempt:
                self._active = None
            # A timeout/cancelled wait can still be acted on. The transport's
            # late-result/session cleanup or existing blob expiry owns that case.
            if (not emitted or settled) and blobs is not None and token is not None:
                blobs.discard(token)
