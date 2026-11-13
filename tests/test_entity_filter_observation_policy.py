"""Persisted policy isolation and arrival ordering through real Core callers."""

from copy import deepcopy
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_evidence as evidence
from tests.test_entity_filter_observations import (
    _PROMOTED_FIELDS,
    Core,
    _begin,
    _binding,
    _report,
    _wait_saved,
)
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import Native, _send
from tests.test_entity_filter_transport import _report as _native_report
from tests.test_entity_filter_transport import native as native
from tests.test_transport import entry as entry

_POLICY_FIELDS = (
    *_PROMOTED_FIELDS,
    "incarnation",
    "source_revision",
    "source_binding",
    "candidates",
)
_P = "sensor.promoted_p"
_Q = "sensor.new_q"


def _policy(document: dict[str, Any]) -> dict[str, Any]:
    return {key: deepcopy(document[key]) for key in _POLICY_FIELDS}


async def _restore_existing_policy(core: Core) -> dict[str, Any]:
    """Restore legacy policy through its actual document Store, before observing."""
    for entity_id in (_P, _Q, "light.manual", "light.seed", "sensor.excluded"):
        core.hass.states.async_set(entity_id, "1")
    await core.service.async_refresh()
    document = await core.service.async_get_document("lovelace")
    document.update(
        observed={_P: {"last_day": 3, "unfiltered": True}},
        report_day=31,  # P is 28 report-days old, near the 30-day retention limit.
        pins=["light.manual"],
        exclusions=["sensor.excluded"],
        seeded=["light.seed"],
        effective=["light.manual", "light.static", _P],
        audits={
            "room": {
                "complete": False,
                "dashboard_incarnation": document["incarnation"],
                "source": {
                    key: document["source_binding"][key] for key in ("version", "hash")
                },
                "source_revision": document["source_revision"],
                "audit_generation": document["audit_generation"],
            }
        },
    )
    core.service.async_stop()
    await Store[dict[str, Any]](
        core.hass, 1, documents.storage_key("lovelace")
    ).async_save(document)
    await core.reload()
    restored = await core.service.async_get_document("lovelace")
    assert _policy(restored) == _policy(document)
    return restored


async def _refresh_reload(core: Core) -> dict[str, Any]:
    await core.service.async_refresh()
    await core.reload()
    await core.service.async_refresh()
    saved = await Store[dict[str, Any]](
        core.hass, 1, documents.storage_key("lovelace")
    ).async_load()
    assert saved is not None
    assert saved == await core.service.async_get_document("lovelace")
    return saved


async def test_mature_quiet_completion_preserves_full_policy_after_store_reload(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _restore_existing_policy(core)
    clock = [100.0]
    monkeypatch.setattr(core.service.observations, "_now", lambda: clock[0])
    context = await _begin(core.admin)
    assert context["audit_eligible"] is False
    first = await _report(core.admin, read=[_P, _Q], **_binding(context))
    assert first["accepted"] == 2
    clock[0] += 61
    complete = await _report(core.admin, complete=True, **_binding(context))
    assert complete["audit"] == {
        "status": "incomplete",
        "reason": "promotion_unqualified",
    }
    await _wait_saved(core.hass, "lovelace", {_P, _Q})
    saved = await _refresh_reload(core)
    assert _policy(saved) == _policy(before)
    assert saved["audits"]["room"]["complete"] is False  # Audit debt remains.
    assert set(saved["raw_observations"]["ids"]) == {_P, _Q}
    assert _Q not in saved["effective"]


async def test_native_report_on_next_calendar_day_preserves_promoted_policy(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _restore_existing_policy(native.core)
    next_day = documents.dt_util.utcnow() + timedelta(days=1)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: next_day)
    response = await _send(
        native.client,
        _native_report(native.token, read=[_P, _Q], complete=True),
    )
    assert response["success"] and response["result"]["accepted"] == 2
    assert response["result"]["audit"]["status"] == "incomplete"
    await _wait_saved(native.core.hass, "lovelace", {_P, _Q})
    saved = await _refresh_reload(native.core)
    assert _policy(saved) == _policy(before)
    assert saved["report_day"] == 31 and saved["observed"][_P]["last_day"] == 3
    assert _Q not in saved["effective"]
    rows = saved["raw_observations"]["ids"]
    assert set(rows) == {_P, _Q}
    assert all(row["observer"] == "panel" for row in rows.values())
    assert all(
        documents.dt_util.parse_datetime(row["last_seen"]).date() == next_day.date()
        for row in rows.values()
    )


async def test_first_arrival_capacity_deduplicates_read_and_missing_after_reload(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(evidence, "RAW_ID_LIMIT", 5)
    old_a, old_b = "sensor.old_a", "sensor.old_b"
    first, second = "sensor.read_first", "sensor.read_second"
    missing_first, missing_late = "sensor.missing_first", "sensor.missing_late"
    for entity_id in (old_a, old_b, first, second):
        core.hass.states.async_set(entity_id, "1")
    for object_id in ("missing_first", "missing_late"):
        er.async_get(core.hass).async_get_or_create(
            "sensor", "test", object_id, suggested_object_id=object_id
        )
    assert (await _report(core.admin, read=[old_a, old_b]))["accepted"] == 2
    previous = await _wait_saved(core.hass, "lovelace", {old_a, old_b})
    untouched = deepcopy(previous["raw_observations"]["ids"][old_b])
    result = await _report(
        core.admin,
        read=[first, old_a, first, second, "sensor.absent", "sensor.absent"],
        missing=[missing_first, second, missing_first, missing_late, "sensor.absent"],
        dropped=3,
    )
    # Three new IDs and the distinct already-retained old_a were admitted.
    assert result["accepted"] == 4
    expected = {old_a, old_b, first, second, missing_first}
    await _wait_saved(core.hass, "lovelace", expected)
    saved = await _refresh_reload(core)
    raw = saved["raw_observations"]
    assert set(raw["ids"]) == expected
    assert raw["dropped"] == {"client": 3, "unknown": 1, "denied": 0, "capacity": 1}
    assert raw["ids"][old_b] == untouched
    assert raw["ids"][missing_first]["missing"] is True
    assert raw["ids"][second]["missing"] is False
    assert missing_late not in raw["ids"]
