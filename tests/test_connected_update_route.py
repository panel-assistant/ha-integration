"""Connected route observation waits for a job before contacting the address."""

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, call

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.panel_assistant import adb_credentials, config_flow, update
from custom_components.panel_assistant.const import CONF_SESSION_WRITES, DOMAIN
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.session_carrier import SessionCarrier
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)
from tests.test_adb_credentials import _write_store
from tests.test_update_adb_route import route as route

from .patch_bindings import set_everywhere

_UNAUTHORIZED = InstallTargetProbe(state=InstallTargetState.ADB_UNAUTHORIZED)


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir):
    return hass_tmp_config_dir


@pytest.fixture
async def adb_key_path(hass):
    path = Path(hass.config.path(".storage", adb_credentials._STORE_KEY))

    def seed_key():
        _write_store(path, adb_credentials._generate_credential())

    await hass.async_add_executor_job(seed_key)
    return path


@pytest.fixture
def connected_route(route, hass):
    did = "a" * 64
    entry = route.entry
    hass.config_entries.async_update_entry(
        entry,
        title="Study display",
        unique_id=did,
    )
    coordinator = route.entity.coordinator
    coordinator._entry_id = entry.entry_id
    health = replace(coordinator.data.health, discovery_id=did)
    coordinator.data = replace(coordinator.data, health=health)
    route.client.async_get_health = AsyncMock(return_value=health)
    route.pinned_health.return_value = health
    session = PanelSession(
        entry.entry_id,
        did,
        "session-one",
        SimpleNamespace(subscriptions={}, send_message=MagicMock()),
        1,
        "user",
        health.version,
        771,
        "c" * 64,
        frozenset({"management"}),
        {},
        dt_util.utcnow(),
    )
    async_get_sessions(hass).open(session)
    return route


@pytest.mark.parametrize("reachable", [False, True])
@pytest.mark.parametrize("feed_failure", [False, True])
async def test_passive_connected_route_checks_do_not_contact_panel_address(
    connected_route, hass, reachable, feed_failure
):
    route = connected_route
    route.entity.coordinator.reachable = reachable
    verify = AsyncMock(
        side_effect=RuntimeError("feed unavailable") if feed_failure else None
    )
    route.entity._offer.feed.async_verify_build = verify

    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    verify.assert_awaited_once()
    route.client.async_get_health.assert_not_awaited()
    route.pinned_health.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    if not feed_failure:
        assert route.entity.latest_version == "0.9.7-rc4 build 772"
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, no_update_route_issue_id("entry-id"))
        is None
    )


async def test_disconnected_passive_route_still_proves_the_panel_address(route, hass):
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    route.pinned_health.assert_awaited()
    route.probe_target.assert_awaited()


async def test_connected_offer_still_requires_verified_build_bytes(
    connected_route, hass
):
    route = connected_route
    route.entity._offer.feed._verified_apks.clear()
    route.entity._offer.feed.async_verify_build = AsyncMock(
        side_effect=RuntimeError("build verification failed")
    )

    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert route.entity.latest_version == route.entity.installed_version
    route.pinned_health.assert_not_awaited()
    route.client.async_get_health.assert_not_awaited()


@pytest.mark.parametrize("reachable", [False, True])
@pytest.mark.parametrize("paired", [False, True])
async def test_requested_connected_update_freshly_proves_address_before_delivery(
    connected_route, hass, reachable, paired
):
    route = connected_route
    if paired:
        hass.config_entries.async_update_entry(
            route.entry, data={**route.entry.data, CONF_SESSION_WRITES: True}
        )
    route.entity.coordinator.reachable = reachable
    delivered = AsyncMock(side_effect=RuntimeError("delivery reached"))
    route.entity._delivery.async_deliver_adb = delivered

    with pytest.raises(RuntimeError, match="delivery reached"):
        await route.entity.async_install(None, False)

    route.client.async_get_health.assert_awaited_once()
    route.pinned_health.assert_awaited_once()
    route.revalidate.assert_awaited_once()
    delivered.assert_awaited_once()


async def test_requested_update_does_not_trust_old_address_proof(connected_route):
    route = connected_route
    route.entity.coordinator.reachable = True
    route.client.async_get_health.return_value = replace(
        route.entity.coordinator.data.health, discovery_id="b" * 64
    )
    delivered = AsyncMock()
    route.entity._delivery.async_deliver_adb = delivered

    with pytest.raises(HomeAssistantError) as error:
        await route.entity.async_install(None, False)

    assert error.value.translation_key == "update_unavailable"
    route.client.async_get_health.assert_awaited_once()
    route.pinned_health.assert_not_awaited()
    delivered.assert_not_awaited()


@pytest.fixture
async def route_with_repair(connected_route, hass):
    route = connected_route
    sessions = async_get_sessions(hass)
    entry = hass.config_entries.async_get_entry("entry-id")
    assert entry is not None
    session = sessions.get(entry.entry_id)
    assert session is not None
    sessions.close(session, "disconnected")
    route.probe_target.return_value = _UNAUTHORIZED
    await route.entity._async_refresh_route()
    issue_id = no_update_route_issue_id(entry.entry_id)
    registry = ir.async_get(hass)

    def issue():
        return registry.async_get_issue(DOMAIN, issue_id)

    assert issue() is not None
    sessions.open(session)
    return route, entry, issue


@pytest.mark.parametrize(
    ("delivery_succeeds", "address_change"),
    [
        pytest.param(False, None, id="failed"),
        pytest.param(True, None, id="delivered"),
        pytest.param(True, "build_wait", id="moved"),
        pytest.param(True, "backup", id="moved_during_backup"),
        pytest.param(False, "backup_disconnect", id="moved_during_backup_disconnected"),
        pytest.param(True, "before_update", id="moved_before_update"),
    ],
)
async def test_connected_adb_update_clears_repair_only_after_delivery(
    route_with_repair, hass, monkeypatch, delivery_succeeds, address_change
):
    route, entry, issue = route_with_repair
    original_address = route.client.address

    def move_entry():
        # Keep the running client at the previous endpoint until its update
        # listener catches up.
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADDRESS: "192.168.1.11"}
        )

    route.probe_target.return_value = route.probe

    async def backup_panel(_carrier):
        if address_change in {"backup", "backup_disconnect"}:
            move_entry()
        if address_change == "backup_disconnect":
            sessions = async_get_sessions(hass)
            session = sessions.get(entry.entry_id)
            assert session is not None
            sessions.close(session, "disconnected")
        return await route.client.async_backup_panel()

    monkeypatch.setattr(SessionCarrier, "async_backup_panel", backup_panel)

    async def finish_delivery(*args, **kwargs):
        if not delivery_succeeds:
            raise RuntimeError("build did not return")
        if address_change == "build_wait":
            move_entry()

    wait_for_build = AsyncMock(side_effect=finish_delivery)
    monkeypatch.setattr(route.entity._delivery, "async_wait_for_build", wait_for_build)

    if address_change == "before_update":
        move_entry()

    if address_change == "backup_disconnect":
        with pytest.raises(HomeAssistantError) as raised:
            await route.entity.async_install(None, False)
        assert raised.value.translation_key == "update_unavailable"
        route.adb_install.assert_not_awaited()
        wait_for_build.assert_not_awaited()
        assert issue() is not None
        return

    if delivery_succeeds:
        await route.entity.async_install(None, False)
    else:
        with pytest.raises(RuntimeError, match="build did not return"):
            await route.entity.async_install(None, False)

    route.adb_install.assert_awaited_once()
    wait_for_build.assert_awaited_once()
    assert route.pin.await_args.args[1] == original_address
    assert (issue() is None) == (delivery_succeeds and address_change is None)


@pytest.mark.parametrize("key_change", ["unchanged", "removed", "replaced"])
async def test_connected_adb_update_requires_current_credential_to_clear_repair(
    route_with_repair, monkeypatch, key_change
):
    route, _, issue = route_with_repair
    route.probe_target.return_value = route.probe
    monkeypatch.setattr(
        SessionCarrier, "async_backup_panel", route.client.async_backup_panel
    )

    async def confirm_build(*args, **kwargs):
        assert issue() is not None
        if key_change == "removed":
            route.get_credential.side_effect = (
                adb_credentials.AdbCredentialMissingError()
            )
        elif key_change == "replaced":
            route.get_credential.return_value = SimpleNamespace(
                signer=object(), generation_id="credential-b"
            )

    wait_for_build = AsyncMock(side_effect=confirm_build)
    monkeypatch.setattr(route.entity._delivery, "async_wait_for_build", wait_for_build)

    await route.entity.async_install(None, False)

    route.adb_install.assert_awaited_once()
    route.launch.assert_awaited_once()
    wait_for_build.assert_awaited_once()
    assert (issue() is None) == (key_change == "unchanged")


async def _allow_updates(hass, entry):
    opened = await hass.config_entries.options.async_init(entry.entry_id)
    consent = await hass.config_entries.options.async_configure(
        opened["flow_id"], {"next_step_id": "authorize_adb"}
    )
    progress = await hass.config_entries.options.async_configure(consent["flow_id"], {})
    assert progress["type"] == "progress"
    await hass.async_block_till_done()
    return await hass.config_entries.options.async_configure(progress["flow_id"], {})


@pytest.mark.parametrize("authorization", ["once", "remembered", "old_address"])
async def test_connected_adb_authorization_clears_repair_for_current_panel(
    route_with_repair, hass, monkeypatch, authorization, adb_key_path
):
    route, entry, issue = route_with_repair
    entry.runtime_data = SimpleNamespace(coordinator=route.entity.coordinator)

    route.pinned_health.reset_mock()
    route.probe_target.reset_mock()
    route.client.async_get_health.reset_mock()
    await route.entity._async_refresh_route()
    assert issue() is not None
    route.pinned_health.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    route.client.async_get_health.assert_not_awaited()

    credential = await adb_credentials.async_get_adb_credential(hass)

    async def probe_target(address, signer, *, authorize=False, **kwargs):
        if not authorize:
            if authorization == "once":
                return _UNAUTHORIZED
            if authorization == "old_address":
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_ADDRESS: "192.168.1.11"}
                )
        return route.probe

    probe = AsyncMock(side_effect=probe_target)
    set_everywhere(monkeypatch, config_flow, "async_probe_install_target", probe)
    monkeypatch.setattr(
        hass.config_entries, "async_reload", AsyncMock(return_value=True)
    )

    result = await _allow_updates(hass, entry)

    if authorization == "once":
        assert result["errors"] == {"base": "adb_still_unauthorized"}
    else:
        assert result["type"] == "create_entry"
    assert probe.await_args_list == [
        call(
            route.pinned.pinned,
            ANY,
            authorize=True,
            approval_seconds=ANY,
        ),
        call(route.pinned.pinned, ANY),
    ]
    assert all(
        args.args[1].GetPublicKey() == credential.signer.GetPublicKey()
        for args in probe.await_args_list
    )
    assert (issue() is None) == (authorization == "remembered")


@pytest.mark.parametrize("key_change", ["unchanged", "removed", "replaced"])
async def test_allow_updates_requires_current_credential_generation(
    route_with_repair, hass, monkeypatch, key_change, adb_key_path
):
    route, entry, issue = route_with_repair
    entry.runtime_data = SimpleNamespace(coordinator=route.entity.coordinator)
    original = await adb_credentials.async_get_adb_credential(hass)
    replacement = adb_key_path.with_name("replacement_adb_key")

    def replace_key():
        _write_store(replacement, adb_credentials._generate_credential())
        replacement.replace(adb_key_path)

    async def probe_target(address, signer, *, authorize=False, **kwargs):
        assert signer.GetPublicKey() == original.signer.GetPublicKey()
        if not authorize:
            # The panel completes its remembered-key proof with the original
            # signer even if the durable Home Assistant key changes in flight.
            if key_change == "removed":
                await hass.async_add_executor_job(adb_key_path.unlink)
            elif key_change == "replaced":
                await hass.async_add_executor_job(replace_key)
        return route.probe

    probe = AsyncMock(side_effect=probe_target)
    reload = AsyncMock(return_value=True)
    set_everywhere(monkeypatch, config_flow, "async_probe_install_target", probe)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload)

    result = await _allow_updates(hass, entry)

    assert probe.await_args_list == [
        call(route.pinned.pinned, ANY, authorize=True, approval_seconds=ANY),
        call(route.pinned.pinned, ANY),
    ]
    if key_change == "unchanged":
        assert result["type"] == "create_entry"
        assert issue() is None
        reload.assert_awaited_once_with(entry.entry_id)
    else:
        assert issue() is not None
        assert result["errors"] == {"base": "adb_credential_error"}
        reload.assert_not_awaited()


@pytest.mark.parametrize(
    "session_change", ["reconnect", "reconnect_then_disconnect", "stays_disconnected"]
)
async def test_disconnected_route_result_cannot_restore_repair_after_allow_updates(
    route_with_repair, hass, monkeypatch, session_change, adb_key_path
):
    route, entry, issue = route_with_repair
    coordinator = route.entity.coordinator
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    sessions = async_get_sessions(hass)
    session = sessions.get(entry.entry_id)
    assert session is not None
    sessions.close(session, "disconnected")
    reconnected = replace(session, token="session-two")

    set_everywhere(
        monkeypatch,
        config_flow,
        "async_probe_install_target",
        AsyncMock(return_value=route.probe),
    )

    async def reload_entry(entry_id):
        if session_change == "reconnect_then_disconnect":
            sessions.close_entry(entry_id, "reload")
        return True

    monkeypatch.setattr(hass.config_entries, "async_reload", reload_entry)

    route_observed = asyncio.get_running_loop().create_future()
    release_observation = asyncio.Event()
    observe_route = update.async_observe_update_route

    async def delay_observation(*args):
        result = await observe_route(*args)
        if not route_observed.done():
            route_observed.set_result(result)
            await release_observation.wait()
        return result

    monkeypatch.setattr(update, "async_observe_update_route", delay_observation)
    refresh = asyncio.create_task(route.entity._async_refresh_route())
    try:
        completed, _ = await asyncio.wait(
            (refresh, route_observed), return_when=asyncio.FIRST_COMPLETED
        )
        assert route_observed in completed
        assert route_observed.result() is False

        if session_change != "stays_disconnected":
            sessions.open(reconnected)
        assert (await _allow_updates(hass, entry))["type"] == "create_entry"
        assert sessions.get(entry.entry_id) is (
            reconnected if session_change == "reconnect" else None
        )
        assert issue() is None
    finally:
        release_observation.set()
        await refresh

    assert issue() is None

    # A newly observed loss of authorization still warrants a Repair.
    sessions.close_entry(entry.entry_id, "disconnected")
    await route.entity._async_refresh_route()
    assert issue() is not None


async def test_passive_route_success_does_not_hide_newer_manual_route_loss(
    route_with_repair, hass, monkeypatch
):
    route, entry, issue = route_with_repair
    entity = route.entity
    async_get_sessions(hass).close_entry(entry.entry_id, "disconnected")
    monkeypatch.setattr(entity._offer.feed, "async_refresh", AsyncMock())

    loop = asyncio.get_running_loop()
    passive_probed = loop.create_future()
    manual_observed = loop.create_future()
    release_passive = asyncio.Event()
    release_manual = asyncio.Event()
    observe_route = update.async_observe_update_route

    async def finish_passive_probe(*args):
        passive_probed.set_result(None)
        await release_passive.wait()
        return route.pinned

    async def finish_manual_observation(*args):
        result = await observe_route(*args)
        manual_observed.set_result(result)
        await release_manual.wait()
        return result

    route.revalidate.side_effect = finish_passive_probe
    monkeypatch.setattr(update, "async_observe_update_route", finish_manual_observation)
    route.probe_target.return_value = route.probe

    entity._schedule_route_refresh()
    passive = entity._route_task
    assert passive is not None
    manual = None
    try:
        completed, _ = await asyncio.wait(
            (passive, passive_probed), return_when=asyncio.FIRST_COMPLETED
        )
        assert passive_probed in completed

        route.probe_target.return_value = _UNAUTHORIZED
        manual = asyncio.create_task(entity.async_update())
        completed, _ = await asyncio.wait(
            (manual, manual_observed), return_when=asyncio.FIRST_COMPLETED
        )
        assert manual_observed in completed
        assert manual_observed.result() is False

        release_passive.set()
        await passive
        assert issue() is None
    finally:
        release_passive.set()
        release_manual.set()
        await passive
        if manual is not None:
            await manual

    assert issue() is not None
