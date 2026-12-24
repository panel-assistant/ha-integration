"""Account eligibility through the network installer and manual registration."""

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.auth.models import User
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import (
    CONF_CUTOVER,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.identity_records import (
    CONF_IDENTITY_PENDING,
    CONF_INSTALL_IDENTITY,
    CONF_LEGACY_DID,
    CONF_PREVIOUS_IDENTITY,
)
from custom_components.panel_assistant.install_jobs import InstallPhase

from . import config_flow_helpers
from .config_flow_helpers import (
    DISCOVERY_HEALTH,
    DISCOVERY_ID,
    HEALTH,
    _connect_found,
    _start_step,
)
from .test_config_flow import _final_proof, _finalizing_executor, _manager_for, _receipt
from .test_local_account_transport import (
    _CLIENT_ID,
    _exchange,
    _hello_as,
    _open,
    _operation,
)
from .test_local_account_transport import hass_storage as hass_storage
from .test_transport import WsClientFactory, _issue, _send
from .test_transport import forced_socket_cleanup as forced_socket_cleanup
from .test_transport_commands import _result

install_release_catalog = config_flow_helpers.install_release_catalog
install_network_pin = config_flow_helpers.install_network_pin


async def test_connect_installed_panel_by_hand_is_not_eligible_for_account_handoff(
    hass: HomeAssistant,
) -> None:
    """A known installation identity alone cannot opt into account handoff."""
    health = replace(DISCOVERY_HEALTH, installation_identity=True)
    with patch(
        "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
        AsyncMock(return_value=health),
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        result = await _connect_found(hass, found)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == DISCOVERY_ID
    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data


@pytest.mark.parametrize(
    "scenario",
    [
        "fresh",
        "adopted",
        "address-only",
        "legacy-health",
        "retained",
        "known-elsewhere",
        "linked",
        "ambiguous-link",
        "legacy-entry",
        "previous-identity",
        "pending-identity",
        "cutover-identity",
        "registry-identity",
        "unrelated-entry",
    ],
)
async def test_network_enrollment_requires_verified_new_installation(
    hass: HomeAssistant, scenario: str
) -> None:
    """Only a fresh network install gets a per-identity handoff candidate."""
    receipt = replace(
        _receipt(InstallPhase.HEALTHY_UNCLAIMED),
        installed_by_job=scenario != "adopted",
    )
    manager = _manager_for(receipt)
    health = replace(
        HEALTH,
        version=receipt.artifact.version_name,
        discovery_id=None if scenario == "address-only" else DISCOVERY_ID,
        installation_identity=scenario not in {"address-only", "legacy-health"},
        legacy_discovery_id="b" * 64,
    )
    existing = None
    if scenario not in {"fresh", "adopted", "address-only", "legacy-health"}:
        historical_data = {
            "linked": {CONF_LEGACY_DID: "b" * 64},
            "ambiguous-link": {CONF_LEGACY_DID: "b" * 64},
            "previous-identity": {CONF_PREVIOUS_IDENTITY: DISCOVERY_ID},
            "pending-identity": {
                CONF_IDENTITY_PENDING: {
                    "did": DISCOVERY_ID,
                    "legacy_did": "c" * 64,
                    "address": "old.local",
                },
            },
            "cutover-identity": {CONF_CUTOVER: {"did": "b" * 64}},
        }
        existing = MockConfigEntry(
            domain=DOMAIN,
            unique_id={
                "retained": DISCOVERY_ID,
                "known-elsewhere": DISCOVERY_ID,
                "legacy-entry": "b" * 64,
                "cutover-identity": None,
                "registry-identity": None,
            }.get(scenario, "c" * 64),
            data={
                CONF_ADDRESS: (
                    receipt.target.address if scenario == "retained" else "old.local"
                ),
                CONF_INSTALL_IDENTITY: scenario
                not in {
                    "legacy-entry",
                    "cutover-identity",
                    "registry-identity",
                },
                CONF_TRANSPORT_USER_ID: "owner",
                **historical_data.get(scenario, {}),
            },
            options={"saved": True},
        )
        existing.add_to_hass(hass)
        if scenario == "ambiguous-link":
            MockConfigEntry(
                domain=DOMAIN,
                unique_id="d" * 64,
                data={
                    CONF_ADDRESS: "another.local",
                    CONF_INSTALL_IDENTITY: True,
                    CONF_LEGACY_DID: "b" * 64,
                    CONF_TRANSPORT_USER_ID: "another-owner",
                },
            ).add_to_hass(hass)
        if scenario == "registry-identity":
            er.async_get(hass).async_get_or_create(
                "sensor", DOMAIN, f"{DISCOVERY_ID}_status", config_entry=existing
            )

    with (
        _final_proof(manager, health=AsyncMock(return_value=health)),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_install_executor",
            AsyncMock(return_value=_finalizing_executor(hass, manager)),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_offer_ha_url",
            AsyncMock(),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "repair_finalize"},
            data={"job_id": receipt.job_id},
        )
        await hass.async_block_till_done()
        entries = hass.config_entries.async_entries(DOMAIN)
        for entry in entries:
            if entry.state is config_entries.ConfigEntryState.LOADED:
                assert await hass.config_entries.async_unload(entry.entry_id)

    assert [
        entry.data[CONF_LOCAL_ACCOUNT_SETUP_DID]
        for entry in entries
        if CONF_LOCAL_ACCOUNT_SETUP_DID in entry.data
    ] == ([DISCOVERY_ID] if scenario in {"fresh", "unrelated-entry"} else [])
    if scenario in {"retained", "known-elsewhere"}:
        assert existing is not None
        assert entries == [existing]
        assert existing.data[CONF_TRANSPORT_USER_ID] == "owner"
        assert existing.options == {"saved": True}
        # The retained panel's setup is already finished, so the reinstall
        # rejoins its entry at once instead of asking for a Submit.
        assert result["type"] is FlowResultType.ABORT
        if scenario == "retained":
            assert result["reason"] == "reinstall_successful"
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].data[CONF_ADDRESS] == receipt.target.address
        # The install ends at its entry; no options flow is left open after it.
        assert "next_flow" not in result
        assert hass.config_entries.options.async_progress() == []
    if scenario == "registry-identity":
        # The new entry holds the identity, so the old one asks its owner.
        assert existing is not None
        assert existing.unique_id is None
        issue = f"panel_identity_mismatch_{existing.entry_id}"
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is not None


@pytest.mark.usefixtures("forced_socket_cleanup")
@pytest.mark.parametrize("probe_outcome", ["applied", "refused"])
async def test_finalized_fresh_install_binds_first_signin_and_offers_handoff(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    probe_outcome: str,
) -> None:
    """A real fresh entry accepts its setup sign-in and can switch or keep it."""
    assert await async_setup_component(hass, "auth", {})
    receipt = replace(_receipt(InstallPhase.HEALTHY_UNCLAIMED), installed_by_job=True)
    manager = _manager_for(receipt)
    health = replace(
        DISCOVERY_HEALTH,
        version=receipt.artifact.version_name,
        installation_identity=True,
    )
    with (
        _final_proof(manager, health=AsyncMock(return_value=health)),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_install_executor",
            AsyncMock(return_value=_finalizing_executor(hass, manager)),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_offer_ha_url",
            AsyncMock(),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "repair_finalize"},
            data={"job_id": receipt.job_id},
        )
        await hass.async_block_till_done()

        assert result["type"] is FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert entry.data[CONF_LOCAL_ACCOUNT_SETUP_DID] == DISCOVERY_ID
        assert CONF_TRANSPORT_USER_ID not in entry.data
        previous = await hass.auth.async_create_refresh_token(
            hass_owner_user, _CLIENT_ID
        )
        http = await hass_client_no_auth()
        access = await _exchange(http, previous.token)
        assert access is not None
        setup = await hass_ws_client(hass, access)
        hello = await _hello_as(setup, DISCOVERY_ID)
        assert hello["success"], hello
        assert hello["result"]["connection"]["user_id"] == hass_owner_user.id
        assert entry.data[CONF_TRANSPORT_USER_ID] == hass_owner_user.id
        assert entry.data.get(CONF_LOCAL_ACCOUNT_SETUP_DID) == DISCOVERY_ID

        probe = await _operation(setup, "local_account.probe")
        probe_reply = _result(probe["session"], probe["command_id"], probe_outcome)
        if probe_outcome == "refused":
            probe_reply["code"] = "not_commandable"
        assert (await _send(setup, probe_reply))["success"]
        if probe_outcome == "applied":
            offer = await _operation(setup, "local_account.offer")
            grant = _open(offer, previous.token)
            managed_access = await _exchange(http, grant["refresh_token"])
            assert managed_access is not None
            await setup.close()
            managed = await hass_ws_client(hass, managed_access)
            hello = await _hello_as(managed, DISCOVERY_ID)
            assert hello["success"], hello
            assert hello["result"]["connection"]["user_id"] == grant["user_id"]
            assert entry.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]
            assert CONF_LOCAL_ACCOUNT_REFRESH_ID in entry.data
            await managed.close()
        else:
            await hass.async_block_till_done()
            await setup.close()
            fallback = await hass_ws_client(hass, access)
            hello = await _hello_as(fallback, DISCOVERY_ID, management=False)
            assert hello["success"], hello
            assert hello["result"]["connection"]["user_id"] == hass_owner_user.id
            assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in entry.data
            await fallback.close()
        await hass.async_block_till_done()
        assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data
        assert _issue(hass, entry.entry_id) is None
        assert await _exchange(http, previous.token) is not None
        assert await hass.config_entries.async_unload(entry.entry_id)
