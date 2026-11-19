"""Slow refresh preparation leaves real Core reads and manual edits usable."""

import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import websocket_api

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_transport import ws_filter_context
from tests.test_entity_filter_admin import _success
from tests.test_entity_filter_context import _browser_context
from tests.test_entity_filter_manual_rework import _pause_replacement
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_published_readiness import (
    _capture,
    _save_changed_source,
    _saved,
)
from tests.test_entity_filter_transport import _send


async def _setup(core: Core, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.service.schedule("refresh")
    core.hass.states.async_set("light.second", "off")
    core.hass.states.async_set("light.pinned", "off")
    await core.hass.async_block_till_done()
    await core.service.async_refresh()
    await admin_api.async_setup_filter_admin(core.hass)
    document = await core.service.async_get_document("lovelace")
    assert document is not None
    return document


@asynccontextmanager
async def _held_refresh(
    core: Core, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> AsyncIterator[asyncio.Task[None]]:
    """Hold delivery of one actual immutable load/analysis result."""
    entered, release = asyncio.Event(), asyncio.Event()
    name = "async_load_dashboard" if boundary == "source" else "async_analyze_dashboard"
    original = getattr(documents, name)

    async def suspended(*args: Any, **kwargs: Any) -> Any:
        result = await original(*args, **kwargs)
        if not entered.is_set():
            entered.set()
            await release.wait()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(documents, name, suspended)
        refresh = asyncio.create_task(core.service.async_refresh(reason="resources"))
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            yield refresh
        finally:
            release.set()
            await asyncio.wait_for(refresh, 5)


async def _progress(task: asyncio.Task[Any], message: str) -> Any:
    done, _ = await asyncio.wait({task}, timeout=1)
    assert task in done, message
    return await task


@pytest.mark.parametrize("boundary", ["source", "analysis"])
async def test_administrator_read_progresses_during_refresh_preparation(
    core: Core, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    before = await _setup(core, monkeypatch)
    request = None
    try:
        async with _held_refresh(core, monkeypatch, boundary):
            request = asyncio.create_task(
                _success(core.admin, "get", dashboard="lovelace")
            )
            result = await _progress(
                request, f"administrator document/get waited for {boundary} preparation"
            )
            assert result["document"]["incarnation"] == before["incarnation"]
            assert result["document"]["source_binding"] == before["source_binding"]
            assert {row["entity_id"] for row in result["entities"]["items"]} == {
                "light.static"
            }
    finally:
        if request is not None:
            await asyncio.wait_for(request, 5)
    assert await _capture(core.service) is not None


async def test_source_context_replies_during_refresh_preparation(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _setup(core, monkeypatch)
    websocket_api.async_register_command(core.hass, ws_filter_context)
    request = None
    try:
        async with _held_refresh(core, monkeypatch, "analysis"):
            request = asyncio.create_task(_send(core.admin, _browser_context()))
            response = await _progress(
                request, "source-context handler waited for unrelated analysis"
            )
            if response["success"]:
                context = response["result"]
                assert context["audit_eligible"] is False
                raw = await _send(core.admin, {"type": "lovelace/config"})
                assert raw["success"], raw
                identity = source_identity(raw["result"])
                assert identity is not None
                assert context["source"]["hash"] == identity.hash
                assert context["source"]["version"] == identity.version
            else:
                assert response["error"]["code"] == "analysis_unavailable"
                assert "result" not in response
    finally:
        if request is not None:
            await asyncio.wait_for(request, 5)


async def test_manual_edit_during_analysis_survives_stale_preparation(
    core: Core, monkeypatch: pytest.MonkeyPatch, hass_admin_user: Any
) -> None:
    before = await _setup(core, monkeypatch)
    edit = None
    try:
        async with _held_refresh(core, monkeypatch, "analysis"):
            edit = asyncio.create_task(
                _success(
                    core.admin,
                    "set_mode",
                    dashboard="lovelace",
                    entity_id="light.pinned",
                    mode="pinned",
                    incarnation=before["incarnation"],
                    edit_revision=before["edit_revision"],
                )
            )
            result = await _progress(edit, "manual edit waited for unrelated analysis")
            assert result["changed"] is True
    finally:
        if edit is not None:
            await asyncio.wait_for(edit, 5)
    current = await core.service.async_get_document("lovelace")
    assert current == await _saved(core.hass)
    assert current["pins"] == ["light.pinned"]
    assert current["edit_revision"] == before["edit_revision"] + 1
    assert current["manual_entries"]["light.pinned"]["actor"] == hass_admin_user.id
    assert await _capture(core.service) is None
    await core.service.async_refresh()
    assert await _capture(core.service) is not None
    assert (await _saved(core.hass))["pins"] == ["light.pinned"]


async def test_refresh_preserves_raw_report_accepted_during_analysis(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _setup(core, monkeypatch)
    report = None
    try:
        async with _held_refresh(core, monkeypatch, "analysis"):
            report = asyncio.create_task(_report(core.admin, read=["light.static"]))
            result = await _progress(report, "raw report waited for unrelated analysis")
            assert result["accepted"] == 1
            assert result["audit"]["status"] == "incomplete"
    finally:
        if report is not None:
            await asyncio.wait_for(report, 5)
    saved = await _saved(core.hass)
    current = await core.service.async_get_document("lovelace")
    assert current == saved
    assert saved["static"] == before["static"]
    assert set(saved["raw_observations"]["ids"]) == {"light.static"}
    assert saved["observed"] == {}
    assert await _capture(core.service) is not None


async def test_saved_source_change_during_preparation_requires_fresh_analysis(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _setup(core, monkeypatch)
    async with _held_refresh(core, monkeypatch, "analysis"):
        await _save_changed_source(core.hass, core.service)
    assert (await _saved(core.hass))["static"] == before["static"]
    assert await _capture(core.service) is None
    await core.service.async_refresh()
    current = await _capture(core.service)
    assert current is not None
    assert current.documents[0].static == ("light.second",)
    assert (await _saved(core.hass))["static"] == ["light.second"]


async def test_cancelled_refresh_joins_confirmed_write_and_preserves_manual_intent(
    core: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _setup(core, monkeypatch)
    await _success(
        core.admin,
        "set_mode",
        dashboard="lovelace",
        entity_id="light.static",
        mode="pinned",
        incarnation=before["incarnation"],
        edit_revision=before["edit_revision"],
    )
    pinned = await _saved(core.hass)
    await _save_changed_source(core.hass, core.service)
    entered, release = asyncio.Event(), threading.Event()
    path = Path(core.hass.config.path(".storage", documents.storage_key("lovelace")))
    previous_bytes = await core.hass.async_add_executor_job(path.read_bytes)
    with monkeypatch.context() as patch:
        _pause_replacement(
            patch,
            core.hass,
            str(path),
            lambda value: value.get("static") == ["light.second"],
            entered,
            release,
        )
        refresh = asyncio.create_task(core.service.async_refresh())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
            refresh.cancel()
            await asyncio.sleep(0)
            refresh.cancel()
            await asyncio.sleep(0)
            assert not refresh.done()
            assert (
                await core.hass.async_add_executor_job(path.read_bytes)
                == previous_bytes
            )
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(refresh, 5)
        finally:
            release.set()
            await asyncio.gather(refresh, return_exceptions=True)
    current = await core.service.async_get_document("lovelace")
    assert current == await _saved(core.hass)
    assert current["static"] == ["light.second"]
    for key in ("pins", "edit_revision", "manual_entries", "incarnation"):
        assert current[key] == pinned[key]
    assert await _capture(core.service) is not None
