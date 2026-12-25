"""An unfinished install never blocks its panel.

Each test drives the real config flow against the real receipt store and the
real executor; only the network, ADB and the panel itself are stand-ins.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import timedelta
from ipaddress import ip_address
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant import install_executor, install_jobs
from custom_components.panel_assistant.adb_credentials import AdbCredential
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.client import HaPaneldClient, PanelAddress
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL
from custom_components.panel_assistant.install_artifacts import (
    ArtifactCustodyError,
    ArtifactErrorCode,
)
from custom_components.panel_assistant.install_executor import (
    async_get_install_executor,
    async_resume_loaded_install_jobs,
)
from custom_components.panel_assistant.install_jobs import (
    InstallJobManager,
    InstallJobReceipt,
    InstallJobStoreError,
    InstallPhase,
    InstallResultCode,
    async_get_install_job_manager,
    install_plan_sha256,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)

from . import config_flow_helpers, install_executor_harness
from .config_flow_helpers import (
    HEALTH,
    RELEASE,
    _choose_version,
    _start_step,
    _zeroconf_info,
)
from .install_executor_harness import (
    CREDENTIAL_ID,
    Harness,
    artifact,
    create_job,
    one_failed_read,
    seed_phase,
    target,
)

# Bind the shared autouse fixtures here so pytest applies them to this module.
install_release_catalog = config_flow_helpers.install_release_catalog
emulate_home_assistant_store_file = (
    install_executor_harness.emulate_home_assistant_store_file
)

SEEDED = target()
SEEDED_IP = SEEDED.pinned_address
OTHER_IP = "192.168.250.77"
CREDENTIAL = AdbCredential(signer=object(), generation_id=CREDENTIAL_ID)
CLEAN_PANEL = InstallTargetProbe(
    state=InstallTargetState.INSTALL_CANDIDATE,
    model=SEEDED.model,
    serial=SEEDED.adb_serial,
    primary_abi=SEEDED.primary_abi,
    android_sdk=SEEDED.android_sdk,
)
FLOW = "custom_components.panel_assistant.config_flow"
FLOW_LOG = "custom_components.panel_assistant.config_flow"
EXECUTOR_LOG = "custom_components.panel_assistant.install_executor"
JOBS_LOG = "custom_components.panel_assistant.install_jobs"


@pytest.fixture(autouse=True)
def harness(monkeypatch: pytest.MonkeyPatch) -> Harness:
    """The panel, ADB and download stand-ins behind the real executor."""
    return Harness(monkeypatch, expected_version=RELEASE.version)


@pytest.fixture(autouse=True)
def pins() -> Iterator[dict[str, str]]:
    """Resolve the seeded host name to its panel; an IP literal pins to itself."""
    table = {SEEDED.address: SEEDED_IP}

    async def _pin(_hass: HomeAssistant, address: PanelAddress) -> PinnedPanelTarget:
        return PinnedPanelTarget(
            original=address,
            pinned=PanelAddress(
                host=table.get(address.host, address.host), port=address.port
            ),
        )

    async def _revalidate(
        _hass: HomeAssistant, pinned: PinnedPanelTarget
    ) -> PinnedPanelTarget:
        return pinned

    with (
        patch(f"{FLOW}.async_pin_install_target", AsyncMock(side_effect=_pin)),
        patch(
            f"{FLOW}.async_revalidate_install_target",
            AsyncMock(side_effect=_revalidate),
        ),
    ):
        yield table


@contextmanager
def _clean_panel() -> Iterator[None]:
    """A panel with network ADB open and no app: the flow offers to install."""
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            f"{FLOW}.async_probe_install_target", AsyncMock(return_value=CLEAN_PANEL)
        ),
        patch(f"{FLOW}.async_resolve_install_choice", AsyncMock(return_value=RELEASE)),
        patch(f"{FLOW}.async_get_adb_credential", AsyncMock(return_value=CREDENTIAL)),
        patch(
            f"{FLOW}.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
    ):
        yield


@contextmanager
def _next_job_save(*, lands: bool, then: Callable[[], None]) -> Iterator[None]:
    """Trouble at the next save of the receipts; every later one is sound."""
    real = Store.async_save
    met = False

    async def _save(store: Store[Any], data: Any) -> None:
        nonlocal met
        if met or store.key != f"{DOMAIN}.install_jobs":
            await real(store, data)
            return
        met = True
        if lands:
            await real(store, data)
        then()

    with patch.object(Store, "async_save", _save):
        yield


async def _add(hass: HomeAssistant, address: str) -> dict[str, Any]:
    form = await _start_step(hass, "add_panel")
    return await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_ADDRESS: address}
    )


async def _choose(hass: HomeAssistant, menu: dict[str, Any], option: str) -> dict:
    assert menu["type"] is FlowResultType.MENU
    assert option in menu["menu_options"]
    return await hass.config_entries.flow.async_configure(
        menu["flow_id"], {"next_step_id": option}
    )


async def _approve_another(
    manager: InstallJobManager,
    address: str = "panel-two.local",
    pinned_address: str = OTHER_IP,
    adb_serial: str = "SERIAL-2",
) -> InstallJobReceipt:
    """An approved install of another panel, which nobody has started."""
    other = replace(
        SEEDED,
        address=address,
        pinned_address=pinned_address,
        adb_serial=adb_serial,
    )
    approved, _created = await manager.async_create_or_join(
        other,
        artifact(),
        install_plan_sha256(other, artifact(), CREDENTIAL_ID),
        CREDENTIAL_ID,
    )
    return approved


async def _stored(hass: HomeAssistant, job_id: str) -> InstallJobReceipt:
    return await (await async_get_install_job_manager(hass)).async_get(job_id)


def _install_issues(hass: HomeAssistant) -> list[str]:
    return [
        issue_id for (domain, issue_id) in ir.async_get(hass).issues if domain == DOMAIN
    ]


def _logged(caplog: pytest.LogCaptureFixture, logger: str, *parts: str) -> bool:
    return any(
        record.name == logger and all(part in record.getMessage() for part in parts)
        for record in caplog.records
    )


@pytest.mark.parametrize(
    "phase", [InstallPhase.DOWNLOADING, InstallPhase.HEALTHY_UNCLAIMED]
)
async def test_the_same_panel_by_another_name_is_offered_its_unfinished_install(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, phase: InstallPhase
) -> None:
    """Typing the panel's IP address after installing by host name is no fault."""
    receipt, _manager = await seed_phase(hass, phase)

    with caplog.at_level(logging.WARNING):
        result = await _add(hass, SEEDED_IP)

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "install_unfinished"
    assert result["menu_options"] == ["resume_install", "cancel_install"]
    assert result["description_placeholders"] == {
        "address": SEEDED_IP,
        "existing_address": SEEDED.address,
        "version": receipt.artifact.version_name,
    }
    assert (await _stored(hass, receipt.job_id)).phase is phase
    assert _logged(
        caplog,
        FLOW_LOG,
        "unfinished install",
        f"requested={SEEDED_IP}",
        f"existing={SEEDED.address}",
        f"stage={phase.value}",
        f"job={receipt.job_id}",
    )


async def test_a_panel_whose_name_now_resolves_elsewhere_is_offered_its_install(
    hass: HomeAssistant, pins: dict[str, str]
) -> None:
    """A panel that moved network keeps its name and meets its old install."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    pins[SEEDED.address] = OTHER_IP

    result = await _add(hass, SEEDED.address)

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "install_unfinished"
    assert result["description_placeholders"]["existing_address"] == SEEDED.address
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.HEALTHY_UNCLAIMED


async def test_cancelling_an_unstarted_install_frees_the_panel_for_a_new_one(
    hass: HomeAssistant, harness: Harness
) -> None:
    """Cancel ends the old job as cancelled and the same dialog installs afresh."""
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)

    with _clean_panel():
        menu = await _add(hass, SEEDED_IP)
        version = await _choose(hass, menu, "cancel_install")
        ended = await _stored(hass, receipt.job_id)
        removed_before_ending = list(harness.local_cleanup_job_ids)
        preview = await _choose_version(hass, version)
        progress = await hass.config_entries.flow.async_configure(
            preview["flow_id"], {}
        )
        await hass.async_block_till_done()

    assert ended.phase is InstallPhase.CANCELLED
    assert ended.result_code is InstallResultCode.CANCELLED_BY_USER
    assert ended.cancel_requested
    assert len(removed_before_ending) == 1, "the old job's download is removed first"
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    jobs = await (await async_get_install_job_manager(hass)).async_list()
    fresh = [job for job in jobs if job.job_id != receipt.job_id]
    assert len(fresh) == 1
    assert fresh[0].target.address == SEEDED_IP
    assert fresh[0].target.adb_serial == SEEDED.adb_serial


async def test_cancelling_a_healthy_unclaimed_install_lets_it_go_without_a_repair(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The app stays installed; its receipt is ended by name and nothing is raised."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)

    with _clean_panel(), caplog.at_level(logging.WARNING):
        menu = await _add(hass, SEEDED_IP)
        result = await _choose(hass, menu, "cancel_install")
        await hass.async_block_till_done()

    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert ended.result_code is InstallResultCode.VERIFICATION_REQUIRED
    assert ended.failure_stage is InstallPhase.HEALTHY_UNCLAIMED
    assert ended.result_subcode == "job:cancelled_by_owner"
    assert ended.health_checked_at is None
    assert _install_issues(hass) == []
    assert not _logged(caplog, JOBS_LOG, "install failure")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "choose_version"
    assert _logged(
        caplog,
        EXECUTOR_LOG,
        "ended an unfinished install",
        "reason=cancelled_by_owner",
        f"job={receipt.job_id}",
    )


async def test_carrying_on_resumes_the_same_job_under_its_own_address(
    hass: HomeAssistant, harness: Harness
) -> None:
    """Carry on attaches to the install already started; no second job exists."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_entered = asyncio.Event()
    harness.stage_release = asyncio.Event()

    menu = await _add(hass, SEEDED_IP)
    progress = await _choose(hass, menu, "resume_install")
    await harness.stage_entered.wait()
    reopened = await hass.config_entries.flow.async_configure(progress["flow_id"])
    harness.stage_release.set()
    await hass.async_block_till_done()

    for shown in (progress, reopened):
        assert shown["type"] is FlowResultType.SHOW_PROGRESS
        assert shown["step_id"] == "install_progress"
        assert shown["description_placeholders"] == {"address": SEEDED.address}
    jobs = await (await async_get_install_job_manager(hass)).async_list()
    assert [job.job_id for job in jobs] == [receipt.job_id]
    assert jobs[0].phase is InstallPhase.HEALTHY_UNCLAIMED
    assert harness.events.count("install") == 1


async def test_a_second_address_of_one_panel_meets_its_install_at_the_install_press(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The serial is known only at Install; that is where the same panel is seen."""
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)

    with _clean_panel(), caplog.at_level(logging.WARNING):
        preview = await _choose_version(hass, await _add(hass, OTHER_IP))
        result = await hass.config_entries.flow.async_configure(preview["flow_id"], {})
        again = await _choose(hass, result, "cancel_install")

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "install_unfinished"
    assert result["menu_options"] == ["resume_install", "cancel_install"]
    assert result["description_placeholders"] == {
        "address": OTHER_IP,
        "existing_address": SEEDED.address,
        "version": receipt.artifact.version_name,
    }
    assert _logged(caplog, FLOW_LOG, "unfinished install", f"requested={OTHER_IP}")
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.CANCELLED
    assert again["type"] is FlowResultType.FORM
    assert again["step_id"] == "choose_version"


@pytest.mark.parametrize(
    ("minutes", "ended"),
    [(14, False), (16, True)],
)
async def test_an_install_nobody_is_advancing_ends_before_it_can_refuse_the_panel(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    minutes: int,
    ended: bool,
) -> None:
    """After a quarter of an hour untouched, the old job is ended, not obeyed."""
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    freezer.tick(timedelta(minutes=minutes))

    with _clean_panel(), caplog.at_level(logging.WARNING):
        result = await _add(hass, SEEDED_IP)
        await hass.async_block_till_done()

    stored = await _stored(hass, receipt.job_id)
    if not ended:
        assert result["type"] is FlowResultType.MENU
        assert stored.phase is InstallPhase.DOWNLOADING
        return
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "choose_version"
    assert stored.phase is InstallPhase.FAILED
    assert stored.result_code is InstallResultCode.TRANSPORT_FAILED
    assert stored.failure_stage is InstallPhase.DOWNLOADING
    assert stored.result_subcode == "job:stalled"
    assert _logged(
        caplog,
        EXECUTOR_LOG,
        "ended an unfinished install",
        f"panel={SEEDED.address}",
        "stage=downloading",
        "reason=stalled",
    )
    assert len(_install_issues(hass)) == 1


@pytest.mark.parametrize(("hours", "ended"), [(23, False), (25, True)])
async def test_a_healthy_install_nobody_claimed_ends_itself_after_a_day(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hours: int,
    ended: bool,
) -> None:
    """No dialog and no new attempt is needed: time alone lets the receipt go."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    assert await async_resume_loaded_install_jobs(hass) == ()

    freezer.tick(timedelta(hours=hours))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    stored = await _stored(hass, receipt.job_id)
    if not ended:
        assert stored.phase is InstallPhase.HEALTHY_UNCLAIMED
        return
    assert stored.phase is InstallPhase.RECOVERY_REQUIRED
    assert stored.result_subcode == "job:unclaimed_expired"
    assert stored.failure_stage is InstallPhase.HEALTHY_UNCLAIMED
    assert _install_issues(hass) == []


async def test_a_stopped_worker_ends_its_job_by_itself_and_names_it(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A worker that died mid-copy leaves a job that ends on its own clock."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_error = OSError("the copy broke")
    executor = await async_get_install_executor(hass)

    with pytest.raises(OSError, match="the copy broke"):
        await executor.async_wait(receipt.job_id)
    await hass.async_block_till_done()
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.STAGING

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    stored = await _stored(hass, receipt.job_id)
    assert stored.phase is InstallPhase.FAILED
    assert stored.result_code is InstallResultCode.TRANSPORT_FAILED
    assert stored.failure_stage is InstallPhase.STAGING
    assert stored.result_subcode == "job:worker_stopped"


async def test_adding_the_panel_again_after_its_worker_stopped_shows_its_result(
    hass: HomeAssistant, harness: Harness
) -> None:
    """Nobody is told to restart Home Assistant: the dead job ends at the press."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_error = OSError("the copy broke")
    executor = await async_get_install_executor(hass)
    with pytest.raises(OSError, match="the copy broke"):
        await executor.async_wait(receipt.job_id)
    await hass.async_block_till_done()

    result = await _add(hass, SEEDED.address)
    with _clean_panel():
        again = await _add(hass, SEEDED.address)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_transport_failed"
    stored = await _stored(hass, receipt.job_id)
    assert stored.phase is InstallPhase.FAILED
    assert stored.result_subcode == "job:worker_stopped"
    assert again["type"] is FlowResultType.FORM
    assert again["step_id"] == "choose_version"


async def test_another_name_meets_no_install_whose_worker_stopped(
    hass: HomeAssistant, harness: Harness
) -> None:
    """A dead job is ended, not offered, when the panel is added by another name."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_error = OSError("the copy broke")
    executor = await async_get_install_executor(hass)
    with pytest.raises(OSError, match="the copy broke"):
        await executor.async_wait(receipt.job_id)
    await hass.async_block_till_done()

    with _clean_panel():
        result = await _add(hass, SEEDED_IP)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "choose_version"
    assert (await _stored(hass, receipt.job_id)).result_subcode == "job:worker_stopped"


@pytest.mark.parametrize("address", [SEEDED.address, SEEDED_IP, OTHER_IP])
async def test_any_address_first_says_the_panel_may_still_be_installing(
    hass: HomeAssistant, harness: Harness, address: str
) -> None:
    """The worker stopped during the install itself, whose answer never came."""
    harness.expected_version = "0.1.0"
    harness.install_error = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    harness.local_cleanup_error = ArtifactCustodyError(ArtifactErrorCode.IO_FAILED)
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    executor = await async_get_install_executor(hass)
    with suppress(ArtifactCustodyError):
        await executor.async_wait(receipt.job_id)
    await hass.async_block_till_done()
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.INSTALLING
    assert harness.events.count("install") == 1
    harness.expected_version = RELEASE.version
    harness.install_error = harness.local_cleanup_error = None

    async def press_install() -> dict[str, Any]:
        shown = await _add(hass, address)
        if shown["type"] is FlowResultType.FORM:
            shown = await _choose_version(hass, shown)
            shown = await hass.config_entries.flow.async_configure(shown["flow_id"], {})
        await hass.async_block_till_done()
        return shown

    with _clean_panel():
        told = await press_install()
        assert harness.events.count("install") == 1
        assert told["type"] is FlowResultType.ABORT
        assert told["reason"] == "install_verification_required"
        stored = await _stored(hass, receipt.job_id)
        assert stored.phase is InstallPhase.RECOVERY_REQUIRED

        assert (await press_install())["type"] is FlowResultType.SHOW_PROGRESS


@pytest.mark.parametrize("option", ["resume_install", "cancel_install"])
async def test_an_open_menu_first_says_the_panel_may_still_be_installing(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
    option: str,
) -> None:
    """The worker stops during the install itself while the menu is open."""
    harness.expected_version = "0.1.0"
    harness.install_error = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    harness.local_cleanup_error = ArtifactCustodyError(ArtifactErrorCode.IO_FAILED)
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    executor = await async_get_install_executor(hass)

    with _clean_panel():
        menu = await _add(hass, SEEDED_IP)
        with suppress(ArtifactCustodyError):
            await executor.async_wait(receipt.job_id)
        await hass.async_block_till_done()
        harness.install_error = harness.local_cleanup_error = None
        if option == "resume_install":
            # It ends by itself before the owner chooses.
            freezer.tick(timedelta(minutes=16))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()
        told = await _choose(hass, menu, option)

    assert told["type"] is FlowResultType.ABORT
    assert told["reason"] == "install_verification_required"


async def test_only_the_met_install_decides_what_the_dialog_says(
    hass: HomeAssistant, harness: Harness, freezer: FrozenDateTimeFactory
) -> None:
    """Another panel's install that ends in the same look is not shown."""
    assert await async_setup_component(hass, DOMAIN, {})
    harness.expected_version = "0.1.0"
    harness.install_error = InstallAdbError(InstallAdbErrorCode.INSTALL_AMBIGUOUS)
    harness.local_cleanup_error = ArtifactCustodyError(ArtifactErrorCode.IO_FAILED)
    met, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    other = await _approve_another(await async_get_install_job_manager(hass))
    executor = await async_get_install_executor(hass)
    with suppress(ArtifactCustodyError):
        await executor.async_wait(other.job_id)
    await hass.async_block_till_done()
    harness.install_error = harness.local_cleanup_error = None
    freezer.tick(timedelta(hours=25))

    with _clean_panel():
        shown = await _add(hass, SEEDED_IP)

    assert (await _stored(hass, met.job_id)).is_terminal
    assert (await _stored(hass, other.job_id)).phase is InstallPhase.RECOVERY_REQUIRED
    assert shown["step_id"] == "choose_version"


@pytest.mark.parametrize("address", [SEEDED.address, SEEDED_IP])
async def test_adding_one_panel_leaves_the_stopped_install_of_another(
    hass: HomeAssistant, harness: Harness, address: str
) -> None:
    """The other panel may still be installing, and its owner is told first."""
    harness.expected_version = "0.1.0"
    harness.stage_error = OSError("the copy broke")
    manager = await async_get_install_job_manager(hass)
    executor = await async_get_install_executor(hass)
    another = replace(
        SEEDED,
        address="panel-two.local",
        pinned_address=OTHER_IP,
        adb_serial="SERIAL-2",
    )
    jobs = [await create_job(manager, selected_target=p) for p in (SEEDED, another)]
    for job in jobs:
        with pytest.raises(OSError, match="the copy broke"):
            await executor.async_wait(job.job_id)
    await hass.async_block_till_done()

    with _clean_panel():
        await _add(hass, address)

    added, left = [await _stored(hass, job.job_id) for job in jobs]
    assert added.result_subcode == "job:worker_stopped"
    assert left.phase is InstallPhase.STAGING


async def test_the_same_name_resumes_a_safe_job_however_long_it_stood(
    hass: HomeAssistant, harness: Harness, freezer: FrozenDateTimeFactory
) -> None:
    """Asking by the name the install was started under still carries it on."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    freezer.tick(timedelta(hours=3))

    progress = await _add(hass, SEEDED.address)
    await hass.async_block_till_done()

    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    (job,) = await (await async_get_install_job_manager(hass)).async_list()
    assert job.job_id == receipt.job_id
    assert job.phase is InstallPhase.HEALTHY_UNCLAIMED


async def test_an_open_dialog_shows_the_result_when_its_worker_stops(
    hass: HomeAssistant, harness: Harness
) -> None:
    """The dialog that was watching the install ends with what happened to it."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_error = OSError("the copy broke")

    progress = await _add(hass, SEEDED.address)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(progress["flow_id"])

    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    assert harness.events.count("stage") == 1
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_transport_failed"
    stored = await _stored(hass, receipt.job_id)
    assert stored.phase is InstallPhase.FAILED
    assert stored.failure_stage is InstallPhase.STAGING
    assert stored.result_subcode == "job:worker_stopped"


async def test_an_unreadable_receipt_store_is_refused_with_its_cause_in_the_log(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The dialog still refuses; the log now says which check refused."""
    await seed_phase(hass, InstallPhase.DOWNLOADING)
    hass_storage[f"{DOMAIN}.install_jobs"]["data"]["format"] = "not-the-format"

    with caplog.at_level(logging.WARNING):
        result = await _add(hass, SEEDED_IP)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "install_receipt_error"}
    refusal = [
        record
        for record in caplog.records
        if record.name == FLOW_LOG and "setup refused" in record.getMessage()
    ]
    assert len(refusal) == 1
    message = refusal[0].getMessage()
    assert "step=add_panel" in message
    assert "error=install_receipt_error" in message
    assert f"panel={SEEDED_IP}" in message
    assert "cause=InstallJobStoreError" in message
    assert refusal[0].exc_info is not None, "the traceback names the failed check"


async def test_an_ordinary_refusal_is_logged_with_what_the_panel_answered(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Every refusal a person sees has a log line a helper can read."""
    unreachable = InstallTargetProbe(state=InstallTargetState.ADB_UNREACHABLE)
    timed_out = CannotConnectError()
    timed_out.__cause__ = TimeoutError()
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=timed_out),
        ),
        patch(
            f"{FLOW}.async_probe_install_target", AsyncMock(return_value=unreachable)
        ),
        patch(f"{FLOW}._async_host_answers", AsyncMock(return_value=False)),
        caplog.at_level(logging.WARNING),
    ):
        result = await _add(hass, OTHER_IP)

    assert result["errors"] == {"base": "panel_unreachable"}
    assert _logged(
        caplog,
        FLOW_LOG,
        "setup refused",
        "step=add_panel",
        "error=panel_unreachable",
        f"panel={OTHER_IP}",
        f"cause=port_8888=timed_out adb_state=adb_unreachable pinned={OTHER_IP}",
    )


async def test_a_refusing_end_of_the_dialog_is_logged(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """An install that ended badly is a refusal; a duplicate announcement is not."""
    harness_receipt, manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    claimed = await manager.async_claim(
        harness_receipt.job_id, harness_receipt.revision
    )
    await manager.async_transition(
        claimed.job_id,
        claimed.revision,
        InstallPhase.FAILED,
        result_code=InstallResultCode.TRANSPORT_FAILED,
        result_subcode="transport:refused",
    )
    caplog.clear()

    with caplog.at_level(logging.DEBUG, logger=FLOW_LOG):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "repair_finalize"},
            data={"job_id": harness_receipt.job_id},
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_transport_failed"
    (record,) = [
        r for r in caplog.records if r.name == FLOW_LOG and "setup refused" in r.message
    ]
    assert record.levelno == logging.WARNING
    assert "error=install_transport_failed" in record.getMessage()


async def test_an_announcement_that_is_no_panel_is_not_logged_as_a_refusal(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Announcements arrive all day; an uninteresting one stays out of the log."""
    announcement = ZeroconfServiceInfo(
        ip_address=ip_address(OTHER_IP),
        ip_addresses=[ip_address(OTHER_IP)],
        port=4444,
        hostname="Android.local.",
        type="_adb._tcp.local.",
        name="adb-SERIAL9._adb._tcp.local.",
        properties={},
    )

    with caplog.at_level(logging.DEBUG, logger=FLOW_LOG):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_ZEROCONF}, data=announcement
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_panel"
    (record,) = [
        r for r in caplog.records if r.name == FLOW_LOG and "setup refused" in r.message
    ]
    assert record.levelno == logging.DEBUG


async def test_an_install_changing_the_panel_can_only_be_carried_on(
    hass: HomeAssistant, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While Android installs the package, cancel is not on offer and does nothing."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    entered, release = asyncio.Event(), asyncio.Event()

    async def held_install(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        return await harness.async_install(*args, **kwargs)

    monkeypatch.setattr(install_executor, "async_install_staged_apk", held_install)
    executor = await async_get_install_executor(hass)
    worker = await executor.async_ensure_job(receipt.job_id)
    assert worker is not None
    await entered.wait()

    menu = await _add(hass, SEEDED_IP)
    cancelled = await executor.async_cancel_job(receipt.job_id)
    installing = await _stored(hass, receipt.job_id)
    progress = await _choose(hass, menu, "resume_install")

    assert menu["step_id"] == "install_unfinished_busy"
    assert menu["menu_options"] == ["resume_install"]
    assert cancelled is None
    assert installing.phase is InstallPhase.INSTALLING
    assert not installing.cancel_requested
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    release.set()
    await worker
    await hass.async_block_till_done()
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.HEALTHY_UNCLAIMED
    assert harness.events.count("install") == 1


async def test_cancelling_an_install_that_is_still_copying_stops_it(
    hass: HomeAssistant, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live copy is asked to stop; it removes its file and ends as cancelled."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.DOWNLOADING)
    harness.stage_entered = asyncio.Event()
    harness.stage_release = asyncio.Event()
    monkeypatch.setattr(install_executor, "_CANCEL_WAIT_SECONDS", 0.05)
    executor = await async_get_install_executor(hass)
    worker = await executor.async_ensure_job(receipt.job_id)
    assert worker is not None
    await harness.stage_entered.wait()

    menu = await _add(hass, SEEDED_IP)
    waiting = await _choose(hass, menu, "cancel_install")
    asked = await _stored(hass, receipt.job_id)
    harness.stage_release.set()
    await worker
    await hass.async_block_till_done()

    assert menu["step_id"] == "install_unfinished"
    assert waiting["type"] is FlowResultType.MENU, "it has not stopped yet"
    assert asked.phase is InstallPhase.STAGING
    assert asked.cancel_requested
    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.CANCELLED
    assert ended.result_code is InstallResultCode.CANCELLED_AFTER_STAGING_CLEANUP
    assert "install" not in harness.events


async def test_carrying_on_while_the_install_is_being_cancelled_is_told_to_wait(
    hass: HomeAssistant, harness: Harness
) -> None:
    """Two dialogs on one healthy install: the cancel wins, the other never adds it."""
    harness.expected_version = "0.1.0"
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    executor = await async_get_install_executor(hass)
    menu = await _add(hass, SEEDED_IP)
    harness.local_cleanup_entered = asyncio.Event()
    harness.local_cleanup_release = asyncio.Event()
    cancelling = hass.async_create_task(executor.async_cancel_job(receipt.job_id))
    await harness.local_cleanup_entered.wait()

    waiting = await _choose(hass, menu, "resume_install")
    harness.local_cleanup_release.set()
    await cancelling
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(waiting["flow_id"], {})

    assert waiting["type"] is FlowResultType.FORM
    assert waiting["step_id"] == "install_result"
    assert waiting["errors"] == {"base": "install_finalization_busy"}
    assert "pin" not in harness.events
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "install_verification_required"
    assert hass.config_entries.async_entries(DOMAIN) == []
    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert ended.result_subcode == "job:cancelled_by_owner"


# The app names itself in its health answer; an install's receipt keeps only the
# address it used. These are the panel's own name and its other address family.
PANEL_DID = "d" * 64
OTHER_DID = "e" * 64
SEEDED_IPV6 = "fd00::23"


@contextmanager
def _app_answers(by_host: dict[str, str | None]) -> Iterator[None]:
    """The running app at each host, by the name it gives (None: an app too old
    to give one); nothing answers at any other host."""

    async def health(client: HaPaneldClient) -> object:
        if client.address.host not in by_host:
            raise CannotConnectError
        did = by_host[client.address.host]
        return replace(HEALTH, discovery_id=did, installation_identity=did is not None)

    with patch.object(
        HaPaneldClient, "async_get_health", autospec=True, side_effect=health
    ):
        yield


def _executor_health_names_the_panel(monkeypatch: pytest.MonkeyPatch) -> None:
    """The installed app, re-proved at the receipt's address, gives its name."""
    stand_in = install_executor.HaPaneldClient
    answer = stand_in.async_get_health

    async def named(self: object) -> object:
        return replace(
            await answer(self), discovery_id=PANEL_DID, installation_identity=True
        )

    monkeypatch.setattr(stand_in, "async_get_health", named)


async def test_the_panel_added_by_its_other_address_family_meets_its_install(
    hass: HomeAssistant, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Installed by IPv4 and waiting at setup, then added by IPv6: one panel.

    The address lookup cannot see that the two are one panel; the app's own
    name at both can. Carrying on then makes the one entry the install owed.
    """
    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)

    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch("custom_components.panel_assistant.async_setup_entry", return_value=True),
    ):
        menu = await _add(hass, f"[{SEEDED_IPV6}]")
        assert menu["type"] is FlowResultType.MENU
        assert menu["step_id"] == "install_unfinished"
        assert menu["description_placeholders"]["existing_address"] == SEEDED.address
        assert hass.config_entries.async_entries(DOMAIN) == []

        result = await _choose(hass, menu, "resume_install")
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.data[CONF_ADDRESS] == SEEDED.address
    consumed = await _stored(hass, receipt.job_id)
    assert consumed.phase is InstallPhase.CONSUMED
    assert consumed.consumed_entry_id == entry.entry_id


async def test_a_card_for_the_other_address_family_meets_the_install_too(
    hass: HomeAssistant,
) -> None:
    """A discovery card heard over IPv6 is the same panel as the IPv4 install."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)

    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_status",
            AsyncMock(side_effect=CannotConnectError),
        ),
    ):
        card = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=_zeroconf_info(discovery_id=PANEL_DID, host=SEEDED_IPV6),
        )
        assert card["type"] is FlowResultType.FORM
        assert card["step_id"] == "confirm_discovery"
        result = await hass.config_entries.flow.async_configure(card["flow_id"], {})

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "install_unfinished"
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.HEALTHY_UNCLAIMED


@pytest.mark.parametrize(
    ("at_install", "at_typed"), [(PANEL_DID, OTHER_DID), (None, None)]
)
async def test_another_panel_at_the_other_address_is_not_mistaken_for_the_install(
    hass: HomeAssistant, at_install: str | None, at_typed: str | None
) -> None:
    """A different app, or two that give no name, are found as before."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)

    with _app_answers({SEEDED_IP: at_install, SEEDED_IPV6: at_typed}):
        result = await _add(hass, f"[{SEEDED_IPV6}]")

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] in {"found_panel", "found_unconfigured"}
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.HEALTHY_UNCLAIMED


async def test_the_usb_installer_adds_its_panel_though_an_install_waits(
    hass: HomeAssistant,
) -> None:
    """Nobody is at the USB installer's flow to answer a menu, so it adds the panel."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)

    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_status",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch("custom_components.panel_assistant.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: f"[{SEEDED_IPV6}]"},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == PANEL_DID
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.HEALTHY_UNCLAIMED


async def test_finishing_an_install_already_added_by_another_address_adds_no_second(
    hass: HomeAssistant, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel was added by IPv6 meanwhile; finishing the install is that entry.

    Without this the receipt became a second entry for one panel, with no name,
    and a false Repair said the panel did not answer as itself.
    """
    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    _executor_health_names_the_panel(monkeypatch)
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    added = MockConfigEntry(
        domain=DOMAIN,
        title="panel",
        unique_id=PANEL_DID,
        data={CONF_ADDRESS: f"[{SEEDED_IPV6}]", "installation_identity": True},
    )
    added.add_to_hass(hass)

    with patch(
        "custom_components.panel_assistant.async_setup_entry", return_value=True
    ):
        result = await _add(hass, SEEDED.address)
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [added]
    consumed = await _stored(hass, receipt.job_id)
    assert consumed.phase is InstallPhase.CONSUMED
    assert consumed.consumed_entry_id == added.entry_id
    executor = await async_get_install_executor(hass)
    assert not executor.is_finalizer_active(receipt.job_id)


async def test_a_first_install_a_restart_interrupted_ends_when_the_domain_starts(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """No panel added yet: the install cut off by a restart still ends by itself.

    Android may have installed the package, so it ends asking for the panel to
    be checked, with no dialog open and nobody adding a panel.
    """
    receipt, _manager = await seed_phase(hass, InstallPhase.INSTALLING)

    with caplog.at_level(logging.WARNING):
        assert await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
        await hass.async_block_till_done()

    assert hass.config_entries.async_entries(DOMAIN) == []
    assert hass.config_entries.flow.async_progress() == []
    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert ended.failure_stage is InstallPhase.INSTALLING
    assert ended.result_subcode == "job:interrupted_mutation"
    assert _logged(caplog, JOBS_LOG, "install failure", "stage=installing")


async def test_an_unclaimed_install_with_no_panel_added_ends_on_its_own_clock(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The look at unfinished installs is arranged by the domain, not an entry."""
    receipt, _manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
    await hass.async_block_till_done()

    freezer.tick(timedelta(hours=25))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert hass.config_entries.async_entries(DOMAIN) == []
    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert ended.result_subcode == "job:unclaimed_expired"


async def test_a_save_that_fails_at_a_start_leaves_no_install_behind(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The install whose save failed ends on its own clock; the next one resumes."""
    receipt, manager = await seed_phase(hass, InstallPhase.INSTALLING)
    freezer.tick(timedelta(seconds=1))
    harness.expected_version = artifact().version_name
    waiting = await _approve_another(manager)

    # Home Assistant logs a write that failed and carries on.
    with (
        _next_job_save(lands=False, then=lambda: None),
        caplog.at_level(logging.WARNING),
    ):
        assert await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
        await hass.async_block_till_done(wait_background_tasks=True)

    assert harness.events.count("install") == 1, "only the other panel's install ran"
    resumed = await _stored(hass, waiting.job_id)
    assert resumed.phase is InstallPhase.HEALTHY_UNCLAIMED
    paused = [
        record for record in caplog.records if "resume paused" in record.getMessage()
    ]
    assert len(paused) == 1
    assert receipt.job_id in paused[0].getMessage()
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.INSTALLING

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert ended.failure_stage is InstallPhase.INSTALLING
    assert len(_install_issues(hass)) == 1
    assert harness.events.count("install") == 1


async def test_a_later_save_that_fails_stops_an_install_already_under_way(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The other order: the first install was already running at the failed save.

    Its worker may no longer change the panel, although its own saves were all
    sound, so it stops before installing and ends on its own clock.
    """
    harness.expected_version = artifact().version_name
    running = await _approve_another(InstallJobManager(hass))
    freezer.tick(timedelta(seconds=1))
    receipt, _manager = await seed_phase(hass, InstallPhase.INSTALLING)
    harness.stage_entered = asyncio.Event()
    harness.stage_release = asyncio.Event()
    harness.local_cleanup_release = asyncio.Event()

    start = hass.async_create_task(async_setup_component(hass, DOMAIN, {DOMAIN: {}}))
    await harness.stage_entered.wait()
    with _next_job_save(lands=False, then=lambda: None):
        harness.local_cleanup_release.set()
        assert await start
    harness.stage_release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert harness.events.count("install") == 0
    assert (await _stored(hass, running.job_id)).phase is InstallPhase.STAGING

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    stopped = await _stored(hass, running.job_id)
    assert stopped.phase is InstallPhase.FAILED
    assert stopped.result_subcode == "job:worker_stopped"
    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED


@pytest.mark.parametrize("looked_by", ["stopped_worker", "person"])
async def test_an_old_install_is_not_ended_before_a_start_can_resume_it(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
    looked_by: str,
) -> None:
    """The start is still at the second of three installs when a look begins.

    Home Assistant was off for longer than an install may stand still, so to
    that look the third one is as old as one that nobody is advancing.
    """
    harness.expected_version = artifact().version_name
    first = await _approve_another(InstallJobManager(hass))
    freezer.tick(timedelta(seconds=1))
    interrupted, _manager = await seed_phase(hass, InstallPhase.INSTALLING)
    freezer.tick(timedelta(seconds=1))
    last = await _approve_another(
        InstallJobManager(hass), "panel-three.local", "192.168.250.78", "SERIAL-3"
    )
    freezer.tick(timedelta(minutes=17))
    harness.local_cleanup_entered = asyncio.Event()
    harness.local_cleanup_release = asyncio.Event()

    with _next_job_save(lands=looked_by == "person", then=lambda: None):
        start = hass.async_create_task(
            async_setup_component(hass, DOMAIN, {DOMAIN: {}})
        )
        await harness.local_cleanup_entered.wait()
        executor = await async_get_install_executor(hass)
        if looked_by == "person":
            look = hass.async_create_task(executor.async_end_stalled_jobs())
            await asyncio.sleep(0)
        else:
            await executor.async_wait(first.job_id)
    harness.local_cleanup_release.set()
    assert await start
    await hass.async_block_till_done(wait_background_tasks=True)

    healthy = InstallPhase.HEALTHY_UNCLAIMED
    assert (await _stored(hass, last.job_id)).phase is healthy
    if looked_by == "person":
        assert await look == ()
    # The look still ends the install whose worker stopped, once it may.
    assert (await _stored(hass, first.job_id)).phase is (
        healthy if looked_by == "person" else InstallPhase.FAILED
    )
    ended = await _stored(hass, interrupted.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED


@pytest.mark.parametrize("set_up", [False, True], ids=["first-read", "later-read"])
async def test_a_start_that_fails_to_read_its_installs_once_still_resumes_them(
    hass: HomeAssistant,
    harness: Harness,
    caplog: pytest.LogCaptureFixture,
    set_up: bool,
) -> None:
    """An approved install starts after one failed read, instead of being ended."""
    receipt, _manager = await seed_phase(hass, InstallPhase.APPROVED)
    harness.expected_version = artifact().version_name
    if set_up:
        await async_get_install_executor(hass)

    with one_failed_read():
        assert await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
        await hass.async_block_till_done(wait_background_tasks=True)

    resumed = await _stored(hass, receipt.job_id)
    assert resumed.phase is InstallPhase.HEALTHY_UNCLAIMED
    assert harness.events.count("install") == 1
    assert _logged(caplog, JOBS_LOG, "second try")


async def test_a_start_that_cannot_read_its_installs_ends_them_later(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reads that keep failing at a start do not leave an install unfinished.

    A start that cannot set the installer up at all still arranges no check.
    """
    receipt, _manager = await seed_phase(hass, InstallPhase.INSTALLING)
    await async_get_install_executor(hass)
    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            install_jobs.InstallJobManager,
            "async_list",
            AsyncMock(side_effect=InstallJobStoreError),
        )
        assert await async_setup_component(hass, DOMAIN, {DOMAIN: {}})
        await hass.async_block_till_done(wait_background_tasks=True)

    freezer.tick(timedelta(minutes=17))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    ended = await _stored(hass, receipt.job_id)
    assert ended.phase is InstallPhase.RECOVERY_REQUIRED
    assert len(_install_issues(hass)) == 1


async def test_a_failed_look_does_not_put_off_one_that_is_due_sooner(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An install ends when its time is up, though a look before that failed."""
    receipt, _manager = await seed_phase(hass, InstallPhase.APPROVED)
    executor = await async_get_install_executor(hass)
    await executor.async_end_stalled_jobs()

    freezer.tick(timedelta(minutes=10))
    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            install_jobs, "_read_durable_jobs", Mock(side_effect=InstallJobStoreError)
        )
        executor.async_look_soon()
        await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.FAILED


async def test_a_failed_look_does_not_wait_for_one_that_is_due_much_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A finished install is next looked at after a day, a new one after minutes."""
    await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    executor = await async_get_install_executor(hass)
    await executor.async_end_stalled_jobs()
    receipt = await _approve_another(await async_get_install_job_manager(hass))

    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            install_jobs, "_read_durable_jobs", Mock(side_effect=InstallJobStoreError)
        )
        executor.async_look_soon()
        await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=17))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.FAILED


async def test_an_install_that_cannot_be_read_when_its_time_is_up_ends_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The look that was due is used up: one more follows, not one every second."""
    receipt, _manager = await seed_phase(hass, InstallPhase.APPROVED)
    executor = await async_get_install_executor(hass)
    await executor.async_end_stalled_jobs()

    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            install_jobs, "_read_durable_jobs", Mock(side_effect=InstallJobStoreError)
        )
        for minutes in (16, 1):
            freezer.tick(timedelta(minutes=minutes))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()
    assert caplog.text.count("could not check for unfinished installs") == 1
    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.APPROVED

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert (await _stored(hass, receipt.job_id)).phase is InstallPhase.FAILED


@pytest.mark.parametrize("trouble", ["reported", "unreadable", "browser_gone"])
async def test_an_install_press_that_failed_after_its_approval_was_saved_ends(
    hass: HomeAssistant,
    harness: Harness,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    trouble: str,
) -> None:
    """Nobody started that install, so it lets go of its panel by itself."""
    with _clean_panel():
        preview = await _choose_version(hass, await _add(hass, SEEDED.address))
        press = hass.async_create_task(
            hass.config_entries.flow.async_configure(preview["flow_id"], {})
        )

        def _go_wrong() -> None:
            if trouble == "reported":
                raise WriteError("the disk reported an error")
            if trouble == "browser_gone":
                press.cancel()
                return
            unreadable.setattr(
                install_jobs,
                "_read_durable_jobs",
                Mock(side_effect=InstallJobStoreError),
            )

        with (
            monkeypatch.context() as unreadable,
            _next_job_save(lands=True, then=_go_wrong),
        ):
            if trouble == "browser_gone":
                with pytest.raises(asyncio.CancelledError):
                    await press
            else:
                shown = await press
                assert shown["errors"] == {"base": "install_receipt_error"}
            await hass.async_block_till_done()

    (approved,) = await (await async_get_install_job_manager(hass)).async_list()
    assert approved.phase is InstallPhase.APPROVED

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    ended = await _stored(hass, approved.job_id)
    assert ended.phase is InstallPhase.FAILED
    assert len(_install_issues(hass)) == 1
    assert harness.events.count("install") == 0
