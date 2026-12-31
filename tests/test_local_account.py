"""Managed grants use real Core auth and verified filesystem storage."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant import config_entries
from homeassistant.auth import auth_manager_from_config
from homeassistant.auth.auth_store import AuthStore
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import local_account
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.local_account import (
    LocalAccounts,
    async_local_accounts,
)
from custom_components.panel_assistant.runtime import get_local_accounts

_CLIENT_ID = "http://127.0.0.1:8888/"
_STORAGE_KEY = "panel_assistant.local_account"


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use Core's real stores under this test's temporary config directory."""
    return {}


@pytest.fixture(autouse=True)
def _core_saves_soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Core saves sign-ins and entries 0.1 s after a change here, instead of 1 s."""
    monkeypatch.setattr(AuthStore._async_schedule_save, "__defaults__", (0.1,))
    monkeypatch.setattr(config_entries, "SAVE_DELAY", 0.1)


def _fresh_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_LOCAL_ACCOUNT_SETUP_DID: "did"})
    entry.add_to_hass(hass)
    return entry


async def test_shared_user_and_entry_credentials_survive_store_reload(
    hass: HomeAssistant,
) -> None:
    owner = await hass.auth.async_create_user(
        "Panel Assistant", group_ids=[GROUP_ID_ADMIN], local_only=True
    )
    bootstrap = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    other_bootstrap = await hass.auth.async_create_refresh_token(
        owner, client_id=_CLIENT_ID
    )

    entry = _fresh_entry(hass)
    other_entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    assert get_local_accounts(hass) is accounts
    first, retry = await asyncio.gather(
        accounts.async_prepare(entry.entry_id, bootstrap),
        accounts.async_prepare(entry.entry_id, bootstrap),
    )
    other = await accounts.async_prepare(other_entry.entry_id, other_bootstrap)
    assert first is not None and first is retry and other is not None
    assert accounts.manages_user(first.user.id)
    assert not accounts.manages_user(owner.id)
    assert first.user is other.user and first.id != other.id
    assert first.user.name == owner.name and first.user.local_only
    assert not first.user.is_owner and not first.user.is_admin
    assert not await accounts.async_activate(entry.entry_id, other.id)
    assert await accounts.async_activate(entry.entry_id, first.id)
    assert not await accounts.async_discard(entry.entry_id, refresh_id=first.id)
    assert await accounts.async_discard(other_entry.entry_id, refresh_id=other.id)

    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    binding = reloaded.binding(entry.entry_id)
    assert binding is not None and binding.active
    assert (binding.previous_user_id, binding.previous_refresh_id) == (
        owner.id,
        bootstrap.id,
    )
    assert (binding.user_id, binding.refresh_id) == (first.user.id, first.id)
    assert reloaded.binding(other_entry.entry_id) is None
    assert hass.auth.async_get_refresh_token(other.id) is None
    assert hass.auth.async_get_refresh_token(other_bootstrap.id) is other_bootstrap

    assert await reloaded.async_discard(entry.entry_id)
    assert hass.auth.async_get_refresh_token(first.id) is None
    assert await hass.auth.async_get_user(first.user.id) is first.user
    assert hass.auth.async_get_refresh_token(bootstrap.id) is bootstrap


@pytest.mark.parametrize("delete_user", [False, True])
async def test_failed_pa_write_never_admits_and_grant_is_reused_on_retry(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    delete_user: bool,
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    bootstrap = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    write = Store._async_write_data

    async def refuse_recording_grant(store: Store[dict[str, Any]], data: dict) -> None:
        if store.key == _STORAGE_KEY and any(
            row["refresh_id"] for row in data["data"]["bindings"].values()
        ):
            raise WriteError("Synthetic binding write failure")
        await write(store, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_recording_grant)
        assert await accounts.async_prepare(entry.entry_id, bootstrap) is None
        assert accounts.binding(entry.entry_id) is None
        if delete_user:
            # The first grant exists in Core but its ID never reached the journal.
            [deleted] = [
                u
                for u in await hass.auth.async_get_users()
                if accounts.manages_user(u.id)
            ]
            await hass.auth.async_remove_user(deleted)
            assert await accounts.async_prepare(entry.entry_id, bootstrap) is None
            assert accounts.binding(entry.entry_id) is None

    [managed] = [
        u for u in await hass.auth.async_get_users() if accounts.manages_user(u.id)
    ]
    [issued] = managed.refresh_tokens.values()
    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    candidate = await reloaded.async_prepare(entry.entry_id, bootstrap)
    assert candidate is not None and reloaded.binding(entry.entry_id) is not None
    assert list(candidate.user.refresh_tokens) == [candidate.id]
    assert candidate is issued
    assert hass.auth.async_get_refresh_token(bootstrap.id) is bootstrap


async def test_failed_core_write_never_returns_the_runtime_grant(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    bootstrap = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    accounts = await async_local_accounts(hass)
    baseline = await accounts.async_prepare("known", bootstrap)
    assert baseline is not None
    write = Store._async_write_data
    candidate_write_attempted = False

    async def refuse_core_write(store: Store[dict[str, Any]], data: dict) -> None:
        nonlocal candidate_write_attempted
        if store.key == "auth":
            candidate_write_attempted = True
            raise WriteError("Synthetic auth write failure")
        await write(store, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_core_write)
        fault.setattr(local_account, "_AUTH_TIMEOUT", 1.5)
        refused = await accounts.async_prepare("panel", bootstrap) is None
        assert refused
        assert candidate_write_attempted
        assert accounts.binding("panel") is None
        assert hass.auth.async_get_refresh_token(bootstrap.id) is bootstrap

    candidate = await accounts.async_prepare("panel", bootstrap)
    assert candidate is not None
    assert set(candidate.user.refresh_tokens) == {baseline.id, candidate.id}


@pytest.mark.parametrize(
    "fault_status",
    [pytest.param("discarding", id="record"), pytest.param(None, id="forget")],
)
async def test_replacing_pending_offer_waits_for_durable_retirement(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, fault_status: str | None
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    previous = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    current = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    outsider = await hass.auth.async_create_user("Other", group_ids=[GROUP_ID_ADMIN])
    outsider_grant = await hass.auth.async_create_refresh_token(
        outsider, client_id=_CLIENT_ID
    )
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    stale = await accounts.async_prepare(entry.entry_id, previous)
    assert stale is not None
    assert await accounts.async_prepare(entry.entry_id, outsider_grant) is None
    assert hass.auth.async_get_refresh_token(stale.id) is stale
    write = Store._async_write_data
    faults: list[str | None] = []

    async def fail_retirement(store: Store[dict[str, Any]], data: dict) -> None:
        if store.key == _STORAGE_KEY:
            row = data["data"]["bindings"].get(entry.entry_id)
            status = row["status"] if row is not None else None
            if status == fault_status:
                faults.append(status)
                raise WriteError("Synthetic enrollment retirement write failure")
        await write(store, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", fail_retirement)
        assert await accounts.async_prepare(entry.entry_id, current) is None
        assert faults == [fault_status]
        if fault_status == "discarding":
            assert list(stale.user.refresh_tokens) == [stale.id]
        else:
            assert not stale.user.refresh_tokens
            assert not await accounts.async_activate(entry.entry_id, stale.id)

    resumed = LocalAccounts(hass)
    await resumed.async_load()
    replacement = await resumed.async_prepare(entry.entry_id, current)
    assert replacement is not None and replacement.id != stale.id
    assert replacement.user is stale.user
    assert list(replacement.user.refresh_tokens) == [replacement.id]
    assert not await resumed.async_activate(entry.entry_id, stale.id)
    assert await resumed.async_activate(entry.entry_id, replacement.id)
    assert hass.auth.async_get_refresh_token(previous.id) is previous
    assert hass.auth.async_get_refresh_token(current.id) is current
    assert hass.auth.async_get_refresh_token(outsider_grant.id) is outsider_grant


async def test_same_setup_grant_replaces_vanished_pending_offer_after_reload(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    setup = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    entry = _fresh_entry(hass)
    sibling_entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    pending = await accounts.async_prepare(entry.entry_id, setup)
    sibling = await accounts.async_prepare(sibling_entry.entry_id, setup)
    assert pending is not None and sibling is not None
    assert await accounts.async_activate(sibling_entry.entry_id, sibling.id)
    written = asyncio.Event()
    write = Store._async_write_data

    async def observe_removal(store: Store[dict[str, Any]], data: dict) -> None:
        await write(store, data)
        if store.key == "auth" and all(
            row["id"] != pending.id for row in data["data"]["refresh_tokens"]
        ):
            written.set()

    with monkeypatch.context() as storage:
        storage.setattr(Store, "_async_write_data", observe_removal)
        hass.auth.async_remove_refresh_token(pending)
        await asyncio.wait_for(written.wait(), timeout=4)

    hass.auth = await auth_manager_from_config(hass, [], [])
    setup = hass.auth.async_get_refresh_token(setup.id)
    assert setup is not None
    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    replacement = await reloaded.async_prepare(entry.entry_id, setup)
    assert replacement is not None and replacement.id != pending.id
    assert replacement.user.id == pending.user.id == sibling.user.id
    assert set(replacement.user.refresh_tokens) == {replacement.id, sibling.id}
    assert not await reloaded.async_activate(entry.entry_id, pending.id)
    assert await reloaded.async_activate(entry.entry_id, replacement.id)
    assert await reloaded.async_activate(sibling_entry.entry_id, sibling.id)
    assert hass.auth.async_get_refresh_token(setup.id) is setup


async def test_failed_creation_intent_write_leaves_core_users_untouched(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    setup = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    known = {user.id for user in await hass.auth.async_get_users()}
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    write = Store._async_write_data

    async def refuse_recording_intent(store: Store[dict[str, Any]], data: dict) -> None:
        if store.key == _STORAGE_KEY:
            raise WriteError("Synthetic account intent write failure")
        await write(store, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_recording_intent)
        assert await accounts.async_prepare(entry.entry_id, setup) is None
        assert {user.id for user in await hass.auth.async_get_users()} == known
        assert hass.auth.async_get_refresh_token(setup.id) is setup

    candidate = await accounts.async_prepare(entry.entry_id, setup)
    assert candidate is not None
    assert {user.id for user in await hass.auth.async_get_users()} == known | {
        candidate.user.id
    }


async def test_user_creation_recovers_after_failed_ownership_write_and_reload(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    setup = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    lookalike = await hass.auth.async_create_user(
        "Panel Assistant", group_ids=[GROUP_ID_USER], local_only=True
    )
    known = {user.id for user in await hass.auth.async_get_users()}
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    write = Store._async_write_data
    written = asyncio.Event()

    async def refuse_recording_ownership(
        store: Store[dict[str, Any]], data: dict
    ) -> None:
        if store.key == _STORAGE_KEY and data["data"]["user_id"] is not None:
            raise WriteError("Synthetic account ownership write failure")
        await write(store, data)
        if store.key == "auth" and any(
            row["id"] not in known for row in data["data"]["users"]
        ):
            written.set()

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_recording_ownership)
        assert await accounts.async_prepare(entry.entry_id, setup) is None
        assert accounts.binding(entry.entry_id) is None
        await asyncio.wait_for(written.wait(), timeout=4)

    hass.auth = await auth_manager_from_config(hass, [], [])
    [created] = [
        user for user in await hass.auth.async_get_users() if user.id not in known
    ]
    assert not created.refresh_tokens
    setup = hass.auth.async_get_refresh_token(setup.id)
    assert setup is not None
    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    candidate = await reloaded.async_prepare(entry.entry_id, setup)
    assert candidate is not None and candidate.user is created
    assert candidate.user.name == "Panel Assistant"
    assert reloaded.manages_user(created.id)
    assert not reloaded.manages_user(lookalike.id)
    assert {user.id for user in await hass.auth.async_get_users()} == known | {
        created.id
    }

    auth = await auth_manager_from_config(hass, [], [])
    durable = auth.async_get_refresh_token(candidate.id)
    assert durable is not None and durable.user.id == created.id
    assert durable.user.name == "Panel Assistant"
    assert auth.async_get_refresh_token(setup.id) is not None


async def test_interrupted_discard_finishes_on_load(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    bootstrap = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    candidate = await accounts.async_prepare(entry.entry_id, bootstrap)
    assert candidate is not None
    write = Store._async_write_data

    async def refuse_forgetting_removal(
        store: Store[dict[str, Any]], data: dict
    ) -> None:
        if store.key == _STORAGE_KEY and not data["data"]["bindings"]:
            raise WriteError("Synthetic cleanup write failure")
        await write(store, data)

    with monkeypatch.context() as fault:
        fault.setattr(Store, "_async_write_data", refuse_forgetting_removal)
        assert not await accounts.async_discard(entry.entry_id)
        assert accounts.binding(entry.entry_id) is None
        assert hass.auth.async_get_refresh_token(candidate.id) is None

    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    await hass.async_block_till_done(wait_background_tasks=True)
    path = Path(hass.config.path(".storage", _STORAGE_KEY))
    stored = json.loads(await hass.async_add_executor_job(path.read_text))
    assert stored["data"]["bindings"] == {}

    replacement = await reloaded.async_prepare(entry.entry_id, bootstrap)
    assert replacement is not None and replacement.id != candidate.id
    assert replacement.user is candidate.user
    assert list(replacement.user.refresh_tokens) == [replacement.id]


@pytest.mark.parametrize("active", [False, True])
async def test_detached_entry_revokes_only_its_managed_grant_on_reload(
    hass: HomeAssistant, active: bool
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    bootstrap = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    candidate = await accounts.async_prepare(entry.entry_id, bootstrap)
    assert candidate is not None
    if active:
        assert await accounts.async_activate(entry.entry_id, candidate.id)
    # Persist the owner's manual rebind, then simulate interruption before cleanup.
    hass.config_entries.async_update_entry(entry, data={})
    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert reloaded.binding(entry.entry_id) is None
    assert hass.auth.async_get_refresh_token(candidate.id) is None
    assert hass.auth.async_get_refresh_token(bootstrap.id) is bootstrap


async def test_deleted_user_does_not_block_a_fresh_panel_after_reload(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    setup = await hass.auth.async_create_refresh_token(owner, client_id=_CLIENT_ID)
    entry = _fresh_entry(hass)
    accounts = await async_local_accounts(hass)
    first = await accounts.async_prepare(entry.entry_id, setup)
    assert first is not None
    assert await accounts.async_activate(entry.entry_id, first.id)
    await hass.auth.async_remove_user(first.user)

    monkeypatch.setattr(local_account, "_MAX_BINDINGS", 1)
    # Activation was journaled just before the entry write was interrupted.
    await accounts.async_reconcile_deleted_user()
    assert entry.data[CONF_TRANSPORT_USER_ID] == first.user.id
    assert entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] == first.id
    assert CONF_LOCAL_ACCOUNT_SETUP_DID not in entry.data

    fresh = _fresh_entry(hass)
    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    replacement = await reloaded.async_prepare(fresh.entry_id, setup)
    assert replacement is not None and replacement.user.id != first.user.id
    assert await reloaded.async_activate(fresh.entry_id, replacement.id)
    assert await reloaded.async_discard(entry.entry_id)
    assert hass.auth.async_get_refresh_token(replacement.id) is replacement
    assert hass.auth.async_get_refresh_token(setup.id) is setup
