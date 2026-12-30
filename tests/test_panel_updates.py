# ruff: noqa: F401, F811 -- imported fixtures are also test arguments.
"""Update every panel automatically when Panel Assistant offers a newer app.

The installer goes through Home Assistant's ``update.install`` service, as
Update all does: one panel at a time, a panel that comes back catches up, a
failure is left to the panel's Repair, and the setting's first value depends
on whether the install already had panels.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, PropertyMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.const import CONF_ADDRESS, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    setup_test_component_platform,
)

from custom_components.panel_assistant import panel_updates as module
from custom_components.panel_assistant import update_policy
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import normalize_address
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN, LOADED_AT
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.failure_store import (
    _DATA_KEY,
    _failure_store,
    async_unproven_app_builds,
)
from custom_components.panel_assistant.install_retry import RetrySafetyHold
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.panel_storage import StorageUsage
from custom_components.panel_assistant.panel_updates import (
    RETRY_AFTER,
    STORAGE_KEY,
    PanelUpdates,
    async_setup_panel_updates,
)
from custom_components.panel_assistant.release import ReleaseArtifact, artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_clear_update_failure_if_installed,
    async_record_apk_submission,
    async_record_update_bundle,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import DATA_PANEL_UPDATES
from custom_components.panel_assistant.update_errors import PanelInstallFailureError
from custom_components.panel_assistant.update_offer import stable_retry_artifact

from .test_update_candidate_selection import (
    _add_feed,
    _panel,
    _public_pool,
    _restart_for_install,
    answering,
    key,
    real_release_reader,
    trust,
)


class _Panel(UpdateEntity):
    """A panel's update as the installer sees it: a target, and an install."""

    _attr_supported_features = UpdateEntityFeature.INSTALL

    def __init__(
        self, entry_id: str, name: str, installed: str, latest: str | None
    ) -> None:
        self.entry_id = entry_id
        self._attr_name = name
        self._attr_unique_id = entry_id
        self._attr_installed_version = installed
        self._attr_latest_version = latest or installed
        self.offline = False
        self.fail: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.installs: list[str] = []
        self.pins: list[Any] = []
        self.asked = 0
        # A new read of the panel, and whether it answers.
        self.read: Callable[[], bool] = lambda: True
        # The offered build's versionCode.
        self.code = 900
        self.sha256 = "0" * 64
        self.log: list[str]

    @property
    def available(self) -> bool:
        return not self.offline

    def set_auto_update(self, enabled: bool, *, write: bool = True) -> None:
        self._attr_auto_update = enabled
        if write and self.hass is not None:
            self.async_write_ha_state()

    def panel_name(self) -> str:
        return str(self._attr_name)

    def auto_install_offer(self) -> tuple[str, Any] | None:
        self.asked += 1
        if self.offline or self.in_progress:
            return None
        latest = self.latest_version
        if latest == self.installed_version:
            return None
        return str(latest), _artifact(str(latest), self.code, self.sha256)

    async def async_read_panel(self) -> bool:
        return self.read()

    async def async_install(self, version: str | None, backup: bool, **_: Any) -> None:
        self.log.append(f"start {self.entry_id}")
        self.installs.append(str(self.latest_version))
        self.pins.append(stable_retry_artifact.get())
        if self.gate is not None:
            await self.gate.wait()
        self.log.append(f"end {self.entry_id}")
        if self.fail is not None:
            raise self.fail
        self._attr_installed_version = self.latest_version


@pytest.fixture(autouse=True)
def paired_version(real_release_reader: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """This Panel Assistant release declares the app build 1.1.0 (900)."""
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "1.1.0")
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("1.1.0", 900))


def _artifact(version: str, code: int, sha256: str = "0" * 64) -> Any:
    return SimpleNamespace(
        tag=f"v{version}",
        version=version,
        sha256=sha256,
        descriptor=SimpleNamespace(version_code=code, package_id=PACKAGE_ID),
    )


def _entry(hass: HomeAssistant, created: Any) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Porch")
    # When the panel was added; ConfigEntry keeps it read-only.
    object.__setattr__(entry, "created_at", created)
    entry.add_to_hass(hass)


def _choice(hass_storage: dict[str, Any], enabled: bool) -> None:
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {"enabled": enabled},
    }


async def _fleet(
    hass: HomeAssistant, *panels: _Panel
) -> tuple[PanelUpdates, list[str]]:
    log: list[str] = []
    for panel in panels:
        panel.log = log
    setup_test_component_platform(hass, "update", list(panels))
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    for panel in panels:
        updates.add(panel.entry_id, panel)
        # The real entity is added before its first state is written.
        panel.async_write_ha_state()
    await hass.async_block_till_done()
    return updates, log


async def test_every_panel_is_updated_one_at_a_time_in_name_order(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, False)
    gate = asyncio.Event()
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    attic = _Panel("a", "Attic", "1.0.0", "1.1.0")
    current = _Panel("c", "Garage", "1.1.0", None)
    for panel in (porch, attic):
        panel.gate = gate
    updates, log = await _fleet(hass, porch, attic, current)
    await updates.async_set_enabled(True)
    # The install is held open, so wait for it to start rather than to finish.
    for _ in range(100):
        if log:
            break
        await asyncio.sleep(0)
    await asyncio.sleep(0.05)

    # The first panel's install holds the second back.
    assert log == ["start a"]
    gate.set()
    await hass.async_block_till_done()
    assert log == ["start a", "end a", "start b", "end b"]
    assert current.installs == []
    assert hass.states.get(porch.entity_id).attributes["auto_update"] is True


async def test_off_installs_nothing_and_reports_no_auto_update(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, False)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    updates, _ = await _fleet(hass, porch)
    assert porch.installs == []
    assert hass.states.get(porch.entity_id).attributes["auto_update"] is False

    # Turned on: every panel's update says so, and the pending one installs.
    await updates.async_set_enabled(True)
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]
    assert hass.states.get(porch.entity_id).attributes["auto_update"] is True


async def test_an_offline_panel_catches_up_when_it_comes_back(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    porch.offline = True
    await _fleet(hass, porch)
    assert hass.states.get(porch.entity_id).state == STATE_UNAVAILABLE
    assert porch.installs == []

    porch.offline = False
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]


async def test_a_failure_is_left_to_its_repair_and_not_retried_in_a_loop(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: Any
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    porch.fail = HomeAssistantError("refused")
    attic = _Panel("a", "Attic", "1.0.0", "1.1.0")
    attic.fail = HomeAssistantError("refused")
    await _fleet(hass, porch, attic)
    assert (attic.installs, porch.installs) == (["1.1.0"], ["1.1.0"])

    # The install path raised the Porch panel's failed-update Repair.
    ir.async_create_issue(
        hass,
        DOMAIN,
        panel_failure_issue_id("update:b"),
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="installer_failure_transport_failed",
    )
    # More state writes do not retry the same target.
    for panel in (porch, attic):
        panel.async_write_ha_state()
    await hass.async_block_till_done()
    assert (attic.installs, porch.installs) == (["1.1.0"], ["1.1.0"])

    # Later the panel without a Repair is tried again; the one with it is not.
    attic.fail = porch.fail = None
    freezer.tick(RETRY_AFTER + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0", "1.1.0"]
    assert porch.installs == ["1.1.0"]

    # A new offer is still held back while the Repair stands.
    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]


async def test_clearing_a_repair_from_before_a_restart_resumes_the_panel(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Its retry was lost in the restart, so only the Repair going resumes it."""
    _choice(hass_storage, True)
    issue_id = panel_failure_issue_id("update:b")
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="installer_failure",
    )
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    await _fleet(hass, porch)
    assert porch.installs == []

    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]


async def test_each_panel_is_read_before_it_is_sent_the_release(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    _choice(hass_storage, True)
    attic = _Panel("a", "Attic", "1.0.0", "1.1.0")
    cellar = _Panel("c", "Cellar", "1.0.0", "1.1.0")
    porch = _Panel("p", "Porch", "1.0.0", "1.1.0")

    def runs_it_already() -> bool:
        attic._attr_installed_version = "1.1.0"
        return True

    attic.read = runs_it_already
    cellar.read = lambda: False
    await _fleet(hass, attic, cellar, porch)
    assert (attic.installs, cellar.installs) == ([], [])
    assert porch.installs == ["1.1.0"]

    cellar.read = lambda: True
    freezer.tick(RETRY_AFTER + 1)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert (attic.installs, cellar.installs) == ([], ["1.1.0"])


async def test_a_failed_target_is_tried_again_after_a_reconnect(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    porch.fail = HomeAssistantError("lost the session")
    await _fleet(hass, porch)
    assert porch.installs == ["1.1.0"]

    porch.fail = None
    porch.offline = True
    porch.async_write_ha_state()
    porch.offline = False
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0", "1.1.0"]
    assert porch.installed_version == "1.1.0"


@pytest.mark.parametrize(
    ("before_load", "expected"),
    [(False, True), (True, False)],
    ids=["panel-added-in-this-run", "existing-install"],
)
async def test_the_first_value_is_on_only_for_a_new_install(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    before_load: bool,
    expected: bool,
) -> None:
    # Loaded on a running Core either way: only when the panel was added counts.
    created = dt_util.utc_from_timestamp(LOADED_AT + (-3600 if before_load else 1))
    _entry(hass, created)
    updates = PanelUpdates(hass)
    await updates.async_load()
    assert updates.enabled is expected
    await hass.async_block_till_done()
    # Saved at once, so a later start reads the same choice.
    assert hass_storage[STORAGE_KEY]["data"]["enabled"] is expected


async def test_with_no_panel_yet_the_choice_waits_for_the_first(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    updates, _ = await _fleet(hass)
    assert updates.enabled is False
    assert STORAGE_KEY not in hass_storage
    # A current panel, not yet in Home Assistant: only its arrival counts here.
    porch = _Panel("b", "Porch", "1.1.0", None)
    _entry(hass, dt_util.utcnow())
    updates.add(porch.entry_id, porch)
    await hass.async_block_till_done()
    assert updates.enabled is True
    assert hass_storage[STORAGE_KEY]["data"]["enabled"] is True


async def test_the_install_is_pinned_to_the_release_chosen(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    await _fleet(hass, porch)
    assert porch.pins == [("b", _artifact("1.1.0", 900))]
    assert stable_retry_artifact.get() is None


async def test_a_panel_that_reconnects_is_asked_only_after_its_connection_is_answered(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The app drops what reaches it before that answer, so the read would fail."""
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    porch.offline = True
    await _fleet(hass, porch)
    answered = False
    porch.read = lambda: answered

    # Opening the connection shows the panel available before it is answered.
    porch.offline = False
    porch.async_write_ha_state()
    answered = True

    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]


async def test_owner_turns_it_on_and_off(
    hass: HomeAssistant, hass_ws_client: Any, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, False)
    await _fleet(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {
        "enabled": False,
        "stopped_by": [],
    }
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": True}
    )
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "stopped_by": [],
    }
    await hass.async_block_till_done()
    assert hass_storage[STORAGE_KEY]["data"]["enabled"] is True


async def test_the_entity_offers_a_newer_release_for_automatic_install(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    assert entity.latest_version == "1.1.0"
    offer = entity.auto_install_offer()
    assert offer is not None and offer[0] == "1.1.0"
    assert offer[1] == entity._offer.host_release()


async def test_the_entity_reads_the_panel_before_an_automatic_install(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    """An update can have shown the release since the last poll that succeeded."""
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    offer = entity.auto_install_offer()
    assert offer is not None
    client = answering(entity)
    assert await entity.async_read_panel()
    assert entity.auto_install_offer() == offer

    client.async_get_health.side_effect = CannotConnectError
    assert not await entity.async_read_panel()

    client.async_get_health.side_effect = None
    client.async_get_health.return_value = replace(
        entity.coordinator.data.health, version="1.1.0", version_code=900
    )
    assert await entity.async_read_panel()
    assert entity.auto_install_offer() is None


async def test_the_entity_leaves_a_webview_only_offer_for_the_owner(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.1.0", 900), with_feed=False
    )
    monkeypatch.setattr(type(entity), "_webview_only_offer", lambda *_: True)
    assert entity.latest_version.endswith(" + WebView")
    assert entity.state == "on"
    assert entity.auto_install_offer() is None


async def test_the_entity_leaves_a_feed_test_build_for_the_owner(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    github, _ = _public_pool(key, monkeypatch, [])
    _add_feed(github, key, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(hass, monkeypatch, github, installed=("1.0.0", 800))
    assert entity.state == "on"
    assert entity.auto_install_offer() is None


async def test_the_entity_refuses_a_pinned_release_the_offer_no_longer_names(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, client = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    offer = entity.auto_install_offer()
    assert offer is not None
    # The offer was refreshed between the pass choosing it and the install:
    # the declared build the pass chose is no longer the one offered.
    stale = replace(offer[1], tag="v1.1.0-withdrawn")
    token = stable_retry_artifact.set((entity._entry_id, stale))
    try:
        with pytest.raises(RetrySafetyHold, match="retry_release_changed"):
            await entity.async_install(None, False)
    finally:
        stable_retry_artifact.reset(token)
    client.async_stage_apk.assert_not_awaited()


async def test_each_failed_panel_keeps_its_own_retry(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: Any
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    attic = _Panel("a", "Attic", "1.1.0", None)
    porch.fail = attic.fail = HomeAssistantError("busy")
    await _fleet(hass, porch, attic)
    assert porch.installs == ["1.1.0"]

    # Half a retry later the second panel fails too.
    freezer.tick(RETRY_AFTER / 2)
    attic._attr_installed_version = "1.0.0"
    attic._attr_latest_version = "1.1.0"
    attic.async_write_ha_state()
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0"]

    porch.fail = attic.fail = None
    freezer.tick(RETRY_AFTER / 2 + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0", "1.1.0"]
    assert attic.installs == ["1.1.0"]
    # The first panel's retry used its wake; the second still has its own.
    freezer.tick(RETRY_AFTER / 2)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0", "1.1.0"]


async def test_off_follows_no_panel_state(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, False)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    await _fleet(hass, porch)
    asked = porch.asked
    porch.async_write_ha_state()
    hass.states.async_set("sensor.other", "1")
    await hass.async_block_till_done()
    assert porch.asked == asked
    assert porch.installs == []


@pytest.mark.parametrize(
    ("releases", "declared", "offered"),
    [
        # A newer release of the app alone is also out: the declared build.
        ([("1.1.0", 900), ("1.2.0", 901)], ("1.1.0", 900), "1.1.0"),
        # An app-only release sharing the declared version stays for the owner.
        ([("1.1.0", 901)], ("1.1.0", 900), None),
        # An app newer than Panel Assistant waits for the release declaring it.
        ([("1.2.0", 901)], ("1.1.0", 900), None),
        # A Panel Assistant release that declares no app installs nothing.
        ([("1.1.0", 900)], None, None),
    ],
)
async def test_the_entity_offers_only_the_declared_app_build(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    releases: list[tuple[str, int]],
    declared: tuple[str, int] | None,
    offered: str | None,
) -> None:
    monkeypatch.setattr(update_policy, "PAIRED_APP", declared)
    github, _ = _public_pool(key, monkeypatch, [(*r, (5, 5)) for r in releases])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.6", 800), with_feed=False
    )
    assert entity.state == "on"
    offer = entity.auto_install_offer()
    assert (offer[0] if offer else None) == offered


async def test_a_returning_panel_catches_up_to_the_declared_build(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, trust: None, key: Any
) -> None:
    # Offline while the fleet took 1.1.0; an app-only 1.2.0 came out since.
    github, apks = _public_pool(
        key, monkeypatch, [("1.1.0", 900, (5, 5)), ("1.2.0", 901, (5, 5))]
    )
    entity, client = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    assert entity.latest_version == "1.2.0"
    offer = entity.auto_install_offer()
    assert offer is not None and offer[0] == "1.1.0"
    _restart_for_install(entity, client, "1.1.0", 900)
    monkeypatch.setattr(
        "custom_components.panel_assistant.release_summaries._async_summaries",
        AsyncMock(return_value={}),
    )

    async def staging(apk: bytes) -> Any:
        # The dialog runs outside the task that pinned the catch-up release.
        assert entity.latest_version == "1.1.0"
        notes = await asyncio.create_task(
            entity.async_release_notes(), context=contextvars.Context()
        )
        assert (
            "[Discuss this release](https://panel-assistant.io/go/discuss?v=1.1.0)"
            in notes
        )
        assert "1.2.0" not in notes
        return client.async_stage_apk.return_value

    client.async_stage_apk.side_effect = staging
    token = stable_retry_artifact.set((entity._entry_id, offer[1]))
    try:
        await entity.async_install(None, False)
    finally:
        stable_retry_artifact.reset(token)
    client.async_stage_apk.assert_awaited_once_with(apks[("1.1.0", 900)])


@pytest.mark.parametrize(
    ("declared", "pinned_entry"),
    [
        # A Repair's Try again pinned to an outranked build it does not declare.
        (None, None),
        # A pin held for another panel.
        (("1.1.0", 900), "other"),
    ],
)
async def test_only_the_declared_build_for_this_panel_outranks_the_newest(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    declared: tuple[str, int] | None,
    pinned_entry: str | None,
) -> None:
    monkeypatch.setattr(update_policy, "PAIRED_APP", declared)
    github, _ = _public_pool(
        key, monkeypatch, [("1.1.0", 900, (5, 5)), ("1.2.0", 901, (5, 5))]
    )
    entity, client = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    older = next(
        artifact
        for artifact in entity._offer._eligible()
        if artifact.version == "1.1.0"
    )
    token = stable_retry_artifact.set((pinned_entry or entity._entry_id, older))
    try:
        assert entity._offer.host_release().version == "1.2.0"
        if pinned_entry is None:
            with pytest.raises(RetrySafetyHold, match="retry_release_changed"):
                await entity.async_install(None, False)
    finally:
        stable_retry_artifact.reset(token)
    client.async_stage_apk.assert_not_awaited()


async def test_a_declared_build_behind_an_unchanged_newer_offer_is_installed(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
) -> None:
    # The newer app-only offer is already shown when the declared build
    # becomes eligible, which leaves the entity's state as it was.
    _choice(hass_storage, True)
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    monkeypatch.setattr(update_policy, "PAIRED_APP", None)
    github, _ = _public_pool(
        key, monkeypatch, [("1.1.0", 900, (5, 5)), ("1.2.0", 901, (5, 5))]
    )
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    answering(entity)
    calls: list[tuple[Any, ...]] = []

    async def record(call: Any) -> None:
        calls.append((call.domain, call.service, stable_retry_artifact.get()))

    hass.services.async_register("update", "install", record)
    updates.add(entity._entry_id, entity)
    await hass.async_block_till_done()
    assert calls == []
    state = entity.state, entity.latest_version

    monkeypatch.setattr(update_policy, "PAIRED_APP", ("1.1.0", 900))
    entity._handle_offer_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (entity.state, entity.latest_version) == state
    assert len(calls) == 1
    domain, service, pin = calls[0]
    assert (domain, service) == ("update", "install")
    assert pin[0] == entity._entry_id and pin[1].version == "1.1.0"


@pytest.mark.parametrize("enabled", [True, False], ids=["on", "off"])
async def test_a_renamed_offline_panel_is_updated_when_it_comes_back(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    enabled: bool,
) -> None:
    # The owner renames a panel's update entity while the panel is offline.
    _choice(hass_storage, enabled)
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    answering(entity)
    # Added by Core's entity platform and registry, not by hand.
    del entity.async_write_ha_state
    entity.hass = None
    entity.entity_id = None
    entity.coordinator.reachable = False
    installs: list[Any] = []

    async def install(version: str | None, backup: bool, **_: Any) -> None:
        installs.append(stable_retry_artifact.get())

    monkeypatch.setattr(entity, "async_install", install)
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    setup_test_component_platform(hass, "update", [entity])
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await hass.async_block_till_done()
    assert updates._entities == {entity._entry_id: entity}
    assert hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE

    old = entity.entity_id
    er.async_get(hass).async_update_entity(old, new_entity_id="update.porch_renamed")
    await hass.async_block_till_done()
    assert entity.entity_id == "update.porch_renamed"
    assert hass.states.get(old) is None
    assert updates._entities == {entity._entry_id: entity}
    assert installs == []

    entity.coordinator.reachable = True
    entity.coordinator.async_update_listeners()
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get("update.porch_renamed")
    assert state.state == "on"
    assert state.attributes["auto_update"] is enabled
    assert [(entry, artifact.version) for entry, artifact in installs] == (
        [(entity._entry_id, "1.1.0")] if enabled else []
    )
    # Core before 2026.11 re-adds the entity on rename, which restarts its
    # coordinators' refresh timers.
    await entity.async_remove()


async def _online_panel_whose_install_failed(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    key: Any,
) -> tuple[Any, PanelUpdates, list[Any]]:
    """A real panel entity, added by Core, whose first automatic install failed.

    The install raises without leaving a Repair, so the panel waits for its
    retry; every later install succeeds. Each install records its pin.
    """
    # Turned on once Core's update actions exist, as at a real start.
    _choice(hass_storage, False)
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    answering(entity)
    # Added by Core's entity platform and registry, not by hand.
    del entity.async_write_ha_state
    entity.hass = None
    entity.entity_id = None
    # No polls: the retry's own wake is the only thing that can start a pass.
    for coordinator in (entity.coordinator, entity._update_coordinator):
        coordinator.update_interval = None
    entity._offer.release.update_interval = None
    installs: list[Any] = []

    async def install(version: str | None, backup: bool, **_: Any) -> None:
        installs.append(stable_retry_artifact.get())
        if len(installs) == 1:
            raise HomeAssistantError("lost the session")

    monkeypatch.setattr(entity, "async_install", install)
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    setup_test_component_platform(hass, "update", [entity])
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await updates.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(installs) == 1
    assert not updates._repair_open(entity._entry_id)
    return entity, updates, installs


async def test_a_failed_automatic_update_shows_the_newest_release_again(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
) -> None:
    """The declared build is on show only while it is being installed."""
    _choice(hass_storage, False)
    github, _ = _public_pool(
        key, monkeypatch, [("1.1.0", 900, (5, 5)), ("1.2.0", 901, (5, 5))]
    )
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    client = answering(entity)
    # Added by Core's entity platform and registry, not by hand.
    del entity.async_write_ha_state
    entity.hass = None
    entity.entity_id = None
    # No polls: only the update itself writes the state.
    for coordinator in (entity.coordinator, entity._update_coordinator):
        coordinator.update_interval = None
    entity._offer.release.update_interval = None

    def shown() -> tuple[Any, Any]:
        attributes = hass.states.get(entity.entity_id).attributes
        return attributes["in_progress"], attributes["latest_version"]

    installing: list[tuple[Any, Any]] = []

    async def refuse(_apk: bytes) -> Any:
        installing.append(shown())
        raise CannotConnectError

    client.async_stage_apk.side_effect = refuse
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    setup_test_component_platform(hass, "update", [entity])
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await hass.async_block_till_done()
    assert shown() == (False, "1.2.0")

    await updates.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert installing == [(True, "1.1.0")]
    assert shown() == (False, "1.2.0")
    await entity.async_remove()


async def _rename(hass: HomeAssistant, entity: Any, new_entity_id: str) -> None:
    er.async_get(hass).async_update_entity(
        entity.entity_id, new_entity_id=new_entity_id
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entity.entity_id == new_entity_id


@pytest.mark.parametrize("renamed", [True, False], ids=["renamed", "kept"])
async def test_a_failed_online_panel_is_retried_on_time_after_a_rename(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    freezer: Any,
    renamed: bool,
) -> None:
    # Halfway to its retry, the owner renames the update entity of a panel
    # that is still online.
    entity, updates, installs = await _online_panel_whose_install_failed(
        hass, hass_storage, monkeypatch, key
    )
    attempted = dict(updates._attempted)
    freezer.tick(RETRY_AFTER / 2)
    async_fire_time_changed(hass)
    if renamed:
        await _rename(hass, entity, "update.porch_renamed")
    assert hass.states.get(entity.entity_id).state == "on"
    assert updates._entities == {entity._entry_id: entity}

    # The cooldown still holds, whatever wakes the scheduler before it ends.
    updates.poke()
    freezer.tick(RETRY_AFTER / 2 - 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(installs) == 1
    assert updates._attempted == attempted

    # Nothing else happens: the retry's own wake, due when the failure's was,
    # installs the same pinned release.
    freezer.tick(2)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(installs) == 2
    assert installs[1] == installs[0]
    assert installs[0][0] == entity._entry_id
    assert installs[0][1].version == "1.1.0"
    assert updates._timers == {}
    await entity.async_remove()


async def _unload(hass: HomeAssistant, entity: Any) -> None:
    await entity.async_remove()


async def _delete(hass: HomeAssistant, entity: Any) -> None:
    er.async_get(hass).async_remove(entity.entity_id)


async def _disable(hass: HomeAssistant, entity: Any) -> None:
    er.async_get(hass).async_update_entity(
        entity.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )


async def _rename_and_disable(hass: HomeAssistant, entity: Any) -> None:
    er.async_get(hass).async_update_entity(
        entity.entity_id,
        new_entity_id="update.porch_renamed",
        disabled_by=er.RegistryEntryDisabler.USER,
    )


async def _rename_then_delete(hass: HomeAssistant, entity: Any) -> None:
    await _rename(hass, entity, "update.porch_renamed")
    er.async_get(hass).async_remove(entity.entity_id)


@pytest.mark.parametrize(
    "remove",
    [_unload, _delete, _disable, _rename_and_disable, _rename_then_delete],
    ids=[
        "unloaded",
        "deleted",
        "disabled",
        "renamed-and-disabled",
        "deleted-after-rename",
    ],
)
async def test_a_removed_panel_keeps_no_retry(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
    freezer: Any,
    remove: Any,
) -> None:
    # The panel's update entity goes away while its retry is pending.
    entity, updates, installs = await _online_panel_whose_install_failed(
        hass, hass_storage, monkeypatch, key
    )
    assert set(updates._timers) == {entity._entry_id}

    await remove(hass, entity)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert updates._entities == {}
    assert updates._timers == {}

    freezer.tick(RETRY_AFTER + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(installs) == 1


class _Write:
    """The setting's own Store write, held open or made to fail.

    Below Store's write lock, where a real disk write runs. An OSError raised
    here reaches the caller, as one from creating the storage folder does; a
    WriteError does only from Core 2027.1 on.
    """

    def __init__(self, updates: PanelUpdates, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gates: list[asyncio.Event] = []
        self.fail: list[bool] = []
        self.started = 0
        store = updates._store
        original = store._async_write_data

        async def write(data: dict[str, Any]) -> None:
            index = self.started
            self.started += 1
            if index < len(self.gates):
                await self.gates[index].wait()
            if index < len(self.fail) and self.fail[index]:
                raise OSError("storage unavailable")
            await original(data)

        monkeypatch.setattr(store, "_async_write_data", write)


async def _views(
    hass: HomeAssistant,
    client: Any,
    hass_storage: dict[str, Any],
    updates: PanelUpdates,
    panel: _Panel,
) -> dict[str, bool]:
    """The setting as each of its readers sees it."""
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    sidebar = (await client.receive_json())["result"]["enabled"]
    return {
        "stored": hass_storage[STORAGE_KEY]["data"]["enabled"],
        "sidebar": sidebar,
        "entity": hass.states.get(panel.entity_id).attributes["auto_update"],
        "scheduler": updates.enabled,
    }


def _agree(views: dict[str, bool], value: bool) -> None:
    assert views == dict.fromkeys(("stored", "sidebar", "entity", "scheduler"), value)


async def _until(condition: Any) -> None:
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("never happened")


@pytest.mark.parametrize("before", [False, True])
async def test_a_failed_save_changes_nothing(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    before: bool,
) -> None:
    _choice(hass_storage, before)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    write = _Write(updates, monkeypatch)
    write.fail = [True]
    client = await hass_ws_client(hass)

    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": not before}
    )
    assert (await client.receive_json())["success"] is False
    await hass.async_block_till_done()
    _agree(await _views(hass, client, hass_storage, updates, porch), before)

    # A newer app is then offered: installed only if the setting was on.
    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == (["1.2.0"] if before else [])


@pytest.mark.parametrize(
    ("fail", "after"),
    [
        # Both saved: the later request is the setting.
        ([False, False], False),
        # The first could not be saved: the second still is.
        ([True, False], False),
        # The second could not be saved: the first stands.
        ([False, True], True),
    ],
)
async def test_overlapping_requests_settle_on_what_was_saved(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    fail: list[bool],
    after: bool,
) -> None:
    _choice(hass_storage, False)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    write = _Write(updates, monkeypatch)
    write.gates = [asyncio.Event(), asyncio.Event()]
    write.fail = fail
    on = await hass_ws_client(hass)
    off = await hass_ws_client(hass)
    reader = await hass_ws_client(hass)

    await on.send_json_auto_id({"type": f"{DOMAIN}/panel_updates/set", "enabled": True})
    await _until(lambda: write.started == 1)
    _agree(await _views(hass, reader, hass_storage, updates, porch), False)
    await off.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": False}
    )
    await asyncio.sleep(0.01)
    # Nothing is saved yet, so nothing has changed.
    _agree(await _views(hass, reader, hass_storage, updates, porch), False)

    write.gates[0].set()
    assert (await on.receive_json())["success"] is not fail[0]
    await _until(lambda: write.started == 2)
    # The first request alone is settled: on if it was saved.
    _agree(await _views(hass, reader, hass_storage, updates, porch), not fail[0])

    write.gates[1].set()
    assert (await off.receive_json())["success"] is not fail[1]
    await hass.async_block_till_done()
    _agree(await _views(hass, reader, hass_storage, updates, porch), after)

    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == (["1.2.0"] if after else [])


async def test_the_first_choice_waits_for_the_owners_save(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No panel yet, so nothing is decided; the owner turns it off.
    porch = _Panel("b", "Porch", "1.1.0", None)
    porch.log = []
    setup_test_component_platform(hass, "update", [porch])
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    write = _Write(updates, monkeypatch)
    write.gates = [asyncio.Event()]
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": False}
    )
    await _until(lambda: write.started == 1)

    # A new install's first panel arrives while that save is under way.
    _entry(hass, dt_util.utcnow())
    updates.add(porch.entry_id, porch)
    await asyncio.sleep(0.01)

    write.gates[0].set()
    assert (await client.receive_json())["success"] is True
    await hass.async_block_till_done()
    # The owner's choice, not the new-install default.
    _agree(await _views(hass, client, hass_storage, updates, porch), False)


async def test_requests_queued_behind_a_save_are_each_shown_as_saved(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Store keeps only the newest data waiting for its write, so two requests
    # queued behind a held write must not share one: each answers with what
    # was saved for it.
    _choice(hass_storage, False)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    write = _Write(updates, monkeypatch)
    write.gates = [asyncio.Event(), asyncio.Event(), asyncio.Event()]
    clients = [await hass_ws_client(hass) for _ in range(4)]
    reader = clients.pop()
    requests = [True, False, True]

    for client, enabled in zip(clients, requests, strict=True):
        await client.send_json_auto_id(
            {"type": f"{DOMAIN}/panel_updates/set", "enabled": enabled}
        )
        await _until(lambda: write.started == 1)
        await asyncio.sleep(0.01)

    for index, (client, enabled) in enumerate(zip(clients, requests, strict=True)):
        write.gates[index].set()
        assert (await client.receive_json())["result"]["enabled"] is enabled
        _agree(await _views(hass, reader, hass_storage, updates, porch), enabled)
    assert write.started == 3


async def test_a_first_choice_that_cannot_be_saved_waits_for_the_next_panel(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _entry(hass, dt_util.utcnow())
    porch = _Panel("b", "Porch", "1.1.0", None)
    porch.log = []
    setup_test_component_platform(hass, "update", [porch])
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    # The first choice is made while Panel Assistant sets up, and its save fails.
    with monkeypatch.context() as patch:
        patch.setattr(module.Store, "_async_write_data", _failing_write)
        await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    assert "Could not save whether to update panels automatically" in caplog.text
    # Set up all the same: nothing saved, so nothing decided or running.
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"]["enabled"] is False
    assert STORAGE_KEY not in hass_storage

    # The next panel to arrive decides it again, and that is saved.
    updates.add(porch.entry_id, porch)
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    _agree(await _views(hass, client, hass_storage, updates, porch), True)


async def _failing_write(_store: Any, _data: dict[str, Any]) -> None:
    raise OSError("storage unavailable")


class _SentPanel(_Panel):
    """A panel whose install goes as far as ``outcome`` says.

    ``unproven``: the build was sent and the panel never showed it runs it.
    ``refused``: the build was sent and the panel refused it.
    ``unsent``: the install failed before anything left Home Assistant.
    (``offline`` in the tables below is a panel that is never asked at all.)
    """

    outcome: str | None = None

    async def async_install(self, version: str | None, backup: bool, **_: Any) -> None:
        self.installs.append(str(self.latest_version))
        if self.outcome is None:
            self._attr_installed_version = self.latest_version
            return
        if self.outcome == "unsent":
            raise HomeAssistantError("The panel is busy with another operation")
        target = str(self.latest_version)
        submission = await async_record_apk_submission(
            self.hass,
            self.entry_id,
            target,
            ReleaseArtifact(
                f"v{target}", target, "a.apk", "https://x.invalid", "0" * 64
            ),
        )
        if self.outcome == "refused":
            await submission.refuse()
            raise HomeAssistantError("The panel refused the update")
        if self.outcome == "in-flight":
            # Sent, and the panel is still installing it: no failure, no Repair.
            assert self.gate is not None
            await self.gate.wait()
            await submission.discard()
            self._attr_installed_version = self.latest_version
            return
        # As the real install does: the failure is saved with the Repair.
        error = HomeAssistantError("The panel update did not complete")
        await async_record_update_failure(
            self.hass,
            self.entry_id,
            self.panel_name(),
            target,
            error,
            apk_attempt_scoped=True,
        )
        raise error


async def _three(
    hass: HomeAssistant, hass_storage: dict[str, Any], first: str | None
) -> tuple[PanelUpdates, list[_SentPanel]]:
    """Three panels offered 1.1.0; the first, Attic, ends its install as ``first``."""
    _choice(hass_storage, True)
    panels = [
        _SentPanel(entry_id, name, "1.0.0", "1.1.0")
        for entry_id, name in (("a", "Attic"), ("g", "Garage"), ("p", "Porch"))
    ]
    for panel in panels:
        MockConfigEntry(
            domain=DOMAIN,
            entry_id=panel.entry_id,
            title=panel.panel_name(),
            data={CONF_ADDRESS: "192.0.2.10"},
        ).add_to_hass(hass)
    if first == "offline":
        panels[0].offline = True
    else:
        panels[0].outcome = first
    updates, _ = await _fleet(hass, *panels)
    return updates, panels


@pytest.mark.parametrize(
    ("first", "others_installed"),
    [("unproven", False), ("refused", True), ("unsent", True), ("offline", True)],
)
async def test_only_a_build_a_panel_was_sent_and_did_not_prove_stops_the_others(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: Any,
    first: str,
    others_installed: bool,
) -> None:
    _, (attic, garage, porch) = await _three(hass, hass_storage, first)
    expected = ["1.1.0"] if others_installed else []
    assert attic.installs == ([] if first == "offline" else ["1.1.0"])
    assert (garage.installs, porch.installs) == (expected, expected)
    if others_installed:
        return

    # Nothing unattended starts it again: not a state write, not the retry timer.
    attic.outcome = None
    freezer.tick(RETRY_AFTER + 1)
    async_fire_time_changed(hass)
    for panel in (attic, garage, porch):
        panel.async_write_ha_state()
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0"]
    assert (garage.installs, porch.installs) == ([], [])


async def test_an_unproven_build_still_stops_the_others_after_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    assert (garage.installs, porch.installs) == ([], [])

    # A restart or a reload keeps neither the pass nor the open reports in memory.
    hass.data[DOMAIN].pop(DATA_PANEL_UPDATES)
    hass.data.pop(_DATA_KEY)
    await async_setup_panel_updates(hass)
    again = module.async_get_panel_updates(hass)
    assert again is not None
    attic.outcome = None
    for panel in (garage, porch):
        again.add(panel.entry_id, panel)
        panel.async_write_ha_state()
    await hass.async_block_till_done()
    assert (garage.installs, porch.installs) == ([], [])
    again.add(attic.entry_id, attic)
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0"]
    assert (garage.installs, porch.installs) == ([], [])


@pytest.mark.parametrize("ending", ["owner-clears", "panel-removed", "new-build"])
async def test_the_others_continue_once_the_unproven_build_is_dealt_with(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    ending: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updates, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    assert (garage.installs, porch.installs) == ([], [])
    attic.outcome = None

    if ending == "owner-clears":
        await async_clear_failure(hass, panel_failure_issue_id("update:a"))
        installed = "1.1.0"
    elif ending == "panel-removed":
        updates.remove("a", attic)
        await hass.async_block_till_done()
        assert (garage.installs, porch.installs) == ([], [])
        # Even if report cleanup has not happened, removal itself ends the hold.
        monkeypatch.setattr(
            "custom_components.panel_assistant.async_delete_entry_issues", AsyncMock()
        )
        await hass.config_entries.async_remove("a")
        installed = "1.1.0"
    else:
        # A different declared build is not the one the panel failed to prove.
        for panel in (garage, porch):
            panel._attr_latest_version = "1.1.1"
            panel.async_write_ha_state()
        installed = "1.1.1"
    await hass.async_block_till_done()
    assert (garage.installs, porch.installs) == ([installed], [installed])


async def _comes_back_on_a_newer_build(hass: HomeAssistant, attic: _SentPanel) -> None:
    """The owner installs a newer release there, and the panel comes back on it."""
    attic._attr_installed_version = attic._attr_latest_version = "1.2.0"
    newer = ReleaseArtifact("v1.2.0", "1.2.0", "a.apk", "https://x.invalid", "2" * 64)
    await async_record_apk_submission(hass, "a", "1.2.0", newer)
    await async_record_update_bundle(
        hass, "a", "1.2.0", artifact_record(newer), app_verified=True
    )
    await async_clear_update_failure_if_installed(
        hass,
        "a",
        "1.2.0",
        950,
        verified_success=True,
        app_completed=True,
        webview_completed=True,
        installed_package=PACKAGE_ID,
        verified_successor=True,
        verified_stable_code=950,
        installed_artifact=newer,
    )
    await hass.async_block_till_done()


async def test_a_newer_build_proven_on_the_held_panel_lets_the_others_have_the_older(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A decision, not a consequence: no panel has shown it runs the older build."""
    _, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    assert (garage.installs, porch.installs) == ([], [])
    await _comes_back_on_a_newer_build(hass, attic)
    assert (garage.installs, porch.installs) == (["1.1.0"], ["1.1.0"])


@pytest.mark.parametrize("sent", [False, True], ids=["not-downloaded", "unanswered"])
async def test_a_newer_update_still_failed_keeps_its_repair_but_not_the_older_hold(
    hass: HomeAssistant, hass_storage: dict[str, Any], sent: bool
) -> None:
    """The panel runs 1.2.0: that settles 1.1.0, and says nothing about 1.3.0."""
    _, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    if sent:
        newest = ReleaseArtifact("v1.3.0", "1.3.0", "a.apk", "https://x", "3" * 64)
        await async_record_apk_submission(hass, "a", "1.3.0", newest)
    await async_record_update_failure(
        hass, "a", "Attic", "1.3.0", HomeAssistantError("The update failed")
    )
    assert (garage.installs, porch.installs) == ([], [])
    await _comes_back_on_a_newer_build(hass, attic)
    assert (garage.installs, porch.installs) == (["1.1.0"], ["1.1.0"])

    issue_id = panel_failure_issue_id("update:a")
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert "1.3.0" in await async_support_report(hass, issue_id)
    held = (await async_unproven_app_builds(hass, ["a"])).get("a", set())
    assert {build.version for build in held} == ({"1.3.0"} if sent else set())

    # The panel is read on 1.3.0 at last, which ends all of it.
    await async_clear_update_failure_if_installed(
        hass,
        "a",
        "1.3.0",
        990,
        installed_package=PACKAGE_ID,
        verified_stable_code=990,
        app_completed=True,
        webview_completed=True,
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert not (await async_unproven_app_builds(hass, ["a"])).get("a")


@pytest.mark.parametrize(
    "earlier", ["refused", "webview-unfinished", "names-no-build", "refused-twin"]
)
async def test_a_repair_kept_for_a_newer_update_stays_until_the_panel_runs_that(
    hass: HomeAssistant, hass_storage: dict[str, Any], earlier: str
) -> None:
    """What the running build settled cannot end the newer update's Repair later."""
    await _three(hass, hass_storage, "unproven")
    sent, newest, twin = (
        ReleaseArtifact(f"v{name}", name, "a.apk", "https://x", digit * 64)
        for name, digit in (("1.2.0", "2"), ("1.3.0", "3"), ("1.2.0", "4"))
    )
    # The same release built again: only its hash tells it from the one that runs.
    before = twin if earlier == "refused-twin" else sent
    if earlier.startswith("refused"):
        error: Exception = PanelInstallFailureError("Attic", "no_space", "No space")
    else:
        error = HomeAssistantError("The WebView update is unfinished")
    failures = [
        ("1.2.0", before, error, not earlier.startswith("refused")),
        ("1.3.0", newest, HomeAssistantError("The download failed"), False),
    ]
    if earlier == "names-no-build":
        failures = [failures[1], (None, None, HomeAssistantError("It stopped"), False)]
    for name, artifact, failure, app_verified in failures:
        await async_record_update_failure(
            hass,
            "a",
            "Attic",
            name,
            failure,
            artifact=artifact_record(artifact) if artifact else None,
            app_verified=app_verified,
            observed_before=None if name else ("1.0.0", 800),
        )
    await async_record_apk_submission(hass, "a", "1.2.0", sent)

    async def runs(version: str, code: int, installed: Any = None) -> bool:
        """Read the panel; whether its update Repair is still there."""
        if installed is not None:
            await async_record_update_bundle(
                hass, "a", version, artifact_record(installed), app_verified=True
            )
        await async_clear_update_failure_if_installed(
            hass,
            "a",
            version,
            code,
            installed_package=PACKAGE_ID,
            installed_artifact=installed,
            verified_stable_code=code,
            app_completed=True,
            webview_completed=True,
        )
        issue_id = panel_failure_issue_id("update:a")
        return ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    # The install proves the file it sent, and later polls only a version.
    assert await runs("1.2.0", 950, installed=sent)
    saved = []
    for _ in range(3):
        issue_id = panel_failure_issue_id("update:a")
        assert "1.3.0" in await async_support_report(hass, issue_id)
        assert not await async_unproven_app_builds(hass, ["a"])
        saved.append((await _failure_store(hass).load())[issue_id])
        assert await runs("1.2.0", 950)
    # Only the first reading had anything to settle, so only it was saved.
    assert saved[0] is saved[1] is saved[2]
    assert not await runs("1.3.0", 990)


async def test_a_build_unproven_again_after_the_owner_cleared_it_stops_the_others_again(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: Any
) -> None:
    _, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    # The others are away while the owner clears the Repair and it is retried.
    for panel in (garage, porch):
        panel.offline = True
        panel.async_write_ha_state()
    issue_id = panel_failure_issue_id("update:a")
    await async_clear_failure(hass, issue_id)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    freezer.tick(RETRY_AFTER + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert attic.installs == ["1.1.0", "1.1.0"]

    for panel in (garage, porch):
        panel.offline = False
        panel.async_write_ha_state()
    await hass.async_block_till_done()
    assert (garage.installs, porch.installs) == ([], [])


async def test_a_build_sent_again_after_the_owner_cleared_it_holds_the_others_in_flight(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    updates, (attic, garage, porch) = await _three(hass, hass_storage, "unproven")
    await updates.async_set_enabled(False)
    issue_id = panel_failure_issue_id("update:a")
    await async_clear_failure(hass, issue_id)
    ir.async_delete_issue(hass, DOMAIN, issue_id)

    # The owner installs it again by hand, and the panel is still installing it.
    attic.outcome, attic.gate = "in-flight", asyncio.Event()
    again = hass.async_create_task(
        hass.services.async_call(
            "update", "install", {"entity_id": attic.entity_id}, blocking=True
        )
    )
    await asyncio.sleep(0.05)
    assert attic.installs == ["1.1.0", "1.1.0"]
    attic._attr_in_progress = True
    await updates.async_set_enabled(True)
    await asyncio.sleep(0.05)
    assert (garage.installs, porch.installs) == ([], [])

    attic.gate.set()
    await again
    updates.poke()
    await hass.async_block_till_done()
    assert (garage.installs, porch.installs) == (["1.1.0"], ["1.1.0"])


async def test_same_version_with_a_different_signed_apk_is_not_held(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    updates, (_, garage, porch) = await _three(hass, hass_storage, "unproven")
    assert (garage.installs, porch.installs) == ([], [])
    garage.sha256 = "1" * 64
    updates.poke()
    await hass.async_block_till_done()
    assert garage.installs == ["1.1.0"]
    assert porch.installs == []


async def test_a_pass_that_cannot_read_the_saved_reports_does_not_end_all_passes(
    hass: HomeAssistant, hass_storage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    read = updates._async_read_unproven
    monkeypatch.setattr(
        updates, "_async_read_unproven", AsyncMock(side_effect=OSError("disk"))
    )
    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == []

    # The storage is readable again: the next thing to wake it runs a pass.
    monkeypatch.setattr(updates, "_async_read_unproven", read)
    porch.async_write_ha_state()
    updates.poke()
    await hass.async_block_till_done()
    assert porch.installs == ["1.2.0"]


async def test_owner_can_turn_off_while_the_pass_waits_for_reports(
    hass: HomeAssistant, hass_storage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _choice(hass_storage, True)
    MockConfigEntry(domain=DOMAIN, entry_id="b", title="Porch").add_to_hass(hass)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    entered = asyncio.Event()
    read = updates._async_read_unproven

    async def read_reports() -> None:
        entered.set()
        await read()

    monkeypatch.setattr(updates, "_async_read_unproven", read_reports)
    async with _failure_store(hass).lock:
        porch._attr_latest_version = "1.2.0"
        porch.async_write_ha_state()
        await entered.wait()
        await updates.async_set_enabled(False)
    await hass.async_block_till_done()
    assert porch.installs == []

    await updates.async_set_enabled(True)
    await hass.async_block_till_done()
    assert porch.installs == ["1.2.0"]


async def test_the_setting_names_the_panel_that_stops_the_others(
    hass: HomeAssistant, hass_ws_client: Any, hass_storage: dict[str, Any]
) -> None:
    updates, _ = await _three(hass, hass_storage, "unproven")
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "stopped_by": ["Attic"],
    }

    # Turned off, nothing is being installed, so nothing is stopped.
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": False}
    )
    assert (await client.receive_json())["result"] == {
        "enabled": False,
        "stopped_by": [],
    }

    # Read from the saved report each time, not from the last pass.
    await updates.async_set_enabled(True)
    await async_clear_failure(hass, panel_failure_issue_id("update:a"))
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"]["stopped_by"] == []


@pytest.mark.parametrize("change", ["new-version", "same-label-new-apk"])
async def test_the_setting_does_not_report_a_hold_for_a_different_offer(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    change: str,
) -> None:
    updates, (_, garage, porch) = await _three(hass, hass_storage, "unproven")
    client = await hass_ws_client(hass)
    for panel in (garage, porch):
        if change == "new-version":
            panel._attr_latest_version = "1.1.1"
        else:
            panel.sha256 = "1" * 64
    # Read while the replacement is still on offer; no state write starts it.
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "stopped_by": [],
    }
    assert (garage.installs, porch.installs) == ([], [])
    updates.poke()
    await hass.async_block_till_done()
    version = "1.1.1" if change == "new-version" else "1.1.0"
    assert (garage.installs, porch.installs) == ([version], [version])


@pytest.mark.parametrize("older_repair", [False, True])
async def test_a_delivery_still_in_flight_is_not_reported_as_a_stop(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_storage: dict[str, Any],
    older_repair: bool,
) -> None:
    # Off while the fleet is built: an install held open would hold the setup too.
    _choice(hass_storage, False)
    panels = [
        _SentPanel(entry_id, name, "1.0.0", "1.1.0")
        for entry_id, name in (("a", "Attic"), ("g", "Garage"), ("p", "Porch"))
    ]
    for panel in panels:
        MockConfigEntry(
            domain=DOMAIN,
            entry_id=panel.entry_id,
            title=panel.panel_name(),
            data={CONF_ADDRESS: "192.0.2.10"},
        ).add_to_hass(hass)
    attic, garage, porch = panels
    attic.outcome, attic.gate = "in-flight", asyncio.Event()
    updates, _ = await _fleet(hass, *panels)
    if older_repair:
        # An earlier failure, before anything was sent, left Attic's Repair.
        ir.async_create_issue(
            hass,
            DOMAIN,
            panel_failure_issue_id("update:a"),
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="installer_failure_transport_failed",
        )
        # The owner starts the install by hand: the automatic pass skips a
        # panel whose Repair stands.
        hass.async_create_task(
            hass.services.async_call(
                "update", "install", {"entity_id": attic.entity_id}, blocking=True
            )
        )
    await updates.async_set_enabled(True)
    for _ in range(100):
        if attic.installs:
            break
        await asyncio.sleep(0)
    await asyncio.sleep(0.05)

    # The others wait their turn, and nothing tells the owner to look for a Repair.
    assert (garage.installs, porch.installs) == ([], [])
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {
        "enabled": True,
        "stopped_by": [],
    }

    attic.gate.set()
    if older_repair:
        ir.async_delete_issue(hass, DOMAIN, panel_failure_issue_id("update:a"))
    await hass.async_block_till_done()
    assert [panel.installs for panel in panels] == [["1.1.0"]] * 3


async def test_automatic_updates_wait_for_room_and_then_go_ahead(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    trust: None,
    key: Any,
) -> None:
    report = PropertyMock(return_value=StorageUsage(1, None, None, {}, 1))
    monkeypatch.setattr(HaPaneldDataUpdateCoordinator, "reported_storage_usage", report)
    _choice(hass_storage, True)
    await async_setup_panel_updates(hass)
    updates = module.async_get_panel_updates(hass)
    assert updates is not None
    github, _ = _public_pool(key, monkeypatch, [("1.1.0", 900, (5, 5))])
    entity, _ = await _panel(
        hass, monkeypatch, github, installed=("1.0.0", 800), with_feed=False
    )
    answering(entity)
    pins: list[Any] = []

    async def record(_call: Any) -> None:
        pins.append(stable_retry_artifact.get())

    hass.services.async_register("update", "install", record)
    updates.add(entity._entry_id, entity)
    await hass.async_block_till_done()
    entity._handle_coordinator_update()
    await hass.async_block_till_done()
    assert pins == []

    # A panel that just restarted has not measured yet: that is not room.
    report.return_value = None
    entity._handle_coordinator_update()
    await hass.async_block_till_done()
    assert pins == []

    report.return_value = StorageUsage(1, None, None, {}, 10**9)
    entity._handle_coordinator_update()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [pin[1].version for pin in pins] == ["1.1.0"]
