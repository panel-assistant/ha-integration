# ruff: noqa: F401, F811 -- imported fixtures are also test arguments.
"""Automatic updates of a panel Home Assistant reaches only over authorized ADB.

The panel installs nothing itself. Home Assistant's own route check proves the
panel's ADB route for the newest offer in the background, and an automatic
update installs the build this Panel Assistant release declares through Core's
``update.install`` service, admitted freshly like any other install.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.update import DATA_COMPONENT as UPDATE_COMPONENT
from homeassistant.const import CONF_ADDRESS, EVENT_CALL_SERVICE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    setup_test_component_platform,
)

from custom_components.panel_assistant import (
    install_network,
    update_policy,
    update_route,
    update_staging,
)
from custom_components.panel_assistant.adb_protocol import (
    InstallOutcome,
    LaunchOutcome,
)
from custom_components.panel_assistant.client import (
    PanelInstallStatus,
    normalize_address,
)
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.install_network import PinnedPanelTarget
from custom_components.panel_assistant.panel_updates import (
    STORAGE_KEY,
    async_setup_panel_updates,
)
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_failure import (
    panel_failure_issue_id,
)
from custom_components.panel_assistant.runtime import async_get_panel_updates
from custom_components.panel_assistant.update_offer import stable_retry_artifact

from .patch_bindings import set_everywhere
from .test_update_candidate_selection import (
    _panel,
    _public_pool,
    key,
    real_release_reader,
    trust,
)

_INSTALLED = InstallTargetProbe(
    state=InstallTargetState.INSTALLED,
    serial="serial-a",
    model="model-a",
    primary_abi="arm64-v8a",
    android_sdk=30,
)
_UNAUTHORIZED = InstallTargetProbe(state=InstallTargetState.ADB_UNAUTHORIZED)


@pytest.fixture(autouse=True)
def paired_version(real_release_reader: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """This Panel Assistant release declares the app build 1.1.0 (900)."""
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "1.1.0")
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("1.1.0", 900))


def _choice(hass_storage: dict[str, Any], enabled: bool) -> None:
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {"enabled": enabled},
    }


async def _adb_only_panel(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    key: Any,
    *,
    automatic: bool,
    probe: InstallTargetProbe,
    slow: asyncio.Event | None,
) -> SimpleNamespace:
    """A reachable panel on 1.0.0 that installs nothing itself, on Core.

    Signed releases 1.1.0 (900, declared) and 1.2.0 (901, the app alone) are
    offered. Address, identity, credential and target reads are the test's
    doubles; everything that admits a build is the integration's own.
    """
    _choice(hass_storage, automatic)
    await async_setup_panel_updates(hass)
    github, apks = _public_pool(
        key, monkeypatch, [("1.1.0", 900, (5, 5)), ("1.2.0", 901, (5, 5))]
    )
    entity, client = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    address = normalize_address("192.168.1.10")
    client.address = address
    client.address_revision = 0
    client.async_get_panel_install_status = AsyncMock(
        return_value=PanelInstallStatus(running=False, component="")
    )
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_ADDRESS: address.stored_value}
    )
    coordinator = entity.coordinator
    coordinator.data = replace(
        coordinator.data,
        status=replace(coordinator.data.status, install_capability="none"),
    )
    coordinator.reachable = True
    coordinator.async_request_refresh = AsyncMock()  # type: ignore[method-assign]

    credential = SimpleNamespace(signer=object(), generation_id="credential-a")
    pinned = PinnedPanelTarget(address, address)
    panel = SimpleNamespace(
        entity=entity,
        identity=AsyncMock(side_effect=lambda: coordinator.data.health),
        credential=AsyncMock(return_value=credential),
        probe=AsyncMock(return_value=probe),
        preflight=AsyncMock(
            return_value=SimpleNamespace(target_installed=True, root_mode="rootless")
        ),
        revalidate=AsyncMock(return_value=pinned),
        installed=[],
        calls=[],
    )

    async def adb_install(
        _target: Any,
        _signer: Any,
        descriptor: Any,
        apk_path: Any,
        *,
        before_install: Any,
        before_stage: Any = None,
    ) -> InstallOutcome:
        if before_stage is not None:
            before_stage()
        await before_install()
        apk = await asyncio.to_thread(Path(apk_path).read_bytes)
        version, code = next(name for name, body in apks.items() if body == apk)
        assert descriptor.version_code == code
        panel.installed.append((version, code))
        coordinator.data = replace(
            coordinator.data,
            health=replace(
                coordinator.data.health,
                version=version,
                version_code=code,
                build="2000",
            ),
        )
        entity._installed_code = code
        return InstallOutcome.INSTALLED

    monkeypatch.setattr(
        install_network,
        "HaPaneldClient",
        lambda *_args: SimpleNamespace(async_get_health=panel.identity),
    )
    set_everywhere(
        monkeypatch,
        install_network,
        "async_pin_install_target",
        AsyncMock(return_value=pinned),
    )
    for module in (update_route, update_staging):
        monkeypatch.setattr(
            module, "async_get_durable_adb_credential", panel.credential
        )
        monkeypatch.setattr(module, "async_preflight_install", panel.preflight)
    monkeypatch.setattr(
        update_route, "async_revalidate_install_target", panel.revalidate
    )
    if slow is not None:

        async def slow_probe(*_args: Any) -> InstallTargetProbe:
            await slow.wait()
            return probe

        panel.probe.side_effect = slow_probe
    monkeypatch.setattr(update_route, "async_probe_install_target", panel.probe)
    monkeypatch.setattr(update_staging, "async_update_installed_apk", adb_install)
    monkeypatch.setattr(
        update_staging,
        "async_launch_installed_app",
        AsyncMock(return_value=LaunchOutcome.STARTED),
    )

    @callback
    def record(event: Event[Any]) -> None:
        if event.data.get("domain") == "update":
            panel.calls.append(event.data.get("service"))

    hass.bus.async_listen(EVENT_CALL_SERVICE, record)

    # The real entity on Core's update platform, so Core's own install
    # service, state machine and offer checks run.
    # Core sets the update component up before any integration's platform.
    del entity.async_write_ha_state
    entity.hass = None
    setup_test_component_platform(hass, "update", [entity])
    assert await async_setup_component(hass, "update", {})
    await hass.data[UPDATE_COMPONENT].async_setup_platform("test", {"platform": "test"})
    await hass.async_block_till_done(wait_background_tasks=slow is None)
    return panel


@pytest.fixture
async def adb_panel(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
) -> Any:
    made: list[SimpleNamespace] = []

    async def make(
        *,
        automatic: bool,
        probe: InstallTargetProbe = _INSTALLED,
        slow: asyncio.Event | None = None,
    ) -> SimpleNamespace:
        panel = await _adb_only_panel(
            hass,
            hass_storage,
            monkeypatch,
            key,
            automatic=automatic,
            probe=probe,
            slow=slow,
        )
        made.append(panel)
        return panel

    yield make
    for panel in made:
        await panel.entity.async_remove()
    if (updates := async_get_panel_updates(hass)) is not None:
        updates._stop(None)
    await hass.async_block_till_done(wait_background_tasks=True)


def _preflight_codes(panel: SimpleNamespace) -> list[int]:
    return [call.args[2].version_code for call in panel.preflight.await_args_list]


async def _turn_on(hass: HomeAssistant) -> None:
    updates = async_get_panel_updates(hass)
    assert updates is not None
    await updates.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_the_declared_build_installs_through_a_route_proved_for_the_newer_offer(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    panel = await adb_panel(automatic=False)
    # The background check proved the route for the manual 1.2.0 offer.
    assert panel.entity.state == "on"
    assert panel.entity.latest_version == "1.2.0"
    assert _preflight_codes(panel) == [901]
    panel.identity.reset_mock()
    panel.credential.reset_mock()
    panel.probe.reset_mock()
    panel.revalidate.reset_mock()

    await _turn_on(hass)

    assert panel.calls == ["install"]
    assert panel.installed == [("1.1.0", 900)]
    # The install proved address, identity, credential and the declared
    # signed build afresh rather than trusting the background check.
    assert 900 in _preflight_codes(panel)[1:]
    assert 901 not in _preflight_codes(panel)[1:]
    panel.identity.assert_awaited()
    panel.credential.assert_awaited()
    panel.probe.assert_awaited()
    panel.revalidate.assert_awaited()


async def test_a_new_panel_installs_once_its_route_check_finds_the_route(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    # Automatic updates are on before the route is known.
    panel = await adb_panel(automatic=True)

    assert panel.calls == ["install"]
    assert panel.installed == [("1.1.0", 900)]


async def test_the_install_waits_for_a_route_check_still_running(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    # Automatic updates are on while the first route check is still reading
    # the panel over ADB.
    checked = asyncio.Event()
    panel = await adb_panel(automatic=True, slow=checked)
    assert panel.installed == []

    checked.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    # Installed as soon as the route was found, not a retry interval later.
    assert panel.calls == ["install"]
    assert panel.installed == [("1.1.0", 900)]


async def test_the_owner_still_installs_the_newest_offer(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    panel = await adb_panel(automatic=False)

    await hass.services.async_call(
        "update",
        "install",
        {"entity_id": panel.entity.entity_id},
        blocking=True,
    )

    assert panel.installed == [("1.2.0", 901)]


async def test_no_authorization_sends_nothing_until_the_route_check_finds_one(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    panel = await adb_panel(automatic=True, probe=_UNAUTHORIZED)

    assert panel.calls == []
    assert panel.installed == []
    assert panel.entity.state == "off"

    # The owner approves; the next route check proves the route.
    panel.probe.return_value = _INSTALLED
    await panel.entity._async_refresh_route()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert panel.calls == ["install"]
    assert panel.installed == [("1.1.0", 900)]


async def test_authorization_lost_after_the_check_is_refused_by_the_install(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    panel = await adb_panel(automatic=False)
    assert panel.entity.latest_version == "1.2.0"
    panel.probe.return_value = _UNAUTHORIZED

    await _turn_on(hass)

    # Core handed the install over; its own fresh admission refused it.
    assert panel.calls == ["install"]
    assert panel.installed == []
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id(f"update:{panel.entity._entry_id}")
    )
    assert issue is not None
    assert issue.translation_key == "installer_failure_adb_authorization"


async def test_a_route_check_started_by_a_pinned_install_proves_the_offer(
    hass: HomeAssistant, adb_panel: Any
) -> None:
    panel = await adb_panel(automatic=False)
    entity = panel.entity
    declared = entity._offer.paired_release()
    assert declared is not None and declared.version == "1.1.0"

    token = stable_retry_artifact.set((entity._entry_id, declared))
    try:
        # A check due while the pinned install runs.
        entity._route_attempt_key = None
        entity._schedule_route_refresh()
    finally:
        stable_retry_artifact.reset(token)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _preflight_codes(panel) == [901, 901]
    assert entity.latest_version == "1.2.0"
