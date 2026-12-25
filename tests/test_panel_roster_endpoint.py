"""Roster addresses and the shared port describe the same endpoint."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar

from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    normalize_address,
)
from custom_components.panel_assistant.client_errors import CannotConnectError

from .test_availability import _load
from .test_ha_facts import _answer, _next
from .test_management import MANAGED, Panel, _connect, _http_answers
from .test_panel_roster import (
    LOUNGE,
    ROSTER_APP,
    ROSTER_FEATURES,
    STUDY,
    _roster_push,
    _row,
)
from .test_transport import DID, HEALTH, HELLO, OTHER_DID, WsClientFactory

FORWARDED_PORT = 18888
LISTENER_PORT = 8888
IPV6 = "fd00::31"
MOVED = "192.168.1.41"
MAPPED_STUDY = f"::ffff:{STUDY}"
STUDY_FORWARD = f"{STUDY}:{FORWARDED_PORT}"
MAPPED_FORWARD = f"[{MAPPED_STUDY}]:{FORWARDED_PORT}"
FORWARD_HOST = "203.0.113.7"
FORWARDED = f"{FORWARD_HOST}:{FORWARDED_PORT}"
GLOBAL_REPORTED = "192.0.0.9"
STUDY_HEALTH = replace(HEALTH, discovery_id=OTHER_DID, panel_id="study")


def _http_health(answering: dict[str, PanelHealth]) -> Any:
    async def health(client: HaPaneldClient) -> PanelHealth:
        if response := answering.get(client.address.stored_value):
            return response
        raise CannotConnectError

    return _http_answers(health)


async def _study_and_lounge(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    users: tuple[str, str],
    tokens: tuple[str, str],
    saved_endpoint: str,
    reported_addresses: list[str],
    capabilities: list[str] = HELLO["capabilities"],
) -> tuple[Any, Panel]:
    """Connect the panel under test, then the one that is sent its endpoint."""
    await _load(hass, users[0], unique_id=DID, address=LOUNGE)
    study_entry = await _load(
        hass,
        users[1],
        unique_id=OTHER_DID,
        address=saved_endpoint,
        health=STUDY_HEALTH,
    )
    hello = {
        "app": ROSTER_APP,
        "features": ROSTER_FEATURES,
        "http_port": LISTENER_PORT,
    }
    await _connect(
        hass,
        hass_ws_client,
        tokens[1],
        capabilities,
        did=OTHER_DID,
        addresses=reported_addresses,
        **hello,
    )
    lounge = await _connect(
        hass, hass_ws_client, tokens[0], MANAGED, addresses=[LOUNGE], **hello
    )
    await hass.async_block_till_done()
    return study_entry, lounge


async def _study_pushes(
    hass: HomeAssistant, lounge: Panel, fence: str
) -> list[tuple[list[str], int] | None]:
    """The study endpoint in every roster pushed before a new area's own push."""
    await hass.async_block_till_done()
    ar.async_get(hass).async_create(fence)
    pushed = []
    while (request := await _next(hass, lounge))["op"] != "ha_area.refresh":
        await _answer(hass, lounge, request, "applied", result={})
        if request["op"] == "ha_facts.update":
            rows = [r for r in request["args"]["ha"]["panels"] if not r["self"]]
            pushed.append((rows[0]["addresses"], rows[0]["port"]) if rows else None)
    await _answer(hass, lounge, request, "applied")
    return pushed


@pytest.mark.parametrize(
    ("saved_endpoint", "hello_endpoint", "expected_peer", "direct_answer"),
    [
        pytest.param(
            STUDY_FORWARD,
            {"http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="no-stated-address",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="ipv6-only",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [STUDY, IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="same-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": [STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="saved-mapped-ipv4",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MAPPED_STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="reported-mapped-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": ["0:0:0:0:0:ffff:c0a8:11f"], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="equivalent-mapped-ipv4-spellings",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MOVED, IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="unreachable-reported-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            None,
            id="unreachable-reported-ipv4-with-saved-mapped-ipv4",
        ),
        pytest.param(
            FORWARDED,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([FORWARD_HOST], FORWARDED_PORT),
            None,
            id="private-report-different-port-forward",
        ),
        pytest.param(
            FORWARD_HOST,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([FORWARD_HOST], LISTENER_PORT),
            None,
            id="private-report-same-port-forward",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MOVED]},
            ([STUDY], FORWARDED_PORT),
            None,
            id="no-stated-port",
        ),
        pytest.param(
            f"study.local:{FORWARDED_PORT}",
            {"addresses": [MOVED]},
            None,
            None,
            id="hostname-no-stated-port",
        ),
        pytest.param(
            f"127.0.0.1:{FORWARDED_PORT}",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([MOVED], LISTENER_PORT),
            MOVED,
            id="loopback-forward-with-direct-report",
        ),
        pytest.param(
            f"[::ffff:127.0.0.1]:{FORWARDED_PORT}",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([MOVED], LISTENER_PORT),
            MOVED,
            id="mapped-loopback-forward-with-direct-report",
        ),
        pytest.param(
            f"169.254.24.9:{FORWARDED_PORT}",
            {"addresses": [IPV6], "http_port": LISTENER_PORT},
            ([IPV6], LISTENER_PORT),
            f"[{IPV6}]",
            id="link-local-forward-with-direct-ipv6-report",
        ),
        pytest.param(
            f"127.0.0.1:{FORWARDED_PORT}",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            None,
            None,
            id="loopback-forward-with-rejected-direct-report",
        ),
        pytest.param(
            f"127.0.0.1:{FORWARDED_PORT}",
            {"addresses": [MOVED]},
            None,
            None,
            id="loopback-forward-without-reported-port",
        ),
        pytest.param(
            f"[::1]:{FORWARDED_PORT}",
            {"http_port": LISTENER_PORT},
            None,
            None,
            id="ipv6-loopback-forward-without-reported-address",
        ),
    ],
)
async def test_roster_keeps_forwarded_address_and_port_together(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    saved_endpoint: str,
    hello_endpoint: dict[str, Any],
    expected_peer: tuple[list[str], int] | None,
    direct_answer: str | None,
) -> None:
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=saved_endpoint,
        health=STUDY_HEALTH,
    )
    answering = {
        normalize_address(saved_endpoint).stored_value: STUDY_HEALTH,
        LOUNGE: HEALTH,
    }
    if direct_answer is not None:
        answering[direct_answer] = STUDY_HEALTH
    with _http_health(answering):
        study = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            HELLO["capabilities"],
            did=OTHER_DID,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            **hello_endpoint,
        )
        # A changed listener triggers an outbound check after the self hello.
        await hass.async_block_till_done()
        lounge = await _connect(
            hass,
            hass_ws_client,
            hass_access_token,
            MANAGED,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            addresses=[LOUNGE],
            http_port=LISTENER_PORT,
        )

    expected = [_row(DID, None, [LOUNGE], LISTENER_PORT)]
    if expected_peer is not None:
        expected.append(_row(OTHER_DID, "study", *expected_peer))
    assert lounge.result["ha"]["panels"] == expected
    if expected_peer is not None:
        assert study.result["ha"]["panels"] == [_row(OTHER_DID, None, *expected_peer)]


@pytest.mark.parametrize(
    ("saved_endpoint", "reported_addresses", "initial_addresses", "verified_host"),
    [
        pytest.param(FORWARDED, [MOVED], [FORWARD_HOST], MOVED, id="direct-ipv4"),
        pytest.param(STUDY, [STUDY, IPV6], [STUDY, IPV6], IPV6, id="direct-ipv6"),
    ],
)
async def test_verified_direct_route_replaces_failed_endpoint_in_push_and_hello(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    saved_endpoint: str,
    reported_addresses: list[str],
    initial_addresses: list[str],
    verified_host: str,
) -> None:
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    study_entry = await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=saved_endpoint,
        health=STUDY_HEALTH,
    )
    answering = {saved_endpoint: STUDY_HEALTH, LOUNGE: HEALTH}
    lounge_hello = {
        "app": ROSTER_APP,
        "features": ROSTER_FEATURES,
        "addresses": [LOUNGE],
        "http_port": LISTENER_PORT,
    }
    with _http_health(answering):
        await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            HELLO["capabilities"],
            did=OTHER_DID,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            addresses=reported_addresses,
            http_port=LISTENER_PORT,
        )
        lounge = await _connect(
            hass, hass_ws_client, hass_access_token, MANAGED, **lounge_hello
        )
        own = _row(DID, None, [LOUNGE], LISTENER_PORT)
        assert lounge.result["ha"]["panels"] == [
            own,
            _row(
                OTHER_DID,
                "study",
                initial_addresses,
                normalize_address(saved_endpoint).port,
            ),
        ]
        await hass.async_block_till_done()

        del answering[saved_endpoint]
        verified_endpoint = normalize_address(verified_host).stored_value
        answering[verified_endpoint] = STUDY_HEALTH
        await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert study_entry.data[CONF_ADDRESS] == verified_endpoint

        expected = [own, _row(OTHER_DID, "study", [verified_host], LISTENER_PORT)]
        assert await _roster_push(hass, lounge) == expected
        reconnected = await _connect(
            hass, hass_ws_client, hass_access_token, MANAGED, **lounge_hello
        )
        assert reconnected.result["ha"]["panels"] == expected


async def test_roster_falls_back_to_global_report_until_private_forward_recovers(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
) -> None:
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    study_entry = await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=STUDY_FORWARD,
        health=STUDY_HEALTH,
    )
    answering = {STUDY_FORWARD: STUDY_HEALTH, LOUNGE: HEALTH}
    own = _row(DID, None, [LOUNGE], LISTENER_PORT)
    configured = [own, _row(OTHER_DID, "study", [STUDY], FORWARDED_PORT)]
    direct = [own, _row(OTHER_DID, "study", [GLOBAL_REPORTED], LISTENER_PORT)]

    with _http_health(answering):
        await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            HELLO["capabilities"],
            did=OTHER_DID,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            addresses=[GLOBAL_REPORTED],
            http_port=LISTENER_PORT,
        )
        lounge = await _connect(
            hass,
            hass_ws_client,
            hass_access_token,
            MANAGED,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            addresses=[LOUNGE],
            http_port=LISTENER_PORT,
        )
        assert lounge.result["ha"]["panels"] == configured
        await hass.async_block_till_done()

        # The reported global endpoint remains available to peers as a hint.
        # The coordinator only probes private candidates to adopt as its route.
        del answering[STUDY_FORWARD]
        for _ in range(2):
            await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert study_entry.data[CONF_ADDRESS] == STUDY_FORWARD
        assert await _roster_push(hass, lounge) == direct

        answering[STUDY_FORWARD] = STUDY_HEALTH
        await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert await _roster_push(hass, lounge) == configured


@pytest.mark.parametrize(
    ("private_health", "has_global_report"),
    [
        pytest.param(HEALTH, True, id="wrong-panel-before-global-address"),
        pytest.param(None, True, id="timed-out-address-before-global-address"),
        pytest.param(HEALTH, False, id="only-reported-address-is-wrong-panel"),
    ],
)
async def test_roster_excludes_rejected_routes_until_verified_health(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    private_health: PanelHealth | None,
    has_global_report: bool,
) -> None:
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    study_entry = await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=STUDY_FORWARD,
        health=STUDY_HEALTH,
    )
    coordinator = study_entry.runtime_data.coordinator
    answering = {
        STUDY_FORWARD: STUDY_HEALTH,
        LOUNGE: HEALTH,
        GLOBAL_REPORTED: STUDY_HEALTH,
    }
    reads: list[str] = []
    poll_started = asyncio.Event()
    finish_poll = asyncio.Event()
    pause_forward_poll = False

    async def health(client: HaPaneldClient) -> PanelHealth:
        endpoint = client.address.stored_value
        reads.append(endpoint)
        if endpoint == STUDY_FORWARD and pause_forward_poll:
            poll_started.set()
            await finish_poll.wait()
        if response := answering.get(endpoint):
            return response
        if endpoint == MOVED:
            raise CannotConnectError from TimeoutError
        raise CannotConnectError

    reported = [MOVED, GLOBAL_REPORTED] if has_global_report else [MOVED]
    lounge_hello = {
        "app": ROSTER_APP,
        "features": ROSTER_FEATURES,
        "addresses": [LOUNGE],
        "http_port": LISTENER_PORT,
    }
    own = _row(DID, None, [LOUNGE], LISTENER_PORT)
    expected = [own]
    if has_global_report:
        expected.append(_row(OTHER_DID, "study", [GLOBAL_REPORTED], LISTENER_PORT))

    with _http_answers(health):
        await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            HELLO["capabilities"],
            did=OTHER_DID,
            app=ROSTER_APP,
            features=ROSTER_FEATURES,
            addresses=reported,
            http_port=LISTENER_PORT,
        )
        lounge = await _connect(
            hass, hass_ws_client, hass_access_token, MANAGED, **lounge_hello
        )
        assert lounge.result["ha"]["panels"] == [
            own,
            _row(OTHER_DID, "study", [STUDY], FORWARDED_PORT),
        ]
        await hass.async_block_till_done()

        del answering[STUDY_FORWARD]
        if private_health is not None:
            answering[MOVED] = private_health
        reads_before_failure = len(reads)
        for _ in range(2):
            await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert MOVED in reads[reads_before_failure:]
        assert study_entry.data[CONF_ADDRESS] == STUDY_FORWARD
        assert await _roster_push(hass, lounge) == expected

        # Starting another poll does not undo the last completed rejection.
        pause_forward_poll = True
        poll = asyncio.create_task(coordinator.async_refresh())
        try:
            await asyncio.wait_for(poll_started.wait(), timeout=5)
            reconnected = await _connect(
                hass, hass_ws_client, hass_access_token, MANAGED, **lounge_hello
            )
            assert reconnected.result["ha"]["panels"] == expected
        finally:
            pause_forward_poll = False
            finish_poll.set()
            await poll

        answering[MOVED] = STUDY_HEALTH
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert study_entry.data[CONF_ADDRESS] == MOVED
        verified = [own, _row(OTHER_DID, "study", reported, LISTENER_PORT)]
        assert await _roster_push(hass, reconnected) == verified
        assert GLOBAL_REPORTED not in reads


@pytest.mark.parametrize(
    "polls",
    [
        # What answers at the study's saved endpoint during each poll, and what
        # the other panel is then sent for the study: the saved endpoint, the
        # reported one in its place, or nothing.
        pytest.param([(None, None), (STUDY_HEALTH, None)] * 3, id="alternating"),
        pytest.param(
            [(None, None), (None, "reported"), (None, None), (STUDY_HEALTH, "saved")],
            id="keeps-failing",
        ),
        pytest.param(
            [(None, None), (STUDY_HEALTH, None), (None, None), (None, "reported")],
            id="good-read-starts-the-count-again",
        ),
    ],
)
async def test_roster_changes_only_when_an_endpoint_is_settled(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    polls: list[tuple[PanelHealth | None, str | None]],
) -> None:
    endpoints = {
        "saved": ([STUDY], FORWARDED_PORT),
        "reported": ([GLOBAL_REPORTED], LISTENER_PORT),
    }
    answering = {STUDY_FORWARD: STUDY_HEALTH, LOUNGE: HEALTH}
    with _http_health(answering):
        study_entry, lounge = await _study_and_lounge(
            hass,
            hass_ws_client,
            (hass_admin_user.id, hass_read_only_user.id),
            (hass_access_token, hass_read_only_access_token),
            STUDY_FORWARD,
            [GLOBAL_REPORTED],
        )
        pushed = []
        for number, (answer, _) in enumerate(polls):
            answering.pop(STUDY_FORWARD, None)
            if answer is not None:
                answering[STUDY_FORWARD] = answer
            await study_entry.runtime_data.coordinator.async_refresh()
            pushed.append(await _study_pushes(hass, lounge, f"Area {number}"))

    assert pushed == [
        [endpoints[change]] if change is not None else [] for _, change in polls
    ]


@pytest.mark.parametrize(
    ("reported_answer", "expected"),
    [
        pytest.param(None, [], id="no-answer"),
        pytest.param(HEALTH, [([STUDY], LISTENER_PORT)], id="another-panel"),
    ],
)
async def test_reported_address_is_left_out_at_once_only_as_another_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    reported_answer: PanelHealth | None,
    expected: list[tuple[list[str], int]],
) -> None:
    """The saved address failed only once, so it stays either way."""
    answering = {STUDY: STUDY_HEALTH, LOUNGE: HEALTH}
    with _http_health(answering):
        study_entry, lounge = await _study_and_lounge(
            hass,
            hass_ws_client,
            (hass_admin_user.id, hass_read_only_user.id),
            (hass_access_token, hass_read_only_access_token),
            STUDY,
            [STUDY, IPV6],
        )
        del answering[STUDY]
        if reported_answer is not None:
            answering[f"[{IPV6}]"] = reported_answer
        await study_entry.runtime_data.coordinator.async_refresh()
        assert await _study_pushes(hass, lounge, "Hall") == expected


async def test_a_silent_managed_panel_whose_address_is_another_panel(
    hass: HomeAssistant,
    hass_ws_client: WsClientFactory,
    hass_admin_user: Any,
    hass_access_token: str,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The address is read because the session did not answer, and left out."""
    answering = {STUDY_FORWARD: STUDY_HEALTH, LOUNGE: HEALTH}
    with _http_health(answering):
        study_entry, lounge = await _study_and_lounge(
            hass,
            hass_ws_client,
            (hass_admin_user.id, hass_read_only_user.id),
            (hass_access_token, hass_read_only_access_token),
            STUDY_FORWARD,
            [GLOBAL_REPORTED],
            MANAGED,
        )
        assert await _study_pushes(hass, lounge, "Hall") == []
        answering[STUDY_FORWARD] = HEALTH
        with monkeypatch.context() as patched:
            patched.setattr(
                "custom_components.panel_assistant.transport_sessions.MANAGE_TIMEOUT",
                0.05,
            )
            await study_entry.runtime_data.coordinator.async_refresh()
        assert await _study_pushes(hass, lounge, "Porch") == [
            ([GLOBAL_REPORTED], LISTENER_PORT)
        ]
