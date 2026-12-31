"""Read dashboard configuration through Home Assistant's Lovelace boundary."""

import copy
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant

from .entity_filter_source import SourceIdentity, source_identity
from .entity_filter_streamline import (
    StreamlineInputs,
    async_load_streamline_inputs,
    uses_streamline,
)


class AnalysisUnavailable(Exception):
    """The installed Lovelace API cannot supply a dashboard for analysis."""


@dataclass(frozen=True, init=False)
class LoadedDashboard:
    """An owned source snapshot; callers receive independent configuration copies."""

    dashboard: str | None
    _config: dict[str, Any] | None = field(repr=False)
    source: SourceIdentity | None = None
    streamline: StreamlineInputs | None = None

    def __init__(
        self,
        dashboard: str | None,
        config: dict[str, Any] | None,
        source: SourceIdentity | None = None,
        streamline: StreamlineInputs | None = None,
    ) -> None:
        """Preserve the existing constructor while retaining a private snapshot."""
        object.__setattr__(self, "dashboard", dashboard)
        object.__setattr__(self, "_config", copy.deepcopy(config))
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "streamline", streamline)

    @property
    def uses_areas_strategy(self) -> bool:
        """Whether Home Assistant generates the dashboard from area membership."""
        strategy = (self._config or {}).get("strategy")
        return isinstance(strategy, dict) and strategy.get("type") == "areas"

    @property
    def config(self) -> dict[str, Any] | None:
        """Return a copy so analysis cannot drift from the captured identity."""
        return copy.deepcopy(self._config)


def _bind_source(dashboard: str | None, config: dict[str, Any]) -> LoadedDashboard:
    """Bind an owned parsed source off the event loop, without generating views."""
    return LoadedDashboard(dashboard, config, source_identity(config))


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
    hass: HomeAssistant,
    dashboard: str | None,
    *,
    force: bool = False,
    include_streamline: bool = True,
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
        # Capture before yielding: Core may replace or mutate its cached config
        # while encoding runs. The executor only receives this owned snapshot.
        snapshot = copy.deepcopy(config)
        loaded = await hass.async_add_executor_job(_bind_source, resolved, snapshot)
        if not include_streamline:
            return loaded
        if not await hass.async_add_executor_job(uses_streamline, snapshot):
            return loaded
        # External definitions belong to this analysis snapshot. They never alter
        # the raw Core configuration or its protocol source identity.
        inputs = await async_load_streamline_inputs(hass)
        return LoadedDashboard(resolved, snapshot, loaded.source, inputs)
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
