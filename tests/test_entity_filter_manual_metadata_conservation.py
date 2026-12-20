"""TTL cleanup preserves acknowledged manual intent through real Core callers."""

from datetime import timedelta

import pytest
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from tests.test_entity_filter_admin import _success
from tests.test_entity_filter_observations import Core, _report, _wait_saved
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage


@pytest.mark.parametrize("final_mode", ["pinned", "automatic"])
@pytest.mark.parametrize("expiry", ["raw", "browser_with_fresh_raw"])
async def test_acknowledged_metadata_survives_scope_and_evidence_expiry(
    core: Core,
    monkeypatch: pytest.MonkeyPatch,
    final_mode: str,
    expiry: str,
) -> None:
    """Effective membership cannot decide whether attributed intent is disposable."""
    dashboard = "dashboard-manual-expiry"
    await core.dashboard(dashboard)
    assert await core.service.async_get_document(dashboard) is None
    assert (await _report(core.admin, dashboard, read=["light.static"]))[
        "accepted"
    ] == 1
    await _wait_saved(core.hass, dashboard, {"light.static"})
    assert (await core.service.async_get_document(dashboard))["diagnostic_only"]
    if expiry == "browser_with_fresh_raw":
        await core.service.async_report_browser(dashboard)
        await core.service.async_refresh()

    await admin_api.async_setup_filter_admin(core.hass)
    modes = ["pinned"] if final_mode == "pinned" else ["pinned", "automatic"]
    for mode in modes:
        current = (await _success(core.admin, "get", dashboard=dashboard))["document"]
        result = await _success(
            core.admin,
            "set_mode",
            dashboard=dashboard,
            entity_id="light.static",
            mode=mode,
            incarnation=current["incarnation"],
            edit_revision=current["edit_revision"],
        )
        assert result["stored"] is True
        assert result["changed"] is True
        assert result["serving"] is False
    before = await core.service.async_get_document(dashboard)
    assert before["manual_entries"]["light.static"]["mode"] == final_mode
    assert before["manual_entries"]["light.static"]["actor"]
    assert before["manual_entries"]["light.static"]["at"]
    assert before["edit_revision"] == len(modes)
    assert (
        await Store(core.hass, 1, documents.storage_key(dashboard)).async_load()
        == before
    )

    future = documents.dt_util.utcnow() + timedelta(days=31)
    monkeypatch.setattr(documents.dt_util, "utcnow", lambda: future)
    # Keep the explicit refresh below as the cleanup caller. The browser's
    # reference expires independently of the fresh diagnostic raw report.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 60)
    if expiry == "browser_with_fresh_raw":
        assert (await _report(core.admin, dashboard, read=["light.static"]))[
            "accepted"
        ] == 1
    await core.service.async_refresh()
    after = await core.service.async_get_document(dashboard)
    assert after is not None, "TTL cleanup deleted acknowledged manual intent"
    for field in ("manual_entries", "edit_revision", "incarnation"):
        assert after[field] == before[field]
    if expiry == "raw":
        assert "raw_observations" not in after
    else:
        index = await Store(core.hass, 1, documents.INDEX_KEY).async_load()
        assert dashboard not in index["browsers"]
        assert "light.static" in after["raw_observations"]["ids"]
    assert (
        await Store(core.hass, 1, documents.storage_key(dashboard)).async_load()
        == after
    )

    await core.reload()
    await core.service.async_refresh()
    reloaded = await core.service.async_get_document(dashboard)
    assert reloaded is not None
    for field in ("manual_entries", "edit_revision", "incarnation"):
        assert reloaded[field] == before[field]
    assert (
        await Store(core.hass, 1, documents.storage_key(dashboard)).async_load()
        == reloaded
    )
