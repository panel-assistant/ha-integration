"""The ha-paneld integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from . import vendor_recovery
from .artifact_cache import sweep_artifact_cache
from .blob import async_get_blobs
from .bluetooth_proxy import DATA_BLUETOOTH_PROXIES, async_get_bluetooth_proxies
from .broadcast import async_setup_broadcast
from .browser_delivery import async_register_browser_delivery
from .browser_panel import async_register_browser_panel
from .build_feed import BuildFeedError, normalize_feed_url
from .calls import async_setup_calls
from .central_settings import async_setup_central
from .client import (
    HaPaneldClient,
    PanelHealth,
    async_panel_clientsession,
    normalize_address,
)
from .const import CONF_AUTHORITY, CONF_DEVICE_SETUP, DEVICE_SETUP_ADOPT, DOMAIN
from .coordinator import HaPaneldDataUpdateCoordinator
from .device import (
    async_follow_panel_name,
    async_refresh_panel_device,
    async_settle_install_area_on_edit,
    panel_device_info,
    panel_reported_name,
)
from .device_profiles import async_setup_device_profiles
from .device_setup import OWED_INSTALL, async_follow_update_repairs, async_mark_owed
from .device_setup import async_forget_entry as async_forget_device_setup
from .device_setup import async_reconcile as async_reconcile_device_setup
from .embed import (
    REASON_ENTRY_UNLOADED as EMBED_ENTRY_UNLOADED,
)
from .embed import (
    STATE_UNREACHABLE,
    async_get_embed_sessions,
    async_setup_embed,
    panel_state,
)
from .entity_filter_admin import async_setup_filter_admin
from .entity_filter_documents import async_setup_filter_documents
from .entity_filter_runtime import async_setup_filter_runtime
from .entity_filter_store import DATA_DOCUMENTS
from .entry_issues import (
    async_delete_entry_issues,
    async_follow_disabled_entries,
    async_reconcile_issues,
)
from .feed_coordinator import CONF_BUILD_FEED, BuildFeedCoordinator
from .frontend_floor import async_load_modern_floor
from .gesture_actions import async_follow_gestures, async_setup_gestures
from .ha_certificate import async_get_ha_certificates
from .ha_facts import async_get_ha_facts
from .ha_url import async_setup_connection_info
from .identity_records import CONF_MOVE, _panel_did
from .install_artifacts import register_feed_download_host
from .install_executor import (
    async_get_install_executor,
    async_resume_loaded_install_jobs,
)
from .issue_ids import (
    async_clear_foreign_ha_issue,
    async_dismiss_removal_notification,
    foreign_ha_issue_id,
)
from .known_panel_search import (
    async_get_known_panel_search,
    async_setup_known_panel_search,
)
from .lifecycle import async_setup_lifecycle
from .local_account import async_local_accounts
from .local_https import CONF_LOCAL_HTTPS, async_setup_local_https_settings
from .native import CONF_NATIVE_ENTITIES, NATIVE_ONLY_PLATFORMS
from .notifications import (
    async_add_notify_target,
    async_remove_notify_target,
    async_setup_notification_callbacks,
)
from .overview import async_setup_overview
from .panel_backup import async_setup_panel_backups
from .panel_backup_reclaim import async_follow_reclaim
from .panel_backup_sweep import PanelBackupChangeWatch, async_setup_panel_backup_sweep
from .panel_backup_ws import async_setup_panel_backup_ws
from .panel_logs import async_setup_panel_logs
from .panel_names import panel_display_name
from .panel_storage import async_get_panel_storage, async_setup_panel_storage
from .panel_updates import async_setup_panel_updates
from .presence_sources import (
    async_get_presence_sources,
    async_setup_presence_commands,
)
from .profile_convergence import async_get_profile_convergence
from .profile_runtime import async_setup_profile_runtime
from .removed_panels import (
    async_forget_removed_panel,
    async_load_removed_panels,
)
from .repairs_microphone import async_delete_microphone_issue
from .repairs_not_signed_in import (
    async_check_managed_users,
    async_delete_not_signed_in_issue,
    async_evaluate_not_signed_in,
)
from .repairs_offline import async_clear_offline
from .repairs_previous_apps import async_follow_previous_apps
from .repairs_restart import async_setup_restart_check
from .repairs_restore import async_reconcile_restore_issue
from .repairs_upgrade import (
    async_evaluate_app_too_old,
    async_evaluate_old_app,
)
from .replacement import async_finish_identity
from .rest_api_fallback import current_fallback_credentials, paired_session_required
from .runtime import (
    DATA_BUILD_FEED,
    DATA_PANEL_LOGS,
    DATA_PROFILES,
    HaPaneldConfigEntry,
    HaPaneldRuntimeData,
    PanelSnapshot,
    async_get_filter_runtime,
    async_get_panel_backups,
)
from .session_carrier import SessionCarrier
from .shelly_overlay import async_delete_shelly_overlay_issue
from .sidebar_report import async_setup_sidebar_report
from .transport import async_delete_merged_identity_issue, async_setup_transport
from .transport_binding import async_discard_binding_request
from .transport_protocol import REASON_ENTRY_UNLOADED
from .transport_sessions import async_get_sessions
from .ui_relay import async_setup_ui_relay
from .update_coordinator import PanelUpdateCoordinator, PanelUpdateSnapshot
from .voice import async_setup_voice
from .voice_commands import async_setup_voice_commands
from .voice_platform import async_follow_voice, async_load_voice, satellite_known
from .voice_settings import async_setup_voice_settings
from .voice_stream import async_get_voice_stream, async_setup_voice_stream
from .wake_clips import async_get_wake_clips, async_setup_wake_clips
from .wake_words import async_delete_wake_word_issues
from .webview_ownership import async_adopt_pending_webview_ownership

PLATFORMS = [Platform.SENSOR, Platform.UPDATE, *NATIVE_ONLY_PLATFORMS]
# Panels are config entries. YAML can configure an optional build feed. The legacy
# native_entities key is ignored, local_https is imported once into the
# integration's options, and entity_filter_entries is ignored because every panel
# that offers the capability now uses the central entity filter without enrolment.
CONF_ENTITY_FILTER_ENTRIES = "entity_filter_entries"
CONFIG_SCHEMA = vol.Schema(
    {
        vol.Optional(DOMAIN): vol.All(
            cv.deprecated(CONF_ENTITY_FILTER_ENTRIES),
            cv.deprecated(CONF_LOCAL_HTTPS),
            vol.Schema(
                {
                    vol.Optional(CONF_BUILD_FEED): cv.string,
                    vol.Optional(CONF_LOCAL_HTTPS): cv.boolean,
                    vol.Optional(CONF_NATIVE_ENTITIES): cv.boolean,
                    vol.Optional(CONF_ENTITY_FILTER_ENTRIES): [
                        vol.All(str, vol.Length(min=1, max=64))
                    ],
                }
            ),
        )
    },
    extra=vol.ALLOW_EXTRA,
)
_LOGGER = logging.getLogger(__name__)

# How long a panel's entry setup waits for its first answer before carrying on
# without it, so Home Assistant's start is not held by a panel that is off or
# hung. From the Home Assistant host, the slowest full first read of a fleet
# panel (health, then status) took 1.15 s; this is about twice that, so a busy
# start still gets its answer before the entities are first written. Without
# the bound, a panel that accepts the connection and never answers held its
# entry, and with it Home Assistant's start, for 11.6 s (two 5 s request
# timeouts plus address recovery). The read itself carries on in the
# background and its answer updates the entities when it arrives.
FIRST_ANSWER_WAIT_SECONDS = 2.5
DATA_SETUP_TIMES = "setup_times"


@dataclass(slots=True)
class _SetupTimes:
    """Panel Assistant's own setup time at this start, for its one log line."""

    shared: float | None = None
    # Entry ID -> seconds its setup took; entries set up side by side.
    entries: dict[str, float] = field(default_factory=dict)
    # Entries whose panel had not answered within FIRST_ANSWER_WAIT_SECONDS.
    unanswered: set[str] = field(default_factory=set)
    slowest_await: str = ""
    await_seconds: float = 0.0
    scheduling: str = ""

    async def wait(self, stage: str, job: Awaitable[object]) -> None:
        """Measure wall time, including scheduling, only across this await."""
        start = monotonic()
        await job
        elapsed = monotonic() - start
        if elapsed > self.await_seconds:
            self.slowest_await = stage
            self.await_seconds = elapsed

    @contextmanager
    def sample_scheduling(self, loop: asyncio.AbstractEventLoop) -> Iterator[None]:
        """Sample contention once a second through Core's ten-second warning.

        One outstanding clock read at most. Never await it or add it to Core's
        tracked startup jobs. The samples overlap the awaits and each other.
        """
        lag = 0.0
        dispatch: float | None = None
        probe: asyncio.Future[float] | None = None
        sent = 0.0
        samples = 0
        timer: asyncio.TimerHandle

        def collect() -> None:
            nonlocal dispatch, probe
            if probe is not None and probe.done():
                if not probe.cancelled() and probe.exception() is None:
                    dispatch = max(dispatch or 0.0, probe.result() - sent)
                probe = None

        def sample() -> None:
            nonlocal lag, probe, sent, samples, timer
            lag = max(lag, loop.time() - timer.when())
            samples += 1
            collect()
            if probe is None:
                sent = monotonic()
                probe = loop.run_in_executor(None, monotonic)
            if samples < 10:
                timer = loop.call_later(1, sample)

        timer = loop.call_later(1, sample)
        try:
            yield
        finally:
            timer.cancel()
            if samples < 10:
                lag = max(lag, loop.time() - timer.when())
            collect()
            if samples or lag:
                delay = "unmeasured" if dispatch is None else f"{dispatch:.2f} s"
                if probe is not None:
                    probe.cancel()
                    delay += (
                        " (sample pending)"
                        if dispatch is None
                        else " (another sample pending)"
                    )
                self.scheduling = (
                    f", peak sampled loop lag {lag:.2f} s, executor dispatch {delay}"
                )


def _setup_times(hass: HomeAssistant) -> _SetupTimes | None:
    times: _SetupTimes | None = hass.data.get(DOMAIN, {}).get(DATA_SETUP_TIMES)
    return times


@callback
def _log_setup_time(hass: HomeAssistant) -> None:
    """Say once, when Home Assistant has started, what Panel Assistant cost it."""
    times = _setup_times(hass)
    if times is None or times.shared is None:
        return
    slowest = max(times.entries.values(), default=0.0)
    _LOGGER.info(
        "Panel Assistant set up in %.2f s (shared %.2f s, panels %d set up side by"
        " side, slowest panel %.2f s, not answered within %.1f s: %d,"
        " slowest shared await %s %.2f s%s)",
        times.shared + slowest,
        times.shared,
        len(times.entries),
        slowest,
        FIRST_ANSWER_WAIT_SECONDS,
        len(times.unanswered),
        times.slowest_await,
        times.await_seconds,
        times.scheduling,
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register browser delivery independently of panel config entries."""
    began = monotonic()
    times = _SetupTimes()
    if not hass.is_running:
        # Only a Home Assistant start gets the line; adding the integration
        # to a running instance is not a start.
        hass.data.setdefault(DOMAIN, {})[DATA_SETUP_TIMES] = times
        async_at_started(hass, _log_setup_time)
        with times.sample_scheduling(hass.loop):
            await _async_setup_shared(hass, config, times)
        times.shared = monotonic() - began
    else:
        await _async_setup_shared(hass, config, times)
    return True


async def _async_setup_shared(
    hass: HomeAssistant, config: ConfigType, times: _SetupTimes
) -> None:
    # Read once per run, before any panel's status sensor reports against it.
    await times.wait("frontend floor", async_load_modern_floor(hass, config))
    await times.wait(
        "artifact sweep", hass.async_add_executor_job(sweep_artifact_cache, hass)
    )
    if CONF_NATIVE_ENTITIES in config.get(DOMAIN, {}):
        _LOGGER.warning(
            "%s: %s is no longer used and can be removed: every panel talks to"
            " Panel Assistant over its own connection",
            DOMAIN,
            CONF_NATIVE_ENTITIES,
        )
    # Before the saved Repairs return, so a restored update Repair folds in
    # the setup Repair of the same panel.
    async_follow_update_repairs(hass)
    await times.wait("repairs", async_reconcile_issues(hass))
    async_follow_disabled_entries(hass)
    # Before the commands exist, so no hello is answered without them.
    await times.wait("removed panels", async_load_removed_panels(hass))
    await times.wait("panel storage", async_setup_panel_storage(hass))
    await times.wait("panel backups", async_setup_panel_backups(hass))
    async_setup_panel_backup_ws(hass)
    # Once started, so Home Assistant's own backup schedule can be read.
    async_at_started(hass, async_setup_panel_backup_sweep)

    async_setup_wake_clips(hass)
    await times.wait("connection info", async_setup_connection_info(hass))
    await times.wait("lifecycle", async_setup_lifecycle(hass))
    await times.wait("voice stream", async_setup_voice_stream(hass))
    async_setup_broadcast(hass)
    async_setup_calls(hass)
    await times.wait("panel logs", async_setup_panel_logs(hass))

    async_setup_gestures(hass)

    async_setup_voice_settings(hass)

    async_setup_central(hass)

    await times.wait("filter documents", async_setup_filter_documents(hass))
    await times.wait("filter admin", async_setup_filter_admin(hass))

    async_setup_filter_runtime(hass, enrolled=None)
    await times.wait("managed users", async_check_managed_users(hass))
    async_setup_transport(hass)
    async_setup_notification_callbacks(hass)
    async_setup_presence_commands(hass)
    async_setup_voice(hass)
    await times.wait("voice commands", async_setup_voice_commands(hass))
    async_setup_embed(hass)
    async_setup_sidebar_report(hass)
    async_setup_ui_relay(hass)
    async_setup_overview(hass)

    await times.wait("device profiles", async_setup_device_profiles(hass))
    await times.wait("profile runtime", async_setup_profile_runtime(hass))
    async_register_browser_delivery(hass)
    async_get_blobs(hass)
    await times.wait("browser panel", async_register_browser_panel(hass))
    await times.wait("restart check", async_setup_restart_check(hass))

    await times.wait("panel search", async_setup_known_panel_search(hass))

    await times.wait("panel updates", async_setup_panel_updates(hass))
    feed = config.get(DOMAIN, {}).get(CONF_BUILD_FEED)
    if feed is not None:
        try:
            feed_url = normalize_feed_url(feed)
        except BuildFeedError:
            _LOGGER.error(
                "Ignoring %s: it must be a plain https URL to a .json feed",
                CONF_BUILD_FEED,
            )
        else:
            if feed_url.host is not None:
                register_feed_download_host(feed_url.host)
            coordinator = BuildFeedCoordinator(hass, feed_url)
            hass.data.setdefault(DOMAIN, {})[DATA_BUILD_FEED] = coordinator
            hass.async_create_background_task(
                coordinator.async_refresh(), f"{DOMAIN} first build feed read"
            )
    await times.wait(
        "local HTTPS",
        async_setup_local_https_settings(
            hass, yaml_enabled=config.get(DOMAIN, {}).get(CONF_LOCAL_HTTPS)
        ),
    )
    # Last, so a resumed install downloads from the feed configured above. With
    # or without a configured panel: a first install a restart interrupted is
    # otherwise looked at by nothing until someone adds a panel.
    await times.wait("install jobs", _async_resume_install_jobs(hass))


async def _async_first_read(
    coordinator: HaPaneldDataUpdateCoordinator,
    update_coordinator: PanelUpdateCoordinator,
) -> None:
    """Read the panel's health and its local operation state side by side."""
    await asyncio.gather(
        coordinator.async_refresh(), update_coordinator.async_refresh()
    )


async def _async_wait_first_read(first_read: asyncio.Task[None]) -> bool:
    """Return whether the panel's first read finished within the bounded wait."""
    done, _ = await asyncio.wait({first_read}, timeout=FIRST_ANSWER_WAIT_SECONDS)
    return bool(done)


async def _async_after_late_first_read(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    coordinator: HaPaneldDataUpdateCoordinator,
    first_read: asyncio.Task[None],
    stored_address: str,
) -> None:
    """Do what setup does with a first answer that arrived after setup returned."""
    await first_read
    snapshot: PanelSnapshot | None = coordinator.data
    if snapshot is None:
        return
    if await _async_reconcile_install_receipt(
        hass, entry, stored_address, snapshot.health
    ):
        # Setup already looked for an owed pass and found none: raise it now.
        async_reconcile_device_setup(hass, entry)


async def _async_resume_install_jobs(hass: HomeAssistant) -> None:
    """Best-effort resume of the installs a restart left, once per domain start."""
    try:
        await async_resume_loaded_install_jobs(hass)
    except Exception:
        _LOGGER.warning("Unable to resume durable ha-paneld install jobs")


async def _async_reconcile_install_receipt(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    address: str,
    health: PanelHealth,
) -> bool:
    """Best-effort handoff for a healthy receipt left by a completed install.

    Return whether the panel is now owed its device setup pass.
    """
    try:
        executor = await async_get_install_executor(hass)
    except Exception:
        _LOGGER.warning("Unable to reconcile a durable ha-paneld install receipt")
        return False
    if await executor.async_reconcile_entry(entry.entry_id, address, health) is True:
        # The install was finished by this restart, not by its add flow, so
        # its device setup pass never started: the Repair asks for it.

        async_mark_owed(hass, entry, OWED_INSTALL)
        return True
    return False


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Drop the authority option and the channel record: every panel is native.

    A minor version, so Panel Assistant 0.9.0, which a panel never moved off
    MQTT must go back to, still loads the entry. The move record stays.
    Minor version 3 adds the device setup record.
    """
    if entry.version == 1 and entry.minor_version < 2:
        options = {
            key: value for key, value in entry.options.items() if key != CONF_AUTHORITY
        }
        data = {
            key: value
            for key, value in entry.data.items()
            if key != "supported_channels"
        }
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=2
        )
    if entry.version == 1 and entry.minor_version < 3:
        # Earlier versions ran the device admin claim and vendor setup on every
        # start, so a panel already set up has had them. Nothing is owed: only
        # its next install, update or a confirmed Repair runs them again.
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_DEVICE_SETUP: DEVICE_SETUP_ADOPT},
            minor_version=3,
        )
    if entry.version == 1 and entry.minor_version < 4:
        # RC installs and explicit choices wrote the same flag. Only the
        # running Panel Assistant release determines the update channel now.
        options = dict(entry.options)
        options.pop("prerelease_panel_builds", None)
        hass.config_entries.async_update_entry(entry, options=options, minor_version=4)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> bool:
    """Set up ha-paneld from a config entry."""
    began = monotonic()
    try:
        return await _async_setup_entry(hass, entry)
    finally:
        if (times := _setup_times(hass)) is not None and not hass.is_running:
            times.entries[entry.entry_id] = monotonic() - began


async def _async_setup_entry(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> bool:
    address = normalize_address(entry.data[CONF_ADDRESS])

    client = HaPaneldClient(
        async_panel_clientsession(hass),
        address,
        rest_api_fallback=lambda: current_fallback_credentials(hass, entry),
        session_required=lambda: (
            hass.config_entries.async_get_entry(entry.entry_id) is not entry
            or paired_session_required(entry)
        ),
    )
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)
    update_coordinator = PanelUpdateCoordinator(hass, client, entry.entry_id)
    # A stored address that does not answer is no reason to refuse the entry.
    # The panel may be connected, or about to connect, from somewhere else,
    # and only a loaded entry can accept its session, which is then what
    # repairs the address. The entities load unavailable and become available
    # on the first answer from either side. Setup waits a bounded time for
    # the poll's answer; a later one is handled where it lands, and a session
    # the panel opens meanwhile makes it available at once.
    entry.async_on_unload(lambda: async_clear_offline(hass, entry))
    first_read = entry.async_create_background_task(
        hass,
        _async_first_read(coordinator, update_coordinator),
        f"{DOMAIN} {entry.title} first read",
    )
    answered = await _async_wait_first_read(first_read)
    if not await async_finish_identity(hass, entry):
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="panel_identity_conflict"
        )
    await async_adopt_pending_webview_ownership(hass, entry)
    if answered and coordinator.data is not None:
        await _async_reconcile_install_receipt(
            hass, entry, address.stored_value, coordinator.data.health
        )
    operation: PanelUpdateSnapshot | None = update_coordinator.data
    if operation is None:
        # Not read yet: no operation is known, as when the panel cannot be read.
        update_coordinator.data = PanelUpdateSnapshot(
            operation=None, error="unavailable"
        )
    if not answered:
        # The poll still in flight already reads the panel as unreachable, so
        # it is unavailable unless its session is open, never "online".
        if (times := _setup_times(hass)) is not None:
            times.unanswered.add(entry.entry_id)
        entry.async_create_background_task(
            hass,
            _async_after_late_first_read(
                hass, entry, coordinator, first_read, address.stored_value
            ),
            f"{DOMAIN} {entry.title} late first read",
        )

    platforms = list(PLATFORMS)
    runtime_data = entry.runtime_data = HaPaneldRuntimeData(
        client=client,
        coordinator=coordinator,
        update_coordinator=update_coordinator,
        platforms=platforms,
    )
    await async_forget_removed_panel(hass, entry)
    entry.async_on_unload(_async_watch_backup_changes(hass, entry, coordinator))
    async_follow_reclaim(hass, entry.entry_id)
    # Sends nothing to the panel: an owed pass a restart interrupted waits
    # for the owner to confirm its Repair.
    async_reconcile_device_setup(hass, entry)
    entry.async_on_unload(coordinator.async_follow_session())
    entry.async_on_unload(
        lambda: async_get_sessions(hass).close_entry(
            entry.entry_id, REASON_ENTRY_UNLOADED
        )
    )
    entry.async_on_unload(
        lambda: async_get_embed_sessions(hass).end_entry(
            entry.entry_id, EMBED_ENTRY_UNLOADED
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    entry.async_on_unload(async_follow_previous_apps(hass, entry, coordinator))

    def card() -> DeviceInfo:
        # When the sidebar can only say the panel is unreachable, the link
        # goes straight to the panel's page at the stored address, which
        # address recovery and discovery move to wherever it last answered.
        unreachable = panel_state(entry) == STATE_UNREACHABLE
        return panel_device_info(
            entry.entry_id,
            coordinator.data,
            coordinator.app_build,
            f"{coordinator.client.address.base_url}/" if unreachable else None,
        )

    # The one writer of the panel's device card: created here, before any
    # entity links to it by identifier, then kept current. The coordinator's
    # listeners run on every poll and whenever the session opens or closes,
    # which is when the card can learn something new.
    registry = dr.async_get(hass)
    if hasattr(registry, "async_get_or_create_from_info"):
        registry.async_get_or_create_from_info(
            config_entry_id=entry.entry_id, device_info=card()
        )
    else:
        # Core before 2026.11 uses a TypedDict and has no from_info method.
        registry.async_get_or_create(config_entry_id=entry.entry_id, **card())

    loaded_id = entry.unique_id

    def refresh_card() -> None:
        # A replacement changes the entry before unloading its old coordinator.
        # Its last snapshot cannot confirm the new panel's name.
        if entry.unique_id != loaded_id and CONF_MOVE in entry.data:
            return
        async_refresh_panel_device(
            hass, entry.entry_id, card(), panel_reported_name(coordinator.data)
        )

    refresh_card()
    entry.async_on_unload(coordinator.async_add_listener(refresh_card))
    entry.async_on_unload(async_follow_panel_name(hass, entry, coordinator))
    entry.async_on_unload(async_settle_install_area_on_edit(hass, entry))

    # Before the event platform, so no reported gesture goes unanswered; and
    # apart from it, so a disabled gesture entity never stops the actions.
    entry.async_on_unload(async_follow_gestures(hass, entry))
    # Home Assistant facts the panel is told: pushed when its device, the area
    # registry or the site changes (see ``ha_facts.py``).
    entry.async_on_unload(async_get_ha_facts(hass).attach(entry))
    # Presence sources and light history worked out once for every panel
    # (see ``presence_sources.py``).
    entry.async_on_unload(async_get_presence_sources(hass).attach(entry.entry_id))
    # Home Assistant's own certificate, for a panel that takes it: over its
    # session, checked by one timer for the whole installation.
    entry.async_on_unload(async_get_ha_certificates(hass).attach(entry.entry_id))

    def clear_foreign_ha_warning() -> None:
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, foreign_ha_issue_id(entry.entry_id)
        )
        # A restart keeps the record of the warning but not the warning, which
        # would then hide every other reason the panel is not connected.
        if issue is not None and (coordinator.connected or not issue.active):
            async_clear_foreign_ha_issue(hass, entry.entry_id)

    clear_foreign_ha_warning()
    entry.async_on_unload(coordinator.async_add_listener(clear_foreign_ha_warning))
    entry.async_on_unload(lambda: async_clear_foreign_ha_issue(hass, entry.entry_id))

    def reconcile_restore_issue() -> None:
        async_reconcile_restore_issue(hass, entry, update_coordinator.restore_snapshot)

    reconcile_restore_issue()
    entry.async_on_unload(
        update_coordinator.async_add_listener(reconcile_restore_issue)
    )
    await async_add_notify_target(hass, entry)
    entry.async_on_unload(lambda: async_remove_notify_target(hass, entry.entry_id))
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    if satellite_known(hass, entry):
        await async_load_voice(hass, entry, platforms)
    runtime_data.voice_setup = async_follow_voice(hass, entry, platforms)
    # A panel still on the old app id gets the manual-route Repair.
    async_evaluate_old_app(hass, entry)
    entry.async_on_unload(
        coordinator.async_add_listener(lambda: async_evaluate_old_app(hass, entry))
    )
    async_evaluate_not_signed_in(hass, entry)
    entry.async_on_unload(
        coordinator.async_add_listener(
            lambda: async_evaluate_not_signed_in(hass, entry)
        )
    )
    entry.async_on_unload(
        lambda: async_delete_not_signed_in_issue(
            hass, entry.entry_id, keep_ignored=True
        )
    )
    # After the old-app refusal, which stands in for this when both apply.
    async_evaluate_app_too_old(hass, entry)
    entry.async_on_unload(
        coordinator.async_add_listener(lambda: async_evaluate_app_too_old(hass, entry))
    )

    # Again after a reload, whose unload stopped a search still waiting.
    if (search := async_get_known_panel_search(hass)) is not None:
        search.arm()

    if (profiles := async_get_profile_convergence(hass)) is not None:
        profiles.changed(entry.entry_id)

    if (filters := async_get_filter_runtime(hass)) is not None:
        entry.async_on_unload(filters.attach(entry))
    return True


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Keep the running client pointed at the panel's current address."""
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return
    address = normalize_address(entry.data[CONF_ADDRESS])
    if address != runtime_data.client.address:
        runtime_data.client.address = address
        runtime_data.coordinator.async_update_listeners()
        await runtime_data.coordinator.async_request_refresh()


async def async_unload_entry(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> bool:
    """Unload a ha-paneld config entry."""
    if entry.runtime_data.voice_setup is not None:
        await entry.runtime_data.voice_setup()
    async_delete_microphone_issue(hass, entry.entry_id)
    vendor_recovery.async_delete_update_issue(hass, entry.entry_id)
    async_delete_shelly_overlay_issue(hass, entry.entry_id)
    async_delete_wake_word_issues(hass, entry)
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, entry.runtime_data.platforms
    )
    if unloaded:
        if (filters := async_get_filter_runtime(hass)) is not None:
            await filters.async_detach(entry.entry_id, entry=entry)
        async_remove_notify_target(hass, entry.entry_id)

        if (proxies := hass.data.get(DATA_BLUETOOTH_PROXIES)) is not None:
            proxies.entry_unloaded(entry.entry_id)

        if (search := async_get_known_panel_search(hass)) is not None:
            search.entry_unloaded(entry.entry_id)
    return unloaded


@callback
def _async_watch_backup_changes(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    coordinator: HaPaneldDataUpdateCoordinator,
) -> CALLBACK_TYPE:
    """Back the panel up when what a restore would put back changes."""
    carrier = SessionCarrier(hass, entry.entry_id, did=entry.unique_id)

    def code() -> int | None:
        data = coordinator.data
        return data.health.version_code if data is not None else None

    watch = PanelBackupChangeWatch(
        hass,
        entry.entry_id,
        carrier.async_automatic_backup_with_fingerprint,
        code,
        lambda: carrier.backup_did,
    )

    @callback
    def updated() -> None:
        data = coordinator.data
        status = data.status if data is not None else None
        watch.observe(status.backup_fingerprint if status is not None else None)

    return coordinator.async_observe_polls(updated)


async def async_remove_entry(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> None:
    """Withdraw a removed panel's request and issues, and forget its last session.

    The panel is remembered so its next hello learns of the removal.
    """
    # Before any await, so a failing step cannot leave the setup Repair's
    # in-memory tries behind.
    async_forget_device_setup(entry.entry_id)
    async_clear_offline(hass, entry)

    accounts = await async_local_accounts(hass)
    async_discard_binding_request(hass, _panel_did(entry))
    try:
        if not await accounts.async_remove_panel(entry):
            _LOGGER.warning("Could not verify removal of the managed panel grant")
    except Exception:
        _LOGGER.exception("Could not finish removal of the managed panel grant")
    if (filters := async_get_filter_runtime(hass)) is not None:
        await filters.async_detach(entry.entry_id, forget=True, entry=entry)
    if (documents := hass.data.get(DOMAIN, {}).get(DATA_DOCUMENTS)) is not None:
        await documents.async_remove_panel(entry.entry_id)
    if (storage := async_get_panel_storage(hass)) is not None:
        await storage.async_forget(entry.entry_id)
    await async_delete_entry_issues(hass, entry.entry_id)
    async_remove_notify_target(hass, entry.entry_id)
    async_clear_foreign_ha_issue(hass, entry.entry_id)
    async_dismiss_removal_notification(hass, entry.entry_id)
    async_delete_merged_identity_issue(hass, entry)
    async_get_sessions(hass).forget_entry(entry.entry_id)
    domain = hass.data.get(DOMAIN, {})
    if (logs := domain.get(DATA_PANEL_LOGS)) is not None:
        logs.prune_receipts()
    if (library := domain.get(DATA_PROFILES)) is not None:
        try:
            await library.async_remove_panel(entry.entry_id, _panel_did(entry))
        except Exception:
            _LOGGER.exception("Could not prune the removed panel's profile data")

    async_get_bluetooth_proxies(hass).remove(entry.entry_id)
    # The panel's Sendspin key goes with its entry; a re-added panel gets a new one.
    if (voice_stream := async_get_voice_stream(hass)) is not None:
        await voice_stream.async_revoke(entry.entry_id)
    # Its backups stay a while, so they can be restored onto its replacement.
    if (backups := async_get_panel_backups(hass)) is not None:
        try:
            await backups.async_mark_removed(
                entry.entry_id, panel_display_name(hass, entry)
            )
        except Exception:
            _LOGGER.warning(
                "The removed panel's backups could not be marked", exc_info=True
            )

    # Its wake clips go in the background, and with the last panel the whole
    # folder; removal does not wait on the disk. A failure is logged there, and
    # the daily pass deletes any folder no panel owns.
    async_get_wake_clips(hass).async_remove_later(
        entry.entry_id, everything=not hass.config_entries.async_entries(DOMAIN)
    )


async def async_reload_entry(hass: HomeAssistant, entry: HaPaneldConfigEntry) -> None:
    """Reload a ha-paneld config entry."""
    await hass.config_entries.async_reload(entry.entry_id)
