"""Exercise the read adapter against Core's actual dashboard implementations."""

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.dashboard import LovelaceStorage, LovelaceYAML
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.lovelace_adapter import (
    AnalysisUnavailable,
    LoadedDashboard,
    async_load_dashboard,
)


@pytest.mark.parametrize("requested", [None, "lovelace"])
async def test_default_storage_dashboard(
    hass: HomeAssistant, requested: str | None, hass_storage: dict
) -> None:
    """Core migrates a saved default and the adapter resolves its actual key."""
    config = {"views": [{"cards": [{"entity": "light.kitchen"}]}]}
    hass_storage["lovelace"] = {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace",
        "data": {"config": config},
    }
    assert await async_setup_component(hass, "lovelace", {})
    assert isinstance(hass.data[LOVELACE_DATA], LovelaceData)
    assert await async_load_dashboard(hass, requested) == LoadedDashboard(
        "lovelace", config, source_identity(config)
    )


@pytest.mark.parametrize("requested", [None, "lovelace"])
async def test_automatic_default_has_no_explicit_config(
    hass: HomeAssistant, requested: str | None
) -> None:
    """A real empty Core storage dashboard is distinct from unavailable analysis."""
    assert await async_setup_component(hass, "lovelace", {})
    assert await async_load_dashboard(hass, requested) == LoadedDashboard(None, None)


async def test_read_does_not_save_or_delete(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading an existing legacy default leaves Core's stored config untouched."""
    assert await async_setup_component(hass, "lovelace", {})
    config = {"views": [{"title": "Saved"}]}
    await hass.data[LOVELACE_DATA].dashboards[None].async_save(config)
    save = AsyncMock(side_effect=AssertionError("unexpected save"))
    delete = AsyncMock(side_effect=AssertionError("unexpected delete"))
    monkeypatch.setattr(LovelaceStorage, "async_save", save)
    monkeypatch.setattr(LovelaceStorage, "async_delete", delete)
    assert await async_load_dashboard(hass, None) == LoadedDashboard(
        None, config, source_identity(config)
    )
    save.assert_not_called()
    delete.assert_not_called()


@pytest.mark.parametrize("requested", [None, "lovelace", "room-dashboard"])
async def test_yaml_dashboard_resolution(
    hass: HomeAssistant, requested: str | None
) -> None:
    """An explicit lovelace YAML dashboard takes precedence over Core's default."""
    path = Path(hass.config.path("dashboard.yaml"))
    await hass.async_add_executor_job(
        path.write_text, "views:\n  - title: Room\n    cards: []\n"
    )
    dashboard = "room-dashboard" if requested == "room-dashboard" else "lovelace"
    assert await async_setup_component(
        hass,
        "lovelace",
        {
            "lovelace": {
                "dashboards": {
                    dashboard: {
                        "mode": "yaml",
                        "title": "Room",
                        "filename": "dashboard.yaml",
                    }
                }
            }
        },
    )
    assert await async_load_dashboard(hass, requested) == LoadedDashboard(
        dashboard,
        {"views": [{"title": "Room", "cards": []}]},
        source_identity({"views": [{"title": "Room", "cards": []}]}),
    )


async def test_named_storage_dashboard(hass: HomeAssistant, hass_storage: dict) -> None:
    """A stored named dashboard is read from Core's dashboard collection."""
    hass_storage["lovelace_dashboards"] = {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace_dashboards",
        "data": {
            "items": [
                {
                    "id": "room",
                    "url_path": "room-dashboard",
                    "title": "Room",
                    "require_admin": False,
                    "show_in_sidebar": True,
                    "icon": "mdi:view-dashboard",
                    "mode": "storage",
                }
            ]
        },
    }
    hass_storage["lovelace.room"] = {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace.room",
        "data": {"config": {"views": []}},
    }
    assert await async_setup_component(hass, "lovelace", {})
    assert await async_load_dashboard(hass, "room-dashboard") == LoadedDashboard(
        "room-dashboard", {"views": []}, source_identity({"views": []})
    )


@pytest.mark.parametrize("content", [None, "views: [unterminated"])
async def test_missing_and_invalid_yaml(
    hass: HomeAssistant, content: str | None
) -> None:
    """Missing configuration differs from a dashboard that cannot be loaded."""
    assert await async_setup_component(
        hass,
        "lovelace",
        {
            "lovelace": {
                "dashboards": {
                    "room-dashboard": {
                        "mode": "yaml",
                        "title": "Room",
                        "filename": "missing.yaml",
                    }
                }
            }
        },
    )
    if content is None:
        assert await async_load_dashboard(hass, "room-dashboard") == LoadedDashboard(
            "room-dashboard", None
        )
    else:
        await hass.async_add_executor_job(
            Path(hass.config.path("missing.yaml")).write_text, content
        )
        with pytest.raises(AnalysisUnavailable):
            await async_load_dashboard(hass, "room-dashboard")


async def test_read_does_not_force_yaml_reload(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Core's real YAML loader receives the read-only, non-forced load request."""
    assert await async_setup_component(hass, "lovelace", {})
    loader = LovelaceYAML(hass, "room-dashboard", {"filename": "missing.yaml"})
    hass.data[LOVELACE_DATA].dashboards["room-dashboard"] = loader
    load = AsyncMock(wraps=loader.async_load)
    monkeypatch.setattr(loader, "async_load", load)
    assert await async_load_dashboard(hass, "room-dashboard") == LoadedDashboard(
        "room-dashboard", None
    )
    load.assert_awaited_once_with(False)


@pytest.mark.parametrize("layout", [None, {}, {"dashboards": {}}])
async def test_missing_or_incompatible_core_layout(
    hass: HomeAssistant, layout: object
) -> None:
    """Old dictionary-shaped internals do not turn into empty successful results."""
    if layout is not None:
        hass.data[LOVELACE_DATA] = layout
    with pytest.raises(AnalysisUnavailable):
        await async_load_dashboard(hass, None)


async def test_unknown_dashboard_is_unavailable(hass: HomeAssistant) -> None:
    """A nonexistent path must not analyze the default by accident."""
    assert await async_setup_component(hass, "lovelace", {})
    with pytest.raises(AnalysisUnavailable):
        await async_load_dashboard(hass, "missing-dashboard")


@pytest.mark.parametrize("requested", [None, "lovelace"])
async def test_falsy_explicit_default_falls_back_to_legacy_default(
    hass: HomeAssistant, requested: str | None
) -> None:
    """Resolve a usable Core default when an explicit entry is empty."""
    assert await async_setup_component(hass, "lovelace", {})
    hass.data[LOVELACE_DATA].dashboards["lovelace"] = None
    assert await async_load_dashboard(hass, requested) == LoadedDashboard(None, None)


@pytest.mark.parametrize("views", [None, "not-a-view-list", {}, ["not-a-view"]])
async def test_malformed_views_are_unavailable(
    hass: HomeAssistant, views: object
) -> None:
    """An incompatible saved layout cannot silently analyze as an empty dashboard."""
    assert await async_setup_component(hass, "lovelace", {})
    await hass.data[LOVELACE_DATA].dashboards[None].async_save({"views": views})
    with pytest.raises(AnalysisUnavailable):
        await async_load_dashboard(hass, None)


@pytest.mark.parametrize(
    "failure", [RuntimeError("changed API"), asyncio.CancelledError()]
)
async def test_load_failure_and_cancellation(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    """Unexpected Core failures are unavailable, while task cancellation propagates."""
    assert await async_setup_component(hass, "lovelace", {})
    monkeypatch.setattr(LovelaceStorage, "async_load", AsyncMock(side_effect=failure))
    expected = (
        asyncio.CancelledError
        if isinstance(failure, asyncio.CancelledError)
        else AnalysisUnavailable
    )
    with pytest.raises(expected):
        await async_load_dashboard(hass, None)


def test_loaded_dashboard_owns_nested_config() -> None:
    """Both legacy construction and later readers cannot mutate the saved snapshot."""
    config = {"views": [{"cards": [{"entity": "light.kitchen"}]}]}
    loaded = LoadedDashboard(None, config)
    assert loaded.source is None
    config["views"][0]["cards"][0]["entity"] = "light.changed"
    exposed = loaded.config
    assert exposed is not None
    exposed["views"][0]["cards"][0]["entity"] = "light.other"
    assert loaded.config == {"views": [{"cards": [{"entity": "light.kitchen"}]}]}


async def test_source_snapshot_precedes_encoding_await(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Core changes after capture cannot alter the source encoded off the loop."""
    assert await async_setup_component(hass, "lovelace", {})
    loader = hass.data[LOVELACE_DATA].dashboards[None]
    config = {"strategy": {"type": "areas", "include": ["kitchen"]}, "views": []}
    expected = source_identity(config)
    assert expected is not None
    await loader.async_save(config)
    captured, resume = asyncio.Event(), asyncio.Event()
    executor = hass.async_add_executor_job
    loop_thread = threading.get_ident()
    encoding_threads: list[int] = []

    async def pause(target: Callable[..., Any], *args: Any) -> Any:
        if len(args) == 2 and args[0] is None and isinstance(args[1], dict):
            captured.set()
            await resume.wait()

            def run() -> Any:
                encoding_threads.append(threading.get_ident())
                return target(*args)

            return await executor(run)
        return await executor(target, *args)

    monkeypatch.setattr(hass, "async_add_executor_job", pause)
    task = asyncio.create_task(async_load_dashboard(hass, None))
    try:
        await asyncio.wait_for(captured.wait(), 5)
        config["strategy"]["include"][0] = "changed"
        await loader.async_save({"views": [{"title": "Next"}]})
    finally:
        resume.set()
    loaded = await task
    assert loaded.config == {
        "strategy": {"type": "areas", "include": ["kitchen"]},
        "views": [],
    }
    assert loaded.source == expected
    assert encoding_threads and all(t != loop_thread for t in encoding_threads)


async def test_unsupported_source_has_no_binding(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unsupported semantic values retain the read-only config without another hash."""
    assert await async_setup_component(hass, "lovelace", {})
    config = {"views": [], "metadata": {1: "unsupported object key"}}
    loader = hass.data[LOVELACE_DATA].dashboards[None]
    monkeypatch.setattr(loader, "async_load", AsyncMock(return_value=config))
    loaded = await async_load_dashboard(hass, None)
    assert loaded.config == config
    assert loaded.source is None
