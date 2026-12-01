"""Add entities a filtered panel read and did not have to its dashboard's set.

A panel rendering with a filter reports, per dashboard, the entity ids its
frontend asked for that were absent from the stream. Each one that exists in
Home Assistant and that the panel's user may read is something the dashboard
needs at render time and the configuration read did not find (a template or
card that computes the id), so it joins the dashboard's observed set.

The same filtered reports keep the set current: the ids a filtered render
read or missed refresh their observed rows, and the first such report on a day
counts a report-day, after which an observed entity unused for 30 report-days
leaves.

Reads from an unfiltered or held render are not used here: they include the
frontend's own start-up reads of every state, which say nothing about the
dashboard. Those stay evidence only, and neither count a day nor refresh.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.helpers import entity_registry as er

from .entity_filter_evidence import dashboard_metadata

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments

_LOGGER = logging.getLogger(__name__)

# The control-plane design's ceiling for one selector or template (section 4,
# a starting value): more than this from one report is treated like a broad
# selector and adds nothing, so a card that walks every entity cannot turn the
# filter off unnoticed.
MAX_REPORTED_ADDITIONS = 250


async def async_add_reported_misses(
    documents: EntityFilterDocuments,
    user: Any,
    dashboard: str,
    missing: list[str],
    active: Callable[[], bool],
) -> int:
    """Return how many reported misses joined the dashboard's observed set."""
    hass = documents.hass
    wanted = sorted(
        {
            entity_id
            for entity_id in missing
            if hass.states.get(entity_id) is not None
            and user.permissions.check_entity(entity_id, POLICY_READ)
        }
    )
    if not wanted:
        return 0
    async with documents.lock:
        document = documents.documents.get(dashboard)
        if (
            document is None
            or document.get("diagnostic_only")
            or dashboard in documents.invalid
            or not active()
        ):
            return 0
        # An owner's exclusion wins: an excluded id stays out however often a
        # panel asks for it, and is neither recorded nor counted as added.
        held = set(document["effective"]) | set(document["exclusions"])
        additions = tuple(i for i in wanted if i not in held)
        if not additions:
            return 0
        if len(additions) > MAX_REPORTED_ADDITIONS:
            _LOGGER.warning(
                "Entity filter: a panel reported %d entities missing on dashboard "
                "%s, more than %d; none were added",
                len(additions),
                dashboard,
                MAX_REPORTED_ADDITIONS,
            )
            return 0
        if not await documents.async_confirm_consumption(
            dashboard, additions, active, reason="panel_report"
        ):
            return 0
    _LOGGER.info(
        "Entity filter: added %d entities a panel needed on dashboard %s: %s",
        len(additions),
        dashboard,
        ", ".join(additions),
    )
    return len(additions)


async def async_record_filtered_reads(
    documents: EntityFilterDocuments,
    user: Any,
    dashboard: str,
    used: list[str],
    active: Callable[[], bool],
) -> bool:
    """Count the report-day and refresh what a filtered panel render used.

    Only ids the evidence owner would admit (known to Home Assistant and
    readable by the panel's user) count, and only for the dashboard the report
    was admitted for: a replaced or retiring dashboard is left alone.
    """
    hass = documents.hass
    registry = er.async_get(hass)
    admitted = [
        entity_id
        for entity_id in dict.fromkeys(used)
        if (hass.states.get(entity_id) is not None or entity_id in registry.entities)
        and user.permissions.check_entity(entity_id, POLICY_READ)
    ]
    if not admitted:
        return False
    async with documents.lock:
        document = documents.documents.get(dashboard)
        metadata = dashboard_metadata(documents, user, dashboard)
        if (
            document is None
            or metadata is None
            or document["identity"] != metadata["identity"]
            or document.get("diagnostic_only")
            or dashboard in documents.invalid
            or dashboard in documents._retired_contexts
            or not active()
        ):
            return False
        return await documents.async_record_report_day(dashboard, admitted, active)
