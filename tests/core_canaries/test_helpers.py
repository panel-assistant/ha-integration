"""The storage, coordinator, platform, registry and utility parts of Core's helpers."""

import inspect
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION, Platform
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.const import DOMAIN

from . import core_part

CORE = (MAJOR_VERSION, MINOR_VERSION)


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use Core's real files, in this run's disposable config directory."""
    return {}


async def _saved(hass: HomeAssistant, key: str) -> Any:
    """Read a key back from disk, as after a restart."""
    return await Store[dict[str, Any]](hass, 1, key).async_load()


def _coordinator(hass: HomeAssistant, **read: Any) -> Any:
    """The panel coordinator, with only its read of the panel replaced."""
    from custom_components.panel_assistant.coordinator import (
        HaPaneldDataUpdateCoordinator,
    )

    entry = MockConfigEntry(domain=DOMAIN, title="Hall")
    entry.add_to_hass(hass)
    coordinator: Any = HaPaneldDataUpdateCoordinator(hass, MagicMock(), entry.entry_id)
    coordinator._async_update_data = AsyncMock(**read)
    return coordinator


async def test_a_store_hands_its_write_to_our_hook(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.storage.Store._async_write_data",
        used_in="failure_store.py and panel_backup.py",
        owners_lose="panel backups, and the Repair and report for a failed update",
    ):
        from custom_components.panel_assistant.failure_store import _AcknowledgedStore
        from custom_components.panel_assistant.panel_backup import _BackupIndex

        os.makedirs(hass.config.path(".storage"), exist_ok=True)
        report = _AcknowledgedStore(hass, 1, "canary_report", atomic_writes=True)
        await report.async_save({"saved": "plainly"})
        assert await _saved(hass, "canary_report") == {"saved": "plainly"}
        assert await report.async_save_if_current({"saved": "staged"}, lambda: True)
        assert await _saved(hass, "canary_report") == {"saved": "staged"}

        index = _BackupIndex(hass, 1, "canary_index", atomic_writes=True)
        await index.async_save_if_current({"saved": "staged"}, lambda: None)
        assert await _saved(hass, "canary_index") == {"saved": "staged"}


def test_a_staged_write_is_core_s_own_json(tmp_path: Path) -> None:
    with core_part(
        "homeassistant.helpers.json.prepare_save_json",
        used_in="failure_store.py and panel_backup.py",
        owners_lose="deleting a panel backup, and clearing a failed update's report",
    ):
        from homeassistant.util.json import load_json

        from custom_components.panel_assistant import failure_store, panel_backup

        for stage in (
            failure_store._stage_conditional_report,
            panel_backup._stage_conditional_backup_index,
        ):
            staged = stage(str(tmp_path / "target"), {"data": {"name": "Küche"}})
            assert load_json(staged) == {"data": {"name": "Küche"}}


async def test_a_failed_write_reaches_our_store_s_own_error(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.util.file.WriteError",
        used_in="failure_store.py, panel_backup.py, entity_filter_store.py,"
        " local_account.py, local_https.py, profile_library.py and"
        " release_summaries.py",
        owners_lose="a clear answer, rather than a crash, when Home Assistant's disk"
        " is full or read-only",
    ):
        from custom_components.panel_assistant.failure_store import (
            UpdateReportStorageError,
            _AcknowledgedStore,
        )

        store = _AcknowledgedStore(hass, 1, "canary_blocked", atomic_writes=True)
        # A folder with something in it cannot be replaced by the saved file.
        os.makedirs(hass.config.path(".storage", "canary_blocked", "full"))
        with pytest.raises(UpdateReportStorageError):
            await store.async_save({})


async def test_a_deferred_write_can_be_flushed_while_core_stops(
    hass: HomeAssistant,
) -> None:
    with core_part(
        "homeassistant.helpers.storage.Store._async_handle_write_data",
        used_in="entity_filter_store.py",
        owners_lose="a dashboard filter put back safely when Home Assistant stops"
        " during a change to it",
    ):
        from custom_components.panel_assistant import entity_filter_store

        saved = {"rules": ["restored"]}
        undo = entity_filter_store._UnconfirmedWrite(
            "canary_filter", 1, 1, saved, None, rollback_required=True
        )
        hass.data[DOMAIN] = {entity_filter_store._DATA_UNCONFIRMED_WRITE: undo}
        store = entity_filter_store._ManualStore(hass, 1, "canary_filter")
        hass.set_state(CoreState.stopping)
        try:
            await store.async_save(saved, rollback=undo)
        finally:
            hass.set_state(CoreState.running)
        assert store.confirmed == await _saved(hass, "canary_filter") == saved


async def test_a_read_only_store_leaves_the_file_alone(hass: HomeAssistant) -> None:
    with core_part(
        "the read_only option of homeassistant.helpers.storage.Store",
        used_in="entity_filter_documents.py, entity_filter_retirement.py and"
        " entity_filter_store.py",
        owners_lose="checking a saved dashboard filter without the check changing it",
    ):
        await Store[dict[str, Any]](hass, 1, "canary_read").async_save({"kept": True})
        reader = Store[dict[str, Any]](hass, 1, "canary_read", read_only=True)
        await reader.async_save({"kept": False})
        assert await reader.async_load() == {"kept": True}


async def test_an_expected_restart_is_not_logged_as_an_error(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    with core_part(
        "homeassistant.helpers.update_coordinator.DataUpdateCoordinator._async_refresh",
        used_in="coordinator.py",
        owners_lose="panel readings altogether, or a log free of errors while an"
        " update restarts the panel's app",
    ):
        from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

        coordinator = _coordinator(hass, side_effect=UpdateFailed("restarting"))
        # Our override passes these on by position.
        assert (
            list(inspect.signature(coordinator._async_refresh).parameters)
            == list(inspect.signature(DataUpdateCoordinator._async_refresh).parameters)[
                1:
            ]
        )
        coordinator.expected_restart = True
        await coordinator.async_refresh()
        assert coordinator.last_update_success is False
        assert "Error fetching" not in caplog.text


async def test_a_finished_refresh_calls_our_hook(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.update_coordinator"
        ".DataUpdateCoordinator._async_refresh_finished",
        used_in="coordinator.py",
        owners_lose="the Finish setting up Repair clearing itself once the panel is"
        " set up",
    ):
        from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_OWED

        coordinator = _coordinator(hass, return_value=None)
        entry = coordinator.config_entry
        hass.config_entries.async_update_entry(
            entry, data={CONF_DEVICE_SETUP_OWED: True}
        )
        with patch(
            "custom_components.panel_assistant.coordinator.async_observe_completion"
        ) as observe:
            await coordinator.async_refresh()
        observe.assert_called_once_with(hass, entry)


async def test_a_coordinator_stamps_its_last_good_read(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.update_coordinator"
        ".TimestampDataUpdateCoordinator.last_update_success_time",
        used_in="diagnostics.py",
        owners_lose="the age of the panel's readings in downloaded diagnostics",
    ):
        coordinator = _coordinator(hass, return_value=None)
        await coordinator.async_refresh()
        assert isinstance(coordinator.last_update_success_time, datetime)


@pytest.mark.skipif(
    CORE < (2026, 12),
    reason="Home Assistant logs an unreachable device as an error before 2026.12",
)
async def test_an_unreachable_panel_is_not_logged_as_an_error(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    with core_part(
        "homeassistant.helpers.update_coordinator.UpdateFailedUnreachable",
        used_in="coordinator.py",
        owners_lose="a log free of errors when a panel is only switched off",
    ):
        from custom_components.panel_assistant.coordinator import _UNREACHABLE

        caplog.set_level(logging.INFO)
        coordinator = _coordinator(hass, side_effect=_UNREACHABLE("switched off"))
        await coordinator.async_refresh()
        [record] = [r for r in caplog.records if "switched off" in r.getMessage()]
        assert record.levelno == logging.INFO


async def test_a_platform_says_whether_its_setup_finished(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    with core_part(
        "homeassistant.helpers.entity_platform.EntityPlatform._setup_complete",
        used_in="voice_platform.py",
        owners_lose="Assist voice control of a panel after its first setup fails,"
        " or after the panel's entry is reloaded",
    ):
        from custom_components.panel_assistant import assist_satellite, voice_platform

        assert await async_setup_component(hass, "homeassistant", {})
        # Our own component is up already when a panel first offers voice.
        hass.config.components.add(DOMAIN)
        entry = MockConfigEntry(domain=DOMAIN, state=ConfigEntryState.LOADED)
        entry.add_to_hass(hass)
        loaded: list[Platform] = []
        setup = AsyncMock(side_effect=[ValueError("controlled"), None])
        monkeypatch.setattr(assist_satellite, "async_setup_entry", setup)
        await voice_platform.async_load_voice(hass, entry, loaded)
        assert loaded == []
        await voice_platform.async_load_voice(hass, entry, loaded)
        assert loaded == [Platform.ASSIST_SATELLITE]


@pytest.mark.skipif(
    CORE < (2026, 11), reason="Home Assistant has no child devices before 2026.11"
)
async def test_a_child_device_sits_in_its_parent_s_area(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.device_registry.async_get_effective_area_id",
        used_in="device_areas.py",
        owners_lose="the room of a device that is part of another, so dashboard"
        " filters, room volume and presence miss it",
    ):
        from custom_components.panel_assistant.device_areas import device_area_id

        entry = MockConfigEntry()
        entry.add_to_hass(hass)
        registry: Any = dr.async_get(hass)
        area = ar.async_get(hass).async_create("Hall")
        parent = registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("canary", "parent")}
        )
        registry.async_update_device(parent.id, area_id=area.id)
        child = registry.async_get_or_create_child(
            config_entry_id=entry.entry_id,
            identifiers={("canary", "child")},
            parent_device_id=parent.id,
        )
        assert device_area_id(hass, child) == area.id


@pytest.mark.skipif(
    CORE < (2026, 11), reason="Home Assistant takes plain keywords before 2026.11"
)
async def test_a_device_card_is_created_from_its_info(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.device_registry"
        ".DeviceRegistry.async_get_or_create_from_info",
        used_in="__init__.py",
        owners_lose="the panel itself: its entry no longer loads",
    ):
        from custom_components.panel_assistant.device import panel_device_info

        entry = MockConfigEntry(domain=DOMAIN)
        entry.add_to_hass(hass)
        registry: Any = dr.async_get(hass)
        device = registry.async_get_or_create_from_info(
            config_entry_id=entry.entry_id,
            device_info=panel_device_info(entry.entry_id, None, "Hall"),
        )
        assert (device.name, device.identifiers) == ("Hall", {(DOMAIN, entry.entry_id)})


@pytest.mark.skipif(
    CORE < (2026, 11), reason="Device info is a plain dictionary before 2026.11"
)
def test_device_info_lists_only_what_was_set() -> None:
    with core_part(
        "homeassistant.helpers.device_registry.DeviceInfo.as_dict",
        used_in="device.py",
        owners_lose="a panel's device card that follows its version, model and address",
    ):
        from custom_components.panel_assistant.device import panel_device_info

        info: Any = panel_device_info("entry", None, "Hall", panel_url="http://p/")
        assert info.as_dict() == {
            "identifiers": {(DOMAIN, "entry")},
            "name": "Hall",
            "configuration_url": "http://p/",
        }


async def test_supervisor_jobs_say_why_core_stops(hass: HomeAssistant) -> None:
    with core_part(
        'hass.data["hassio_jobs_coordinator"]',
        used_in="lifecycle.py",
        owners_lose="panels saying that Home Assistant is updating or restarting, and"
        " about how long it will take",
    ):
        from aiohasupervisor.models import Job, JobsInfo
        from homeassistant.components.hassio import coordinator as hassio
        from homeassistant.components.hassio.const import JOBS_COORDINATOR

        from custom_components.panel_assistant.lifecycle import CoreLifecycle

        job = Job(
            name="home_assistant_core_update",
            reference=None,
            uuid=uuid4(),
            progress=0,
            stage=None,
            done=False,
            errors=[],
            created=dt_util.utcnow(),
            child_jobs=[],
            extra=None,
        )
        supervisor = MagicMock()
        supervisor.jobs.info = AsyncMock(return_value=JobsInfo([], [job]))
        with patch.object(hassio, "get_supervisor_client", return_value=supervisor):
            jobs = hassio.SupervisorJobsCoordinator(hass, MockConfigEntry())
        await jobs.async_refresh()
        hass.data[JOBS_COORDINATOR] = jobs
        assert CoreLifecycle(hass)._stop_reason() == "core_update"


async def test_core_reports_what_it_is_still_starting(hass: HomeAssistant) -> None:
    with core_part(
        "homeassistant.helpers.bootstrap_progress.async_subscribe_bootstrap_progress"
        " (SIGNAL_BOOTSTRAP_INTEGRATIONS before 2027.1)",
        used_in="lifecycle.py",
        owners_lose="panels naming the integrations Home Assistant is still starting",
    ):
        from homeassistant import bootstrap

        from custom_components.panel_assistant.lifecycle import CoreLifecycle

        # Core's own watcher, which 2027.1 renamed, sends the progress. Older
        # versions do not tell it when startup began.
        core: Any = bootstrap
        watch = getattr(core, "WatchPendingSetups", None) or core._WatchPendingSetups
        now = monotonic()
        details = [{("example_hub", None): now}, now]
        hass.set_state(CoreState.starting)
        lifecycle = CoreLifecycle(hass)
        watcher = watch(hass, *details[: len(inspect.signature(watch).parameters) - 1])
        watcher.async_start()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
        starting = lifecycle.snapshot()["starting_integrations"]
        watcher.async_stop()
        assert starting == ["Example Hub"]


def test_a_refused_update_keeps_its_own_message() -> None:
    with core_part(
        "homeassistant.exceptions.HomeAssistantError._message",
        used_in="update_errors.py",
        owners_lose="the reason a panel refused an update, in the log and in actions",
    ):
        from custom_components.panel_assistant.update_errors import _UpdateRefusalError

        assert (
            str(_UpdateRefusalError("Hall", "low battery"))
            == "Hall refused the update: low battery"
        )


def test_entry_ids_are_recognised() -> None:
    with core_part(
        "homeassistant.util.ulid",
        used_in="install_receipt.py",
        owners_lose="resuming a panel install after Home Assistant restarts",
    ):
        from homeassistant.util.ulid import ulid_now

        from custom_components.panel_assistant.install_receipt import (
            _is_config_entry_id,
        )

        assert _is_config_entry_id(ulid_now())


def test_a_served_certificate_is_read_without_trusting_it() -> None:
    with core_part(
        "homeassistant.util.ssl.client_context_no_verify",
        used_in="ha_certificate.py",
        owners_lose="panels trusting a Home Assistant that uses its own certificate",
    ):
        import ssl

        from homeassistant.util.ssl import client_context_no_verify

        context = client_context_no_verify()
        assert (context.verify_mode, context.check_hostname) == (ssl.CERT_NONE, False)


def test_a_long_entity_list_is_split_for_the_database() -> None:
    with core_part(
        "homeassistant.util.collection.chunked_or_all",
        used_in="entity_filter_volume.py",
        owners_lose="how busy each entity is, when choosing a dashboard's filter",
    ):
        from homeassistant.util.collection import chunked_or_all

        assert [list(part) for part in chunked_or_all([1, 2, 3], 2)] == [[1, 2], [3]]
