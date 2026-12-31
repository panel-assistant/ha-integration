"""Optional percentages exposed by the native panel transport."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .test_native import _native_entries, _report, panel_patches
from .test_transport import DID, WsClientFactory, _send
from .test_transport_commands import (
    Panel,
    _call,
    _connect,
    _raised,
)
from .test_transport_commands import (
    native as native,
)
from .test_transport_contract import CHANNEL_DESCRIPTORS


@pytest.mark.parametrize(
    ("channel", "low", "high", "refused", "values"),
    [
        ("dashboard_zoom", 50, 300, 100.5, (50, 100, 300)),
        # The minimum is panel-owned. Even an in-range ceiling can be refused.
        ("auto_brightness_maximum_percent", 5, 100, 20, (65,)),
    ],
)
async def test_optional_percentages(
    hass: HomeAssistant,
    native: MockConfigEntry,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    channel: str,
    low: int,
    high: int,
    refused: float,
    values: tuple[int, ...],
) -> None:
    """Enable the number, set it through HA and read it back after reload."""
    descriptors = [d for d in CHANNEL_DESCRIPTORS if d["channel"] == channel]

    async def connect(value: int) -> Panel:
        panel = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            sync=False,
            channels=descriptors,
        )
        observation = {"channel": channel, "state": "known", "value": value}
        for sync, observations in (("full_begin", []), ("full_end", [observation])):
            response = await _send(
                panel.client, _report(panel.token, sync, observations)
            )
            assert response["result"]["rejected"] == []
        await hass.async_block_till_done()
        return panel

    await connect(100)
    entry = _native_entries(hass, native.entry_id)[f"{DID}_{channel}"]
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    entity_id = entry.entity_id
    assert hass.states.get(entity_id) is None
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    with panel_patches():
        assert await hass.config_entries.async_reload(native.entry_id)
    panel = await connect(100)
    state = hass.states.get(entity_id)
    assert float(state.state) == 100
    assert (
        state.attributes.items()
        >= {"min": low, "max": high, "step": 1, "unit_of_measurement": "%"}.items()
    )

    for invalid in (low - 1, high + 1):
        with pytest.raises(ServiceValidationError):
            await _call(
                hass, "number", "set_value", {"entity_id": entity_id, "value": invalid}
            )
    await panel.nothing_sent()

    for value in (refused, *values):
        call = _call(
            hass, "number", "set_value", {"entity_id": entity_id, "value": value}
        )
        command = await panel.command()
        assert command["channel"] == channel
        assert command["value"] == value
        if value == refused:
            await panel.answer(command["command_id"], "refused", code="invalid_value")
            assert (await _raised(call)).translation_key == "invalid_value"
        else:
            assert type(command["value"]) is int
            await panel.answer(command["command_id"], "applied")
            await call
        # Neither a refusal nor a successful command substitutes for telemetry.
        assert float(hass.states.get(entity_id).state) == 100

    with panel_patches():
        assert await hass.config_entries.async_reload(native.entry_id)
    await connect(values[-1])
    assert float(hass.states.get(entity_id).state) == values[-1]
