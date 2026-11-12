"""Read dashboard configuration through Home Assistant's Lovelace boundary."""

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
    hass: HomeAssistant, dashboard: str | None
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
            config = await loader.async_load(False)
        except ConfigNotFound:
            return LoadedDashboard(resolved, None)
        if not isinstance(config, dict):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard configuration")
        views = config.get("views", [])
        if not isinstance(views, list) or any(
            not isinstance(view, dict) for view in views
        ):
            raise AnalysisUnavailable("Unsupported Lovelace dashboard views")
        return LoadedDashboard(resolved, config)
    except AnalysisUnavailable:
        raise
    except Exception as err:
        raise AnalysisUnavailable("Lovelace dashboard analysis is unavailable") from err
