# ruff: noqa: F401, F811 -- imported fixtures are also test arguments.
"""Update every panel automatically when Panel Assistant offers a newer app.

The installer goes through Home Assistant's ``update.install`` service, as
Update all does: one panel at a time, a panel that comes back catches up, a
failure is left to the panel's Repair, and the setting's first value depends
on whether the install already had panels.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
from custom_components.panel_assistant.const import DOMAIN, LOADED_AT
from custom_components.panel_assistant.panel_updates import (
    RETRY_AFTER,
    STORAGE_KEY,
    PanelUpdates,
    async_setup_panel_updates,
)
from custom_components.panel_assistant.repairs_failure import (
    RetrySafetyHold,
    panel_failure_issue_id,
)
from custom_components.panel_assistant.update_offer import stable_retry_artifact

from .test_update_candidate_selection import (
    _add_feed,
    _panel,
    _public_pool,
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
        # The offered build's versionCode.
        self.code = 900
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
        return str(latest), _artifact(str(latest), self.code)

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


def _artifact(version: str, code: int) -> Any:
    return SimpleNamespace(
        tag=f"v{version}",
        version=version,
        descriptor=SimpleNamespace(version_code=code),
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
        translation_key="installer_failure",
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


async def test_a_release_published_while_running_waits_for_the_owner(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.0", "1.1.0")
    await _fleet(hass, porch)
    assert porch.installs == ["1.1.0"]
    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == ["1.1.0"]


async def test_owner_turns_it_on_and_off(
    hass: HomeAssistant, hass_ws_client: Any, hass_storage: dict[str, Any]
) -> None:
    _choice(hass_storage, False)
    await _fleet(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel_updates"})
    assert (await client.receive_json())["result"] == {"enabled": False}
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/panel_updates/set", "enabled": True}
    )
    assert (await client.receive_json())["result"] == {"enabled": True}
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
    # The offer was refreshed between the pass choosing it and the install.
    stale = replace(offer[1], tag="v1.0.5", version="1.0.5")
    token = stable_retry_artifact.set((entity._entry_id, stale))
    try:
        with pytest.raises(RetrySafetyHold, match="retry_release_changed"):
            await entity.async_install(None, False)
    finally:
        stable_retry_artifact.reset(token)
    client.async_stage_apk.assert_not_awaited()


async def test_a_newer_app_waits_for_the_panel_assistant_update_it_pairs_with(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Current at load; a release newer than Panel Assistant arrives in the run.
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.1.0", None)
    updates, _ = await _fleet(hass, porch)
    porch._attr_latest_version = "1.2.0"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == []

    # Panel Assistant 1.2.0 loads, adding the panel's update again: the
    # paired app is installed.
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "1.2.0")
    monkeypatch.setattr(update_policy, "PAIRED_APP", ("1.2.0", 900))
    updates.add(porch.entry_id, porch)
    await hass.async_block_till_done()
    assert porch.installs == ["1.2.0"]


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
    ("target", "installed"),
    [("1.0.7", False), ("1.1.0", True), ("1.2.0", False)],
)
async def test_only_the_app_paired_with_panel_assistant_is_installed(
    hass: HomeAssistant, hass_storage: dict[str, Any], target: str, installed: bool
) -> None:
    # A panel current at load; a release arrives while Panel Assistant 1.1.0
    # runs, however late its catalogue was read. Only the paired 1.1.0 goes on.
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.6", None)
    await _fleet(hass, porch)
    porch._attr_latest_version = target
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == ([target] if installed else [])


async def test_an_app_only_release_sharing_the_version_stays_for_the_owner(
    hass: HomeAssistant, hass_storage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Panel Assistant 1.1.0 declares app build 1.1.0 (900); an app-only
    # release later takes the same version with build 901.
    _choice(hass_storage, True)
    porch = _Panel("b", "Porch", "1.0.6", "1.1.0")
    porch.code = 901
    await _fleet(hass, porch)
    assert porch.installs == []

    # A Panel Assistant release that declares no app installs nothing.
    monkeypatch.setattr(update_policy, "PAIRED_APP", None)
    porch.code = 900
    porch._attr_latest_version = "1.1.0 build 900"
    porch.async_write_ha_state()
    await hass.async_block_till_done()
    assert porch.installs == []
