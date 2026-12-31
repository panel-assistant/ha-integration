"""Current-analysis reads must describe the source that produced their static IDs.

The context handler is registered only in this fixture. All source changes use
Core's saved Lovelace config; document reads and manual edits use real commands.
"""

import copy
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import websocket_api
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_admin as admin_api
from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_transport import ws_filter_context
from custom_components.panel_assistant.lovelace_adapter import LoadedDashboard
from tests.test_entity_filter_context import _browser_context
from tests.test_entity_filter_observations import Core, _config, _report
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_transport import _send

_PREFIX = "panel_assistant/entity_filter/document/"


async def _command(core: Core, command: str, **payload: Any) -> dict[str, Any]:
    response = await _send(core.admin, {"type": _PREFIX + command, **payload})
    assert response["success"], response
    return response["result"]


async def _get(core: Core) -> dict[str, Any]:
    return await _command(core, "get", dashboard="lovelace")


async def _begin(core: Core, nonce: str = "source_1") -> dict[str, Any]:
    response = await _send(core.admin, _browser_context(render_nonce=nonce))
    assert response["success"], response
    return response["result"]


@pytest.fixture
async def coherence(core: Core, monkeypatch: pytest.MonkeyPatch) -> Core:
    # Hold only the normal refresh debounce, keeping Core saves and command
    # dispatch real. Explicit public refreshes below release analyzed results.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.service.schedule("refresh")
    await admin_api.async_setup_filter_admin(core.hass)
    websocket_api.async_register_command(core.hass, ws_filter_context)
    await core.hass.async_block_till_done()
    return core


async def _save_d(core: Core) -> dict[str, Any]:
    core.hass.states.async_set("light.next", "off")
    config = _config("light.next")
    await core.hass.data[LOVELACE_DATA].dashboards[None].async_save(config)
    await core.hass.async_block_till_done()
    return config


async def test_begin_of_new_source_cannot_label_previous_static_analysis_current(
    coherence: Core,
) -> None:
    """Real begin D may retain static C, but admin reads must label it last-good."""
    core = coherence
    current = await _get(core)
    assert current["document"]["analysis_available"] is True
    assert current["document"]["last_good"] is False
    assert {
        row["entity_id"] for row in current["entities"]["items"] if row["static"]
    } == {"light.static"}
    await _command(
        core,
        "set_mode",
        dashboard="lovelace",
        entity_id="light.static",
        mode="pinned",
        incarnation=current["document"]["incarnation"],
        edit_revision=current["document"]["edit_revision"],
    )
    assert (await _report(core.admin, read=["light.static"]))["accepted"] == 1
    before = copy.deepcopy(await core.service.async_get_document("lovelace"))
    assert before is not None
    config_d = await _save_d(core)
    begun = await _begin(core)
    identity = source_identity(config_d)
    assert identity is not None
    assert begun["source"]["hash"] == identity.hash
    assert begun["source"]["hash"] != before["source_binding"]["hash"]
    result = await _get(core)
    assert result["document"]["source_binding"]["hash"] == identity.hash
    assert {
        row["entity_id"] for row in result["entities"]["items"] if row["static"]
    } == {"light.static"}
    assert result["document"]["analysis_available"] is False
    assert result["document"]["last_good"] is True
    renewed = await _begin(core, "source_2")
    assert renewed["source"] == begun["source"]
    assert (await _get(core))["document"]["analysis_available"] is False
    retained = await core.service.async_get_document("lovelace")
    for field in (
        "static",
        "source_hash",
        "analyzed_at",
        "pins",
        "exclusions",
        "manual_entries",
        "observed",
        "effective",
        "report_day",
        "raw_observations",
    ):
        assert retained[field] == before[field], field
    assert result["document"]["counts"]["observed"] == 0
    await core.service.async_refresh()
    refreshed = await _get(core)
    assert refreshed["document"]["analysis_available"] is True
    assert refreshed["document"]["last_good"] is False
    assert refreshed["document"]["source_binding"]["hash"] == identity.hash
    assert {
        row["entity_id"] for row in refreshed["entities"]["items"] if row["static"]
    } == {"light.next"}
    final = await core.service.async_get_document("lovelace")
    for field in (
        "pins",
        "manual_entries",
        "observed",
        "report_day",
        "raw_observations",
    ):
        assert final[field] == before[field], field


async def test_begin_of_same_source_preserves_current_analysis(coherence: Core) -> None:
    """Ordinary context renewal does not hide already-matching static facts."""
    before = await _get(coherence)
    begun = await _begin(coherence)
    after = await _get(coherence)
    assert begun["source"]["hash"] == before["document"]["source_binding"]["hash"]
    assert after["document"]["analysis_available"] is True
    assert after["document"]["last_good"] is False
    assert after["entities"] == before["entities"]


async def test_failed_new_analysis_preserves_last_good_and_refuses_old_exclusion(
    coherence: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real changed-source load cannot turn analyzer failure into current facts."""
    core = coherence
    before = await _get(core)
    proof = next(
        row["exclusion_confirmation"]
        for row in before["entities"]["items"]
        if row["entity_id"] == "light.static"
    )
    assert proof
    saved_before = await core.service.async_get_document("lovelace")
    assert saved_before is not None
    config_d = await _save_d(core)
    begun = await _begin(core)
    identity = source_identity(config_d)
    assert identity is not None and begun["source"]["hash"] == identity.hash
    # The only fault double is the analyzer's unavailable dependency outcome;
    # source loading, refresh, admin projection and persistence remain real.
    with monkeypatch.context() as patch:
        patch.setattr(
            documents,
            "async_analyze_dashboard",
            AsyncMock(side_effect=RuntimeError("analysis dependency unavailable")),
        )
        await core.service.async_refresh()
    failed = await _get(core)
    assert failed["document"]["analysis_available"] is False
    assert failed["document"]["last_good"] is True
    assert failed["document"]["unavailable"] == "analysis_unavailable"
    assert failed["document"]["source_binding"]["hash"] == identity.hash
    assert {
        row["entity_id"] for row in failed["entities"]["items"] if row["static"]
    } == {"light.static"}
    refused = await _send(
        core.admin,
        {
            "type": _PREFIX + "set_mode",
            "dashboard": "lovelace",
            "entity_id": "light.static",
            "mode": "excluded",
            "incarnation": before["document"]["incarnation"],
            "edit_revision": before["document"]["edit_revision"],
            "exclusion_confirmation": proof,
        },
    )
    assert refused["success"] is False
    assert refused["error"]["code"] == "analysis_unavailable"
    retained = await core.service.async_get_document("lovelace")
    for field in (
        "static",
        "source_hash",
        "analyzed_at",
        "pins",
        "exclusions",
        "manual_entries",
        "observed",
        "effective",
        "report_day",
    ):
        assert retained[field] == saved_before[field], field
    await core.service.async_refresh()
    recovered = await _get(core)
    assert recovered["document"]["analysis_available"] is True
    assert recovered["document"]["last_good"] is False
    assert recovered["document"]["source_binding"]["hash"] == identity.hash
    assert {
        row["entity_id"] for row in recovered["entities"]["items"] if row["static"]
    } == {"light.next"}


async def test_fresh_service_labels_legacy_saved_analysis_last_good(
    coherence: Core,
) -> None:
    """Restarted owner must not trust a legacy current flag for the source epoch."""
    core = coherence
    before = await _get(core)
    await _save_d(core)
    begun = await _begin(core)
    await _command(
        core,
        "set_mode",
        dashboard="lovelace",
        entity_id="light.static",
        mode="pinned",
        incarnation=before["document"]["incarnation"],
        edit_revision=before["document"]["edit_revision"],
    )
    store = Store[dict[str, Any]](core.hass, 1, documents.storage_key("lovelace"))
    saved = await store.async_load()
    assert saved is not None
    assert saved["static"] == ["light.static"]
    assert saved["source_binding"]["hash"] == begun["source"]["hash"]
    core.service.async_stop()
    # The sole historical fixture adjustment restores the exact legacy boolean
    # claim. Source/static/manual fields above all came from real saved callers.
    legacy = copy.deepcopy(saved)
    legacy["analysis_available"] = True
    await store.async_save(legacy)
    assert (
        await Store[dict[str, Any]](
            core.hass, 1, documents.storage_key("lovelace")
        ).async_load()
        == legacy
    )
    core.hass.data[DOMAIN].pop(documents.DATA_DOCUMENTS)
    await documents.async_setup_filter_documents(core.hass)
    restored = await _get(core)
    assert restored["document"]["analysis_available"] is False
    assert restored["document"]["last_good"] is True
    assert {
        row["entity_id"] for row in restored["entities"]["items"] if row["static"]
    } == {"light.static"}
    loaded = await core.service.async_get_document("lovelace")
    for field in ("pins", "manual_entries", "observed", "report_day", "source_binding"):
        assert loaded[field] == legacy[field], field
    await core.service.async_refresh()
    refreshed = await _get(core)
    assert refreshed["document"]["analysis_available"] is True
    assert refreshed["document"]["last_good"] is False
    assert {
        row["entity_id"] for row in refreshed["entities"]["items"] if row["static"]
    } == {"light.next"}


async def test_analyzed_snapshot_without_protocol_identity_does_not_reuse_old_binding(
    coherence: Core, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supported analysis with an unavailable codec cannot borrow prior identity."""
    core = coherence
    before = await _get(core)
    assert before["document"]["source_binding"] is not None
    config_d = await _save_d(core)
    # Explicit loader control represents source input outside the protocol codec
    # domain. The immutable parsed config still passes through the real analyzer.
    with monkeypatch.context() as patch:
        patch.setattr(
            documents,
            "async_load_dashboard",
            AsyncMock(return_value=LoadedDashboard("lovelace", config_d)),
        )
        await core.service.async_refresh()
    current = await _get(core)
    assert current["document"]["analysis_available"] is True
    assert current["document"]["source_binding"] is None
    assert {
        row["entity_id"] for row in current["entities"]["items"] if row["static"]
    } == {"light.next"}
    assert current["document"]["counts"]["observed"] == 0
    async with core.service.lock:
        assert core.service.capture_published_read_fence(["lovelace"]) is None
