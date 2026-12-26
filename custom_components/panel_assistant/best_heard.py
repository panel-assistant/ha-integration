"""The panel that heard a wake word best answers it, within one area.

Two panels in a room often hear the same wake word. Home Assistant lets the
first one through (``WAKE_WORD_COOLDOWN``) and refuses the rest, whichever of
them the person was speaking to. Here the panels of one area that listen for the
same words are told which words they share (``voice_shared_wake_words``). On
such a word a panel stays silent and sends how well it heard it as the
``wake_claim`` of its ``voice_run``. The run's answer is the verdict: a result
for the best heard panel, and for the others Core's own duplicate wake error,
which panels already end quietly.

A panel that shares no wake word, or whose app does not take part, is told
nothing, sends no claim and is never held.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .device_areas import entity_area_id
from .transport_sessions import async_get_sessions

if TYPE_CHECKING:
    from .assist_satellite import PanelAssistSatellite

_LOGGER = logging.getLogger(__name__)

# How long the first claim waits for the others. Of 206 wake words that two or
# three panels of different makes heard in one room, the last panel fired at most
# 187 ms after the first (median 69 ms); this leaves room for the network.
CLAIM_WINDOW: Final = 0.25

# Core's code for a wake word another satellite already answered.
ERR_DUPLICATE_WAKE_UP: Final = "duplicate_wake_up_detected"


@dataclass(frozen=True, slots=True)
class _Claim:
    """How well one panel heard the wake word, on the session that said so."""

    session: str | None
    rank: tuple[float, float]
    verdict: asyncio.Future[bool]


@dataclass(slots=True)
class _Contest:
    """The claims on one wake word, heard in one area."""

    area_id: str
    opened: float
    claims: dict[str, _Claim] = field(default_factory=dict)
    timer: asyncio.TimerHandle | None = None


class BestHeard:
    """Decides which panel of an area answers a wake word."""

    def __init__(
        self, hass: HomeAssistant, satellites: dict[str, PanelAssistSatellite]
    ) -> None:
        """Start with no wake word being decided among these panels, by entry."""
        self._hass = hass
        self._satellites = satellites
        # By phrase, as Core keeps its own record of the last wake word.
        self._contests: dict[str, _Contest] = {}

    @callback
    def async_follow_areas(self) -> None:
        """Follow panels as they move between areas."""

        @callback
        def _moved(event: Event[Any]) -> None:
            if "area_id" in event.data.get("changes", {}):
                self.sync()

        self._hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _moved)
        self._hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _moved)

    def _takes_part(self) -> dict[str, tuple[str, frozenset[str]]]:
        """Each panel that can stay silent for another: its area and phrases."""
        entities = er.async_get(self._hass)
        found = {}
        for entry_id, satellite in self._satellites.items():
            phrases = satellite.claimable_phrases
            area_id = entity_area_id(
                self._hass, entities.async_get(satellite.entity_id)
            )
            if phrases and area_id is not None:
                found[entry_id] = (area_id, phrases)
        return found

    @callback
    def sync(self) -> None:
        """Tell each panel which of its wake words another in its area shares."""
        taking_part = self._takes_part()
        heard = Counter(
            (area_id, phrase)
            for area_id, phrases in taking_part.values()
            for phrase in phrases
        )
        for entry_id, satellite in self._satellites.items():
            area_id, phrases = taking_part.get(entry_id, ("", frozenset()))
            satellite.share_phrases(
                {phrase for phrase in phrases if heard[area_id, phrase] > 1}
            )

    @callback
    def claim(
        self, entry_id: str, phrase: str, claim: dict[str, float] | None
    ) -> asyncio.Future[bool] | None:
        """Whether this panel answers its wake word; None when nothing holds it."""
        # Loaded by now: a satellite only exists once Assist is set up.
        from homeassistant.components.assist_pipeline.const import (
            DATA_LAST_WAKE_UP,
            WAKE_WORD_COOLDOWN,
        )

        contest = self._contests.get(phrase)
        area_id, _ = self._takes_part().get(entry_id, (None, None))
        if contest is None and (claim is None or area_id is None):
            return None
        loop = self._hass.loop
        verdict: asyncio.Future[bool] = loop.create_future()
        if (
            claim is None
            or area_id is None
            or (contest is not None and area_id != contest.area_id)
        ):
            # The wake word belongs to the area whose panel sent it first, as it
            # did when that panel's turn went straight to Core.
            verdict.set_result(False)
            return verdict
        if contest is None:
            last = self._hass.data.get(DATA_LAST_WAKE_UP, {}).get(phrase)
            if last is not None and time.monotonic() - last < WAKE_WORD_COOLDOWN:
                # Already answered. Core would say so too, after the panel's chime.
                verdict.set_result(False)
                return verdict
            contest = self._contests[phrase] = _Contest(area_id, loop.time())
            contest.timer = loop.call_later(CLAIM_WINDOW, self._decide, phrase)
        replaced = contest.claims.get(entry_id)
        if replaced is not None and not replaced.verdict.done():
            replaced.verdict.set_result(False)
        # The score only settles equal levels: nearly every wake scores 0.97 to 1.
        contest.claims[entry_id] = _Claim(
            self._session(entry_id), (claim["level"], claim["score"]), verdict
        )
        _LOGGER.debug(
            "%s heard %r after %d ms: %s",
            entry_id,
            phrase,
            (loop.time() - contest.opened) * 1000,
            claim,
        )
        reported = self._reported(contest)
        if all(
            other in reported or self._satellites[other].in_turn
            for other, (area, phrases) in self._takes_part().items()
            if area == contest.area_id and phrase in phrases
        ):
            self._decide(phrase)
        return verdict

    @callback
    def _decide(self, phrase: str) -> None:
        """Let the best heard panel answer."""
        contest = self._contests.pop(phrase)
        if contest.timer is not None:
            contest.timer.cancel()
        # A panel that gave way meanwhile has its answer already.
        ranks = {
            entry_id: claim.rank
            for entry_id, claim in self._reported(contest).items()
            if not claim.verdict.done()
        }
        best = max(ranks, key=lambda entry_id: ranks[entry_id], default=None)
        _LOGGER.debug("%s answers %r", best, phrase)
        for entry_id, claim in contest.claims.items():
            if not claim.verdict.done():
                claim.verdict.set_result(entry_id == best)

    def _reported(self, contest: _Contest) -> dict[str, _Claim]:
        """The claims made on the connection their panel still has.

        A turn ends with its connection, so an earlier claim says nothing for a
        panel that has since reconnected.
        """
        return {
            entry_id: claim
            for entry_id, claim in contest.claims.items()
            if claim.session == self._session(entry_id)
        }

    def _session(self, entry_id: str) -> str | None:
        session = async_get_sessions(self._hass).get(entry_id)
        return None if session is None else session.token
