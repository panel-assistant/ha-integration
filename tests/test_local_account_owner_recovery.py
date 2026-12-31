"""Owner recovery without automatic managed identity or address transfer."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from shutil import copytree, ignore_patterns
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant import config_entries, loader
from homeassistant.auth import auth_manager_from_config
from homeassistant.auth.models import RefreshToken, User
from homeassistant.config_entries import SOURCE_ZEROCONF, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_test_home_assistant,
)

from custom_components.panel_assistant.client import HaPaneldClient, PanelAddress
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    RequestRefusedError,
)
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.install_network import async_pin_install_target
from custom_components.panel_assistant.removed_panels import (
    MAX_REMOVED_PANELS,
    REMOVED_PANELS_STORAGE_KEY,
    RemovedPanels,
)
from custom_components.panel_assistant.runtime import DATA_REMOVED_PANELS

from . import config_flow_helpers, test_native
from .config_flow_helpers import _connect_found, _start_step, _zeroconf_info
from .test_availability import _health_by_host
from .test_local_account import _core_saves_soon as _core_saves_soon
from .test_local_account_transport import (
    STORED,
    _exchange,
    _hello_as,
    _managed_panel,
    _offered,
    _open,
    _setup,
)
from .test_native import panel_patches
from .test_transport import (
    DID,
    OTHER_DID,
    WsClientFactory,
    _hello,
    _issue,
    _issue_id,
    _send,
    _start_fix_flow,
    _submit_fix_flow,
)
from .test_transport import forced_socket_cleanup as forced_socket_cleanup
from .test_transport import repairs as repairs

install_network_pin = config_flow_helpers.install_network_pin
install_release_catalog = config_flow_helpers.install_release_catalog
_PANEL_SETUP_STATE = HaPaneldClient.async_get_setup_state

pytestmark = pytest.mark.usefixtures("forced_socket_cleanup")


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    return {}


@contextmanager
def _observe_store_write(
    hass: HomeAssistant, key: str, *, without: str | None = None
) -> Iterator[asyncio.Event]:
    """Set the event once `key` is saved, with nothing in it naming `without`.

    Core saves a second after a change, so a save the test's own setup asked for
    can still land while an entry is being removed, and hold that entry.
    """
    written = asyncio.Event()
    write = Store._async_write_data

    async def observe(store: Store, data: dict) -> None:
        await write(store, data)
        if store.hass is not hass or store.key != key:
            return
        if without is not None:
            saved = await hass.async_add_executor_job(Path(store.path).read_text)
            if without in saved:
                return
        written.set()

    with patch.object(Store, "_async_write_data", observe):
        yield written


@asynccontextmanager
async def _reopen_core(config_dir: Path) -> AsyncIterator[HomeAssistant]:
    async with async_test_home_assistant(config_dir=str(config_dir)) as core:
        try:
            core.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
            core.auth = await auth_manager_from_config(core, [], [])
            await core.config_entries.async_initialize()
            yield core
        finally:
            for loaded in core.config_entries.async_loaded_entries(DOMAIN):
                assert await core.config_entries.async_unload(loaded.entry_id)
            await core.async_stop(force=True)


@pytest.fixture
async def offline_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
) -> tuple[MockConfigEntry, RefreshToken, str, Any]:
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    entry, setup, managed, socket = await _managed_panel(
        hass, hass_ws_client, http, hass_owner_user
    )
    assert _issue(hass, entry.entry_id) is None
    await socket.close()
    await hass.async_block_till_done()
    return entry, setup, managed, http


async def _enroll_sibling(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    http: Any,
    previous: RefreshToken,
) -> tuple[MockConfigEntry, str]:
    sibling = await _setup(hass, previous, OTHER_DID)
    access = await _exchange(http, previous.token)
    assert access is not None
    socket = await hass_ws_client(hass, access)
    offer, _ = await _offered(socket, previous, OTHER_DID)
    grant = _open(offer, previous.token)["refresh_token"]
    await socket.close()
    sibling_access = await _exchange(http, grant)
    assert sibling_access is not None
    socket = await hass_ws_client(hass, sibling_access)
    assert (await _hello_as(socket, OTHER_DID, management=False))["success"]
    await socket.close()
    await hass.async_block_till_done()
    return sibling, grant


async def test_add_panel_does_not_move_managed_entry_on_public_health(
    hass: HomeAssistant,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
) -> None:
    """A public health reply with the right DID cannot move a managed entry."""
    entry, _, managed, http = offline_panel
    original = dict(entry.data)

    with panel_patches():
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.unique_id == DID
    assert entry.data[CONF_ADDRESS] == STORED
    assert dict(entry.data) == original
    assert _issue(hass, entry.entry_id) is None
    assert await _exchange(http, managed) is not None


async def test_fresh_installation_requires_owner_to_remove_old_entry_at_same_address(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
) -> None:
    """The reset panel signs in ordinarily and the owner adds it as a new panel."""
    entry, previous, managed, http = offline_panel
    assert entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)
    fresh_health = replace(
        test_native.HEALTH, discovery_id=OTHER_DID, legacy_discovery_id="c" * 64
    )
    with patch.object(test_native, "HEALTH", fresh_health), panel_patches():
        form = await _start_step(hass, "add_panel")
        retained = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: STORED}
        )
        assert retained["type"] is FlowResultType.ABORT
        assert retained["reason"] == "already_configured"
        assert entry.unique_id == DID
        assert entry.data.get(CONF_LOCAL_ACCOUNT_REFRESH_ID)
        assert _issue(hass, entry.entry_id) is None

        await hass.config_entries.async_remove(entry.entry_id)
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        assert await _exchange(http, managed) is None
        assert await _exchange(http, previous.token) is not None

        user = await hass.auth.async_create_user("New panel sign-in")
        signin = await hass.auth.async_create_refresh_token(user, previous.client_id)
        access = await _exchange(http, signin.token)
        assert access is not None
        socket = await hass_ws_client(hass, access)
        refused = await _hello_as(socket, OTHER_DID, management=False)
        assert refused["error"]["code"] == "unknown_panel"

        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: STORED}
        )
        asked = await _connect_found(hass, found)
        assert asked["step_id"] == "replaces"
        added = await hass.config_entries.flow.async_configure(
            asked["flow_id"], {"replaces": "none"}
        )
        assert added["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        panel = added["result"]
        assert hass.config_entries.async_entries(DOMAIN) == [panel]
        assert panel.entry_id != entry.entry_id
        assert panel.unique_id == OTHER_DID
        assert panel.data[CONF_TRANSPORT_USER_ID] == user.id
        assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in panel.data
        assert CONF_LOCAL_ACCOUNT_SETUP_DID not in panel.data
        assert _issue(hass, panel.entry_id) is None
        hello = await _hello_as(socket, OTHER_DID, management=False)
        assert hello["success"], hello


async def test_first_add_after_restart_listens_for_recovered_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    aioclient_mock: Any,
) -> None:
    """After ordinary removal history fills up, the first Add can still recover."""
    removals = RemovedPanels(hass)
    await removals.async_add(DID, managed=True)
    for index in range(MAX_REMOVED_PANELS + 1):
        await removals.async_add(f"{index:064x}")
    assert DOMAIN not in hass.config.components
    with panel_patches():
        form = await _start_step(hass, "add_panel")
        form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: STORED}
        )
        assert form["step_id"] == "reconnect_removed"
        socket = await hass_ws_client(hass, hass_read_only_access_token)
        proof = str(uuid4())
        refused = await _send(socket, _hello(did=DID, readd_setup_proof=proof))
        assert refused["error"]["code"] == "entry_removed"
        aioclient_mock.get(
            "http://192.168.1.23:8888/api/v1/setup", json={"complete": True}
        )
        with _observe_store_write(hass, "core.config_entries") as saved:
            added = await hass.config_entries.flow.async_configure(form["flow_id"], {})
            assert added["type"] is FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()
            await asyncio.wait_for(saved.wait(), timeout=10)
        assert (await _hello_as(socket, DID, management=False))["success"]
        assert any(
            headers.get("X-Panel-Readd-Setup-Proof") == proof
            for _, _, _, headers in aioclient_mock.mock_calls
            if headers
        )


@pytest.mark.parametrize("repeat_remove", [False, True])
async def test_rest_off_add_can_retry_after_crash_before_core_saves_entry(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    tmp_path: Path,
    repeat_remove: bool,
) -> None:
    """Add recovers after a crash, including after Remove and Add happen again."""
    entry, previous, managed, http = offline_panel
    await hass.config_entries.async_remove(entry.entry_id)
    assert await _exchange(http, managed) is None
    with _observe_store_write(hass, "auth") as written:
        user = await hass.auth.async_create_user("Panel sign-in")
        signin = await hass.auth.async_create_refresh_token(user, previous.client_id)
        await asyncio.wait_for(written.wait(), timeout=10)
    access = await _exchange(http, signin.token)
    assert access is not None

    proof = str(uuid4())
    scoped_reads: list[str] = []

    async def panel_setup(request: web.Request) -> web.Response:
        if request.headers.get("X-Panel-Readd-Setup-Proof") != proof:
            return web.json_response({"error": "rest_api_off"}, status=403)
        scoped_reads.append(request.path)
        return web.json_response({"complete": True})

    app = web.Application()
    app.router.add_get("/api/v1/setup", panel_setup)

    async def start_add(core: HomeAssistant, address: str) -> dict:
        form = await _start_step(core, "add_panel")
        with (
            patch(
                "custom_components.panel_assistant.config_flow.async_pin_install_target",
                async_pin_install_target,
            ),
            patch.object(HaPaneldClient, "async_get_setup_state", _PANEL_SETUP_STATE),
        ):
            return await core.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: address}
            )

    async def finish_add(core: HomeAssistant, form: dict, socket: Any) -> Any:
        refused = await _send(socket, _hello(did=DID, readd_setup_proof=proof))
        assert refused["error"]["code"] == "entry_removed"
        result = await core.config_entries.flow.async_configure(form["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        added = result["result"]
        assert added.state is ConfigEntryState.LOADED
        assert added.unique_id == DID
        return added

    async with TestServer(app) as server:
        address = f"127.0.0.1:{server.port}"
        with panel_patches(), patch.object(config_entries, "SAVE_DELAY", 300):
            form = await start_add(hass, address)
            assert form["step_id"] == "reconnect_removed"
            socket = await hass_ws_client(hass, access)
            replacement = await finish_add(hass, form, socket)
            assert replacement.data[CONF_TRANSPORT_USER_ID] == user.id
            if repeat_remove:
                removed_id = replacement.entry_id
                removal = await hass.config_entries.async_remove(removed_id)
                assert not removal["require_restart"]
                form = await start_add(hass, address)
                assert form["step_id"] == "reconnect_removed"
                replacement = await finish_add(hass, form, socket)
                assert replacement.entry_id != removed_id
            replacement_user = replacement.data.get(CONF_TRANSPORT_USER_ID)
            early_hello = await _send(socket, _hello(did=DID, readd_setup_proof=proof))
            await socket.close()
            await hass.async_block_till_done()
            # A crash loses the pending Core save and leaves completed writes in place.
            await hass.async_add_executor_job(
                copytree, hass.config.path(".storage"), tmp_path / ".storage"
            )
            assert await hass.config_entries.async_unload(replacement.entry_id)

        async with async_test_home_assistant(config_dir=str(tmp_path)) as restarted:
            try:
                restarted.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
                restarted.auth = await auth_manager_from_config(restarted, [], [])
                await restarted.config_entries.async_initialize()
                assert not restarted.config_entries.async_entries(DOMAIN)
                with panel_patches():
                    form = await start_add(restarted, address)
                    assert form["step_id"] == "reconnect_removed"
                    restored_signin = restarted.auth.async_get_refresh_token(signin.id)
                    assert restored_signin is not None
                    restored_access = restarted.auth.async_create_access_token(
                        restored_signin
                    )
                    socket = await hass_ws_client(restarted, restored_access)
                    with _observe_store_write(
                        restarted, "core.config_entries"
                    ) as saved:
                        second = await finish_add(restarted, form, socket)
                        await asyncio.wait_for(saved.wait(), timeout=10)
                    assert second.entry_id != replacement.entry_id
                    assert replacement_user == user.id
                    assert second.data[CONF_TRANSPORT_USER_ID] == user.id
                    assert early_hello.get("error", {}).get("code") == "unknown_panel"
                    add_attempts = 3 if repeat_remove else 2
                    assert scoped_reads == ["/api/v1/setup"] * add_attempts

                    assert (await _hello_as(socket, DID, management=False))["success"]
                    await socket.close()
                    await restarted.async_block_till_done()
                    history = RemovedPanels(restarted)
                    await history.async_load()
                    assert DID not in history
                    assert await restarted.config_entries.async_remove(second.entry_id)
                    await history.async_load()
                    assert DID in history
                    assert not history.managed(DID)
            finally:
                for loaded in restarted.config_entries.async_loaded_entries(DOMAIN):
                    assert await restarted.config_entries.async_unload(loaded.entry_id)
                await restarted.async_stop(force=True)


@pytest.mark.parametrize("persistent_failure", [False, True])
async def test_managed_cutover_waits_for_setup_grant_expiry_save(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    persistent_failure: bool,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    previous = await hass.auth.async_create_refresh_token(
        hass_owner_user, "http://panel.local:8888/"
    )
    with _observe_store_write(hass, "auth") as saved:
        hass.auth.async_set_expiry(previous, enable_expiry=False)
        await asyncio.wait_for(saved.wait(), timeout=10)

    entry = await _setup(hass, previous, DID)
    http = await hass_client_no_auth()
    access = await _exchange(http, previous.token)
    assert access is not None
    socket = await hass_ws_client(hass, access)
    offer, _ = await _offered(socket, previous, DID)
    grant = _open(offer, previous.token)
    await socket.close()
    managed_access = await _exchange(http, grant["refresh_token"])
    assert managed_access is not None
    candidate = await hass_ws_client(hass, managed_access)

    rejected_write = asyncio.Event()
    write = Store._async_write_data

    async def fail_expiry(store: Store, data: dict) -> None:
        if (
            store.hass is hass
            and store.key == "auth"
            and (persistent_failure or not rejected_write.is_set())
            and any(
                row["id"] == previous.id and row["expire_at"] is not None
                for row in (data.get("data") or data["data_func"]())["refresh_tokens"]
            )
        ):
            rejected_write.set()
            raise WriteError("injected setup expiry save failure")
        await write(store, data)

    with patch.object(Store, "_async_write_data", fail_expiry):
        reply = await _send(
            candidate, _hello(did=DID, capabilities=[]), receive_timeout=15
        )
        await asyncio.wait_for(rejected_write.wait(), timeout=10)
        reloaded = await auth_manager_from_config(hass, [], [])
        saved_previous = reloaded.async_get_refresh_token(previous.id)
        assert saved_previous is not None
        if persistent_failure:
            assert not reply["success"]
            assert entry.data[CONF_TRANSPORT_USER_ID] == previous.user.id
            assert saved_previous.expire_at is None
        else:
            assert reply["success"]
            assert entry.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]
            assert saved_previous.expire_at is not None

    if persistent_failure:
        await candidate.close()
        retried = await hass_ws_client(hass, managed_access)
        assert (
            await _send(retried, _hello(did=DID, capabilities=[]), receive_timeout=15)
        )["success"]
        reloaded = await auth_manager_from_config(hass, [], [])
        saved_previous = reloaded.async_get_refresh_token(previous.id)
        assert saved_previous is not None and saved_previous.expire_at is not None
        assert entry.data[CONF_TRANSPORT_USER_ID] == grant["user_id"]


@pytest.mark.parametrize("fault", ["retry", "retiring", "receipt", "receipt-blocked"])
async def test_last_remove_retries_auth_save_before_config_entry_only_restart(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    tmp_path: Path,
    fault: str,
) -> None:
    interrupted_sibling = fault != "retry"
    receipt_fault = fault.startswith("receipt")
    receipt_blocked = fault == "receipt-blocked"
    entry, previous, managed, http = offline_panel
    final_entry = entry
    sibling_grant_id = None
    if interrupted_sibling:
        final_entry, sibling_grant = await _enroll_sibling(
            hass, hass_ws_client, http, previous
        )
        sibling_refresh = hass.auth.async_get_refresh_token_by_token(sibling_grant)
        assert sibling_refresh is not None
        sibling_grant_id = sibling_refresh.id
    enrolled = hass.auth.async_get_refresh_token_by_token(managed)
    assert enrolled is not None
    user = enrolled.user
    surplus = RefreshToken(
        user=user,
        client_id=previous.client_id,
        access_token_expiration=timedelta(minutes=5),
        id="fixture-unrecorded-grant",
        token="fixture",
        jwt_key="fixture",
    )
    user.refresh_tokens[surplus.id] = surplus
    hass.auth._store._token_id_to_user_id[surplus.id] = user.id
    with _observe_store_write(hass, "auth") as saved:
        await hass.auth.async_update_user(user)
        await asyncio.wait_for(saved.wait(), timeout=10)
    reloaded = await auth_manager_from_config(hass, [], [])
    assert reloaded.async_get_refresh_token(surplus.id) is not None
    assert reloaded.async_get_refresh_token(enrolled.id) is not None

    rejected_write = asyncio.Event()
    write = Store._async_write_data

    async def fail_auth_save(store: Store, data: dict) -> None:
        if (
            store.hass is hass
            and store.key == "auth"
            and (interrupted_sibling or not rejected_write.is_set())
            and all(
                row["id"] != enrolled.id
                for row in (data.get("data") or data["data_func"]())["refresh_tokens"]
            )
        ):
            rejected_write.set()
            raise WriteError("injected managed grant removal save failure")
        await write(store, data)

    async def fail_receipt_save(store: Store, data: dict) -> None:
        if store.hass is hass and store.key == REMOVED_PANELS_STORAGE_KEY:
            rejected_write.set()
            raise WriteError("injected managed recovery save failure")
        await write(store, data)

    fail_initial_save = fail_receipt_save if receipt_fault else fail_auth_save
    with (
        patch.object(Store, "_async_write_data", fail_initial_save),
        _observe_store_write(
            hass, "core.config_entries", without=entry.entry_id
        ) as saved,
    ):
        removal = await hass.config_entries.async_remove(entry.entry_id)
        assert not removal["require_restart"]
        await asyncio.wait_for(rejected_write.wait(), timeout=10)
        await asyncio.wait_for(saved.wait(), timeout=10)

    if interrupted_sibling:
        assert sibling_grant_id is not None
        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        assert hass.config_entries.async_get_entry(final_entry.entry_id) is final_entry
        assert hass.auth.async_get_refresh_token(sibling_grant_id) is not None
        reloaded = await auth_manager_from_config(hass, [], [])
        assert reloaded.async_get_refresh_token(enrolled.id) is not None
        assert reloaded.async_get_refresh_token(sibling_grant_id) is not None
        assert reloaded.async_get_refresh_token(surplus.id) is not None
        if receipt_fault:
            history = RemovedPanels(hass)
            await history.async_load()
            assert DID not in history
            assert hass.auth.async_get_refresh_token(enrolled.id) is not None
        final_fault = (
            patch.object(Store, "_async_write_data", fail_receipt_save)
            if receipt_blocked
            else nullcontext()
        )
        with (
            final_fault,
            _observe_store_write(
                hass, "core.config_entries", without=final_entry.entry_id
            ) as saved,
        ):
            removal = await hass.config_entries.async_remove(final_entry.entry_id)
            assert not removal["require_restart"]
            await asyncio.wait_for(saved.wait(), timeout=10)

    await hass.async_add_executor_job(
        partial(copytree, ignore=ignore_patterns("tmp*")),
        hass.config.path(".storage"),
        tmp_path / ".storage",
    )
    async with _reopen_core(tmp_path) as restarted:
        assert not restarted.config_entries.async_entries(DOMAIN)
        assert DOMAIN not in restarted.config.components
        grant_ids = [enrolled.id, surplus.id]
        if sibling_grant_id is not None:
            grant_ids.append(sibling_grant_id)
        for grant_id in grant_ids:
            assert (restarted.auth.async_get_refresh_token(grant_id) is not None) is (
                receipt_blocked
            )
        assert restarted.auth.async_get_refresh_token(previous.id) is not None
        if receipt_fault:
            history = RemovedPanels(restarted)
            await history.async_load()
            assert history.managed(DID) is not receipt_blocked
            assert history.managed(OTHER_DID) is not receipt_blocked


async def test_remove_keeps_managed_grant_when_core_cannot_write_recovery(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    aiohttp_client: Any,
    tmp_path: Path,
) -> None:
    """Add after restart writes recovery before revoking the removed grant."""
    entry, previous, managed, http = offline_panel
    sibling, sibling_grant = await _enroll_sibling(hass, hass_ws_client, http, previous)
    assert sibling.data[CONF_TRANSPORT_USER_ID] == entry.data[CONF_TRANSPORT_USER_ID]

    atomic_write = storage.write_utf8_file_atomic

    def fail_recovery_write(path: str, *args: Any, **kwargs: Any) -> None:
        if Path(path).name == REMOVED_PANELS_STORAGE_KEY:
            raise WriteError("injected recovery write failure")
        atomic_write(path, *args, **kwargs)

    with (
        patch.object(storage, "write_utf8_file_atomic", fail_recovery_write),
        _observe_store_write(
            hass, "core.config_entries", without=entry.entry_id
        ) as saved,
    ):
        assert not (await hass.config_entries.async_remove(entry.entry_id))[
            "require_restart"
        ]
        await asyncio.wait_for(saved.wait(), timeout=10)
    history = RemovedPanels(hass)
    await history.async_load()
    assert DID not in history
    assert await _exchange(http, managed) is not None
    assert await _exchange(http, sibling_grant) is not None

    await hass.async_add_executor_job(
        copytree, hass.config.path(".storage"), tmp_path / ".storage"
    )
    async with _reopen_core(tmp_path) as restarted:
        assert restarted.config_entries.async_get_entry(entry.entry_id) is None
        entries = restarted.config_entries.async_entries(DOMAIN)
        assert [loaded.entry_id for loaded in entries] == [sibling.entry_id]
        assert restarted.auth.async_get_refresh_token_by_token(managed) is not None
        assert DOMAIN not in restarted.config.components
        sibling_health = replace(test_native.HEALTH, discovery_id=OTHER_DID)
        add_address = "192.168.1.23"
        health = _health_by_host(
            {
                add_address: test_native.HEALTH,
                sibling.data[CONF_ADDRESS]: sibling_health,
            }
        )
        with (
            panel_patches(),
            patch.object(HaPaneldClient, "async_get_health", health),
            patch.object(
                HaPaneldClient,
                "async_get_setup_state",
                AsyncMock(side_effect=RequestRefusedError(403, "rest_api_off")),
            ),
        ):
            # While the disk still fails, Add is answered and nothing is revoked.
            with patch.object(storage, "write_utf8_file_atomic", fail_recovery_write):
                form = await _start_step(restarted, "add_panel")
                form = await restarted.config_entries.flow.async_configure(
                    form["flow_id"], {CONF_ADDRESS: add_address}
                )
                assert form["step_id"] == "reconnect_removed", form.get("errors")
            assert restarted.auth.async_get_refresh_token_by_token(managed) is not None
            restarted.config_entries.flow.async_abort(form["flow_id"])

            form = await _start_step(restarted, "add_panel")
            form = await restarted.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: add_address}
            )
            assert form["step_id"] == "reconnect_removed", form.get("errors")
            await restarted.async_block_till_done(wait_background_tasks=True)
        history = RemovedPanels(restarted)
        await history.async_load()
        assert history.managed(DID)
        assert await async_setup_component(restarted, "auth", {})
        restarted_http = await aiohttp_client(restarted.http.app)
        assert await _exchange(restarted_http, managed) is None
        assert await _exchange(restarted_http, sibling_grant) is not None


async def test_legacy_managed_grant_survives_restart_when_remove_writes_fail(
    hass: HomeAssistant,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    aiohttp_client: Any,
    tmp_path: Path,
) -> None:
    """Startup keeps a legacy grant when neither store has its panel identity."""
    entry, _, managed, _ = offline_panel
    journal_key = f"{DOMAIN}.local_account"
    legacy = tmp_path / "legacy"
    crashed = tmp_path / "crashed"
    # A crash preserves completed atomic writes and can lose their temp files.
    copy_saved_storage = partial(copytree, ignore=ignore_patterns("tmp*"))

    def make_legacy_storage() -> None:
        copy_saved_storage(hass.config.path(".storage"), legacy / ".storage")
        journal = legacy / ".storage" / journal_key
        document = json.loads(journal.read_bytes())
        del document["data"]["bindings"][entry.entry_id]["did"]
        journal.write_text(json.dumps(document), encoding="utf-8")

    with _observe_store_write(hass, "core.config_entries") as saved:
        hass.config_entries.async_update_entry(entry, title="Legacy panel")
        await asyncio.wait_for(saved.wait(), timeout=10)
    await hass.async_add_executor_job(make_legacy_storage)
    atomic_write = storage.write_utf8_file_atomic
    failed_paths = {
        legacy / ".storage" / key for key in (journal_key, REMOVED_PANELS_STORAGE_KEY)
    }

    def fail_remove_write(path: str, *args: Any, **kwargs: Any) -> None:
        if Path(path) in failed_paths:
            raise WriteError("injected legacy removal write failure")
        atomic_write(path, *args, **kwargs)

    async with _reopen_core(legacy) as core:
        with panel_patches():
            assert await async_setup_component(core, DOMAIN, {})
        loaded = core.config_entries.async_get_entry(entry.entry_id)
        assert loaded is not None and loaded.state is ConfigEntryState.LOADED
        with (
            patch.object(storage, "write_utf8_file_atomic", fail_remove_write),
            _observe_store_write(
                core, "core.config_entries", without=entry.entry_id
            ) as saved,
        ):
            removal = await core.config_entries.async_remove(entry.entry_id)
            assert not removal["require_restart"]
            await asyncio.wait_for(saved.wait(), timeout=10)
        assert core.auth.async_get_refresh_token_by_token(managed) is not None
        await core.async_add_executor_job(
            copy_saved_storage, core.config.path(".storage"), crashed / ".storage"
        )

    async with _reopen_core(crashed) as restarted:
        assert restarted.config_entries.async_get_entry(entry.entry_id) is None
        with panel_patches():
            assert await async_setup_component(restarted, DOMAIN, {})
            await restarted.async_block_till_done(wait_background_tasks=True)
        assert await async_setup_component(restarted, "auth", {})
        http = await aiohttp_client(restarted.http.app)
        assert await _exchange(http, managed) is not None
        history = RemovedPanels(restarted)
        await history.async_load()
        assert DID not in history


@pytest.mark.parametrize("changed_identity", [False, True])
async def test_offline_managed_panel_needs_local_signin_to_add_again(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    changed_identity: bool,
) -> None:
    """Setup and a new ordinary hello are both required after offline removal."""
    entry, previous, managed, http = offline_panel
    await hass.config_entries.async_remove(entry.entry_id)
    assert await _exchange(http, managed) is None
    assert await _exchange(http, previous.token) is not None
    hass.data[DOMAIN].pop(DATA_REMOVED_PANELS)
    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.client.HaPaneldClient.async_get_readd_setup_complete",
            new_callable=AsyncMock,
        ) as setup,
    ):
        form = await _start_step(hass, "add_panel")
        form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
        )
        assert form["step_id"] == "reconnect_removed"
        setup.return_value = True
        form = await hass.config_entries.flow.async_configure(form["flow_id"], {})
        assert form["errors"] == {"base": "reconnect_pending"}
        assert not hass.config_entries.async_entries(DOMAIN)

        user = await hass.auth.async_create_user("Panel sign-in")
        signin = await hass.auth.async_create_refresh_token(user, previous.client_id)
        access = await _exchange(http, signin.token)
        assert access is not None
        socket = await hass_ws_client(hass, access)
        refused = await _hello_as(socket, DID, management=False)
        assert refused["error"]["code"] == "entry_removed"

        form = await hass.config_entries.flow.async_configure(form["flow_id"], {})
        assert form["errors"] == {"base": "reconnect_pending"}
        setup.assert_not_awaited()
        proof = str(uuid4())
        refused = await _send(socket, _hello(did=DID, readd_setup_proof=proof))
        assert refused["error"]["code"] == "entry_removed"
        previous_access = await _exchange(http, previous.token)
        assert previous_access is not None
        ordinary = await hass_ws_client(hass, previous_access)
        refused = await _hello_as(ordinary, DID, management=False)
        assert refused["error"]["code"] == "entry_removed"
        setup.side_effect = RequestRefusedError(403, "rest_api_off")
        form = await hass.config_entries.flow.async_configure(form["flow_id"], {})
        assert form["errors"] == {"base": "reconnect_pending"}
        assert not hass.config_entries.async_entries(DOMAIN)
        setup.assert_awaited_once_with(proof)
        setup.side_effect = None
        health = replace(
            test_native.HEALTH, discovery_id=OTHER_DID if changed_identity else DID
        )
        with (
            patch(
                "custom_components.panel_assistant.client.HaPaneldClient.async_get_health",
                AsyncMock(return_value=health),
            ),
            _observe_store_write(hass, "core.config_entries") as saved,
        ):
            added = await hass.config_entries.flow.async_configure(form["flow_id"], {})
            if changed_identity:
                assert added["reason"] == "invalid_discovery"
                assert not hass.config_entries.async_entries(DOMAIN)
                return
            assert added["type"] is FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()
            await asyncio.wait_for(saved.wait(), timeout=10)
        panel = added["result"]
        assert panel.unique_id == DID
        assert panel.entry_id != entry.entry_id
        assert panel.data[CONF_TRANSPORT_USER_ID] == user.id
        assert CONF_LOCAL_ACCOUNT_REFRESH_ID not in panel.data
        assert CONF_LOCAL_ACCOUNT_SETUP_DID not in panel.data
        assert (await _hello_as(socket, DID, management=False))["success"]


@pytest.mark.parametrize(
    ("discovery", "admission"),
    [
        (False, "confirmed"),
        (True, "confirmed"),
        (False, "wrong"),
        (False, "expired"),
        (False, "revoked"),
        (False, "legacy"),
        (False, "legacy_with_proof"),
    ],
)
async def test_ordinary_removed_panel_readd(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_owner_user: User,
    hass_client_no_auth: Any,
    aioclient_mock: Any,
    freezer: Any,
    discovery: bool,
    admission: str,
) -> None:
    """Ordinary removal accepts a fresh scoped proof and still accepts legacy Add."""
    assert await async_setup_component(hass, "auth", {})
    http = await hass_client_no_auth()
    previous = await hass.auth.async_create_refresh_token(
        hass_owner_user, "http://panel.local:8888/"
    )
    entry = await _setup(hass, previous, DID, fresh=False, address=STORED)
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert await _exchange(http, previous.token) is not None
    user = await hass.auth.async_create_user("Panel replacement sign-in")
    signin = await hass.auth.async_create_refresh_token(user, previous.client_id)
    access = await _exchange(http, signin.token)
    assert access is not None
    socket = await hass_ws_client(hass, access)
    proof = str(uuid4())
    public_setup = admission in {"legacy", "legacy_with_proof"}
    if not public_setup:
        setup_state = AsyncMock(
            side_effect=RequestRefusedError(403, '{"error":"rest_api_off"}')
        )
    else:
        setup_state = HaPaneldClient.async_get_setup_state
    aioclient_mock.get(
        "http://192.168.1.23:8888/api/v1/setup",
        status=403 if admission == "wrong" else 200,
        json={"complete": True},
    )

    with (
        panel_patches(),
        patch.object(HaPaneldClient, "async_get_setup_state", setup_state),
    ):
        if admission == "legacy_with_proof":
            refused = await _send(socket, _hello(did=DID, readd_setup_proof=proof))
            assert refused["error"]["code"] == "entry_removed"
        if discovery:
            form = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_ZEROCONF},
                data=_zeroconf_info(discovery_id=DID),
            )
            assert form["step_id"] == "confirm_discovery"
            assert not hass.config_entries.async_entries(DOMAIN)
            found = await hass.config_entries.flow.async_configure(form["flow_id"], {})
        else:
            form = await _start_step(hass, "add_panel")
            found = await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "192.168.1.23"}
            )

        refused = await _send(
            socket,
            _hello(
                did=DID,
                **({"readd_setup_proof": proof} if admission != "legacy" else {}),
            ),
        )
        assert refused["error"]["code"] == "entry_removed"
        if admission == "expired":
            freezer.tick(timedelta(minutes=31))
        elif admission == "revoked":
            hass.auth.async_remove_refresh_token(signin)

        if public_setup:
            result = await _connect_found(hass, found)
        else:
            assert found["step_id"] == "reconnect_removed"
            assert not hass.config_entries.async_entries(DOMAIN)
            result = await hass.config_entries.flow.async_configure(
                found["flow_id"], {}
            )

        scoped_requests = [
            (str(url), headers.get("X-Panel-Readd-Setup-Proof"))
            for _, url, _, headers in aioclient_mock.mock_calls
            if headers and "X-Panel-Readd-Setup-Proof" in headers
        ]
        assert scoped_requests == (
            [("http://192.168.1.23:8888/api/v1/setup", proof)]
            if admission in {"confirmed", "wrong"}
            else []
        )
        if admission in {"wrong", "expired", "revoked"}:
            assert result["step_id"] == "reconnect_removed"
            assert result["errors"] == {"base": "reconnect_pending"}
            assert not hass.config_entries.async_entries(DOMAIN)
            return
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        added = result["result"]
        assert added.unique_id == DID
        assert added.entry_id != entry.entry_id
        if admission == "legacy_with_proof":
            assert CONF_TRANSPORT_USER_ID not in added.data
        else:
            assert added.data[CONF_TRANSPORT_USER_ID] == user.id
        assert (await _hello_as(socket, DID, management=False))["success"]
        assert added.data[CONF_TRANSPORT_USER_ID] == user.id


@pytest.mark.usefixtures("repairs")
@pytest.mark.parametrize(
    "change", ["managed_reconnected", "request_recreated", "installation_changed"]
)
async def test_open_setup_repair_cannot_override_managed_custody_after_a_change(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client: Any,
    offline_panel: tuple[MockConfigEntry, RefreshToken, str, Any],
    change: str,
) -> None:
    """An offline-owner request expires when custody or identity changes."""
    entry, previous, managed, http = offline_panel
    old_access = await _exchange(http, previous.token)
    assert old_access is not None
    restored = await hass_ws_client(hass, old_access)
    refused = await _hello_as(restored, DID, management=False)
    assert refused["error"]["code"] == "panel_user_mismatch"

    owner = await hass_client(old_access)
    status, form = await _start_fix_flow(owner, _issue_id(hass, entry.entry_id))
    assert status == 200
    assert form["step_id"] == "confirm_rebind"
    assert form["description_placeholders"]["user"] == previous.user.name
    grant_id = entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID]

    if change == "installation_changed":
        hass.config_entries.async_update_entry(entry, unique_id=OTHER_DID)
    else:
        managed_access = await _exchange(http, managed)
        assert managed_access is not None
        socket = await hass_ws_client(hass, managed_access)
        assert (await _hello_as(socket, DID, management=False))["success"]
        assert _issue(hass, entry.entry_id) is None
        if change == "request_recreated":
            await socket.close()
            await hass.async_block_till_done()
            refused = await _hello_as(restored, DID, management=False)
            assert refused["error"]["code"] == "panel_user_mismatch"
            assert _issue(hass, entry.entry_id) is not None

    result = await _submit_fix_flow(owner, form["flow_id"])
    assert result["type"] == "abort"
    assert result["reason"] == "binding_installation_changed"
    assert entry.data[CONF_TRANSPORT_USER_ID] != previous.user.id
    assert entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] == grant_id
    assert await _exchange(http, managed) is not None


async def test_readd_proof_is_confined_to_setup(socket_enabled: None) -> None:
    """A recovery retry checks the narrow setup reply and never forwards its proof."""
    proof = str(uuid4())
    header = "X-Panel-Readd-Setup-Proof"
    requests: list[tuple[str, str | None]] = []
    replies = iter(
        [
            None,
            {"complete": 1},
            {"complete": True, "info": {}},
            {"complete": False},
            {"complete": True},
        ]
    )

    async def panel(request: web.Request) -> web.Response:
        requests.append((request.path, request.headers.get(header)))
        if request.path == "/api/v1/setup":
            reply = next(replies)
            if reply is None:
                raise web.HTTPFound("/redirected")
            return web.json_response(reply)
        return web.json_response({})

    app = web.Application()
    app.router.add_get("/{path:.*}", panel)
    async with TestServer(app) as server, ClientSession() as session:
        client = HaPaneldClient(session, PanelAddress("127.0.0.1", server.port))
        with pytest.raises(CannotConnectError):
            await client.async_get_readd_setup_complete(proof)
        for expected in (False, False, False, True):
            assert (await client.async_get_readd_setup_complete(proof)) is expected
        await client.async_get_display()
    assert requests == [("/api/v1/setup", proof)] * 5 + [("/api/v1/display", None)]
