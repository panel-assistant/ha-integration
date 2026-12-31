"""Authenticated first handover conserves the native panel's two auto-add choices."""

import asyncio
from typing import Any

import pytest

from tests import test_entity_filter_first_set as first
from tests import test_entity_filter_handover as handover
from tests import test_entity_filter_handover_delivery as delivery

entry = handover.entry
peer = handover.peer
hass_storage = handover.hass_storage
handover_peer = handover.handover_peer


async def _assert_policy_offered(
    panel: handover.HandoverPeer, result: Any, *, static: bool, runtime: bool
) -> None:
    applying = delivery._apply(panel, result)
    async with asyncio.timeout(5):
        event = await panel.panel.manage()
        assert event["op"] == "entity_filter.apply"
        assert event["args"]["legacy_add_policy"] == {
            "auto_static": static,
            "auto_runtime": runtime,
        }
        await panel.panel.answer(event, "applied", result={"pending": False})
        assert (await applying).status == "applied"


@pytest.mark.parametrize(
    ("static", "runtime"), [(False, True), (True, False), (False, False)]
)
async def test_filtered_handover_stores_native_split_with_exact_baseline(
    handover_peer: handover.HandoverPeer, static: bool, runtime: bool
) -> None:
    panel = handover_peer
    panel.status["learning"].update(auto_static=static, auto_runtime=runtime)

    async def settings(event: dict[str, Any], result: dict[str, Any]) -> None:
        if event["op"] == "config.values":
            result["settings"].update(
                dashboard_entity_auto_static=static,
                dashboard_entity_auto_runtime=runtime,
            )

    result = await panel.finish(panel.start(), settings)
    if runtime:
        assert result.reason == "runtime_discovery_required"
        live, disk = await handover._document_and_store(panel)
        assert live == disk and not live["seeded"]
        return
    assert result.status == "prepared", result.reason
    live, disk = await handover._document_and_store(panel)
    assert live == disk
    assert live["seeded"][-1]["add_policy"] == {
        "auto_static": static,
        "auto_runtime": runtime,
        "baseline": panel.subscribed,
    }
    assert set(panel.subscribed) <= set(result.plan.entity_ids)
    assert handover._ORPHAN in result.plan.entity_ids

    await _assert_policy_offered(panel, result, static=static, runtime=runtime)


@pytest.mark.parametrize("allow_static", [False, True])
async def test_first_unfiltered_handover_offers_readable_static(
    handover_peer: handover.HandoverPeer,
    allow_static: bool,
) -> None:
    panel = handover_peer
    first._configure_first_set(panel, "unfiltered")
    await panel.report_applied(**panel.applied)

    async def first_custody(event: dict[str, Any], result: dict[str, Any]) -> None:
        if event["op"] == "config.values":
            result["settings"].update(
                dashboard_entity_auto_static=allow_static,
                dashboard_entity_auto_runtime=False,
            )
        elif event["op"] == "dashboard.entities.evidence":
            assert event["args"] == {"first_set": True}
            result.clear()
            result.update(first._first_set_receipt(panel))

    result = await panel.finish(panel.start(), first_custody)

    live, disk = await handover._document_and_store(panel)
    assert live == disk
    assert live["seeded"][-1]["add_policy"] == {
        "auto_static": allow_static,
        "auto_runtime": False,
        "baseline": [],
    }
    assert live["observed"] == {}
    # The panel's old choice travels back to it as a fact; it withholds nothing.
    assert result.status == "prepared", result.reason
    assert result.plan is not None
    assert set(live["static"]) <= set(result.plan.entity_ids)
    await _assert_policy_offered(panel, result, static=allow_static, runtime=False)
    assert all(
        event["op"] not in ("dashboard.entity_filter", "dashboard.entities")
        for event in panel.requests
    )


@pytest.mark.parametrize("fault", ["partial", "type", "disagree", "second", "final"])
async def test_inconsistent_settings_never_seed(
    handover_peer: handover.HandoverPeer, fault: str
) -> None:
    panel = handover_peer
    before = await handover._document_and_store(panel)
    count = 0

    async def unstable(event: dict[str, Any], result: dict[str, Any]) -> None:
        nonlocal count
        if event["op"] == "config.values":
            count += 1
            settings = result["settings"]
            settings["dashboard_entity_auto_static"] = True
            if fault != "partial":
                settings["dashboard_entity_auto_runtime"] = False
            if fault == "type":
                settings["dashboard_entity_auto_runtime"] = 0
            if (fault, count) in (("second", 2), ("final", 3)):
                settings["dashboard_entity_auto_runtime"] = True
        if fault == "disagree" and event["op"] == "dashboard.entity_filter":
            result["learning"].update(auto_static=True, auto_runtime=True)

    result = await panel.finish(panel.start(), unstable)
    assert result.status == "unavailable"
    assert result.reason in {
        "native_add_policy_unavailable",
        "native_inventory_changed",
        "unauthorized",
    }
    assert await handover._document_and_store(panel) == before
