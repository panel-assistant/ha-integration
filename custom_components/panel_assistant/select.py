"""Native select entities, dormant unless native entities are turned on."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EVENT_PANELS_UPDATED, MAX_LENGTH_STATE_STATE, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from .native import NativeEntity, async_setup_native_platform
from .runtime import HaPaneldConfigEntry
from .transport_sessions import PanelSession, async_manage, session_manages

_RETRY_INTERVAL = timedelta(minutes=1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaPaneldConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a select for each select channel a panel describes."""
    async_setup_native_platform(
        hass, entry, Platform.SELECT, async_add_entities, NativeSelect
    )

    async_setup_native_platform(
        hass, entry, Platform.TEXT, async_add_entities, _home_picker
    )


def _home_picker(
    entry_id: str, session: PanelSession, descriptor: Mapping[str, Any]
) -> HomeDashboardPicker | None:
    """Offer a second control for the existing home text channel."""
    if descriptor["channel"] != "home_dashboard" or not session_manages(session):
        return None
    return HomeDashboardPicker(
        entry_id,
        session,
        {
            **descriptor,
            "unique_suffix": "home_dashboard_picker",
            "translation_key": "home_dashboard_picker",
            "enabled_default": False,
        },
    )


class NativeSelect(NativeEntity, SelectEntity):
    """A panel setting chosen from option codes, translated by state key."""

    @property
    def options(self) -> list[str]:
        """Return the option codes the panel declared."""
        return list(self.descriptor["options"] or ())

    @property
    def current_option(self) -> str | None:
        """Return the reported option code."""
        value: str | None = self.reported_value
        return value

    async def async_select_option(self, option: str) -> None:
        """Choose an option by its code."""
        await self.async_command(option)


class HomeDashboardPicker(NativeEntity, SelectEntity):
    """Choose a saved route from the panel account's Configure list."""

    def __init__(
        self, entry_id: str, session: PanelSession, descriptor: Mapping[str, Any]
    ) -> None:
        """Start with no catalogue until the entity is enabled."""
        super().__init__(entry_id, session, descriptor)
        self._paths: dict[str, str] = {}
        self._loaded_session: str | None = None
        self._pending = False

    async def async_added_to_hass(self) -> None:
        """Read only for an enabled entity and follow dashboard changes."""
        await super().async_added_to_hass()

        @callback
        def panels_changed(_event: Event) -> None:
            self._request_catalogue()

        @callback
        def retry(_now: datetime) -> None:
            if self._pending:
                self._request_catalogue()

        self.async_on_remove(
            async_track_time_interval(self.hass, retry, _RETRY_INTERVAL)
        )

        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_PANELS_UPDATED, panels_changed)
        )
        self._refresh()

    @callback
    def _request_catalogue(self) -> None:
        # Core coalesces overlapping updates. Remember a change during a read.
        self._pending = True
        # Acknowledge full_end before asking the panel for its dashboard list.
        self.hass.async_create_task(
            self.async_update_ha_state(force_refresh=True),
            "Refresh home dashboard choices",
            eager_start=False,
        )

    @callback
    def _refresh(self) -> None:
        """Fetch once the new session is ready, never using a former account's list."""
        session = self.session
        if session is None or session.token != self._loaded_session:
            self._paths.clear()
            self._loaded_session = None
            if session is not None and session.full_sync_complete:
                self._request_catalogue()
        super()._refresh()

    async def async_update(self) -> None:
        """Refresh options without writing the panel's route."""
        while True:
            self._pending = False
            session = self.session
            if (
                session is None
                or not session.full_sync_complete
                or not session_manages(session)
            ):
                return
            try:
                result = await async_manage(
                    self.hass, session, "config.home_dashboards"
                )
            except HomeAssistantError:
                result = {}
            if not self._pending:
                break
        if session is not self.session:
            return
        items = result.get("items")
        if result.get("queried") is not True or not isinstance(items, list):
            # A removed dashboard must not stay selectable after a failed refresh.
            self._paths.clear()
            self._loaded_session = None
            self._pending = True
            return
        paths = {"account_default": ""}
        for item in items:
            if not isinstance(item, dict):
                continue
            path, title = item.get("path"), item.get("title")
            if not isinstance(path, str) or not path or not isinstance(title, str):
                continue
            # Titles can repeat. Keep the whole path even for very long names.
            suffix = f" ({path})"
            if len(suffix) < MAX_LENGTH_STATE_STATE:
                paths[title[: MAX_LENGTH_STATE_STATE - len(suffix)] + suffix] = path
        self._paths = paths
        self._loaded_session = session.token

    @property
    def available(self) -> bool:
        """Only offer choices read on this connection."""
        session = self.session
        return (
            session is not None
            and self._loaded_session == session.token
            and super().available
        )

    @property
    def options(self) -> list[str]:
        """Keep a custom or removed route visible until explicitly replaced."""
        options = list(self._paths)
        if self.current_option == "custom":
            options.append("custom")
        return options

    @property
    def current_option(self) -> str | None:
        """Match the exact route, including any view, query or fragment."""
        value = self.reported_value
        if value is None or not self._paths:
            return None
        return next(
            (option for option, path in self._paths.items() if path == value), "custom"
        )

    async def async_select_option(self, option: str) -> None:
        """Use the same writer as the Home dashboard text entity."""
        if option != "custom":
            await self.async_command(self._paths[option])
