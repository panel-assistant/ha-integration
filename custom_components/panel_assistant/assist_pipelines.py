"""The voice assistants Home Assistant offers for a panel."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback

if TYPE_CHECKING:
    from homeassistant.components.assist_pipeline import Pipeline


@callback
def async_get_pipelines(hass: HomeAssistant) -> list[Pipeline]:
    """Return the saved assistants and those that hear and speak by themselves.

    From Home Assistant 2027.1 its own pickers offer the second kind too, but it
    lists them apart, by a function it does not export. Assist is optional: only
    call this once ``assist_pipeline`` is loaded.
    """
    from homeassistant.components import assist_pipeline
    from homeassistant.components.assist_pipeline import pipeline as core_pipeline

    live = getattr(core_pipeline, "async_get_conversation_entity_pipelines", None)
    saved = assist_pipeline.async_get_pipelines(hass)
    return saved if live is None else [*saved, *live(hass)]
