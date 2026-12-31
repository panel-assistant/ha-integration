"""The choice and consent to give a new panel an existing panel's place."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .client import PanelAddress, PanelHealth
from .const import SOURCE_USB_INSTALL
from .discovery import markdown_literal
from .discovery_cards import close_offers
from .removed_panels import PanelPlace
from .replacement import (
    REASON_BUSY,
    REASON_CHANGED,
    ReplaceRefusedError,
    async_replace,
)
from .replacement_offer import (
    async_common_texts,
    async_replaceable,
    async_sign_of_life,
    place_labels,
    place_name,
    same_device,
    taken_entity_ids,
)

if TYPE_CHECKING:
    from .config_flow import HaPaneldConfigFlow

# The answer that this panel replaces none; entry ids are never this.
_EXTRA_PANEL = "none"


@dataclass(frozen=True, slots=True)
class _Question:
    """The panel the open question is about, and the places it was offered."""

    did: str
    places: dict[str, PanelPlace]


class ReplacementDialog:
    """One add flow's open question and the answer to recheck before a move."""

    # The entry id whose place this panel takes, or _EXTRA_PANEL once the owner
    # said it takes none; and what the open question is about.
    _replaces: str | None = None
    _asked: _Question | None = None
    # Whether the owner has read what taking that place does, and agreed.
    _consented = False

    def reset(self) -> None:
        """Forget the choice when starting over at another address."""
        self._replaces = self._asked = None

    @property
    def answered(self) -> bool:
        """An extra panel is an answer too."""
        return self._replaces is not None

    @property
    def takes_place(self) -> bool:
        """Whether the owner chose a place for this panel."""
        return self._replaces not in (None, _EXTRA_PANEL)

    def is_listed_elsewhere(self, known: ConfigEntry | None) -> bool:
        """Whether the panel was added meanwhile, and not to the chosen place."""
        return (
            known is not None
            and known.source != SOURCE_IGNORE
            and known.entry_id != self._replaces
        )

    def choose(self, user_input: dict[str, Any] | None = None) -> None:
        """Take the answer; without one, a card has been opened again."""
        if user_input is not None:
            self._replaces, self._consented = user_input["replaces"], False

    def confirm(self, user_input: dict[str, Any] | None = None) -> None:
        """Go ahead, or ask again in a card opened again: the choice may be wrong."""
        self._consented = user_input is not None
        if user_input is None:
            self._replaces = None

    async def async_places_for(
        self, flow: HaPaneldConfigFlow, health: PanelHealth
    ) -> dict[str, PanelPlace]:
        """What this panel could replace; nothing where no window can ask."""
        if (
            flow.source in (SOURCE_USB_INSTALL, "repair_finalize")
            or not health.installation_identity
            or health.discovery_id is None
        ):
            return {}
        return await async_replaceable(flow.hass, health.discovery_id)

    async def async_step(
        self, flow: HaPaneldConfigFlow, address: PanelAddress, health: PanelHealth
    ) -> ConfigFlowResult | None:
        """The question, or why the chosen place cannot be taken; None to go on."""
        if self._asked is not None and health.discovery_id is None:
            # The panel that was asked about no longer says which one it is.
            return flow.async_abort(reason="replacement_changed")
        if self._asked is None or self._asked.did != health.discovery_id:
            self._replaces = None
        if self._replaces is None:
            places = await self.async_places_for(flow, health)
            # Once asked, only an answer goes on, also with nothing left to replace.
            if places or self._asked is not None:
                return await self._async_ask_replaces(flow, address, health, places)
        if self._asked is None or not self.takes_place:
            return None
        place = await self._async_chosen_place(flow, self._asked)
        if place is None:
            return self._place_is_gone(flow, self._asked)
        if not self._consented:
            return await self._async_show_replace_confirm(flow, place)
        if alive := await async_sign_of_life(flow.hass, place, health):
            return await self._async_show_replace_confirm(flow, place, alive)
        if not self._consented or self._replaces != place.entry_id:
            # The card was opened or answered again during these looks.
            return await self.async_step(flow, address, health)
        return None

    async def _async_ask_replaces(
        self,
        flow: HaPaneldConfigFlow,
        address: PanelAddress,
        health: PanelHealth,
        places: dict[str, PanelPlace],
    ) -> ConfigFlowResult:
        """Ask whether this panel is an extra one or takes another's place."""
        assert health.discovery_id is not None
        flow._pending_address = address
        self._asked = _Question(health.discovery_id, places)
        texts = await async_common_texts(flow.hass)
        labels = {
            _EXTRA_PANEL: texts["replace_none"],
            **place_labels(flow.hass, places, texts),
        }
        # The same device under a new identity can only be replacing itself.
        likely = next(
            (
                entry_id
                for entry_id, place in places.items()
                if same_device(place, health)
            ),
            _EXTRA_PANEL,
        )
        return flow.async_show_form(
            step_id="replaces",
            data_schema=vol.Schema(
                {
                    # No default: it would answer for a consent left open elsewhere.
                    vol.Required(
                        "replaces", description={"suggested_value": likely}
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=value, label=label)
                                for value, label in labels.items()
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            description_placeholders={"address": address.stored_value},
        )

    async def _async_chosen_place(
        self, flow: HaPaneldConfigFlow, asked: _Question
    ) -> PanelPlace | None:
        """The place the owner chose, unless it changed since the question.

        Its panel may have connected, or another window given it to a third one.
        """
        key = self._replaces or ""
        shown = asked.places.get(key)
        place = (await async_replaceable(flow.hass, asked.did)).get(key)
        if shown is None or place is None or place.unique_id != shown.unique_id:
            return None
        return place

    def _place_is_gone(
        self, flow: HaPaneldConfigFlow, asked: _Question
    ) -> ConfigFlowResult:
        """This panel has it already, from a second press, or something changed."""
        entry = flow.hass.config_entries.async_get_entry(self._replaces or "")
        return flow.async_abort(
            reason="replacement_successful"
            if entry is not None and entry.unique_id == asked.did
            else "replacement_changed"
        )

    async def _async_show_replace_confirm(
        self, flow: HaPaneldConfigFlow, place: PanelPlace, error: str | None = None
    ) -> ConfigFlowResult:
        taken = taken_entity_ids(flow.hass, place)
        note = (await async_common_texts(flow.hass))["replace_taken"]
        return flow.async_show_form(
            step_id="replace_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "old_panel": markdown_literal(place_name(place)),
                "taken": f"\n\n{note}\n\n" + "\n".join(f"- `{i}`" for i in taken)
                if taken
                else "",
            },
            errors={"base": error} if error is not None else None,
        )

    async def async_take_place(
        self, flow: HaPaneldConfigFlow, address: PanelAddress, data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Give this panel the place its owner chose, and end what the flow owes."""
        assert self._asked is not None
        asked, place = self._asked, await self._async_chosen_place(flow, self._asked)
        job_id, executor = flow._finalizer_job_id, flow._install_executor
        # The move hands the lease back itself: closing the window must not.
        flow._finalizer_job_id = None

        async def added(entry: ConfigEntry) -> None:
            close_offers(flow.hass, address.stored_value, flow.flow_id, pressed=True)
            if job_id is not None and executor is not None:
                await executor.async_consume_finalization(
                    job_id, flow.flow_id, entry.entry_id
                )
            await flow._async_panel_added(entry)

        async def move() -> None:
            try:
                if place is None:
                    raise ReplaceRefusedError(REASON_CHANGED)
                await async_replace(flow.hass, place, asked.did, data, added)
            except Exception:
                if job_id is not None and executor is not None:
                    executor.release_finalizer(job_id, flow.flow_id)
                raise

        try:
            # The browser can drop the request at any moment.
            await asyncio.shield(flow.hass.async_create_task(move()))
        except ReplaceRefusedError as err:
            if place is not None and err.reason == REASON_BUSY:
                return await self._async_show_replace_confirm(
                    flow, place, "replacement_busy"
                )
            return self._place_is_gone(flow, asked)
        return flow.async_abort(reason="replacement_successful")
