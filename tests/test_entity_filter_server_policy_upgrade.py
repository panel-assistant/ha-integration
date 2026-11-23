"""A panel already owned by PA recovers missing migration policy exactly once."""

import asyncio
from typing import Any

import pytest

from custom_components.panel_assistant.entity_filter_handover import (
    async_prepare_server_reconciliation,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_select_filter_runtime,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_handover as handover
from tests import test_entity_filter_runtime as runtime
from tests import test_entity_filter_seed as seed
from tests.test_management import MANAGED, _connect
from tests.test_transport import WsClientFactory

entry = runtime.entry
forced_socket_cleanup = runtime.forced_socket_cleanup
hass_storage = handover.hass_storage
handover_peer = handover.handover_peer
peer = runtime.peer
runtime_owner = runtime.runtime_owner
transport_entry = runtime.transport_entry

pytestmark = pytest.mark.parametrize("runtime_owner", [False], indirect=True)


@pytest.mark.parametrize("supported", [True, False])
async def test_existing_server_seed_reads_policy_once_and_rechecks_new_native_build(
    handover_peer: handover.HandoverPeer,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
    supported: bool,
) -> None:
    panel = handover_peer
    hass = panel.hass
    await seed._seed(
        hass,
        panel.native,
        seed._panel(hass, panel.native, subscribed=tuple(panel.subscribed)),
    )
    old, disk = await handover._document_and_store(panel)
    assert old == disk and "add_policy" not in old["seeded"][0]
    assert "add_policy_unavailable_build" not in old["seeded"][0]
    await panel.report_applied(authority="server")
    ids = frozenset({panel.entry.entry_id})

    async def recover() -> None:
        async_select_filter_runtime(hass, entry_ids=ids)
        settling = asyncio.create_task(hass.async_block_till_done())
        panel.native.calls.append(settling)

        async def settings(event: dict[str, Any], result: dict[str, Any]) -> None:
            if supported and event["op"] == "config.values":
                result["settings"].update(
                    dashboard_entity_auto_static=False,
                    dashboard_entity_auto_runtime=True,
                )

        await panel.finish(settling, settings)
        assert [event["op"] for event in panel.requests].count(
            "dashboard.entities.evidence"
        ) >= 2

    await recover()
    confirmed, disk = await handover._document_and_store(panel)
    assert confirmed == disk
    (row,) = confirmed["seeded"]
    session = async_get_sessions(hass).get(panel.entry.entry_id)
    assert session is not None
    build = session.app_version_code
    if supported:
        assert row["add_policy"] == {
            "auto_static": False,
            "auto_runtime": True,
            "baseline": panel.subscribed,
        }
    else:
        assert row["add_policy_unavailable_build"] == build and "add_policy" not in row

    async_select_filter_runtime(hass, entry_ids=frozenset())
    await hass.async_block_till_done()
    panel.requests.clear()
    for version in (build, build + 1):
        await panel.panel.client.close()
        await hass.async_block_till_done()
        panel.panel = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            MANAGED,
            app={"version": "1.1.0", "version_code": version},
        )
        try:
            session = async_get_sessions(hass).get(panel.entry.entry_id)
            assert session and session.app_version_code == version
            session.capabilities |= {"entity_filter"}  # Same dormant fixture grant.
            await panel.report_applied(authority="server")
            plan = await async_prepare_server_reconciliation(hass, panel.entry.entry_id)
            if not supported and version != build:
                assert plan.reason == "seed_required"
                supported = True
                await recover()
                current, disk = await handover._document_and_store(panel)
                assert (
                    current == disk
                    and current["seeded"][0]["add_policy"]["auto_runtime"] is True
                )
                assert "add_policy_unavailable_build" not in current["seeded"][0]
            else:
                assert plan.status == "prepared", plan.reason
                assert panel.requests == []
                assert await handover._document_and_store(panel) == (
                    confirmed,
                    confirmed,
                )
        finally:
            await panel.panel.client.close()
