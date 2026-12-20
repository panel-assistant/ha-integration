"""Owner's binding renderer choice for one panel."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

AUTOMATIC = "automatic"
_KEY = "renderer_preference"


def renderer_preference(entry: ConfigEntry) -> str:
    """Keep a pin visible even if a new profile drops the engine."""
    value = entry.data.get(_KEY)
    return value if isinstance(value, str) else AUTOMATIC


@callback
def set_renderer_preference(
    hass: HomeAssistant,
    entry: ConfigEntry,
    preference: str,
    order: tuple[str, ...],
) -> None:
    """Persist a pin or clear it to follow the profile again."""
    data = dict(entry.data)
    if preference == AUTOMATIC:
        data.pop(_KEY, None)
    elif preference in order:
        data[_KEY] = preference
    else:
        raise ValueError("Renderer outside panel profile")
    if hass.config_entries.async_update_entry(entry, data=data):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is not None:
            runtime.coordinator.async_update_listeners()
