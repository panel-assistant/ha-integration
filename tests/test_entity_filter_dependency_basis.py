"""External input custody through refresh, review actions and real Core stores.

Only the loader supplies controlled immutable snapshots. Analysis, scope discovery,
manual actions, raw evidence and persistence use their production callers.
"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.helpers.storage import Store

from custom_components.panel_assistant import entity_filter_documents as documents
from custom_components.panel_assistant import entity_filter_seed_schema
from custom_components.panel_assistant.entity_filter_source import source_identity
from custom_components.panel_assistant.entity_filter_streamline import StreamlineInputs
from custom_components.panel_assistant.lovelace_adapter import LoadedDashboard
from tests.test_entity_filter_documents import _create_dashboard, _save
from tests.test_entity_filter_findings import _action, _current, _yes
from tests.test_entity_filter_observations import Core, _report
from tests.test_entity_filter_observations import core as core
from tests.test_entity_filter_observations import hass_storage as hass_storage

from .patch_bindings import set_everywhere


def _definitions(title: str = "C") -> dict[str, Any]:
    return {
        "external": {
            "card": {
                "type": "custom:auto-entities",
                "card": {"type": "entities", "title": title},
                "filter": {"include": [{"entity_id": "sensor.broad_*"}]},
            }
        }
    }


@dataclass
class DependencyCaller:
    core: Core
    config: dict[str, Any]
    loaded: LoadedDashboard

    def replace(
        self, definitions: dict[str, Any] | None = None, *, unavailable: bool = False
    ) -> None:
        """Supply a completed immutable load, without network acquisition."""
        templates = definitions if definitions is not None else _definitions()
        status = "unavailable" if unavailable else "loaded"
        # The loader boundary supplies an already captured identity. Bind this
        # offline fixture to its full inputs and outcome, independently of the
        # analyzer's selected entities or broad expansion result.
        identity = hashlib.sha256(
            json.dumps([status, templates], sort_keys=True).encode()
        ).hexdigest()
        inputs = StreamlineInputs(templates, identity, status)
        self.loaded = LoadedDashboard(
            "lovelace", self.config, source_identity(self.config), streamline=inputs
        )

    async def document(self) -> dict[str, Any]:
        current = await self.core.service.async_get_document("lovelace")
        assert current is not None
        return current

    async def disk(self) -> dict[str, Any]:
        saved = await Store[dict[str, Any]](
            self.core.hass, 1, documents.storage_key("lovelace"), read_only=True
        ).async_load()
        assert saved is not None
        return saved

    async def finding(self) -> tuple[dict[str, Any], dict[str, Any]]:
        document = await self.document()
        async with self.core.service.lock:
            rows = self.core.service.manual.finding_rows(document)
        return document, next(row for row in rows if row["type"] == "broad_selector")


@pytest.fixture
async def dependency(core: Core, monkeypatch: pytest.MonkeyPatch) -> DependencyCaller:
    # Keep Core saves/events real while explicit public refreshes release work.
    monkeypatch.setattr(documents, "DEBOUNCE_SECONDS", 3600)
    core.service.schedule("refresh")
    for index in range(251):
        core.hass.states.async_set(f"sensor.broad_{index:03}", "0")
    config = {
        "views": [
            {
                "path": "room",
                "cards": [
                    {"type": "entity", "entity": "light.static"},
                    {"type": "custom:streamline-card", "template": "external"},
                ],
            }
        ]
    }
    caller = DependencyCaller(core, config, LoadedDashboard("lovelace", config))
    caller.replace()
    load = documents.async_load_dashboard

    async def snapshot(hass: Any, dashboard: str, **kwargs: Any) -> LoadedDashboard:
        if dashboard in (None, "lovelace"):
            return caller.loaded
        return await load(hass, dashboard, **kwargs)

    set_everywhere(monkeypatch, documents, "async_load_dashboard", snapshot)
    await _save(core.hass, config)
    await core.service.async_refresh()
    document, finding = await caller.finding()
    assert document["analysis_available"] and document["static"] == ["light.static"]
    assert finding["size"] == 251 and finding["acceptance_confirmation"]
    return caller


async def _exclude(
    caller: DependencyCaller,
    document: dict[str, Any],
    confirmation: str,
    *,
    authorize: Callable[[], Awaitable[bool]] = _yes,
) -> dict[str, Any]:
    return await caller.core.service.manual.async_set_manual_mode(
        "lovelace",
        "light.static",
        "excluded",
        incarnation=document["incarnation"],
        edit_revision=document["edit_revision"],
        actor_id="dependency-admin",
        exclusion_confirmation=confirmation,
        authorize=authorize,
    )


async def test_dependency_only_refresh_changes_review_basis_and_preserves_raw_source(
    dependency: DependencyCaller,
) -> None:
    caller, owner = dependency, dependency.core.service
    assert (await _report(caller.core.admin, read=["light.static"]))["accepted"] == 1
    await owner.async_refresh()
    before, finding = await caller.finding()
    exclusion = owner.manual.manual_exclusion_confirmation(before, "light.static")
    assert exclusion is not None
    assert before["raw_observations"]["ids"]

    caller.replace(_definitions("D"))
    await owner.async_refresh(reason="dependency_changed")
    changed, current_finding = await caller.finding()
    assert changed["source_hash"] != before["source_hash"]
    assert changed["source_revision"] == before["source_revision"] + 1
    assert changed["audit_generation"] == before["audit_generation"] + 1
    assert changed["source_hash_version"] == "pa-internal-analysis-v2"
    for field in (
        "source_binding",
        "static",
        "effective",
        "revision",
        "raw_observations",
    ):
        assert changed[field] == before[field], field
    assert changed == await caller.disk()

    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="exclusion_confirmation_required",
    ):
        await _exclude(caller, changed, exclusion)
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError,
        match="acceptance_confirmation_required",
    ):
        await _action(owner, changed, finding, "accept")
    assert await caller.disk() == changed

    fresh_exclusion = owner.manual.manual_exclusion_confirmation(
        changed, "light.static"
    )
    assert fresh_exclusion is not None and fresh_exclusion != exclusion
    assert (
        current_finding["acceptance_confirmation"] != finding["acceptance_confirmation"]
    )
    assert (await _exclude(caller, changed, fresh_exclusion))["changed"]
    edited, fresh_finding = await caller.finding()
    assert (await _action(owner, edited, fresh_finding, "accept"))["changed"]
    saved, row = await _current(owner, fresh_finding["id"])
    assert row["accepted"] and not row["acceptance_stale"]
    assert saved["manual_entries"]["light.static"]["actor"] == "dependency-admin"
    acceptance = saved["finding_acceptances"][fresh_finding["id"]]
    assert acceptance["source_hash"] == changed["source_hash"]
    assert acceptance["source_revision"] == changed["source_revision"]
    assert acceptance["actor"] == "finding-admin"
    assert len(saved["static"]) == 252 and len(saved["effective"]) == 251
    assert saved == await caller.disk()


@pytest.mark.parametrize("action", ["exclude", "accept"])
async def test_manual_action_reloads_external_basis_before_accepting_old_review(
    dependency: DependencyCaller, action: str
) -> None:
    caller, owner = dependency, dependency.core.service
    before, finding = await caller.finding()
    exclusion = owner.manual.manual_exclusion_confirmation(before, "light.static")
    assert exclusion is not None
    disk = await caller.disk()
    caller.replace(_definitions("D"))
    # No refresh or change callback: this action's own source reload must detect
    # changed external inputs even though saved Core source and STATIC match.
    with pytest.raises(
        entity_filter_seed_schema.ManualEditError, match="analysis_unavailable"
    ):
        if action == "exclude":
            await _exclude(caller, before, exclusion)
        else:
            await _action(owner, before, finding, "accept")
    assert await caller.disk() == disk
    assert await caller.document() == before


async def test_unavailable_external_input_preserves_last_good_and_manual_attribution(
    dependency: DependencyCaller,
) -> None:
    caller, owner = dependency, dependency.core.service
    before, finding = await caller.finding()
    token = owner.manual.manual_exclusion_confirmation(before, "light.static")
    assert token is not None
    await _exclude(caller, before, token)
    edited, finding = await caller.finding()
    await _action(owner, edited, finding, "accept")
    accepted = await caller.document()
    caller.replace(unavailable=True)
    await owner.async_refresh()
    failed = await caller.document()
    assert failed["analysis_available"] is False
    assert owner.manual.manual_exclusion_confirmation(failed, "light.static") is None
    _, failed_finding = await caller.finding()
    assert "acceptance_confirmation" not in failed_finding
    for field in (
        "static",
        "static_base",
        "effective",
        "revision",
        "source_hash",
        "source_revision",
        "source_binding",
        "audit_generation",
        "analyzed_at",
        "pins",
        "exclusions",
        "manual_entries",
        "finding_acceptances",
    ):
        assert failed[field] == accepted[field], field
    assert failed == await caller.disk()
    caller.replace()
    await owner.async_refresh()
    recovered, row = await caller.finding()
    assert recovered["analysis_available"] and row["accepted"]
    assert recovered["manual_entries"] == accepted["manual_entries"]
    assert recovered["static"] == accepted["static"]


async def test_external_definitions_drive_navigation_scope_and_structural_refresh(
    dependency: DependencyCaller,
) -> None:
    caller, owner = dependency, dependency.core.service
    await _create_dashboard(
        caller.core.hass, caller.core.admin, "dashboard-linked", "light.static"
    )
    caller.replace(
        {
            "external": {
                "card": {
                    "type": "vertical-stack",
                    "cards": [
                        {
                            "type": "button",
                            "tap_action": {
                                "action": "navigate",
                                "navigation_path": "/dashboard-linked/room",
                            },
                        },
                        {
                            "type": "custom:auto-entities",
                            "filter": {"include": [{"entity_id": "sensor.new_*"}]},
                        },
                    ],
                }
            }
        }
    )
    await owner.async_refresh(reason="dependency_changed")
    before = await caller.document()
    assert before["structural"] is True
    assert await owner.async_get_document("dashboard-linked") is not None
    assert "dashboard-linked" in owner.diagnostics()["scopes"]["test-panel"]
    caller.core.hass.states.async_set("sensor.new_member", "1")
    await owner.async_refresh(reason="state_structure")
    current = await caller.document()
    assert "sensor.new_member" in current["static"]
    assert current["source_hash"] == before["source_hash"]
    assert current["source_binding"] == before["source_binding"]


async def test_result_with_different_dependency_cannot_publish_fresh_static(
    dependency: DependencyCaller, monkeypatch: pytest.MonkeyPatch
) -> None:
    caller, owner = dependency, dependency.core.service
    before = await caller.document()
    old_inputs = caller.loaded.streamline
    caller.replace(
        {"external": {"card": {"type": "entity", "entity": "sensor.broad_000"}}}
    )
    analyze = documents.async_analyze_dashboard

    async def mismatched(*args: Any, **kwargs: Any) -> Any:
        result = await analyze(*args, **kwargs)
        assert result.available and "sensor.broad_000" in result.static
        # Fault only the completed result's custody; the actual analyzer has
        # produced fresh entities from the supplied current loader snapshot.
        return replace(result, streamline=old_inputs)

    monkeypatch.setattr(documents, "async_analyze_dashboard", mismatched)
    await owner.async_refresh()
    failed = await caller.document()
    assert failed["analysis_available"] is False
    for field in ("static", "source_hash", "source_revision", "source_binding"):
        assert failed[field] == before[field], field
    assert owner.manual.manual_exclusion_confirmation(failed, "light.static") is None
    _, finding = await caller.finding()
    assert "acceptance_confirmation" not in finding
    assert failed == await caller.disk()


async def test_resource_change_during_authorization_refuses_old_exclusion(
    dependency: DependencyCaller,
) -> None:
    caller, owner = dependency, dependency.core.service
    before = await caller.document()
    token = owner.manual.manual_exclusion_confirmation(before, "light.static")
    assert token is not None
    entered, release = asyncio.Event(), asyncio.Event()

    async def held() -> bool:
        entered.set()
        await release.wait()
        return True

    task = asyncio.create_task(_exclude(caller, before, token, authorize=held))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        caller.replace(_definitions("D"))
        resources = caller.core.hass.data[LOVELACE_DATA].resources
        # This is Core's real resource editor store, including its production
        # listener. It fences pending review before the refresh debounce runs.
        await resources.async_create_item(
            {"res_type": "module", "url": "/local/dependency-fixture.js"}
        )
        assert (
            owner.manual.manual_exclusion_confirmation(before, "light.static") is None
        )
        release.set()
        with pytest.raises(
            entity_filter_seed_schema.ManualEditError, match="analysis_unavailable"
        ):
            await asyncio.wait_for(task, 3)
        assert await caller.disk() == before
        assert await caller.document() == before
        await owner.async_refresh()
        current = await caller.document()
        assert (
            owner.manual.manual_exclusion_confirmation(current, "light.static")
            is not None
        )
        assert current["exclusions"] == []
        assert current["source_hash"] != before["source_hash"]
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
