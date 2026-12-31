"""First migration of filtered panels preserves the native runtime-add choice."""

from typing import Any

import pytest
from homeassistant.helpers import instance_id

from custom_components.panel_assistant.entity_filter_handover import (
    PanelHandoverPreparation,
)
from custom_components.panel_assistant.entity_filter_runtime import (
    async_setup_filter_runtime,
)
from custom_components.panel_assistant.runtime import async_get_filter_runtime
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_handover as handover
from tests import test_entity_filter_handover_delivery as delivery
from tests.test_entity_filter_documents import _settle
from tests.test_entity_filter_handover_add_policy import _assert_policy_offered
from tests.test_entity_filter_seed import _other_peer
from tests.test_transport import WsClientFactory

entry = handover.entry
peer = handover.peer
hass_storage = handover.hass_storage
handover_peer = handover.handover_peer


async def _prepare(
    panel: handover.HandoverPeer,
    settings: tuple[bool, bool] | None,
    status: tuple[bool, bool] | None,
) -> PanelHandoverPreparation:
    async def reply(event: dict[str, Any], result: dict[str, Any]) -> None:
        if event["op"] == "config.values":
            dest = result["settings"]
            pair = settings
            prefix = "dashboard_entity_"
        elif event["op"] == "dashboard.entity_filter":
            dest = result["learning"]
            pair = status
            prefix = ""
        elif event["op"] == "dashboard.entities.evidence" and event["args"] == {
            "first_set": True
        }:
            result.clear()
            result.update(first._first_set_receipt(panel))
            return
        else:
            return
        for index, name in enumerate(("auto_static", "auto_runtime")):
            if pair is None:
                dest.pop(prefix + name, None)
            else:
                dest[prefix + name] = pair[index]

    return await panel.finish(panel.start(), reply)


@pytest.mark.parametrize(
    ("stream", "settings", "status"),
    [
        ("filtered", (False, True), (False, True)),
        ("filtered", None, (True, True)),
        ("filtered", None, None),
        ("held", (True, True), None),
        ("held", None, None),
        ("unfiltered", (True, True), None),
        ("unfiltered", None, None),
    ],
    ids=[
        "filtered-runtime-only",
        "filtered-status-only",
        "filtered-unknown",
        "held-runtime-on",
        "held-unknown",
        "unfiltered-runtime-on",
        "unfiltered-unknown",
    ],
)
async def test_enrolled_runtime_auto_panel_is_handed_over(
    handover_peer: handover.HandoverPeer,
    stream: str,
    settings: tuple[bool, bool] | None,
    status: tuple[bool, bool] | None,
) -> None:
    panel = handover_peer
    # Use the same durable config-derived owner as production. Drive one prepare
    # ourselves so each authenticated native read and the absent apply are observable.
    existing = async_get_filter_runtime(panel.hass)
    assert existing is not None
    await existing.async_stop()
    owner = async_setup_filter_runtime(
        panel.hass, enrolled=frozenset({panel.entry.entry_id})
    )
    if stream != "filtered":
        await first._first_native_status(panel, stream)
    before, disk = await handover._document_and_store(panel)
    assert before == disk and before["seeded"] == []

    prepared = await _prepare(panel, settings, status)

    # The owner enrolled this panel to evaluate the central filter alone, so a
    # native runtime-add choice no longer keeps it on its own analyzer.
    assert prepared.status == "prepared", prepared.reason
    assert prepared.plan is not None
    after, disk = await handover._document_and_store(panel)
    assert after == disk and len(after["seeded"]) == 1
    await delivery._quiet(panel.panel.client)
    await owner.async_stop()


async def test_source_only_peer_can_migrate_on_the_same_dashboard(
    handover_peer: handover.HandoverPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    local = handover_peer
    native = await _other_peer(
        local.hass,
        local.native,
        hass_read_only_user,
        hass_ws_client,
        hass_read_only_access_token,
    )
    try:
        sibling = handover.HandoverPeer(native, await instance_id.async_get(local.hass))
        await sibling.service.async_set_panel_scope(
            sibling.entry.entry_id, sibling.home, hass_read_only_user.id
        )
        session = async_get_sessions(local.hass).get(sibling.entry.entry_id)
        assert session is not None
        session.capabilities |= {"entity_filter"}  # Fixture-only native grant.
        await sibling.report_applied()
        await _settle(local.hass)
        migrated = await _prepare(sibling, (True, False), (True, False))
        assert migrated.status == "prepared", migrated
        assert migrated.plan is not None
        assert migrated.plan.entity_ids == (*sibling.subscribed, handover._ORPHAN)
        await _assert_policy_offered(sibling, migrated, static=True, runtime=False)
        await sibling.report_applied(
            authority="server",
            hash=migrated.plan.filter_hash,
            count=len(migrated.plan.entity_ids),
        )
        before, disk = await handover._document_and_store(local)
        assert before == disk
        (row,) = before["seeded"]
        assert row["entry_id"] == sibling.entry.entry_id
        assert row["add_policy"] == {
            "auto_static": True,
            "auto_runtime": False,
            "baseline": sibling.subscribed,
        }

        # Not enrolled: a runtime-add panel still keeps its own analyzer.
        refused = await _prepare(local, (False, True), (False, True))

        assert refused.reason == "runtime_discovery_required" and refused.plan is None
        assert await handover._document_and_store(local) == (before, before)
    finally:
        await native.panel.client.close()
