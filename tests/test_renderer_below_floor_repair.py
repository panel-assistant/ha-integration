"""A panel below the modern floor gets a Repair only when an update lifts it."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelInstallStatus,
    normalize_address,
)
from custom_components.panel_assistant.const import (
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    update_unique_id,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.frontend_floor import parse_modern_floor
from custom_components.panel_assistant.panel_operations import (
    claim_panel_operation,
    release_panel_operation,
)
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.webview import WebViewPolicy, parse_webview
from tests.test_repair_links import assert_repair_links

from .test_integration import HEALTH as INTEGRATION_HEALTH
from .test_integration import STATUS, _entry
from .test_management import HEALTH_LINE, MANAGED, Panel, _http_blocked
from .test_native import _setup
from .test_permission_repairs import HEALTH
from .test_transport import HELLO, _receive

pytest_plugins = ["tests.test_voice"]

# Home Assistant 2026.12's frontend: the floor is Chromium 132.
FLOOR = parse_modern_floor(
    (Path(__file__).parent / "fixtures/frontend/index-20261125.5.html").read_text()
)
BELOW, ABOVE = "131.0.6778.39", "138.0.7204.180"


def _webview(
    engine: str | None = BELOW,
    candidate: str | None = ABOVE,
    *,
    eligible: bool = True,
    transaction: str | None = None,
) -> dict[str, Any]:
    return {
        "schema": 1,
        "supported": True,
        "eligible": eligible,
        "reason": None if eligible else "no_install_route",
        "provider": {"package": "com.android.webview", "engine_version": engine},
        "candidate": (
            {"sha256": "c" * 64, "size": 1000, "engine_version": candidate}
            if candidate is not None
            else None
        ),
        "transaction": (
            {"state": transaction, "request_id": "r1", "reason": "no_privileged_route"}
            if transaction
            else None
        ),
    }


def _status(webview: dict[str, Any] | None) -> Any:
    fields: dict[str, Any] = {"warnings": [], "capabilities": []}
    if webview is not None:
        fields["webview"] = webview
    return parse_status_response(json.dumps(fields))


def _panel(
    hass: HomeAssistant, *, bound: bool = True
) -> tuple[MockConfigEntry, HaPaneldDataUpdateCoordinator]:
    data: dict[str, Any] = {CONF_ADDRESS: "panel.local"}
    if bound:
        data[CONF_TRANSPORT_USER_ID] = "panel-user"
    entry = MockConfigEntry(
        domain=DOMAIN, title="Kitchen display", unique_id=HEALTH.discovery_id, data=data
    )
    entry.add_to_hass(hass)
    client = HaPaneldClient(object(), normalize_address("panel.local"))
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    return entry, coordinator


def _set_floor(hass: HomeAssistant, floor: Any = FLOOR) -> None:
    hass.data.setdefault(DOMAIN, {})["modern_frontend_floor"] = floor


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"renderer_below_floor_{entry.entry_id}"
    )


async def _observe(
    coordinator: HaPaneldDataUpdateCoordinator, webview: dict[str, Any] | None
) -> None:
    with (
        patch.object(
            coordinator.client, "async_get_health", AsyncMock(return_value=HEALTH)
        ),
        patch.object(
            coordinator.client,
            "async_get_status",
            AsyncMock(return_value=_status(webview)),
        ),
    ):
        await coordinator.async_refresh()


async def test_a_reaching_update_raises_one_fixable_repair(hass: HomeAssistant) -> None:
    assert FLOOR is not None and FLOOR.chromium == 132
    _set_floor(hass)
    entry, coordinator = _panel(hass)
    await _observe(coordinator, _webview())
    await _observe(coordinator, _webview())
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.is_fixable and issue.severity is ir.IssueSeverity.WARNING
    assert_repair_links(issue)
    assert issue.translation_placeholders == {
        "panel": "Kitchen display",
        "engine": BELOW,
        "floor": "132",
        "candidate": ABOVE,
        "learn_more_url": issue.learn_more_url,
    }
    assert sum(domain == DOMAIN for domain, _ in ir.async_get(hass).issues) == 1


# Each row is one observation after the Repair was raised: "raised" keeps it,
# "cleared" removes it, "kept" leaves it as it was (it cannot be judged).
@pytest.mark.parametrize(
    ("webview", "floor", "outcome"),
    [
        (_webview(), FLOOR, "raised"),
        # Fixed: the panel reached the floor.
        (_webview(engine="132.0.6834.79", candidate=None), FLOOR, "cleared"),
        # No route: vendor-locked or otherwise not installable.
        (_webview(eligible=False, candidate=None), FLOOR, "cleared"),
        # The offered WebView is itself below the floor.
        (_webview(candidate="131.0.6778.200"), FLOOR, "cleared"),
        # WebView work running or left unfinished.
        (_webview(transaction="downloading"), FLOOR, "cleared"),
        (_webview(transaction="deferred"), FLOOR, "cleared"),
        # The app now draws the dashboard with its bundled engine, so a WebView
        # update is no remedy.
        (
            {**_webview(), "renderer": {"engine": "gecko", "version": "162.0"}},
            FLOOR,
            "cleared",
        ),
        (
            {**_webview(), "renderer": {"engine": "gecko", "version": "120.0"}},
            FLOOR,
            "cleared",
        ),
        # Nothing the floor can judge.
        (_webview(engine=None), FLOOR, "kept"),
        (None, FLOOR, "kept"),
        # A development frontend, or one Panel Assistant cannot read.
        (_webview(), None, "kept"),
    ],
)
async def test_each_observation_raises_clears_or_keeps_the_repair(
    hass: HomeAssistant, webview: Any, floor: Any, outcome: str
) -> None:
    _set_floor(hass)
    entry, coordinator = _panel(hass)
    await _observe(coordinator, _webview())
    assert _issue(hass, entry) is not None
    _set_floor(hass, floor)
    await _observe(coordinator, webview)
    assert (_issue(hass, entry) is not None) is (outcome != "cleared")


async def test_a_panel_drawing_with_a_bundled_engine_gets_no_webview_repair(
    hass: HomeAssistant,
) -> None:
    _set_floor(hass)
    entry, coordinator = _panel(hass)
    await _observe(
        coordinator, {**_webview(), "renderer": {"engine": "gecko", "version": "162.0"}}
    )
    assert _issue(hass, entry) is None


async def test_a_session_snapshot_also_raises_the_repair(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    entry = await _setup(hass, hass_read_only_user.id)
    _set_floor(hass)
    with _http_blocked():
        await entry.runtime_data.coordinator.async_refresh()
        ws = await hass_ws_client(hass, hass_read_only_access_token)
        await ws.send_json_auto_id({**HELLO, "capabilities": MANAGED})
        hello = await _receive(ws)
        assert hello["success"]
        panel = Panel(ws, hello)
        request = await panel.manage()
        assert request["op"] == "snapshot"
        await panel.answer(
            request,
            "applied",
            result={
                "health": HEALTH_LINE,
                "status": json.dumps(
                    {"warnings": [], "capabilities": [], "webview": _webview()}
                ),
            },
        )
        await hass.async_block_till_done()
    assert _issue(hass, entry) is not None


async def test_an_unbound_panel_gets_no_repair(hass: HomeAssistant) -> None:
    _set_floor(hass)
    entry, coordinator = _panel(hass, bound=False)
    await _observe(coordinator, _webview())
    assert _issue(hass, entry) is None


async def test_an_offer_the_profile_refuses_gets_no_repair(hass: HomeAssistant) -> None:
    """A panel whose profile caps the WebView below the offer keeps its state only."""
    _set_floor(hass)
    entry, coordinator = _panel(hass)
    with patch(
        "custom_components.panel_assistant.repairs_webview.resolve_webview_policy",
        return_value=WebViewPolicy(max_major=131),
    ):
        await _observe(coordinator, _webview())
    assert _issue(hass, entry) is None


async def test_an_update_failure_repair_speaks_for_the_panel(
    hass: HomeAssistant,
) -> None:
    from custom_components.panel_assistant.issue_ids import panel_failure_issue_id

    _set_floor(hass)
    entry, coordinator = _panel(hass)
    await _observe(coordinator, _webview())
    assert _issue(hass, entry) is not None
    ir.async_create_issue(
        hass,
        DOMAIN,
        panel_failure_issue_id(f"update:{entry.entry_id}"),
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="update_failed",
    )
    await _observe(coordinator, _webview())
    assert _issue(hass, entry) is None


CLIENT = "custom_components.panel_assistant.client.HaPaneldClient"
# The panel's side of a WebView install, below the real update entity.
WEBVIEW_STEP = "custom_components.panel_assistant.update.async_update_webview"


@contextmanager
def _panel_answers(read: AsyncMock) -> Iterator[None]:
    with (
        patch(f"{CLIENT}.async_get_health", AsyncMock(return_value=INTEGRATION_HEALTH)),
        patch(f"{CLIENT}.async_get_status", read),
        patch(
            f"{CLIENT}.async_get_panel_install_status",
            AsyncMock(
                return_value=PanelInstallStatus(running=False, component="ha-paneld")
            ),
        ),
        patch(
            "custom_components.panel_assistant.async_resume_loaded_install_jobs",
            AsyncMock(return_value=()),
        ),
    ):
        yield


def _snapshot(webview: dict[str, Any]) -> Any:
    return replace(STATUS, webview=parse_webview(webview))


async def _open_repair(
    hass: HomeAssistant, hass_client: Any, read: AsyncMock
) -> tuple[MockConfigEntry, Any, dict[str, Any]]:
    """A set-up panel below the floor, with its Repair open on Submit."""
    assert await async_setup_component(hass, "repairs", {})
    entry = _entry(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "panel-user"}
    )
    _set_floor(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # The real update entity offers the panel's WebView.
    entity_id = er.async_get(hass).async_get_entity_id(
        "update", DOMAIN, update_unique_id(entry.entry_id)
    )
    state = hass.states.get(entity_id or "")
    assert state is not None
    assert state.attributes["latest_version"].endswith(" + WebView")
    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix",
        json={"handler": DOMAIN, "issue_id": f"renderer_below_floor_{entry.entry_id}"},
    )
    form = await response.json()
    assert form["type"] == "form" and form["step_id"] == "confirm", form
    return entry, client, form


async def _submit(client: Any, form: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/repairs/issues/fix/{form['flow_id']}", json={})
    return await response.json()


async def _abort_as_read(hass: HomeAssistant, result: dict[str, Any]) -> str:
    """The abort as the dialog shows it, from what the abort itself carries.

    The Repair may already be gone (a removed panel), so the issue's own
    placeholders are not counted on.
    """
    assert result["type"] == "abort", result
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    text = strings[
        f"component.{DOMAIN}.issues.renderer_below_floor.fix_flow.abort."
        f"{result['reason']}"
    ]
    filled = text.format_map(result["description_placeholders"])
    assert "{" not in filled
    assert "[Learn more](https://panel-assistant.io/go/repair?" in filled
    return filled


async def test_submit_installs_through_the_real_update_entity(
    hass: HomeAssistant, hass_client: Any
) -> None:
    read = AsyncMock(return_value=_snapshot(_webview()))

    async def install(*_args: Any, **_kwargs: Any) -> None:
        # The panel now runs the new WebView.
        read.return_value = _snapshot(_webview(engine=ABOVE, candidate=None))

    step = AsyncMock(side_effect=install)
    with _panel_answers(read), patch(WEBVIEW_STEP, step):
        entry, client, form = await _open_repair(hass, hass_client, read)
        # Opening the Repair installs nothing.
        step.assert_not_awaited()
        result = await _submit(client, form)
    assert result["type"] == "create_entry", result
    step.assert_awaited_once()
    assert _issue(hass, entry) is None


def _deferred_unpublished() -> dict[str, Any]:
    """The panel keeps reporting its deferred attempt for the same WebView."""
    document = _webview(transaction="deferred")
    document["transaction"].update(reason="download_failed", cause="not_found")
    return document


@pytest.mark.parametrize(
    ("after", "offered"),
    [
        # The refreshed status names no engine: nothing to call current.
        (_webview(engine=None), True),
        # A download deferred because the files are unpublished.
        (_deferred_unpublished(), False),
    ],
    ids=["engine_unknown", "deferred_receipt"],
)
async def test_an_install_it_cannot_confirm_says_so_without_naming_an_engine(
    hass: HomeAssistant, hass_client: Any, after: dict[str, Any], offered: bool
) -> None:
    read = AsyncMock(return_value=_snapshot(_webview()))

    async def install(*_args: Any, **_kwargs: Any) -> str:
        read.return_value = _snapshot(after)
        return "webview_download_deferred"

    with _panel_answers(read), patch(WEBVIEW_STEP, AsyncMock(side_effect=install)):
        entry, client, form = await _open_repair(hass, hass_client, read)
        result = await _submit(client, form)
        await hass.async_block_till_done()
    assert result["reason"] == "update_not_confirmed", result
    text = await _abort_as_read(hass, result)
    assert BELOW not in text and "could not confirm" in text
    # The first step is conditional because Settings may offer nothing:
    # after a deferred attempt the panel's update entity offers no WebView.
    assert "If **Settings** > **System** > **Updates** offers an update" in text
    entity_id = er.async_get(hass).async_get_entity_id(
        "update", DOMAIN, update_unique_id(entry.entry_id)
    )
    state = hass.states.get(entity_id or "")
    assert state is not None and (state.state == "on") is offered
    # With nothing offered the Repair closes for now, as its text says.
    assert (_issue(hass, entry) is None) is not offered
    if not offered:
        assert "may close for now" in text
        at_floor = "132.0.6834.79"
        with _panel_answers(read):
            read.return_value = _snapshot(_webview(engine=None, candidate=at_floor))
            await entry.runtime_data.coordinator.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.is_state(entity_id or "", "on")
            assert _issue(hass, entry) is None

            read.return_value = _snapshot(_webview(engine=BELOW, candidate=at_floor))
            await entry.runtime_data.coordinator.async_refresh()
            issue = _issue(hass, entry)
            assert issue is not None and issue.translation_placeholders
            assert issue.translation_placeholders["candidate"] == at_floor
    assert "can come back when a suitable update is ready" in text


async def test_a_failed_install_points_to_the_update_repair_it_raised(
    hass: HomeAssistant, hass_client: Any
) -> None:
    from custom_components.panel_assistant.issue_ids import panel_failure_issue_id

    read = AsyncMock(return_value=_snapshot(_webview()))
    with (
        _panel_answers(read),
        patch(WEBVIEW_STEP, AsyncMock(return_value="webview_deferred")),
    ):
        entry, client, form = await _open_repair(hass, hass_client, read)
        result = await _submit(client, form)
    assert result["reason"] == "update_failed", result
    await _abort_as_read(hass, result)
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, panel_failure_issue_id(f"update:{entry.entry_id}")
    )


async def test_a_competing_update_asks_to_try_again(
    hass: HomeAssistant, hass_client: Any
) -> None:
    read = AsyncMock(return_value=_snapshot(_webview()))
    step = AsyncMock(return_value=None)
    with _panel_answers(read), patch(WEBVIEW_STEP, step):
        entry, client, form = await _open_repair(hass, hass_client, read)
        assert claim_panel_operation(hass, entry.entry_id)
        try:
            result = await _submit(client, form)
        finally:
            release_panel_operation(hass, entry.entry_id)
    assert result["reason"] == "panel_busy", result
    assert "Open this Repair again" in await _abort_as_read(hass, result)
    step.assert_not_awaited()


@pytest.mark.parametrize(
    ("webview", "outcome"),
    [
        (_webview(engine=ABOVE, candidate=None), "create_entry"),
        (_webview(transaction="downloading"), "update_unavailable"),
    ],
)
async def test_submit_judges_the_newest_status_before_installing(
    hass: HomeAssistant, hass_client: Any, webview: Any, outcome: str
) -> None:
    read = AsyncMock(return_value=_snapshot(_webview()))
    step = AsyncMock(return_value=None)
    with _panel_answers(read), patch(WEBVIEW_STEP, step):
        entry, client, form = await _open_repair(hass, hass_client, read)
        # The status changes while the dialog is open.
        read.return_value = _snapshot(webview)
        await entry.runtime_data.coordinator.async_refresh()
        result = await _submit(client, form)
    step.assert_not_awaited()
    assert result.get("reason", result["type"]) == outcome, result
    if outcome != "create_entry":
        # No update Repair exists, so the abort sends the owner to Settings.
        assert "**Settings** > **System** > **Updates**" in await _abort_as_read(
            hass, result
        )


async def test_a_removed_panel_aborts_and_clears_its_repair(
    hass: HomeAssistant, hass_client: Any
) -> None:
    read = AsyncMock(return_value=_snapshot(_webview()))
    step = AsyncMock(return_value=None)
    with _panel_answers(read), patch(WEBVIEW_STEP, step):
        entry, client, form = await _open_repair(hass, hass_client, read)
        await hass.config_entries.async_remove(entry.entry_id)
        result = await _submit(client, form)
    assert result["reason"] == "entry_removed", result
    await _abort_as_read(hass, result)
    step.assert_not_awaited()
    assert _issue(hass, entry) is None
