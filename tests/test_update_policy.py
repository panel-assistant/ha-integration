"""Admission of panel builds follows the running integration and native range."""

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import update_policy
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.update_policy import (
    build_allowed,
    version_allowed,
)

from .config_flow_helpers import CURRENT_FORMAT


@pytest.mark.parametrize(
    "version,allow,expected",
    [
        ("1.0.0", False, True),
        ("1.0.0", True, True),
        ("1.0.0-rc1", False, False),
        ("1.0.0-rc1", True, True),
        ("dev-1234", False, False),
        ("dev-1234", True, False),
        ("", True, False),
        ("1.0.0\n", True, False),
        ("../1.0.0", True, False),
        ("a" * 65, True, False),
        ("1.0.0-rc1.", True, False),
        ("1.0.0-rc..1", True, False),
        ("1.0.0-01", True, False),
        ("1.0.0-rc1-2", True, True),
        (None, True, False),
        (123, True, False),
    ],
)
def test_build_channel_admission(version: str, allow: bool, expected: bool) -> None:
    assert build_allowed(version, 5, 5, allow_prerelease=allow) is expected


@pytest.mark.parametrize(
    "low,high,expected",
    [
        (5, 5, True),
        (1, 5, True),
        (5, 6, True),
        (4, 9, True),
        (1, 1, False),
        (3, 3, False),
        (2, 4, False),
        (4, 4, False),
        (6, 6, False),
        (None, None, False),
        (1, None, False),
        (None, 5, False),
        (0, 5, False),
        (-1, 5, False),
        (5, 1, False),
        (True, 5, False),
        (1, False, False),
        (1.0, 5, False),
        (1, "5", False),
        (1, 2**31, False),
        (2**31, 2**31, False),
    ],
)
def test_only_bounded_ordered_native_ranges_are_admitted(
    low: int | None, high: int | None, expected: bool
) -> None:
    assert build_allowed("1.0.0", low, high, allow_prerelease=True) is expected


@pytest.mark.parametrize(
    ("state", "integration_version"),
    [
        ("on", "1.1.0-rc1"),
        ("off", "1.1.0"),
        ("off", "1.1.0-rc1"),
        ("unknown", "1.1.0"),
        ("disabled", "1.1.0"),
    ],
)
async def test_offline_panel_updates_shows_store_state_without_saving(
    hass: HomeAssistant,
    state: str,
    integration_version: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The OptionsFlow displays the store's state and leaves entry options alone."""
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", integration_version)
    options = {"duck_players": False}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="a" * 64,
        data={CONF_ADDRESS: "panel.local"},
        options=options,
        **CURRENT_FORMAT,
    )
    entry.add_to_hass(hass)
    domain = "hacs" if state == "disabled" else "marketplace"
    store = MockConfigEntry(domain=domain)
    store.add_to_hass(hass)
    url = (
        f"/{domain}/repository?owner=panel-assistant&repository=ha-integration"
        "&category=integration"
    )
    registry = er.async_get(hass)
    if state == "disabled":
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=store.entry_id, identifiers={(domain, "1354504334")}
        )
        url = f"/config/devices/device/{device.id}"
        switch = registry.async_get_or_create(
            "switch",
            domain,
            "1354504334",
            config_entry=store,
            device_id=device.id,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        )
    elif state != "unknown":
        switch = registry.async_get_or_create(
            "switch", domain, "1354504334", config_entry=store
        )
        hass.states.async_set(switch.entity_id, state)
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    assert "updates" in menu["menu_options"]
    shown = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "updates"}
    )
    assert shown["type"] is FlowResultType.ABORT
    placeholders = shown["description_placeholders"]
    assert placeholders == {"store_url": url}
    reason = shown["reason"]
    if state == "off":
        strings = await async_get_translations(hass, "en", "options", {DOMAIN})
        key = f"component.{DOMAIN}.options.abort.{reason}"
        description = strings[key].format(**placeholders)
        assert description.startswith("Pre-releases are disabled in the store.")
        assert f"[Open Panel Assistant in the store]({url})" in description
        reminder = "pre-release panel builds until you install a stable version"
        assert (reminder in description) is (integration_version == "1.1.0-rc1")
    else:
        assert reason == f"store_prerelease_{state}"
    assert entry.options == options
    assert entry.data == {CONF_ADDRESS: "panel.local"}
    assert entry.unique_id == "a" * 64
    if state == "disabled":
        assert (
            registry.async_get(switch.entity_id).disabled_by
            is er.RegistryEntryDisabler.INTEGRATION
        )
        assert hass.states.get(switch.entity_id) is None


@pytest.mark.parametrize(
    ("candidate", "code", "expected"),
    [
        ("1.0.1", 120, True),
        ("1.0.0", 110, True),
        ("1.0.0", 111, True),
        ("0.9.11", 120, False),
        ("1.0.0-rc2", 120, False),
        ("1.0.0", 109, False),
    ],
    ids=[
        "newer-release",
        "same-build",
        "same-name-higher-code",
        "semantic-downgrade-release",
        "older-prerelease-of-the-installed-stable",
        "code-downgrade-release",
    ],
)
def test_a_release_never_takes_a_1_0_panel_backwards(
    candidate: str, code: int, expected: bool
) -> None:
    """Once a panel runs 1.0 a GitHub release older by name or build is refused."""
    assert version_allowed(candidate, code, "1.0.0", 110) is expected


@pytest.mark.parametrize("feed", [False, True], ids=["release", "feed"])
@pytest.mark.parametrize(
    ("installed", "candidate", "expected"),
    [
        ("0.9.9", "1.0.0-rc1", True),
        ("0.9.9", "1.0.11", True),
        ("0.9.9", "1.1.0-rc1", False),
        ("0.9.9", "1.1.0", False),
        ("0.9.9", "2.0.0", False),
        ("0.9.9", "0.9.11", True),
        ("1.0.0-beta1", "1.0.11", True),
        ("1.0.0-beta1", "1.1.0", False),
        ("1.0.0-rc1", "1.1.0-rc1", True),
        ("1.0.0", "1.1.0", True),
    ],
)
def test_a_pre_1_0_panel_goes_to_1_0_first(
    installed: str, candidate: str, expected: bool, feed: bool
) -> None:
    """App 1.1 supports nothing older than 1.0.0-rc1."""
    assert version_allowed(candidate, 2000, installed, 990, feed=feed) is expected
