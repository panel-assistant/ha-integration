"""One stored filter document, and the writes Core did not confirm."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .entity_filter_documents import EntityFilterDocuments

import asyncio
import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from .const import DOMAIN

DATA_DOCUMENTS = "entity_filter_documents"

_DATA_UNCONFIRMED_WRITE = "entity_filter_unconfirmed_write"


@dataclass(frozen=True)
class _UnconfirmedWrite:
    key: str
    version: int
    minor_version: int
    snapshot: dict[str, Any]
    owner: EntityFilterDocuments | None
    rollback_required: bool = False


def _missing_document(path: Path) -> bool:
    return not any(
        item == path or item.name.startswith(f"{path.name}.corrupt.")
        for item in path.parent.iterdir()
    )


class _ManualStore(Store[dict[str, Any]]):
    """Confirm readable saved data, retaining custody through cancellation."""

    confirmed: dict[str, Any] | None = None

    async def _save_immediate(
        self, data: dict[str, Any], snapshot: dict[str, Any], *, restoring: bool
    ) -> None:
        stopping = self.hass.state is CoreState.stopping
        if not restoring and (stopping or self.hass.state is CoreState.final_write):
            raise OSError("Filter document storage is stopping")
        try:
            await super().async_save(snapshot)
            if stopping:
                # Store defers writes during STOPPING. Flush the exact allowed
                # restoration now and clear its queued final-write callback.
                await super()._async_handle_write_data()  # type: ignore[no-untyped-call]
        except WriteError:
            # Core 2027.1 (#195133) raises a failed write where earlier Cores
            # logged it; it may follow the rename, so the readback decides.
            pass
        for attempt in range(2):
            try:
                # A fresh reader cannot return this writer's pending data.
                saved = await Store[dict[str, Any]](
                    self.hass,
                    self.version,
                    self.key,
                    minor_version=self.minor_version,
                    read_only=True,
                ).async_load()
                break
            except HomeAssistantError as err:
                if attempt == 0:
                    continue
                state = self.hass.data.setdefault(DOMAIN, {})
                owner = state.get(DATA_DOCUMENTS)
                state.setdefault(
                    _DATA_UNCONFIRMED_WRITE,
                    _UnconfirmedWrite(
                        self.key, self.version, self.minor_version, snapshot, owner
                    ),
                )
                if owner is not None:
                    owner.unavailable["index"] = "storage_error"
                raise OSError("Filter document write outcome is unknown") from err
        if saved != snapshot:
            raise OSError("Filter document storage did not retain the saved data")
        self.confirmed = data

    async def async_save(
        self, data: dict[str, Any], *, rollback: _UnconfirmedWrite | None = None
    ) -> None:
        snapshot = copy.deepcopy(data)
        self.confirmed = None
        pending = self.hass.data.get(DOMAIN, {}).get(_DATA_UNCONFIRMED_WRITE)
        if pending is not rollback or (
            rollback is not None
            and (
                not rollback.rollback_required
                or self.key != rollback.key
                or data is not rollback.snapshot
            )
        ):
            raise OSError("Filter document storage requires a validated reload")
        task = self.hass.async_create_task(
            self._save_immediate(data, snapshot, restoring=rollback is not None),
            f"{DOMAIN} filter document write",
            eager_start=False,
        )
        cancellation = None
        while not task.done():
            try:
                # Cancellation of this wait never cancels the owned transaction.
                await asyncio.wait((task,))
            except asyncio.CancelledError as err:
                cancellation = err
        task.result()
        if cancellation is not None:
            raise cancellation


def storage_key(dashboard: str) -> str:
    """Return the Store key for one registered dashboard."""
    return f"{DOMAIN}.entity_filter.{dashboard}"


@dataclass(frozen=True)
class PublishedDocumentFence:
    """One confirmed analysis and the document revisions selected by a reader."""

    dashboard: str
    context: tuple[Any, ...]
    identity: str
    revision: int
    edit_revision: int
    source_revision: int
    source_version: str | None
    source_hash: str | None
    static: tuple[str, ...]


@dataclass(frozen=True)
class PublishedReadFence:
    """An owner-local read fence, never permission or authority to serve."""

    documents: tuple[PublishedDocumentFence, ...]
