"""The add flow owes the device setup pass only to an install it finished.

Each test drives the real config flow against the real receipt store and the
real executor, as test_install_unfinished.py does; the pass itself is a
recording stand-in here (test_deferred_admin.py and
test_device_setup_trigger.py run the real one).
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_ZEROCONF,
    ConfigEntryState,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import device_setup, install_executor
from custom_components.panel_assistant.client import PanelSetupState
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_DEVICE_SETUP_OWED,
    CONF_INSTALL_APPS_PENDING,
    CONF_INSTALL_AREA_PENDING,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    SOURCE_USB_INSTALL,
)
from custom_components.panel_assistant.install_jobs import InstallPhase
from custom_components.panel_assistant.status import PanelStatus

from .config_flow_helpers import HEALTH, _connect_found, _start_step, _zeroconf_info
from .install_executor_harness import Harness, seed_phase
from .test_install_unfinished import (  # noqa: F401
    FLOW,
    PANEL_DID,
    SEEDED,
    SEEDED_IP,
    SEEDED_IPV6,
    _add,
    _app_answers,
    _choose,
    _executor_health_names_the_panel,
    emulate_home_assistant_store_file,
    harness,
    install_release_catalog,
    pins,
)
from .test_migration_targets import (  # noqa: F401
    _add_integration_opened,
    _companion,
    _discovered,
    adb_open,
)
from .test_transport import WsClientFactory, _hello, _send

RECORD = {"did": PANEL_DID, "package": "p", "version_code": 1, "root": False}
SETUP = "custom_components.panel_assistant.async_setup_entry"
DISCOVERY = "custom_components.panel_assistant.discovery"


@pytest.fixture(scope="module", autouse=True)
def _join_setup_workers() -> Iterator[None]:
    """Let idle workers pass the shutdown sentinel on before Core checks cleanup."""
    # Core can interrupt a slow worker between receiving and forwarding the
    # sentinel, leaving its peers asleep. Keep the same pool size and let the
    # loop join every worker normally. The pytest timeout still bounds a hang.
    with patch(
        "homeassistant.runner.InterruptibleThreadPoolExecutor", ThreadPoolExecutor
    ):
        yield


@pytest.fixture
def passes(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The pass each started run makes; it finishes on its first attempt."""
    attempt = AsyncMock(return_value=RECORD)
    monkeypatch.setattr(device_setup, "async_attempt", attempt)
    # Entry setup is a stand-in here, so there is no coordinator to hand it.
    monkeypatch.setattr(device_setup, "_coordinator", lambda _entry: object())
    return attempt


def _assert_one_pass(passes: AsyncMock, entry: Any) -> None:
    assert passes.await_count == 1
    assert passes.await_args.args[1] is entry
    assert passes.await_args.kwargs == {}
    assert entry.data[CONF_DEVICE_SETUP] == RECORD
    assert CONF_DEVICE_SETUP_OWED not in entry.data
    # The install, not its pass, owes the previous setup's defaults.
    assert entry.data[CONF_INSTALL_AREA_PENDING] is True
    assert entry.data[CONF_INSTALL_APPS_PENDING] is True


async def test_finishing_an_install_runs_the_pass_once_and_records_it(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    passes: AsyncMock,
) -> None:
    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch(SETUP, return_value=True),
    ):
        menu = await _add(hass, f"[{SEEDED_IPV6}]")
        result = await _choose(hass, menu, "resume_install")
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    _assert_one_pass(passes, entry)


async def test_an_install_that_became_an_existing_entry_runs_the_pass_for_it(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    passes: AsyncMock,
) -> None:
    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    _executor_health_names_the_panel(monkeypatch)
    await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    added = MockConfigEntry(
        domain=DOMAIN,
        title="panel",
        unique_id=PANEL_DID,
        data={CONF_ADDRESS: f"[{SEEDED_IPV6}]", "installation_identity": True},
    )
    added.add_to_hass(hass)
    with patch(SETUP, return_value=True):
        result = await _add(hass, SEEDED.address)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    _assert_one_pass(passes, added)


async def test_the_usb_installer_runs_the_pass_for_the_panel_it_adds(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: f"[{SEEDED_IPV6}]"},
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_one_pass(passes, result["result"])


async def test_the_usb_installer_runs_the_pass_for_a_panel_it_adds_over_ignore(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """Core creates that entry without async_on_create_entry; setup starts it."""
    MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, unique_id=PANEL_DID, data={}
    ).add_to_hass(hass)

    async def setup_entry(hass: HomeAssistant, entry: Any) -> bool:
        # The part of the real entry setup that concerns the pass.
        device_setup.async_reconcile(hass, entry)
        return True

    with (
        _app_answers({SEEDED_IP: PANEL_DID, SEEDED_IPV6: PANEL_DID}),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, side_effect=setup_entry),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USB_INSTALL},
            data={CONF_ADDRESS: f"[{SEEDED_IPV6}]"},
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_one_pass(passes, result["result"])


async def test_adding_a_panel_whose_app_was_already_installed_runs_no_pass(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """The discovery card promises that no panel settings will change."""
    with (
        _app_answers({SEEDED_IP: PANEL_DID}),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
        # The background serial recheck has its own tests (test_discovery_adb_serial).
        patch(f"{DISCOVERY}._SERIAL_RECHECK_SECONDS", 0.05),
    ):
        card = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=_zeroconf_info(discovery_id=PANEL_DID, host=SEEDED_IP),
        )
        assert card["step_id"] == "confirm_discovery"
        result = await hass.config_entries.flow.async_configure(card["flow_id"], {})
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in entry.data
    assert CONF_DEVICE_SETUP not in entry.data
    assert CONF_INSTALL_AREA_PENDING not in entry.data
    assert CONF_INSTALL_APPS_PENDING not in entry.data


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("stored_address_answers", [False, True])
async def test_companion_install_binds_verified_identity_before_setup(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    passes: AsyncMock,
    adb_open: SimpleNamespace,  # noqa: F811
    hass_ws_client: WsClientFactory,
    hass_access_token: str,
    ignored: bool,
    stored_address_answers: bool,
) -> None:
    """The install's authenticated hello can finish setup even without polling."""
    if ignored:
        MockConfigEntry(
            domain=DOMAIN, source=SOURCE_IGNORE, unique_id=PANEL_DID, data={}
        ).add_to_hass(hass)

    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    monkeypatch.setattr(f"{FLOW}.async_offer_ha_url", AsyncMock())
    _executor_health_names_the_panel(monkeypatch)
    receipt, manager = await seed_phase(
        hass, InstallPhase.HEALTHY_UNCLAIMED, installed_by_job=True
    )
    _companion(hass, "Wall screen", SEEDED_IP, "wall-screen")
    adb_open.open.add(SEEDED_IP)
    await _add_integration_opened(hass)
    card = _discovered(hass)["Wall screen"]
    assert card["context"]["unique_id"].startswith("migration:")

    # The install verifies the pinned IP independently of the first poll.
    answers = {SEEDED_IP: PANEL_DID}
    if stored_address_answers:
        answers[SEEDED.address] = PANEL_DID
    with (
        _app_answers(answers),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_status",
            AsyncMock(return_value=PanelStatus(warning_count=0, capability_count=0)),
        ),
    ):
        menu = await hass.config_entries.flow.async_configure(card["flow_id"], {})
        result = await _choose(hass, menu, "resume_install")
        await hass.async_block_till_done()

        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.state is ConfigEntryState.LOADED
        assert (
            entry.runtime_data.coordinator.data is not None
        ) is stored_address_answers
        assert (
            await manager.async_get(receipt.job_id)
        ).consumed_entry_id == entry.entry_id
        # The install ends at its entry; no options flow is left open behind it.
        assert "next_flow" not in result
        assert hass.config_entries.options.async_progress() == []
        assert CONF_TRANSPORT_USER_ID not in entry.data

        client = await hass_ws_client(hass, hass_access_token)
        try:
            wrong = await _send(client, _hello(did="e" * 64, addresses=[SEEDED_IP]))
            assert wrong["error"]["code"] == "unknown_panel"
            response = await _send(client, _hello(did=PANEL_DID, addresses=[SEEDED_IP]))
            assert response["success"], response
            # The panel's own hello binds it; Continue setup has nothing to do.
            assert (
                entry.data[CONF_TRANSPORT_USER_ID]
                == response["result"]["connection"]["user_id"]
            )
            finished = await hass.config_entries.options.async_init(
                entry.entry_id, context={"source": "onboarding"}
            )
            assert finished["type"] is FlowResultType.ABORT
            assert finished["reason"] == "panel_connected"
        finally:
            await client.close()

    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.unique_id == PANEL_DID
    assert entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) == (
        None if ignored else PANEL_DID
    )
    _assert_one_pass(passes, entry)


async def test_companion_install_keeps_ignore_when_host_is_claimed_during_setup(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    adb_open: SimpleNamespace,  # noqa: F811
) -> None:
    """An unrelated owner can claim the host while the setup request is pending."""
    ignored = MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, unique_id=PANEL_DID, data={}
    )
    ignored.add_to_hass(hass)
    owner = MockConfigEntry(
        domain=DOMAIN, unique_id="e" * 64, data={CONF_ADDRESS: SEEDED.address}
    )

    harness.expected_version = "0.1.0"
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    monkeypatch.setattr(f"{FLOW}.async_offer_ha_url", AsyncMock())
    _executor_health_names_the_panel(monkeypatch)
    receipt, manager = await seed_phase(hass, InstallPhase.HEALTHY_UNCLAIMED)
    _companion(hass, "Wall screen", SEEDED_IP, "wall-screen")
    adb_open.open.add(SEEDED_IP)
    await _add_integration_opened(hass)
    card = _discovered(hass)["Wall screen"]

    async def setup_response() -> SimpleNamespace:
        owner.add_to_hass(hass)
        return SimpleNamespace(complete=True)

    setup_response_mock = AsyncMock(side_effect=setup_response)
    with _app_answers({SEEDED_IP: PANEL_DID}):
        menu = await hass.config_entries.flow.async_configure(card["flow_id"], {})
        assert menu["type"] is FlowResultType.MENU
        with patch(f"{FLOW}.HaPaneldClient.async_get_setup_state", setup_response_mock):
            result = await _choose(hass, menu, "resume_install")

    setup_response_mock.assert_awaited_once()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_get_entry(ignored.entry_id) is ignored
    assert hass.config_entries.async_get_entry(owner.entry_id) is owner
    assert (
        await manager.async_get(receipt.job_id)
    ).phase is InstallPhase.HEALTHY_UNCLAIMED
    executor = await install_executor.async_get_install_executor(hass)
    assert not executor.is_finalizer_active(receipt.job_id)


@pytest.mark.parametrize("over_ignore", [False, True], ids=["new", "over_ignore"])
async def test_adding_by_address_with_pending_home_after_offline_usb_install_owes_setup(
    hass: HomeAssistant, passes: AsyncMock, over_ignore: bool
) -> None:
    """An offline USB install still owes setup when added by its address."""
    if over_ignore:
        MockConfigEntry(
            domain=DOMAIN, source=SOURCE_IGNORE, unique_id=PANEL_DID, data={}
        ).add_to_hass(hass)

    async def setup_entry(hass: HomeAssistant, entry: Any) -> bool:
        device_setup.async_reconcile(hass, entry)
        return True

    pending_health = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=True,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=pending_health),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, side_effect=setup_entry),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_panel"
        result = await _connect_found(hass, found)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_one_pass(passes, result["result"])


async def test_offline_usb_panel_added_by_address_keeps_setup_owed_when_adb_unavailable(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When ADB cannot be reached yet, setup stays owed and raises the Repair."""
    from homeassistant.helpers import issue_registry as ir

    monkeypatch.setattr(device_setup, "SETUP_RETRY_SECONDS", 0)
    attempt = AsyncMock(return_value=None)
    monkeypatch.setattr(device_setup, "async_attempt", attempt)
    monkeypatch.setattr(
        device_setup,
        "_coordinator",
        lambda _entry: SimpleNamespace(
            async_refresh=AsyncMock(), reports_device_setup_complete=False
        ),
    )
    pending_health = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=True,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=pending_health),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_panel"
        result = await _connect_found(hass, found)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert attempt.await_count == device_setup.SETUP_ATTEMPTS
    assert entry.data[CONF_DEVICE_SETUP_OWED] == device_setup.OWED_INSTALL
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, device_setup.device_setup_issue_id(entry.entry_id)
    )
    assert issue is not None and issue.is_fixable


async def test_adding_unconfigured_panel_by_address_owes_setup_after_wizard(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """First-run wizard in Add panel owes setup even if home_pending cleared."""
    initial_health = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=False,
        home_pending=True,
        home_pending_known=True,
    )
    finished_health = replace(initial_health, setup_complete=True, home_pending=False)
    states = iter(
        [
            PanelSetupState(complete=False, needs_user=True),
            PanelSetupState(complete=True, needs_user=False),
        ]
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=[initial_health, finished_health]),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_state",
            AsyncMock(side_effect=lambda: next(states)),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_complete",
            AsyncMock(return_value=True),
        ),
        patch(f"{FLOW}.async_offer_ha_url", AsyncMock()),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_unconfigured"
        result = await hass.config_entries.flow.async_configure(
            found["flow_id"], {"next_step_id": "panel_setup"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_one_pass(passes, result["result"])


async def test_adding_already_set_up_panel_by_address_runs_no_pass(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """An already-set-up (or handed-back) panel added by address owes no pass."""
    settled_health = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=settled_health),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_panel"
        result = await _connect_found(hass, found)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in entry.data


async def test_zeroconf_discovery_still_runs_no_pass_even_with_home_pending(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """Confirm discovered panel promises no panel settings will change."""
    pending_health = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=True,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=pending_health),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
        patch(f"{DISCOVERY}._SERIAL_RECHECK_SECONDS", 0.05),
    ):
        card = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=_zeroconf_info(discovery_id=PANEL_DID, host=SEEDED_IP),
        )
        assert card["step_id"] == "confirm_discovery"
        result = await hass.config_entries.flow.async_configure(card["flow_id"], {})
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in entry.data


async def test_transient_setup_read_error_on_settled_panel_runs_no_pass(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """A transient setup read error on a settled panel must not owe device setup."""
    settled = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=settled),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_state",
            AsyncMock(
                side_effect=[
                    PanelSetupState(complete=True, needs_user=False),
                    CannotConnectError("transient"),
                    PanelSetupState(complete=True, needs_user=False),
                ]
            ),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_complete",
            AsyncMock(return_value=True),
        ),
        patch(f"{FLOW}.async_offer_ha_url", AsyncMock()),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_panel"
        result = await _connect_found(hass, found)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in result["result"].data


@pytest.mark.parametrize(
    "offer_outcome",
    [
        "handed_over",
        "handed_over_without_url",
        "handover_unsupported",
        "handover_refused",
    ],
)
async def test_incomplete_offer_outcome_in_wait_owes_setup(
    hass: HomeAssistant, passes: AsyncMock, offer_outcome: str
) -> None:
    """Incomplete handover read in panel_setup owes setup if next poll is complete."""
    settled_after = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=settled_after),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_state",
            AsyncMock(
                side_effect=[
                    CannotConnectError("transient"),
                    PanelSetupState(complete=True, needs_user=False),
                ]
            ),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_complete",
            AsyncMock(return_value=True),
        ),
        patch(
            f"{FLOW}.async_offer_ha_url",
            AsyncMock(return_value=offer_outcome),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_unconfigured"
        result = await hass.config_entries.flow.async_configure(
            found["flow_id"], {"next_step_id": "panel_setup"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_one_pass(passes, result["result"])


@pytest.mark.parametrize(
    "offer_outcome",
    ["setup_complete", "setup_state_unreadable"],
)
async def test_transient_found_panel_error_on_settled_panel_runs_no_pass(
    hass: HomeAssistant, passes: AsyncMock, offer_outcome: str
) -> None:
    """Transient found_panel error with complete or unreadable offer owes no pass."""
    settled = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(return_value=settled),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_state",
            AsyncMock(
                side_effect=[
                    CannotConnectError("transient"),
                    PanelSetupState(complete=True, needs_user=False),
                ]
            ),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_complete",
            AsyncMock(return_value=True),
        ),
        patch(f"{FLOW}.async_offer_ha_url", AsyncMock(return_value=offer_outcome)),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert found["step_id"] == "found_unconfigured"
        result = await hass.config_entries.flow.async_configure(
            found["flow_id"], {"next_step_id": "panel_setup"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in result["result"].data


async def test_backing_out_of_unconfigured_panel_resets_setup_incomplete_flag(
    hass: HomeAssistant, passes: AsyncMock
) -> None:
    """Going back from a confirmed-incomplete panel resets its incomplete flag."""
    unconfigured = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=False,
        home_pending=True,
        home_pending_known=True,
    )
    settled = replace(
        HEALTH,
        discovery_id=PANEL_DID,
        installation_identity=True,
        setup_complete=True,
        home_pending=False,
        home_pending_known=True,
    )
    with (
        patch(
            f"{FLOW}.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=[unconfigured, settled, settled]),
        ),
        patch(
            f"{FLOW}.HaPaneldClient.async_get_setup_state",
            AsyncMock(
                side_effect=[
                    PanelSetupState(complete=False, needs_user=True),
                    PanelSetupState(complete=True, needs_user=False),
                    PanelSetupState(complete=True, needs_user=False),
                ]
            ),
        ),
        patch(f"{FLOW}.HaPaneldClient.async_get_status", AsyncMock()),
        patch(SETUP, return_value=True),
    ):
        form = await _start_step(hass, "add_panel")
        first = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert first["step_id"] == "found_unconfigured"
        back = await hass.config_entries.flow.async_configure(
            first["flow_id"], {"next_step_id": "add_panel"}
        )
        assert back["step_id"] == "add_panel"
        second = await hass.config_entries.flow.async_configure(
            back["flow_id"], {CONF_ADDRESS: SEEDED_IP}
        )
        assert second["step_id"] == "found_panel"
        result = await _connect_found(hass, second)
        await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    passes.assert_not_awaited()
    assert CONF_DEVICE_SETUP_OWED not in result["result"].data
