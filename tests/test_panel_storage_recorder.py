"""Panel free storage history as the recorder stores it."""

import json
from datetime import datetime, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy import select

from .test_availability import _load
from .test_entity_filter_volume import (  # noqa: F401
    _recorder_annotations_resolve,
    mock_recorder_before_hass,
)
from .test_panel_storage import (
    FIRST,
    _entity_id,
    _http_refresh,
    _state,
    _status,
    _usage,
)

MINUTE = 60_000


def _recorded(recorder: Any, entity_id: str) -> tuple[set[int | None], str, str]:
    """Return distinct attribute rows, the newest state and its stored attributes."""
    with session_scope(session=recorder.get_session()) as session:
        meta = select(StatesMeta.metadata_id).where(StatesMeta.entity_id == entity_id)
        rows = session.execute(
            select(States.attributes_id, States.state, StateAttributes.shared_attrs)
            .join(
                StateAttributes, States.attributes_id == StateAttributes.attributes_id
            )
            .where(States.metadata_id.in_(meta))
            .order_by(States.state_id)
        ).all()
    return {row[0] for row in rows}, rows[-1][1], rows[-1][2]


def _times(recorder: Any, entity_id: str, start: datetime) -> list[int]:
    """Return the minute each row was stored in, counted from ``start``."""
    with session_scope(session=recorder.get_session()) as session:
        return [
            round((stored - start.timestamp()) / 60)
            for (stored,) in session.query(States.last_updated_ts)
            .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
            .filter(StatesMeta.entity_id == entity_id)
            .order_by(States.state_id)
        ]


async def test_time_only_samples_store_one_attribute_row_but_keep_the_breakdown(
    recorder_mock: Any, hass: HomeAssistant, hass_read_only_user: Any
) -> None:
    entry = await _load(hass, hass_read_only_user.id)
    for poll in range(3):
        sample = _usage(FIRST + poll * MINUTE, 400_000_000)
        await _http_refresh(hass, entry, _status(sample))
        await async_wait_recording_done(hass)
    entity_id = _entity_id(hass, entry)
    assert entity_id is not None

    live = _state(hass, entry).attributes
    assert live["measured_at"] and live["baseline_at"]
    assert live["apk_bytes"] == 16_000_000
    assert live["apk_change_bytes"] == 0
    assert live["apk_baseline_at"]
    attribute_rows, _, stored = _recorded(recorder_mock, entity_id)
    assert len(attribute_rows) == 1
    assert "measured_at" not in json.loads(stored)

    await _http_refresh(hass, entry, _status(_usage(FIRST + 3 * MINUTE, 349_000_000)))
    await async_wait_recording_done(hass)
    assert _recorded(recorder_mock, entity_id)[:2] == (attribute_rows, "350000000")


async def test_free_space_that_drifts_is_stored_once_an_hour(
    recorder_mock: Any,
    hass: HomeAssistant,
    hass_read_only_user: Any,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Every sample moves the byte count a little; the shown figure moves in steps."""
    entry = await _load(hass, hass_read_only_user.id)
    start = dt_util.utcnow()

    async def poll(minute: int, free: int, **health: Any) -> None:
        freezer.move_to(start + timedelta(minutes=minute))
        await _http_refresh(
            hass, entry, _status(_usage(FIRST + minute * MINUTE, free), **health)
        )

    await poll(0, 400_000_000)
    entity_id = _entity_id(hass, entry)
    assert entity_id is not None
    for minute in range(1, 121):
        await poll(minute, 400_000_000 - minute * 16_000)
    await async_wait_recording_done(hass)
    assert _times(recorder_mock, entity_id, start) == [0, 1, 61]

    # A full step, and a warning, are stored with the poll that brings them.
    await poll(122, 340_000_000)
    warning = {"state": "warning", "pressure_state": "warning"}
    await poll(123, 339_000_000, storage_health=warning)
    await poll(124, 338_000_000, storage_health=warning)
    assert _state(hass, entry).attributes["owner_action"] == "review_pressure"
    await async_wait_recording_done(hass)
    assert _times(recorder_mock, entity_id, start) == [0, 1, 61, 122, 123]

    # Space that comes back is stored at once too.
    await poll(125, 390_000_000, storage_health=warning)
    await async_wait_recording_done(hass)
    assert _times(recorder_mock, entity_id, start)[-1] == 125

    # Small moves add up to a step from the figure shown, not from the last sample.
    for minute in range(126, 131):
        free = 390_000_000 - (minute - 125) * 10_000_000
        await poll(minute, free, storage_health=warning)
    await async_wait_recording_done(hass)
    assert _times(recorder_mock, entity_id, start)[-2:] == [125, 130]

    # Home Assistant writes the state itself when its settings change; the next
    # poll must not measure the step from the figure before that.
    await poll(131, 380_000_000, storage_health=warning)
    er.async_get(hass).async_update_entity(entity_id, icon="mdi:sd")
    await hass.async_block_till_done()
    assert _state(hass, entry).state == "400000000"
    await poll(132, 335_000_000, storage_health=warning)
    assert _state(hass, entry).state == "350000000"
