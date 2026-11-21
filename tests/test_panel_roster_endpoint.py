"""Roster addresses and the shared port describe the same endpoint."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant.client import (
    CannotConnectError,
    HaPaneldClient,
    PanelHealth,
)

from .test_availability import _load
from .test_management import MANAGED, _connect, _http_answers
from .test_panel_roster import LOUNGE, ROSTER_APP, STUDY, _row
from .test_transport import DID, HEALTH, HELLO, OTHER_DID, WsClientFactory

FORWARDED_PORT = 18888
LISTENER_PORT = 8888
IPV6 = "fd00::31"
MOVED = "192.168.1.41"
MAPPED_STUDY = f"::ffff:{STUDY}"


@pytest.mark.parametrize(
    ("saved_host", "hello_endpoint", "expected_peer"),
    [
        pytest.param(
            STUDY,
            {"http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="no-stated-address",
        ),
        pytest.param(
            STUDY,
            {"addresses": [IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="ipv6-only",
        ),
        pytest.param(
            STUDY,
            {"addresses": [STUDY, IPV6], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="same-ipv4",
        ),
        pytest.param(
            f"[{MAPPED_STUDY}]",
            {"addresses": [STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="saved-mapped-ipv4",
        ),
        pytest.param(
            STUDY,
            {"addresses": [MAPPED_STUDY], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="reported-mapped-ipv4",
        ),
        pytest.param(
            f"[{MAPPED_STUDY}]",
            {"addresses": ["0:0:0:0:0:ffff:c0a8:11f"], "http_port": LISTENER_PORT},
            ([STUDY], FORWARDED_PORT),
            id="equivalent-mapped-ipv4-spellings",
        ),
        pytest.param(
            STUDY,
            {"addresses": [MOVED, IPV6], "http_port": LISTENER_PORT},
            ([MOVED, IPV6], LISTENER_PORT),
            id="moved-ipv4",
        ),
        pytest.param(
            f"[{MAPPED_STUDY}]",
            {"addresses": [MOVED], "http_port": LISTENER_PORT},
            ([MOVED], LISTENER_PORT),
            id="moved-from-saved-mapped-ipv4",
        ),
        pytest.param(
            STUDY,
            {"addresses": [MOVED]},
            ([STUDY], FORWARDED_PORT),
            id="no-stated-port",
        ),
        pytest.param(
            "study.local",
            {"addresses": [MOVED]},
            None,
            id="hostname-no-stated-port",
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
    saved_host: str,
    hello_endpoint: dict[str, Any],
    expected_peer: tuple[list[str], int] | None,
) -> None:
    study_health = replace(HEALTH, discovery_id=OTHER_DID, panel_id="study")
    await _load(hass, hass_admin_user.id, unique_id=DID, address=LOUNGE)
    await _load(
        hass,
        hass_read_only_user.id,
        unique_id=OTHER_DID,
        address=f"{saved_host}:{FORWARDED_PORT}",
        health=study_health,
    )
    known_health = {
        (saved_host.strip("[]"), FORWARDED_PORT): study_health,
        (LOUNGE, LISTENER_PORT): HEALTH,
    }

    async def health_by_endpoint(client: HaPaneldClient) -> PanelHealth:
        # Home Assistant can reach the forwarded port. Its probes of the
        # direct endpoint leave the configured forward in place.
        if health := known_health.get((client.address.host, client.address.port)):
            return health
        raise CannotConnectError

    with _http_answers(health_by_endpoint):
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
