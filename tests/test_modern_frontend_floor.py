"""A panel's renderer against Home Assistant's modern frontend floor."""

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import hass_frontend
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.panel_assistant.client import PanelInstallStatus
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.frontend_floor import (
    _read_served_floor,
    async_load_modern_floor,
    modern_floor,
    parse_modern_floor,
)
from custom_components.panel_assistant.webview import parse_webview

from .test_integration import HEALTH, STATUS, _entry

FIXTURES = Path(__file__).parent / "fixtures" / "frontend"
CLIENT = "custom_components.panel_assistant.client.HaPaneldClient"


def _fixture(version: str) -> str:
    return (FIXTURES / f"index-{version}.html").read_text()


@pytest.mark.parametrize(
    ("frontend", "chromium"),
    [("20260826.7", 129), ("20261125.5", 132), ("20250109.2", 109)],
)
def test_the_floor_is_the_first_chromium_major_the_real_test_admits(
    frontend: str, chromium: int
) -> None:
    floor = parse_modern_floor(_fixture(frontend))
    assert floor is not None
    assert floor.chromium == chromium
    assert floor.state(f"{chromium}.0.6834.0") == "above"
    assert floor.state(f"{chromium - 1}.0.6778.200") == "below"


@pytest.mark.parametrize(
    ("frontend", "firefox"), [("20260826.7", 131), ("20261125.5", 134)]
)
def test_a_bundled_geckoview_is_judged_as_firefox_by_the_same_test(
    frontend: str, firefox: int
) -> None:
    floor = parse_modern_floor(_fixture(frontend))
    assert floor is not None
    assert floor.minimum("gecko") == firefox
    assert floor.minimum("servo") is None
    assert floor.state(f"{firefox}.0", "gecko") == "above"
    assert floor.state(f"{firefox - 1}.0", "gecko") == "below"
    # An engine with no known user agent is never guessed at.
    assert floor.state(f"{firefox}.0", "servo") == "unknown"


def test_a_bundled_engine_draws_the_dashboard_in_place_of_the_webview() -> None:
    old_webview = "83.0.4103.106"
    assert _webview(old_webview).dashboard_engine == ("chromium", old_webview)
    bundled = _webview(old_webview, {"engine": "gecko", "version": "162.0"})
    assert bundled.dashboard_engine == ("gecko", "162.0")
    assert bundled.provider_engine_version == old_webview
    # An unreadable version leaves the bundled engine unjudged; the WebView
    # is never judged in its place.
    assert _webview(
        old_webview, {"engine": "gecko", "version": 162}
    ).dashboard_engine == (
        "gecko",
        None,
    )


def test_an_unreadable_test_or_engine_is_unknown_never_below() -> None:
    assert parse_modern_floor("<script>window.latestJS=!0</script>") is None
    # A test that admits every engine is not read as a floor of 1.
    assert (
        parse_modern_floor(
            "<script>isModern=/Chrome\\/\\d+/.test(navigator.userAgent)</script>"
        )
        is None
    )
    floor = parse_modern_floor(_fixture("20261125.5"))
    assert floor is not None
    for engine in (None, "", "unknown", "131 beta"):
        assert floor.state(engine) == "unknown"


def test_a_condition_it_cannot_read_is_unknown() -> None:
    html = _fixture("20261125.5")
    assert parse_modern_floor(html) is not None
    for tail in ("&&false", '&&"findLast"in Object.prototype'):
        changed = html.replace('&&"findLast"in Array.prototype', tail)
        assert changed != html
        assert parse_modern_floor(changed) is None


@pytest.mark.parametrize("override", ["development_repo", "development_pr"])
async def test_a_development_frontend_is_unknown(
    hass: HomeAssistant, override: str
) -> None:
    await async_load_modern_floor(hass, {"frontend": {override: 1}})
    assert modern_floor(hass) is None


def test_the_served_frontend_is_read_whatever_its_version() -> None:
    """The floor comes from the installed frontend, not a per-release constant."""
    html = (Path(hass_frontend.where()) / "index.html").read_text()
    served = _read_served_floor()
    assert served is not None
    assert served == parse_modern_floor(html)
    assert served.state(f"{served.chromium}.0.0.0") == "above"
    assert served.state(f"{served.chromium - 1}.0.0.0") == "below"


def test_a_missing_frontend_package_is_unknown() -> None:
    with patch(
        "homeassistant.components.frontend._frontend_root",
        side_effect=ImportError("hass_frontend"),
    ):
        assert _read_served_floor() is None


def _webview(engine_version: str | None, renderer: dict[str, Any] | None = None) -> Any:
    provider: dict[str, Any] = {"package": "com.android.webview"}
    if engine_version is not None:
        provider["engine_version"] = engine_version
    return parse_webview(
        {
            "renderer": renderer,
            "schema": 1,
            "supported": True,
            "eligible": False,
            "reason": "current",
            "provider": provider,
            "candidate": None,
            "transaction": None,
        }
    )


async def _status_attributes(
    hass: HomeAssistant, engine: str | None, renderer: dict[str, Any] | None = None
) -> Any:
    entry = _entry(hass)
    status = replace(STATUS, webview=_webview(engine, renderer))
    with (
        patch(f"{CLIENT}.async_get_health", AsyncMock(return_value=HEALTH)),
        patch(f"{CLIENT}.async_get_status", AsyncMock(return_value=status)),
        patch(
            f"{CLIENT}.async_get_panel_install_status",
            AsyncMock(
                return_value=PanelInstallStatus(running=False, component="ha-paneld")
            ),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        sensor = next(
            item
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == entry.entry_id
            and item.unique_id.endswith("_status")
        )
        state = hass.states.get(sensor.entity_id)
        assert state is not None
        return state.attributes


@pytest.mark.parametrize(("offset", "expected"), [(-1, "below"), (0, "above")])
async def test_the_status_sensor_reports_the_panel_engine_against_the_served_floor(
    hass: HomeAssistant, offset: int, expected: str
) -> None:
    served = _read_served_floor()
    assert served is not None
    engine = f"{served.chromium + offset}.0.6778.200"
    attributes = await _status_attributes(hass, engine)
    assert attributes["renderer_engine"] == engine
    assert attributes["modern_floor"] == served.chromium
    assert attributes["renderer_floor"] == expected


async def test_the_status_sensor_judges_a_bundled_engine_not_the_old_webview(
    hass: HomeAssistant,
) -> None:
    attributes = await _status_attributes(
        hass, "83.0.4103.106", {"engine": "gecko", "version": "162.0"}
    )
    assert attributes["renderer_engine"] == "gecko 162.0"
    served = _read_served_floor()
    assert served is not None
    assert attributes["modern_floor"] == served.minimum("gecko") != served.chromium
    assert attributes["renderer_floor"] == "above"


async def test_an_engine_the_panel_does_not_report_is_unknown(
    hass: HomeAssistant,
) -> None:
    attributes = await _status_attributes(hass, None)
    assert attributes["renderer_engine"] is None
    assert attributes["renderer_floor"] == "unknown"


async def test_a_frontend_without_a_readable_test_reports_unknown(
    hass: HomeAssistant,
) -> None:
    with patch(
        "custom_components.panel_assistant.frontend_floor._read_served_floor",
        return_value=None,
    ):
        attributes = await _status_attributes(hass, "100.0.0.0")
    assert attributes["modern_floor"] is None
    assert attributes["renderer_floor"] == "unknown"
    assert DOMAIN in hass.data
