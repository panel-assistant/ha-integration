"""Retain acknowledged manual intent through failed retirement and reload."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import storage
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from tests.test_entity_filter_documents import _dashboard
from tests.test_entity_filter_manual_conflict import WsFactory, _setup
from tests.test_entity_filter_manual_conflict import hass_storage as hass_storage
from tests.test_entity_filter_manual_rework import (
    _fail_file_write,
    _named_dashboard,
    _named_edit,
)


@pytest.mark.parametrize(
    ("failure", "reload"),
    [(None, True), ("index", True), ("index", False), ("unlink", True)],
)
async def test_retirement_preserves_attributed_intent_after_recovery(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
    failure: str | None,
    reload: bool,
) -> None:
    """A real index-write failure must not orphan a confirmed manual edit."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    dashboard = "dashboard-retirement"
    created = await _named_dashboard(hass, client, service, dashboard, original)
    accepted = await _named_edit(client, dashboard, original, "pinned")
    assert accepted["stored"] is True and accepted["changed"] is True
    before = await service.async_get_document(dashboard)
    active = Store[dict[str, Any]](hass, 1, documents.storage_key(dashboard))
    index = Store[dict[str, Any]](hass, 1, documents.INDEX_KEY)
    archive = Store[dict[str, Any]](
        hass, 1, f"{active.key}.retired.{before['incarnation']}"
    )
    assert await active.async_load() == before
    assert dashboard in (await index.async_load())["dashboards"]

    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    with monkeypatch.context() as patch:
        if failure is not None:
            if failure == "index":
                _fail_file_write(patch, index.path)
            else:
                unlink = storage.os.unlink

                def refuse_active(path: Any, *args: Any, **kwargs: Any) -> None:
                    if str(path) == active.path:
                        raise PermissionError("controlled active removal failure")
                    unlink(path, *args, **kwargs)

                patch.setattr(storage.os, "unlink", refuse_active)
            with pytest.raises(OSError):
                await service.async_refresh()
        else:
            await service.async_refresh()

    if reload:
        # The old owner's in-memory locator cannot rescue persisted state.
        service.async_stop()
        hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
        service = await documents.async_setup_filter_documents(hass)
    await service.async_refresh()
    await service.async_refresh()
    disk_index = await index.async_load()
    assert sum(row["storage_key"] == archive.key for row in disk_index["retired"]) == 1
    assert (
        sum(row["storage_key"] == archive.key for row in service.retirement.retired)
        == 1
    )
    assert await service.async_get_document(dashboard) is None
    assert await active.async_load() is None
    retained = await archive.async_load()
    for field in (
        "incarnation",
        "pins",
        "exclusions",
        "manual_entries",
        "edit_revision",
    ):
        assert retained[field] == before[field]
    assert retained["retired_at"]


async def test_browser_only_automatic_metadata_is_archived_when_dashboard_is_deleted(
    hass: HomeAssistant,
    hass_ws_client: WsFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Automatic attribution survives deletion without pins or panel scope."""
    client, service, original = await _setup(hass, hass_ws_client, monkeypatch)
    dashboard = "dashboard-browser-retirement"
    created = await _named_dashboard(hass, client, service, dashboard, original)
    await _named_edit(client, dashboard, original, "pinned")
    accepted = await _named_edit(client, dashboard, original, "automatic")
    assert accepted["stored"] is True and accepted["changed"] is True
    for panel_id in list(service.panels):
        await service.async_remove_panel(panel_id)
    await service.async_report_browser(dashboard)
    await service.async_refresh()
    assert service.diagnostics()["scopes"] == {}
    before = await service.async_get_document(dashboard)
    assert before["pins"] == [] and before["exclusions"] == []
    assert before["manual_entries"][original]["mode"] == "automatic"
    active = Store[dict[str, Any]](hass, 1, documents.storage_key(dashboard))
    assert await active.async_load() == before

    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    await _dashboard(client, "delete", dashboard_id=created["id"])
    await hass.async_block_till_done()
    await service.async_refresh()
    service.async_stop()
    hass.data[documents.DOMAIN].pop(documents.DATA_DOCUMENTS)
    restored = await documents.async_setup_filter_documents(hass)
    retired = [
        row
        for row in restored.diagnostics()["retired"]
        if row["dashboard"] == dashboard and row["incarnation"] == before["incarnation"]
    ]
    assert len(retired) == 1
    archive = await Store[dict[str, Any]](
        hass, 1, retired[0]["storage_key"]
    ).async_load()
    for field in ("incarnation", "manual_entries", "edit_revision"):
        assert archive[field] == before[field]
    assert await active.async_load() is None
