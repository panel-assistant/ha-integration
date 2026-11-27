"""Panel free storage history as the recorder stores it."""

import json
from typing import Any

from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope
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

    await _http_refresh(hass, entry, _status(_usage(FIRST + 3 * MINUTE, 399_000_000)))
    await async_wait_recording_done(hass)
    assert _recorded(recorder_mock, entity_id)[:2] == (attribute_rows, "399000000")
