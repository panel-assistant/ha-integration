"""Apps left over from a panel's previous setup are offered for removal."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import repairs_previous_apps as previous
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.transport_protocol import (
    CAPABILITY_MANAGEMENT,
)

LAUNCHER = {"pkg": "l.l", "label": "Launcher", "previous_setup": True}
COMPANION = {
    "pkg": "io.homeassistant.companion.android",
    "label": "Home Assistant",
    "previous_setup": True,
}
WEATHER = {"pkg": "com.example.weather", "label": "Weather", "previous_setup": False}


class FakePanel:
    """A panel session answering the two management requests."""

    def __init__(self, packages: list[dict[str, Any]], available: bool = True):
        self.packages = packages
        self.available = available
        self.fail: set[str] = set()
        self.uninstalled: list[str] = []
        self.session = SimpleNamespace(
            token="t1", capabilities=frozenset({CAPABILITY_MANAGEMENT})
        )

    async def manage(
        self, hass: HomeAssistant, session: Any, op: str, **fields: Any
    ) -> dict[str, Any]:
        if op == previous.MANAGE_PACKAGES:
            return {"packages": self.packages, "uninstall_available": self.available}
        assert op == previous.MANAGE_UNINSTALL
        pkg = fields["pkg"]
        self.uninstalled.append(pkg)
        if pkg in self.fail:
            raise HomeAssistantError("busy")
        self.packages = [p for p in self.packages if p["pkg"] != pkg]
        return {"ok": True, "result": "removed"}


@pytest.fixture
async def setup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> tuple[MockConfigEntry, FakePanel]:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    entry = MockConfigEntry(
        domain=DOMAIN, title="Kitchen", data={CONF_ADDRESS: "panel.local"}
    )
    entry.add_to_hass(hass)
    panel = FakePanel([LAUNCHER, COMPANION, WEATHER])
    monkeypatch.setattr(
        previous,
        "async_get_sessions",
        lambda _hass: {entry.entry_id: panel.session},
    )
    monkeypatch.setattr(previous, "async_manage", panel.manage)
    return entry, panel


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, previous.previous_apps_issue_id(entry.entry_id)
    )


async def _fix(hass_client: Any, issue_id: str, apps: list[str] | None) -> dict:
    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    flow = await response.json()
    if flow["type"] != "form" or apps is None:
        return flow
    response = await client.post(
        f"/api/repairs/issues/fix/{flow['flow_id']}", json={"apps": apps}
    )
    assert response.status == 200
    return await response.json()


async def test_offer_names_the_leftover_apps(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel]
) -> None:
    entry, _panel = setup
    await previous.async_check_previous_apps(hass, entry)
    issue = _issue(hass, entry)
    assert issue is not None and issue.is_fixable
    assert issue.translation_placeholders["apps"] == "Launcher, Home Assistant"


async def test_session_follow_checks_once_and_waits_for_setup(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel]
) -> None:
    entry, _panel = setup
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, previous.CONF_DEVICE_SETUP_OWED: "install"}
    )
    unsubscribe = previous.async_follow_previous_apps(hass, entry)
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None
    hass.config_entries.async_update_entry(entry, data={CONF_ADDRESS: "panel.local"})
    await hass.async_block_till_done()
    assert _issue(hass, entry) is not None
    unsubscribe()


async def test_an_established_panel_is_never_asked(
    hass: HomeAssistant,
    setup: tuple[MockConfigEntry, FakePanel],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry, panel = setup
    asked: list[str] = []
    manage = panel.manage

    async def counting(*args: Any, **fields: Any) -> dict[str, Any]:
        asked.append(args[2])
        return await manage(*args, **fields)

    monkeypatch.setattr(previous, "async_manage", counting)
    unsubscribe = previous.async_follow_previous_apps(hass, entry)
    hass.config_entries.async_update_entry(entry, title="Renamed")
    await hass.async_block_till_done()
    assert asked == [] and _issue(hass, entry) is None
    unsubscribe()


async def test_older_panel_without_flag_gets_no_offer(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel]
) -> None:
    entry, panel = setup
    panel.packages = [{"pkg": "l.l", "label": "Launcher"}]
    await previous.async_check_previous_apps(hass, entry)
    assert _issue(hass, entry) is None


async def test_no_offer_when_panel_cannot_uninstall(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel]
) -> None:
    entry, panel = setup
    panel.available = False
    await previous.async_check_previous_apps(hass, entry)
    assert _issue(hass, entry) is None


async def test_confirm_removes_selected_apps_and_clears_offer(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel], hass_client: Any
) -> None:
    entry, panel = setup
    await previous.async_check_previous_apps(hass, entry)
    issue_id = previous.previous_apps_issue_id(entry.entry_id)
    result = await _fix(hass_client, issue_id, ["l.l", COMPANION["pkg"]])
    assert result["type"] == "create_entry"
    assert panel.uninstalled == ["l.l", COMPANION["pkg"]]
    assert _issue(hass, entry) is None


async def test_kept_apps_are_not_offered_again(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel], hass_client: Any
) -> None:
    entry, panel = setup
    await previous.async_check_previous_apps(hass, entry)
    result = await _fix(
        hass_client, previous.previous_apps_issue_id(entry.entry_id), []
    )
    assert result["type"] == "create_entry"
    assert panel.uninstalled == []
    assert set(entry.options[previous.CONF_DISMISSED_PREVIOUS_APPS]) == {
        "l.l",
        COMPANION["pkg"],
    }
    await previous.async_check_previous_apps(hass, entry)
    assert _issue(hass, entry) is None


async def test_failed_removal_keeps_offer_and_retry_succeeds(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel], hass_client: Any
) -> None:
    entry, panel = setup
    panel.fail = {"l.l"}
    await previous.async_check_previous_apps(hass, entry)
    issue_id = previous.previous_apps_issue_id(entry.entry_id)
    result = await _fix(hass_client, issue_id, ["l.l", COMPANION["pkg"]])
    assert result["type"] == "abort"
    assert result["reason"] == "previous_apps_failed"
    assert result["description_placeholders"]["apps"] == "Launcher"
    assert _issue(hass, entry) is not None
    panel.fail = set()
    result = await _fix(hass_client, issue_id, ["l.l"])
    assert result["type"] == "create_entry"
    assert panel.uninstalled == ["l.l", COMPANION["pkg"], "l.l"]
    assert _issue(hass, entry) is None


async def test_only_listed_leftovers_are_ever_uninstalled(
    hass: HomeAssistant, setup: tuple[MockConfigEntry, FakePanel]
) -> None:
    entry, panel = setup
    panel.packages = [
        LAUNCHER,
        WEATHER,
        {"pkg": "io.panelassistant.android", "label": "PA", "previous_setup": True},
    ]
    flow = previous.RemovePreviousAppsFlow(entry.entry_id)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "forged"
    flow.issue_id = previous.previous_apps_issue_id(entry.entry_id)
    # A submission naming apps outside the panel's latest leftovers list.
    await flow.async_step_confirm(
        {"apps": ["l.l", WEATHER["pkg"], "io.panelassistant.android", "x.y"]}
    )
    assert panel.uninstalled == ["l.l"]
