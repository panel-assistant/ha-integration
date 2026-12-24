"""Panel Assistant 1.0 refuses a panel still on the old app id.

Setup, Repair and update direct the owner to manual recovery while the old
app remains installed.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.app_identity import LEGACY_PACKAGE_ID
from custom_components.panel_assistant.const import DOMAIN, SOURCE_USB_INSTALL

from . import config_flow_helpers
from .config_flow_helpers import DISCOVERY_HEALTH, DISCOVERY_ID, _start_step
from .config_flow_helpers import HEALTH as FLOW_HEALTH
from .patch_bindings import patch_everywhere
from .test_upgrade_repairs import CURRENT, _entry, _panel, _set_up

# The config-flow tests' network pin, so adding a panel never resolves DNS.
install_network_pin = config_flow_helpers.install_network_pin

# Builds older than the app-id move report no package; both are the old app.
OLD_APP_HEALTHS = pytest.mark.parametrize(
    "package", [LEGACY_PACKAGE_ID, None], ids=["old_id", "no_package"]
)


def _issues(hass: HomeAssistant, entry_id: str) -> set[str]:
    return {
        issue_id
        for (domain, issue_id) in ir.async_get(hass).issues
        if domain == DOMAIN and issue_id.endswith(f"_{entry_id}")
    }


@OLD_APP_HEALTHS
@pytest.mark.parametrize("source", [SOURCE_USER, SOURCE_USB_INSTALL])
async def test_setup_refuses_an_answering_old_app(
    hass: HomeAssistant, package: str | None, source: str
) -> None:
    """Adding a panel whose old app answers ends in the refusal, with no entry."""
    probe = AsyncMock()
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(return_value=replace(FLOW_HEALTH, package=package)),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe,
        ),
    ):
        if source == SOURCE_USER:
            form = await _start_step(hass, "add_panel")
            result = await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            )
        else:
            result = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_USB_INSTALL},
                data={CONF_ADDRESS: "panel.local"},
            )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "old_app_installed"
    assert hass.config_entries.async_entries(DOMAIN) == []
    probe.assert_not_awaited()


@OLD_APP_HEALTHS
async def test_a_configured_old_app_panel_gets_manual_recovery_guidance(
    hass: HomeAssistant, hass_read_only_user: Any, package: str | None
) -> None:
    """Core renders the recovery route and clears it when the new app answers."""
    entry = _entry(hass, hass_read_only_user.id)

    await _set_up(hass, entry, replace(CURRENT, package=package))

    refusal = ir.async_get(hass).async_get_issue(
        DOMAIN, f"old_app_needs_090_{entry.entry_id}"
    )
    assert refusal is not None
    assert not refusal.is_fixable
    assert refusal.translation_key == "old_app_needs_090"
    assert _issues(hass, entry.entry_id) == {f"old_app_needs_090_{entry.entry_id}"}

    placeholders = refusal.translation_placeholders or {}
    destination = placeholders["recovery_url"]
    assert refusal.learn_more_url == destination
    _assert_old_app_recovery_destination(destination)

    translations = await async_get_translations(hass, "en", "issues", {DOMAIN})
    guidance = translations[
        f"component.{DOMAIN}.issues.{refusal.translation_key}.description"
    ].format(**placeholders)
    assert f"]({destination})" in guidance
    steps = (
        "export settings",
        "Remove from this panel",
        "uninstalls the old app",
        "Add the panel",
        "Finish the panel's setup page",
        "submit the form in Home Assistant",
        "Import settings",
        "sign in to Home Assistant again",
        "reconnect the browser",
    )
    offsets = [guidance.index(step) for step in steps]
    assert offsets == sorted(offsets)

    with _panel(CURRENT):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    assert _issues(hass, entry.entry_id) == set()


async def test_updating_an_old_app_panel_installs_nothing(
    hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    """The update entity refuses before it looks for any way onto the panel."""
    entry = _entry(hass, hass_read_only_user.id)
    old = replace(CURRENT, package=LEGACY_PACKAGE_ID)
    await _set_up(hass, entry, old)
    registry = er.async_get(hass)
    entity_id = next(
        item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.domain == "update"
    )
    entity = hass.data["update"].get_entity(entity_id)

    route = AsyncMock(side_effect=AssertionError("no install route is looked for"))
    with (
        _panel(old),
        patch.object(type(entity), "_async_install_route", route),
        pytest.raises(HomeAssistantError) as raised,
    ):
        await entity.async_install(None, False)

    assert raised.value.translation_key == "old_app_needs_090"
    guidance = str(raised.value)
    steps = (
        "export settings",
        "uninstall the old app",
        "add the panel again",
        "import settings",
        "sign in again",
    )
    offsets = [guidance.index(step) for step in steps]
    assert offsets == sorted(offsets)
    route.assert_not_awaited()


async def test_adding_a_moving_panel_again_still_repairs_its_address(
    hass: HomeAssistant,
) -> None:
    """A panel the owner already has is moved to its new address, not refused."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="alpha",
        unique_id=DISCOVERY_ID,
        data={CONF_ADDRESS: "192.168.1.50", "installation_identity": True},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(DISCOVERY_HEALTH, package=LEGACY_PACKAGE_ID)),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == "panel.local"


@pytest.mark.parametrize("old_app", [True, False])
async def test_old_app_panel_without_a_route_gets_only_the_refusal(
    hass: HomeAssistant, hass_read_only_user: Any, old_app: bool
) -> None:
    """The no-route Repair would contradict the old-app refusal, so it goes."""
    from custom_components.panel_assistant.repairs_update_route import (
        async_reconcile_update_route_issue,
        no_update_route_issue_id,
    )

    entry = _entry(hass, hass_read_only_user.id)
    health = replace(CURRENT, package=LEGACY_PACKAGE_ID) if old_app else CURRENT
    await _set_up(hass, entry, health)
    entity_id = next(
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "update"
    )
    entity = hass.data["update"].get_entity(entity_id)
    issue_id = no_update_route_issue_id(entry.entry_id)
    # One left from before the panel was seen running the old app.
    async_reconcile_update_route_issue(hass, entry, has_route=False, status=None)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    entity._async_reconcile_route_issue(has_route=False)
    assert (ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None) == old_app


_TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components/panel_assistant/translations"
)

# These locales intentionally retain the reviewed English recovery instructions.
_RECOVERY_ENGLISH_LOCALES = {"en", "sv", "da", "pt", "nb", "ro", "hu", "zh-Hant", "fi"}


@pytest.mark.parametrize(
    "language", sorted(path.stem for path in _TRANSLATIONS.glob("*.json"))
)
async def test_old_app_recovery_links_survive_core_localization(
    hass: HomeAssistant, language: str
) -> None:
    """Core's localized setup and Repair templates keep the manual recovery link."""
    assert await async_setup_component(hass, DOMAIN, {})
    prefix = f"component.{DOMAIN}"
    setup = await async_get_translations(hass, language, "config", {DOMAIN})
    english_setup = await async_get_translations(hass, "en", "config", {DOMAIN})
    key = f"{prefix}.config.abort.old_app_installed"
    text = setup[key]
    assert "]({old_app_help_url})" in text
    assert "0.9.0" not in text
    assert (text == english_setup[key]) == (language in _RECOVERY_ENGLISH_LOCALES)
    # A form error is plain text, so it names an address and not a link.
    error = setup[f"{prefix}.config.error.old_app_installed"]
    assert "{old_app_help_address}" in error
    assert "](" not in error
    issues = await async_get_translations(hass, language, "issues", {DOMAIN})
    key = f"{prefix}.issues.old_app_needs_090.description"
    description = issues[key]
    assert "]({recovery_url})" in description
    assert LEGACY_PACKAGE_ID not in description
    assert "0.9.0" not in description


def _assert_old_app_recovery_destination(destination: str) -> None:
    url = urlsplit(destination)
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "panel-assistant.io",
        "/go/repair",
    )
    assert parse_qs(url.query).get("issue") == ["old_app_needs_090"]


@OLD_APP_HEALTHS
async def test_the_old_app_abort_carries_its_help_link(
    hass: HomeAssistant, package: str | None
) -> None:
    """The abort and the add form both fill the help link their text names."""
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        AsyncMock(return_value=replace(FLOW_HEALTH, package=package)),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
    assert result["reason"] == "old_app_installed"
    destination = result["description_placeholders"]["old_app_help_url"]
    _assert_old_app_recovery_destination(destination)
    assert form["description_placeholders"]["old_app_help_url"] == destination
    _assert_old_app_recovery_destination(
        "https://" + form["description_placeholders"]["old_app_help_address"]
    )
