"""The update offered to a panel follows everything it is worked out from.

Panel Assistant keeps parts of the answer between reads, because one state write
asks for it a dozen times. Each test reads the offer, changes one thing through
the code that changes it in production, and reads it again: a kept answer that
missed the change would offer an owner the wrong update.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant import block_async_io
from homeassistant.const import CONF_ADDRESS, EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.panel_assistant import feed_coordinator, update_policy
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.build_feed import BuildFeedError, FeedBuild
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.feed_coordinator import (
    StableReleaseCoordinator,
    async_get_stable_release_coordinator,
)
from custom_components.panel_assistant.panel_storage import (
    STORAGE_CATEGORIES,
    StorageUsage,
)
from custom_components.panel_assistant.profile_library import ProfileLibrary
from custom_components.panel_assistant.release import ReleaseArtifact
from custom_components.panel_assistant.renderer_preference import (
    set_renderer_preference,
)
from custom_components.panel_assistant.runtime import (
    async_get_feed_coordinator,
    async_get_panel_updates,
    async_get_profile_library,
)
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_offer import (
    stable_retry_artifact,
    unpinned,
)

from .test_feed_update import FEED_URL, _build, _feed_data
from .test_renderer_order import _webview
from .test_transport import HEALTH, STATUS
from .test_update import DESCRIPTOR

# conftest.py replaces the release read for every test; one test wants the real one.
READ_RELEASES = StableReleaseCoordinator._async_update_data
TPA10 = (
    Path(feed_coordinator.__file__).with_name("device_profiles") / "tpa10.yaml"
).read_text()
RENDERER_LIST = "    renderers:\n      - webview\n      - gecko\n"
A, B = "a" * 26, "b" * 26
HOSTS = {A: "a.local", B: "b.local"}
DIDS = {"a.local": "1" * 64, "b.local": "2" * 64}
NAME = "0.9.7-rc4"
APK_BYTES = 6
NEWER = (f"{NAME} build 772", "webview")
NEWER_GECKO = (f"{NAME} build 772", "gecko")


def _feed_build(code: int) -> FeedBuild:
    gecko = replace(
        _build(code),
        version_name=NAME,
        renderer="gecko",
        abi="armeabi-v7a",
        apk_size=APK_BYTES,
        apk_sha256=sha256(f"gecko {code}".encode()).hexdigest(),
    )
    return replace(
        _build(code), version_name=NAME, variants=(gecko,), renderer_manifest=b"s"
    )


def _release(version: str, code: int) -> ReleaseArtifact:
    return ReleaseArtifact(
        f"v{version}",
        version,
        "app.apk",
        "https://github.com/app.apk",
        f"{code:064x}",
        descriptor=replace(DESCRIPTOR, package_id=PACKAGE_ID, version_code=code),
        protocol_min=5,
        protocol_max=5,
    )


# What an app that reports no limit needs: five copies above Android's reserve.
ROOM = 5 * APK_BYTES + 500 * 1024 * 1024


def _storage(free: int) -> StorageUsage:
    return StorageUsage(
        1_700_000_000_000, free, 10**10, dict.fromkeys(STORAGE_CATEGORIES)
    )


class Panels:
    """Two loaded panels on build 771, and what they and the feed answer next."""

    def __init__(self, hass: HomeAssistant, profile_id: str) -> None:
        self.hass = hass
        self.health = {
            host: replace(
                HEALTH,
                version=NAME,
                version_code=771,
                discovery_id=did,
                package=PACKAGE_ID,
            )
            for host, did in DIDS.items()
        }
        self.status = {
            host: replace(
                STATUS,
                install_capability="api",
                storage_usage=_storage(ROOM),
                webview=replace(
                    _webview(profile_id=profile_id),
                    android_sdk=30,
                    supported_abis=("armeabi-v7a",),
                ),
            )
            for host in DIDS
        }
        self.feed: Any = replace(_feed_data(), builds=(_feed_build(772),))
        self.releases: list[ReleaseArtifact] = []

    def entity(self, entry_id: str = A) -> HaPaneldUpdateEntity:
        updates = async_get_panel_updates(self.hass)
        assert updates is not None
        return updates._entities[entry_id]

    def coordinator(self, entry_id: str = A) -> HaPaneldDataUpdateCoordinator:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        assert entry is not None
        coordinator: HaPaneldDataUpdateCoordinator = entry.runtime_data.coordinator
        return coordinator

    @property
    def library(self) -> ProfileLibrary:
        library = async_get_profile_library(self.hass)
        assert library is not None
        return library

    def offered(self, entry_id: str = A) -> tuple[str, str] | None:
        """The build and the engine offered, or None when there is no update."""
        entity = self.entity(entry_id)
        latest, choice = entity.latest_version, entity.offered_choice()
        if latest == entity.installed_version:
            return None
        assert latest is not None and choice is not None
        return latest, choice.chosen

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)

    async def panel_reports(
        self, *, health: dict[str, Any] | None = None, **status: Any
    ) -> None:
        """Panel A's next poll carries these."""
        host = HOSTS[A]
        self.health[host] = replace(self.health[host], **(health or {}))
        self.status[host] = replace(self.status[host], **status)
        await self.coordinator().async_refresh()
        await self.settle()

    async def webview_reports(self, **webview: Any) -> None:
        current = self.status[HOSTS[A]].webview
        assert current is not None
        await self.panel_reports(webview=replace(current, **webview))

    async def feed_answers(self, answer: Any) -> None:
        feed = async_get_feed_coordinator(self.hass)
        assert feed is not None
        self.feed = answer
        await feed.async_refresh()
        await self.settle()

    async def feed_lists(self, *codes: int) -> None:
        await self.feed_answers(
            replace(_feed_data(), builds=tuple(_feed_build(code) for code in codes))
        )

    async def releases_found(self, *releases: ReleaseArtifact) -> None:
        self.releases = list(releases)
        await async_get_stable_release_coordinator(self.hass).async_refresh()
        await self.settle()

    async def prefer(self, renderer: str) -> None:
        entry = self.hass.config_entries.async_get_entry(A)
        assert entry is not None
        set_renderer_preference(self.hass, entry, renderer, ("webview", "gecko"))
        await self.settle()


@pytest.fixture
def core_watches_the_event_loop(
    monkeypatch: pytest.MonkeyPatch, disable_block_async_io: None
) -> None:
    """Home Assistant's own check for file reads on its loop, off in tests.

    conftest.py fails a test in which it blames Panel Assistant.
    """
    monkeypatch.setattr(block_async_io, "_IN_TESTS", False)
    block_async_io.enable()


@pytest.fixture
async def panels(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> AsyncGenerator[Panels]:
    fleet = Panels(hass, getattr(request, "param", "tpa10"))

    async def health(client: HaPaneldClient) -> Any:
        return fleet.health[client.address.host]

    async def status(client: HaPaneldClient, **_: Any) -> Any:
        return fleet.status[client.address.host]

    async def fetch(*_: Any, **__: Any) -> Any:
        if isinstance(fleet.feed, Exception):
            raise fleet.feed
        return fleet.feed

    async def download(_hass: Any, _session: Any, artifact: ReleaseArtifact) -> bytes:
        assert artifact.descriptor is not None
        return b"x" * artifact.descriptor.apk_size

    async def resolve(_session: Any, **_: Any) -> list[SimpleNamespace]:
        return [SimpleNamespace(artifact=artifact) for artifact in fleet.releases]

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)
    monkeypatch.setattr(feed_coordinator, "async_fetch_build_feed", fetch)
    monkeypatch.setattr(feed_coordinator, "async_download_build", download)
    monkeypatch.setattr(feed_coordinator, "async_resolve_update_candidates", resolve)
    monkeypatch.setattr(StableReleaseCoordinator, "_async_update_data", READ_RELEASES)
    for entry_id, host in HOSTS.items():
        MockConfigEntry(
            domain=DOMAIN,
            entry_id=entry_id,
            title=host,
            unique_id=DIDS[host],
            version=1,
            minor_version=4,
            data={CONF_ADDRESS: host, "installation_identity": True},
        ).add_to_hass(hass)
    assert await async_setup_component(
        hass, DOMAIN, {DOMAIN: {"build_feed": str(FEED_URL)}}
    )
    await fleet.settle()
    assert fleet.offered(A) == fleet.offered(B) == NEWER
    yield fleet
    for entry_id in HOSTS:
        await hass.config_entries.async_unload(entry_id)
    await fleet.settle()


async def test_the_offer_follows_the_app_on_the_panel(panels: Panels) -> None:
    """A panel that updated, went back or changed app is judged as it now is."""
    await panels.panel_reports(health={"version_code": 772})
    assert panels.offered() is None
    await panels.panel_reports(health={"version_code": 770})
    assert panels.offered() == NEWER
    # Too old to be sent an app over the network at all.
    await panels.panel_reports(health={"version": "0.8.5"})
    assert panels.offered() is None
    await panels.panel_reports(health={"version": NAME})
    assert panels.offered() == NEWER
    await panels.panel_reports(health={"package": "io.github.maxlyth.hapaneld"})
    assert panels.offered() is None
    assert panels.offered(B) == NEWER


async def test_a_delivered_build_number_counts_before_the_panel_reports_it(
    panels: Panels,
) -> None:
    """An app that names no build number is judged by the one just delivered."""
    await panels.releases_found(_release(NAME, 772))
    await panels.feed_lists()
    assert panels.offered() == NEWER
    await panels.panel_reports(health={"version_code": None})
    entity = panels.entity()
    entity._remember_code(771, (NAME, "1000"))
    assert panels.offered() == NEWER
    entity._remember_code(772, (NAME, "1000"))
    # Not only equal to what is installed: there is nothing left to choose.
    assert entity.offered_choice() is None


async def test_the_panels_own_build_number_outranks_the_delivered_one(
    panels: Panels,
) -> None:
    """A delivery is not on the panel until the panel says so."""
    entity = panels.entity()
    entity._remember_code(772, (NAME, "1000"))
    assert panels.offered() == NEWER
    await panels.panel_reports(health={"version_code": 772})
    assert entity.offered_choice() is None


async def test_the_offer_follows_the_build_feed(panels: Panels) -> None:
    """A build listed, withdrawn, or on a feed that cannot be read now."""
    await panels.feed_lists(773, 772)
    assert panels.offered() == panels.offered(B) == (f"{NAME} build 773", "webview")
    listed = panels.feed
    # A failed read leaves the last feed on the coordinator, but offers nothing.
    await panels.feed_answers(BuildFeedError())
    assert panels.offered() is None
    await panels.feed_answers(listed)
    assert panels.offered() == (f"{NAME} build 773", "webview")
    await panels.feed_lists(772)
    assert panels.offered() == panels.offered(B) == NEWER
    await panels.feed_lists()
    assert panels.offered() is None


async def test_the_offer_follows_the_releases(
    panels: Panels, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A release found, one joining behind it, and both withdrawn."""
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("0.9.10", 900))
    await panels.releases_found(_release("0.9.11", 901))
    assert panels.offered() == ("0.9.11", "webview")
    assert panels.entity().auto_install_offer() is None
    # The declared build changes nothing on show, yet automatic updates want it.
    declared = _release("0.9.10", 900)
    await panels.releases_found(declared, _release("0.9.11", 901))
    assert panels.offered() == ("0.9.11", "webview")
    assert panels.entity().auto_install_offer() == ("0.9.10", declared)
    await panels.releases_found()
    assert panels.offered() == NEWER
    assert panels.entity().auto_install_offer() is None


async def test_a_pinned_install_is_offered_its_build_alone(
    panels: Panels, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pin belongs to one panel's install, and is gone when that ends."""
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("0.9.10", 900))
    declared, newest = _release("0.9.10", 900), ("0.9.11", "webview")
    await panels.releases_found(declared, _release("0.9.11", 901))
    assert panels.offered() == newest
    token = stable_retry_artifact.set((A, declared))
    try:
        assert panels.offered() == ("0.9.10", "webview")
        assert panels.offered(B) == newest
        assert unpinned(panels.offered) == newest
        assert panels.offered() == ("0.9.10", "webview")
    finally:
        stable_retry_artifact.reset(token)
    assert panels.offered() == newest


async def test_a_poll_left_by_a_pinned_install_shows_the_newest_build(
    panels: Panels, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A poll scheduled during the install outlives it, and its pin does not."""
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("0.9.10", 900))
    declared = _release("0.9.10", 900)
    await panels.releases_found(declared, _release("0.9.11", 901))
    token = stable_retry_artifact.set((A, declared))
    try:
        # As the install does while it waits for the panel to come back.
        await panels.coordinator().async_refresh()
    finally:
        stable_retry_artifact.reset(token)
    entity = panels.entity()
    entity.async_write_ha_state()
    writes = async_capture_events(panels.hass, EVENT_STATE_CHANGED)
    async_fire_time_changed(panels.hass, dt_util.utcnow() + timedelta(seconds=32))
    await panels.settle()
    state = panels.hass.states.get(entity.entity_id)
    assert state is not None
    shown = {state.attributes["latest_version"]} | {
        event.data["new_state"].attributes["latest_version"]
        for event in writes
        if event.data["entity_id"] == entity.entity_id
    }
    assert shown == {"0.9.11"}


async def test_the_offer_follows_the_owners_engine_and_free_storage(
    panels: Panels,
) -> None:
    """Room is needed, from a report that is still the panel's."""
    await panels.prefer("gecko")
    assert panels.offered() == NEWER_GECKO
    assert panels.offered(B) == NEWER
    await panels.panel_reports(storage_usage=_storage(ROOM - 1))
    assert panels.offered() is None
    await panels.panel_reports(storage_usage=_storage(ROOM))
    assert panels.offered() == NEWER_GECKO
    # The report expires with the installation it came from. Nothing else the
    # coordinator holds changes.
    snapshot = panels.coordinator().data
    panels.coordinator().async_installation_changed()
    assert panels.coordinator().data is snapshot
    assert panels.offered() is None
    await panels.prefer("automatic")
    assert panels.offered() == NEWER


async def test_the_offer_follows_the_panels_hardware_report(panels: Panels) -> None:
    """An engine built for another processor or Android version is not offered."""
    await panels.prefer("gecko")
    assert panels.offered() == NEWER_GECKO
    await panels.webview_reports(supported_abis=("x86",))
    assert panels.offered() is None
    await panels.webview_reports(supported_abis=("armeabi-v7a",))
    assert panels.offered() == NEWER_GECKO
    await panels.webview_reports(android_sdk=20)
    assert panels.offered() is None


async def test_the_offer_follows_an_edited_profile(panels: Panels) -> None:
    """Assigning, editing and removing a profile each decide the next read."""
    library = panels.library
    await panels.prefer("gecko")
    assert panels.offered() == NEWER_GECKO
    assert RENDERER_LIST in TPA10
    both = TPA10.replace("id: tpa10", "id: custom.tpa", 1)
    saved = await library.async_save(
        both.replace(RENDERER_LIST, ""), library.generation
    )
    key = saved["profile"]["key"]
    await library.async_assign("panel", A, key, library.generation)
    assert panels.offered() is None
    saved = await library.async_save(both, library.generation, edit_key=key)
    assert panels.offered() == NEWER_GECKO
    await library.async_save(
        both.replace(RENDERER_LIST, ""),
        library.generation,
        edit_key=saved["profile"]["key"],
    )
    assert panels.offered() is None
    await library.async_assign("panel", A, None, library.generation)
    assert panels.offered() == NEWER_GECKO
    assert panels.offered(B) == NEWER


async def test_the_offer_follows_a_profile_recorded_in_the_background(
    panels: Panels,
) -> None:
    """The library records what a panel runs without telling anyone."""
    library = panels.library
    told: list[int] = []
    library.async_listen(lambda: told.append(library.generation))
    generation = library.generation
    (gecko_first,) = (
        profile["ref"]
        for profile in library.view()["profiles"]
        if profile["ref"]["id"] == "amazon-fire-hd-10-trona"
    )
    running = {
        "ref": gecko_first,
        "origin": "bundled",
        "compatible": True,
        "matches_this_device": True,
    }
    await library.async_follow_intent(
        A,
        {
            "catalog_revision": 3,
            "profiles": [running],
            "selection": {"mode": "auto"},
            "automatic_ref": gecko_first,
            "active": running,
            "activation": {"state": "active"},
        },
    )
    assert (library.generation, told) == (generation, [])
    choice = panels.entity().offered_choice()
    assert choice is not None and choice.chosen == "gecko"
    # Its file is checked before it is offered, and the other engine's is not
    # offered meanwhile.
    assert panels.offered() is None
    await panels.panel_reports()
    assert panels.offered() == NEWER_GECKO
    assert panels.offered(B) == NEWER


@pytest.mark.parametrize("panels", ["owner.not-in-any-release", "tpa10"], indirect=True)
async def test_a_panels_profile_is_never_read_on_the_event_loop(
    core_watches_the_event_loop: None, panels: Panels
) -> None:
    """An owner's own profile, or one of ours, from the start to a state write.

    Home Assistant told owners to report each such read as a fault.
    """
    entity = panels.entity()
    entity.async_write_ha_state()
    state = panels.hass.states.get(entity.entity_id)
    assert state is not None
    assert state.attributes["latest_version"] == NEWER[0]
