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
from collections.abc import Callable, Iterable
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


class _Admission:
    """One filtered report's admission, held through every await of its write.

    The report was admitted for one incarnation of the dashboard and one user;
    the writer's recheck keeps both, and that each id is still known to Home
    Assistant and readable by that user.
    """

    def __init__(
        self,
        documents: EntityFilterDocuments,
        user: Any,
        dashboard: str,
        incarnation: str | None,
        active: Callable[[], bool],
    ) -> None:
        self._documents, self._user, self._dashboard = documents, user, dashboard
        self._incarnation, self._active = incarnation, active
        self._registry = er.async_get(documents.hass)
        self._metadata = dashboard_metadata(documents, user, dashboard)

    def current(self) -> bool:
        documents, dashboard = self._documents, self._dashboard
        document = documents.documents.get(dashboard)
        return (
            self._active()
            and self._metadata is not None
            and document is not None
            and document["incarnation"] == self._incarnation
            and document["identity"] == self._metadata["identity"]
            and not document.get("diagnostic_only")
            and dashboard not in documents.invalid
            and dashboard not in documents.retirement._retired_contexts
            and dashboard_metadata(documents, self._user, dashboard) == self._metadata
        )

    def readable(self, entity_id: str) -> bool:
        hass = self._documents.hass
        return (
            hass.states.get(entity_id) is not None
            or entity_id in self._registry.entities
        ) and self._user.permissions.check_entity(entity_id, POLICY_READ)

    def recheck(self, ids: Iterable[str]) -> Callable[[], bool]:
        held = tuple(ids)
        return lambda: self.current() and all(self.readable(i) for i in held)


async def async_add_reported_misses(
    documents: EntityFilterDocuments,
    user: Any,
    dashboard: str,
    incarnation: str | None,
    missing: list[str],
    active: Callable[[], bool],
) -> int:
    """Return how many reported misses joined the dashboard's observed set."""
    hass = documents.hass
    async with documents.lock:
        admission = _Admission(documents, user, dashboard, incarnation, active)
        if not admission.current():
            return 0
        wanted = sorted(
            {
                entity_id
                for entity_id in missing
                if hass.states.get(entity_id) is not None
                and user.permissions.check_entity(entity_id, POLICY_READ)
            }
        )
        document = documents.documents[dashboard]
        # An owner's exclusion wins: an excluded id stays out however often a
        # panel asks for it, and is neither recorded nor counted as added.
        held = set(document["effective"]) | set(document["exclusions"])
        additions = tuple(i for i in wanted if i not in held)
        # Another panel's seed can hold the id unmarked, or static analysis alone
        # can hold it effective with no observed row; only a marked row reaches a
        # handed-over panel that takes runtime additions and not static ones.
        observed = document["observed"]
        unmarked = tuple(
            i
            for i in wanted
            if i not in document["exclusions"]
            and (
                (i not in observed and i in document["effective"])
                or (
                    i in observed
                    and not observed[i].get("unfiltered")
                    and not observed[i].get("reported")
                )
            )
        )
        if not additions and not unmarked:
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
        marked = additions + unmarked
        if not await documents.async_confirm_consumption(
            dashboard, marked, admission.recheck(marked), reason="panel_report"
        ):
            return 0
    if not additions:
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
    incarnation: str | None,
    used: list[str],
    active: Callable[[], bool],
) -> bool:
    """Count the report-day and refresh what a filtered panel render used.

    Only ids the evidence owner would admit (known to Home Assistant and
    readable by the panel's user) count, and only on the incarnation of the
    dashboard the report was admitted for.
    """
    async with documents.lock:
        admission = _Admission(documents, user, dashboard, incarnation, active)
        if not admission.current():
            return False
        admitted = [i for i in dict.fromkeys(used) if admission.readable(i)]
        if not admitted:
            return False
        return await documents.async_record_report_day(
            dashboard, admitted, admission.recheck(admitted)
        )
