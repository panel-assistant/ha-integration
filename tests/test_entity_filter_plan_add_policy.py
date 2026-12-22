"""Per-panel selection after two filtered panels hand over one shared dashboard."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant.entity_filter_delivery_plan import (
    async_plan_panel_filter,
)
from tests import test_entity_filter_consumption as mixed
from tests import test_entity_filter_first_set as first
from tests.test_entity_filter_delivery_plan import _second_dashboard
from tests.test_entity_filter_documents import _config, _save, _settle
from tests.test_entity_filter_documents import hass_storage as hass_storage
from tests.test_entity_filter_seed import (
    _edit,
    _other_peer,
    _panel,
    _ready,
    _seed,
    _yes,
)
from tests.test_entity_filter_shadow_transport import ShadowPeer
from tests.test_entity_filter_shadow_transport import peer as peer
from tests.test_transport import WsClientFactory
from tests.test_transport import entry as entry

mixed_load = mixed.mixed_load
runtime_owner = first.runtime_owner
_NORMAL_DOCUMENT_DEBOUNCE = documents.DEBOUNCE_SECONDS


async def _selection(
    hass: HomeAssistant, panel: ShadowPeer, *, first: bool = False
) -> set[str]:
    plan = await async_plan_panel_filter(
        hass,
        panel.entry.entry_id,
        static_only=first,
        require_published_readiness=True,
    )
    assert plan.status == "diagnostic", plan.reason
    return set(plan.entity_ids)


async def test_split_add_policies_coexist_across_actual_dashboard_changes(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    """Each entry keeps its own baseline, additions and native first-offer bounds."""
    await _ready(hass, peer, hass_read_only_user)
    static_panel = peer
    runtime_panel = await _other_peer(
        hass, peer, hass_read_only_user, hass_ws_client, hass_read_only_access_token
    )
    shared = "light.first"
    legacy_static = "sensor.legacy_static_panel"
    legacy_runtime = "sensor.legacy_runtime_panel"
    new_static = "sensor.new_static"
    new_runtime = "sensor.new_runtime"
    denied = "sensor.restricted"
    excluded = "sensor.excluded"
    pin = "sensor.explicit_pin"
    try:
        for entity_id in (
            legacy_static,
            legacy_runtime,
            new_static,
            new_runtime,
            denied,
            excluded,
            pin,
        ):
            hass.states.async_set(entity_id, "on")
        await _settle(hass)
        for panel, legacy, static, runtime in (
            (static_panel, legacy_static, True, False),
            (runtime_panel, legacy_runtime, False, True),
        ):
            await _seed(
                hass,
                panel,
                _panel(
                    hass,
                    panel,
                    subscribed=(shared, legacy),
                    auto_static=static,
                    auto_runtime=runtime,
                ),
            )
        assert await _selection(hass, static_panel) == {shared, legacy_static}
        assert await _selection(hass, runtime_panel) == {shared, legacy_runtime}

        await _save(hass, _config(shared, new_static, excluded, denied))
        await _settle(hass)
        await _edit(peer.service, excluded, "excluded")
        await _edit(peer.service, pin, "pinned")
        hass_read_only_user.mock_policy(
            {
                "entities": {
                    "entity_ids": dict.fromkeys(
                        (
                            shared,
                            legacy_static,
                            legacy_runtime,
                            new_static,
                            new_runtime,
                            excluded,
                            pin,
                        ),
                        True,
                    )
                }
            }
        )
        # This is the real Store publisher used after the native cohort qualifies.
        # The seed above adds membership to observed too, but proves no use.
        async with peer.service.lock:
            assert await peer.service.async_confirm_consumption(
                "lovelace", (new_runtime,), lambda: True
            )
        assert await _selection(hass, static_panel) == {
            shared,
            legacy_static,
            new_static,
            pin,
        }
        assert await _selection(hass, runtime_panel) == {
            shared,
            legacy_runtime,
            new_runtime,
            pin,
        }
        # A first offer without a current consumed cohort cannot import saved reads.
        assert await _selection(hass, static_panel, first=True) == {
            shared,
            new_static,
            pin,
        }
        assert await _selection(hass, runtime_panel, first=True) == {shared, pin}

        # Genuine use can independently qualify a formerly seed-only item.
        async with peer.service.lock:
            assert await peer.service.async_confirm_consumption(
                "lovelace", (legacy_static,), lambda: True
            )
        assert await _selection(hass, runtime_panel) == {
            shared,
            legacy_runtime,
            new_runtime,
            legacy_static,
            pin,
        }

    finally:
        await runtime_panel.panel.client.close()


async def test_home_policy_governs_another_dashboard_in_same_panel_scope(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
) -> None:
    """A reported second dashboard cannot silently switch the panel to all-auto."""
    await _ready(hass, peer, hass_read_only_user)
    await _seed(
        hass,
        peer,
        _panel(
            hass,
            peer,
            subscribed=("light.first",),
            auto_static=False,
            auto_runtime=True,
        ),
    )
    await _second_dashboard(hass, peer, hass_ws_client)
    async with peer.service.lock:
        assert await peer.service.async_confirm_consumption(
            "second-dashboard", ("sensor.visited_card",), lambda: True
        )
    assert await _selection(hass, peer) == {"light.first", "sensor.visited_card"}
    assert await _selection(hass, peer, first=True) == {"light.first"}


async def test_administrator_can_remove_a_legacy_only_member(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
) -> None:
    """Removing explicit pinned intent must survive an existing per-entry baseline."""
    await _ready(hass, peer, hass_read_only_user)
    member = "sensor.before_handover"
    hass.states.async_set(member, "1")
    await _settle(hass)
    await _seed(
        hass,
        peer,
        _panel(hass, peer, subscribed=(member,), auto_static=False, auto_runtime=False),
    )
    assert await _selection(hass, peer) == {member}
    await _edit(peer.service, member, "pinned")
    assert await _selection(hass, peer) == {member}
    await _edit(peer.service, member, "automatic")
    assert await _selection(hass, peer) == set()


@pytest.mark.parametrize("runtime_owner", [False], indirect=True)
@pytest.mark.parametrize("both_migrated", [True, False])
async def test_current_consumption_preserves_previously_selected_children_only(
    runtime_owner: Any,
    mixed_load: mixed.MixedLoad,
    both_migrated: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Turning runtime additions off does not revoke a selected, visibly used child."""
    panel = mixed_load.panel
    previous = tuple(
        sorted(("light.first", *(mixed._COHORT if both_migrated else [mixed._MOUNTED])))
    )
    await _seed(
        panel.hass,
        panel.native,
        _panel(
            panel.hass,
            panel.native,
            subscribed=previous,
            auto_static=True,
            auto_runtime=False,
        ),
    )

    native_result = panel.result

    def result(event: dict[str, Any]) -> dict[str, Any]:
        body = native_result(event)
        if event["op"] == "config.values":
            body["settings"].update(
                dashboard_entity_auto_static=True, dashboard_entity_auto_runtime=False
            )
        return body

    monkeypatch.setattr(panel, "result", result)
    await mixed._observe(panel)
    # The shared setup accelerates source debounce to 10 ms. Restore production
    # timing before the report itself schedules raw-evidence persistence.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", _NORMAL_DOCUMENT_DEBOUNCE)
    # Settle the earlier seed/status notifications before acquiring a new render.
    assert await first._select_and_settle(panel) == []
    await panel.service.async_refresh()
    ctx = await mixed._begin(panel)
    witness = mixed._consumption(1)
    accepted = await mixed._observe(
        panel, read=mixed._COHORT, consumption=witness, **mixed._binding_for(ctx, 1)
    )
    assert accepted["consumption"] == {"id": witness["id"], "accepted": True}
    expected = []
    if both_migrated:
        expected = [
            {
                **mixed._offer(panel, witness["id"]),
                "legacy_add_policy": {"auto_static": True, "auto_runtime": False},
            }
        ]
    assert await first._select_and_settle(panel) == expected


@pytest.mark.parametrize("removal", ["home_unpin", "secondary_exclusion"])
async def test_first_offer_keeps_saved_member_used_only_on_second_dashboard(
    hass: HomeAssistant,
    peer: ShadowPeer,
    hass_read_only_user: Any,
    hass_ws_client: WsClientFactory,
    removal: str,
) -> None:
    """Prior selection is per panel; proof of use can be on another scoped view."""
    await _ready(hass, peer, hass_read_only_user)
    await _second_dashboard(hass, peer, hass_ws_client)
    saved = ("light.alpha", "sensor.temperature", "sensor.unreferenced")
    await _seed(
        hass,
        peer,
        _panel(hass, peer, subscribed=saved, auto_static=False, auto_runtime=False),
    )
    # Alpha also has an actual card, but its permission has since been revoked.
    hass_read_only_user.mock_policy(
        {
            "entities": {
                "entity_ids": {"sensor.temperature": True, "sensor.unreferenced": True}
            }
        }
    )
    assert await _selection(hass, peer, first=True) == {"sensor.temperature"}
    if removal == "home_unpin":
        await _edit(peer.service, "sensor.temperature", "pinned")
        await _edit(peer.service, "sensor.temperature", "automatic")
    else:
        secondary = await peer.service.async_get_document("second-dashboard")
        async with peer.service.lock:
            confirmed = peer.service.manual.manual_exclusion_confirmation(
                secondary, "sensor.temperature"
            )
        await peer.service.manual.async_set_manual_mode(
            "second-dashboard",
            "sensor.temperature",
            "excluded",
            incarnation=secondary["incarnation"],
            edit_revision=secondary["edit_revision"],
            actor_id="central-admin",
            authorize=_yes,
            exclusion_confirmation=confirmed,
        )
    assert await _selection(hass, peer, first=True) == set()
    # The next reconciliation must also honor the actual administrator edit.
    assert await _selection(hass, peer) == {"sensor.unreferenced"}
