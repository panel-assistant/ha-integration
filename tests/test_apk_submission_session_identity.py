"""Real native commit refusals and losses before legacy REST fallback."""

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity import Entity

from custom_components.panel_assistant import transport_sessions
from custom_components.panel_assistant.client import HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.failure_restore import (
    async_restore_update_failure,
)
from custom_components.panel_assistant.failure_store import _DATA_KEY
from custom_components.panel_assistant.feed_coordinator import StableReleaseCoordinator
from custom_components.panel_assistant.identity import (
    accept_health,
    adopt_moved_identity,
    reinstalled,
)
from custom_components.panel_assistant.identity_records import (
    CONF_INSTALL_IDENTITY,
    CONF_LEGACY_DID,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.release import artifact_record
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
)
from custom_components.panel_assistant.saved_updates import saved_apk_update
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update_errors import PanelInstallFailureError

from .test_session_update import (  # noqa: F401
    _HTTP_STAGING_CALLS,
    FakePanel,
    key,
    offline,
    trust,
)
from .test_update_finished_proofs import _with_service, added  # noqa: F401

_SIGNED_STABLE_UPDATE = StableReleaseCoordinator._async_update_data


@pytest.fixture(autouse=True)
def _read_fixture_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the signed release served by the socket fixture's fake registry."""
    monkeypatch.setattr(
        StableReleaseCoordinator, "_async_update_data", _SIGNED_STABLE_UPDATE
    )


@pytest.fixture
def hass_storage() -> dict[str, Any]:
    """Use Home Assistant's filesystem Store to prove recovery after reload."""
    return {}


@pytest.mark.parametrize(
    "transition,delivery",
    [
        ("quarantine", "refused"),
        ("rekey", "refused"),
        ("unchanged", "refused"),
        ("quarantine", "lost"),
        ("rekey", "lost"),
    ],
)
async def test_legacy_native_refusal_rechecks_identity_before_http(
    hass: HomeAssistant,
    offline: tuple[Any, FakePanel],  # noqa: F811
    added: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    transition: str,
    delivery: str,
) -> None:
    entity, panel = offline
    coordinator = entity.coordinator
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert entry is not None
    original_id = entry.unique_id
    link_id, successor_id = "c" * 64, "b" * 64
    assert original_id is not None and successor_id != original_id
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_INSTALL_IDENTITY: True, CONF_LEGACY_DID: link_id},
    )
    assert coordinator.data.health.discovery_id == original_id
    offered = entity._offer.host_release()
    assert offered is not None and offered.descriptor is not None
    original = replace(
        offered,
        tag="v0.9.8",
        version="0.9.8",
        descriptor=replace(offered.descriptor, version_name="0.9.8", version_code=769),
    )
    await async_record_update_failure(
        hass,
        entry.entry_id,
        "Panel",
        original.version,
        PanelInstallFailureError("Panel", "no_space", "storage full"),
        artifact=artifact_record(original),
    )
    entity.async_write_ha_state = Entity.async_write_ha_state.__get__(entity)
    entity_id = await _with_service(hass, entity, added)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    native_ops = len(panel.ops)
    native_refusal = asyncio.Event()
    original_deliver = transport_sessions.async_deliver

    def change_identity() -> None:
        if transition == "unchanged":
            return
        successor = replace(
            coordinator.data.health,
            discovery_id=successor_id,
            legacy_discovery_id=link_id,
            installation_identity=True,
        )
        assert reinstalled(hass, entry, successor)
        if transition == "quarantine":
            assert not accept_health(hass, entry, successor)
            assert entry.unique_id == original_id
            assert coordinator.identity_mismatch
        else:
            assert adopt_moved_identity(hass, entry, successor_id, reload=False)
            assert entry.unique_id == successor_id
            assert not coordinator.identity_mismatch
        assert async_get_sessions(hass).get(entry.entry_id) is None

    def observe_refusal(outcome: Any) -> None:
        assert outcome.outcome == "refused"
        assert outcome.code == "unknown_command"
        change_identity()
        native_refusal.set()

    async def deliver(*args: Any, **kwargs: Any) -> Any:
        if delivery == "refused" and args[2] == "manage:install.apk.commit":
            kwargs["on_outcome"] = observe_refusal
        return await original_deliver(*args, **kwargs)

    async def unknown(_args: Any) -> list[Any]:
        return [("refused", "unknown_command", None)]

    async def lose(_args: Any) -> list[Any]:
        change_identity()
        native_refusal.set()
        return []

    panel.answers["install.apk.commit"] = unknown if delivery == "refused" else lose
    monkeypatch.setattr(transport_sessions, "async_deliver", deliver)
    with pytest.raises(HomeAssistantError) as raised:
        await asyncio.wait_for(
            hass.services.async_call(
                UPDATE_DOMAIN,
                "install",
                {"entity_id": entity_id, "backup": False},
                blocking=True,
            ),
            5,
        )
    assert native_refusal.is_set()
    assert panel.ops[native_ops:].count("install.apk.commit") == 1
    for name in _HTTP_STAGING_CALLS:
        check = getattr(HaPaneldClient, name)
        if name == "async_commit_apk" and transition == "unchanged":
            check.assert_awaited_once()
        else:
            check.assert_not_awaited()
    if delivery == "refused" and transition != "unchanged":
        assert raised.value.translation_key == "panel_changed_during_update"
    expected = (
        offered.version
        if delivery == "lost" or transition == "unchanged"
        else original.version
    )
    hot = await async_failure_events(hass, issue_id)
    assert saved_apk_update(hot)["target_version"] == expected
    hass.data.pop(_DATA_KEY)
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    await async_restore_update_failure(hass, entry.entry_id)
    cold = await async_failure_events(hass, issue_id)
    assert saved_apk_update(cold)["target_version"] == expected
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
