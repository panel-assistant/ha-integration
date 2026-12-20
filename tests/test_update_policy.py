"""Admission of panel builds follows the running integration and native range."""

from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.update_policy import (
    build_allowed,
    policy_for,
    prereleases_allowed,
    version_allowed,
)


@pytest.mark.parametrize("pa_version", ["1.0.0", "1.0.0-rc1"])
def test_channel_follows_only_the_running_panel_assistant(pa_version: str) -> None:
    with patch(
        "custom_components.panel_assistant.update_policy.INTEGRATION_VERSION",
        pa_version,
    ):
        assert prereleases_allowed() is ("-" in pa_version)
        assert policy_for() == {
            "protocolMin": 5,
            "protocolMax": 5,
            "prerelease": "-" in pa_version,
        }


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


def test_unproven_pa_channel_never_widens_admission() -> None:
    with patch(
        "custom_components.panel_assistant.update_policy.INTEGRATION_VERSION", "unknown"
    ):
        assert not prereleases_allowed()


async def test_panel_options_offer_no_build_channel(hass: HomeAssistant) -> None:
    """The channel is Panel Assistant's own; a panel has no setting to widen it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="a" * 64,
        data={CONF_ADDRESS: "panel.local"},
        # Written by releases before 1.0.12; it must not widen the channel.
        options={"prerelease_panel_builds": True},
    )
    entry.add_to_hass(hass)
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    assert "updates" not in menu["menu_options"]
    with patch(
        "custom_components.panel_assistant.update_policy.INTEGRATION_VERSION", "1.0.0"
    ):
        assert not prereleases_allowed()
        assert policy_for()["prerelease"] is False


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
    # Before 1.0 any admitted build may replace the running one.
    assert version_allowed(candidate, code, "0.9.9", 990) is True
