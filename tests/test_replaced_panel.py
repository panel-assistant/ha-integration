"""A panel takes the place of another one, listed or deleted, and gives it back."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from itertools import chain, combinations
from pathlib import Path
from shutil import rmtree
from typing import Any
from zipfile import ZipFile

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import (
    SOURCE_ZEROCONF,
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import replacement
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.config_flow import HaPaneldConfigFlow
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DEVICE_SETUP_ADOPT,
    DOMAIN,
)
from custom_components.panel_assistant.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.panel_assistant.panel_backup import (
    STORE_KEY as BACKUPS_STORAGE_KEY,
)
from custom_components.panel_assistant.panel_backup import (
    async_store_panel_backup,
)
from custom_components.panel_assistant.panel_names import panel_display_name
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    panel_operation_active,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.removed_panels import (
    REMOVED_PANELS_STORAGE_KEY,
    async_load_removed_panels,
)
from custom_components.panel_assistant.repairs_permission import permission_issue_id
from custom_components.panel_assistant.replacement import (
    ReplaceRefusedError,
    async_replace,
)
from custom_components.panel_assistant.runtime import (
    async_get_panel_backups,
    async_get_profile_library,
)
from custom_components.panel_assistant.status import PanelDevice, PanelStatus

from .config_flow_helpers import _zeroconf_info
from .replaced_panel_helpers import (
    BROKEN,
    DEVICES,
    ENTITIES,
    ENTRIES,
    EXTRA,
    FRESH,
    HAD_MORE,
    LOST,
    SIGN_INS,
    SMALLER,
    THIRD,
    CoreFile,
    Home,
    Panel,
    Place,
    added_data,
    changes,
    ignored,
    later,
    less,
    until,
)
from .test_local_account_transport import hass_storage as hass_storage
from .test_reinstalled_panel import Network
from .test_reinstalled_panel import network as network
from .test_transport import WsClientFactory
from .test_transport import forced_socket_cleanup as forced_socket_cleanup

pytestmark = pytest.mark.usefixtures("hass_storage", "forced_socket_cleanup")

FOURTH = replace(FRESH, did="d" * 64, address="192.0.2.44")

LISTED_OR_DELETED = pytest.mark.parametrize(
    "deleted", [False, True], ids=["listed", "deleted"]
)
REPLACE_OR_UNDO = pytest.mark.parametrize(
    "undo", [False, True], ids=["replace", "undo"]
)
SIGN_IN = pytest.mark.parametrize("managed", [False, True], ids=["ordinary", "managed"])


@pytest.fixture
def expected_lingering_timers() -> bool:
    """Core's own ten-second saves are still due when a test ends."""
    return True


@pytest.fixture
async def home(
    hass: HomeAssistant,
    tmp_path: Path,
    network: Network,
    hass_ws_client: WsClientFactory,
    aiohttp_client: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[Home]:
    """A household, with the waits for Core's entry file cut short."""
    monkeypatch.setattr(config_entries, "SAVE_DELAY", 0.02)
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLL", 0.01)
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLLS", 1500)
    monkeypatch.setattr(replacement, "_SAVE_POLL", 0.02)
    monkeypatch.setattr(replacement, "_DISK_RETRY", 0.02)
    household = Home(tmp_path, network, hass_ws_client, aiohttp_client)
    await household.start()
    yield household
    await household.stop()


async def _broken(
    home: Home, *, deleted: bool = False, managed: bool = False
) -> tuple[str, Place, str | None]:
    """A panel its owner made their own, then broken and perhaps deleted.

    Long before, it lost a control it once had.
    """
    entry_id, grant = await home.add(HAD_MORE, managed)
    assert await home.call(BROKEN, grant) == "accepted"
    home.customise(entry_id)
    await home.hass.async_block_till_done()
    place = home.place(entry_id)
    home.switch_off(BROKEN)
    await home.poll(entry_id)
    if deleted:
        await home.remove(entry_id)
    return entry_id, place, grant


async def _loaded(home: Home, entry_id: str) -> None:
    """The entry loads, at Core's own next try if this one failed."""
    await until(
        lambda: home.entry(entry_id).state is ConfigEntryState.LOADED, "the entry loads"
    )
    await home.hass.async_block_till_done()


# --- the whole place ----------------------------------------------------------


@LISTED_OR_DELETED
@SIGN_IN
async def test_the_new_panel_has_everything_the_owner_chose(
    home: Home, deleted: bool, managed: bool
) -> None:
    """Entities, device, options, title and notify action are the same ones."""
    entry_id, was, old_grant = await _broken(home, deleted=deleted, managed=managed)

    await home.give(entry_id, FRESH, managed)
    await home.sign_in(FRESH, managed)

    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    if old_grant is not None:
        assert await home.access(old_grant) is None


@LISTED_OR_DELETED
@SIGN_IN
async def test_undo_gives_the_old_panel_its_place_back(
    home: Home, deleted: bool, managed: bool
) -> None:
    """It is listed and offline with all it had; the new panel is a stranger."""
    entry_id, was, old_grant = await _broken(home, deleted=deleted, managed=managed)
    await home.give(entry_id, SMALLER, managed)
    grant = await home.sign_in(SMALLER, managed)
    assert home.place(entry_id) != was
    await home.saved(entry_id)

    await home.undo(entry_id)

    entry = home.entry(entry_id)
    assert changes(was, home.place(entry_id)) == {}
    assert entry.state is ConfigEntryState.LOADED
    assert not entry.runtime_data.coordinator.last_update_success
    assert (entry.unique_id, entry.data[CONF_ADDRESS]) == (BROKEN.did, BROKEN.address)
    assert not await home.offers_undo(entry_id)

    if grant is not None:
        assert await home.access(grant) is None
    assert await home.call(SMALLER) == "unknown_panel"
    again, _ = await home.add(SMALLER, managed)
    assert again != entry_id

    # The old panel works after all. Its managed sign-in went with the
    # replacement, so it signs in once more, as an ordinary panel.
    if old_grant is not None:
        assert await home.access(old_grant) is None
    home.switch_on(BROKEN)
    assert await home.call(BROKEN) == "accepted"
    assert changes(was, home.place(entry_id)) == {}


async def test_undo_is_offered_for_thirty_days(home: Home) -> None:
    """Only after a replacement, and no longer than Core remembers what it needs."""
    entry_id, _, _ = await _broken(home)
    assert not await home.offers_undo(entry_id)
    await home.give(entry_id, FRESH)

    with later(timedelta(days=29)):
        assert await home.offers_undo(entry_id)
    with later(timedelta(days=31)):
        assert not await home.offers_undo(entry_id)


@LISTED_OR_DELETED
async def test_controls_a_panel_lacks_return_on_a_later_one(
    home: Home, deleted: bool
) -> None:
    """With their settings; what the first panel had already lost stays lost."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    if not deleted:
        # With this choice on, Core 2026.8 switches off any entity that returns,
        # whether or not a panel was replaced.
        home.hass.config_entries.async_update_entry(
            home.entry(entry_id), pref_disable_new_entities=False
        )
    await home.give(entry_id, SMALLER)
    await home.sign_in(SMALLER, managed=False)
    await home.saved(entry_id)
    on_the_smaller = home.place(entry_id)
    assert changes(less(was, LOST), less(on_the_smaller, EXTRA)) == {}
    home.switch_off(SMALLER)

    await home.give(entry_id, THIRD)
    await home.sign_in(THIRD, managed=False)
    await home.saved(entry_id)

    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    # One step back is all the entry carries, however often it is handed on.
    assert json.dumps(dict(home.entry(entry_id).data)).count('"entities"') == 1
    await home.undo(entry_id)
    assert changes(on_the_smaller, home.place(entry_id)) == {}
    assert not await home.offers_undo(entry_id)


async def test_an_entity_id_taken_meanwhile_stays_with_its_new_owner(
    home: Home,
) -> None:
    """The returning entity gets a readable id beside it and keeps its settings."""
    entry_id, was, _ = await _broken(home, deleted=True)
    entities = er.async_get(home.hass)
    # The owner's own name for an entity would be in its new id. These have none.
    by_entity, by_state = [
        entity_id for entity_id, row in was["entities"].items() if row["name"] is None
    ][:2]
    domain, name = by_entity.split(".")
    other = entities.async_get_or_create(domain, "demo", "x", suggested_object_id=name)
    assert other.entity_id == by_entity
    home.hass.states.async_set(by_state, "theirs")

    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)

    now = home.place(entry_id, without=EXTRA)["entities"]
    new_ids = {row["id"]: entity_id for entity_id, row in now.items()}
    for entity_id, row in was["entities"].items():
        new_id = new_ids.get(row["id"])
        assert new_id is not None, f"{entity_id} is lost"
        assert now[new_id] == row
        if entity_id in (by_entity, by_state):
            assert new_id != entity_id
            assert not {BROKEN.did, FRESH.did, entry_id.lower()} & set(
                new_id.partition(".")[2].split("_")
            ), new_id
        else:
            assert new_id == entity_id
    holder = entities.async_get(by_entity)
    assert holder is not None and holder.id == other.id
    state = home.hass.states.get(by_state)
    assert state is not None and state.state == "theirs"


async def test_the_old_panels_repairs_go_with_it(home: Home) -> None:
    """Nobody can act on them any more. Another panel's Repair stays."""
    entry_id, _, _ = await _broken(home)
    issues = [permission_issue_id(entry_id), permission_issue_id("another")]
    for issue_id in issues:
        ir.async_create_issue(
            home.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="panel_permissions",
        )

    await home.give(entry_id, FRESH)

    registry = ir.async_get(home.hass)
    assert registry.async_get_issue(DOMAIN, issues[0]) is None
    assert registry.async_get_issue(DOMAIN, issues[1]) is not None


async def test_the_former_panels_own_hardware_profile_stays_behind(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It would drive another model's hardware. One chosen for that model stays."""
    monkeypatch.setattr(replacement, "_SAVE_POLL", 60)
    entry_id, _, _ = await _broken(home)
    library = await _choose_a_profile(home, entry_id)

    await home.give(entry_id, FRESH)

    assert not library.view()["assignments"]
    await _choose_a_profile(home, entry_id)
    await home.hass.config_entries.async_reload(entry_id)  # the change is not saved yet
    assert library.view()["assignments"]


async def test_the_hardware_profile_stays_behind_once_the_disk_allows(
    home: Home, caplog: pytest.LogCaptureFixture
) -> None:
    """The disk refused to forget it while the new panel took the place."""
    entry_id, _, _ = await _broken(home)
    library = await _choose_a_profile(home, entry_id)
    allow = _refuse_writes(library.store.path)
    await home.give(entry_id, FRESH)
    assert await home.call(FRESH) == "accepted"
    assert "Could not prune the replaced panel's profile data" in caplog.text
    assert library.view()["assignments"]

    allow()
    await home.saved(entry_id)

    assert not library.view()["assignments"]


async def _choose_a_profile(home: Home, entry_id: str) -> ProfileLibrary:
    library = async_get_profile_library(home.hass)
    assert library is not None
    now = library.view()
    stock = next(item for item in now["profiles"] if item["source"] == "stock")
    await library.async_assign("panel", entry_id, stock["key"], now["generation"])
    assert library.view()["assignments"]
    return library


async def test_undo_keeps_the_name_a_replacement_has_yet_to_take(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def status(client: HaPaneldClient, **_: Any) -> PanelStatus:
        name = "Kitchen wall" if client.address.host == BROKEN.address else "Factory"
        return PanelStatus(0, 0, panel_assistant_device=PanelDevice(name=name))

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    entry_id, _ = await home.add(BROKEN)
    home.switch_off(BROKEN)
    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)
    await home.saved(entry_id)
    assert panel_display_name(home.hass, home.entry(entry_id)) == "Kitchen wall"
    home.switch_off(FRESH)
    await home.give(entry_id, THIRD)
    await home.sign_in(THIRD, managed=False)
    await home.saved(entry_id)
    home.switch_on(FRESH)
    await home.undo(entry_id)
    await home.poll(entry_id)
    assert panel_display_name(home.hass, home.entry(entry_id)) == "Kitchen wall"


@LISTED_OR_DELETED
async def test_a_panel_nobody_renamed_is_still_called_the_same(
    home: Home, deleted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its name came from the panel itself, and the new one has another."""
    names = {BROKEN.address: "Kitchen wall", FRESH.address: "Factory name"}

    async def status(client: HaPaneldClient, **_: Any) -> PanelStatus:
        name = names.get(client.address.host)
        return PanelStatus(0, 0, panel_assistant_device=PanelDevice(name=name))

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    entry_id, _ = await home.add(BROKEN)

    def shown() -> str:
        return panel_display_name(home.hass, home.entry(entry_id))

    assert shown() == "Kitchen wall"
    home.switch_off(BROKEN)
    if deleted:
        await home.remove(entry_id)
    slow = CoreFile(monkeypatch, DEVICES)
    slow.full = True

    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)
    await home.poll(entry_id)

    assert shown() == "Kitchen wall"
    await home.flush()
    await asyncio.sleep(0.1)  # the change must not end while its name is not saved
    slow.full = False
    await home.start(home.files())
    await _loaded(home, entry_id)
    assert shown() == "Kitchen wall"
    await home.saved(entry_id)
    await home.undo(entry_id)
    assert shown() == "Kitchen wall"


@LISTED_OR_DELETED
async def test_reports_do_not_name_the_other_panel(home: Home, deleted: bool) -> None:
    """The owner posts them in public, with their own panel's identity hidden."""
    entry_id, _, _ = await _broken(home, deleted=deleted)
    await home.give(entry_id, FRESH)
    for other in (BROKEN, FRESH):
        entry = home.entry(entry_id)
        report = await async_get_config_entry_diagnostics(home.hass, entry)
        assert other.did not in json.dumps(report, default=str)
        assert other.address not in json.dumps(report, default=str)
        if other is BROKEN:
            await home.saved(entry_id)
            await home.undo(entry_id)


async def test_an_undo_after_an_update_brings_the_old_data_up_to_date(
    home: Home,
) -> None:
    """Panel Assistant changed what an entry stores while the undo was waiting."""
    entry_id, _, _ = await _broken(home)
    await home.give(entry_id, FRESH)
    await home.saved(entry_id)
    entry = home.entry(entry_id)
    replaced = entry.data["replaced"]
    home.hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            "replaced": {**replaced, "undo": {**replaced["undo"], "minor_version": 2}},
        },
    )

    await home.undo(entry_id)

    entry = home.entry(entry_id)
    assert entry.minor_version == HaPaneldConfigFlow.MINOR_VERSION
    assert entry.data.get(CONF_DEVICE_SETUP) == DEVICE_SETUP_ADOPT


# --- a stop halfway -----------------------------------------------------------


@REPLACE_OR_UNDO
@LISTED_OR_DELETED
@SIGN_IN
async def test_a_stop_between_two_saves_loses_nothing(
    home: Home, undo: bool, deleted: bool, managed: bool
) -> None:
    """Whatever had reached the disk, the next start has the whole place.

    A stop leaves nothing new, or the new entry with any of the new entity,
    device and sign-in files. The other seven mixes, one or more of those three
    beside the old entry, cannot be reached, because the entry is written first:
    test_nothing_else_is_written_before_the_entry holds that.
    """
    entry_id, was, old_grant = await _broken(home, deleted=deleted, managed=managed)
    comes, goes, revoked, ignoring = FRESH, BROKEN, old_grant, EXTRA
    if undo:
        await home.give(entry_id, SMALLER, managed)
        revoked = await home.sign_in(SMALLER, managed)
        await home.saved(entry_id)
        comes, goes, ignoring = BROKEN, SMALLER, ()
    await home.flush()
    before = home.files()

    async def change() -> None:
        home.switch_off(goes)
        if undo:
            await home.undo(entry_id)
        else:
            await home.give(entry_id, FRESH, managed)

    await change()
    await asyncio.sleep(0.1)  # nothing more may be saved while the entities are not
    entry_file = home.files()[ENTRIES]
    assert entry_file != before[ENTRIES]
    await home.flush()
    after = home.files() | {ENTRIES: entry_file}
    assert after[ENTITIES] != before[ENTITIES]
    late = [(ENTITIES,), (DEVICES,), *([SIGN_INS] if managed else [])]
    mixes: list[tuple[str, ...]] = [()]
    for size in range(len(late) + 1):
        for landed in combinations(late, size):
            mixes.append((ENTRIES, *chain.from_iterable(landed)))

    for landed in mixes:
        home.switch_off(BROKEN)
        await home.start(before | {name: after[name] for name in landed})
        if not landed:
            await change()
        await _loaded(home, entry_id)
        if undo:
            assert changes(was, home.place(entry_id)) == {}, landed
            home.switch_on(BROKEN)
        grant = await home.sign_in(comes, managed and not undo)
        assert changes(was, home.place(entry_id, without=ignoring)) == {}, landed
        if revoked is not None:
            assert await home.access(revoked) is None, landed

        # A second stop, before the entities are saved: the sign-in holds.
        await home.start(home.files())
        await _loaded(home, entry_id)
        assert await home.call(comes, grant) == "accepted", landed
        assert changes(was, home.place(entry_id, without=ignoring)) == {}, landed
        # And the change ends, which leaves the place free for the next one.
        await home.saved(entry_id)
        if not undo:
            await home.undo(entry_id)
            assert changes(was, home.place(entry_id)) == {}, landed


@pytest.mark.parametrize("full", [False, True], ids=["late", "full"])
async def test_a_panel_gets_its_own_sign_in_once_its_entry_is_saved(
    home: Home, monkeypatch: pytest.MonkeyPatch, full: bool
) -> None:
    """A panel that uses its own sign-in is let in, however soon Core is killed.

    Until the entry can be saved, the panel stays connected as it was added.
    """
    disk = CoreFile(monkeypatch)
    home.switch_on(FRESH)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        unique_id=FRESH.did,
        data=added_data(FRESH, managed=True),
        minor_version=4,
    )
    await home.hass.config_entries.async_add(entry)
    await home.flush()

    def saved_account() -> str | None:
        (row,) = json.loads(home.files()[ENTRIES])["data"]["entries"]
        return row["data"].get(CONF_TRANSPORT_USER_ID)

    # A save that is not due yet, as holding one up would hold up this test too.
    soon = config_entries.SAVE_DELAY
    disk.full = full
    if not full:
        monkeypatch.setattr(config_entries, "SAVE_DELAY", 600)
    client = await home.probed(FRESH)
    offer = asyncio.create_task(home.offer(client))
    await asyncio.sleep(2)
    if full:
        # Core's start waits for this, and must not wait for the disk.
        async with asyncio.timeout(5):
            await home.hass.async_block_till_done()
    assert not offer.done()
    assert saved_account() is None
    # Nothing was prepared either, which a restart would have to clear away.
    assert "panel_assistant.local_account" not in home.files()

    disk.full = False
    # Core tries a failed save again with the next change to any entry.
    home.hass.config_entries.async_update_entry(entry, title="beta")
    await home.flush()
    grant = await home.take(client, await offer)
    # The panel starts to use it, which the entry on the disk does not say yet.
    monkeypatch.setattr(config_entries, "SAVE_DELAY", 600)
    assert await home.call(FRESH, grant) == "accepted"
    killed, account = home.files(), saved_account()
    assert account not in (None, entry.data[CONF_TRANSPORT_USER_ID])
    monkeypatch.setattr(config_entries, "SAVE_DELAY", soon)
    await home.start(killed)
    await _loaded(home, entry.entry_id)
    assert await home.call(FRESH, grant) == "accepted"


@REPLACE_OR_UNDO
@LISTED_OR_DELETED
async def test_nothing_else_is_written_before_the_entry(
    home: Home, undo: bool, deleted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the entry cannot be saved, loading waits and is tried again.

    An entity, device or sign-in file that is ahead of the entry could not be
    explained at the next start. Once the disk works the change finishes.
    """
    entry_id, was, old_grant = await _broken(home, deleted=deleted, managed=True)
    revoked = old_grant
    if undo:
        await home.give(entry_id, SMALLER, managed=True)
        revoked = await home.sign_in(SMALLER, managed=True)
        await home.saved(entry_id)
    assert revoked is not None
    before = await home.stored()
    disk = CoreFile(monkeypatch)
    disk.full = True
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLLS", 3)

    await (home.undo(entry_id) if undo else home.give(entry_id, FRESH, managed=True))

    for _ in range(2):
        entry = home.entry(entry_id)
        await until(
            lambda: home.entry(entry_id).state is ConfigEntryState.SETUP_RETRY,
            "loading is to be tried again",
        )
        assert entry.error_reason_translation_key == "replacement_not_finished"
        now = await home.stored()
        for name in (ENTRIES, ENTITIES, DEVICES, *SIGN_INS):
            assert now[name] == before[name], name
        await home.past_the_retry()

    disk.full = False
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLLS", 1500)
    await home.past_the_retry()
    await _loaded(home, entry_id)
    assert await home.access(revoked) is None
    if undo:
        home.switch_on(BROKEN)
    await home.sign_in(BROKEN if undo else FRESH, managed=not undo)
    assert changes(was, home.place(entry_id, without=() if undo else EXTRA)) == {}


@pytest.mark.parametrize("before", [(FRESH,), (FRESH, FOURTH)], ids=["1", "2"])
async def test_a_place_deleted_before_its_last_changes_were_saved_is_whole(
    home: Home, before: tuple[Panel, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its entities still carry the identity from before those changes."""
    entry_id, was, _ = await _broken(home)
    disk = CoreFile(monkeypatch)
    disk.full = True
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLLS", 3)
    for panel in before:
        await home.give(entry_id, panel)
        await home.remove(entry_id)
    disk.full = False
    monkeypatch.setattr(replacement, "_ENTRY_SAVE_POLLS", 1500)

    await home.give(entry_id, THIRD)
    await home.sign_in(THIRD, managed=False)

    assert changes(was, home.place(entry_id, without=EXTRA)) == {}


async def test_the_change_ends_when_an_entity_leaves_before_it_is_saved(
    home: Home,
) -> None:
    """The new panel lacks a control the place holds twice, once from long ago."""
    entry_id, _, _ = await _broken(home)
    entities = er.async_get(home.hass)
    (gone,) = (
        row
        for row in er.async_entries_for_config_entry(entities, entry_id)
        if row.unique_id == f"{BROKEN.did}_{LOST[0]}"
    )
    ancient = entities.async_get_or_create(
        gone.domain,
        DOMAIN,
        f"{'e' * 64}_{LOST[0]}",
        config_entry=home.entry(entry_id),
        suggested_object_id="ancient",
    )
    entities.async_remove(ancient.entity_id)

    await home.give(entry_id, SMALLER)
    await home.sign_in(SMALLER, managed=False)

    await home.saved(entry_id)
    assert await home.offers_undo(entry_id)


@LISTED_OR_DELETED
@SIGN_IN
@pytest.mark.parametrize("version", [1, 2], ids=["unreadable", "newer"])
async def test_a_broken_sign_in_file_does_not_hold_the_new_panel_up(
    home: Home, version: int, managed: bool, deleted: bool
) -> None:
    """The new one works without it. The old one can no longer sign in."""
    entry_id, was, old_grant = await _broken(home, managed=managed)
    await home.flush()
    key = SIGN_INS[1]
    broken = {"version": version, "minor_version": 1, "key": key, "data": {}}
    await home.start(home.files() | {key: json.dumps(broken)})
    if deleted:
        await home.remove(entry_id)

    await home.give(entry_id, FRESH)

    assert await home.call(FRESH) == "accepted"
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    if old_grant is not None:
        assert await home.access(old_grant) is None


@pytest.mark.parametrize("given_up_at", [None, "2026-12-20T00:00:00"])
async def test_a_place_that_cannot_be_read_is_not_offered(
    home: Home, given_up_at: str | None
) -> None:
    """The other panels load as ever."""
    await _broken(home, deleted=True)
    other, _ = await home.add(THIRD)
    await home.flush()
    files = home.files()
    removed = json.loads(files[REMOVED_PANELS_STORAGE_KEY])
    removed["data"]["panels"][0]["place"]["given_up_at"] = given_up_at

    await home.start(files | {REMOVED_PANELS_STORAGE_KEY: json.dumps(removed)})

    await _loaded(home, other)
    assert await home.places() == []


# --- refused, repeated and interrupted requests -------------------------------


@pytest.mark.parametrize(
    ("why", "reason"),
    [
        ("old panel connected", "alive"),
        ("given away meanwhile", "changed"),
        ("given away meanwhile, deleted", "changed"),
        ("given away and deleted meanwhile", "changed"),
        ("no lasting identity", "changed"),
        ("the new panel has no lasting identity", "changed"),
        ("operation running", "busy"),
        ("last change not saved", "busy"),
        ("disabled", "changed"),
        ("identity held", "changed"),
        ("identity held, deleted", "changed"),
        ("entities held", "changed"),
    ],
)
async def test_a_refused_replacement_changes_nothing(
    home: Home, why: str, reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every check comes before the first change, in memory and on disk."""
    entry_id, _, _ = await _broken(home, deleted=why.endswith("deleted"))
    if why.startswith("identity held"):
        # Listed, but never loaded: it has no entities to give it away.
        MockConfigEntry(
            domain=DOMAIN, unique_id=THIRD.did, data=added_data(THIRD, False)
        ).add_to_hass(home.hass)
    else:
        ignored(THIRD).add_to_hass(home.hass)
    place = await home.holder(entry_id)
    if why == "old panel connected":
        _, answer = await home.connect(BROKEN)
        assert answer == "accepted"
    elif why.startswith("given away"):
        # Another window showed the same panel and was quicker.
        await home.give(entry_id, FRESH)
        await home.saved(entry_id)
        if why == "given away and deleted meanwhile":
            await home.remove(entry_id)
    elif why == "no lasting identity":
        entry = home.entry(entry_id)
        data = {**entry.data, "installation_identity": False}
        home.hass.config_entries.async_update_entry(entry, data=data)
    elif why == "operation running":
        assert claim_panel_operation(home.hass, entry_id)
    elif why == "last change not saved":
        # Longer than this test runs, so that writing the files does not end it.
        monkeypatch.setattr(replacement, "_SAVE_POLL", 60)
        await home.give(entry_id, FRESH)
    elif why == "entities held":
        # Another entry whose own change of identity is not finished.
        other, _ = await home.add(replace(THIRD, did="d" * 64))
        er.async_get(home.hass).async_get_or_create(
            "sensor", DOMAIN, f"{THIRD.did}_x", config_entry=home.entry(other)
        )
    elif why == "disabled":
        await home.hass.config_entries.async_set_disabled_by(
            entry_id, ConfigEntryDisabler.USER
        )
    if why == "last change not saved":
        place = await home.holder(entry_id)
    before = await home.stored()
    data = added_data(THIRD, False)
    if why == "the new panel has no lasting identity":
        data["installation_identity"] = False

    home.switch_on(THIRD)
    with pytest.raises(ReplaceRefusedError) as refused:
        await async_replace(home.hass, place, THIRD.did, data)

    assert refused.value.reason == reason
    assert await home.stored() == before


@pytest.mark.parametrize(
    ("why", "answer"),
    [
        ("operation running", "replacement_busy"),
        ("last change not saved", "replacement_busy"),
        ("identity held", "replacement_changed"),
        ("older replacement", "replacement_changed"),
        ("older replacement, newest not saved", "replacement_changed"),
        ("thirty days ago", "replacement_changed"),
    ],
)
async def test_a_refused_undo_changes_nothing(
    home: Home, why: str, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner is told, and the place stays as it was when they pressed."""
    if why == "last change not saved":
        monkeypatch.setattr(replacement, "_SAVE_POLL", 60)
    entry_id, _, _ = await _broken(home)
    await home.give(entry_id, FRESH)
    if why != "last change not saved":
        await home.saved(entry_id)
    form = await home.open_undo(entry_id)
    if why == "operation running":
        assert claim_panel_operation(home.hass, entry_id)
    elif why == "identity held":
        await home.add(BROKEN)
    elif why.startswith("older replacement"):
        if why.endswith("not saved"):
            monkeypatch.setattr(replacement, "_SAVE_POLL", 60)
        await home.give(entry_id, THIRD)
        if why == "older replacement":
            await home.saved(entry_id)

    with later(timedelta(days=31)) if why == "thirty days ago" else nullcontext():
        before = await home.stored()
        assert await home.press_undo(form) == answer
        assert await home.stored() == before


async def test_a_place_is_given_away_only_once_core_has_deleted_the_entry(
    home: Home,
) -> None:
    """Core forgets the entry first and its entities last, which can take a while."""
    entry_id, was, _ = await _broken(home)
    backups = async_get_panel_backups(home.hass)
    assert backups is not None
    assert await backups.async_hold(5, 3600)  # and the deletion waits for it
    entries = home.hass.config_entries
    deletion = asyncio.ensure_future(entries.async_remove(entry_id))
    removed = await async_load_removed_panels(home.hass)
    await until(removed.places, "the place is offered")

    try:
        with pytest.raises(ReplaceRefusedError) as refused:
            await home.give(entry_id, FRESH)
    finally:
        backups.release()
        await deletion

    assert refused.value.reason == "busy"
    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}


@pytest.mark.parametrize(
    "late", [(ENTITIES, DEVICES), (ENTITIES,), (DEVICES,)], ids=" and ".join
)
async def test_a_stop_after_the_deletion_keeps_the_place(
    home: Home, late: tuple[str, ...]
) -> None:
    """These files still had the panel, and Core cleans up by its device alone."""
    entry_id, was, _ = await _broken(home)
    await home.flush()
    before = home.files()
    await home.remove(entry_id)
    await home.flush()

    await home.start(home.files() | {name: before[name] for name in late})
    # As Core does ten seconds after every start.
    dr.async_cleanup(home.hass, dr.async_get(home.hass), er.async_get(home.hass))
    await home.hass.async_block_till_done()

    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}


async def test_undo_returns_what_the_panel_had_last(home: Home) -> None:
    """Not what it had when the owner was first shown its place."""
    entry_id, _, _ = await _broken(home)
    shown = await home.holder(entry_id)
    entry = home.entry(entry_id)
    moved_house = {**entry.data, CONF_ADDRESS: "192.0.2.99"}
    home.hass.config_entries.async_update_entry(entry, data=moved_house)
    home.switch_on(FRESH)

    await async_replace(home.hass, shown, FRESH.did, added_data(FRESH, False))
    await home.saved(entry_id)
    await home.undo(entry_id)

    assert home.entry(entry_id).data[CONF_ADDRESS] == "192.0.2.99"


async def test_an_ignored_panel_can_take_a_place(home: Home) -> None:
    """Choosing it settles the Ignore, in both directions."""
    entry_id, was, _ = await _broken(home)
    ignored(FRESH).add_to_hass(home.hass)

    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)

    entries = home.hass.config_entries
    assert [entry.entry_id for entry in entries.async_entries(DOMAIN)] == [entry_id]
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    await home.saved(entry_id)
    ignored(BROKEN).add_to_hass(home.hass)
    await home.undo(entry_id)
    assert [entry.entry_id for entry in entries.async_entries(DOMAIN)] == [entry_id]
    assert changes(was, home.place(entry_id)) == {}


async def test_undo_closes_the_old_panels_discovery_card(home: Home) -> None:
    """It announces itself while another has its place; undone, it is listed."""
    entry_id, _, _ = await _broken(home)
    await home.give(entry_id, FRESH)
    await home.saved(entry_id)
    home.switch_on(BROKEN)
    flows = home.hass.config_entries.flow
    await flows.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf_info(discovery_id=BROKEN.did, host=BROKEN.address),
    )
    assert len(flows.async_progress_by_handler(DOMAIN)) == 1

    await home.undo(entry_id)

    assert flows.async_progress_by_handler(DOMAIN) == []


async def test_undo_replacement_blocks_silent_zeroconf_legacy_did_hijack(
    home: Home,
) -> None:
    """After undo, zeroconf with legacy_did never silently rekeys or moves the entry."""
    entry_id, _, _ = await _broken(home, managed=True)
    await home.give(entry_id, SMALLER, managed=True)
    await home.sign_in(SMALLER, managed=True)
    await home.saved(entry_id)
    await home.undo(entry_id)

    entry = home.entry(entry_id)
    assert (entry.unique_id, entry.data[CONF_ADDRESS]) == (BROKEN.did, BROKEN.address)

    impostor = replace(BROKEN, did="e" * 64, address="192.0.2.99")
    home.switch_on(impostor)
    result = await home.hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf_info(discovery_id=impostor.did, host=impostor.address),
    )
    await home.hass.async_block_till_done()

    assert result["type"] is FlowResultType.FORM
    assert entry.unique_id == BROKEN.did
    assert entry.data[CONF_ADDRESS] == BROKEN.address
    assert await home.call(impostor) == "unknown_panel"


@LISTED_OR_DELETED
async def test_pressing_replace_again_writes_nothing(home: Home, deleted: bool) -> None:
    """During the change and after it; the first press is the one undo knows."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    home.switch_on(FRESH)
    place = await home.holder(entry_id)

    def press() -> Coroutine[Any, Any, None]:
        return async_replace(home.hass, place, FRESH.did, added_data(FRESH, False))

    presses = await asyncio.gather(press(), press(), return_exceptions=True)
    await _loaded(home, entry_id)
    assert presses == [None, None]
    await home.sign_in(FRESH, managed=False)
    await home.saved(entry_id)
    before = await home.stored()
    await press()

    assert await home.stored() == before
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    await home.undo(entry_id)
    assert changes(was, home.place(entry_id)) == {}


async def test_pressing_undo_again_writes_nothing(home: Home) -> None:
    """The second press during the change ends as the first did."""
    entry_id, was, _ = await _broken(home)
    await home.give(entry_id, SMALLER)
    await home.sign_in(SMALLER, managed=False)
    await home.saved(entry_id)
    forms = [await home.open_undo(entry_id) for _ in range(3)]

    assert await asyncio.gather(*(home.press_undo(form) for form in forms[:2])) == [
        "replacement_undone",
        "replacement_undone",
    ]
    await _loaded(home, entry_id)
    await home.saved(entry_id)
    before = await home.stored()
    assert await home.press_undo(forms[2]) == "replacement_changed"

    assert await home.stored() == before
    assert changes(was, home.place(entry_id)) == {}


@REPLACE_OR_UNDO
@LISTED_OR_DELETED
async def test_closing_the_window_does_not_stop_the_change(
    home: Home, undo: bool, deleted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request is cancelled halfway; the change ends and is followed up."""
    entry_id, was, _ = await _broken(home, deleted=deleted)
    if undo:
        await home.give(entry_id, SMALLER)
        await home.sign_in(SMALLER, managed=False)
        await home.saved(entry_id)
    disk = CoreFile(monkeypatch)
    disk.writable.clear()
    comes = BROKEN if undo else FRESH
    followed_up: list[tuple[ConfigEntryState, bool]] = []

    async def follow_up(entry: ConfigEntry) -> None:
        followed_up.append((entry.state, panel_operation_active(home.hass, entry_id)))

    home.switch_on(comes)
    if undo:
        request = home.press_undo(await home.open_undo(entry_id))
    else:
        request = async_replace(
            home.hass,
            await home.holder(entry_id),
            FRESH.did,
            added_data(FRESH, False),
            follow_up,
        )
    window = asyncio.ensure_future(request)
    entries = home.hass.config_entries
    await until(
        lambda: (
            (entry := entries.async_get_entry(entry_id)) is not None
            and entry.unique_id == comes.did
        ),
        "the change begins",
    )
    window.cancel()
    with pytest.raises(asyncio.CancelledError):
        await window
    assert home.entry(entry_id).state is ConfigEntryState.SETUP_IN_PROGRESS

    disk.writable.set()

    await _loaded(home, entry_id)
    if not undo:
        await until(lambda: followed_up, "the follow-up")
        # It can claim the panel for itself.
        assert followed_up == [(ConfigEntryState.LOADED, False)]
    await home.sign_in(comes, managed=False)
    assert changes(was, home.place(entry_id, without=() if undo else EXTRA)) == {}
    assert not panel_operation_active(home.hass, entry_id)


# --- which panel the place follows afterwards ---------------------------------


@pytest.mark.parametrize("undo", [False, True], ids=["replaced", "undone"])
@pytest.mark.parametrize("where", ["its own", "the other's", "a new one"])
async def test_the_panel_that_gave_the_place_up_never_takes_it_back(
    home: Home, undo: bool, where: str
) -> None:
    """Two panels with the same factory link: not at any address, unasked."""
    twin = replace(FRESH, link=BROKEN.link)
    entry_id, was, _ = await _broken(home)
    await home.give(entry_id, twin)
    await home.sign_in(twin, managed=False)
    await home.saved(entry_id)
    stays, gone = twin, BROKEN
    if undo:
        await home.undo(entry_id)
        await home.saved(entry_id)
        stays, gone = BROKEN, twin
    addresses = {"its own": gone.address, "the other's": stays.address}
    returned = replace(gone, address=addresses.get(where, "192.0.2.77"))
    home.switch_off(gone)
    home.switch_off(stays)
    home.switch_on(returned)

    await home.poll(entry_id)
    assert await home.call(returned) == "unknown_panel"
    await home.poll(entry_id)

    assert home.entry(entry_id).unique_id == stays.did
    home.switch_on(stays)
    await home.poll(entry_id)
    assert await home.call(stays) == "accepted"
    assert changes(was, home.place(entry_id, without=() if undo else EXTRA)) == {}


async def test_no_earlier_panel_takes_the_place_back(home: Home) -> None:
    """All three have the same factory link, and the first comes back."""
    second, third = (replace(panel, link=BROKEN.link) for panel in (FRESH, THIRD))
    entry_id, _, _ = await _broken(home)
    for panel in (second, third):
        await home.give(entry_id, panel)
        await home.saved(entry_id)
        home.switch_off(panel)
    home.switch_on(replace(BROKEN, address=third.address))

    await home.poll(entry_id)

    assert home.entry(entry_id).unique_id == third.did


async def test_a_reinstall_of_the_new_panel_rejoins_once_the_change_is_saved(
    home: Home,
) -> None:
    """Before that, following it would hide what the change still owes."""
    entry_id, was, _ = await _broken(home)
    await home.give(entry_id, FRESH)
    await home.sign_in(FRESH, managed=False)
    reinstalled = replace(FRESH, did=THIRD.did)
    home.switch_on(reinstalled)
    await home.poll(entry_id)
    assert home.entry(entry_id).unique_id == FRESH.did

    await home.saved(entry_id)
    await home.poll(entry_id)

    assert home.entry(entry_id).unique_id == reinstalled.did
    assert await home.call(reinstalled) == "accepted"
    assert changes(was, home.place(entry_id, without=EXTRA)) == {}
    await home.undo(entry_id)
    assert changes(was, home.place(entry_id)) == {}


# --- what is remembered of a deleted panel ------------------------------------


@SIGN_IN
async def test_a_deleted_panels_place_is_remembered_without_its_sign_in(
    home: Home, managed: bool
) -> None:
    """Across a restart, for 30 days. That it was removed is known for longer."""
    entry_id, _ = await home.add(BROKEN, managed)
    home.customise(entry_id)
    entry = home.entry(entry_id)
    secrets = {"user": entry.data[CONF_TRANSPORT_USER_ID], "private key": "5" * 64}
    if managed:
        secrets["grant"] = entry.data[CONF_LOCAL_ACCOUNT_REFRESH_ID]
    fallback = {
        "did": BROKEN.did,
        "user_id": secrets["user"],
        "private_key": secrets["private key"],
    }
    home.hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_REST_API_FALLBACK: fallback}
    )
    await home.remove(entry_id)

    await home.flush()
    await home.start(home.files())

    (place,) = await home.places()
    assert (place.entry_id, place.unique_id) == (entry_id, BROKEN.did)
    assert (place.title, place.name, place.area) == (
        "Study panel",
        "Study wall",
        "Study",
    )
    assert place.options == {"duck_players": False}
    assert place.data[CONF_ADDRESS] == BROKEN.address
    saved = home.files()[REMOVED_PANELS_STORAGE_KEY]
    assert "Study wall" in saved
    assert [name for name, secret in secrets.items() if secret in saved] == []

    with later(timedelta(days=29)):
        assert await home.places() == [place]
    with later(timedelta(days=31)):
        assert await home.places() == []
        removed = await async_load_removed_panels(home.hass)
        # Any later removal clears it from the file as well.
        await removed.async_add("f" * 64)
    assert "Study wall" not in home.files()[REMOVED_PANELS_STORAGE_KEY]
    assert removed.managed(BROKEN.did) is managed
    assert await home.call(BROKEN) == "entry_removed"


async def test_one_place_is_offered_for_each_panel_and_each_entry(home: Home) -> None:
    """The newest, and none while the panel or its entry is listed again."""
    first, _, _ = await _broken(home, deleted=True)
    assert await home.places(joining=BROKEN.did) == []
    second, _ = await home.add(BROKEN)
    assert await home.places() == []
    home.switch_off(BROKEN)
    await home.remove(second)
    (place,) = await home.places()
    assert place.entry_id == second != first

    await home.give(second, FRESH)
    assert await home.places() == []
    await home.saved(second)
    await home.remove(second)

    (place,) = await home.places()
    assert (place.entry_id, place.unique_id) == (second, FRESH.did)

    # Added again, it takes what it had along; what the first panel had is gone.
    await home.add(FRESH)
    assert await home.places() == []


async def test_a_managed_removal_is_still_recorded_after_the_place_is_given_away(
    home: Home,
) -> None:
    """The panel that was removed needs that record to be added again."""
    entry_id, _, _ = await _broken(home, deleted=True, managed=True)

    await home.give(entry_id, FRESH, managed=True)
    await home.sign_in(FRESH, managed=True)
    await home.saved(entry_id)
    await home.start(home.files())

    removed = await async_load_removed_panels(home.hass)
    assert removed.managed(BROKEN.did)
    again, _ = await home.add(BROKEN, managed=True)
    assert again != entry_id


async def test_a_returned_panel_keeps_its_backups(home: Home) -> None:
    """They end 30 days after a deletion, unless its entry is put back."""
    entry_id, _, _ = await _broken(home)
    first = await async_store_panel_backup(home.hass, entry_id, 10, _archive("first"))
    await home.remove(entry_id)
    backups = async_get_panel_backups(home.hass)
    assert backups is not None
    assert backups.delete_after(entry_id) is not None

    # Home Assistant's own backup is running, which the panel need not wait for.
    assert await backups.async_hold(5, 3600)
    await home.give(entry_id, FRESH)
    assert home.entry(entry_id).state is ConfigEntryState.LOADED
    assert await home.call(FRESH) == "accepted"
    backups.release()
    await home.saved(entry_id)
    assert backups.delete_after(entry_id) is None
    second = await async_store_panel_backup(home.hass, entry_id, 11, _archive("second"))
    with later(timedelta(days=31)):
        await backups.async_prune()

    assert {kept.id for kept in backups.snapshots(entry_id)} == {first.id, second.id}


async def test_backups_that_could_not_be_kept_are_kept_once_the_disk_allows(
    home: Home, caplog: pytest.LogCaptureFixture
) -> None:
    """The disk refused the write while the deleted panel came back."""
    entry_id, _, _ = await _broken(home)
    await async_store_panel_backup(home.hass, entry_id, 10, _archive("first"))
    await home.remove(entry_id)
    allow = _refuse_writes(home.hass.config.path(".storage", BACKUPS_STORAGE_KEY))
    await home.give(entry_id, FRESH)
    assert await home.call(FRESH) == "accepted"
    await home.flush()
    await until(lambda: "not marked as kept" in caplog.text, "the write failed")

    allow()
    await home.saved(entry_id)

    backups = async_get_panel_backups(home.hass)
    assert backups is not None
    assert backups.delete_after(entry_id) is None


def _refuse_writes(file: str) -> Callable[[], None]:
    """Put a directory in a file's place; the answer puts the file back."""
    path = Path(file)
    written = path.read_text()
    path.unlink()
    (path / "in the way").mkdir(parents=True)

    def allow() -> None:
        rmtree(path)
        path.write_text(written)

    return allow


def _archive(content: str) -> bytes:
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"settings": {"name": content}}))
    return data.getvalue()
