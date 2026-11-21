"""Roster addresses and the shared port describe the same endpoint."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.client import (
    CannotConnectError,
    HaPaneldClient,
    PanelHealth,
    normalize_address,
)

from .test_availability import _load
from .test_management import MANAGED, _connect, _http_answers
from .test_panel_roster import LOUNGE, ROSTER_APP, STUDY, _roster_push, _row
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


@pytest.mark.parametrize(
    ("saved_endpoint", "hello_endpoint", "expected_peer"),
    [
        pytest.param(
            STUDY_FORWARD,
            {"http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="no-stated-address",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="ipv6-only",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [STUDY, IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="same-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": [STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="saved-mapped-ipv4",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MAPPED_STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="reported-mapped-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": ["0:0:0:0:0:ffff:c0a8:11f"], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="equivalent-mapped-ipv4-spellings",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MOVED, IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="unreachable-reported-ipv4",
        ),
        pytest.param(
            MAPPED_FORWARD,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="unreachable-reported-ipv4-with-saved-mapped-ipv4",
        ),
        pytest.param(
            FORWARDED,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([FORWARD_HOST], FORWARDED_PORT),
            id="private-report-different-port-forward",
        ),
        pytest.param(
            FORWARD_HOST,
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([FORWARD_HOST], LISTENER_PORT),
            id="private-report-same-port-forward",
        ),
        pytest.param(
            STUDY_FORWARD,
            {"addresses": [MOVED]},
            ([STUDY], FORWARDED_PORT),
            id="no-stated-port",
        ),
        pytest.param(
            f"study.local:{FORWARDED_PORT}",
            {"addresses": [MOVED]},
            None,
            id="hostname-no-stated-port",
        ),
        pytest.param(
            f"127.0.0.1:{FORWARDED_PORT}",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([MOVED], LISTENER_PORT),
            id="loopback-forward-with-direct-report",
        ),
        pytest.param(
            f"[::ffff:127.0.0.1]:{FORWARDED_PORT}",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([MOVED], LISTENER_PORT),
            id="mapped-loopback-forward-with-direct-report",
        ),
        pytest.param(
            f"169.254.24.9:{FORWARDED_PORT}",
            {"addresses": [IPV6], "http_port": LISTENER_PORT},
            ([IPV6], LISTENER_PORT),
            id="link-local-forward-with-direct-ipv6-report",
        ),
        pytest.param(
            f"127.0.0.1:{FORWARDED_PORT}",
            {"addresses": [MOVED]},
            None,
            id="loopback-forward-without-reported-port",
        ),
        pytest.param(
            f"[::1]:{FORWARDED_PORT}",
            {"http_port": LISTENER_PORT},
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
) -> None:
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=saved_endpoint,
        health=STUDY_HEALTH,
    )
    # At connection time, only the configured endpoints answer.
    with _http_health(
        {normalize_address(saved_endpoint).stored_value: STUDY_HEALTH, LOUNGE: HEALTH}
    ):
        study = await _connect(
            hass,
            hass_ws_client,
            hass_read_only_access_token,
            HELLO["capabilities"],
            did=OTHER_DID,
            app=ROSTER_APP,
            **hello_endpoint,
        )
        lounge = await _connect(
            hass,
            hass_ws_client,
            hass_access_token,
            MANAGED,
            app=ROSTER_APP,
            addresses=[LOUNGE],
            http_port=LISTENER_PORT,
        )

    expected = [_row(DID, None, [LOUNGE], LISTENER_PORT)]
    if expected_peer is not None:
        expected.append(_row(OTHER_DID, "study", *expected_peer))
    assert lounge.result["ha"]["panels"] == expected
    if expected_peer is not None:
        assert study.result["ha"]["panels"] == [_row(OTHER_DID, None, *expected_peer)]


async def test_verified_direct_route_replaces_failed_forward_in_push_and_hello(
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
        address=FORWARDED,
        health=STUDY_HEALTH,
    )
    answering = {FORWARDED: STUDY_HEALTH, LOUNGE: HEALTH}
    lounge_hello = {
        "app": ROSTER_APP,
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
            addresses=[MOVED],
            http_port=LISTENER_PORT,
        )
        lounge = await _connect(
            hass, hass_ws_client, hass_access_token, MANAGED, **lounge_hello
        )
        own = _row(DID, None, [LOUNGE], LISTENER_PORT)
        assert lounge.result["ha"]["panels"] == [
            own,
            _row(OTHER_DID, "study", [FORWARD_HOST], FORWARDED_PORT),
        ]
        await hass.async_block_till_done()

        del answering[FORWARDED]
        answering[MOVED] = STUDY_HEALTH
        await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert study_entry.data[CONF_ADDRESS] == MOVED

        expected = [own, _row(OTHER_DID, "study", [MOVED], LISTENER_PORT)]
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
            addresses=[GLOBAL_REPORTED],
            http_port=LISTENER_PORT,
        )
        lounge = await _connect(
            hass,
            hass_ws_client,
            hass_access_token,
            MANAGED,
            app=ROSTER_APP,
            addresses=[LOUNGE],
            http_port=LISTENER_PORT,
        )
        assert lounge.result["ha"]["panels"] == configured
        await hass.async_block_till_done()

        # The reported global endpoint remains available to peers as a hint.
        # The coordinator only probes private candidates to adopt as its route.
        del answering[STUDY_FORWARD]
        await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert study_entry.data[CONF_ADDRESS] == STUDY_FORWARD
        assert await _roster_push(hass, lounge) == direct

        answering[STUDY_FORWARD] = STUDY_HEALTH
        await study_entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert await _roster_push(hass, lounge) == configured
