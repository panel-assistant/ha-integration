"""Panel Assistant tells each panel which other panels there are.

A panel's header switcher used to find its peers by browsing mDNS every
minute. The accepted hello now carries the roster as ``ha.panels`` and a
managing session is sent it again, as ``ha_facts.update``, whenever a panel
joins, leaves, moves or is renamed.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.panel_assistant.session_loss import SESSION_LOST_GRACE

from .test_availability import _load
from .test_device_name import _device
from .test_ha_facts import _answer, _next, _nothing_until_the_next_area_push
from .test_management import MANAGED, Panel, _connect, _http_answers
from .test_transport import DID, HEALTH, OTHER_DID, WsClientFactory, _receive

LOUNGE = "192.168.1.30"
STUDY = "192.168.1.31"
# The roster follows the stated feature, not the version name or build number.
ROSTER_APP = {"version": "1.1.0-preview1", "version_code": 2600}
ROSTER_FEATURES = ["ha_facts_panels_v1"]


async def _two_entries(
    hass: HomeAssistant, lounge_user: str, study_user: str
) -> tuple[Any, Any]:
    lounge = await _load(hass, lounge_user, unique_id=DID, address=LOUNGE)
    study = await _load(
        hass,
        study_user,
        unique_id=OTHER_DID,
        address=STUDY,
        health=replace(HEALTH, discovery_id=OTHER_DID),
    )
    registry = dr.async_get(hass)
    registry.async_update_device(_device(hass, lounge).id, name_by_user="Lounge")
    registry.async_update_device(_device(hass, study).id, name_by_user="Study")
    await hass.async_block_till_done()
    return lounge, study


async def _study(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    token: str,
    addresses: list[str],
    *,
    app: dict[str, Any] = ROSTER_APP,
    features: list[str] = ROSTER_FEATURES,
    **fields: Any,
) -> Panel:
    return await _connect(
        hass,
        hass_ws_client,
        token,
        MANAGED,
        did=OTHER_DID,
        addresses=addresses,
        http_port=8888,
        app=app,
        features=features,
        **fields,
    )


async def _roster_push(hass: HomeAssistant, panel: Panel) -> list[dict[str, Any]]:
    while (request := await _next(hass, panel))["op"] == "snapshot":
        # A coordinator cycle that came due meanwhile reads the panel.
        await _answer(hass, panel, request, "applied", result={})
    assert request["op"] == "ha_facts.update", request
    assert request["args"]["ha"].keys() == {"panels"}
    await _answer(hass, panel, request, "applied")
    panels: list[dict[str, Any]] = request["args"]["ha"]["panels"]
    return panels


def _row(
    did: str, name: str | None, addresses: list[str], port: int = 8888
) -> dict[str, Any]:
    """A roster row; the recipient's own row has no name, the panel names itself."""
    row: dict[str, Any] = {
        "id": did,
        "addresses": addresses,
        "port": port,
        "self": name is None,
    }
    if name is not None:
        row["name"] = name
    return row


async def test_joins_and_leaves_reach_every_panel_with_its_own_row_flagged(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _two_entries(hass, hass_admin_user.id, hass_read_only_user.id)

    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        addresses=[LOUNGE, "fd00::30"],
        http_port=8888,
    )
    # Alone: the hello states only the panel itself.
    assert lounge.result["ha"]["panels"] == [_row(DID, None, [LOUNGE, "fd00::30"])]

    study = await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    # The joining panel's own hello already lists both, its own row first.
    assert study.result["ha"]["panels"] == [
        _row(OTHER_DID, None, [STUDY]),
        _row(DID, "Lounge", [LOUNGE, "fd00::30"]),
    ]
    # The panel already there is told of the join.
    assert await _roster_push(hass, lounge) == [
        _row(DID, None, [LOUNGE, "fd00::30"]),
        _row(OTHER_DID, "Study", [STUDY]),
    ]

    # The study panel goes away before its full sync: nothing is held for it.
    await study.client.close()
    await hass.async_block_till_done()
    assert await _roster_push(hass, lounge) == [_row(DID, None, [LOUNGE, "fd00::30"])]
    await _nothing_until_the_next_area_push(hass, lounge, "Loft")


async def test_a_rename_is_pushed_and_a_burst_is_coalesced(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    lounge_entry, study_entry = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    study = await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    # The stored address leads; a panel that states none is still reachable.
    assert study.result["ha"]["panels"][1] == _row(DID, "Lounge", [LOUNGE])
    await _roster_push(hass, lounge)

    registry = dr.async_get(hass)
    study_device_id = _device(hass, study_entry).id
    registry.async_update_device(study_device_id, name_by_user="Den")
    first = await _next(hass, lounge)
    assert first["op"] == "ha_facts.update"
    assert first["args"]["ha"]["panels"][1]["name"] == "Den"

    # Two more changes arrive before the first acknowledgement. The next
    # push skips the intermediate name.
    registry.async_update_device(study_device_id, name_by_user="Office")
    registry.async_update_device(study_device_id, name_by_user="Library")
    await hass.async_block_till_done()
    await _answer(hass, lounge, first, "applied")
    second = await _roster_push(hass, lounge)
    assert second[1]["name"] == "Library"
    await _nothing_until_the_next_area_push(hass, lounge, "Attic")

    # Its own rename is not a roster change for the lounge panel: it is sent
    # only as the panel's name setting, which this panel declines.
    dr.async_get(hass).async_update_device(
        _device(hass, lounge_entry).id, name_by_user="Galley"
    )
    await _nothing_until_the_next_area_push(hass, lounge, "Larder")

    # A device update that is neither a rename nor an Area move sends nothing.
    dr.async_get(hass).async_update_device(
        study_device_id, configuration_url=f"http://{STUDY}:8888/"
    )
    await _nothing_until_the_next_area_push(hass, lounge, "Cellar")


async def test_a_reconnect_within_the_grace_is_not_a_leave(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _two_entries(hass, hass_admin_user.id, hass_read_only_user.id)
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    study = await _study(
        hass, hass_ws_client, hass_read_only_access_token, [STUDY], channels=[]
    )
    await _roster_push(hass, lounge)
    for sync in ("full_begin", "full_end"):
        await study.client.send_json_auto_id(
            {
                "type": "panel_assistant/report_state",
                "session": study.token,
                "sync": sync,
                "observations": [],
            }
        )
        # Management requests to the study panel may come first; they go unanswered.
        while (reply := await _receive(study.client))["type"] != "result":
            pass
        assert reply["success"], reply

    # A synced panel whose connection drops is held for its return: the
    # roster does not change, so nothing is sent.
    await study.client.close()
    await hass.async_block_till_done()
    await _nothing_until_the_next_area_push(hass, lounge, "Porch")

    # It does not come back: the grace runs out and the leave is sent.
    with _http_answers():
        async_fire_time_changed(
            hass, dt_util.utcnow() + SESSION_LOST_GRACE + timedelta(seconds=1)
        )
        await hass.async_block_till_done()
    rows = await _roster_push(hass, lounge)
    assert [row["id"] for row in rows] == [DID]


async def _cycle(
    hass: HomeAssistant, entry: Any, panel: Panel, roster_outcome: str = "applied"
) -> list[list[dict[str, Any]]]:
    """Run one coordinator cycle; return the rosters it sent besides its read."""
    rosters: list[list[dict[str, Any]]] = []
    read = False
    with _http_answers():
        refresh = asyncio.ensure_future(entry.runtime_data.coordinator.async_refresh())
        while True:
            # The cycle's facts push may come after its own read.
            try:
                async with asyncio.timeout(None if not read else 0.5):
                    event = await _next(hass, panel)
            except TimeoutError:
                break
            if event["op"] == "snapshot":
                await _answer(hass, panel, event, "applied", result={})
                read = True
                continue
            rosters.append(event["args"]["ha"]["panels"])
            if roster_outcome == "applied":
                await _answer(hass, panel, event, "applied")
            else:
                outcome = "refused" if roster_outcome == "unknown_command" else "failed"
                await _answer(hass, panel, event, outcome, code=roster_outcome)
        await refresh
        await hass.async_block_till_done()
    return rosters


@pytest.mark.parametrize(
    "legacy_app",
    [
        {"version": "1.0.6", "version_code": 2840},
        {"version": "1.1.0-rc1", "version_code": 2900},
    ],
    ids=[
        "maintenance-line-with-newer-build",
        "development-name-without-the-feature",
    ],
)
async def test_legacy_app_gets_other_facts_but_no_roster(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    legacy_app: dict[str, Any],
) -> None:
    lounge_entry, _ = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass, hass_ws_client, hass_access_token, MANAGED, app=legacy_app, http_port=8888
    )
    assert "panels" not in lounge.result["ha"]
    assert lounge.result["ha"]["device_id"] == _device(hass, lounge_entry).id

    study = await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    assert study.result["ha"]["panels"] == [
        _row(OTHER_DID, None, [STUDY]),
        _row(DID, "Lounge", [LOUNGE]),
    ]
    await hass.config.async_update(latitude=51.51)
    request = await _next(hass, lounge)
    assert request["op"] == "ha_facts.update"
    assert request["args"]["ha"].keys() == {"site"}
    assert request["args"]["ha"]["site"]["latitude"] == 51.51
    await _answer(hass, lounge, request, "applied")
    await _nothing_until_the_next_area_push(hass, lounge, "Loft")


async def test_a_current_app_that_fails_to_store_the_roster_gets_it_at_the_next_cycle(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    lounge_entry, _ = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    request = await _next(hass, lounge)
    # A current app answers failed when its store's deadline passes.
    await _answer(hass, lounge, request, "failed", code="failed")
    expected = [_row(DID, None, [LOUNGE]), _row(OTHER_DID, "Study", [STUDY])]
    for outcome in ("failed", "failed", "unknown_command", "applied"):
        assert await _cycle(hass, lounge_entry, lounge, outcome) == [expected]
    assert await _cycle(hass, lounge_entry, lounge) == []


async def test_sessions_ending_while_home_assistant_stops_send_no_roster(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _two_entries(hass, hass_admin_user.id, hass_read_only_user.id)
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    study = await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    await _roster_push(hass, lounge)

    # Each panel keeps the whole roster as its last one.
    hass.set_state(CoreState.stopping)
    await study.client.close()
    await hass.async_block_till_done()
    with pytest.raises(TimeoutError):
        await _receive(lounge.client, 0.5)
    hass.set_state(CoreState.running)


async def test_a_roster_that_never_reached_the_panel_is_sent_at_the_next_cycle(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    lounge_entry, _ = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    request = await _next(hass, lounge)
    # Not stored by the panel: the request expired before it was applied.
    await _answer(hass, lounge, request, "failed", code="expired")
    # However often it expires, it is not taken for a refusal.
    assert len(await _cycle(hass, lounge_entry, lounge, "expired")) == 1
    (roster,) = await _cycle(hass, lounge_entry, lounge)
    assert [row["id"] for row in roster] == [DID, OTHER_DID]


async def test_a_push_in_flight_when_home_assistant_stops_sends_no_more(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    _, study_entry = await _two_entries(
        hass, hass_admin_user.id, hass_read_only_user.id
    )
    lounge = await _connect(
        hass,
        hass_ws_client,
        hass_access_token,
        MANAGED,
        app=ROSTER_APP,
        features=ROSTER_FEATURES,
        http_port=8888,
    )
    await _study(hass, hass_ws_client, hass_read_only_access_token, [STUDY])
    join = await _next(hass, lounge)
    # The roster changes again while the join is unanswered, then Home
    # Assistant starts to stop: answering the join must not send the change.
    dr.async_get(hass).async_update_device(
        _device(hass, study_entry).id, name_by_user="Den"
    )
    await hass.async_block_till_done()
    hass.set_state(CoreState.stopping)
    await _answer(hass, lounge, join, "applied")
    with pytest.raises(TimeoutError):
        await _receive(lounge.client, 0.5)
    hass.set_state(CoreState.running)
