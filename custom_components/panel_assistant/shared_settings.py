"""Settings Panel Assistant keeps once for every panel, with a revision.

One Store holds the shared values and a revision that rises on each change.
A panel that offers ``shared_settings`` in its hello receives the current
revision in its session through the ``shared_settings.apply`` management
request and answers with the revision it applied; nothing is queued for an
offline panel, which converges at its next hello. A panel that makes no offer
keeps the older path: a change of the log policy ends its session, so its
next hello is granted the new floors. Native transport protocol section 25.

Two settings are shared: the fleet log policy and the fleet gesture map. The
log policy moved here from its own Store, ``panel_assistant.panel_logs``, by a
one-way migration that keeps its values. The gesture map was added later: a
saved document without it holds the defaults, and a change to it only ever
reaches panels in their sessions, because a panel that cannot take it in its
session has nothing to take it with at a reconnect either.
"""

from __future__ import annotations

import hashlib
import json
import logging
from copy import deepcopy
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

import voluptuous as vol
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .gestures import (
    DEFAULTS,
    normalized_bindings,
    runs_in_home_assistant,
    valid_action,
)
from .transport_protocol import (
    COMMAND_TIMEOUT,
    OUTCOME_APPLIED,
)
from .transport_sessions import (
    CommandOutcome,
    async_get_sessions,
    async_manage_outcome,
    session_manages,
)

if TYPE_CHECKING:
    from .transport_sessions import PanelSession

DATA_SHARED_SETTINGS: Final = "shared_settings"
STORAGE_KEY: Final = f"{DOMAIN}.shared_settings"
STORAGE_VERSION: Final = 1
# The Store the fleet log policy lived in before shared settings; read once.
LEGACY_LOGS_KEY: Final = f"{DOMAIN}.panel_logs"
OP_APPLY: Final = "shared_settings.apply"
# Why a panel that cannot take the change in its session is asked to reconnect.
REASON_LOG_POLICY_CHANGED: Final = "log_policy_changed"
DEFAULT_LOGS: Final[dict[str, Any]] = {"destination": None, "sources": {"app": 5}}
_LOGGER = logging.getLogger(__name__)


def _valid_logs(value: Any) -> dict[str, Any]:
    from .panel_logs import validate_policy

    return validate_policy(value)


def _held(saved: Any) -> dict[str, dict[str, set[str]]]:
    """Per panel entry and trigger, the Home Assistant actions it acknowledged."""
    held: dict[str, dict[str, set[str]]] = {}
    for entry_id, triggers in (saved if isinstance(saved, dict) else {}).items():
        if not isinstance(entry_id, str) or not isinstance(triggers, dict):
            continue
        for trigger, actions in triggers.items():
            if trigger not in DEFAULTS or not isinstance(actions, list):
                continue
            found = {
                choice
                for choice in actions
                if valid_action(choice) and runs_in_home_assistant(choice)
            }
            if found:
                held.setdefault(entry_id, {})[trigger] = found
    return held


class SharedSettings:
    """The Store, its revision, and each live panel's convergence on it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with the defaults; ``async_load`` replaces them."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._installation = uuid4().hex
        self._revision = 0
        self._logs: dict[str, Any] = deepcopy(DEFAULT_LOGS)
        self._gestures: dict[str, str] = normalized_bindings(None)
        # Per panel entry and trigger, every Home Assistant action of a map that
        # panel acknowledged. A panel holds the last map it took (a later one
        # refused, or a gesture queued before the change) and reports what that
        # map chose; only what it took may run.
        self._held: dict[str, dict[str, set[str]]] = {}

    @property
    def revision(self) -> int:
        """The current revision; 1 once anything was saved or migrated."""
        return self._revision

    @property
    def token(self) -> str:
        """The ``id`` a panel echoes: the installation, revision and values.

        A digest rather than the installation alone, so a Home Assistant
        restored from an older backup and edited back up to a revision number
        a panel already holds still sends an ``id`` that panel does not hold.
        """
        material = json.dumps(
            [self._installation, self._revision, self._settings()],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(material.encode()).hexdigest()[:32]

    @property
    def logs(self) -> dict[str, Any]:
        """The fleet log policy (section 22), a copy."""
        return deepcopy(self._logs)

    @property
    def gestures(self) -> dict[str, Any]:
        """The fleet gesture map, every trigger bound, a copy."""
        return {"bindings": dict(self._gestures)}

    def granted(self, entry_id: str, trigger: str, action: str) -> bool:
        """Return whether a panel acknowledged a map binding a trigger to an action."""
        return action in self._held.get(entry_id, {}).get(trigger, ())

    @callback
    def _took(self, entry_id: str, bindings: dict[str, str]) -> None:
        """Record that a panel acknowledged a map holding these bindings."""
        held = self._held.setdefault(entry_id, {})
        changed = False
        for trigger, action in bindings.items():
            if runs_in_home_assistant(action) and action not in held.get(trigger, ()):
                held.setdefault(trigger, set()).add(action)
                changed = True
        if changed:
            self._store.async_delay_save(self._data, 1)

    def _settings(self) -> dict[str, Any]:
        return {"logs": self._logs, "gestures": {"bindings": self._gestures}}

    async def async_load(self) -> None:
        """Load the Store, migrating the old log policy Store the first time."""
        raw = await self._store.async_load()
        if isinstance(raw, dict) and self._adopt(raw):
            # The new Store was read back from disk, so the old one is no
            # longer needed. Removed here, never in the run that migrated:
            # Home Assistant logs a failed write and returns, so only a
            # later read proves the new Store exists.
            await Store(self._hass, 1, LEGACY_LOGS_KEY).async_remove()
            return
        if raw is not None:
            _LOGGER.warning("Ignoring invalid saved shared settings")
        legacy = Store[dict[str, Any]](self._hass, 1, LEGACY_LOGS_KEY)
        old = await legacy.async_load()
        logs = deepcopy(DEFAULT_LOGS)
        if old is not None:
            try:
                logs = _valid_logs(old)
            except vol.Invalid, AttributeError, TypeError:
                _LOGGER.warning("Ignoring invalid saved panel log policy")
        self._logs = logs
        self._revision = 1
        await self._async_save()

    def _adopt(self, raw: dict[str, Any]) -> bool:
        installation, revision = raw.get("installation"), raw.get("revision")
        settings = raw.get("settings")
        if (
            not isinstance(installation, str)
            or len(installation) != 32
            or type(revision) is not int
            or revision < 1
            or not isinstance(settings, dict)
        ):
            return False
        try:
            logs = _valid_logs(settings.get("logs"))
        except vol.Invalid, AttributeError, TypeError:
            return False
        gestures = settings.get("gestures")
        self._gestures = normalized_bindings(
            gestures.get("bindings") if isinstance(gestures, dict) else None
        )
        self._held = _held(raw.get("gesture_grants"))
        self._installation, self._revision, self._logs = installation, revision, logs
        return True

    def _data(self) -> dict[str, Any]:
        return {
            "installation": self._installation,
            "revision": self._revision,
            "settings": deepcopy(self._settings()),
            # Never delivered: only Panel Assistant checks a reported action.
            "gesture_grants": {
                entry_id: {
                    trigger: sorted(actions) for trigger, actions in triggers.items()
                }
                for entry_id, triggers in self._held.items()
            },
        }

    async def _async_save(self) -> None:
        await self._store.async_save(self._data())

    async def async_set_logs(self, policy: dict[str, Any]) -> bool:
        """Save a new fleet log policy and deliver it; False when unchanged."""
        policy = _valid_logs(policy)
        if policy == self._logs:
            return False
        self._logs = policy
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=True)
        return True

    async def async_set_gesture(self, trigger: str, action: str) -> bool:
        """Bind one trigger for every panel and deliver it; False when unchanged."""
        bindings = normalized_bindings({**self._gestures, trigger: action})
        if bindings == self._gestures:
            return False
        self._gestures = bindings
        self._revision += 1
        await self._async_save()
        self._deliver(logs_changed=False)
        return True

    @callback
    def _deliver(self, *, logs_changed: bool) -> None:
        """Give every live panel the current revision, or a reconnect.

        Only a log policy change reconnects a panel: its log grant is the one
        value a hello also carries. A gesture change reaches panels that offer
        shared settings and leaves every other session alone.
        """
        from .panel_logs import async_get_log_router

        sources = async_get_log_router(self._hass).sources()
        sessions = async_get_sessions(self._hass)
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            session = sessions.get(entry.entry_id)
            if session is None:
                continue
            if logs_changed and "logs" in session.capabilities:
                # Batches are filtered against the new floors from now on.
                session.log_sources = dict(sources)
            if _served(session):
                self._send(session, reconnect_on_failure=logs_changed)
            elif logs_changed and "logs" in session.capabilities:
                sessions.close(session, REASON_LOG_POLICY_CHANGED)

    @callback
    def converge(self, session: PanelSession) -> None:
        """After hello: send the current revision when the panel's differs."""
        offer = session.shared_settings_offer
        if offer is None or not _served(session):
            return
        if offer.get("id") == self.token and offer.get("revision") == self._revision:
            session.shared_settings_applied = self._revision
            self._took(session.entry_id, self._gestures)
            return
        # The hello's own log grant is already current, so a failure here
        # needs no reconnect: the panel tries again at its next hello.
        self._send(session, reconnect_on_failure=False)

    @callback
    def _send(self, session: PanelSession, *, reconnect_on_failure: bool) -> None:
        args: dict[str, Any] = {
            "id": self.token,
            "revision": self._revision,
            # A panel ignores a key it does not know, so every panel is sent
            # the gesture map; only a panel holding logs is sent its grant.
            "settings": {"gestures": self.gestures},
        }
        if "logs" in session.capabilities:
            args["settings"]["logs"] = {"sources": dict(session.log_sources)}
        self._hass.async_create_background_task(
            self._async_send(session, args, reconnect_on_failure),
            f"{DOMAIN} shared settings",
        )

    async def _async_send(
        self,
        session: PanelSession,
        args: dict[str, Any],
        reconnect_on_failure: bool,
    ) -> None:
        def accepted(outcome: CommandOutcome) -> bool:
            return (
                outcome.outcome == OUTCOME_APPLIED
                and isinstance(outcome.result, dict)
                and outcome.result.get("id") == args["id"]
                and outcome.result.get("revision") == args["revision"]
            )

        @callback
        def answered(outcome: CommandOutcome) -> None:
            # As the panel's answer arrives, before any gesture it sends next
            # can be handled: the map it took is its grant from then on.
            if accepted(outcome):
                self._took(session.entry_id, args["settings"]["gestures"]["bindings"])

        applied = False
        try:
            outcome: CommandOutcome | None = await async_manage_outcome(
                self._hass,
                session,
                OP_APPLY,
                COMMAND_TIMEOUT,
                on_outcome=answered,
                args=args,
            )
        except HomeAssistantError:
            outcome = None
        if outcome is not None and accepted(outcome):
            applied = True
            if args["revision"] > (session.shared_settings_applied or 0):
                session.shared_settings_applied = args["revision"]
        if (
            applied
            or session.shared_settings_applied == self._revision
            # A newer revision was sent after this one; its answer decides.
            or args["revision"] != self._revision
        ):
            return
        _LOGGER.debug(
            "Panel %s did not apply shared settings revision %s",
            session.entry_id,
            args["revision"],
        )
        sessions = async_get_sessions(self._hass)
        if (
            reconnect_on_failure
            and sessions.get(session.entry_id) is session
            and "logs" in session.capabilities
        ):
            sessions.close(session, REASON_LOG_POLICY_CHANGED)


def _served(session: PanelSession) -> bool:
    return session.shared_settings_offer is not None and session_manages(session)


@callback
def async_get_shared_settings(hass: HomeAssistant) -> SharedSettings:
    """Return the installation's shared settings, loaded at domain setup."""
    shared: SharedSettings = hass.data[DOMAIN][DATA_SHARED_SETTINGS]
    return shared


async def async_setup_shared_settings(hass: HomeAssistant) -> None:
    """Load (or migrate) shared settings before any hello is answered."""
    shared = SharedSettings(hass)
    await shared.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_SHARED_SETTINGS] = shared
