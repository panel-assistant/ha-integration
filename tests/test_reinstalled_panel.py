"""A reinstalled panel rejoins its one entry by itself, wherever it now is.

A clean reinstall gives the app a new installation identity. What survives is
the legacy identity the device reports beside it, which the entry recorded
while it accepted the panel's own identity. That link, held by exactly one
entry, is followed: the entry takes the new identity and keeps its entities.
A panel that matches no entry, or several, is not adopted.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import identity
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import HaPaneldClient, PanelHealth
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
)
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .http_fakes import FakeResponse, FakeSession
from .test_local_account_transport import _CLIENT_ID, _exchange, _offered, _open
from .test_local_account_transport import hass_storage as hass_storage
from .test_transport import HEALTH, STATUS, WsClientFactory, _hello, _send

STORED = "panel.local"
MOVED = "192.0.2.9"
OTHER_ADDRESS = "192.0.2.77"
OLD = "a" * 64  # the identity the entry holds, from the app as first installed
NEW = "b" * 64  # the reinstalled app's identity
OTHER = "c" * 64
LINK = "1" * 64  # the device's legacy identity, the same across reinstalls
OTHER_LINK = "2" * 64


def _health(did: str, link: str | None = LINK) -> PanelHealth:
    return replace(HEALTH, discovery_id=did, legacy_discovery_id=link)


class Network:
    """What answers at each address, like a LAN."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {"127.0.0.1": CannotConnectError()}
        self.status_responses: dict[str, FakeResponse] = {}

    async def health(self, client: HaPaneldClient) -> PanelHealth:
        answer = self.answers.get(client.address.host, CannotConnectError())
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
async def network() -> AsyncGenerator[Network]:
    lan = Network()
    get_status = HaPaneldClient.async_get_status

    async def health(client: HaPaneldClient) -> PanelHealth:
        return await lan.health(client)

    async def status(client: HaPaneldClient, **kwargs: Any) -> PanelStatus:
        answer = lan.status_responses.get(client.address.host)
        if answer is None:
            return STATUS
        with patch.object(client, "_session", FakeSession(answer)):
            return await get_status(client, **kwargs)

    with (
        patch.object(HaPaneldClient, "async_get_health", health),
        patch.object(HaPaneldClient, "async_get_status", status),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
        patch(
            "custom_components.panel_assistant.async_get_install_executor",
            AsyncMock(return_value=SimpleNamespace(async_reconcile_entry=AsyncMock())),
        ),
    ):
        yield lan


def _entry(
    hass: HomeAssistant,
    user_id: str,
    did: str = OLD,
    address: str = STORED,
    title: str = "alpha",
    **data: Any,
) -> MockConfigEntry:
    """An installation entry with one native entity, not yet set up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=title,
        unique_id=did,
        data={
            CONF_ADDRESS: address,
            CONF_TRANSPORT_USER_ID: user_id,
            "installation_identity": True,
            **data,
        },
    )
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{did}_wifi",
        config_entry=entry,
        suggested_object_id=f"{title}_wifi",
    )
    return entry


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _load(
    hass: HomeAssistant,
    network: Network,
    user_id: str,
    did: str = OLD,
    address: str = STORED,
    title: str = "alpha",
    link: str | None = LINK,
) -> MockConfigEntry:
    """An entry whose panel has answered as itself, as every entry has."""
    network.answers[address] = _health(did, link)
    entry = _entry(hass, user_id, did, address, title)
    await _set_up(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.coordinator.last_update_success
    return entry


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def _wifi(hass: HomeAssistant, title: str = "alpha") -> str | None:
    found = er.async_get(hass).async_get(f"sensor.{title}_wifi")
    return found.unique_id if found is not None else None


def _address_issue(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    return (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"panel_identity_mismatch_{entry.entry_id}"
        )
        is not None
    )


def _adopted(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    current = hass.config_entries.async_get_entry(entry.entry_id)
    assert current is not None
    return current.unique_id == NEW and _wifi(hass) == f"{NEW}_wifi"


async def _hello_from(
    hass: HomeAssistant, client: Any, did: str = NEW, addresses: list[str] | None = None
) -> dict[str, Any]:
    response = await _send(
        client, _hello(did=did, addresses=addresses if addresses is not None else [])
    )
    await hass.async_block_till_done()
    return response


# --- the panel the owner already has --------------------------------------------


async def test_a_reinstalled_panel_rejoins_its_entry_at_the_same_address(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    network: Network,
) -> None:
    entry = await _load(hass, network, hass_read_only_user.id)
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert _adopted(hass, entry)
    # The same entity, so the same history, under the new identity.
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{NEW}_wifi") == (
        "sensor.alpha_wifi"
    )
    assert entry.data["previous_installation_identity"] == OLD
    assert not _address_issue(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.coordinator.last_update_success
    # The panel's own connection is accepted under the identity it now has.
    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _hello_from(hass, client)
    assert response["success"], response
    assert async_get_sessions(hass).get(entry.entry_id) is not None
    # Settled: a further poll changes nothing.
    data = dict(entry.data)
    await _poll(hass, entry)
    assert entry.unique_id == NEW and dict(entry.data) == data


async def test_same_address_reinstall_withdraws_storage_before_the_new_status(
    hass: HomeAssistant,
    hass_read_only_user: Any,
    network: Network,
) -> None:
    first = 1_795_219_200_000
    later = first + 86_400_000

    def storage_status(measured_at: int, available: int, pressure: str) -> bytes:
        return json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "storage_usage": {
                    "measured_at_ms": measured_at,
                    "available_bytes": available,
                    "total_bytes": 1_000_000_000,
                    "categories": {"apk": 16_000_000},
                },
                "storage_health": {"state": pressure, "checked_at": measured_at},
            }
        ).encode()

    network.status_responses[STORED] = FakeResponse(
        body=storage_status(first, 400_000_000, "warning")
    )
    entry = await _load(hass, network, hass_read_only_user.id)
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_panel_available_storage"
    )
    assert entity_id is not None
    network.status_responses[STORED] = FakeResponse(
        body=storage_status(later, 350_000_000, "warning")
    )
    await _poll(hass, entry)
    old = hass.states.get(entity_id)
    assert old is not None
    assert old.state == "350000000"
    assert old.attributes["owner_action"] == "review_pressure"
    assert old.attributes["available_change_bytes"] == -50_000_000
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["status"]["storage_usage"]["available_bytes"] == 350_000_000
    assert diagnostics["status"]["storage_health"]["state"] == "warning"

    requested = asyncio.Event()
    release_status = asyncio.Event()
    release_reload = asyncio.Event()

    async def replacement_body(_limit: int) -> AsyncIterator[bytes]:
        requested.set()
        await release_status.wait()
        yield storage_status(first, 600_000_000, "healthy")

    reload_entry = hass.config_entries.async_reload

    async def delayed_reload(entry_id: str) -> bool:
        # A reload removes the entity independently of the identity change.
        await release_reload.wait()
        return await reload_entry(entry_id)

    network.answers[STORED] = _health(NEW)
    network.status_responses[STORED] = FakeResponse(
        content=SimpleNamespace(iter_chunked=replacement_body)
    )
    with patch.object(hass.config_entries, "async_reload", delayed_reload):
        refresh = asyncio.create_task(entry.runtime_data.coordinator.async_refresh())
        try:
            await asyncio.wait_for(requested.wait(), timeout=5)
            assert _adopted(hass, entry)
            waiting = hass.states.get(entity_id)
            assert waiting is not None
            assert waiting.state == STATE_UNAVAILABLE
            assert "owner_action" not in waiting.attributes
            assert "last_reported_available_bytes" not in waiting.attributes
            diagnostics = await async_get_config_entry_diagnostics(hass, entry)
            assert diagnostics["storage_usage_history"] is None
            assert diagnostics["status"].get("storage_usage") is None
            assert diagnostics["status"].get("storage_health") is None
        finally:
            release_status.set()
            release_reload.set()
            await refresh
            await hass.async_block_till_done()

    new = hass.states.get(entity_id)
    assert new is not None
    assert new.state == "600000000"
    assert new.attributes["current_report"] is True
    assert "owner_action" not in new.attributes
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    history = diagnostics["storage_usage_history"]
    assert history["current_report"] is True
    assert history["baseline"] == history["latest"]
    assert history["baseline"]["measured_at_ms"] == first
    assert history["baseline"]["available_bytes"] == 600_000_000
    assert history["changes_bytes"] == {}


async def test_a_reinstalled_panel_that_also_moved_rejoins_from_its_hello(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    network: Network,
) -> None:
    """The stored address is silent; only the panel's hello says where it went."""
    entry = await _load(hass, network, hass_read_only_user.id)
    network.answers[STORED] = CannotConnectError()
    network.answers[MOVED] = _health(NEW)
    await _poll(hass, entry)
    assert not entry.runtime_data.coordinator.available

    client = await hass_ws_client(hass, hass_read_only_access_token)
    first = await _hello_from(hass, client, addresses=[MOVED])

    assert first["error"]["code"] == "unknown_panel"
    assert _adopted(hass, entry)
    assert entry.data[CONF_ADDRESS] == MOVED
    assert not _address_issue(hass, entry)
    # Its next hello, a few seconds later, opens the session.
    second = await _hello_from(hass, client, addresses=[MOVED])
    assert second["success"], second
    assert entry.runtime_data.coordinator.available


@pytest.mark.parametrize("moved", [False, True], ids=["same-address", "moved"])
async def test_managed_reconnect_rechecks_its_installation_after_address_mismatch(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_client_no_auth: Any,
    hass_owner_user: User,
    network: Network,
    moved: bool,
) -> None:
    assert await async_setup_component(hass, "auth", {})
    setup = await hass.auth.async_create_refresh_token(hass_owner_user, _CLIENT_ID)
    network.answers[STORED] = _health(OLD)
    entry = _entry(
        hass,
        setup.user.id,
        **{CONF_LOCAL_ACCOUNT_SETUP_DID: OLD},
    )
    await _set_up(hass, entry)
    await _load(hass, network, setup.user.id, OTHER, OTHER_ADDRESS, "beta", OTHER_LINK)
    http = await hass_client_no_auth()
    setup_access = await _exchange(http, setup.token)
    assert setup_access is not None
    old = await hass_ws_client(hass, setup_access)
    offer, _ = await _offered(old, setup, OLD)
    backed_up = _open(offer, setup.token)
    await old.close()
    access = await _exchange(http, backed_up["refresh_token"])
    assert access is not None
    managed = await hass_ws_client(hass, access)
    assert (await _hello_from(hass, managed, OLD))["success"]
    assert entry.data[CONF_TRANSPORT_USER_ID] == backed_up["user_id"]
    grant_id = entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID]
    await managed.close()

    # The old endpoint now answers as an installation with the same factory link.
    network.answers[STORED] = _health(NEW)
    network.answers[MOVED] = _health(NEW)
    await _poll(hass, entry)
    assert not entry.runtime_data.coordinator.last_update_success
    assert entry.unique_id == OLD
    assert entry.data[CONF_ADDRESS] == STORED

    restored_setup = await hass_ws_client(hass, setup_access)
    response = await _hello_from(hass, restored_setup, OLD, addresses=[MOVED])
    assert response["error"]["code"] == "unknown_panel"

    original = await hass_ws_client(hass, access)
    wrong_health = await _hello_from(hass, original, OLD, addresses=[MOVED])
    assert wrong_health["error"]["code"] == "unknown_panel"
    assert entry.data[CONF_ADDRESS] == STORED

    # The exact grant can reconnect as the existing installation when health
    # proves that DID on the old route or an address supplied by this hello.
    recovered_address = MOVED if moved else STORED
    network.answers[recovered_address] = _health(OLD)
    accepted = await _hello_from(hass, original, OLD, addresses=[MOVED])
    assert accepted["success"], accepted
    assert accepted["result"]["connection"]["user_id"] == backed_up["user_id"]
    assert entry.unique_id == OLD
    assert entry.data[CONF_ADDRESS] == recovered_address
    assert _wifi(hass) == f"{OLD}_wifi"
    another_entry = await hass_ws_client(hass, access)
    rejected = await _hello_from(hass, another_entry, OTHER)
    assert rejected["error"]["code"] == "panel_user_mismatch"
    assert entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID] == grant_id
    assert await _exchange(http, setup.token) is not None


async def test_a_reinstalled_panel_is_adopted_when_its_entry_sets_up(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """Home Assistant restarted while the panel was being reinstalled."""
    entry = await _load(hass, network, hass_read_only_user.id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    network.answers[STORED] = _health(NEW)

    await _set_up(hass, entry)

    assert _adopted(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert not _address_issue(hass, entry)


async def test_a_panel_that_moved_apps_before_rejoins_without_adb(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """Most entries hold the device's link as the identity they replaced when
    their panel moved to the new app. A reinstall of one looks like that move
    too, and is followed on the recorded link, with no ADB proof to wait for."""
    network.answers[STORED] = replace(_health(OLD), package=PACKAGE_ID)
    entry = _entry(hass, hass_read_only_user.id, previous_installation_identity=LINK)
    await _set_up(hass, entry)
    network.answers[STORED] = replace(_health(NEW), package=PACKAGE_ID)

    await _poll(hass, entry)

    assert _adopted(hass, entry)
    assert entry.runtime_data.coordinator.last_update_success


# --- what is never adopted ------------------------------------------------------


async def test_a_different_device_at_the_address_is_not_adopted(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    entry = await _load(hass, network, hass_read_only_user.id)
    network.answers[STORED] = _health(NEW, OTHER_LINK)

    await _poll(hass, entry)

    assert entry.unique_id == OLD and _wifi(hass) == f"{OLD}_wifi"
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"panel_identity_mismatch_{entry.entry_id}"
    )
    assert issue is not None and issue.translation_key == "panel_identity_mismatch"
    assert not entry.runtime_data.coordinator.last_update_success


async def test_a_panel_whose_entry_never_learned_its_link_is_not_adopted(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """The app reported no legacy identity, so nothing links a reinstall to it."""
    entry = await _load(hass, network, hass_read_only_user.id, link=None)
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert entry.unique_id == OLD and _wifi(hass) == f"{OLD}_wifi"
    assert _address_issue(hass, entry)


async def test_a_link_two_entries_hold_is_not_followed(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """Two working panels made from one factory image share the link, so
    neither entry may take a third panel on it. Both keep it, rather than
    taking it from each other on every poll."""
    entry = await _load(hass, network, hass_read_only_user.id)
    beta = await _load(
        hass, network, hass_read_only_user.id, OTHER, OTHER_ADDRESS, title="beta"
    )
    saved = (dict(entry.data), dict(beta.data))
    for polled in (entry, beta, entry):
        await _poll(hass, polled)
        assert (dict(entry.data), dict(beta.data)) == saved
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert entry.unique_id == OLD and _wifi(hass) == f"{OLD}_wifi"
    assert _wifi(hass, "beta") == f"{OTHER}_wifi"
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"panel_identity_mismatch_{entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_key == "panel_link_shared"
    assert issue.translation_placeholders is not None
    # The other panel is named as Home Assistant names its device.
    beta_device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, beta.entry_id), beta.entry_id
    )
    assert beta_device is not None
    assert issue.translation_placeholders["others"] == beta_device.name

    await _poll(hass, entry)

    assert entry.unique_id == OLD
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"panel_identity_mismatch_{entry.entry_id}"
        )
        == issue
    )


async def test_removing_the_entry_that_shares_the_link_lets_the_panel_rejoin(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """What the shared-link Repair advises works: once the entry not in use
    is deleted, the reinstalled panel rejoins its entry on the next poll."""
    entry = await _load(hass, network, hass_read_only_user.id)
    beta = await _load(
        hass, network, hass_read_only_user.id, OTHER, OTHER_ADDRESS, title="beta"
    )
    network.answers[STORED] = _health(NEW)
    await _poll(hass, entry)
    assert _address_issue(hass, entry)

    await hass.config_entries.async_remove(beta.entry_id)
    await _poll(hass, entry)

    assert _adopted(hass, entry)
    assert not _address_issue(hass, entry)


async def test_an_entry_left_behind_by_a_re_add_does_not_block_the_next_reinstall(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """The panel was reinstalled and added again by hand, leaving its old entry
    behind. Its next reinstall still rejoins the entry that is in use."""
    stale = await _load(hass, network, hass_read_only_user.id, OTHER, title="beta")
    network.answers[STORED] = _health(OLD)  # reinstalled, then added again
    entry = await _load(hass, network, hass_read_only_user.id)
    await _poll(hass, stale)
    await _poll(hass, entry)
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert _adopted(hass, entry)
    assert _wifi(hass, "beta") == f"{OTHER}_wifi"


async def test_an_identity_another_entry_owns_is_not_adopted(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    """The owner re-added the panel by hand before Panel Assistant caught up."""
    entry = await _load(hass, network, hass_read_only_user.id)
    await _load(
        hass, network, hass_read_only_user.id, NEW, OTHER_ADDRESS, "beta", link=None
    )
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert entry.unique_id == OLD and _wifi(hass) == f"{OLD}_wifi"
    assert _wifi(hass, "beta") == f"{NEW}_wifi"


async def test_a_moved_panel_whose_identity_another_entry_owns_moves_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    network: Network,
) -> None:
    """An entry not loaded still owns its identity, so the address stays."""
    entry = await _load(hass, network, hass_read_only_user.id)
    owner = _entry(hass, hass_read_only_user.id, NEW, OTHER_ADDRESS, "beta")
    await hass.config_entries.async_set_disabled_by(
        owner.entry_id, ConfigEntryDisabler.USER
    )
    network.answers[STORED] = CannotConnectError()
    network.answers[MOVED] = _health(NEW)
    await _poll(hass, entry)

    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _hello_from(hass, client, addresses=[MOVED])

    assert response["error"]["code"] == "unknown_panel"
    assert entry.unique_id == OLD and entry.data[CONF_ADDRESS] == STORED


async def test_an_unknown_hello_from_another_account_moves_nothing(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_access_token: str,
    network: Network,
) -> None:
    """Only the account bound to an entry is heard about where its panel went."""
    entry = await _load(hass, network, hass_read_only_user.id)
    network.answers[STORED] = CannotConnectError()
    network.answers[MOVED] = _health(NEW)
    await _poll(hass, entry)

    client = await hass_ws_client(hass, hass_access_token)
    response = await _hello_from(hass, client, addresses=[MOVED])

    assert response["error"]["code"] == "unknown_panel"
    assert entry.unique_id == OLD and entry.data[CONF_ADDRESS] == STORED


# --- interruption points --------------------------------------------------------


async def test_a_panel_busy_with_an_update_is_adopted_on_the_next_poll(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    entry = await _load(hass, network, hass_read_only_user.id)
    network.answers[STORED] = _health(NEW)
    assert claim_panel_operation(hass, entry.entry_id)

    await _poll(hass, entry)

    assert entry.unique_id == OLD and not _address_issue(hass, entry)
    release_panel_operation(hass, entry.entry_id)
    await _poll(hass, entry)
    assert _adopted(hass, entry)


@pytest.mark.parametrize("saved", ["registry", "entry"])
async def test_a_restart_mid_adoption_finishes_it_whichever_save_landed(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network, saved: str
) -> None:
    """The registry and the entry save separately; a stop between the two
    leaves one behind. The panel has moved too, so setup cannot read it."""
    if saved == "registry":
        # The entities were rekeyed, the entry still names the old identity.
        entry = _entry(hass, hass_read_only_user.id, OLD, legacy_did=LINK)
        er.async_get(hass).async_update_entity(
            "sensor.alpha_wifi", new_unique_id=f"{NEW}_wifi"
        )
    else:
        entry = _entry(
            hass,
            hass_read_only_user.id,
            OLD,
            legacy_did=LINK,
        )
        hass.config_entries.async_update_entry(
            entry,
            unique_id=NEW,
            data={**entry.data, "previous_installation_identity": OLD},
        )

    await _set_up(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _adopted(hass, entry)


async def test_an_identity_another_entry_holds_is_never_adopted(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """Adoption rekeys an entry only to an identity no other entry holds.

    The other entry has no entities yet, so nothing in the registry collides:
    only the entry's own claim on the identity stops the rekey.
    """
    entry = _entry(hass, hass_read_only_user.id)
    MockConfigEntry(domain=DOMAIN, title="beta", unique_id=NEW).add_to_hass(hass)

    assert not identity.adopt_moved_identity(hass, entry, NEW, reload=False)

    assert entry.unique_id == OLD
    assert _wifi(hass) == f"{OLD}_wifi"


def _removal_issue(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    return (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"remove_from_panel_{entry.entry_id}"
        )
        is not None
    )


async def test_a_reinstall_withdraws_an_unsubmitted_removal_request(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    from homeassistant.components import persistent_notification

    from custom_components.panel_assistant.issue_ids import removal_notification_id
    from custom_components.panel_assistant.repairs_removal import async_request_removal

    entry = await _load(hass, network, hass_read_only_user.id)
    await async_request_removal(hass, entry)
    assert _removal_issue(hass, entry)
    network.answers[STORED] = _health(NEW)

    await _poll(hass, entry)

    assert _adopted(hass, entry)
    assert not _removal_issue(hass, entry)
    notices = persistent_notification._async_get_or_create_notifications(hass)
    assert removal_notification_id(entry.entry_id) not in notices


async def test_a_removal_request_stays_while_an_operation_holds_the_panel(
    hass: HomeAssistant, hass_read_only_user: Any, network: Network
) -> None:
    from custom_components.panel_assistant.repairs_removal import (
        async_request_removal,
    )

    entry = await _load(hass, network, hass_read_only_user.id)
    await async_request_removal(hass, entry)
    network.answers[STORED] = _health(NEW)
    assert claim_panel_operation(hass, entry.entry_id)
    try:
        await _poll(hass, entry)
    finally:
        release_panel_operation(hass, entry.entry_id)

    assert entry.unique_id == OLD
    assert _removal_issue(hass, entry)
