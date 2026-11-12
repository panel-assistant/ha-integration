"""Read dashboard configuration through Home Assistant's Lovelace boundary."""

import copy
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant


class AnalysisUnavailable(Exception):
    """The installed Lovelace API cannot supply a dashboard for analysis."""


@dataclass(frozen=True)
class LoadedDashboard:
    """A resolved dashboard and its explicit configuration, if one exists."""

    dashboard: str | None
    config: dict[str, Any] | None


async def async_list_dashboards(hass: HomeAssistant) -> list[dict[str, str]]:
    """List reviewable dashboards through the same guarded Core boundary."""
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        dashboards = hass.data[LOVELACE_DATA].dashboards
        if not isinstance(dashboards, dict):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard registry")
        result = []
        for key, loader in dashboards.items():
            if key is None and dashboards.get("lovelace"):
                continue
            if key is not None and not isinstance(key, str):
                raise AnalysisUnavailable("Unsupported Lovelace dashboard key")
            config = loader.config
            if config is not None and not isinstance(config, dict):
                raise AnalysisUnavailable("Unsupported Lovelace dashboard metadata")
            title = (config or {}).get("title") or key or "Overview"
            result.append({"dashboard": key or "lovelace", "title": str(title)})
        return sorted(
            result, key=lambda row: (row["title"].casefold(), row["dashboard"])
        )
    except AnalysisUnavailable:
        raise
    except Exception as err:
        raise AnalysisUnavailable("Lovelace dashboard analysis is unavailable") from err


async def async_load_dashboard(
    hass: HomeAssistant, dashboard: str | None, *, force: bool = False
) -> LoadedDashboard:
    """Load without forcing a reload or generating an automatic dashboard."""
    try:
        # Keep the Core integration's internal API confined to this boundary.
        from homeassistant.components.lovelace.const import (
            LOVELACE_DATA,
            ConfigNotFound,
        )

        dashboards = hass.data[LOVELACE_DATA].dashboards
        if not isinstance(dashboards, dict):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard registry")

        resolved = dashboard
        if dashboard in (None, "lovelace"):
            resolved = "lovelace" if dashboards.get("lovelace") else None
        loader = dashboards[resolved]
        try:
            config = await loader.async_load(force)
        except ConfigNotFound:
            return LoadedDashboard(resolved, None)
        if not isinstance(config, dict):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard configuration")
        views = config.get("views", [])
        if not isinstance(views, list) or any(
            not isinstance(view, dict) for view in views
        ):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard views")
        return LoadedDashboard(resolved, copy.deepcopy(config))
    except AnalysisUnavailable:
        raise
    except Exception as err:
        raise AnalysisUnavailable("Lovelace dashboard analysis is unavailable") from err


def dashboard_registry(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Snapshot registered frontend identities, keeping Core APIs at this boundary."""
    try:
        from homeassistant.components.frontend import DATA_PANELS
        from homeassistant.components.lovelace.const import LOVELACE_DATA

        dashboards = hass.data[LOVELACE_DATA].dashboards
        if not isinstance(dashboards, dict):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard registry")
        result = {}
        for path in hass.data.get(DATA_PANELS, {}):
            key = "lovelace" if path == "lovelace" else path
            loader = dashboards.get(key)
            if loader is None and key == "lovelace":
                loader = dashboards.get(None)
            # Only dashboard pages belong to the filter domain. Frontend
            # registration alone also includes settings and developer tools.
            if loader is None and key != "home":
                continue
            metadata = loader.config if loader is not None else None
            if metadata is not None and not isinstance(metadata, dict):
                raise AnalysisUnavailable("Unsupported dashboard metadata")
            result[key] = {
                "identity": str((metadata or {}).get("id") or key),
                "mode": loader.mode if loader is not None else "builtin",
                "title": str((metadata or {}).get("title") or key),
            }
        return result
    except AnalysisUnavailable:
        raise
    except Exception as err:
        raise AnalysisUnavailable("Unsupported Lovelace dashboard registry") from err
