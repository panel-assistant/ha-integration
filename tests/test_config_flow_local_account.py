"""Account eligibility through the network installer and manual registration."""

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import FlowType
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import (
    CONF_CUTOVER,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.identity import (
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
        assert result["type"] is (
            FlowResultType.FORM if scenario == "retained" else FlowResultType.ABORT
        )
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].data[CONF_ADDRESS] == receipt.target.address
        assert result["next_flow"][0] is FlowType.OPTIONS_FLOW
