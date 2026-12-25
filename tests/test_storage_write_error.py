"""Core 2027.1 raises a failed Store write; each confirming store keeps its error.

Core PR #195133 makes ``Store.async_save`` raise ``WriteError`` (a
``HomeAssistantError``) where earlier Cores logged it. Panel Assistant's stores
that confirm their writes promise their callers one failure type; this pins
that promise with Core's new behaviour stood in by a raising base save.
"""

from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from custom_components.panel_assistant.const import CONF_LOCAL_ACCOUNT_SETUP_DID, DOMAIN
from custom_components.panel_assistant.failure_store import (
    UpdateReportStorageError,
    _AcknowledgedStore,
)
from custom_components.panel_assistant.local_account import (
    LocalAccounts,
    async_local_accounts,
)
from custom_components.panel_assistant.panel_backup import _BackupIndex
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_documents import service as service
from tests.test_entity_filter_manual_storage import _edit


@pytest.fixture
def core_raises_write_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for Core 2027.1: a direct save that cannot write raises."""

    async def failed(self: Store[Any], data: Any) -> None:
        raise WriteError(f"controlled write failure for {self.key}")

    monkeypatch.setattr(Store, "async_save", failed)


@pytest.mark.usefixtures("core_raises_write_errors")
@pytest.mark.parametrize(
    ("store_class", "expected"),
    [
        (_BackupIndex, OSError),
        (_AcknowledgedStore, UpdateReportStorageError),
    ],
)
async def test_a_failed_write_keeps_the_store_s_own_error(
    hass: HomeAssistant, store_class: type[Store[Any]], expected: type[Exception]
) -> None:
    store = store_class(hass, 1, f"panel_assistant.test_{store_class.__name__}")
    with pytest.raises(expected) as caught:
        await store.async_save({"value": 1})
    assert not isinstance(caught.value, WriteError)
    assert isinstance(caught.value.__cause__, WriteError)


@pytest.mark.parametrize(
    "key", ["panel_assistant.shared_settings", "panel_assistant.voice_stream"]
)
async def test_a_first_start_on_a_full_disk_still_sets_up(
    hass: HomeAssistant, fill_disk: Callable[[str], None], key: str
) -> None:
    fill_disk(key)
    assert await async_setup_component(hass, DOMAIN, {})


@pytest.mark.parametrize(
    "landed", [True, False], ids=["after-rename", "nothing-written"]
)
async def test_a_manual_edit_is_judged_by_what_the_disk_holds(
    hass: HomeAssistant, service: Any, monkeypatch: pytest.MonkeyPatch, landed: bool
) -> None:
    """A raised write may follow the rename: the readback, not the error, decides."""
    original = await service.async_get_document("lovelace")
    key = documents.storage_key("lovelace")
    write = Store.async_save

    async def raising(self: Store[Any], data: Any) -> None:
        if self.key == key and landed:
            await write(self, data)
        if self.key == key:
            raise WriteError("controlled failure after the write")
        await write(self, data)

    with monkeypatch.context() as patch:
        patch.setattr(Store, "async_save", raising)
        try:
            await _edit(service, original)
        except entity_filter_seed_schema.ManualEditError as err:
            outcome = err.code
        else:
            outcome = "accepted"

    live = await service.async_get_document("lovelace")
    disk = await Store[dict[str, Any]](hass, 1, key, read_only=True).async_load()
    assert disk is not None
    assert outcome == ("accepted" if landed else "storage_error")
    assert live == disk
    assert live.get("edit_revision", 0) == (1 if landed else 0)


@pytest.mark.parametrize(
    "landed", [True, False], ids=["after-rename", "nothing-written"]
)
async def test_an_activation_is_judged_by_what_the_disk_holds(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, landed: bool
) -> None:
    """The enrollment journal's readback, not the raised error, decides."""
    owner = await hass.auth.async_create_user(
        "Panel Assistant", group_ids=[GROUP_ID_ADMIN], local_only=True
    )
    bootstrap = await hass.auth.async_create_refresh_token(
        owner, client_id="http://127.0.0.1:8888/"
    )
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_LOCAL_ACCOUNT_SETUP_DID: "did"})
    entry.add_to_hass(hass)
    accounts = await async_local_accounts(hass)
    grant = await accounts.async_prepare(entry.entry_id, bootstrap)
    assert grant is not None
    write = Store.async_save

    async def raising(self: Store[Any], data: Any) -> None:
        if self.key != "panel_assistant.local_account":
            await write(self, data)
            return
        if landed:
            await write(self, data)
        raise WriteError("controlled failure after the write")

    with monkeypatch.context() as patch:
        patch.setattr(Store, "async_save", raising)
        activated = await accounts.async_activate(entry.entry_id, grant.id)

    reloaded = LocalAccounts(hass)
    await reloaded.async_load()
    live, disk = accounts.binding(entry.entry_id), reloaded.binding(entry.entry_id)
    assert live is not None and disk is not None
    assert activated is landed
    assert live.active is disk.active is landed
