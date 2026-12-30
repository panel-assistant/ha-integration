"""An owner installs several panels in a row and sets them up afterwards.

Each panel goes through the real add dialog, the real receipt store and the
real executor; only the network, ADB and the panels themselves are stand-ins.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.panel_assistant import install_executor
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelAddress,
    PanelHealth,
    PanelSetupState,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_jobs import (
    InstallPhase,
    async_get_install_job_manager,
)
from custom_components.panel_assistant.provisioning import InstallTargetProbe

from .config_flow_helpers import HEALTH, RELEASE, _choose_version
from .install_executor_harness import Harness, artifact
from .test_install_unfinished import (  # noqa: F401 - shared autouse fixtures
    CLEAN_PANEL,
    CREDENTIAL,
    FLOW,
    _add,
    emulate_home_assistant_store_file,
    harness,
    install_release_catalog,
    pins,
)

PANELS = [f"192.168.250.{number}" for number in range(31, 36)]
# The release the dialog offers is the file the harness's download hands over.
OFFERED = replace(
    RELEASE,
    descriptor=replace(RELEASE.descriptor, apk_size=artifact().apk_size),
)


def _health(host: str) -> PanelHealth:
    number = host.rsplit(".", 1)[1]
    return replace(
        HEALTH,
        version=RELEASE.version,
        panel_id=f"panel-{number}",
        discovery_id=number.zfill(64),
    )


@contextmanager
def _panels(
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    *,
    setup_finished: bool,
) -> Iterator[None]:
    """New panels, network debugging on; the app answers where it is installed."""

    def installed(host: str) -> bool:
        return any(call[0].address.host == host for call in harness.install_arguments)

    async def probe(address: PanelAddress, _signer: Any = None) -> InstallTargetProbe:
        return replace(CLEAN_PANEL, serial=f"SERIAL-{address.host}")

    async def health(client: Any) -> PanelHealth:
        if not installed(client.address.host):
            raise CannotConnectError
        return _health(client.address.host)

    async def setup(_client: Any) -> PanelSetupState:
        return PanelSetupState(complete=setup_finished)

    monkeypatch.setattr(install_executor, "async_verify_installed_target", AsyncMock())
    monkeypatch.setattr(install_executor.HaPaneldClient, "async_get_health", health)
    with (
        patch.object(HaPaneldClient, "async_get_health", health),
        patch.object(HaPaneldClient, "async_get_setup_state", setup),
        patch(f"{FLOW}.async_probe_install_target", probe),
        patch(f"{FLOW}.async_resolve_install_choice", AsyncMock(return_value=OFFERED)),
        patch(f"{FLOW}.async_get_adb_credential", AsyncMock(return_value=CREDENTIAL)),
        patch(
            f"{FLOW}.async_get_durable_adb_credential",
            AsyncMock(return_value=CREDENTIAL),
        ),
        patch(f"{FLOW}._INSTALL_PROGRESS_SECONDS", 0.001),
        patch("custom_components.panel_assistant.async_setup_entry", return_value=True),
    ):
        yield


async def _press_install(hass: HomeAssistant, address: str) -> dict[str, Any]:
    """Type the address, choose the version and press Submit on the install page."""
    page = await _choose_version(hass, await _add(hass, address))
    return await hass.config_entries.flow.async_configure(page["flow_id"], {})


async def _install(hass: HomeAssistant, address: str) -> dict[str, Any]:
    """Install one panel and return what the dialog shows once it is installed."""
    progress = await _press_install(hass, address)
    assert progress["type"] is FlowResultType.SHOW_PROGRESS, progress.get("errors")
    assert progress["step_id"] == "install_progress"
    await hass.async_block_till_done(wait_background_tasks=True)
    return await hass.config_entries.flow.async_configure(progress["flow_id"])


@pytest.mark.parametrize(
    ("before", "setup_finished"),
    [
        pytest.param(3, False, id="three_wait_for_their_setup"),
        pytest.param(4, True, id="four_were_set_up"),
        pytest.param(4, False, id="four_wait_for_their_setup"),
    ],
)
async def test_the_next_panel_installs_while_others_wait_for_their_setup(
    hass: HomeAssistant,
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    before: int,
    setup_finished: bool,
) -> None:
    """Panels that are installed and only wait for their owner block no other.

    The dialog says it may be closed and that the same address finishes it, so
    an owner may install every panel first and walk round them afterwards.
    """
    with _panels(harness, monkeypatch, setup_finished=setup_finished):
        for address in PANELS[:before]:
            shown = await _install(hass, address)
            if setup_finished:
                assert shown["type"] is FlowResultType.CREATE_ENTRY
                continue
            assert shown["type"] is FlowResultType.SHOW_PROGRESS
            assert shown["progress_action"] == "panel_setup"
            # The owner closes the dialog and leaves the setup for later.
            hass.config_entries.flow.async_abort(shown["flow_id"])
        jobs = await (await async_get_install_job_manager(hass)).async_list()
        assert [job.phase for job in jobs] == before * [
            InstallPhase.CONSUMED if setup_finished else InstallPhase.HEALTHY_UNCLAIMED
        ]
        assert len(hass.config_entries.async_entries(DOMAIN)) == (
            before if setup_finished else 0
        )

        with caplog.at_level(logging.WARNING):
            shown = await _press_install(hass, PANELS[before])
            await hass.async_block_till_done(wait_background_tasks=True)

    refused = [r.getMessage() for r in caplog.records if r.name == FLOW]
    assert shown.get("errors") != {"base": "install_receipt_error"}, refused
    assert shown["type"] is FlowResultType.SHOW_PROGRESS
    assert [call[0].address.host for call in harness.install_arguments] == PANELS[
        : before + 1
    ]
