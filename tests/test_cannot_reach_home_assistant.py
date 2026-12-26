"""A signed-in panel that cannot reach Home Assistant is told so, not to sign in."""

import asyncio
import json
import logging
import ssl
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.panel_assistant.client import (
    HaPaneldClient,
    parse_health_response,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import (
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    DOMAIN,
)
from custom_components.panel_assistant.foreign_ha import async_raise_foreign_ha_issue
from custom_components.panel_assistant.ha_url import DATA_INSTANCE_ID
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.transport_binding import (
    async_raise_binding_issue,
    async_record_binding_request,
)
from tests.test_repair_links import assert_repair_links

from .test_transport import (
    DID,
    HEALTH,
    _hello,
    _open,
    _send,
    entry,  # noqa: F401
)

SAVED = "http://192.0.2.50:8123"
OTHER_ID = "2" * 32
LOGGER = "custom_components.panel_assistant.saved_account"


def _saved_account(url: Any) -> Any:
    """Make the panel report this saved server, as its configuration read does."""
    answer = (
        AsyncMock(side_effect=url)
        if isinstance(url, Exception)
        else AsyncMock(return_value=url)
    )
    return patch.object(HaPaneldClient, "async_get_configured_ha_url", answer)


async def _polls(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int
) -> None:
    for _ in range(count):
        freezer.tick(timedelta(seconds=31))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def _status(hass: HomeAssistant, entry: MockConfigEntry) -> str:  # noqa: F811
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_status"
    )
    assert entity_id is not None
    return hass.states.get(entity_id).state


def _repairs(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:  # noqa: F811
    return {
        issue.translation_key
        for key in ("not_signed_in", "cannot_reach_home_assistant")
        if (
            issue := ir.async_get(hass).async_get_issue(
                DOMAIN, f"{key}_{entry.entry_id}"
            )
        )
        is not None
    }


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING
    ]


async def test_a_signed_in_panel_that_cannot_connect_is_told_what_to_allow(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """The Repair and one log line name the address and port the panel is trying.

    A panel on a network that lets Home Assistant reach it, but not the other
    way, answers its health and never connects. It already holds an account
    here, so signing in again cannot help.
    """
    aioclient_mock.get(
        f"{SAVED}/api/panel_assistant/instance",
        json={"instance_id": hass.data[DOMAIN][DATA_INSTANCE_ID]},
    )
    with _saved_account(SAVED + "/"):
        await _polls(hass, freezer, 3)
        # Inside the grace a panel that is still connecting is left alone.
        assert _status(hass, entry) == "online"
        assert _repairs(hass, entry) == set()
        assert _warnings(caplog) == []

        # Past the grace, nothing is said before a poll has asked the panel.
        freezer.tick(timedelta(seconds=29))
        entry.runtime_data.coordinator.async_update_listeners()
        await hass.async_block_till_done()
        assert _status(hass, entry) == "online"
        assert _repairs(hass, entry) == set()

        await _polls(hass, freezer, 5)

        assert _status(hass, entry) == "cannot_reach_home_assistant"
        assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, f"cannot_reach_home_assistant_{entry.entry_id}"
        )
        assert issue is not None
        # A failure Repair offers Ask the developer through its flow.
        assert issue.is_fixable and not issue.is_persistent
        assert_repair_links(issue)
        strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
        prefix = f"component.{DOMAIN}.issues.cannot_reach_home_assistant."
        text = "\n".join(
            strings[prefix + part].format(**issue.translation_placeholders)
            for part in ("title", "fix_flow.step.init.description")
        )
        assert SAVED in text
        assert "192.0.2.50 on TCP port 8123" in text
        assert "panel_logs" not in issue.translation_placeholders
        assert ":8888/logs" not in text
        assert "sign in to this Home Assistant" not in text
        # One line for the whole episode, however many polls it lasts.
        (warning,) = _warnings(caplog)
        assert "alpha" in warning and SAVED in warning
        assert "192.0.2.50 on TCP port 8123" in warning

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()

    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "online"


@pytest.mark.parametrize(
    ("saved", "identity", "status"),
    [
        (None, None, "not_signed_in"),
        (CannotConnectError(), None, "not_signed_in"),
        (SAVED, OTHER_ID, "not_signed_in"),
        ("http://localhost:8123", None, "not_signed_in"),
        (SAVED, ClientError(), "cannot_reach_home_assistant"),
        ("https://ha.example", ClientError(), "cannot_reach_home_assistant"),
    ],
    ids=[
        "no-account",
        "unreadable",
        "another-server",
        "unusable-address",
        "server-does-not-answer",
        "default-port",
    ],
)
async def test_only_a_panel_with_an_account_here_is_told_about_its_network(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    saved: Any,
    identity: Any,
    status: str,
) -> None:
    """Sign-in advice stays for a panel with no account on this Home Assistant."""
    if isinstance(saved, str):
        answer = (
            {"exc": identity}
            if isinstance(identity, Exception)
            else {"json": {"instance_id": identity}}
        )
        aioclient_mock.get(f"{saved}/api/panel_assistant/instance", **answer)
    with _saved_account(saved):
        await _polls(hass, freezer, 6)

    assert _status(hass, entry) == status
    assert _repairs(hass, entry) == {status}
    assert len(_warnings(caplog)) == (status == "cannot_reach_home_assistant")
    if saved == "https://ha.example":
        issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{status}_{entry.entry_id}")
        assert issue.translation_placeholders["port"] == "443"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert _repairs(hass, entry) == set()


async def test_a_panel_that_stops_reporting_its_account_keeps_its_last_answer(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One failed read neither flips the advice nor logs the cause again."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    with _saved_account(SAVED):
        await _polls(hass, freezer, 6)
    with _saved_account(CannotConnectError()):
        await _polls(hass, freezer, 2)
        assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}
    with _saved_account(SAVED):
        await _polls(hass, freezer, 2)

    assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}
    assert len(_warnings(caplog)) == 1
    # Signing out on the panel returns the sign-in advice.
    with _saved_account(None):
        await _polls(hass, freezer, 1)
    assert _repairs(hass, entry) == {"not_signed_in"}
    assert _status(hass, entry) == "not_signed_in"


async def test_a_panel_that_connects_while_it_is_asked_is_not_reported(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """A session that opens during the read ends the question."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    client = await hass_ws_client(hass, hass_read_only_access_token)
    asked, answer = asyncio.Event(), asyncio.Event()

    async def answer_once_connected(self: HaPaneldClient) -> str:
        asked.set()
        await answer.wait()
        return SAVED

    with patch.object(
        HaPaneldClient, "async_get_configured_ha_url", answer_once_connected
    ):
        freezer.tick(timedelta(minutes=3))
        async_fire_time_changed(hass)
        for _ in range(100):
            if asked.is_set():
                break
            await asyncio.sleep(0)
        assert asked.is_set()
        await _open(client)
        answer.set()
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.runtime_data.coordinator.connected
    assert _warnings(caplog) == []
    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "online"


async def test_a_panel_known_to_be_on_another_server_keeps_that_repair_alone(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
) -> None:
    """The Repair raised when the panel was added already says where it is."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    assert async_raise_foreign_ha_issue(hass, entry, SAVED)
    with _saved_account(SAVED):
        await _polls(hass, freezer, 6)

    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "another_home_assistant"


@pytest.mark.parametrize(
    ("refusal", "status"),
    [
        ("route_unavailable", "cannot_reach_home_assistant"),
        ("transport_failure", "cannot_reach_home_assistant"),
        ("credential_unavailable", "cannot_reach_home_assistant"),
        ("credential_rejected", "not_signed_in"),
        ("auth_invalid", "not_signed_in"),
        ("unknown_panel", "not_signed_in"),
        # Refused with no Repair for an administrator to confirm it.
        ("panel_user_mismatch", "not_signed_in"),
    ],
)
async def test_a_panel_that_home_assistant_answered_is_not_told_about_its_network(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    refusal: str,
    status: str,
) -> None:
    """A refused account or hello reached Home Assistant: sign-in advice stays."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {"phase": "waiting", "refusal": refusal},
            }
        )
    )
    with (
        _saved_account(SAVED),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _status(hass, entry) == status
    assert _repairs(hass, entry) == {status}
    assert len(_warnings(caplog)) == (status == "cannot_reach_home_assistant")


async def test_a_managed_panel_whose_sign_in_was_refused_can_sign_in_at_the_panel(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
) -> None:
    """A panel on the managed account that stopped retrying gets a Repair it can act on.

    Its REST API is normally off, so a sign-in cannot be started from a
    browser: the first step has to offer the panel's own screen.
    """
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_LOCAL_ACCOUNT_REFRESH_ID: "no-longer-held"}
    )
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "credential_rejected",
                },
            }
        )
    )
    with (
        _saved_account(SAVED),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _repairs(hass, entry) == {"not_signed_in"}
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"not_signed_in_{entry.entry_id}"
    )
    assert issue is not None
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.not_signed_in."
    assert (
        strings[prefix + "title"]
        .format(**issue.translation_placeholders)
        .startswith("alpha ")
    )
    first_step = strings[prefix + "fix_flow.step.init.description"].split("\n1. ")[1]
    assert first_step.index("the panel\u2019s own screen") < first_step.index(
        "{panel_page}"
    )


def _health(suffix: str) -> Any:
    """The panel's health line with this suffix, as Panel Assistant reads it."""
    return patch.object(
        HaPaneldClient,
        "async_get_health",
        AsyncMock(
            return_value=parse_health_response(
                f"ha-paneld {HEALTH.version} panel={HEALTH.panel_id}"
                f" build={HEALTH.build} cfg={HEALTH.config_hash} did={DID}"
                f" identity=install pkg=io.panelassistant.android proto=5-5{suffix}\n"
            )
        ),
    )


async def test_a_panel_whose_sign_in_was_refused_is_not_sent_to_its_network(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The health line alone says so; a new sign-in ends it."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    with _saved_account(SAVED), _health(" ha_signin=rejected"):
        await _polls(hass, freezer, 6)
        assert _status(hass, entry) == "not_signed_in"
        assert _repairs(hass, entry) == {"sign_in_refused"}
        issue = ir.async_get(hass).async_get_issue(
            DOMAIN, f"not_signed_in_{entry.entry_id}"
        )
        assert issue is not None
        assert_repair_links(issue)
    # An unfamiliar value is not a refusal, and costs the panel nothing.
    with _saved_account(SAVED), _health(" ha_signin=later"):
        await _polls(hass, freezer, 1)

    assert _status(hass, entry) == "cannot_reach_home_assistant"
    assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}


async def test_a_connected_panel_whose_sign_in_was_refused_keeps_its_controls(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """An open session outlives the sign-in: the Repair warns, the panel is online."""
    await _open(await hass_ws_client(hass, hass_read_only_access_token))
    with _health(" ha_signin=rejected"):
        await _polls(hass, freezer, 1)
        assert entry.runtime_data.coordinator.connected
        assert _repairs(hass, entry) == {"sign_in_refused"}
        assert _status(hass, entry) == "online"
    with _health(""):
        await _polls(hass, freezer, 1)

    assert entry.runtime_data.coordinator.connected
    assert _repairs(hass, entry) == set()


async def test_a_panel_waiting_for_its_account_to_be_confirmed_is_left_to_that(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_admin_user: Any,
) -> None:
    """A panel that reached Home Assistant under another account has its own Repair."""
    aioclient_mock.get(f"{SAVED}/api/panel_assistant/instance", exc=ClientError())
    answer = AsyncMock(return_value=SAVED)
    with patch.object(HaPaneldClient, "async_get_configured_ha_url", answer):
        await _polls(hass, freezer, 3)
        freezer.tick(timedelta(seconds=29))
        async_record_binding_request(hass, DID, hass_admin_user.id)
        await _polls(hass, freezer, 1)

    assert answer.await_count == 0
    assert _warnings(caplog) == []
    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "online"


@pytest.mark.parametrize("changed_account", [False, True], ids=["same", "changed"])
async def test_a_panel_refused_for_its_new_account_gets_only_the_confirm_repair(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    hass_ws_client: Any,
    hass_access_token: str,
    hass_read_only_access_token: str,
    hass_admin_user: Any,
    changed_account: bool,
) -> None:
    """The owner signed the panel in again; only the administrator can help now."""
    aioclient_mock.get(
        f"{SAVED}/api/panel_assistant/instance",
        json={"instance_id": hass.data[DOMAIN][DATA_INSTANCE_ID]},
    )
    # Connected only after the grace, so only the lost session can start it again.
    freezer.tick(timedelta(minutes=5))
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    await client.close()
    await hass.async_block_till_done()

    transport = {"phase": "ready"}
    if changed_account:
        client = await hass_ws_client(hass, hass_access_token)
        refused = await _send(client, _hello())
        assert refused["error"]["code"] == "panel_user_mismatch"
        await client.close()
        transport = {"phase": "waiting", "refusal": refused["error"]["code"]}
    else:
        await _open(await hass_ws_client(hass, hass_read_only_access_token))
    await hass.async_block_till_done()
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": transport,
            }
        )
    )

    with (
        _saved_account(SAVED),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 3)
        assert (_status(hass, entry), _repairs(hass, entry)) == ("online", set())
        await _polls(hass, freezer, 3)

    confirm = ir.async_get(hass).async_get_issue(
        DOMAIN, f"panel_user_mismatch_{entry.entry_id}"
    )
    assert (confirm is not None) is changed_account
    if confirm is not None:
        assert confirm.data["user_id"] == hass_admin_user.id
    # Signing in again is what the owner has just done.
    assert (_status(hass, entry), _repairs(hass, entry)) == ("online", set())


async def test_a_panel_that_stops_asking_for_its_new_account_is_told_what_is_wrong(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    hass_admin_user: Any,
) -> None:
    """The confirm Repair can outlast the request, and must not hide a later fault.

    A panel between two attempts reports no refusal, which is not a fault.
    """
    aioclient_mock.get(
        f"{SAVED}/api/panel_assistant/instance",
        json={"instance_id": hass.data[DOMAIN][DATA_INSTANCE_ID]},
    )

    def reports(**transport: str) -> Any:
        return parse_status_response(
            json.dumps(
                {
                    "warnings": [],
                    "capabilities": [],
                    "panel_assistant_transport": transport,
                }
            )
        )

    asks = reports(phase="waiting", refusal="panel_user_mismatch")
    status = AsyncMock(return_value=asks)
    with (
        _saved_account(SAVED),
        patch.object(HaPaneldClient, "async_get_status", status),
    ):
        async_raise_binding_issue(hass, entry, hass_admin_user.id)
        await _polls(hass, freezer, 6)
        status.return_value = reports(phase="connecting")
        await _polls(hass, freezer, 1)
        assert (_status(hass, entry), _repairs(hass, entry)) == ("online", set())

        status.return_value = reports(phase="waiting", refusal="transport_failure")
        await _polls(hass, freezer, 5)

    assert _status(hass, entry) == "cannot_reach_home_assistant"
    assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}


async def test_a_panel_that_connected_once_and_then_cannot_is_told_what_to_allow(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """A firewall change after the first connection gets the same Repair.

    The panel connected, then lost its path to Home Assistant while Home
    Assistant can still read it. It keeps its account, so it is told the
    address and port to allow, never to sign in again.
    """
    aioclient_mock.get(
        f"{SAVED}/api/panel_assistant/instance",
        json={"instance_id": hass.data[DOMAIN][DATA_INSTANCE_ID]},
    )
    # Connected only after the grace, so only the loss can start it again.
    freezer.tick(timedelta(minutes=5))
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    await client.close()
    await hass.async_block_till_done()

    with _saved_account(SAVED + "/"):
        await _polls(hass, freezer, 3)
        assert _repairs(hass, entry) == set()
        await _polls(hass, freezer, 3)

        assert _repairs(hass, entry) == {"cannot_reach_home_assistant"}
        assert _status(hass, entry) == "cannot_reach_home_assistant"
        (warning,) = _warnings(caplog)
        assert "alpha" in warning and SAVED in warning

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "online"


async def test_a_panel_refusing_the_certificate_is_told_so_and_nothing_else(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """The status a signed-in panel reported on a self-signed Home Assistant.

    Its session waits on ``transport_failure`` and its renderer is blocked on
    ``tls_trust``. Neither signing in nor opening a firewall would help.
    """
    saved = "https://192.0.2.50:8123"
    aioclient_mock.get(f"{saved}/api/panel_assistant/instance", exc=ClientError())
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "renderer": {
                    "mode": "builtin",
                    "state": "blocked",
                    "outcome": "transport_failed",
                    "fault": "tls_trust",
                    "fault_detail": "CertificateException",
                    "transport": "https",
                    "rendered": False,
                },
            }
        )
    )
    with (
        _saved_account(saved),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _status(hass, entry) == "certificate_untrusted"
    assert _repairs(hass, entry) == set()
    assert _warnings(caplog) == []
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"ha_certificate_untrusted_{entry.entry_id}"
    )
    assert issue is not None
    assert not issue.is_fixable and not issue.is_persistent
    assert_repair_links(issue)
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    # No feature stated, so Panel Assistant cannot hand the certificate over.
    assert issue.translation_key == "ha_certificate_untrusted_owner"
    prefix = f"component.{DOMAIN}.issues.{issue.translation_key}."
    text = "\n".join(
        strings[prefix + part].format(**issue.translation_placeholders)
        for part in ("title", "description")
    )
    assert "alpha does not trust Home Assistant\u2019s certificate" in text
    assert "panel_logs" not in issue.translation_placeholders
    assert ":8888/logs" not in text
    assert "sign in to this Home Assistant" not in text

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()

    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"ha_certificate_untrusted_{entry.entry_id}"
        )
        is None
    )
    assert _status(hass, entry) == "online"


def _set_ha_tls(
    hass: HomeAssistant, *, use_ssl: bool, minimum_version: ssl.TLSVersion | None
) -> None:
    """Configure the test Home Assistant instance's HTTPS TLS floor."""
    hass.config.api = SimpleNamespace(use_ssl=use_ssl, port=8123)  # type: ignore[assignment]
    ctx = SimpleNamespace(minimum_version=minimum_version) if use_ssl else None
    if hass.http is None:
        hass.http = SimpleNamespace(context=ctx)  # type: ignore[assignment]
    else:
        hass.http.context = ctx  # type: ignore[assignment]


async def test_android_8_panel_on_tls_1_3_only_ha_gets_app_update_repair(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    caplog: pytest.LogCaptureFixture,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    """An Android 8/9 panel stranded by TLS-1.3-only HA is told to update the app.

    Controls remain withheld without a session, firewall advice is suppressed,
    Home Assistant TLS weakening is never suggested, the Install page is named
    as an update path that needs no session, and the Repair clears on reconnect.
    """
    saved = "https://192.0.2.50:8123"
    aioclient_mock.get(f"{saved}/api/panel_assistant/instance", exc=ClientError())
    _set_ha_tls(hass, use_ssl=True, minimum_version=ssl.TLSVersion.TLSv1_3)
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            }
        )
    )
    with (
        _saved_account(saved),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _repairs(hass, entry) == {"tls_1_3_app_update_required"}
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"cannot_reach_home_assistant_{entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_key == "tls_1_3_app_update_required"
    assert not issue.is_fixable and not issue.is_persistent
    assert_repair_links(issue)
    strings = await async_get_translations(hass, "en", "issues", {DOMAIN})
    prefix = f"component.{DOMAIN}.issues.{issue.translation_key}."
    text = "\n".join(
        strings[prefix + part].format(**issue.translation_placeholders)
        for part in ("title", "description")
    )
    assert "alpha needs an app update to connect to Home Assistant" in text
    assert "TLS 1.3" in text
    install_url = f"{entry.runtime_data.coordinator.client.address.base_url}/install"
    assert install_url in text
    assert "https://panel-assistant.io/go/release-notes?" in text
    assert "root or the root helper" in text
    assert "adb install -r" in text
    assert "usb or network adb installer" not in text.lower()
    assert "ssl_profile" not in text.lower()
    assert "intermediate" not in text.lower()
    assert "downgrade" not in text.lower()
    assert "firewall" not in text.lower()
    (warning,) = _warnings(caplog)
    assert "TLS 1.3" in warning
    assert "TCP port" not in warning

    client = await hass_ws_client(hass, hass_read_only_access_token)
    await _open(client)
    await hass.async_block_till_done()
    assert _repairs(hass, entry) == set()
    assert _status(hass, entry) == "online"


@pytest.mark.parametrize(
    ("use_ssl", "minimum_version", "saved", "status_payload", "expected_key"),
    [
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "route_unavailable",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            },
            "tls_1_3_app_update_required",
            id="route-unavailable-expired-token",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "credential_unavailable",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            },
            "cannot_reach_home_assistant",
            id="credential-unavailable-excluded",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "route_unavailable",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
                "renderer": {
                    "mode": "builtin",
                    "state": "blocked",
                    "outcome": "transport_failed",
                    "fault": "dns",
                    "transport": "https",
                    "rendered": False,
                },
            },
            "cannot_reach_home_assistant",
            id="renderer-dns-fault-excluded",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "panel_assistant_hardware": {"android_release": "8.1.0"},
            },
            "tls_1_3_app_update_required",
            id="hardware-android-release-fallback",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 29,
                },
            },
            "cannot_reach_home_assistant",
            id="android-10-speaks-tls-1-3",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_2,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            },
            "cannot_reach_home_assistant",
            id="ha-accepts-tls-1-2",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "http://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            },
            "cannot_reach_home_assistant",
            id="panel-trying-http",
        ),
        pytest.param(
            True,
            ssl.TLSVersion.TLSv1_3,
            "https://192.0.2.50:8123",
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "transport_failure",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
                "renderer": {
                    "mode": "builtin",
                    "state": "blocked",
                    "outcome": "transport_failed",
                    "fault": "refused",
                    "transport": "https",
                    "rendered": False,
                },
            },
            "cannot_reach_home_assistant",
            id="renderer-network-fault-is-firewall",
        ),
    ],
)
async def test_tls_1_3_app_update_repair_boundaries(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
    use_ssl: bool,
    minimum_version: ssl.TLSVersion | None,
    saved: str,
    status_payload: dict[str, Any],
    expected_key: str,
) -> None:
    """Only Android < 10 panels trying HTTPS against TLS-1.3-only HA get this Repair."""
    aioclient_mock.get(f"{saved}/api/panel_assistant/instance", exc=ClientError())
    _set_ha_tls(hass, use_ssl=use_ssl, minimum_version=minimum_version)
    reported = parse_status_response(json.dumps(status_payload))
    with (
        _saved_account(saved),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _repairs(hass, entry) == {expected_key}


async def test_certificate_untrusted_takes_precedence_over_tls_1_3_update_repair(
    hass: HomeAssistant,
    entry: MockConfigEntry,  # noqa: F811
    freezer: FrozenDateTimeFactory,
    aioclient_mock: Any,
) -> None:
    """Certificate rejection still raises the certificate Repair on Android 8."""
    saved = "https://192.0.2.50:8123"
    aioclient_mock.get(f"{saved}/api/panel_assistant/instance", exc=ClientError())
    _set_ha_tls(hass, use_ssl=True, minimum_version=ssl.TLSVersion.TLSv1_3)
    reported = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_transport": {
                    "phase": "waiting",
                    "refusal": "certificate_untrusted",
                },
                "webview": {
                    "schema": 1,
                    "supported": True,
                    "eligible": False,
                    "android_sdk": 27,
                },
            }
        )
    )
    with (
        _saved_account(saved),
        patch.object(
            HaPaneldClient, "async_get_status", AsyncMock(return_value=reported)
        ),
    ):
        await _polls(hass, freezer, 6)

    assert _repairs(hass, entry) == set()
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"ha_certificate_untrusted_{entry.entry_id}"
    )
    assert issue is not None
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"cannot_reach_home_assistant_{entry.entry_id}"
        )
        is None
    )
