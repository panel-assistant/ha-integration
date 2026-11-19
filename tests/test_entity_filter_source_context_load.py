"""Source-context replies do not wait for optional external analysis inputs.

Core auth, native hello, saved Lovelace config and the real HTTP resolver remain
in the caller path. The observation command and native grant are test-only.
"""

import asyncio

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_analyzer import (
    async_analyze_dashboard,
)
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.lovelace_adapter import async_load_dashboard
from tests.test_entity_filter_context import _browser_context
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage
from tests.test_entity_filter_streamline_analysis import (
    _dashboard,
    _RemoteTemplates,
    _save,
)
from tests.test_entity_filter_streamline_analysis import (
    remote_templates as remote_templates,
)
from tests.test_entity_filter_transport import Native, _context, _send
from tests.test_entity_filter_transport import native as native
from tests.test_transport import entry as entry


@pytest.mark.parametrize("observer", ["native", "browser"])
async def test_context_binds_saved_source_without_entering_external_resolver(
    native: Native,
    remote_templates: _RemoteTemplates,
    monkeypatch: pytest.MonkeyPatch,
    observer: str,
) -> None:
    # Keep background analysis on its normal debounce while exercising this
    # independent context request against the newly saved Core configuration.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    native.core.service.schedule("refresh")
    config = _dashboard("external")
    await _save(native.core.hass, config)
    await native.core.hass.async_block_till_done()
    remote_templates.body = "external: {card: {type: tile, entity: sensor.remote}}"
    remote_templates.pause = True
    client = native.client if observer == "native" else native.core.admin
    message = _context(native.token) if observer == "native" else _browser_context()
    request = asyncio.create_task(_send(client, message))
    external = asyncio.create_task(remote_templates.entered.wait())
    try:
        done, _ = await asyncio.wait(
            {request, external}, timeout=2, return_when=asyncio.FIRST_COMPLETED
        )
        assert request in done, "source context waited for external Streamline inputs"
        assert not remote_templates.entered.is_set()
        response = await request
        assert response["success"], response
        context = response["result"]
        assert context["audit_eligible"] is False
        raw = await _send(client, {"type": "lovelace/config"})
        assert raw["success"], raw
        assert raw["result"] == config
        identity = source_identity(raw["result"])
        assert identity is not None
        assert {key: context["source"][key] for key in ("version", "hash")} == {
            "version": identity.version,
            "hash": identity.hash,
        }
    finally:
        remote_templates.resume.set()
        external.cancel()
        await asyncio.gather(external, request, return_exceptions=True)

    # The ordinary full-input loader still represents the same saved raw source.
    loaded = await async_load_dashboard(native.core.hass, None)
    assert loaded.config == config
    assert loaded.source == identity
    assert loaded.streamline is not None
    assert loaded.streamline.status == "loaded"


async def test_default_analysis_load_waits_for_and_retains_its_external_snapshot(
    hass: HomeAssistant, remote_templates: _RemoteTemplates
) -> None:
    hass.states.async_set("sensor.remote", "1")
    first = _dashboard("external")
    await _save(hass, first)
    remote_templates.body = "external: {card: {type: tile, entity: sensor.remote}}"
    remote_templates.pause = True
    loading = asyncio.create_task(async_load_dashboard(hass, None))
    try:
        async with asyncio.timeout(2):
            await remote_templates.entered.wait()
        assert not loading.done()
        # Core can advance while HTTP is held; analysis must retain the raw
        # source and external inputs captured by this default load together.
        second = _dashboard("next")
        await _save(hass, second)
    finally:
        remote_templates.resume.set()
        await asyncio.gather(loading, return_exceptions=True)
    loaded = await loading
    result = await async_analyze_dashboard(hass, None, loaded=loaded)
    assert result.available
    assert result.static == {"sensor.remote"}
    assert loaded.config == first
    assert loaded.source == result.source == source_identity(first)
    assert loaded.streamline is not None
    assert loaded.streamline.status == "loaded"
    assert result.streamline is loaded.streamline
    assert await hass.data[LOVELACE_DATA].dashboards[None].async_load(False) == second
