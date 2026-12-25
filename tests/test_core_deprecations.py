"""Home Assistant's own reports must reach the check that fails the suite."""

from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import deprecation
from pytest_homeassistant_custom_component.common import MockModule, mock_integration

from . import CORE_DEPRECATIONS

# One report from each part of Home Assistant that can blame an integration. Its
# own code writes the message, so new wording fails here instead of hiding.
REPORTS = {
    "deprecated constant": """
from homeassistant.helpers.deprecation import (
    DeprecatedConstant, check_if_deprecated_constant
)
old = DeprecatedConstant(1, "new", "2099.1")
check_if_deprecated_constant("OLD", {"__name__": "core", "_DEPRECATED_OLD": old})
""",
    "deprecated function": """
from homeassistant.helpers.deprecation import deprecated_function
deprecated_function("new")(lambda: None)()
""",
    "incorrect use": """
from homeassistant.helpers.frame import report_usage
report_usage("does something old", breaks_in_ha_version="2099.1")
""",
    "incorrect use by domain": """
from homeassistant.helpers.frame import report_usage
report_usage("does something old", integration_domain=DOMAIN)
""",
    "blocking call": """
from homeassistant.util.loop import raise_for_blocking_call
raise_for_blocking_call(open, strict=False)
""",
    "flow": """
from homeassistant.data_entry_flow import FlowHandler
class Flow(FlowHandler):
    pass
flow = Flow()
flow.hass = hass
flow.flow_id = flow.handler = "example"
flow.async_show_progress(step_id="example", progress_action="example")
""",
    "entity": """
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
class Example(SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = "example"
    _attr_native_value = 1
entity = Example()
entity.hass = hass
entity.entity_id = "sensor.example"
entity.state
""",
    "battery level": """
from homeassistant.components.device_tracker.entity import BaseTrackerEntity
type("Example", (BaseTrackerEntity,), {"__module__": __name__, "battery_level": 1})
""",
    "registry": """
from homeassistant.helpers import entity_registry as er
er.async_get(hass).async_get_or_create("sensor", DOMAIN, 1)
""",
}
# Renamed entity members came with Home Assistant 2026.12.
if hasattr(deprecation, "migrate_deprecated_entity_members"):
    REPORTS["renamed entity member"] = """
from typing import Final
from homeassistant.helpers import deprecation
class Base:
    new = None
    old: Final = deprecation.DeprecatedEntityProperty("new", "2099.1")
class Example(Base):
    old = 1
deprecation.migrate_deprecated_entity_members(Example, Base)
"""


async def _reported(hass: HomeAssistant, report: str, domain: str) -> list[str]:
    """Run code as if it were a file of one integration; take what was found."""
    path = Path(hass.config.config_dir, "custom_components", domain, "example.py")
    mock_integration(hass, MockModule(domain), built_in=False)
    waiting = len(CORE_DEPRECATIONS.found)
    exec(
        compile(REPORTS[report], path, "exec"),
        {
            "__name__": f"custom_components.{domain}.example",
            "DOMAIN": domain,
            "hass": hass,
        },
    )
    found = CORE_DEPRECATIONS.found[waiting:]
    del CORE_DEPRECATIONS.found[waiting:]
    return found


@pytest.mark.parametrize("report", REPORTS)
async def test_a_report_naming_panel_assistant_is_found(
    hass: HomeAssistant, report: str
) -> None:
    assert len(await _reported(hass, report, "panel_assistant")) == 1


@pytest.mark.parametrize("report", REPORTS)
async def test_a_report_naming_another_integration_is_ignored(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, report: str
) -> None:
    assert await _reported(hass, report, "another_integration") == []
    assert "another_integration" in caplog.text
