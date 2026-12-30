"""Apply durable profile assignments on the paired session, without a browser.

The library owns desired state and receipts. This owner serializes work per
panel, observes the panel before uncertain retries, and never equates restart
admission with the native startup-health acknowledgement.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy
from typing import Any, Final, Literal, Protocol

import yaml  # type: ignore[import-untyped]
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .client import is_version_at_least
from .const import DOMAIN
from .renderer_order import DEFAULT_ORDER, parse_profile_renderers
from .transport_protocol import MANAGED_PROFILES_VERSION, OUTCOME_APPLIED
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    session_manages,
    signal_session_changed,
)
from .ui_relay import async_manage

_LOGGER = logging.getLogger(__name__)
DATA_PROFILE_CONVERGENCE: Final = "profile_convergence"
MAX_SEQUENCE: Final = 2**53 - 1
MAX_RESPONSE_BYTES: Final = 8 * 1024 * 1024
RETRY_SECONDS: Final = (2, 5, 15, 30, 60)
TERMINAL_STATES: Final = frozenset({"rejected", "rolled_back"})
TRANSIENT_ERRORS: Final = frozenset(
    {
        "activation-in-progress",
        "catalog-stale",
        "destructive-operation-in-progress",
        "receipt-persist-failed",
        "expired",
        "stale-intent",
        "interrupted-before-activation",
    }
)


class _ObsoleteIntent(Exception):
    """The desired assignment changed before the request reached the panel."""


class ProfileIntentLibrary(Protocol):
    """The durable storage owner's intentionally small convergence seam."""

    async def async_record_catalog(
        self,
        session: PanelSession,
        catalog: dict[str, Any],
        *,
        allow_release: bool = True,
    ) -> bool:
        """Record dependencies in an authenticated catalogue."""

    async def async_follow_intent(
        self, entry_id: str, catalog: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Resolve and durably retain the current desired assignment."""

    async def async_follow_recover(
        self, entry_id: str, catalog: dict[str, Any], receipt: dict[str, Any] | None
    ) -> bool | Literal["await_library"] | None:
        """True retries native work. An unknown bundled pin waits for the library."""

    async def async_follow_sequence(
        self, entry_id: str, intent_id: str, minimum: int
    ) -> dict[str, Any] | None:
        """CAS the current intent's sequence to at least minimum."""

    async def async_follow_result(
        self, entry_id: str, intent_id: str, result: dict[str, Any]
    ) -> bool:
        """Publish a result only while its desired intent is still current."""


def _identity(intent: dict[str, Any]) -> tuple[Any, Any, Any]:
    return intent["assignment_id"], intent["intent_id"], intent["sequence"]


def _receipt(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("assignment_id"), str)
        or not isinstance(value.get("intent_id"), str)
        or type(value.get("sequence")) is not int
        or not 1 <= value["sequence"] <= MAX_SEQUENCE
        or value.get("state")
        not in {"pending", "applying", "applied", "rejected", "rolled_back"}
    ):
        raise HomeAssistantError("The panel returned an invalid profile receipt.")
    return value


def _healthy_ref(data: dict[str, Any]) -> dict[str, Any] | None:
    status = data.get("status")
    if not isinstance(status, dict):
        return None
    activation, active = status.get("activation"), status.get("active")
    ref = active.get("ref") if isinstance(active, dict) else None
    if (
        isinstance(activation, dict)
        and activation.get("state") == "active"
        and isinstance(active, dict)
        and isinstance(ref, dict)
    ):
        return ref
    return None


def _profile_min_core_version(document: str | None) -> str | None:
    """Return ``requires.min_core_version`` from a profile YAML, if declared."""
    if not document:
        return None
    try:
        parsed = yaml.safe_load(document)
    except yaml.YAMLError:
        return None
    if not isinstance(parsed, dict):
        return None
    requires = parsed.get("requires")
    min_core = requires.get("min_core_version") if isinstance(requires, dict) else None
    return min_core if isinstance(min_core, str) and min_core.strip() else None


def _profile_has_binary_proximity_calibration(document: str | None) -> bool:
    """Return whether a profile YAML declares a binary proximity calibration."""
    if not document:
        return False
    try:
        parsed = yaml.safe_load(document)
    except yaml.YAMLError:
        return False
    if not isinstance(parsed, dict):
        return False
    sensors = parsed.get("sensors")
    cal = sensors.get("proximity_calibration") if isinstance(sensors, dict) else None
    return isinstance(cal, dict) and cal.get("mode") == "binary"


def follow_target_supported(
    catalog: dict[str, Any],
    ref: dict[str, Any],
    source: str | None,
    *,
    intent_yaml: str | None = None,
    app_version: str | None = None,
    app_version_code: int | None = None,
) -> bool:
    """Check whether this panel session can accept the target profile revision."""
    has_bundled_ref = any(
        profile.get("ref") == ref
        and profile.get("origin") == "bundled"
        and profile.get("compatible") is True
        for profile in catalog["profiles"]
    )
    if source == "supplied" and ref["id"] == "generic" and not has_bundled_ref:
        return False
    if (
        ref["id"] == "nspanel-pro-gen2"
        and _profile_has_binary_proximity_calibration(intent_yaml)
        and not has_bundled_ref
        and (
            app_version is None
            or is_version_at_least(app_version, "1.1.0-rc2") is not True
            or (app_version_code is not None and app_version_code < 3179)
        )
    ):
        return False
    # The app's profile schema is closed, and it reads `renderers` from build
    # 93280. Every development build is named 1.1.0-rc1, so the name cannot gate it.
    if (
        intent_yaml
        and parse_profile_renderers(intent_yaml) != DEFAULT_ORDER
        and not has_bundled_ref
        and (app_version_code is None or app_version_code < 93280)
    ):
        return False
    min_core = _profile_min_core_version(intent_yaml)
    return not (
        min_core is not None
        and app_version is not None
        and is_version_at_least(app_version, min_core) is False
    )


class ProfileConvergence:
    """One coalescing worker per panel, with bounded interruption retries."""

    def __init__(self, hass: HomeAssistant, library: ProfileIntentLibrary) -> None:
        self._hass = hass
        self._library = library
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._again: set[str] = set()
        self._listeners: dict[str, Callable[[], None]] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._failures: dict[str, int] = {}
        self._stopped = False

    async def async_start(self) -> None:
        """Restore pending work after HA starts, including offline status."""
        self.changed()

    async def async_stop(self) -> None:
        """End only this owner's timers, listeners and in-flight waits."""
        self._stopped = True
        for unsubscribe in self._listeners.values():
            unsubscribe()
        self._listeners.clear()
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        tasks = tuple(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._again.clear()

    @callback
    def changed(self, entry_id: str | None = None) -> None:
        """After a durable edit or session change, reconcile affected panels."""
        if self._stopped:
            return
        entries = (
            [entry_id]
            if entry_id is not None
            else [e.entry_id for e in self._hass.config_entries.async_entries(DOMAIN)]
        )
        for target in entries:
            if target not in self._listeners:

                @callback
                def session_changed(target: str = target) -> None:
                    self.changed(target)

                self._listeners[target] = async_dispatcher_connect(
                    self._hass,
                    signal_session_changed(target),
                    session_changed,
                )
            self.converge(target)

    async def async_send_again(self, entry_id: str) -> None:
        """Apply a finally refused profile once more because the owner asked."""
        intent = await self._library.async_follow_intent(entry_id, None)
        if intent is None or intent["state"] not in TERMINAL_STATES:
            return
        # The panel keeps the result of the last sequence it saw. That can be later
        # than the one stored here, after Home Assistant is restored from a backup.
        sequence = intent["sequence"] + 1
        session = async_get_sessions(self._hass).get(entry_id)
        if session is not None and session.managed_profiles_offer == {
            "version": MANAGED_PROFILES_VERSION
        }:
            data = await self._json(session, "profiles.managed_status", {})
            receipt = _receipt(data.get("receipt"))
            if receipt is not None and receipt["sequence"] >= sequence:
                # A later try that already runs this profile is taken as it is.
                running = (
                    receipt["state"] == "applied"
                    and receipt["assignment_id"] == intent["assignment_id"]
                    and receipt["intent_id"] == intent["intent_id"]
                    and receipt.get("ref") == intent["ref"]
                    and _healthy_ref(data) == intent["ref"]
                )
                sequence = receipt["sequence"] + (0 if running else 1)
        await self._library.async_follow_sequence(
            entry_id, intent["intent_id"], min(sequence, MAX_SEQUENCE)
        )
        self.changed(entry_id)

    @callback
    def converge(self, entry_id: str) -> None:
        """Coalesce repeated changes; never run two mutations for one panel."""
        if self._stopped:
            return
        if (timer := self._timers.pop(entry_id, None)) is not None:
            timer.cancel()
        if entry_id in self._tasks:
            self._again.add(entry_id)
            return
        self._tasks[entry_id] = self._hass.async_create_background_task(
            self._async_run(entry_id),
            f"{DOMAIN} profile convergence {entry_id}",
            eager_start=False,
        )

    async def _async_run(self, entry_id: str) -> None:
        try:
            while not self._stopped:
                self._again.discard(entry_id)
                try:
                    await self._async_once(entry_id)
                except HomeAssistantError, ValueError, OSError:
                    _LOGGER.debug(
                        "Profile convergence interrupted for %s",
                        entry_id,
                        exc_info=True,
                    )
                    try:
                        intent = await self._library.async_follow_intent(entry_id, None)
                        if intent is not None:
                            await self._result(
                                intent, entry_id, "error", error="unavailable"
                            )
                    except HomeAssistantError, ValueError, OSError:
                        _LOGGER.debug(
                            "Profile status could not be saved", exc_info=True
                        )
                    finally:
                        self._retry(entry_id)
                if entry_id not in self._again:
                    return
        finally:
            self._tasks.pop(entry_id, None)

    def _retry(self, entry_id: str) -> None:
        if self._stopped or entry_id in self._timers:
            return
        # Offline recovery belongs to the next authenticated hello, not a poller.
        if async_get_sessions(self._hass).get(entry_id) is None:
            return
        failures = self._failures.get(entry_id, 0)
        self._failures[entry_id] = failures + 1
        delay = RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)]

        def retry() -> None:
            self._timers.pop(entry_id, None)
            self.converge(entry_id)

        self._timers[entry_id] = self._hass.loop.call_later(delay, retry)

    async def _json(
        self,
        session: PanelSession,
        op: str,
        args: dict[str, Any],
        *,
        before_dispatch: Callable[[], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        # The normal relay transport supports large JSON, but this call has no
        # browser origin. Only the negotiated native managed operations mutate.
        outcome, data = await async_manage(
            self._hass, session, op, args, None, before_dispatch=before_dispatch
        )
        result = outcome.result
        if data is not None:
            if len(data) > MAX_RESPONSE_BYTES:
                raise HomeAssistantError("Profile response exceeds 8 MiB.")
            result = json.loads(data)
        if outcome.outcome != OUTCOME_APPLIED or not isinstance(result, dict):
            raise HomeAssistantError("The panel did not return its profile status.")
        return result

    async def _current(
        self,
        entry_id: str,
        session: PanelSession,
        intent: dict[str, Any],
    ) -> bool:
        current = await self._library.async_follow_intent(entry_id, None)
        if current is None:
            return False
        if _identity(current) != _identity(intent):
            self._again.add(entry_id)
            return False
        return async_get_sessions(self._hass).get(entry_id) is session

    async def _result(
        self,
        intent: dict[str, Any],
        entry_id: str,
        state: str,
        *,
        data: dict[str, Any] | None = None,
        error: str | None = None,
        dispatched: bool = False,
    ) -> None:
        current = await self._library.async_follow_intent(entry_id, None)
        if current is None or _identity(current) != _identity(intent):
            return
        previous = current.get("result")
        previous_state = previous.get("state") if isinstance(previous, dict) else None
        if (
            state not in TERMINAL_STATES
            and previous_state in TERMINAL_STATES
            and (previous_state, state) != ("rejected", "current")
        ):
            return
        applied_ref = _healthy_ref(data) if data else None
        if applied_ref is None:
            # Last confirmed running bytes stay useful while offline or while
            # a new candidate is applying. The state still exposes divergence.
            applied_ref = current.get("applied_ref")
            if applied_ref is None and isinstance(previous, dict):
                applied_ref = previous.get("applied_ref")
        result: dict[str, Any] = {
            "state": state,
            "sequence": intent["sequence"],
            "desired_ref": deepcopy(intent["ref"]),
            "applied_ref": deepcopy(applied_ref),
        }
        if (
            state != "current"
            and data is not None
            and isinstance(data.get("receipt"), dict)
        ):
            result["receipt"] = deepcopy(data["receipt"])
        if error:
            result["error"] = error[:256]
        if dispatched:
            result["dispatched"] = True
        if state == "applied" and data is not None:
            status = data.get("status")
            activation = status.get("activation") if isinstance(status, dict) else None
            generation = (
                activation.get("generation") if isinstance(activation, dict) else None
            )
            if type(generation) is int and generation >= 0:
                result["activation_generation"] = generation
        await self._library.async_follow_result(entry_id, intent["intent_id"], result)

    async def _observe(
        self, entry_id: str, intent: dict[str, Any], data: dict[str, Any]
    ) -> bool:
        """Record a matching durable native result; True means no new apply."""
        receipt = _receipt(data.get("receipt"))
        if receipt is None or (
            receipt["assignment_id"] != intent["assignment_id"]
            or receipt["intent_id"] != intent["intent_id"]
        ):
            return False
        if receipt["sequence"] < intent["sequence"]:
            return False
        state = receipt["state"]
        if state in TERMINAL_STATES:
            # These native rejections guarantee selection never committed.
            # A fresh sequence can resume safely after a transport/process loss.
            if state == "rejected" and (
                receipt.get("error") in TRANSIENT_ERRORS
                or (
                    intent.get("source") == "supplied"
                    and _healthy_ref(data) == intent["ref"]
                )
            ):
                return False
            await self._result(
                intent, entry_id, state, data=data, error=receipt.get("error")
            )
            return True
        if receipt.get("ref") != intent["ref"]:
            raise HomeAssistantError("The managed receipt names different bytes.")
        if receipt["sequence"] > intent["sequence"]:
            updated = await self._library.async_follow_sequence(
                entry_id, intent["intent_id"], receipt["sequence"]
            )
            if updated is None:
                self._again.add(entry_id)
                return True
            intent = updated
        if receipt["sequence"] != intent["sequence"]:
            return False
        if state == "applied" and _healthy_ref(data) == intent["ref"]:
            await self._result(intent, entry_id, "applied", data=data)
            self._failures.pop(entry_id, None)
        else:
            await self._result(
                intent,
                entry_id,
                state if state in {"pending", "applying"} else "pending",
                data=data,
            )
            self._retry(entry_id)
        return True

    async def _async_once(self, entry_id: str) -> None:
        session = async_get_sessions(self._hass).get(entry_id)
        if session is None or not session_manages(session):
            intent = await self._library.async_follow_intent(entry_id, None)
            if intent is not None:
                await self._result(
                    intent, entry_id, "offline" if session is None else "unsupported"
                )
            return
        catalog = await self._json(session, "profiles", {})
        data = None
        if session.managed_profiles_offer == {"version": MANAGED_PROFILES_VERSION}:
            data = await self._json(session, "profiles.managed_status", {})
            status = data.get("status")
            if (
                not isinstance(catalog.get("profiles"), list)
                or type(catalog.get("catalog_revision")) is not int
                or catalog["catalog_revision"] < 0
                or not isinstance(status, dict)
                or not isinstance(status.get("selection"), dict)
                or not isinstance(status.get("activation"), dict)
                or "active" not in status
                or type(status.get("catalog_revision")) is not int
                or status["catalog_revision"] != catalog["catalog_revision"]
            ):
                raise HomeAssistantError(
                    "The panel returned an invalid profile snapshot."
                )
            # Managed status omits the inventory. Join it to the profiles read
            # only at the same revision, so eligibility, recovered ownership
            # and the native write fence describe one catalogue snapshot.
            catalog = {**catalog, **status, "profiles": catalog["profiles"]}
            # Only the bare inventory can release references. Managed status
            # can add dependencies but cannot clear the inventory's errors.
            if not await self._library.async_record_catalog(
                session, catalog, allow_release=False
            ):
                return
            if catalog["selection"].get("mode") == "pinned":
                waiting = await self._library.async_follow_recover(
                    entry_id, catalog, _receipt(data.get("receipt"))
                )
                if waiting == "await_library":
                    return
                if waiting:
                    self._retry(entry_id)
                    return
        intent = await self._library.async_follow_intent(entry_id, catalog)
        if intent is None:
            return
        if session.managed_profiles_offer != {"version": MANAGED_PROFILES_VERSION}:
            await self._result(
                intent, entry_id, "unsupported", data={"status": catalog}
            )
            return
        assert data is not None
        if not await self._current(entry_id, session, intent):
            return
        supplied = intent.get("source") == "supplied"
        supplied_current = supplied and _healthy_ref(data) == intent["ref"]
        previous = intent.get("result")
        previous_state = previous.get("state") if isinstance(previous, dict) else None
        if previous_state in TERMINAL_STATES:
            if previous_state != "rejected" or not supplied_current:
                return
        elif await self._observe(entry_id, intent, data):
            return
        if supplied_current:
            # Native Auto already runs these exact healthy bytes. Enrol for
            # future changes without pinning it or restarting unchanged panels.
            await self._result(intent, entry_id, "current", data=data)
            self._failures.pop(entry_id, None)
            return
        if not follow_target_supported(
            catalog,
            intent["ref"],
            intent.get("source"),
            intent_yaml=intent.get("yaml"),
            app_version=session.app_version,
            app_version_code=session.app_version_code,
        ):
            # Only the app can supply trusted fallback bytes, and older cores
            # reject profiles declaring a higher requires.min_core_version.
            # Observe the next app session instead of sending a doomed apply.
            await self._result(intent, entry_id, "unsupported", data=data)
            return
        receipt = _receipt(data.get("receipt"))
        if receipt is not None and receipt["sequence"] >= intent["sequence"]:
            if receipt["sequence"] == MAX_SEQUENCE:
                await self._result(
                    intent, entry_id, "rejected", error="sequence-exhausted"
                )
                return
            updated = await self._library.async_follow_sequence(
                entry_id, intent["intent_id"], receipt["sequence"] + 1
            )
            if updated is None:
                self._again.add(entry_id)
                return
            intent = updated
        if not await self._current(entry_id, session, intent):
            return
        args = {
            "assignment_id": intent["assignment_id"],
            "intent_id": intent["intent_id"],
            "sequence": intent["sequence"],
            "body": intent["yaml"],
        }
        status = data.get("status")
        if isinstance(status, dict) and type(status.get("catalog_revision")) is int:
            args["expected_catalog_revision"] = status["catalog_revision"]
        await self._result(intent, entry_id, "pending", data=data, dispatched=True)
        if not await self._current(entry_id, session, intent):
            return

        async def check_current() -> None:
            # Catalogue preparation awaits storage before native dispatch.
            if not await self._current(entry_id, session, intent):
                raise _ObsoleteIntent

        try:
            reply = await self._json(
                session, "profiles.managed_apply", args, before_dispatch=check_current
            )
        except _ObsoleteIntent:
            return
        if not await self._current(entry_id, session, intent):
            return
        if await self._observe(entry_id, intent, reply):
            if (
                intent.get("source") == "supplied"
                and reply["receipt"]["state"] == "rolled_back"
            ):
                # A cancelled native restart may roll back before the apply
                # replies. Reconcile against a fresh catalogue and status.
                self._again.add(entry_id)
            return
        error = reply.get("error")
        if reply.get("ok") is False and isinstance(error, str):
            transient = error in TRANSIENT_ERRORS or error.endswith("-busy")
            await self._result(
                intent,
                entry_id,
                "error" if transient else "rejected",
                data=reply,
                error=error,
            )
            if transient:
                self._retry(entry_id)
            return
        await self._result(intent, entry_id, "pending", data=reply)
        self._retry(entry_id)


@callback
def async_get_profile_convergence(hass: HomeAssistant) -> ProfileConvergence | None:
    """Return the loaded profile owner, absent while domain setup is incomplete."""
    value: ProfileConvergence | None = hass.data.get(DOMAIN, {}).get(
        DATA_PROFILE_CONVERGENCE
    )
    return value
