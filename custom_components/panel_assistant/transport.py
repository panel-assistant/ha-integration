"""Native panel transport over Home Assistant's own WebSocket.

A panel signs in to Home Assistant with its own account and calls the
``panel_assistant/*`` commands below. ``hello`` is both the handshake and the
subscription that will carry commands, so the subscription's lifetime is the
session: when the connection closes, Home Assistant unsubscribes it, and that
is the signal that the panel is gone.

Everything a panel sends is untrusted. Each message is validated and bounded
(see ``transport_protocol.py``) before anything is stored. Established-session
handlers schedule bounded log delivery without blocking the socket. A moved
legacy panel must complete bounded health
verification before its hello can grant a session.

This integration owns every panel's entities: the panel reports its state
here, the native entities render it (see ``native.py``), and the panel's
commands are sent on the session, each waited for until its outcome (see
``transport_sessions.py``). A removed entry's panel is told so (see
``removed_panels.py``). This module itself writes no device registry entry.

An entry not yet bound to an account is bound by the first ``hello`` for its
panel's identity from a live account that is not one of Home Assistant's own,
so an install never stops to ask. Every other account's ``hello`` is refused;
one from another live account raises a Repairs issue, and only an administrator
confirming it moves the panel to that account (see ``transport_binding.py``).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Collection
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
from homeassistant.auth import EVENT_USER_REMOVED
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import ERR_INVALID_FORMAT
from homeassistant.components.websocket_api.decorators import (
    async_response,
    websocket_command,
)
from homeassistant.components.websocket_api.messages import event_message
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .behaviour_settings import BEHAVIOUR
from .bluetooth_proxy import (
    PanelConnections,
    async_get_bluetooth_proxies,
    hello_grant,
    switch_off,
    switch_on,
)
from .const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    INTEGRATION_VERSION,
    help_url,
)
from .const import (
    PROTOCOL_MAX as PROTOCOL_MAX,
)
from .const import (
    PROTOCOL_MIN as PROTOCOL_MIN,
)
from .contract import catalogue_entry, catalogue_entry_for_channel
from .entity_filter_documents import async_panel_scope_changed
from .entity_filter_observations import native_filter_transport_selected
from .ha_certificate import async_get_ha_certificates
from .ha_facts import async_get_ha_facts, ws_area
from .ha_url import (
    DATA_INSTANCE_ID,
    async_connection_urls,
    async_panel_alternate_urls,
)
from .identity_records import (
    CONF_IDENTITY_PENDING,
    CONF_LEGACY_DID,
    _panel_did,
    _reported_did,
    has_local_account_custody,
    is_installation,
)
from .install_jobs import async_get_install_job_manager
from .lifecycle import DATA_LIFECYCLE, valid_restart_times
from .local_account_transport import (
    async_activate_local_account,
    async_bind_local_account,
    async_local_account_hello,
    is_active_managed_grant,
    is_replaced_setup_grant,
    panel_auth_matches,
)
from .log_policy import validate_policy
from .native import shown_elsewhere
from .panel_names import panel_display_name
from .presence_sources import async_get_presence_sources
from .profile_convergence import async_get_profile_convergence
from .refused_hellos import (
    async_forget_refused_hello,
    async_note_call,
    async_record_refused_hello,
)
from .repairs_not_signed_in import async_check_managed_users
from .rest_api_fallback import async_fallback_public_key
from .runtime import (
    DATA_REMOVED_PANELS,
    async_get_log_router,
    async_get_shared_settings,
)
from .support_report import async_send_support_report
from .transport_binding import (
    _may_ask_to_bind,
    async_bind_user,
    async_delete_binding_issue,
    async_raise_binding_issue,
    async_record_binding_request,
    async_unbind_user,
)
from .transport_protocol import (
    _VALUE_VALIDATORS,
    CAPABILITY_ENTITY_FILTER,
    CAPABILITY_LOCAL_ADB,
    CAPABILITY_LOCAL_ADB_COMMANDS,
    CAPABILITY_MANAGEMENT,
    CAPABILITY_NOTIFICATION_RICH,
    CAPABILITY_REST_API_OPTIONAL,
    CAPABILITY_VOICE,
    CAPABILITY_VOICE_STREAM_SESSION,
    COMMAND_RESULT_SCHEMA,
    ERR_BLUETOOTH_NOT_GRANTED,
    ERR_ENTRY_REMOVED,
    ERR_INVALID_VALUE,
    ERR_PANEL_IDENTITY_UNAVAILABLE,
    ERR_PANEL_USER_MISMATCH,
    ERR_PROTOCOL_UNSUPPORTED,
    ERR_SEND_FAILED,
    ERR_SESSION_UNKNOWN,
    ERR_SUPPORT_REPORT_NOT_GRANTED,
    ERR_UNKNOWN_CHANNEL,
    ERR_UNKNOWN_PANEL,
    ERR_WAKE_CLIP_INVALID,
    ERR_WAKE_CLIP_STORE_FAILED,
    ERR_WAKE_CLIPS_NOT_GRANTED,
    FEATURE_HA_TRUSTED_CERTIFICATES,
    HELLO_SCHEMA,
    KNOWN_CAPABILITIES,
    MANAGED_PROFILES_VERSION,
    OUTCOME_PENDING_APPROVAL,
    REASON_SUPERSEDED,
    REASON_USER_REMOVED,
    REPORT_BLE_SCHEMA,
    REPORT_EVENT_SCHEMA,
    REPORT_GATT_SCHEMA,
    REPORT_LOG_SCHEMA,
    REPORT_STATE_SCHEMA,
    REPORT_WAKE_CLIP_SCHEMA,
    RESTART_NOTICE_SCHEMA,
    SEND_SUPPORT_REPORT_SCHEMA,
    STATE_KNOWN,
    SUPPORT_REPORT_VERSION,
    SYNC_FULL_BEGIN,
    SYNC_FULL_END,
    ValueRejected,
    _validate_attributes,
    validate_wake_clip,
)
from .transport_sessions import (
    CommandOutcome,
    Observation,
    PanelSession,
    PendingCommand,
    async_get_sessions,
    async_sidebar_changed,
    signal_event,
    signal_gesture,
    signal_native_removed,
    signal_observations,
)
from .update_policy import overlaps, policy_for
from .voice_stream import async_get_voice_stream
from .volume_number import async_retire_volume_number
from .wake_clips import WakeClipUploadFailed, async_get_wake_clips

if TYPE_CHECKING:
    from .removed_panels import RemovedPanels

_LOGGER = logging.getLogger(__name__)

ISSUE_MERGED_PANEL_IDENTITY: Final = "merged_panel_identity"


# ---------------------------------------------------------------------------
# The channels a panel cannot serve. A hello that lists a channel as
# unsupported, the panel's explicit statement that it cannot serve it, removes
# that channel's native entity; a channel merely missing from one session is
# only unavailable.


@callback
def async_remove_unsupported_channels(
    hass: HomeAssistant, entry: ConfigEntry, did: str, channels: Collection[str]
) -> None:
    """Remove this panel's native entity of each channel it cannot serve.

    Only this integration's own entry for the channel's native unique ID is
    looked up, under this panel identity and this config entry: an MQTT
    entity, another identity's entity and another entry's entity are never
    found. A channel the catalogue does not know removes nothing.
    """
    registry = er.async_get(hass)
    removed: set[str] = set()
    for channel in channels:
        if (match := catalogue_entry_for_channel(channel)) is None:
            continue
        catalogue, suffix = match
        unique_id = f"{did}_{suffix}"
        entity_id = registry.async_get_entity_id(
            catalogue["platform"], DOMAIN, unique_id
        )
        if entity_id is None:
            continue
        item = registry.async_get(entity_id)
        if item is None or item.config_entry_id != entry.entry_id:
            continue
        # Their routes come and go (a root probe that timed out, an accessibility
        # service not yet bound after an update), so the entity is kept, unavailable.
        if channel in {"reboot", "reload", "back", "restart_app"}:
            continue
        registry.async_remove(entity_id)
        removed.add(unique_id)
    if removed:
        # So that a later hello describing the channel again adds its entity.
        async_dispatcher_send(
            hass, signal_native_removed(entry.entry_id), frozenset(removed)
        )


# ---------------------------------------------------------------------------
# Command handlers. All synchronous, so they run in arrival order.


def _removed_panels(hass: HomeAssistant) -> RemovedPanels | None:
    """Return the identities of panels whose entry was removed."""
    removed: RemovedPanels | None = hass.data.get(DOMAIN, {}).get(DATA_REMOVED_PANELS)
    return removed


def _entry_for_did(hass: HomeAssistant, did: str) -> ConfigEntry | None:
    """Return the one loaded entry for a panel identity, never a guess.

    An entry whose panel has answered health with this identity outranks one
    that only remembers it: a stale duplicate left behind by an earlier
    re-add, now loaded with its dead address rather than held in retry, must
    not make the panel's live entry ambiguous. Two entries whose panels both
    answer with one identity are still refused, as cloned panels always were.
    """
    matches = [
        entry
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        if _panel_did(entry) == did
    ]
    if len(matches) > 1:
        answering = [entry for entry in matches if _reported_did(entry) == did]
        if len(answering) == 1:
            return answering[0]
        # Two entries whose panels both answered with this identity are
        # clones, or one is a duplicate whose address has since died while
        # it kept its last snapshot; a hello cannot tell those apart, so
        # neither is guessed. Preferring the one still polling would bind a
        # clone's session to the other clone's entry when its address is down.
        raise SharedPanelIdentityError(matches)
    return matches[0] if matches else None


class SharedPanelIdentityError(Exception):
    """Several loaded panel entries claim the identity in one hello."""

    def __init__(self, entries: list[ConfigEntry]) -> None:
        super().__init__("Several panel entries report one identity")
        self.entries = entries


def merged_identity_issue_id(did: str) -> str:
    """Return the one Repairs issue ID for a shared panel identity."""
    return f"{ISSUE_MERGED_PANEL_IDENTITY}_{did}"


@callback
def async_raise_merged_identity_issue(
    hass: HomeAssistant, did: str, entries: list[ConfigEntry]
) -> None:
    """Tell the user which panel entries report one device identity."""
    panels = ", ".join(sorted(panel_display_name(hass, entry) for entry in entries))
    ir.async_create_issue(
        hass,
        DOMAIN,
        merged_identity_issue_id(did),
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_MERGED_PANEL_IDENTITY,
        learn_more_url=help_url("repair", issue=ISSUE_MERGED_PANEL_IDENTITY),
        translation_placeholders={
            "panels": panels,
            "integration_url": "/config/integrations/integration/panel_assistant",
            "learn_more_url": help_url("repair", issue=ISSUE_MERGED_PANEL_IDENTITY),
        },
        # Its report describes each of the panels that share the identity.
        # Issue data holds scalars only: the entry IDs, comma-separated.
        data={"entry_ids": ",".join(sorted(entry.entry_id for entry in entries))},
    )


@callback
def async_delete_merged_identity_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the shared-identity issue when an entry no longer conflicts."""
    if (did := _panel_did(entry)) is not None:
        ir.async_delete_issue(hass, DOMAIN, merged_identity_issue_id(did))


@callback
@websocket_command(vol.All(HELLO_SCHEMA))
def ws_hello(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Accept a panel session; its subscription will carry commands."""
    did = msg["did"]
    if did is None:
        connection.send_error(
            msg["id"],
            ERR_PANEL_IDENTITY_UNAVAILABLE,
            "The panel has no identity to open a session with.",
        )
        return

    async_note_call(hass, did)
    requested = msg["protocol"]
    high = min(requested["max"], PROTOCOL_MAX)
    if not overlaps(requested["min"], requested["max"]):
        _follow_refused_panel(hass, connection, msg)
        connection.send_error(
            msg["id"],
            ERR_PROTOCOL_UNSUPPORTED,
            "No protocol version in common.",
            # Core sends placeholders only with a key. The panel renders the
            # text from its own catalogue; this names the code, not a string.
            translation_key=ERR_PROTOCOL_UNSUPPORTED,
            translation_domain=DOMAIN,
            translation_placeholders={
                "panel_min": str(requested["min"]),
                "panel_max": str(requested["max"]),
                "integration_min": str(PROTOCOL_MIN),
                "integration_max": str(PROTOCOL_MAX),
            },
        )
        return

    try:
        entry = _entry_for_did(hass, did)
    except SharedPanelIdentityError as err:
        _LOGGER.warning("Several panel entries report one identity; refusing hello")
        async_raise_merged_identity_issue(hass, did, err.entries)
        connection.send_error(
            msg["id"],
            ERR_UNKNOWN_PANEL,
            "Several panel entries report this identity.",
        )
        return
    removed = _removed_panels(hass)
    if entry is None:
        _follow_refused_panel(hass, connection, msg)
        # An entry added again that failed setup still owns the panel, which then
        # retries as an unknown panel rather than slowly as a removed one.
        held = any(
            _panel_did(other) == did
            for other in hass.config_entries.async_entries(DOMAIN)
        )
        code = (
            ERR_ENTRY_REMOVED
            if removed is not None and did in removed and not held
            else ERR_UNKNOWN_PANEL
        )
        if _may_ask_to_bind(hass, connection):
            proof = msg.get("readd_setup_proof") if code == ERR_ENTRY_REMOVED else None
            async_record_binding_request(
                hass,
                did,
                connection.user.id,
                setup_proof=proof,
                refresh_id=connection.refresh_token_id if proof is not None else None,
            )
        if not held:
            # An entry that is not loaded yet, or is disabled, is not news.
            async_record_refused_hello(
                hass,
                did,
                code,
                tuple(msg.get("addresses", ())),
                connection.remote if isinstance(connection.remote, str) else None,
            )
        if code == ERR_ENTRY_REMOVED:
            connection.send_error(
                msg["id"], ERR_ENTRY_REMOVED, "The panel's entry was removed."
            )
            return
        connection.send_error(
            msg["id"], ERR_UNKNOWN_PANEL, "No loaded panel entry has this identity."
        )
        return

    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    endpoint_mismatch = getattr(coordinator, "identity_mismatch", False)
    user_id = connection.user.id
    refresh_id = connection.refresh_token_id
    authenticated = panel_auth_matches(hass, entry, user_id, refresh_id)
    recover_endpoint = (
        endpoint_mismatch
        and authenticated
        and is_active_managed_grant(hass, entry, user_id, refresh_id)
    )
    if (
        entry.data.get(CONF_IDENTITY_PENDING) is not None
        or (endpoint_mismatch and not recover_endpoint)
        or not is_installation(entry)
    ):
        connection.send_error(
            msg["id"],
            ERR_UNKNOWN_PANEL,
            "The panel identity is not confirmed at this endpoint.",
        )
        return
    bound_id = entry.data.get(CONF_TRANSPORT_USER_ID)
    if not authenticated:
        former_setup = is_replaced_setup_grant(hass, entry, user_id, refresh_id)
        may_ask = (
            (bound_id != user_id or former_setup)
            and _may_ask_to_bind(hass, connection)
            and (
                not former_setup or async_get_sessions(hass).get(entry.entry_id) is None
            )
        )
        fresh_setup = (
            is_installation(entry)
            and entry.unique_id == entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) == did
            and entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID) is None
        )
        if (
            bound_id is None
            and may_ask
            and (fresh_setup or not has_local_account_custody(entry))
        ):
            # A new panel is bound to the account it signs in as, so an install
            # never stops to ask. Only another account asking for a bound panel
            # goes to an administrator.
            async_bind_user(hass, entry, user_id, preserve_setup=fresh_setup)
        else:
            if may_ask:
                async_raise_binding_issue(
                    hass, entry, user_id, former_setup=former_setup
                )
            connection.send_error(
                msg["id"],
                ERR_PANEL_USER_MISMATCH,
                "An administrator has not confirmed this user for this panel.",
            )
            return
    local_adb = (
        "local_adb" in msg["capabilities"] and "management" in msg["capabilities"]
    )
    if (
        local_adb
        or recover_endpoint
        or entry.data.get(CONF_TRANSPORT_USER_ID) != user_id
        or (removed is not None and removed.managed(did))
    ):
        task = hass.async_create_task(
            _accept_pending_hello(
                hass, connection, msg, entry, high, local_adb, recover_endpoint
            ),
            eager_start=False,
        )
        cancel = task.cancel
        connection.subscriptions[msg["id"]] = cancel

        def finished(_task: asyncio.Task[None]) -> None:
            if connection.subscriptions.get(msg["id"]) is cancel:
                connection.subscriptions.pop(msg["id"])

        task.add_done_callback(finished)
    else:
        _accept_hello(hass, connection, msg, entry, high)


async def _accept_pending_hello(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    entry: ConfigEntry,
    high: int,
    local_adb: bool,
    recover_endpoint: bool,
) -> None:
    """Complete any asynchronous admission required for this authenticated hello."""
    # Registering the pending subscription precedes this task's first turn.
    # Core can now cancel it on socket teardown or explicit unsubscribe.
    pending = connection.subscriptions.get(msg["id"])
    if pending is None:
        return
    user_id = connection.user.id
    refresh_id = connection.refresh_token_id

    def admitted(*, checking_endpoint: bool = False) -> bool:
        """Use the current loaded entry and binding after intervening I/O."""
        if connection.subscriptions.get(msg["id"]) is not pending:
            return False
        try:
            current = _entry_for_did(hass, msg["did"])
        except SharedPanelIdentityError:
            return False
        return (
            current is entry
            and entry.data.get(CONF_IDENTITY_PENDING) is None
            and is_installation(entry)
            and panel_auth_matches(hass, entry, user_id, refresh_id)
            and (
                (
                    checking_endpoint
                    and is_active_managed_grant(hass, entry, user_id, refresh_id)
                )
                or not getattr(
                    getattr(getattr(entry, "runtime_data", None), "coordinator", None),
                    "identity_mismatch",
                    False,
                )
            )
        )

    if not admitted(checking_endpoint=recover_endpoint):
        connection.send_error(msg["id"], ERR_UNKNOWN_PANEL, "Panel admission changed.")
        return
    if recover_endpoint:
        coordinator = entry.runtime_data.coordinator
        recovered = await coordinator.async_recover_managed_hello(
            entry,
            msg["did"],
            connection.remote if isinstance(connection.remote, str) else None,
            tuple(msg.get("addresses", ())),
            msg.get("http_port"),
            lambda: admitted(checking_endpoint=True),
        )
        if not recovered or not admitted():
            if connection.subscriptions.get(msg["id"]) is pending:
                connection.send_error(
                    msg["id"], ERR_UNKNOWN_PANEL, "The panel endpoint is unverified."
                )
            return
    if entry.data.get(CONF_TRANSPORT_USER_ID) != user_id and not (
        await async_activate_local_account(hass, entry, user_id, refresh_id)
    ):
        if connection.subscriptions.get(msg["id"]) is pending:
            connection.send_error(
                msg["id"], ERR_SESSION_UNKNOWN, "The panel account is not ready."
            )
        return
    allowed = not local_adb
    if local_adb and connection.subscriptions.get(msg["id"]) is pending:
        # Read install custody before granting a channel that can close ADB.
        try:
            async with asyncio.timeout(10):
                manager = await async_get_install_job_manager(hass)
                jobs = await manager.async_list()
            address = entry.data.get("address")
            allowed = not any(
                not receipt.is_terminal
                and address in (receipt.target.address, receipt.target.pinned_address)
                for receipt in jobs
            )
        except Exception:
            _LOGGER.debug(
                "Local panel commands deferred while install custody is unreadable"
            )
    # Accepting hello consumes the panel's staged recovery proof. Let it retry
    # until Core's delayed save makes this exact replacement recoverable.
    removed = _removed_panels(hass)
    removal_record = None
    if removed is not None and removed.managed(msg["did"]):
        removal_record = await removed.async_confirm_replacement(
            entry.entry_id, msg["did"]
        )
        if removal_record is None:
            if connection.subscriptions.get(msg["id"]) is pending:
                connection.send_error(
                    msg["id"], ERR_UNKNOWN_PANEL, "The panel entry is not ready."
                )
            return
    if not admitted():
        if connection.subscriptions.get(msg["id"]) is pending:
            connection.send_error(
                msg["id"], ERR_UNKNOWN_PANEL, "Panel admission changed."
            )
        return
    if entry.data.get(
        CONF_TRANSPORT_USER_ID
    ) != user_id and not async_bind_local_account(hass, entry, user_id, refresh_id):
        connection.send_error(
            msg["id"], ERR_SESSION_UNKNOWN, "The panel account is not ready."
        )
        return
    accepted = _accept_hello(
        hass, connection, msg, entry, high, local_adb_allowed=allowed
    )
    if accepted and removed is not None and removal_record is not None:
        await removed.async_retire_replacement(msg["did"], removal_record)


@callback
def _follow_refused_panel(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Tell a panel's poll where the panel is, though its hello was refused.

    An app too old for a session is served over HTTP, so a panel whose address
    changed is reachable only through what its hello says. A panel no entry
    knows may be one reinstalled under a new identity, so every entry that
    can link a reinstall is told. Only the account bound to an entry is heard,
    and the poll still proves the identity, or the link, there.
    """

    try:
        entry = _entry_for_did(hass, msg["did"])
    except SharedPanelIdentityError:
        return
    entries = (
        [entry]
        if entry is not None
        else [
            other
            for other in hass.config_entries.async_loaded_entries(DOMAIN)
            if CONF_LEGACY_DID in other.data
        ]
    )
    for candidate in entries:
        if has_local_account_custody(candidate) or not panel_auth_matches(
            hass, candidate, connection.user.id, connection.refresh_token_id
        ):
            continue
        coordinator = getattr(
            getattr(candidate, "runtime_data", None), "coordinator", None
        )
        if coordinator is not None:
            coordinator.async_follow_refused_hello(
                msg["did"],
                connection.remote if isinstance(connection.remote, str) else None,
                tuple(msg.get("addresses", ())),
            )


@callback
def _accept_hello(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
    entry: ConfigEntry,
    high: int,
    *,
    local_adb_allowed: bool = True,
) -> bool:
    """Grant a session only after synchronous admission or completed address proof."""
    did = msg["did"]
    user_id = connection.user.id
    async_forget_refused_hello(hass, did)
    async_delete_merged_identity_issue(hass, entry)
    refresh_id = connection.refresh_token_id
    async_delete_binding_issue(
        hass,
        entry.entry_id,
        user_id,
        also_former_setup=is_active_managed_grant(hass, entry, user_id, refresh_id),
    )

    # Every capability this integration implements that the panel offered.
    offered = frozenset(msg["capabilities"])
    capabilities = KNOWN_CAPABILITIES.intersection(offered)
    if "management" not in capabilities or not local_adb_allowed:
        capabilities -= {"local_adb"}
    if "local_adb" not in capabilities:
        # Typed helper commands travel only on the local channel itself.
        capabilities -= {CAPABILITY_LOCAL_ADB_COMMANDS}
    voice_stream = async_get_voice_stream(hass)
    stream_offer = msg.get("voice_stream_session", {})
    stream_client_id = stream_offer.get("client_id")
    speaker_ready = stream_offer.get("speaker_ready") is True
    playback_receipt = stream_offer.get("playback_receipt") is True
    if stream_client_id is None or voice_stream is None:
        capabilities -= {CAPABILITY_VOICE_STREAM_SESSION}
    descriptors = {item["channel"]: item for item in msg["channels"]}
    unknown = frozenset(
        channel
        for channel, descriptor in descriptors.items()
        if catalogue_entry(descriptor) is None
    )
    # A channel the hello also describes is served, whatever it claims.
    unsupported = frozenset(msg["unsupported"]).difference(descriptors)
    # The entry was found by this very identity, so the entities removed are
    # this panel's own.
    retired_entities = [
        ("image", "camera_snapshot"),
        ("update", "ha_companion_update"),
    ]
    if (
        "camera_enabled" in descriptors
        and "camera_enabled" not in unknown
        and descriptors["camera_enabled"]["platform"] == "camera"
    ) or "camera_enabled" in unsupported:
        retired_entities.append(("switch", "camera_enabled"))
    registry = er.async_get(hass)
    for platform, suffix in retired_entities:
        legacy_id = registry.async_get_entity_id(platform, DOMAIN, f"{did}_{suffix}")
        if (
            legacy_id is not None
            and (legacy := registry.async_get(legacy_id)) is not None
            and legacy.config_entry_id == entry.entry_id
        ):
            registry.async_remove(legacy_id)
            async_dispatcher_send(
                hass,
                signal_native_removed(entry.entry_id),
                frozenset({legacy.unique_id}),
            )
    if shown_elsewhere("volume", descriptors, unknown):
        async_retire_volume_number(hass, entry, did)
    async_remove_unsupported_channels(hass, entry, did, unsupported)
    if (
        CAPABILITY_ENTITY_FILTER in offered
        and "management" in capabilities
        and native_filter_transport_selected(hass, entry.entry_id)
    ):
        capabilities |= {CAPABILITY_ENTITY_FILTER}
    session = PanelSession(
        entry_id=entry.entry_id,
        did=did,
        token=secrets.token_urlsafe(24),
        connection=connection,
        subscription_id=msg["id"],
        user_id=user_id,
        app_version=msg["app"]["version"],
        app_version_code=msg["app"]["version_code"],
        contract_digest=msg["contract_digest"],
        capabilities=capabilities,
        descriptors=descriptors,
        opened_at=dt_util.utcnow(),
        remote=connection.remote if isinstance(connection.remote, str) else None,
        addresses=tuple(msg.get("addresses", ())),
        http_port=msg.get("http_port"),
        unknown_channels=unknown,
        local_adb_deferred=not local_adb_allowed,
        shared_settings_offer=msg.get("shared_settings"),
        managed_profiles_offer=msg.get("managed_profiles"),
        support_report=msg.get("support_report") is not None,
        wake_clips=type(msg.get("wake_clips")) is int and msg["wake_clips"] == 1,
        restart_times=valid_restart_times(msg.get("restart_times")),
        features=frozenset(msg["features"]),
        notification_audio=(
            CAPABILITY_NOTIFICATION_RICH in capabilities
            and msg.get("notification_audio") is True
        ),
        screen_access=msg.get("screen_access"),
        voice_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("voice_central")) is int
            and msg["voice_central"] == 1
        ),
        renderer_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("renderer_central")) is int
            and msg["renderer_central"] == 1
        ),
        system_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("system_central")) is int
            and msg["system_central"] == 1
        ),
        bluetooth_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("bluetooth_central")) is int
            and msg["bluetooth_central"] == 1
        ),
        assist_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("assist_central")) is int
            and msg["assist_central"] == 1
        ),
        behaviour_central=(
            CAPABILITY_MANAGEMENT in capabilities
            and type(msg.get("behaviour_central")) is int
            and msg["behaviour_central"] == 1
        ),
    )
    if (bluetooth := msg.get("bluetooth")) is not None and (
        grant := hello_grant(hass, entry.entry_id, bluetooth, did)
    ) is not None:
        session.bluetooth_source = grant["source"]
        if "gatt" in bluetooth and CAPABILITY_MANAGEMENT in capabilities:
            session.bluetooth_connections = PanelConnections(hass, session)
    result: dict[str, Any] = {
        "protocol": high,
        "session": session.token,
        # Optional on the wire: the panel finds its own device, (DOMAIN, entry_id),
        # from this and probes the entity registry only when it is absent.
        "entry_id": entry.entry_id,
        "capabilities": sorted(capabilities),
        "integration": {"version": INTEGRATION_VERSION},
        "lifecycle": hass.data[DOMAIN][DATA_LIFECYCLE].snapshot(),
        "update_policy": policy_for(),
        "connection": {
            "instance_id": hass.data[DOMAIN][DATA_INSTANCE_ID],
            "user_id": user_id,
            "urls": async_connection_urls(hass, connection.user),
            # Beside `urls`, which an older app refuses when it holds more than four.
            "local_urls": async_panel_alternate_urls(hass, None, private_only=True),
        },
        # Unknown descriptors are accepted too, but render nothing.
        "channels": {"accepted": len(descriptors), "unknown": sorted(unknown)},
    }

    result["ha"] = async_get_ha_facts(hass).hello(session, connection.user)
    # The panel may move its own device (see ``ws_area``).
    result["area_command"] = True

    presence = async_get_presence_sources(hass)
    if (stated := presence.hello(session, msg.get("presence"))) is not None:
        result["presence"] = stated
    if (lit := presence.lights.hello(session, msg.get("lights"))) is not None:
        result["lights"] = lit
    if (count := hass.data[DOMAIN][DATA_LIFECYCLE].entity_count()) is not None:
        result["expected_entity_count"] = count
    if session.bluetooth_source is not None:
        result["bluetooth"] = {"version": 1, "source": session.bluetooth_source}
        if session.bluetooth_connections is not None:
            result["bluetooth"]["gatt"] = 1
    if CAPABILITY_VOICE in capabilities:
        # Optional result fields keep legacy hello capability limits intact.
        result["voice_run_pipeline"] = True
        # The panel may send what a person says at it (see ``broadcast.py``).
        result["broadcast_audio"] = True
    if CAPABILITY_VOICE_STREAM_SESSION in capabilities:
        assert voice_stream is not None and stream_client_id is not None
        session.voice_stream_client_id = stream_client_id
        result["voice_stream_session"] = voice_stream.grant(
            stream_client_id,
            entry.entry_id,
            speaker_ready=speaker_ready,
            playback_receipt=playback_receipt,
        )
    if "logs" in capabilities:
        session.app_package = msg["app"].get("package", session.app_package)
        session.log_sources = async_get_log_router(hass).sources()
        result["logs"] = {"sources": dict(session.log_sources)}
        offered_logs = msg.get("logs", {})
        if offered_logs.get("reliable") == 1 and "stream" in offered_logs:
            session.log_stream = offered_logs["stream"]
            result["logs"].update(reliable=1, stream=session.log_stream)
        saved_sink = offered_logs.get("saved_sink")
        if saved_sink and saved_sink["enabled"]:
            with suppress(vol.Invalid):
                session.saved_log_sink = validate_policy(
                    {
                        "destination": {
                            key: saved_sink[key] for key in ("protocol", "host", "port")
                        },
                        "sources": {},
                    }
                )["destination"]
    sessions = async_get_sessions(hass)
    sessions.open(session)
    if CAPABILITY_ENTITY_FILTER in session.capabilities and (
        sessions.get(entry.entry_id) is not session
        or not native_filter_transport_selected(hass, entry.entry_id)
    ):
        sessions.close(session, REASON_SUPERSEDED)
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return False
    if session.voice_stream_client_id is not None:
        assert voice_stream is not None
        voice_stream.attach(
            session.token,
            session.voice_stream_client_id,
            partial(_send_event, connection, msg["id"]),
            speaker_ready=speaker_ready,
            playback_receipt=playback_receipt,
        )
    if (
        msg.get("rest_api_fallback") == 1
        and {CAPABILITY_MANAGEMENT, CAPABILITY_REST_API_OPTIONAL} <= capabilities
        and entry.unique_id == did
    ):
        result["rest_api_fallback_key"] = async_fallback_public_key(
            hass, entry, user_id
        )
        if (
            CAPABILITY_LOCAL_ADB in capabilities
            and FEATURE_HA_TRUSTED_CERTIFICATES in session.features
        ):
            result["ha_certificate_recovery"] = True
    if session.managed_profiles_offer is not None:
        # The offer keeps only the version this integration implements.
        result["managed_profiles"] = {"version": MANAGED_PROFILES_VERSION}
    if session.support_report:
        # The offer keeps only the version this integration implements.
        result["support_report"] = {"version": SUPPORT_REPORT_VERSION}
    if session.wake_clips:
        result["wake_clips"] = 1
    connection.send_result(msg["id"], result)
    async_local_account_hello(hass, entry, session)

    async_get_shared_settings(hass).converge(session)
    presence.converge(session)
    presence.lights.converge(session)

    async_get_ha_certificates(hass).deliver(session)

    if (profiles := async_get_profile_convergence(hass)) is not None:
        profiles.changed(session.entry_id)
    return True


def _send_event(
    connection: ActiveConnection, subscription_id: int, event: dict[str, Any]
) -> None:
    connection.send_message(event_message(subscription_id, event))


@callback
@websocket_command(REPORT_LOG_SCHEMA)
def ws_report_log(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Admit one log batch on its authenticated current session."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    async_get_log_router(hass).accept(session, msg)


@websocket_command(SEND_SUPPORT_REPORT_SCHEMA)
@async_response
async def ws_send_support_report(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Upload the support report a panel rendered, for a panel with no internet."""
    from hashlib import sha256

    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    if not session.support_report:
        connection.send_error(
            msg["id"],
            ERR_SUPPORT_REPORT_NOT_GRANTED,
            "Support reports were not granted.",
        )
        return
    body: str = msg["report"]

    async def record(_reference: str) -> None:
        """The panel shows the reference; nothing is kept here."""

    # A repeated send of the same report shares one upload.
    key = ("panel_report", session.entry_id, sha256(body.encode("utf-8")).hexdigest())
    reference = await async_send_support_report(hass, key, body, record)
    if reference is None:
        connection.send_error(
            msg["id"], ERR_SEND_FAILED, "The report could not be sent."
        )
        return
    connection.send_result(msg["id"], {"id": reference})


@websocket_command(REPORT_WAKE_CLIP_SCHEMA)
@async_response
async def ws_report_wake_clip(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Take one wake clip a panel recorded, answering stored only once on disk.

    The first report opens an upload slot; the second, naming it after the
    panel's upload, stores the clip.
    """
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    if not session.wake_clips:
        connection.send_error(
            msg["id"], ERR_WAKE_CLIPS_NOT_GRANTED, "Wake clips were not granted."
        )
        return
    try:
        metadata, size, upload = validate_wake_clip(msg)
    except vol.Invalid as err:
        connection.send_error(msg["id"], ERR_WAKE_CLIP_INVALID, str(err))
        return
    clips = async_get_wake_clips(hass)
    try:
        if upload is None:
            result = await clips.async_offer(session.entry_id, metadata, size)
        else:
            result = {"clip": metadata["clip"], "stored": True}
            if await clips.async_finish(session.entry_id, metadata, size, upload):
                result["duplicate"] = True
    except vol.Invalid as err:
        connection.send_error(msg["id"], ERR_WAKE_CLIP_INVALID, str(err))
        return
    except LookupError:
        # The panel was removed while this socket stayed open.
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    except WakeClipUploadFailed:
        connection.send_error(
            msg["id"], ERR_WAKE_CLIP_STORE_FAILED, "No upload is waiting for the clip."
        )
        return
    except OSError as err:
        _LOGGER.warning("A wake clip could not be stored: %r", err)
        connection.send_error(
            msg["id"], ERR_WAKE_CLIP_STORE_FAILED, "The clip could not be stored."
        )
        return
    connection.send_result(msg["id"], result)


@websocket_command(vol.All(REPORT_BLE_SCHEMA))
@async_response
async def ws_report_ble(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Feed one advertisement batch to the panel's remote Bluetooth scanner."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    if session.bluetooth_source is None:
        connection.send_error(
            msg["id"], ERR_BLUETOOTH_NOT_GRANTED, "Bluetooth was not granted."
        )
        return
    # A batch is dropped, not refused, unless the owner's switch is seen on.
    if switch_on(session):
        try:
            await async_get_bluetooth_proxies(hass).async_accept(session, msg)
        except Exception:
            # Answered all the same: an unanswered batch ends the panel's session.
            _LOGGER.exception("A panel's Bluetooth batch could not be delivered")
    connection.send_result(msg["id"], {})


@callback
@websocket_command(vol.All(REPORT_GATT_SCHEMA))
def ws_report_gatt(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Follow the panel's Bluetooth connections and what their devices sent."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    if session.bluetooth_connections is None:
        connection.send_error(
            msg["id"], ERR_BLUETOOTH_NOT_GRANTED, "Bluetooth was not granted."
        )
        return
    session.bluetooth_connections.report(msg)
    connection.send_result(msg["id"], {})


@callback
@websocket_command(vol.All(REPORT_STATE_SCHEMA))
def ws_report_state(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Validate and store a batch of observations, then acknowledge it."""
    sessions = async_get_sessions(hass)
    session = sessions.for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return

    sync = msg["sync"]
    # A retried full_end after a completed sync is harmless and accepted.
    if (
        sync == SYNC_FULL_END
        and not session.full_sync_begun
        and not session.full_sync_complete
    ):
        connection.send_error(
            msg["id"],
            ERR_INVALID_FORMAT,
            "A full sync must begin before it ends.",
        )
        return

    rejected: list[dict[str, str]] = []
    accepted: set[str] = set()
    now = dt_util.utcnow()
    for observation in msg["observations"]:
        channel = observation["channel"]
        descriptor = session.descriptors.get(channel)
        if descriptor is None or descriptor["platform"] not in _VALUE_VALIDATORS:
            rejected.append({"channel": channel, "code": ERR_UNKNOWN_CHANNEL})
            continue
        try:
            if observation["state"] == STATE_KNOWN:
                value = _VALUE_VALIDATORS[descriptor["platform"]](
                    observation["value"], descriptor
                )
                attributes = _validate_attributes(observation.get("attributes"))
            else:
                value, attributes = None, {}
        except ValueRejected as err:
            rejected.append({"channel": channel, "code": str(err)})
            # Only described channels are remembered: they are bounded, and
            # undescribed names are whatever the panel chose to send.
            session.rejections[channel] = str(err)
            continue
        session.rejections.pop(channel, None)
        accepted.add(channel)
        session.observations[channel] = Observation(
            state=observation["state"],
            value=value,
            attributes=attributes,
            refresh=observation["refresh"],
            received_at=now,
            reason=observation.get("reason"),
        )
    if "bluetooth_proxy" in accepted:
        if switch_off(session):
            async_get_bluetooth_proxies(hass).remove(session.entry_id)
        # The All panels card names the panels that are on but not listening.
        async_sidebar_changed(hass, "bluetooth")
    if not accepted.isdisjoint(BEHAVIOUR.keys):
        # A setting changed on the panel is its own: the All panels card names it.
        async_sidebar_changed(hass, BEHAVIOUR.name)
    if "home_dashboard" in accepted:
        async_panel_scope_changed(hass, session)
    session.rejected_observations += len(rejected)
    if accepted:
        async_dispatcher_send(
            hass, signal_observations(session.entry_id), frozenset(accepted)
        )

    if sync == SYNC_FULL_BEGIN:
        session.full_sync_begun = True
    elif sync == SYNC_FULL_END:
        session.full_sync_begun = False
        if not session.full_sync_complete:
            session.full_sync_complete = True
            sessions.mark_changed(session)
    connection.send_result(msg["id"], {"rejected": rejected})


@callback
@websocket_command(vol.All(RESTART_NOTICE_SCHEMA))
def ws_restart_notice(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Record a deliberate restart from the panel's current session."""
    sessions = async_get_sessions(hass)
    session = sessions.for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    sessions.set_restart_notice(
        session.entry_id, msg["scope"], msg["reason"], msg["expected_back_ms"]
    )
    connection.send_result(msg["id"], {})


@callback
@websocket_command(vol.All(REPORT_EVENT_SCHEMA))
def ws_report_event(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Acknowledge one transient event, counting each event ID once per session."""
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    descriptor = session.descriptors.get(msg["channel"])
    if descriptor is None or descriptor["platform"] != "event":
        connection.send_error(msg["id"], ERR_UNKNOWN_CHANNEL, "Not an event channel.")
        return
    if not session.full_sync_complete:
        # Not counted, so the panel's retry after its full sync still fires.
        connection.send_error(
            msg["id"], ERR_INVALID_FORMAT, "Events wait for the full sync."
        )
        return
    options = descriptor["options"]
    if options is not None and msg["event_type"] not in options:
        connection.send_error(msg["id"], ERR_INVALID_VALUE, "Unknown event type.")
        return
    # A repeat, or any ID not above the last one counted, is acknowledged again
    # but never counted twice.
    if msg["event_id"] > session.last_event_id:
        session.last_event_id = msg["event_id"]
        session.events_received += 1
        # Only a counted event reaches an entity, so a retry never fires twice.
        async_dispatcher_send(
            hass, signal_event(session.entry_id), msg["channel"], msg["event_type"]
        )
        if msg["channel"] == "gesture":
            async_dispatcher_send(
                hass,
                signal_gesture(session.entry_id),
                msg["event_type"],
                msg.get("action"),
                session.user_id,
            )
    connection.send_result(msg["id"])


def _record_outcome(
    session: PanelSession, command: PendingCommand, msg: dict[str, Any], late: bool
) -> None:
    session.count(msg["outcome"])
    if late:
        session.count("late")
    session.recent_outcomes.append(
        {
            "channel": command.channel,
            "outcome": msg["outcome"],
            "code": msg.get("code"),
            "late": late,
            "at": dt_util.utcnow().isoformat(),
        }
    )


@callback
@websocket_command(COMMAND_RESULT_SCHEMA)
def ws_command_result(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Resolve a sent command with the outcome the panel reports.

    Synchronous, so outcomes apply in arrival order. A result for a command
    that is not waiting for one, such as a repeat or an interim outcome after
    the final one, is acknowledged and changes nothing.
    """
    session = async_get_sessions(hass).for_request(msg["session"], connection)
    if session is None:
        connection.send_error(msg["id"], ERR_SESSION_UNKNOWN, "No such session.")
        return
    command_id = msg["command_id"]
    late = False
    command = session.pending.get(command_id)
    if command is None and (command := session.late.get(command_id)) is not None:
        late = True
    if command is None or (
        msg["outcome"] == OUTCOME_PENDING_APPROVAL and command.approval_pending
    ):
        session.count("ignored")
        connection.send_result(msg["id"])
        return

    _record_outcome(session, command, msg, late)
    if command.on_reply is not None:
        command.on_reply()
    if msg["outcome"] == OUTCOME_PENDING_APPROVAL:
        command.approval_pending = True
        prompts = async_get_sessions(hass).approval_prompts
        prompts[session.entry_id] = prompts.get(session.entry_id, 0) + 1
        if command.on_interim is not None:
            command.on_interim()
    else:
        outcome = CommandOutcome(
            msg["outcome"],
            msg.get("code"),
            msg.get("result"),
            msg.get("status"),
            msg.get("headers"),
        )
        if late:
            del session.late[command_id]
        else:
            del session.pending[command_id]
            if not command.future.done():
                command.future.set_result(outcome)
        observer, command.on_outcome = command.on_outcome, None
        if observer is not None:
            observer(outcome)
        if late:
            command.settle()
    connection.send_result(msg["id"])


@callback
def async_setup_transport(hass: HomeAssistant) -> None:
    """Register the commands once for the domain, never per entry."""
    async_get_sessions(hass)
    websocket_api.async_register_command(hass, ws_hello)
    websocket_api.async_register_command(hass, ws_area)
    websocket_api.async_register_command(hass, ws_report_state)
    websocket_api.async_register_command(hass, ws_report_log)
    websocket_api.async_register_command(hass, ws_send_support_report)
    websocket_api.async_register_command(hass, ws_report_wake_clip)
    websocket_api.async_register_command(hass, ws_report_ble)
    websocket_api.async_register_command(hass, ws_report_gatt)
    websocket_api.async_register_command(hass, ws_restart_notice)
    websocket_api.async_register_command(hass, ws_report_event)
    websocket_api.async_register_command(hass, ws_command_result)

    @callback
    def _user_removed(event: Event[Any]) -> None:
        # Revoke the user's sessions and withdraw its requests to bind. Clear
        # its panels' bindings so another live account can bind them on hello.
        user_id = event.data.get("user_id")
        if not isinstance(user_id, str):
            return
        async_get_sessions(hass).close_user(user_id, REASON_USER_REMOVED)
        # The config entry can outlive the enrollment journal.
        hass.async_create_task(async_check_managed_users(hass))
        for entry in hass.config_entries.async_entries(DOMAIN):
            async_delete_binding_issue(hass, entry.entry_id, user_id)
            if entry.data.get(
                CONF_TRANSPORT_USER_ID
            ) == user_id and not has_local_account_custody(entry):
                async_unbind_user(hass, entry)

    hass.bus.async_listen(EVENT_USER_REMOVED, _user_removed)
