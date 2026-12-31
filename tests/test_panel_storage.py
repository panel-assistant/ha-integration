"""Panel storage as consumed by a Home Assistant device and diagnostics."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.components.update import SERVICE_INSTALL
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.panel_storage import (
    PanelStorage,
    StorageUsage,
    async_get_panel_storage,
    async_setup_panel_storage,
    parse_storage_usage,
)
from custom_components.panel_assistant.update import HaPaneldUpdateEntity

from .http_fakes import FakeResponse, FakeSession
from .test_availability import MOVED, STORED, UPDATE_ENTITY, _load
from .test_forwarded_port_address import FORWARDED, REPORTED, _Network
from .test_management import (
    HEALTH_LINE,
    MANAGED,
    _connect,
    _http_blocked,
)
from .test_transport import DID, HEALTH, WsClientFactory, _hello, _send

FIRST = 1795219200000
LATER = FIRST + 86400000
STORAGE_KEY = f"{DOMAIN}.panel_storage"
HOUR = 3600


class _PendingStatus:
    def __init__(self, payload: bytes) -> None:
        self.requested = asyncio.Event()
        self.release = asyncio.Event()
        self.payload = payload

    async def iter_chunked(self, _limit: int) -> AsyncIterator[bytes]:
        self.requested.set()
        await self.release.wait()
        yield self.payload


def _status(sample: dict[str, Any] | None = None, **extra: Any) -> bytes:
    document: dict[str, Any] = {"warnings": [], "capabilities": [], **extra}
    if sample is not None:
        document["storage_usage"] = sample
    return json.dumps(document).encode()


def _usage(
    measured_at_ms: int,
    available_bytes: int,
    *,
    apk: int = 16_000_000,
    sqlite_main: object = 50_000_000,
    sqlite_wal: int = 512_000,
    compiled_code: int | None = None,
) -> dict[str, Any]:
    return {
        "measured_at_ms": measured_at_ms,
        "available_bytes": available_bytes,
        "total_bytes": 1_000_000_000,
        "categories": {
            "apk": apk,
            "compiled_code": compiled_code,
            "sqlite_main": sqlite_main,
            "sqlite_wal": sqlite_wal,
            "webview_http_cache": 25_000,
            "webview_profile": 350_000,
            "screenshots": 0,
            "logs": 20_000,
            "transient_stages": 990_000,
            "irrelevant": "/data/private.db",
        },
    }


def _unknown_usage(measured_at_ms: int) -> dict[str, Any]:
    return {
        "measured_at_ms": measured_at_ms,
        "available_bytes": None,
        "total_bytes": None,
        "categories": {key: None for key in _usage(measured_at_ms, 0)["categories"]},
    }


def _pressure_status(measured_at_ms: int, available_bytes: int) -> bytes:
    return _status(
        _usage(measured_at_ms, available_bytes),
        storage_health={
            "state": "warning",
            "pressure_state": "warning",
            "checked_at": measured_at_ms,
        },
    )


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_panel_available_storage"
    )


def _state(hass: HomeAssistant, entry: MockConfigEntry) -> State:
    entity_id = _entity_id(hass, entry)
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _http_refresh(
    hass: HomeAssistant, entry: MockConfigEntry, payload: bytes
) -> None:
    coordinator = entry.runtime_data.coordinator
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client, "_session", FakeSession(FakeResponse(200, payload))
        ),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()


async def _assert_historical_diagnostics(
    hass: HomeAssistant, entry: MockConfigEntry, available_bytes: int
) -> None:
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    history = diagnostics["storage_usage_history"]
    assert history["current_report"] is False
    assert history["latest"]["available_bytes"] == available_bytes


async def _shut_down(hass: HomeAssistant) -> None:
    """Let every store write what it still holds, as Core does when it stops."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()


async def _assert_historical_storage(
    hass: HomeAssistant, entry: MockConfigEntry, available_bytes: int
) -> None:
    state = _state(hass, entry)
    assert state.state == "unknown"
    assert state.attributes["current_report"] is False
    assert state.attributes["last_reported_available_bytes"] == available_bytes
    assert "owner_action" not in state.attributes
    assert "health_checked_at" not in state.attributes
    await _assert_historical_diagnostics(hass, entry, available_bytes)


async def test_status_http_retains_a_timestamped_baseline_and_marks_old_data(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    assert _entity_id(hass, entry) is None

    await _http_refresh(
        hass,
        entry,
        _status(_usage(FIRST, 400_000_000, sqlite_main="private string")),
    )
    original = _state(hass, entry)
    assert original.state == "400000000"
    assert original.attributes["current_report"] is True
    assert original.attributes["apk_bytes"] == 16_000_000
    assert original.attributes["screenshots_bytes"] == 0
    assert original.attributes["sqlite_main_bytes"] is None
    assert "baseline_at" not in original.attributes

    later = _usage(LATER, 350_000_000, apk=17_000_000, compiled_code=25_000_000)
    await _http_refresh(hass, entry, _status(later))
    grown = _state(hass, entry)
    assert grown.state == "350000000"
    assert grown.attributes["available_change_bytes"] == -50_000_000
    assert grown.attributes["apk_change_bytes"] == 1_000_000
    assert grown.attributes["sqlite_main_change_bytes"] is None
    assert grown.attributes["compiled_code_change_bytes"] is None
    assert grown.attributes["screenshots_change_bytes"] == 0
    assert grown.attributes["baseline_at"] == original.attributes["measured_at"]
    assert grown.attributes["measured_at"] != original.attributes["measured_at"]

    # An older sample or different bytes at the same timestamp cannot become
    # a fresh sensor state even though the panel is reachable and replies.
    for reported_at in (LATER, FIRST + 1000):
        await _http_refresh(hass, entry, _status(_usage(reported_at, 512)))
        corrected = _state(hass, entry)
        assert corrected.state == "unknown"
        assert corrected.attributes["current_report"] is False
        assert corrected.attributes["last_reported_available_bytes"] == 350_000_000
        assert corrected.attributes["measured_at"] == grown.attributes["measured_at"]
        assert corrected.attributes["apk_bytes"] == 17_000_000
        assert corrected.attributes["available_change_bytes"] == -50_000_000
        history = (await async_get_config_entry_diagnostics(hass, entry))[
            "storage_usage_history"
        ]
        assert history["current_report"] is False
        assert history["latest"]["available_bytes"] == 350_000_000

    # A currently answering legacy app can no longer say these are live counters.
    await _http_refresh(hass, entry, _status())
    stale = _state(hass, entry)
    assert stale.state == "unknown"
    assert stale.attributes["last_reported_available_bytes"] == 350_000_000
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["status"]["storage_usage"] is None
    history = diagnostics["storage_usage_history"]
    assert history["current_report"] is False
    assert history["baseline"]["measured_at_ms"] == FIRST
    assert history["latest"]["measured_at_ms"] == LATER
    assert history["changes_bytes"]["apk"] == 1_000_000
    assert history["elapsed_ms"] == 86400000
    assert "private" not in json.dumps(history)

    # Read the persisted comparison through the same diagnostics caller a
    # restarted Home Assistant uses.
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _shut_down(hass)
    assert entry.entry_id in hass_storage[STORAGE_KEY]["data"]
    await async_setup_panel_storage(hass)
    assert (await async_get_config_entry_diagnostics(hass, entry))[
        "storage_usage_history"
    ] == history

    await hass.config_entries.async_remove(entry.entry_id)
    assert entry.entry_id not in hass_storage[STORAGE_KEY]["data"]


async def test_a_full_disk_stops_neither_a_reload_nor_a_removal(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
    fill_disk: Callable[[str], None],
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    await _http_refresh(hass, entry, _status(_usage(FIRST, 400_000_000)))
    repair = f"wake_word_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        repair,
        data={"entry_id": entry.entry_id},
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="wake_word",
    )
    fill_disk(STORAGE_KEY)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)

    # What follows the storage history in a removal is still cleaned up.
    assert ir.async_get(hass).async_get_issue(DOMAIN, repair) is None


async def test_partial_startup_samples_start_independent_storage_trends(
    hass: HomeAssistant, hass_read_only_user: Any, hass_storage: dict[str, Any]
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    unknown = _unknown_usage(FIRST)
    await _http_refresh(hass, entry, _status(unknown))
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["status"]["storage_usage"]["measured_at_ms"] == FIRST
    assert diagnostics["storage_usage_history"] is None
    assert _entity_id(hass, entry) is None

    # A measured zero is a usable starting point even without volume figures.
    baseline = _unknown_usage(FIRST + 1000)
    baseline["categories"]["screenshots"] = 0
    await _http_refresh(hass, entry, _status(baseline))
    original = _state(hass, entry)
    assert original.state == "unknown"
    assert original.attributes["current_report"] is True
    assert original.attributes["screenshots_bytes"] == 0

    later = _usage(LATER, 350_000_000)
    later["categories"]["screenshots"] = 10_000
    await _http_refresh(hass, entry, _status(later))
    measured = _state(hass, entry)
    assert measured.state == "350000000"
    assert measured.attributes["screenshots_change_bytes"] == 10_000
    assert measured.attributes["available_change_bytes"] is None
    assert measured.attributes["sqlite_wal_change_bytes"] is None
    assert "available_baseline_at" not in measured.attributes
    assert measured.attributes["baseline_at"] == original.attributes["measured_at"]

    newest = _usage(LATER + 1000, 300_000_000, sqlite_wal=612_000)
    newest["categories"]["screenshots"] = 20_000
    await _http_refresh(hass, entry, _status(newest))
    compared = _state(hass, entry)
    assert compared.state == "300000000"
    assert compared.attributes["available_change_bytes"] == -50_000_000
    assert compared.attributes["sqlite_wal_change_bytes"] == 100_000
    assert compared.attributes["screenshots_change_bytes"] == 20_000
    assert (
        compared.attributes["available_baseline_at"]
        == measured.attributes["measured_at"]
    )
    assert (
        compared.attributes["sqlite_wal_baseline_at"]
        == measured.attributes["measured_at"]
    )
    assert (
        compared.attributes["screenshots_baseline_at"]
        == original.attributes["measured_at"]
    )

    changed_total = _usage(LATER + 2000, 360_000_000, sqlite_wal=712_000)
    changed_total["total_bytes"] = 2_000_000_000
    await _http_refresh(hass, entry, _status(changed_total))
    different_volume = _state(hass, entry)
    assert different_volume.state == "350000000"
    assert different_volume.attributes["available_change_bytes"] is None
    assert "available_baseline_at" not in different_volume.attributes
    assert different_volume.attributes["sqlite_wal_change_bytes"] == 200_000

    same_volume = _usage(LATER + 3000, 300_000_000, sqlite_wal=812_000)
    same_volume["total_bytes"] = changed_total["total_bytes"]
    await _http_refresh(hass, entry, _status(same_volume))
    resized = _state(hass, entry)
    assert resized.attributes["available_change_bytes"] == -60_000_000
    assert (
        resized.attributes["available_baseline_at"]
        == different_volume.attributes["measured_at"]
    )
    assert resized.attributes["sqlite_wal_change_bytes"] == 300_000

    returned_total = _usage(LATER + 4000, 290_000_000, sqlite_wal=862_000)
    await _http_refresh(hass, entry, _status(returned_total))
    returned = _state(hass, entry)
    assert returned.attributes["available_change_bytes"] is None
    assert "available_baseline_at" not in returned.attributes
    assert returned.attributes["sqlite_wal_change_bytes"] == 350_000

    latest = _usage(LATER + 5000, 230_000_000, sqlite_wal=912_000)
    latest["categories"]["screenshots"] = 20_000
    await _http_refresh(hass, entry, _status(latest))
    resumed = _state(hass, entry)
    assert resumed.attributes["available_change_bytes"] == -60_000_000
    assert (
        resumed.attributes["available_baseline_at"]
        == returned.attributes["measured_at"]
    )
    assert resumed.attributes["sqlite_wal_change_bytes"] == 400_000
    assert (
        resumed.attributes["sqlite_wal_baseline_at"]
        == measured.attributes["measured_at"]
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await _shut_down(hass)
    assert entry.entry_id in hass_storage[STORAGE_KEY]["data"]
    await async_setup_panel_storage(hass)
    history = (await async_get_config_entry_diagnostics(hass, entry))[
        "storage_usage_history"
    ]
    assert history["baseline"]["measured_at_ms"] == FIRST + 1000
    assert history["latest"]["measured_at_ms"] == LATER + 5000
    assert history["changes_bytes"]["available"] == -60_000_000
    assert history["changes_bytes"]["sqlite_wal"] == 400_000
    assert history["changes_bytes"]["screenshots"] == 20_000
    assert history["baseline_at_ms_by_counter"]["available"] == LATER + 4000
    assert history["baseline_at_ms_by_counter"]["sqlite_wal"] == LATER
    assert history["baseline_at_ms_by_counter"]["screenshots"] == FIRST + 1000


async def test_incomplete_capacity_reports_preserve_only_comparable_history(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    await _http_refresh(hass, entry, _status(_usage(FIRST, 400_000_000)))
    first = _state(hass, entry)

    unknown_total = _usage(FIRST + 1000, 380_000_000)
    unknown_total["total_bytes"] = None
    await _http_refresh(hass, entry, _status(unknown_total))
    assert _state(hass, entry).attributes["available_change_bytes"] is None

    await _http_refresh(hass, entry, _status(_usage(LATER, 350_000_000)))
    comparable = _state(hass, entry)
    assert comparable.attributes["available_change_bytes"] == -50_000_000
    assert (
        comparable.attributes["available_baseline_at"]
        == first.attributes["measured_at"]
    )

    changed_total = _unknown_usage(LATER + 1000)
    changed_total["total_bytes"] = 2_000_000_000
    await _http_refresh(hass, entry, _status(changed_total))
    changed = _state(hass, entry)
    assert changed.state == "unknown"
    assert changed.attributes["total_bytes"] == 2_000_000_000
    assert changed.attributes["available_change_bytes"] is None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await _shut_down(hass)
    await async_setup_panel_storage(hass)
    history = (await async_get_config_entry_diagnostics(hass, entry))[
        "storage_usage_history"
    ]
    assert history["latest"]["measured_at_ms"] == LATER + 1000
    assert history["changes_bytes"]["available"] is None
    assert "available" not in history["baseline_at_ms_by_counter"]
    assert history["baseline_at_ms_by_counter"]["sqlite_wal"] == FIRST


@pytest.mark.parametrize("legacy_screenshots", [None, 0])
async def test_a_legacy_baseline_recovers_counters_from_latest_known_sample(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
    legacy_screenshots: int | None,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    legacy_baseline = _unknown_usage(FIRST)
    legacy_baseline["categories"]["screenshots"] = legacy_screenshots
    hass_storage[STORAGE_KEY] = {
        "key": STORAGE_KEY,
        "version": 1,
        "data": {
            entry.entry_id: {
                "identity": entry.unique_id,
                "baseline": legacy_baseline,
                "latest": _usage(FIRST + 1000, 400_000_000),
            }
        },
    }
    await async_setup_panel_storage(hass)
    latest = _usage(LATER, 350_000_000, apk=17_000_000)
    latest["categories"]["screenshots"] = 10_000
    await _http_refresh(hass, entry, _status(latest))
    measured = _state(hass, entry)
    assert measured.attributes["available_change_bytes"] == -50_000_000
    assert measured.attributes["apk_change_bytes"] == 1_000_000
    assert measured.attributes["screenshots_change_bytes"] == 10_000

    history = (await async_get_config_entry_diagnostics(hass, entry))[
        "storage_usage_history"
    ]
    original_screenshots_at = FIRST if legacy_screenshots == 0 else FIRST + 1000
    assert history["baseline"]["measured_at_ms"] == original_screenshots_at
    assert history["baseline_at_ms_by_counter"]["available"] == FIRST + 1000
    assert (
        history["baseline_at_ms_by_counter"]["screenshots"] == original_screenshots_at
    )
    assert history["latest"]["measured_at_ms"] == LATER


async def test_native_snapshot_exposes_the_panels_own_pressure_warning(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    with _http_blocked():
        await coordinator.async_refresh()
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        request = await panel.manage()
        assert request["op"] == "snapshot"
        answered = await panel.answer(
            request,
            "applied",
            result={
                "health": HEALTH_LINE,
                "status": _pressure_status(FIRST, 400_000_000).decode(),
            },
        )
        assert answered["success"]
        await hass.async_block_till_done()

    current = _state(hass, entry)
    assert current.state == "400000000"
    assert current.attributes["owner_action"] == "review_pressure"
    assert current.attributes["health_checked_at"] == current.attributes["measured_at"]
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["storage_usage_history"]["current_report"] is True
    latest = diagnostics["storage_usage_history"]["latest"]
    assert latest["categories"]["compiled_code"] is None
    assert latest["categories"]["transient_stages"] == 990_000


@pytest.mark.parametrize("renamed", [False, True], ids=["quiet", "registry-write"])
@pytest.mark.parametrize("ending", ["sample", "no-sample", "no-answer"])
async def test_a_dropped_session_keeps_free_space_until_the_next_poll(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    renamed: bool,
    ending: str,
) -> None:
    """A reconnect is not news; the poll that follows it decides what is shown."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator

    async def answer(panel: Any, status: bytes) -> None:
        refresh = asyncio.create_task(coordinator.async_refresh())
        response = await panel.answer(
            await panel.manage(),
            "applied",
            result={"health": HEALTH_LINE, "status": status.decode()},
        )
        assert response["success"]
        await refresh
        await hass.async_block_till_done()

    with _http_blocked():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        for sample in range(2):
            await answer(panel, _pressure_status(FIRST + sample, 400_000_000))
        shown = _state(hass, entry)
        assert shown.attributes["current_report"] is True

        await panel.client.close()
        await hass.async_block_till_done()
        assert _state(hass, entry) is shown
        if renamed:
            er.async_get(hass).async_update_entity(shown.entity_id, icon="mdi:sd")
            await hass.async_block_till_done()
            assert _state(hass, entry).state == "unknown"

        if ending == "no-answer":
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            await _assert_historical_storage(hass, entry, 400_000_000)
            return
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        if ending == "no-sample":
            await answer(panel, _status())
            await _assert_historical_storage(hass, entry, 400_000_000)
        else:
            await answer(panel, _pressure_status(FIRST + 2, 400_000_000))
            back = _state(hass, entry)
            assert back.state == "400000000"
            assert back.attributes["current_report"] is True
            assert back.attributes["owner_action"] == "review_pressure"
        await panel.client.close()


async def test_a_dropped_session_ends_the_report_when_no_poll_will_follow(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    """With polling switched off nothing would ever correct a figure kept."""
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    with _http_blocked():
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        refresh = asyncio.create_task(coordinator.async_refresh())
        await panel.answer(
            await panel.manage(),
            "applied",
            result={
                "health": HEALTH_LINE,
                "status": _pressure_status(FIRST, 400_000_000).decode(),
            },
        )
        await refresh
        await hass.async_block_till_done()
        assert _state(hass, entry).attributes["current_report"] is True

        hass.config_entries.async_update_entry(entry, pref_disable_polling=True)
        await panel.client.close()
        await hass.async_block_till_done()
        await _assert_historical_storage(hass, entry, 400_000_000)


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh-status", "legacy-status"])
async def test_native_hello_does_not_restore_previous_session_storage(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    legacy: bool,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    coordinator = entry.runtime_data.coordinator
    with _http_blocked():
        await coordinator.async_refresh()
        panel = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        request = await panel.manage()
        assert request["op"] == "snapshot"
        assert (
            await panel.answer(
                request,
                "applied",
                result={
                    "health": HEALTH_LINE,
                    "status": _pressure_status(FIRST, 400_000_000).decode(),
                },
            )
        )["success"]
        await hass.async_block_till_done()
        assert _state(hass, entry).state == "400000000"
        assert _state(hass, entry).attributes["owner_action"] == "review_pressure"

        # The entity waits for the next poll; diagnostics call the sample old at once.
        shown = _state(hass, entry)
        await panel.client.close()
        await hass.async_block_till_done()
        assert _state(hass, entry) is shown
        await _assert_historical_diagnostics(hass, entry, 400_000_000)

        replacement = await _connect(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        refresh = asyncio.create_task(coordinator.async_refresh())
        request = await replacement.manage()
        assert request["op"] == "snapshot"
        # The new hello has arrived and its snapshot request is still unanswered.
        try:
            assert _state(hass, entry) is shown
            await _assert_historical_diagnostics(hass, entry, 400_000_000)
        finally:
            status = _status() if legacy else _status(_usage(LATER, 350_000_000))
            assert (
                await replacement.answer(
                    request,
                    "applied",
                    result={"health": HEALTH_LINE, "status": status.decode()},
                )
            )["success"]
            await refresh
            await hass.async_block_till_done()

    if legacy:
        await _assert_historical_storage(hass, entry, 400_000_000)
    else:
        fresh = _state(hass, entry)
        assert fresh.state == "350000000"
        assert fresh.attributes["current_report"] is True
        assert fresh.attributes["available_change_bytes"] == -50_000_000
        assert "owner_action" not in fresh.attributes
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert diagnostics["storage_usage_history"]["current_report"] is True
        assert diagnostics["storage_usage_history"]["latest"]["measured_at_ms"] == LATER


async def test_http_storage_waits_for_status_at_the_edited_endpoint(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    await _http_refresh(hass, entry, _pressure_status(FIRST, 400_000_000))
    assert _state(hass, entry).state == "400000000"
    assert _state(hass, entry).attributes["owner_action"] == "review_pressure"

    old_status = _PendingStatus(_pressure_status(LATER + 1000, 100_000_000))
    new_status = _PendingStatus(_status(_usage(LATER, 350_000_000)))
    coordinator = entry.runtime_data.coordinator
    client = entry.runtime_data.client
    new_url = client.status_url.with_host(MOVED)
    with (
        patch.object(client, "async_get_health", AsyncMock(return_value=HEALTH)),
        patch.object(
            client,
            "_session",
            FakeSession(
                {
                    str(client.status_url): FakeResponse(content=old_status),
                    str(new_url): FakeResponse(content=new_status),
                }
            ),
        ),
    ):
        assert entry.data[CONF_ADDRESS] == STORED
        prior_refresh = asyncio.create_task(coordinator.async_refresh())
        try:
            await asyncio.wait_for(old_status.requested.wait(), timeout=5)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: MOVED}
            )
            await hass.async_block_till_done()
            await _assert_historical_storage(hass, entry, 400_000_000)

            # The original endpoint answers after the edit, with newer counters
            # and a warning that would displace even the moved panel's next report.
            old_status.release.set()
            await prior_refresh
            await _assert_historical_storage(hass, entry, 400_000_000)
        finally:
            old_status.release.set()
            await prior_refresh

        refresh = asyncio.create_task(coordinator.async_refresh())
        try:
            await asyncio.wait_for(new_status.requested.wait(), timeout=5)
            await _assert_historical_storage(hass, entry, 400_000_000)
        finally:
            new_status.release.set()
            await refresh
            await hass.async_block_till_done()

    fresh = _state(hass, entry)
    assert fresh.state == "350000000"
    assert fresh.attributes["current_report"] is True
    assert fresh.attributes["available_change_bytes"] == -50_000_000
    assert "owner_action" not in fresh.attributes
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["storage_usage_history"]["current_report"] is True
    assert diagnostics["storage_usage_history"]["latest"]["measured_at_ms"] == LATER


async def test_http_storage_waits_for_status_at_an_automatically_adopted_endpoint(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID, address=FORWARDED)
    coordinator = entry.runtime_data.coordinator
    client = entry.runtime_data.client
    network = _Network()
    new_url = client.status_url.with_host(REPORTED).with_port(8888)
    new_status = _PendingStatus(_status(_usage(LATER, 350_000_000)))
    with (
        patch.object(HaPaneldClient, "async_get_health", network.read),
        patch.object(
            client,
            "_session",
            FakeSession(
                {
                    str(client.status_url): FakeResponse(
                        body=_pressure_status(FIRST, 400_000_000)
                    ),
                    str(new_url): FakeResponse(content=new_status),
                }
            ),
        ),
    ):
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        response = await _send(ws, _hello(http_port=8888, addresses=[REPORTED]))
        assert response["success"], response
        await hass.async_block_till_done()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert entry.data[CONF_ADDRESS] == FORWARDED
        current = _state(hass, entry)
        assert current.state == "400000000"
        assert current.attributes["current_report"] is True
        assert current.attributes["owner_action"] == "review_pressure"

        network.answering = {REPORTED}
        refresh = asyncio.create_task(coordinator.async_refresh())
        try:
            await asyncio.wait_for(new_status.requested.wait(), timeout=5)
            assert entry.data[CONF_ADDRESS] == REPORTED
            assert _state(hass, entry).entity_id == current.entity_id
            await _assert_historical_storage(hass, entry, 400_000_000)
        finally:
            new_status.release.set()
            await refresh
            await hass.async_block_till_done()

    fresh = _state(hass, entry)
    assert fresh.entity_id == current.entity_id
    assert fresh.state == "350000000"
    assert fresh.attributes["current_report"] is True
    assert fresh.attributes["available_change_bytes"] == -50_000_000
    assert "owner_action" not in fresh.attributes
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["storage_usage_history"]["current_report"] is True
    assert diagnostics["storage_usage_history"]["latest"]["measured_at_ms"] == LATER


async def test_current_http_storage_remains_visible_during_a_health_read(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    await _http_refresh(hass, entry, _pressure_status(FIRST, 400_000_000))
    health_requested = asyncio.Event()
    release_health = asyncio.Event()

    async def read_health() -> Any:
        health_requested.set()
        await release_health.wait()
        return HEALTH

    client = entry.runtime_data.client
    with (
        patch.object(client, "async_get_health", read_health),
        patch.object(
            client,
            "_session",
            FakeSession(FakeResponse(body=_status(_usage(LATER, 350_000_000)))),
        ),
    ):
        refresh = asyncio.create_task(entry.runtime_data.coordinator.async_refresh())
        try:
            await asyncio.wait_for(health_requested.wait(), timeout=5)
            current = _state(hass, entry)
            assert current.state == "400000000"
            assert current.attributes["current_report"] is True
            assert current.attributes["owner_action"] == "review_pressure"
            diagnostics = await async_get_config_entry_diagnostics(hass, entry)
            assert diagnostics["storage_usage_history"]["current_report"] is True
        finally:
            release_health.set()
            await refresh
            await hass.async_block_till_done()

    fresh = _state(hass, entry)
    assert fresh.state == "350000000"
    assert fresh.attributes["current_report"] is True
    assert "owner_action" not in fresh.attributes


async def test_update_install_retires_http_storage_until_fresh_status(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _load(hass, hass_read_only_user.id, unique_id=DID, address=FORWARDED)
    coordinator = entry.runtime_data.coordinator
    client = entry.runtime_data.client
    network = _Network()
    late_status = _PendingStatus(_pressure_status(LATER + 1000, 100_000_000))
    http = FakeSession(FakeResponse(body=_pressure_status(FIRST, 400_000_000)))
    with (
        patch.object(HaPaneldClient, "async_get_health", network.read),
        patch.object(client, "_session", http),
        patch.object(
            HaPaneldUpdateEntity,
            "latest_version",
            new_callable=PropertyMock,
            return_value="9.9.9",
        ),
    ):
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        response = await _send(ws, _hello(http_port=8888, addresses=[REPORTED]))
        assert response["success"]
        await hass.async_block_till_done()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.connected
        assert coordinator.reachable
        current = _state(hass, entry)
        assert current.state == "400000000"
        assert current.attributes["current_report"] is True
        assert current.attributes["owner_action"] == "review_pressure"

        http.responses = [
            FakeResponse(content=late_status),
            FakeResponse(body=_status(_usage(LATER, 350_000_000))),
        ]
        refresh = asyncio.create_task(coordinator.async_refresh())
        try:
            await asyncio.wait_for(late_status.requested.wait(), timeout=5)
            network.answering.clear()
            with pytest.raises(HomeAssistantError) as exc:
                await hass.services.async_call(
                    UPDATE_DOMAIN,
                    SERVICE_INSTALL,
                    {"entity_id": UPDATE_ENTITY},
                    blocking=True,
                )
            assert exc.value.translation_key == "update_unavailable"
            assert coordinator.connected
            assert not coordinator.reachable
            await _assert_historical_storage(hass, entry, 400_000_000)

            network.answering.add(FORWARDED)
            assert await coordinator.async_verify_address()
            assert entry.data[CONF_ADDRESS] == FORWARDED
            await _assert_historical_storage(hass, entry, 400_000_000)
        finally:
            late_status.release.set()
            await refresh
            await hass.async_block_till_done()

        await _assert_historical_storage(hass, entry, 400_000_000)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    fresh = _state(hass, entry)
    assert fresh.entity_id == current.entity_id
    assert fresh.state == "350000000"
    assert fresh.attributes["current_report"] is True
    assert fresh.attributes["available_change_bytes"] == -50_000_000
    assert "owner_action" not in fresh.attributes
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["storage_usage_history"]["current_report"] is True
    assert diagnostics["storage_usage_history"]["latest"]["measured_at_ms"] == LATER


async def test_invalid_storage_extension_leaves_old_status_usable(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    await _http_refresh(
        hass,
        entry,
        _status(
            {"measured_at_ms": True, "categories": {}},
            storage_health={"state": "healthy"},
        ),
    )
    assert _entity_id(hass, entry) is None
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["status"]["storage_usage"] is None
    assert diagnostics["status"]["storage_health"]["state"] == "healthy"


class _Clock:
    """Move the event loop's clock, which times Store's delayed writes."""

    def __init__(self, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hass = hass
        self.elapsed = 0
        real = hass.loop.time
        monkeypatch.setattr(hass.loop, "time", lambda: real() + self.elapsed)

    async def advance(self, seconds: int) -> None:
        self.elapsed += seconds
        await self.settle()

    async def settle(self) -> None:
        # Due timers run after the tasks already waiting for the loop.
        await asyncio.sleep(0)
        await self.hass.async_block_till_done()


@pytest.fixture
def clock(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> _Clock:
    return _Clock(hass, monkeypatch)


async def _tracker(hass: HomeAssistant) -> PanelStorage:
    await async_setup_panel_storage(hass)
    storage = async_get_panel_storage(hass)
    assert storage is not None
    return storage


def _sample(seconds: int, **counters: Any) -> StorageUsage:
    """A panel's report ``seconds`` after its first, with the same counters.

    Only its count of everything ever written grows, which is no reason to save.
    """
    usage = _usage(FIRST + seconds * 1000, 400_000_000, **counters)
    usage["emmc"] = {"ext4_lifetime_write_kbytes": 1_000_000 + seconds}
    sample = parse_storage_usage(usage)
    assert sample is not None
    return sample


def _saved_seconds(hass_storage: dict[str, Any], entry_id: str) -> int:
    """How long after its first report the panel's saved latest one was made."""
    saved = hass_storage[STORAGE_KEY]["data"][entry_id]
    return (saved["latest"]["measured_at_ms"] - FIRST) // 1000


async def test_staggered_polls_save_once_an_hour(
    hass: HomeAssistant, hass_storage: dict[str, Any], clock: _Clock
) -> None:
    storage = await _tracker(hass)
    panels = [f"panel-{number}" for number in range(5)]
    writes = 0
    written = None
    # Each panel reports once a minute, twelve seconds after the one before it.
    while clock.elapsed < 4 * HOUR:
        for panel in panels:
            storage.async_observe(panel, panel, _sample(clock.elapsed))
            await clock.settle()
            if hass_storage[STORAGE_KEY] is not written:
                written = hass_storage[STORAGE_KEY]
                writes += 1
            await clock.advance(12)
            if hass_storage[STORAGE_KEY] is not written:
                written = hass_storage[STORAGE_KEY]
                writes += 1
            # The file never falls more than an hour and one poll behind.
            assert clock.elapsed - _saved_seconds(hass_storage, panel) <= HOUR + 72

    # One for each panel's first report, then one an hour.
    assert len(panels) + 3 <= writes <= len(panels) + 4


async def test_a_new_comparison_start_is_saved_at_once(
    hass: HomeAssistant, hass_storage: dict[str, Any], clock: _Clock
) -> None:
    storage = await _tracker(hass)
    # A second report in the same loop turn must not postpone the first save.
    storage.async_observe("panel", "one", _sample(0))
    storage.async_observe("panel", "one", _sample(1))
    await clock.settle()
    assert _saved_seconds(hass_storage, "panel") == 1

    storage.async_observe("panel", "one", _sample(60))
    await clock.settle()
    assert _saved_seconds(hass_storage, "panel") == 1

    # A counter's first value does not wait for the hourly save already due.
    storage.async_observe("panel", "one", _sample(120, compiled_code=5))
    await clock.settle()
    saved = hass_storage[STORAGE_KEY]["data"]["panel"]
    assert saved["counter_baselines"]["compiled_code"]["value"] == 5

    # Nor does another installation behind the same entry.
    storage.async_observe("panel", "one", _sample(180, compiled_code=5))
    storage.async_observe("panel", "two", _sample(240))
    await clock.settle()
    saved = hass_storage[STORAGE_KEY]["data"]["panel"]
    assert saved["identity"] == "two"
    assert saved["baseline"]["measured_at_ms"] == FIRST + 240_000

    # The hourly save still follows.
    storage.async_observe("panel", "two", _sample(300))
    await clock.advance(HOUR + 1)
    assert _saved_seconds(hass_storage, "panel") == 300


async def test_shutdown_saves_the_newest_report(
    hass: HomeAssistant, hass_storage: dict[str, Any], clock: _Clock
) -> None:
    storage = await _tracker(hass)
    for seconds in (0, 60, 120):
        storage.async_observe("panel", "one", _sample(seconds))
        await clock.settle()
    assert _saved_seconds(hass_storage, "panel") == 0
    await _shut_down(hass)
    assert _saved_seconds(hass_storage, "panel") == 120
    # The write counts reported since the last save went with it.
    points = hass_storage[STORAGE_KEY]["data"]["panel"]["write_points"]
    assert [point["value"] for point in points] == [1_000_000, 1_000_060, 1_000_120]


async def test_hourly_saves_continue_after_a_panel_is_removed(
    hass: HomeAssistant, hass_storage: dict[str, Any], clock: _Clock
) -> None:
    storage = await _tracker(hass)
    for panel in ("kept", "removed"):
        storage.async_observe(panel, panel, _sample(0))
    await clock.settle()
    # The removal's own write takes over the hourly save this report asked for.
    storage.async_observe("kept", "kept", _sample(60))
    await storage.async_forget("removed")
    assert set(hass_storage[STORAGE_KEY]["data"]) == {"kept"}
    assert _saved_seconds(hass_storage, "kept") == 60

    storage.async_observe("kept", "kept", _sample(120))
    await clock.advance(HOUR + 1)
    assert _saved_seconds(hass_storage, "kept") == 120


async def test_unloading_an_entry_keeps_its_unsaved_report(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    hass_storage: dict[str, Any],
    clock: _Clock,
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    for seconds in (0, 60):
        sample = _usage(FIRST + seconds * 1000, 400_000_000)
        await _http_refresh(hass, entry, _status(sample))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock.advance(HOUR + 1)
    assert _saved_seconds(hass_storage, entry.entry_id) == 60

    # The entry loads again and its next report is saved in turn.
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _http_refresh(hass, entry, _status(_usage(FIRST + 120_000, 400_000_000)))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock.advance(HOUR + 1)
    assert _saved_seconds(hass_storage, entry.entry_id) == 120
