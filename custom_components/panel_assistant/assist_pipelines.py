"""The voice assistants Home Assistant offers for a panel."""

from __future__ import annotations

from homeassistant.components import assist_pipeline
from homeassistant.components.assist_pipeline import Pipeline
from homeassistant.components.assist_pipeline import pipeline as core_pipeline
from homeassistant.core import HomeAssistant, callback


@callback
def async_get_pipelines(hass: HomeAssistant) -> list[Pipeline]:
    """Return the saved assistants and those that hear and speak by themselves.

    From Home Assistant 2027.1 its own pickers offer the second kind too, but it
    lists them apart, by a function it does not export.
    """
    live = getattr(core_pipeline, "async_get_conversation_entity_pipelines", None)
    saved = assist_pipeline.async_get_pipelines(hass)
    return saved if live is None else [*saved, *live(hass)]
