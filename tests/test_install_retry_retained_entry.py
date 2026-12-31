"""Try again on a failed install of a panel Home Assistant already has."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import install_executor
from custom_components.panel_assistant.adb_protocol import (
    InstallAdbError,
    InstallAdbErrorCode,
)
from custom_components.panel_assistant.client import HaPaneldClient, normalize_address
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_OWED, DOMAIN
from custom_components.panel_assistant.device_setup import device_setup_issue_id
from custom_components.panel_assistant.identity_records import CONF_INSTALL_IDENTITY
from custom_components.panel_assistant.install_executor import (
    async_get_install_executor,
)
from custom_components.panel_assistant.install_jobs import (
    InstallPhase,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs import InstallerFailureFlow
from custom_components.panel_assistant.repairs_failure import async_failure_events

from . import install_executor_harness
from .config_flow_helpers import DESCRIPTOR, DISCOVERY_HEALTH, DISCOVERY_ID, RELEASE
from .install_executor_harness import Harness, artifact, create_job, target
from .patch_bindings import patch_everywhere
from .test_failure_repair_flow import repairs_ready  # noqa: F401
from .test_install_failure_repairs import _authorization_failure

emulate_home_assistant_store_file = (
    install_executor_harness.emulate_home_assistant_store_file
)

PACKAGE = "custom_components.panel_assistant"


@pytest.mark.parametrize(
    ("retained", "reloaded", "later_failure"),
    [
        pytest.param(False, False, None, id="new-panel"),
        pytest.param(True, False, None, id="reinstall"),
        pytest.param(True, True, None, id="reinstall-its-entry-reloaded-meanwhile"),
        pytest.param(True, False, "saved", id="later-failure"),
        pytest.param(True, False, "queued", id="later-failure-queued"),
        pytest.param(True, False, "unreported", id="later-failure-unreported"),
    ],
)
async def test_try_again_that_reinstalls_a_known_panel_ends_as_done(
    hass: HomeAssistant,
    repairs_ready: None,  # noqa: F811
    hass_client: Any,
    fill_disk: Any,
    monkeypatch: pytest.MonkeyPatch,
    retained: bool,
    reloaded: bool,
    later_failure: str | None,
) -> None:
    """The dialog must not report a failure after the retry has worked."""
    harness = Harness(monkeypatch)
    panel = target()
    wanted = artifact()
    health = replace(
        DISCOVERY_HEALTH, version=wanted.version_name, installation_identity=True
    )
    panel_health = AsyncMock(side_effect=CannotConnectError)
    monkeypatch.setattr(HaPaneldClient, "async_get_health", panel_health)
    monkeypatch.setattr(
        install_executor.HaPaneldClient,
        "async_get_health",
        AsyncMock(return_value=health),
    )

    async def setup_complete(self: HaPaneldClient) -> bool:
        return await asyncio.sleep(0, True)

    monkeypatch.setattr(HaPaneldClient, "async_get_setup_complete", setup_complete)
    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    monkeypatch.setattr(f"{PACKAGE}.config_flow.async_offer_ha_url", AsyncMock())

    entries = []
    if retained:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Kitchen",
            unique_id=DISCOVERY_ID,
            data={CONF_ADDRESS: panel.address, CONF_INSTALL_IDENTITY: True},
        )
        entry.add_to_hass(hass)
        # Its app no longer answers, which is why the owner reinstalls it.
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        entries = [entry]

    # The first install fails and raises the Repair.
    harness.preflight_error = InstallAdbError(
        InstallAdbErrorCode.AUTHORIZATION_REQUIRED
    )
    manager = await async_get_install_job_manager(hass)
    executor = await async_get_install_executor(hass)
    failed = await executor.async_wait((await create_job(manager)).job_id)
    await hass.async_block_till_done()
    assert failed.phase is InstallPhase.FAILED
    issue_id = panel_failure_issue_id(f"install:{panel.adb_serial}")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    if reloaded:
        # The entry reads the new app's health first, and settles the install.
        finish = executor.async_wait

        async def reload_first(job_id: str) -> Any:
            await finish(job_id)
            assert await executor.async_reconcile_entry(
                entry.entry_id, panel.address, health
            )
            return await manager.async_get(job_id)

        monkeypatch.setattr(executor, "async_wait", reload_first)

    # The panel is fine now, so this time the install works.
    harness.preflight_error = None
    panel_health.side_effect = None
    panel_health.return_value = health
    pin = PinnedPanelTarget(
        original=normalize_address(panel.address),
        pinned=normalize_address(panel.pinned_address),
    )
    descriptor = replace(
        DESCRIPTOR,
        **{
            name: getattr(wanted, name)
            for name in (
                "release_tag",
                "version_name",
                "version_code",
                "apk_name",
                "apk_size",
                "apk_sha256",
                "database_compatibility",
            )
        },
    )
    release = replace(
        RELEASE,
        tag=wanted.release_tag,
        version=wanted.version_name,
        apk_name=wanted.apk_name,
        apk_url=f"https://example.invalid/{wanted.apk_name}",
        sha256=wanted.apk_sha256,
        descriptor=descriptor,
    )
    probe = InstallTargetProbe(
        state=InstallTargetState.INSTALL_CANDIDATE,
        model=panel.model,
        serial=panel.adb_serial,
        primary_abi=panel.primary_abi,
        android_sdk=panel.android_sdk,
    )
    newer_id = None
    if later_failure:
        collect = InstallerFailureFlow.async_step_retry_result

        async def delayed(flow: InstallerFailureFlow, user_input: Any = None) -> Any:
            nonlocal newer_id
            if later_failure == "unreported":
                await hass.async_block_till_done()
                fill_disk(f"{DOMAIN}.failure_repairs")
            newer = await _authorization_failure(
                manager,
                address=panel.address,
                serial=panel.adb_serial,
                pinned=panel.pinned_address,
            )
            newer_id = newer.job_id
            if later_failure != "queued":
                await hass.async_block_till_done()
            if later_failure == "unreported":
                issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
                assert issue and issue.data and issue.data.get("unreported")
            return await collect(flow, user_input)

        monkeypatch.setattr(InstallerFailureFlow, "async_step_retry_result", delayed)

    admin = await hass_client()
    with (
        patch_everywhere(
            f"{PACKAGE}.install_network.async_pin_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            f"{PACKAGE}.install_network.async_revalidate_install_target",
            AsyncMock(return_value=pin),
        ),
        patch_everywhere(
            f"{PACKAGE}.adb_credentials.async_get_durable_adb_credential",
            harness.async_credential,
        ),
        patch_everywhere(
            f"{PACKAGE}.provisioning.async_probe_install_target",
            AsyncMock(return_value=probe),
        ),
        patch_everywhere(
            f"{PACKAGE}.release_catalog.async_resolve_install_choice",
            AsyncMock(return_value=release),
        ),
    ):
        response = await admin.post(
            "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
        )
        fix = f"/api/repairs/issues/fix/{(await response.json())['flow_id']}"
        response = await admin.post(fix, json={"next_step_id": "retry"})
        dialog = await response.json()
        if dialog["type"] == "progress":
            await hass.async_block_till_done()
            dialog = await (await admin.post(fix, json={})).json()

    # The retry worked and the panel has its one entry.
    [fresh] = [
        r
        for r in await manager.async_list()
        if r.job_id not in (failed.job_id, newer_id)
    ]
    assert fresh.phase is InstallPhase.CONSUMED
    [added] = hass.config_entries.async_entries(DOMAIN)
    assert entries in ([], [added])
    assert fresh.consumed_entry_id == added.entry_id
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
    if retained and not reloaded:
        assert CONF_DEVICE_SETUP_OWED in added.data
        setup = device_setup_issue_id(added.entry_id)
        assert ir.async_get(hass).async_get_issue(DOMAIN, setup) is not None
    if later_failure:
        await hass.async_block_till_done()
        assert newer_id is not None
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.translation_key == "installer_failure_authorization_failed"
        events = await async_failure_events(hass, issue_id)
        if later_failure == "unreported":
            assert issue.data and issue.data.get("unreported")
            # Receipt timestamps can tie, so the fallback may list either job last.
            assert newer_id in {event["job_id"] for event in events}
        else:
            assert events[-1]["job_id"] == newer_id
        return
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

    # So the dialog says so, instead of "Home Assistant could not finish adding
    # the panel. Try again."
    assert (dialog["type"], dialog.get("errors")) == ("create_entry", None)
