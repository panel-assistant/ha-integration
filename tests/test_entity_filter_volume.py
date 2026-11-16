"""Entity state traffic comes from the recorder database, per entity and window."""

import asyncio
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.panel_assistant import entity_filter_volume as volume


@pytest.fixture
def _recorder_annotations_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the test recorder autospec recorder migration functions on Python 3.14.

    The fixture patches them and `session_scope` with autospec, which evaluates
    their annotations; `Recorder` and `Session` are imported there only for type
    checking, so evaluation fails with NameError unless the names exist.
    """
    from homeassistant.components import recorder
    from homeassistant.components.recorder import migration
    from homeassistant.helpers import recorder as recorder_helper
    from sqlalchemy.orm.session import Session

    monkeypatch.setattr(migration, "Recorder", recorder.Recorder, raising=False)
    monkeypatch.setattr(recorder_helper, "Session", Session, raising=False)


@pytest.fixture
def mock_recorder_before_hass(
    _recorder_annotations_resolve: None, async_test_recorder: Any
) -> None:
    """Prepare the recorder database before `hass`, which conftest starts early."""


async def _set_at(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    when: datetime,
    entity_id: str,
    state: str,
    attributes: dict[str, Any] | None = None,
) -> None:
    freezer.move_to(when)
    hass.states.async_set(entity_id, state, attributes)
    await async_wait_recording_done(hass)


async def _stored_sizes(
    hass: HomeAssistant, recorder: Any, entity_id: str, since: datetime
) -> int:
    """Sum len(state) + len(shared attrs) of the rows stored since ``since``."""
    from homeassistant.components.recorder.db_schema import (
        StateAttributes,
        States,
        StatesMeta,
    )

    def read() -> int:
        with session_scope(hass=hass, read_only=True) as session:
            rows = (
                session.query(States.state, StateAttributes.shared_attrs)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .outerjoin(
                    StateAttributes,
                    States.attributes_id == StateAttributes.attributes_id,
                )
                .filter(
                    StatesMeta.entity_id == entity_id,
                    States.last_updated_ts > since.timestamp(),
                )
                .all()
            )
        return sum(len(state or "") + len(attrs or "") for state, attrs in rows)

    return await recorder.async_add_executor_job(read)


async def test_rows_count_in_their_windows_with_their_sizes(
    recorder_mock: Any, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Rows inside 1 h, between 1 h and 24 h, and older than 24 h land correctly."""
    now = dt_util.utcnow()
    entity = "sensor.power"
    await _set_at(hass, freezer, now - timedelta(hours=30), entity, "1", {"unit": "W"})
    await _set_at(hass, freezer, now - timedelta(hours=5), entity, "22", {"unit": "W"})
    await _set_at(hass, freezer, now - timedelta(hours=4), entity, "333", {"unit": "W"})
    await _set_at(
        hass, freezer, now - timedelta(minutes=30), entity, "4444", {"unit": "kW"}
    )
    # Same state, new attributes: an attribute-only update is still a change.
    await _set_at(
        hass, freezer, now - timedelta(minutes=10), entity, "4444", {"unit": "W"}
    )
    freezer.move_to(now)

    result = await volume.async_entity_volume(hass, [entity])

    figures = result["entities"][entity]
    assert result["available"] is True
    assert figures["recorded"] is True
    assert figures["changes_1h"] == 2
    assert figures["changes_24h"] == 4
    # Shared attributes as the recorder stores them: '{"unit":"W"}' is 12 long.
    assert figures["bytes_1h"] == (4 + 13) + (4 + 12)
    assert figures["bytes_24h"] == (2 + 12) + (3 + 12) + (4 + 13) + (4 + 12)
    assert figures["bytes_1h"] == await _stored_sizes(
        hass, recorder_mock, entity, now - timedelta(hours=1)
    )
    assert figures["bytes_24h"] == await _stored_sizes(
        hass, recorder_mock, entity, now - timedelta(hours=24)
    )
    assert datetime.fromisoformat(result["generated_at"]) == now


@pytest.mark.parametrize(
    "recorder_config", [{"exclude": {"entities": ["sensor.excluded"]}}]
)
async def test_excluded_entity_is_not_recorded_and_silent_entity_is_zero(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    hass.states.async_set("sensor.excluded", "1")
    hass.states.async_set("sensor.recorded", "1")
    await async_wait_recording_done(hass)

    result = await volume.async_entity_volume(
        hass, ["sensor.excluded", "sensor.never_seen", "sensor.recorded"]
    )

    zeros = {"changes_1h": 0, "changes_24h": 0, "bytes_1h": 0, "bytes_24h": 0}
    assert result["available"] is True
    assert result["entities"] == {
        "sensor.excluded": {"recorded": False, **zeros},
        "sensor.never_seen": {"recorded": True, **zeros},
        "sensor.recorded": {
            "recorded": True,
            "changes_1h": 1,
            "changes_24h": 1,
            "bytes_1h": len("1") + len("{}"),
            "bytes_24h": len("1") + len("{}"),
        },
    }


async def test_recorder_not_loaded_is_unavailable(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.recorded", "1")

    result = await volume.async_entity_volume(hass, ["sensor.recorded"])

    assert result == {"available": False, "generated_at": None, "entities": {}}


async def test_database_not_ready_is_unavailable(
    recorder_mock: Any, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recorder_mock, "async_db_ready", hass.loop.create_future())

    with patch.object(volume, "_query_volume", wraps=volume._query_volume) as spy:
        result = await volume.async_entity_volume(hass, ["sensor.recorded"])

    assert result == {"available": False, "generated_at": None, "entities": {}}
    assert spy.call_count == 0


async def test_cached_figures_skip_the_query_until_they_expire(
    recorder_mock: Any, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entity = "sensor.power"
    hass.states.async_set(entity, "1")
    await async_wait_recording_done(hass)

    with patch.object(volume, "_query_volume", wraps=volume._query_volume) as spy:
        first = await volume.async_entity_volume(hass, [entity])
        freezer.tick(timedelta(seconds=1))
        hass.states.async_set(entity, "2")
        await async_wait_recording_done(hass)

        freezer.tick(volume.CACHE_TTL - timedelta(seconds=2))
        cached = await volume.async_entity_volume(hass, [entity])
        assert spy.call_count == 1
        assert cached == first

        freezer.tick(timedelta(seconds=2))
        fresh = await volume.async_entity_volume(hass, [entity])

    assert spy.call_count == 2
    assert first["entities"][entity]["changes_1h"] == 1
    assert fresh["entities"][entity]["changes_1h"] == 2
    assert timedelta(minutes=5) == volume.CACHE_TTL


async def test_only_uncached_ids_are_queried(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    with patch.object(volume, "_query_volume", wraps=volume._query_volume) as spy:
        await volume.async_entity_volume(hass, ["sensor.a"])
        result = await volume.async_entity_volume(hass, ["sensor.a", "sensor.b"])

    assert [call.args[1] for call in spy.call_args_list] == [
        ["sensor.a"],
        ["sensor.b"],
    ]
    assert set(result["entities"]) == {"sensor.a", "sensor.b"}


async def test_concurrent_callers_share_one_query(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    ids = ["sensor.a", "sensor.b"]
    with patch.object(volume, "_query_volume", wraps=volume._query_volume) as spy:
        first, second = await asyncio.gather(
            volume.async_entity_volume(hass, ids),
            volume.async_entity_volume(hass, ids),
        )

    assert spy.call_count == 1
    assert first == second
    assert set(first["entities"]) == set(ids)


async def test_more_ids_than_one_chunk_are_all_answered(
    recorder_mock: Any, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shrink the bind limit so seven entities span several chunks."""
    entities = [f"sensor.load_{index}" for index in range(7)]
    for index, entity in enumerate(entities):
        for value in range(index + 1):
            hass.states.async_set(entity, str(value))
    await async_wait_recording_done(hass)
    monkeypatch.setattr(recorder_mock, "max_bind_vars", 4)

    with patch.object(
        volume, "query_volume_rows", wraps=volume.query_volume_rows
    ) as spy:
        result = await volume.async_entity_volume(hass, entities)

    assert {
        entity: figures["changes_24h"] for entity, figures in result["entities"].items()
    } == {entity: index + 1 for index, entity in enumerate(entities)}
    # Each statement keeps its ids under the limit, leaving room for its other binds.
    chunks = [list(call.args[1]) for call in spy.call_args_list]
    assert len(chunks) > 1
    assert all(len(chunk) < 4 for chunk in chunks)
    assert sorted(mid for chunk in chunks for mid in chunk) == sorted(
        set(mid for chunk in chunks for mid in chunk)
    )


async def test_database_error_is_unavailable_and_not_cached(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    from sqlalchemy.exc import OperationalError

    hass.states.async_set("sensor.power", "1")
    await async_wait_recording_done(hass)
    failure = OperationalError("SELECT", {}, Exception("database is locked"))

    with patch.object(volume, "_query_volume", side_effect=failure):
        failed = await volume.async_entity_volume(hass, ["sensor.power"])
    with patch.object(volume, "_query_volume", wraps=volume._query_volume) as spy:
        retried = await volume.async_entity_volume(hass, ["sensor.power"])

    assert failed == {"available": False, "generated_at": None, "entities": {}}
    assert spy.call_count == 1
    assert retried["entities"]["sensor.power"]["changes_1h"] == 1
