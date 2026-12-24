"""The private parts of Home Assistant's recorder, on a real recorder database."""

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.panel_assistant import entity_filter_volume, presence_sources

from ..test_entity_filter_volume import (  # noqa: F401
    _recorder_annotations_resolve,
    mock_recorder_before_hass,
)
from . import core_part

VOLUME = "how often each entity changes, on the Entity filter tab"
HISTORY = "Auto sleep and adaptive brightness learned from a sensor's past week"


async def test_recorder_says_when_it_is_ready(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    with core_part(
        "helpers.recorder.DATA_INSTANCE and Recorder.async_db_ready",
        used_in="entity_filter_volume.py, presence_sources.py",
        owners_lose=f"{VOLUME}; {HISTORY}",
    ):
        assert entity_filter_volume._recorder_ready(hass)
        assert await presence_sources._async_recorder_ready(hass)


async def test_entities_have_metadata_ids(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    hass.states.async_set("sensor.power", "1")
    await async_wait_recording_done(hass)

    def read() -> dict[str, int | None]:
        with session_scope(hass=hass, read_only=True) as session:
            found: dict[str, int | None] = recorder_mock.states_meta_manager.get_many(
                ["sensor.power"], session, from_recorder=False
            )
            return found

    with core_part(
        "Recorder.states_meta_manager.get_many",
        used_in="entity_filter_volume.py",
        owners_lose=VOLUME,
    ):
        found = await recorder_mock.async_add_executor_job(read)
        assert found["sensor.power"] is not None


async def test_recorder_states_its_query_limit(recorder_mock: Any) -> None:
    with core_part(
        "Recorder.max_bind_vars",
        used_in="entity_filter_volume.py",
        owners_lose=VOLUME,
    ):
        assert recorder_mock.max_bind_vars // 2 > 0


async def test_state_rows_are_counted_and_sized(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    hass.states.async_set("sensor.power", "1", {"unit": "W"})
    await async_wait_recording_done(hass)
    with core_part(
        "recorder.db_schema.States and StateAttributes",
        used_in="entity_filter_volume.py",
        owners_lose=VOLUME,
    ):
        volume = await entity_filter_volume.async_entity_volume(hass, ["sensor.power"])
        figures = volume["entities"]["sensor.power"]
        assert figures["changes_1h"] == 1
        assert figures["bytes_1h"] == len("1") + len('{"unit":"W"}')


@pytest.mark.parametrize(
    "recorder_config", [{"exclude": {"entities": ["sensor.private"]}}]
)
async def test_excluded_entity_is_known_not_to_be_recorded(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    with core_part(
        "recorder.entity_options.is_entity_recorded",
        used_in="entity_filter_volume.py",
        owners_lose=VOLUME,
    ):
        from homeassistant.components.recorder.entity_options import is_entity_recorded

        assert is_entity_recorded(hass, "sensor.power")
        assert not is_entity_recorded(hass, "sensor.private")


async def test_history_gives_every_change_with_its_time(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    entity = "binary_sensor.presence"
    for state in ("on", "off", "on"):
        hass.states.async_set(entity, state)
    await async_wait_recording_done(hass)
    now = dt_util.utcnow()
    start, end = (
        int(when.timestamp() * 1000)
        for when in (now - timedelta(hours=1), now + timedelta(minutes=1))
    )
    with core_part(
        "recorder.history.get_significant_states",
        used_in="presence_sources.py",
        owners_lose=HISTORY,
    ):
        changes = await recorder_mock.async_add_executor_job(
            presence_sources._changes, hass, [entity], start, end
        )
        assert [state for _, state in changes[entity]] == ["on", "off", "on"]
        assert all(start < at_ms < end for at_ms, _ in changes[entity])
