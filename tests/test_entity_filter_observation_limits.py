"""Bounded diagnostic persistence through authenticated Core observation callers."""

import json
from copy import deepcopy
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_evidence as evidence
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_documents import filter_writes as filter_writes
from tests.test_entity_filter_observations import (
    _PROMOTED_FIELDS,
    Core,
    _begin,
    _binding,
    _report,
    _request,
    _wait_saved,
)
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage


@pytest.mark.parametrize(
    "reads",
    [["sensor.named"], ["sensor.named", "sensor.startup_a", "sensor.startup_b"]],
)
async def test_unqualified_evidence_reload_never_changes_promoted_state(
    core: Core,
    reads: list[str],
) -> None:
    for entity_id in {*reads, "sensor.promoted", "sensor.pinned", "sensor.seed"}:
        core.hass.states.async_set(entity_id, "1")
    saved = await core.service.async_get_document("lovelace")
    saved.update(
        observed={"sensor.promoted": {"last_day": 7, "unfiltered": True}},
        pins=["sensor.pinned"],
        exclusions=["light.static"],
        seeded=["sensor.seed"],
        report_day=9,
        audits={"room": {"complete": False}},
        effective=["sensor.pinned", "sensor.promoted"],
    )
    core.service.async_stop()
    await Store[dict[str, Any]](
        core.hass, 1, documents.storage_key("lovelace")
    ).async_save(saved)
    await core.reload()
    context = await _begin(core.admin)
    assert context["audit_eligible"] is False
    before = await core.service.async_get_document("lovelace")
    promoted = {key: deepcopy(before[key]) for key in _PROMOTED_FIELDS}
    for complete in (False, True):
        result = await _report(
            core.admin,
            read=[*reads, "sensor.promoted"],
            complete=complete,
            **_binding(context),
        )
        assert result["audit"]["status"] == "incomplete"
    await _wait_saved(core.hass, "lovelace", set(reads))
    await core.reload()
    for complete in (False, True):
        await _report(core.admin, read=reads, complete=complete, **_binding(context))
    await _wait_saved(core.hass, "lovelace", set(reads))
    current = await core.service.async_get_document("lovelace")
    assert {key: current.get(key) for key in _PROMOTED_FIELDS} == promoted
    assert core.service.diagnostics()["serving"] is False


@pytest.mark.parametrize(
    "bound", ["ids", "bytes", "global_ids", "global_bytes", "dashboards"]
)
async def test_raw_capacity_is_shared_and_explicitly_reported(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    """Scaled resource limits retain bounded evidence and expose discarded IDs."""
    await core.dashboard("dashboard-second")
    ids = [f"sensor.capacity_{index}" for index in range(12)]
    for entity_id in ids:
        core.hass.states.async_set(entity_id, "1")
    if bound == "ids":
        monkeypatch.setattr(evidence, "RAW_ID_LIMIT", 3)
    elif bound == "bytes":
        monkeypatch.setattr(evidence, "RAW_BYTE_LIMIT", 900)
    elif bound == "global_ids":
        monkeypatch.setattr(evidence, "RAW_GLOBAL_ID_LIMIT", 3)
    elif bound == "global_bytes":
        monkeypatch.setattr(evidence, "RAW_GLOBAL_BYTE_LIMIT", 900)
    else:
        monkeypatch.setattr(evidence, "RAW_DASHBOARD_LIMIT", 1)
    first = await _report(core.admin, read=ids[:2], dropped=2)
    assert first["accepted"] == 2
    second = await _report(core.admin, "dashboard-second", read=ids[2:])
    third = await _report(core.admin, read=ids[2:])
    assert first["accepted"] + second["accepted"] + third["accepted"] < 22
    await core.hass.async_block_till_done()
    snapshots = [
        await core.service.async_get_document(key)
        for key in ("lovelace", "dashboard-second")
    ]
    raw = [
        doc["raw_observations"]
        for doc in snapshots
        if doc and "raw_observations" in doc
    ]
    assert all(len(row["ids"]) <= evidence.RAW_ID_LIMIT for row in raw)
    assert all(row["bytes"] <= evidence.RAW_BYTE_LIMIT for row in raw)
    assert sum(len(row["ids"]) for row in raw) <= evidence.RAW_GLOBAL_ID_LIMIT
    assert sum(row["bytes"] for row in raw) <= evidence.RAW_GLOBAL_BYTE_LIMIT
    assert len(raw) <= evidence.RAW_DASHBOARD_LIMIT
    for row in raw:
        assert row["bytes"] == len(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()
        )
    assert sum(row["dropped"].get("client", 0) for row in raw) == 2
    assert (
        sum(row["dropped"].get("capacity", 0) for row in raw)
        + core.service.observation_drops["capacity"]
        > 0
    )


@pytest.mark.parametrize("bound", ["global_ids", "global_bytes", "dashboards"])
async def test_reload_revalidates_persisted_global_raw_capacity(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    """Individually valid Store files cannot exceed the shared budget on reload."""
    paths = ("lovelace", "dashboard-second", "dashboard-third")
    for path in paths[1:]:
        await core.dashboard(path)
    promoted = {}
    for index, path in enumerate(paths):
        entity_id = f"sensor.persisted_{index}"
        core.hass.states.async_set(entity_id, "1")
        assert (await _report(core.admin, path, read=[entity_id]))["accepted"] == 1
        saved = await _wait_saved(core.hass, path, {entity_id})
        promoted[path] = {key: deepcopy(saved.get(key)) for key in _PROMOTED_FIELDS}
    if bound == "global_ids":
        monkeypatch.setattr(evidence, "RAW_GLOBAL_ID_LIMIT", 2)
    elif bound == "global_bytes":
        monkeypatch.setattr(evidence, "RAW_GLOBAL_BYTE_LIMIT", 800)
    else:
        monkeypatch.setattr(evidence, "RAW_DASHBOARD_LIMIT", 2)
    await core.reload()
    raw = []
    for path in paths:
        current = await core.service.async_get_document(path)
        assert {key: current.get(key) for key in _PROMOTED_FIELDS} == promoted[path]
        if "raw_observations" in current:
            raw.append(current["raw_observations"])
    assert 0 < len(raw) < len(paths)
    assert len(raw) <= evidence.RAW_DASHBOARD_LIMIT
    assert sum(len(row["ids"]) for row in raw) <= evidence.RAW_GLOBAL_ID_LIMIT
    assert sum(row["bytes"] for row in raw) <= evidence.RAW_GLOBAL_BYTE_LIMIT
    assert core.service.observation_drops["invalid_stored"] > 0
    # A second reload must consume the cleaned persistent result, not revive it.
    await core.service.async_refresh()
    await core.reload()
    second = [await core.service.async_get_document(path) for path in paths]
    assert sum("raw_observations" in doc for doc in second) == len(raw)


async def test_zero_id_raw_dashboard_consumes_capacity_after_reload(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evidence, "RAW_DASHBOARD_LIMIT", 1)
    await core.dashboard("dashboard-second")
    result = await _report(core.admin, read=["sensor.unknown"])
    assert result["accepted"] == 0
    saved = await _wait_saved(core.hass, "lovelace", set())
    assert saved["raw_observations"]["ids"] == {}
    assert saved["raw_observations"]["dropped"]["unknown"] == 1
    await core.reload()
    core.hass.states.async_set("sensor.known", "1")
    result = await _report(core.admin, "dashboard-second", read=["sensor.known"])
    assert result["accepted"] == 0
    assert core.service.observation_drops["capacity"] == 1
    second = await core.service.async_get_document("dashboard-second")
    assert second is None or "raw_observations" not in second


async def test_expired_empty_raw_dashboard_releases_admission_capacity(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evidence, "RAW_DASHBOARD_LIMIT", 1)
    await core.dashboard("dashboard-second")
    await _report(core.admin, dropped=1)
    saved = await _wait_saved(core.hass, "lovelace", set())
    promoted = {key: deepcopy(saved.get(key)) for key in _PROMOTED_FIELDS}
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    core.hass.states.async_set("sensor.after_expiry", "1")
    result = await _report(core.admin, "dashboard-second", read=["sensor.after_expiry"])
    assert result["accepted"] == 1
    await _wait_saved(core.hass, "dashboard-second", {"sensor.after_expiry"})
    await core.reload()
    old = await core.service.async_get_document("lovelace")
    assert "raw_observations" not in old
    assert {key: old.get(key) for key in _PROMOTED_FIELDS} == promoted


async def test_raw_calendar_retention_never_refreshes_promoted_retention(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core.hass.states.async_set("sensor.old_raw", "1")
    core.hass.states.async_set("sensor.new_raw", "1")
    await _report(core.admin, read=["sensor.old_raw"])
    await _wait_saved(core.hass, "lovelace", {"sensor.old_raw"})
    before = await core.service.async_get_document("lovelace")
    promoted = {key: deepcopy(before[key]) for key in _PROMOTED_FIELDS}
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    result = await _report(core.admin, read=["sensor.new_raw"])
    assert result["accepted"] == 1
    saved = await _wait_saved(core.hass, "lovelace", {"sensor.new_raw"})
    assert set(saved["raw_observations"]["ids"]) == {"sensor.new_raw"}
    assert {key: saved.get(key) for key in _PROMOTED_FIELDS} == promoted


async def test_raw_activity_does_not_extend_browser_promoted_retention(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Day-29 diagnostics survive without keeping day-zero promoted state alive."""
    path = "dashboard-browser"
    await core.dashboard(path)
    await core.service.async_report_browser(path)
    await core.service.async_refresh()
    saved = await core.service.async_get_document(path)
    saved.update(
        observed={"sensor.previous": {"last_day": 7, "unfiltered": True}},
        report_day=9,
        audits={"room": {"complete": False}},
        effective=["sensor.previous"],
    )
    core.service.async_stop()
    await Store[dict[str, Any]](core.hass, 1, documents.storage_key(path)).async_save(
        saved
    )
    await core.reload()
    start = documents.dt_util.utcnow()
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=29))
    core.hass.states.async_set("sensor.diagnostic", "1")
    context = await _begin(core.admin, path)
    result = await _report(
        core.admin, path, read=["sensor.diagnostic"], **_binding(context)
    )
    assert result["accepted"] == 1
    await _wait_saved(core.hass, path, {"sensor.diagnostic"})
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + timedelta(days=31))
    await core.service.async_refresh()
    await core.reload()
    current = await core.service.async_get_document(path)
    assert current["incarnation"] != saved["incarnation"]
    assert current["observed"] == {}
    assert current["audits"] == {}
    assert current["report_day"] == 0
    assert current.get("effective", []) == []
    assert current["static"] == current["pins"] == []
    assert set(current["raw_observations"]["ids"]) == {"sensor.diagnostic"}


async def test_source_only_and_raw_dashboards_share_capacity_until_calendar_expiry(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evidence, "RAW_DASHBOARD_LIMIT", 2)
    await core.dashboard("dashboard-source")
    await core.dashboard("dashboard-overflow")
    await _begin(core.admin, "dashboard-source")
    assert (await _report(core.admin, read=["light.static"]))["accepted"] == 1
    await _wait_saved(core.hass, "lovelace", {"light.static"})
    await core.service.async_refresh()
    source_only = await core.service.async_get_document("dashboard-source")
    assert "raw_observations" not in source_only
    assert source_only["source_binding"]["hash"]
    for reloaded in (False, True):
        if reloaded:
            await core.reload()
        refused = await _request(
            core.admin,
            "begin",
            dashboard="dashboard-overflow",
            view="room",
            render_nonce="render_1",
        )
        assert not refused["success"]
        assert refused["error"]["code"] == "analysis_unavailable"
        result = await _report(core.admin, "dashboard-overflow", read=["light.static"])
        assert result["accepted"] == 0
    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    # Admission itself must release stale capacity, before any scheduled refresh.
    assert (await _begin(core.admin, "dashboard-overflow"))["audit_eligible"] is False
    await core.service.async_refresh()
    await core.reload()
    assert (await _begin(core.admin, "dashboard-source"))["audit_eligible"] is False
    scoped = await core.service.async_get_document("lovelace")
    assert "raw_observations" not in scoped
    assert scoped["static"] == ["light.static"]


async def test_reloading_panel_does_not_rewrite_unchanged_evidence(
    core: Core, filter_writes: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeated renders save new evidence at once and bare times at intervals."""
    key = documents.storage_key("lovelace")
    core.hass.states.async_set("sensor.named", "1")
    # Only the wall clock moves; a frozen event loop could not settle.
    utcnow, elapsed = documents.dt_util.utcnow, timedelta(0)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: utcnow() + elapsed)

    async def render(*reads: str) -> dict[str, Any]:
        nonlocal elapsed
        elapsed += timedelta(minutes=3)
        context = await _begin(core.admin)
        await _settle(core.hass)
        for _ in range(3):
            await _report(core.admin, read=list(reads), **_binding(context))
            await _settle(core.hass)
        return await core.service.async_get_document("lovelace")

    async def stored() -> dict[str, Any]:
        saved = await Store[dict[str, Any]](core.hass, 1, key).async_load()
        assert saved is not None
        return saved

    first = await render("sensor.named")
    assert (await stored())["raw_observations"]["ids"].keys() == {"sensor.named"}

    filter_writes.clear()
    for _ in range(5):
        repeated = await render("sensor.named")
    assert filter_writes == []
    raw, was = repeated["raw_observations"], first["raw_observations"]
    assert raw["last_activity"] > was["last_activity"]
    assert raw["ids"]["sensor.named"]["last_seen"] == raw["last_activity"]

    elapsed += evidence.ACTIVITY_SAVE_INTERVAL
    await render("sensor.named")
    assert filter_writes == [key]
    # The stamps gathered since the last save went with it.
    saved = (await stored())["raw_observations"]
    assert saved["last_activity"] >= raw["last_activity"]

    # A new id is evidence, so it is saved whatever the interval.
    filter_writes.clear()
    core.hass.states.async_set("sensor.new", "1")
    await render("sensor.named", "sensor.new")
    assert filter_writes == [key]
    assert "sensor.new" in (await stored())["raw_observations"]["ids"]


@pytest.mark.parametrize("pattern", ["app", "views", "streams"])
async def test_reports_that_only_describe_the_same_ids_differently_are_not_written(
    core: Core, filter_writes: list[str], pattern: str
) -> None:
    """One load can report the same ids in several shapes; none is new evidence."""
    key = documents.storage_key("lovelace")
    core.hass.states.async_set("sensor.named", "1")

    async def load() -> None:
        bound = _binding(await _begin(core.admin))
        # The app's unfiltered load: one frame with its context, then one without.
        reports: list[dict[str, Any]] = [bound, {}]
        if pattern == "views":
            reports = [{"view": "room"}, {"view": "0"}]
        elif pattern == "streams":
            reports = [bound | {"stream": "held"}, bound | {"stream": "filtered"}]
        for report in reports:
            await _report(core.admin, read=["sensor.named"], **report)
            await _settle(core.hass)

    await load()
    filter_writes.clear()
    for _ in range(3):
        await load()
    assert filter_writes == []

    # An id that is now missing is a finding, so it is saved at once.
    await _report(core.admin, missing=["sensor.named"])
    await _settle(core.hass)
    assert filter_writes == [key]
    saved = await Store[dict[str, Any]](core.hass, 1, key).async_load()
    assert saved is not None
    assert saved["raw_observations"]["ids"]["sensor.named"]["missing"] is True


@pytest.mark.parametrize("before", ["render", "other-report", "restart"])
async def test_an_id_seen_again_after_weeks_survives_a_restart(
    core: Core,
    filter_writes: list[str],
    monkeypatch: pytest.MonkeyPatch,
    before: str,
) -> None:
    """No other activity may use up the save that an idle id's new time needs."""
    for name in ("sensor.idle", "sensor.busy"):
        core.hass.states.async_set(name, "1")
    start, now = documents.dt_util.utcnow(), timedelta(0)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + now)

    async def load(*reads: str) -> None:
        context = await _begin(core.admin)
        # Whatever the render itself saves is on disk before any report arrives.
        await _settle(core.hass)
        if reads:
            await _report(core.admin, read=list(reads), **_binding(context))
            await _settle(core.hass)

    await load("sensor.idle", "sensor.busy")
    now = timedelta(days=29, hours=22)
    if before == "restart":
        await core.reload()
    await load(*(["sensor.busy"] if before == "other-report" else []))

    now = timedelta(days=29, hours=23)
    filter_writes.clear()
    await load("sensor.idle")
    assert filter_writes == [documents.storage_key("lovelace")]
    await load("sensor.idle")
    assert len(filter_writes) == 1

    now = timedelta(days=30, hours=1)
    await core.reload()
    kept = await core.service.async_get_document("lovelace")
    assert "sensor.idle" in kept["raw_observations"]["ids"]


async def test_renders_without_reports_are_saved_at_intervals(
    core: Core, filter_writes: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dashboard known only from its renders is kept as long as they go on."""
    start, now = documents.dt_util.utcnow(), timedelta(0)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: start + now)
    key = documents.storage_key("lovelace")
    await _begin(core.admin)
    await _settle(core.hass)
    for passed, writes in ((timedelta(hours=5), []), (timedelta(hours=7), [key])):
        now = passed
        filter_writes.clear()
        await _begin(core.admin)
        await _settle(core.hass)
        assert filter_writes == writes
