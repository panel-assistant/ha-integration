"""Removal asks the panel's session for the home-screen hand-back first.

The panel's address, at the target the removal proved over ADB, is the
fallback only when the session cannot carry the request.
"""

# ruff: noqa: F811  (pytest fixtures shared from test_removal)
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import removal
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.const import (
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
)

from .test_removal import APP_HOME, VENDOR_HOME, FakePanel, _entry, panel  # noqa: F401


async def _session_removal(
    hass: HomeAssistant,
    hass_ws_client: Any,
    user: Any,
    token: str,
    fake: FakePanel,
) -> tuple[Any, Any, asyncio.Task[None]]:
    """A panel removed over its network ADB while its session manages it."""
    from .test_native import _setup
    from .test_transport_commands import _connect

    entry = await _setup(hass, user.id)
    session = await _connect(
        hass, hass_ws_client, token, capabilities=["management"], sync=False
    )
    # The network target is this entry's panel.
    fake.did = entry.unique_id
    removing = asyncio.create_task(removal.async_remove_app(hass, entry))
    return entry, session, removing


async def _hand_back_event(session: Any) -> dict[str, Any]:
    """The session's hand-back request; other session traffic is not this test's."""
    from .test_transport import _receive

    while True:
        message = await _receive(session.client)
        if message.get("type") != "event":
            continue
        event: dict[str, Any] = message["event"]
        if event.get("op") == "hand_back_home":
            return event


async def test_removal_hands_home_back_over_the_panel_session(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """A panel whose session is up is asked over it, never at its address."""
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    event = await _hand_back_event(session)
    assert (event["kind"], event["args"]) == ("manage", {})
    fake.set(home=VENDOR_HOME)
    await session.answer(
        event["command_id"],
        "applied",
        result={
            "ok": True,
            "restored": [],
            "adopted": [],
            "outstanding": [],
            "home_handed_to": VENDOR_HOME.split("/")[0],
        },
    )
    await removing

    assert fake.hand_back_requests == 0
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME


async def test_removal_hands_home_back_over_http_when_the_session_cannot(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """App 1.0.0 to 1.0.2 refuse the hand-back on the session; HTTP still works."""
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    event = await _hand_back_event(session)
    # Their dispatcher admits the command only from the panel's own pages, and
    # says so with no body.
    await session.answer(event["command_id"], "refused", code="not_commandable")
    await removing

    assert fake.hand_back_requests == 1
    assert fake.installed == []
    assert fake.read()["home"] == VENDOR_HOME


async def test_an_unanswered_session_hand_back_is_not_sent_again(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app may already have handed HOME back; a repeat could not confirm it."""
    from custom_components.panel_assistant import session_carrier

    monkeypatch.setattr(session_carrier, "HAND_BACK_WAIT_SECONDS", 0.2)
    fake, _server = panel
    _, session, removing = await _session_removal(
        hass,
        hass_ws_client,
        hass_read_only_user,
        hass_read_only_access_token,
        fake,
    )

    await _hand_back_event(session)
    with pytest.raises(removal.RemovalError):
        await removing

    assert fake.hand_back_requests == 0
    assert fake.installed == [PACKAGE_ID]
    assert fake.read()["home"] == APP_HOME


async def test_a_session_from_another_panel_is_not_asked_to_hand_home_back(
    hass: HomeAssistant,
    hass_ws_client: Any,
    hass_read_only_user: Any,
    hass_read_only_access_token: str,
    panel: tuple[FakePanel, TestServer],
) -> None:
    """Only the panel the removal proved over ADB is asked, at its address."""
    import dataclasses

    from custom_components.panel_assistant.transport_sessions import (
        async_get_sessions,
    )

    from .test_native import _setup
    from .test_transport_commands import _connect

    fake, _server = panel
    entry = await _setup(hass, hass_read_only_user.id)
    await _connect(
        hass,
        hass_ws_client,
        hass_read_only_access_token,
        capabilities=["management"],
        sync=False,
    )
    sessions = async_get_sessions(hass)
    live = sessions.get(entry.entry_id)
    assert live is not None
    sessions.open(dataclasses.replace(live, did="b" * 64))
    fake.did = entry.unique_id

    await removal.async_remove_app(hass, entry)

    assert fake.hand_back_requests == 1
    assert fake.installed == []


@pytest.mark.parametrize(
    ("variant", "reason", "post_count"),
    [
        ("signed", None, 1),
        ("legacy", None, 1),
        ("approval", removal.REASON_APPROVAL_REQUIRED, 2),
        ("dropped", removal.REASON_APP_UNREACHABLE, 1),
        ("missing_credentials", removal.REASON_APP_UNREACHABLE, 1),
        ("wrong_binding", removal.REASON_APP_UNREACHABLE, 1),
        ("foreign_health", removal.REASON_APP_UNREACHABLE, 0),
        ("binding_changed", removal.REASON_APP_UNREACHABLE, 0),
        ("entry_reidentified", removal.REASON_PANEL_CHANGED, 0),
    ],
)
async def test_network_removal_authenticates_to_the_pinned_panel(
    hass: HomeAssistant,
    panel: tuple[FakePanel, TestServer],
    variant: str,
    reason: str | None,
    post_count: int,
) -> None:
    """With no panel session, the pinned app must authorize each hand-back."""
    fake, server = panel
    entry = _entry(hass, server)
    key = ec.generate_private_key(ec.SECP256R1())
    data = {**entry.data, CONF_TRANSPORT_USER_ID: "current-owner"}
    if variant != "missing_credentials":
        data[CONF_REST_API_FALLBACK] = {
            "did": entry.unique_id,
            "user_id": "prior-owner" if variant == "wrong_binding" else "current-owner",
            "private_key": f"{key.private_numbers().private_value:064x}",
        }
    hass.config_entries.async_update_entry(entry, data=data)
    challenges: list[str] = []
    requests: list[str | None] = []

    def challenge(request: web.Request) -> str:
        assert dict(request.query) == {"rest_api_challenge": "1"}
        assert "X-Panel-REST-Proof" not in request.headers
        current = f"{len(challenges) + 1:064x}"
        challenges.append(current)
        if variant == "foreign_health":
            fake.did = "b" * 64
        if variant == "binding_changed":
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_TRANSPORT_USER_ID: "new-owner"}
            )
        if variant == "entry_reidentified":
            hass.config_entries.async_update_entry(entry, unique_id="b" * 64)
        return "" if variant == "legacy" else f" rest_api_challenge={current}"

    async def hand_back(request: web.Request) -> web.Response | None:
        issued = request.headers.get("X-Panel-REST-Challenge")
        requests.append(issued)
        assert not await request.read()
        assert "X-Panel-REST-Update" not in request.headers
        if variant in ("missing_credentials", "wrong_binding", "legacy"):
            assert issued is None
            assert "X-Panel-REST-Proof" not in request.headers
            return None if variant == "legacy" else web.Response(status=403)
        if issued is None:
            return web.Response(status=403)
        assert issued == challenges[-1]
        assert requests.count(issued) == 1
        target = "/api/v1/hand-back-home"
        assert request.raw_path == target
        key.public_key().verify(
            bytes.fromhex(request.headers["X-Panel-REST-Proof"]),
            f"rest-api-v1\n{issued}\nPOST\n{target}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        if variant == "dropped":
            # Drop the acknowledgement after delivery to the app.
            assert request.transport is not None
            request.transport.abort()
        return None

    fake.rest_challenge_hook = challenge
    fake.hand_back_hook = hand_back
    if variant == "approval":
        fake.hand_back = "approval"
    if reason is None:
        await removal.async_remove_app(hass, entry)
    else:
        with pytest.raises(removal.RemovalError) as error:
            await removal.async_remove_app(hass, entry)
        assert error.value.reason == reason
        assert fake.installed == [PACKAGE_ID]
        if variant == "approval":
            assert fake.read()["home"] == APP_HOME
            assert len(requests) == 1
            fake.hand_back = "hand"
            await removal.async_remove_app(hass, entry)

    assert len(requests) == post_count
    if variant in ("missing_credentials", "wrong_binding"):
        assert challenges == []
    elif variant == "approval":
        assert len(challenges) == 2
    else:
        assert len(challenges) == 1
    if variant == "dropped":
        assert fake.read()["home"] == VENDOR_HOME
    if reason is None or variant == "approval":
        assert fake.installed == []
        assert fake.read()["home"] == VENDOR_HOME
