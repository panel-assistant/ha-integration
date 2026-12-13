"""A connected panel whose port does not answer gets no reachability Repairs.

One panel on 1.0.7 (support reports PA-451443 and PA-532165, 2026-12-09) held
its session while port 8888 did not answer and most session reads were
answered after their deadline. It was given "address unreachable" and
"cannot be updated". A connected panel is never treated as unreachable, so
neither Repair is raised while its session manages it, and one left by an
older release goes once the session says the panel installs for itself.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant.client import CannotConnectError, HaPaneldClient
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_not_signed_in import (
    cannot_reach_home_assistant_issue_id,
)
from custom_components.panel_assistant.repairs_update_route import (
    async_reconcile_update_route_issue,
    no_update_route_issue_id,
)
from custom_components.panel_assistant.transport_sessions import async_get_sessions

from .test_address_repair_follows_session import HEALTH_LINE
from .test_availability import _issue, _load
from .test_management import MANAGED, STATUS_BODY, Panel
from .test_management import _connect as _connect_managed
from .test_transport import HEALTH, STATUS, WsClientFactory

# The reported panel installs its own updates.
STATUS_API = json.dumps({**json.loads(STATUS_BODY), "install_capability": "api"})


def _issues(hass: HomeAssistant, entry: Any) -> dict[str, bool]:
    registry = ir.async_get(hass)
    return {
        name: registry.async_get_issue(DOMAIN, issue_id) is not None
        for name, issue_id in (
            ("no_update_route", no_update_route_issue_id(entry.entry_id)),
            (
                "cannot_reach_home_assistant",
                cannot_reach_home_assistant_issue_id(entry.entry_id),
            ),
        )
    } | {"panel_address": _issue(hass, entry) is not None}


async def test_a_connected_panel_with_a_dead_port_and_late_answers_gets_no_repair(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A literal LAN address, as on the reported panel.
    entry = await _load(hass, hass_read_only_user.id, address="192.168.1.225")
    # 1.0.7 raised this persistent Repair; it survives the upgrade.
    async_reconcile_update_route_issue(hass, entry, has_route=False, status=None)
    assert _issues(hass, entry)["no_update_route"]
    with patch.multiple(
        HaPaneldClient,
        async_get_health=AsyncMock(return_value=HEALTH),
        async_get_status=AsyncMock(return_value=STATUS),
    ):
        panel: Panel = await _connect_managed(
            hass, hass_ws_client, hass_read_only_access_token, MANAGED
        )
        await hass.async_block_till_done()
    # The test socket connects from loopback, which offers no other address:
    # the reported session came from the stored address itself.
    assert async_get_sessions(hass).get(entry.entry_id) is not None
    coordinator = entry.runtime_data.coordinator
    update_entity = next(
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "update"
    )
    monkeypatch.setattr(
        "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT", 0.05
    )
    # Port 8888 answers the first fallback read, then never again.
    port: dict[str, Any] = {"answer": HEALTH}
    requests: list[str] = []

    async def _get_health(self: HaPaneldClient) -> Any:
        requests.append(self.address.host)
        if isinstance(answer := port["answer"], Exception):
            raise answer
        return answer

    # Network ADB is closed, as on a rooted panel whose helper installs.
    adb_probes: list[object] = []

    async def _probe_install_target(*args: Any) -> InstallTargetProbe:
        adb_probes.append(args)
        return InstallTargetProbe(state=InstallTargetState.ADB_UNREACHABLE)

    def capability() -> str | None:
        status = coordinator.data.status
        return status.install_capability if status is not None else None

    def assert_no_repair(when: str) -> None:
        assert not any(_issues(hass, entry).values()), (when, _issues(hass, entry))
        assert coordinator.connected, when
        state = hass.states.get(update_entity)
        assert state is not None and state.state != "unavailable", (when, state)

    async def answered(status: str = STATUS_API) -> None:
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        await panel.answer(
            request,
            "applied",
            result={
                "health": f"{HEALTH_LINE.strip()} pkg={HEALTH.package}\n",
                "status": status,
            },
        )
        await refresh
        # Polls are minutes apart: the route check each one starts finishes.
        await hass.async_block_till_done(wait_background_tasks=True)

    async def answered_late() -> None:
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        request = await panel.manage()
        await refresh
        await panel.answer(
            request, "applied", result={"health": HEALTH_LINE, "status": STATUS_API}
        )
        # Polls are minutes apart: the route check each one starts finishes.
        await hass.async_block_till_done(wait_background_tasks=True)

    with (
        patch.multiple(
            HaPaneldClient,
            async_get_health=_get_health,
            async_get_status=AsyncMock(side_effect=CannotConnectError),
            async_get_legacy_install_capability=AsyncMock(
                side_effect=CannotConnectError
            ),
        ),
        patch(
            "custom_components.panel_assistant.update_route.async_probe_install_target",
            _probe_install_target,
        ),
    ):
        # The session says the panel installs for itself: the leftover goes.
        await answered()
        assert_no_repair("answered")
        await answered(STATUS_API.replace('"api"', '"none"'))
        assert capability() == "none"
        assert coordinator.reachable
        assert_no_repair("live session, known none, HTTP reachable")
        # A panel without an install API is updated over ADB, so asking is right.
        adb_probes.clear()

        # The session read is late and the port answers, as before PA-532165:
        # health without status leaves the install route unknown.
        await answered_late()
        assert coordinator.data.status is None
        assert coordinator.data.status_error == "unavailable"
        assert_no_repair("late, port answered")

        # From here the port is dead (PA-451443) and most reads are late.
        port["answer"] = CannotConnectError()
        for late in (True, True, False, True, True, True, False, True):
            await (answered_late if late else answered)()
            assert_no_repair(f"late={late}, port dead")
        # A later answer still carries the install route.
        assert capability() == "api"
        # This line still checks the port beside each session read.
        assert requests
        # Nor does the route check try the panel's network ADB.
        assert not adb_probes
