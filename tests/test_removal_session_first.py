"""Removal asks the panel's session for the home-screen hand-back first.

The panel's address, at the target the removal proved over ADB, is the
fallback only when the session cannot carry the request.
"""

# ruff: noqa: F811  (pytest fixtures shared from test_removal)
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import removal
from custom_components.panel_assistant.app_identity import PACKAGE_ID

from .test_removal import APP_HOME, VENDOR_HOME, FakePanel, panel  # noqa: F401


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
