"""The WebView leg of an owner-started panel update, with one combined Repair."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from secrets import token_hex
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .client_errors import CannotConnectError, InvalidResponseError
from .const import CONF_TRANSPORT_USER_ID, CONF_WEBVIEW_DISMISSED, DOMAIN
from .issue_ids import panel_failure_issue_id
from .panel_operations import claim_panel_operation, release_panel_operation
from .repairs_failure import async_failure_events, async_record_update_failure
from .status import PanelStatus
from .transport_sessions import (
    PanelSession,
    async_get_sessions,
    async_manage,
    session_manages,
)
from .webview import (
    ACTIVE_STATES,
    WEBVIEW_HOST,
    WebViewPolicy,
    WebViewStatus,
    candidate_refusal,
    download_cause_text,
    parse_webview,
    resolve_webview_policy,
)
from .webview_ownership import async_mirror_and_ack_webview_ownership
from .webview_supply import SupplyError, async_offer_webview

_LOGGER = logging.getLogger(__name__)
# How long the first read waits for a restarting app to reconnect, leaving
# the rest of the step's budget for the HTTP fallback.
RECONNECT_WAIT = 90.0
_DATA_LAST_TRANSACTION = "webview_last_transaction"
_APK_INCOMPATIBILITY_CAUSES = frozenset(
    {"unsupported_abi", "different_provider", "unsupported_sdk"}
)


def webview_policy_for_entry(
    hass: HomeAssistant, entry_id: str, profile_id: str | None
) -> WebViewPolicy:
    """Resolve the panel's WebView ABI/provider/ceiling policy from its profile."""
    return resolve_webview_policy(hass, entry_id, profile_id)


def webview_offer_ready(
    hass: HomeAssistant, entry: ConfigEntry | None, observation: WebViewStatus | None
) -> bool:
    """The panel offers a WebView Panel Assistant may install now.

    One rule for the update entity's WebView offer and the modern floor Repair:
    a bound panel, an eligible candidate within its profile, and no WebView
    work running or left unfinished.
    """
    return (
        entry is not None
        and bool(entry.data.get(CONF_TRANSPORT_USER_ID))
        and observation is not None
        and observation.supported
        and observation.eligible
        and observation.candidate_sha256 is not None
        and observation.transaction_state in (None, "installed")
        and candidate_refusal(
            observation,
            webview_policy_for_entry(hass, entry.entry_id, observation.profile_id),
        )
        is None
    )


async def _async_try_mirror_ownership(
    hass: HomeAssistant,
    ownership: object,
    *,
    entry: ConfigEntry,
    client: Any = None,
) -> None:
    """Best-effort durable mirror+ack; full disk keeps mirror_pending safely."""
    try:
        await async_mirror_and_ack_webview_ownership(
            hass, ownership, entry=entry, client=client
        )
    except Exception:
        _LOGGER.debug(
            "WebView ownership mirror skipped for %s", entry.title, exc_info=True
        )


async def async_reconcile_webview_issue(
    hass: HomeAssistant, entry: ConfigEntry, status: PanelStatus
) -> None:
    """Recover attempted provider work into the combined Repair, without installing.

    An eligible candidate alone is not a job: only installing a new panel app or
    retrying its unfinished bundle authorizes a provider attempt. First-install
    and older integration attempts already have a durable panel transaction.
    """
    # The coordinator imports this module before device helpers are initialised.
    observation = status.webview
    if observation is not None:
        # Kept through a status read that fails, for Clear error.
        _last_transactions(hass)[entry.entry_id] = observation.request_id
        if observation.ownership is not None:
            client = getattr(getattr(entry, "runtime_data", None), "client", None)
            await _async_try_mirror_ownership(
                hass, observation.ownership, entry=entry, client=client
            )
    if (
        CONF_TRANSPORT_USER_ID not in entry.data
        or observation is None
        # A running install is not a failure; only an ended one needs the owner.
        or not (
            observation.needs_attention
            or (
                observation.transaction_state == "submitted_unknown"
                and not observation.settled
            )
        )
        or observation.transaction_state in ACTIVE_STATES
        or observation.transaction_state is None
        # Unpublished WebView files: the app update completed with a WARNING.
        or observation.download_unpublished
    ):
        return
    if (
        observation.request_id is not None
        and entry.data.get(CONF_WEBVIEW_DISMISSED) == observation.request_id
    ):
        # The owner cleared the Repair for this very transaction.
        return
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    events = await async_failure_events(hass, issue_id)
    # Looked up before the claim, which turns the panel's action buttons unavailable.
    if any(event.get("kind") == "update" for event in events):
        return
    if not claim_panel_operation(hass, entry.entry_id):
        return
    try:
        await async_record_update_failure(
            hass,
            entry.entry_id,
            entry.title,
            None,
            HomeAssistantError(
                "The app is installed; its WebView update is unfinished",
                translation_domain=DOMAIN,
                translation_key="update_webview_unfinished",
            ),
            webview_pending=True,
        )
    finally:
        release_panel_operation(hass, entry.entry_id)


def _last_transactions(hass: HomeAssistant) -> dict[str, str | None]:
    """Each entry's WebView transaction from the last status that was read."""
    transactions: dict[str, str | None] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _DATA_LAST_TRANSACTION, {}
    )
    return transactions


@callback
def async_dismiss_webview_transaction(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The owner cleared a Repair for an unfinished WebView step alone.

    The transaction in the last status read from the panel stays cleared, so
    Finish setting up can run; a different transaction raises the Repair again.
    """
    request_id = _last_transactions(hass).get(entry.entry_id)
    if request_id is not None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_WEBVIEW_DISMISSED: request_id}
        )


async def async_read_webview_transaction(entry: ConfigEntry) -> None:
    """Read the panel's status after an attempt replaced its WebView transaction."""
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    refresh = getattr(coordinator, "async_refresh", None)
    if refresh is not None:
        await refresh()


async def async_update_webview(
    hass: HomeAssistant, entry_id: str, *, allow_legacy: bool = False
) -> str | None:
    """Observe once, submit an exact eligible pin once, then only observe.

    The caller owns the existing panel-operation claim. A missing WebView status
    is compatible with older apps; known work requires the same paired identity.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        return "entry_removed"
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    user_id, did = entry.data.get(CONF_TRANSPORT_USER_ID), entry.unique_id
    if not user_id:
        return None if allow_legacy else "webview_unavailable"
    if coordinator is None:
        return "webview_unavailable"

    def session() -> PanelSession | None:
        current = async_get_sessions(hass).get(entry_id)
        if (
            hass.config_entries.async_get_entry(entry_id) is not entry
            or not user_id
            or entry.data.get(CONF_TRANSPORT_USER_ID) != user_id
            or entry.unique_id != did
            or getattr(getattr(entry, "runtime_data", None), "coordinator", None)
            is not coordinator
            or (
                current is not None
                and (current.did != did or current.user_id != user_id)
            )
        ):
            raise ValueError("panel_unavailable")
        return current if session_manages(current) else None

    async def observe() -> WebViewStatus:
        current = session()
        if current is None:
            raise ConnectionError("panel_reconnecting")
        observed = parse_webview(await async_manage(hass, current, "webview.observe"))
        session()
        if observed.ownership is not None:
            await _async_try_mirror_ownership(hass, observed.ownership, entry=entry)
        return observed

    # Set once the panel holds WebView work: an install this step submitted,
    # or one already running or unsure when the step looked.
    pending = False
    # The WebView file Home Assistant holds for the panel while this step runs.
    held = contextlib.AsyncExitStack()
    # Why Home Assistant could not supply the file; None if it did or did not try.
    supply_cause: str | None = None
    try:
        async with asyncio.timeout(120) as contact_deadline:
            # The successor app owns the profile. Its authenticated native read
            # also works on panels whose HTTP listener is unreachable.
            try:
                # The app just restarted into its new build; give its session
                # time to come back before falling back to HTTP.
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(RECONNECT_WAIT):
                        while session() is None:  # noqa: ASYNC110 - no event to wait on
                            await asyncio.sleep(1)
                status = await observe()
            except (
                HomeAssistantError,
                CannotConnectError,
                InvalidResponseError,
                ConnectionError,
            ):
                if not allow_legacy:
                    raise
                fresh = await coordinator.client.async_get_status()
                session()
                if fresh.webview is None:
                    # Older apps omit the additive contract entirely.
                    return None
                if fresh.webview.ownership is not None:
                    await _async_try_mirror_ownership(
                        hass,
                        fresh.webview.ownership,
                        entry=entry,
                        client=coordinator.client,
                    )
                pending = fresh.webview.transaction_state in ACTIVE_STATES | {
                    "submitted_unknown"
                }
                if not fresh.webview.needs_attention and not pending:
                    return None
                raise
            pending = status.transaction_state in ACTIVE_STATES | {"submitted_unknown"}
            if (
                status.reason == "current"
                and status.supported
                and status.candidate_sha256
                and status.transaction_state not in ACTIVE_STATES
            ):
                return None
            if (
                status.transaction_state not in ACTIVE_STATES
                and status.supported
                and status.eligible
                and status.candidate_sha256
            ):

                def resolve_live_policy() -> WebViewPolicy:
                    return webview_policy_for_entry(hass, entry_id, status.profile_id)

                policy = resolve_live_policy()
                if mismatch := candidate_refusal(status, policy):
                    _LOGGER.warning(
                        "%s WebView candidate %s refused for %s (%s)",
                        entry.title,
                        status.candidate_sha256,
                        status.profile_id or "panel",
                        mismatch,
                    )
                    return mismatch
                # The panel reads a request's arguments only from args.
                args: dict[str, Any] = {
                    "request_id": f"pa-update-{token_hex(16)}",
                    "artifact_sha256": status.candidate_sha256,
                }
                if status.accepts_blob and status.candidate_size:
                    # A panel that may reach only Home Assistant gets the file
                    # from it. The download is progress, not lost contact.
                    contact_deadline.reschedule(None)
                    try:
                        args["blob"] = await held.enter_async_context(
                            async_offer_webview(
                                hass,
                                entry_id,
                                status.candidate_sha256,
                                status.candidate_size,
                                policy_resolver=resolve_live_policy,
                                supported_abis=status.supported_abis,
                                expected_package=status.candidate_package
                                or status.provider_package,
                            )
                        )
                    except SupplyError as err:
                        if err.cause in _APK_INCOMPATIBILITY_CAUSES:
                            _LOGGER.warning(
                                "%s WebView APK %s refused before delivery for %s (%s)",
                                entry.title,
                                status.candidate_sha256,
                                status.profile_id or "panel",
                                err.cause,
                            )
                            return err.cause
                        # The panel still tries panel-assistant.io itself.
                        supply_cause = err.cause
                    contact_deadline.reschedule(asyncio.get_running_loop().time() + 120)
                    if mismatch := candidate_refusal(status, resolve_live_policy()):
                        _LOGGER.warning(
                            "%s WebView candidate %s refused before delivery "
                            "for %s (%s)",
                            entry.title,
                            status.candidate_sha256,
                            status.profile_id or "panel",
                            mismatch,
                        )
                        return mismatch
                current = session()
                if current is None:
                    raise ConnectionError("panel_reconnecting")
                pending = True
                status = parse_webview(
                    await async_manage(hass, current, "webview.install", args=args)
                )
                session()
                if status.ownership is not None:
                    await _async_try_mirror_ownership(
                        hass, status.ownership, entry=entry
                    )
            # A received active transaction is progress, however long its
            # download or install takes. Only lost observation is bounded.
            contact_deadline.reschedule(asyncio.get_running_loop().time() + 120)
            while status.transaction_state in ACTIVE_STATES:
                await asyncio.sleep(1)
                try:
                    status = await observe()
                    contact_deadline.reschedule(asyncio.get_running_loop().time() + 120)
                except (
                    HomeAssistantError,
                    CannotConnectError,
                    InvalidResponseError,
                    ConnectionError,
                ):
                    session()
                    continue
            if status.download_unpublished:
                # The WebView files are not published for this panel yet; the
                # app update itself is complete.
                _LOGGER.warning(
                    "%s could not download its WebView update %s because the "
                    "files are not published yet; the WebView was not installed",
                    entry.title,
                    status.candidate_sha256,
                )
                return "webview_download_deferred"
            if status.download_failed:
                # A Repair follows; the log names what stopped the file.
                _LOGGER.warning(
                    "%s could not download its WebView update %s: %s; %s. Allow "
                    "Home Assistant to reach https://%s, then retry from the "
                    "Repair",
                    entry.title,
                    status.candidate_sha256,
                    download_cause_text(status.transaction_cause),
                    _supply_text(status, supply_cause),
                    WEBVIEW_HOST,
                )
            return None if status.settled else "webview_deferred"
    except Exception as err:
        # An accepted request may have lost its answer. The durable panel record
        # owns the outcome; a later explicit retry observes before resubmitting.
        # With no WebView work on the panel, or once this panel left the entry,
        # nothing is pending that the entry still owns.
        retired = isinstance(err, ValueError) and str(err) == "panel_unavailable"
        if pending and not retired:
            _LOGGER.warning(
                "%s did not finish its WebView update: %s",
                entry.title,
                repr(err),
            )
            return "webview_deferred"
        return "webview_unavailable"
    finally:
        await held.aclose()


def _supply_text(status: WebViewStatus, supply_cause: str | None) -> str:
    """Say what Home Assistant's own copy of the file did, for the log."""
    if supply_cause is not None:
        return (
            "Home Assistant could not download it either: "
            f"{download_cause_text(supply_cause)}"
        )
    if status.transaction_supplied in {"unavailable", "mismatch"}:
        return (
            "the panel could not take Home Assistant's copy "
            f"({status.transaction_supplied})"
        )
    if not status.accepts_blob:
        return "this panel app cannot take the file from Home Assistant"
    return "Home Assistant did not offer its copy"
