"""A USB-installed panel is told Home Assistant set it up, through the admin's window.

The browser installer reads the panel's address over USB and has no Home
Assistant credential, so the admin's own Home Assistant window relays that
address to this endpoint. These tests drive the real HTTP view and stop at the
panel's HTTP client, so what the panel would receive is what is asserted.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import browser_delivery as delivery
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    PanelSetupState,
)
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.identity_records import CONF_INSTALL_IDENTITY

URL = "/api/panel_assistant/usb/handover"
_CLIENT = "custom_components.panel_assistant.client.HaPaneldClient"


class _Panel:
    """Record which panel was contacted and what it was posted."""

    def __init__(self, state: PanelSetupState | Exception, refusals: int = 0) -> None:
        self.state = state
        self.refusals = refusals
        self.hosts: list[str] = []
        self.posted: list[str | None] = []
        self.post_error: Exception | None = None

    async def get_state(self, client: HaPaneldClient) -> PanelSetupState:
        self.hosts.append(f"{client.address.host}:{client.address.port}")
        if len(self.hosts) <= self.refusals:
            # The app is installed and starting, but not listening yet.
            raise CannotConnectError
        if isinstance(self.state, Exception):
            raise self.state
        return self.state

    async def hand_over(self, client: HaPaneldClient, ha_url: str | None) -> None:
        if self.post_error is not None:
            raise self.post_error
        self.posted.append(ha_url)


_HEALTH = PanelHealth(
    version="1.0.0",
    panel_id="portal",
    build="1220",
    config_hash="1a2b3c4d",
    discovery_id="d" * 64,
    package=PACKAGE_ID,
)


@pytest.fixture(autouse=True)
def panel_health() -> Any:
    """The installed app answers its health check, as it does once started."""
    health = AsyncMock(return_value=_HEALTH)
    with (
        patch(f"{_CLIENT}.async_get_health", health),
        patch(
            "custom_components.panel_assistant.async_setup_entry",
            AsyncMock(return_value=True),
        ),
    ):
        yield health


@pytest.fixture(autouse=True)
def quick_answer_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wait for a starting app in milliseconds rather than seconds."""
    monkeypatch.setattr(delivery, "_ANSWER_WAIT", 0.2, raising=False)
    monkeypatch.setattr(delivery, "_ANSWER_RETRY", 0.01, raising=False)


@pytest.fixture
async def endpoint(hass: HomeAssistant, hass_client: Any) -> Any:
    assert await async_setup_component(hass, "http", {})
    await hass.config.async_update(internal_url="http://192.168.1.5:8123")
    delivery.async_register_browser_delivery(hass)
    return await hass_client()


def _patched(panel: _Panel) -> Any:
    get_state = panel.get_state
    hand_over = panel.hand_over

    async def _state(self: HaPaneldClient) -> PanelSetupState:
        return await get_state(self)

    async def _hand(
        self: HaPaneldClient, ha_url: str | None, alternates: Any = None
    ) -> None:
        await hand_over(self, ha_url)

    return (
        patch(f"{_CLIENT}.async_get_setup_state", _state),
        patch(f"{_CLIENT}.async_hand_over_ha_url", _hand),
    )


async def _post(endpoint: Any, panel: _Panel, body: Any) -> tuple[int, Any]:
    state, hand = _patched(panel)
    with state, hand:
        response = await endpoint.post(URL, json=body)
        return response.status, await response.json()


async def test_a_usb_installed_panel_gets_the_handover_every_install_path_sends(
    endpoint: Any,
) -> None:
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["outcome"] == "handed_over"
    assert body["registration"] == "pending"
    assert panel.hosts == ["192.168.1.20:8888"] * 2
    assert panel.posted == ["http://192.168.1.5:8123"]


async def test_a_usb_installed_panel_is_added_to_panel_assistant_once(
    endpoint: Any, hass: HomeAssistant
) -> None:
    """Unfinished setup stays pending; completed setup gets exactly one entry."""
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))

    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert status == 200
    assert body["registration"] == "pending"
    assert not hass.config_entries.async_entries(DOMAIN)
    panel.state = PanelSetupState(complete=True, accepts_handover=True)
    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["registration"] == "added"
    entries = hass.config_entries.async_entries(DOMAIN)
    assert [(entry.data["address"], entry.unique_id) for entry in entries] == [
        ("192.168.1.20", "d" * 64)
    ]

    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert body["registration"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_a_panel_already_added_by_hand_is_not_added_again(
    endpoint: Any, hass: HomeAssistant
) -> None:
    MockConfigEntry(
        domain=DOMAIN, data={"address": "192.168.1.20"}, unique_id="d" * 64
    ).add_to_hass(hass)
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))

    _status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert body["registration"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_a_panel_that_moved_keeps_its_one_entry_at_the_new_address(
    endpoint: Any, hass: HomeAssistant
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"address": "192.168.1.9", CONF_INSTALL_IDENTITY: True},
        unique_id="d" * 64,
    )
    entry.add_to_hass(hass)
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))

    _status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert body["registration"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.data["address"] == "192.168.1.20"


async def test_a_panel_whose_app_does_not_answer_is_reported_not_added(
    endpoint: Any, hass: HomeAssistant, panel_health: AsyncMock
) -> None:
    panel_health.side_effect = CannotConnectError
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))

    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert status == 200
    assert body == {
        "outcome": "handed_over",
        "registration": "not_panel",
        "display": None,
    }
    assert hass.config_entries.async_entries(DOMAIN) == []


_FLOWS = "/api/config/config_entries/flow"


async def _open_usb_dialog(endpoint: Any, *, press: bool = True) -> str:
    """Open Add integration > Install using USB as the dialog does, by REST."""
    menu = await (await endpoint.post(_FLOWS, json={"handler": DOMAIN})).json()
    flow_id = menu["flow_id"]
    form = await (
        await endpoint.post(f"{_FLOWS}/{flow_id}", json={"next_step_id": "install_usb"})
    ).json()
    assert form["type"] == "form"
    if press:
        opened = await (await endpoint.post(f"{_FLOWS}/{flow_id}", json={})).json()
        assert opened["type"] == "external"
    return flow_id


@pytest.mark.parametrize("added_by_hand", [False, True], ids=["new", "already_added"])
async def test_the_usb_installer_dialog_finishes_when_the_panel_is_added(
    endpoint: Any, hass: HomeAssistant, added_by_hand: bool
) -> None:
    """The first tab must not keep an untitled "visit a website" dialog.

    The dialog refetches its flow when Home Assistant reports it progressed, as
    the GET here does; a panel the install found already added ends it too.
    """
    assert await async_setup_component(hass, "config", {})
    if added_by_hand:
        MockConfigEntry(
            domain=DOMAIN, data={"address": "192.168.1.20"}, unique_id="d" * 64
        ).add_to_hass(hass)
    waiting = await _open_usb_dialog(endpoint)
    not_pressed = await _open_usb_dialog(endpoint, press=False)
    panel = _Panel(PanelSetupState(complete=True, accepts_handover=True))

    _status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert body["registration"] == ("already_configured" if added_by_hand else "added")
    finished = await (await endpoint.get(f"{_FLOWS}/{waiting}")).json()
    assert (finished["type"], finished["reason"]) == ("abort", "usb_installed")
    # The installer window has become the panel's setup page by now.
    root = Path(__file__).parents[1] / "custom_components" / DOMAIN
    english = json.loads((root / "translations" / "en.json").read_text())
    assert english == json.loads((root / "strings.json").read_text())
    assert "installer window" not in english["config"]["abort"]["usb_installed"]
    # A dialog whose installer was never opened has nothing to finish.
    untouched = await (await endpoint.get(f"{_FLOWS}/{not_pressed}")).json()
    assert (untouched["type"], untouched["step_id"]) == ("form", "install_usb")


@pytest.mark.parametrize("ignored", [False, True], ids=["new", "ignored"])
async def test_usb_dialog_finishes_when_the_pending_wizard_completes(
    endpoint: Any, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, ignored: bool
) -> None:
    """Completing the existing wizard closes the waiting USB tab too."""
    monkeypatch.setattr(
        "custom_components.panel_assistant.config_flow._SETUP_POLL_SECONDS", 0.01
    )
    assert await async_setup_component(hass, "config", {})
    if ignored:
        MockConfigEntry(
            domain=DOMAIN,
            source="ignore",
            unique_id=_HEALTH.discovery_id,
            data={},
        ).add_to_hass(hass)
    waiting = await _open_usb_dialog(endpoint)
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    _status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert body["registration"] == "pending"
    assert all(
        entry.source == "ignore" for entry in hass.config_entries.async_entries(DOMAIN)
    )
    still = await (await endpoint.get(f"{_FLOWS}/{waiting}")).json()
    assert still["type"] == "external"
    panel.state = PanelSetupState(complete=True, accepts_handover=True)
    state, hand = _patched(panel)
    finished = still
    with state, hand:
        try:
            async with asyncio.timeout(5):
                while True:
                    finished = await (await endpoint.get(f"{_FLOWS}/{waiting}")).json()
                    if finished["type"] == "abort":
                        break
                    await asyncio.sleep(0.01)
        except TimeoutError:
            pass
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert hass.config_entries.async_entries(DOMAIN)[0].source != "ignore"
    assert finished["type"] == "abort", "USB installer dialog did not finish"
    assert (finished["type"], finished["reason"]) == ("abort", "usb_installed")
    assert panel.posted == ["http://192.168.1.5:8123"]


async def test_the_usb_dialog_keeps_waiting_when_the_panel_was_not_added(
    endpoint: Any, hass: HomeAssistant, panel_health: AsyncMock
) -> None:
    """Its text would say the panel was added, so it must stay where it is."""
    assert await async_setup_component(hass, "config", {})
    waiting = await _open_usb_dialog(endpoint)
    panel_health.side_effect = CannotConnectError
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))

    _status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert body["registration"] == "not_panel"
    still = await (await endpoint.get(f"{_FLOWS}/{waiting}")).json()
    assert still["type"] == "external"


@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",  # a public host
        "192.168.1.20:9000",  # another port on a home address
        "127.0.0.1",  # this server itself
        "169.254.1.1",  # link-local
        "100.64.0.1",  # carrier-grade NAT, not a home network
        "192.0.2.1",  # documentation range Python calls private
        "panel.local",  # a name this server would resolve
        "[fd00::1]",  # IPv6, which the installer never reads
        "[a00::1]",  # IPv6 whose first bytes look like a home range
        "http://192.168.1.20/",  # a URL rather than an address
        42,
    ],
)
async def test_anything_but_a_home_network_panel_on_its_own_port_is_refused(
    endpoint: Any, address: Any
) -> None:
    """The endpoint must not become a way to make this server reach other hosts."""
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    status, body = await _post(endpoint, panel, {"address": address})
    assert status == 400
    assert body == {"error": "browser_handover_invalid_request"}
    assert panel.hosts == []


@pytest.mark.parametrize(
    "body",
    [{}, {"address": "192.168.1.20", "url": "http://x"}, ["192.168.1.20"]],
)
async def test_only_the_address_is_accepted(endpoint: Any, body: Any) -> None:
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    status, _ = await _post(endpoint, panel, body)
    assert status == 400
    assert panel.hosts == []


async def test_without_a_panel_facing_url_the_marker_still_goes(
    endpoint: Any, hass: HomeAssistant
) -> None:
    """The owner then types only the address; the setup step stays skipped."""
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    with patch(
        "custom_components.panel_assistant.ha_url.async_panel_facing_url",
        return_value=None,
    ):
        status, body = await _post(endpoint, panel, {"address": "10.20.30.7"})
    assert status == 200
    assert body["outcome"] == "handed_over_without_url"
    assert panel.posted == [None]


async def test_a_finished_panel_is_left_alone_and_says_why(endpoint: Any) -> None:
    panel = _Panel(PanelSetupState(complete=True, accepts_handover=True))
    status, body = await _post(endpoint, panel, {"address": "172.16.4.2"})
    assert status == 200
    assert body["outcome"] == "setup_complete"
    assert panel.posted == []


async def test_a_panel_that_refuses_is_reported_not_raised(endpoint: Any) -> None:
    """The installer shows the outcome in its support log and opens setup anyway."""
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    panel.post_error = CannotConnectError()
    status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["outcome"] == "handover_refused"


async def test_an_unreachable_panel_is_reported_not_raised(
    endpoint: Any, hass: HomeAssistant, panel_health: AsyncMock, caplog: Any
) -> None:
    """A panel that never answers leaves one line saying so in the log."""
    panel_health.side_effect = CannotConnectError
    panel = _Panel(CannotConnectError())
    with caplog.at_level(logging.INFO, logger=delivery.__name__):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["outcome"] == "setup_state_unreadable"
    assert body["registration"] == "not_panel"
    assert hass.config_entries.async_entries(DOMAIN) == []
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == delivery.__name__ and record.levelno == logging.INFO
    ]
    assert len(lines) == 1
    assert "192.168.1.20" in lines[0]
    assert "setup_state_unreadable" in lines[0]
    assert "not_panel" in lines[0]


async def test_a_panel_that_answers_late_gets_its_handover_while_setup_stays_pending(
    endpoint: Any, hass: HomeAssistant, caplog: Any
) -> None:
    """The installer relays the handover while the app it started is coming up.

    Its first reads are refused; the handover keeps asking, then gives the panel
    Home Assistant's address and keeps registration pending until setup is done.
    """
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True), refusals=3)
    with caplog.at_level(logging.INFO, logger=delivery.__name__):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["outcome"] == "handed_over"
    assert body["registration"] == "pending"
    assert panel.posted == ["http://192.168.1.5:8123"]
    assert not hass.config_entries.async_entries(DOMAIN)
    assert any(
        "handed_over" in record.getMessage() and "pending" in record.getMessage()
        for record in caplog.records
        if record.name == delivery.__name__ and record.levelno == logging.INFO
    )


async def test_only_an_admin_may_hand_over(
    endpoint: Any, hass_client_no_auth: Any, hass_read_only_access_token: str
) -> None:
    client = await hass_client_no_auth()
    hand_over = AsyncMock()
    with patch(f"{_CLIENT}.async_hand_over_ha_url", hand_over):
        for headers in (
            {},
            {"Authorization": f"Bearer {hass_read_only_access_token}"},
        ):
            response = await client.post(
                URL, json={"address": "192.168.1.20"}, headers=headers
            )
            assert response.status == 401
    hand_over.assert_not_awaited()


@pytest.mark.parametrize(
    ("display", "expected"),
    [
        (
            {
                "recommended": {"density": 216, "font_scale": 1.0},
                "privileged_sizing": False,
            },
            {"density": 216, "font_scale": 1.0},
        ),
        (
            {
                "recommended": {"density": 216, "font_scale": None},
                "privileged_sizing": False,
            },
            {"density": 216, "font_scale": None},
        ),
        # A panel that sizes itself keeps its own route.
        (
            {
                "recommended": {"density": 216, "font_scale": 1.0},
                "privileged_sizing": True,
            },
            None,
        ),
        # An older app reports neither, and gets nothing.
        ({"physical_pixels": {"width": 720, "height": 1440}}, None),
        (
            {
                "recommended": {"density": None, "font_scale": None},
                "privileged_sizing": False,
            },
            None,
        ),
        (
            {
                "recommended": {"density": 9000, "font_scale": 1.0},
                "privileged_sizing": False,
            },
            None,
        ),
        (CannotConnectError(), None),
    ],
)
async def test_the_handover_tells_the_installer_what_display_size_to_apply(
    endpoint: Any, display: Any, expected: Any
) -> None:
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    read = (
        AsyncMock(side_effect=display)
        if isinstance(display, Exception)
        else AsyncMock(return_value=display)
    )

    with patch(f"{_CLIENT}.async_get_display", read):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert status == 200
    assert body["display"] == expected


@pytest.mark.parametrize("with_card", [False, True])
async def test_usb_registration_replaces_an_ignored_discovery(
    hass, endpoint, with_card
):
    """An explicit USB install supersedes Ignore only when registration finishes."""
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    from .config_flow_helpers import _zeroconf_info

    if with_card:
        card = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_ZEROCONF},
            data=_zeroconf_info(discovery_id=_HEALTH.discovery_id, host="192.168.1.20"),
        )
        assert card["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_IGNORE},
        data={"unique_id": _HEALTH.discovery_id, "title": "Ignored panel"},
    )
    ignored = result["result"]
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    with patch(
        "custom_components.panel_assistant.browser_delivery.async_read_recommended_sizing",
        AsyncMock(return_value=None),
    ):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert status == 200
    assert body["registration"] == "pending"
    assert hass.config_entries.async_entries(DOMAIN) == [ignored]
    panel.state = PanelSetupState(complete=True, accepts_handover=True)
    with patch(
        "custom_components.panel_assistant.browser_delivery.async_read_recommended_sizing",
        AsyncMock(return_value=None),
    ):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert body["registration"] == "added"
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].source != config_entries.SOURCE_IGNORE
    assert entries[0].unique_id == _HEALTH.discovery_id
    assert hass.config_entries.async_get_entry(ignored.entry_id) is None
    with patch(
        "custom_components.panel_assistant.browser_delivery.async_read_recommended_sizing",
        AsyncMock(return_value=None),
    ):
        _, again = await _post(endpoint, panel, {"address": "192.168.1.20"})
    assert again["registration"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == entries


async def test_the_handover_leaves_display_size_alone_once_setup_is_complete(
    endpoint: Any,
) -> None:
    """A repeat USB install must not undo an owner's later display change."""
    panel = _Panel(PanelSetupState(complete=True, accepts_handover=True))
    recommends = AsyncMock(
        return_value={
            "recommended": {"density": 200, "font_scale": 0.9},
            "privileged_sizing": False,
        }
    )

    with patch(f"{_CLIENT}.async_get_display", recommends):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert status == 200
    assert body["outcome"] == "setup_complete"
    assert body["display"] is None


async def test_a_slow_entry_setup_never_holds_the_handover_past_its_deadline(
    endpoint: Any,
    hass: HomeAssistant,
    caplog: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The admin's window gives up on the request, and the display size with it.

    Adding the panel waits for its entry to set up, which can take longer than
    the window waits. The handover answers in time with the display size, says
    the panel is still being added, and the panel is added all the same.
    """
    monkeypatch.setattr(delivery, "_HANDOVER_TIMEOUT", 0.5)
    setup_done = asyncio.Event()
    # Setup finishes only when the test says so, after the handover has answered.
    release = asyncio.Event()

    async def _slow_setup(*_args: Any) -> bool:
        await release.wait()
        setup_done.set()
        return True

    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True), refusals=2)
    hand_over = panel.hand_over

    async def _complete_setup(client: HaPaneldClient, ha_url: str | None) -> None:
        await hand_over(client, ha_url)
        # The owner finishes the wizard before registration rechecks readiness.
        panel.state = replace(panel.state, complete=True)

    panel.hand_over = _complete_setup
    recommends = AsyncMock(
        return_value={
            "recommended": {"density": 216, "font_scale": 1.0},
            "privileged_sizing": False,
        }
    )
    with (
        caplog.at_level(logging.INFO, logger=delivery.__name__),
        patch("custom_components.panel_assistant.async_setup_entry", _slow_setup),
        patch(f"{_CLIENT}.async_get_display", recommends),
    ):
        # Only a handover that waits for the setup reaches this bound.
        try:
            async with asyncio.timeout(10) as bound:
                status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})
        except TimeoutError:
            if not bound.expired():
                raise
            pytest.fail("the handover waited for the entry setup past its deadline")
        assert status == 200
        assert not setup_done.is_set()
        assert body == {
            "outcome": "handed_over",
            "registration": "in_progress",
            "display": {"density": 216, "font_scale": 1.0},
        }
        release.set()
        await asyncio.wait_for(setup_done.wait(), 5)
        await hass.async_block_till_done()

    assert [e.data["address"] for e in hass.config_entries.async_entries(DOMAIN)] == [
        "192.168.1.20"
    ]
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == delivery.__name__ and record.levelno == logging.INFO
    ]
    assert len(lines) == 2
    assert "registration: in_progress" in lines[0]
    assert "finished: added" in lines[1]


@pytest.mark.parametrize("known_by", ["entry", "discovery"])
async def test_handover_accepts_only_the_specific_panels_known_custom_port(
    endpoint: Any, hass: HomeAssistant, known_by: str
) -> None:
    """A custom port belongs to its held panel address, never another LAN host."""
    address = "192.168.1.20:9999"
    if known_by == "entry":
        MockConfigEntry(
            domain=DOMAIN, data={"address": address}, unique_id=_HEALTH.discovery_id
        ).add_to_hass(hass)
    else:
        from homeassistant.config_entries import SOURCE_ZEROCONF
        from homeassistant.data_entry_flow import FlowResultType

        from .config_flow_helpers import _zeroconf_info

        card = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=_zeroconf_info(
                host="192.168.1.20", port=9999, discovery_id=_HEALTH.discovery_id
            ),
        )
        assert card["type"] is FlowResultType.FORM
        # A card's editable add-panel form updates its presentation address
        # before the new endpoint has answered; that text grants no access.
        progress = hass.config_entries.flow.async_get(card["flow_id"])
        progress["context"]["title_placeholders"]["address"] = "192.168.1.21:9999"
    panel = _Panel(PanelSetupState(complete=False, accepts_handover=True))
    for refused in ("192.168.1.21:9999", "192.168.1.20:9998"):
        status, _ = await _post(endpoint, panel, {"address": refused})
        assert status == 400
    assert panel.hosts == []
    with patch(f"{_CLIENT}.async_get_display", AsyncMock(return_value={})):
        status, body = await _post(endpoint, panel, {"address": address})
    assert status == 200
    assert body["outcome"] == "handed_over"
    # New-panel registration rechecks setup readiness; every read must stay on
    # the endpoint whose custom port this panel actually advertised.
    assert panel.hosts and set(panel.hosts) == {address}


@pytest.mark.parametrize(
    "setup", ["unreadable", "complete", "incomplete", "refused", "unsupported"]
)
async def test_usb_adoption_offers_sizing_only_for_observed_incomplete_setup(
    endpoint: Any, panel_health: AsyncMock, setup: str
) -> None:
    """An answering display cannot turn unknown setup into sizing permission."""
    panel = _Panel(
        CannotConnectError()
        if setup == "unreadable"
        else PanelSetupState(
            complete=setup == "complete", accepts_handover=setup != "unsupported"
        )
    )
    if setup == "refused":
        panel.post_error = CannotConnectError()
    recommendation = {"density": 216, "font_scale": 1.0}
    with patch(
        f"{_CLIENT}.async_get_display",
        AsyncMock(
            return_value={"recommended": recommendation, "privileged_sizing": False}
        ),
    ):
        status, body = await _post(endpoint, panel, {"address": "192.168.1.20"})

    assert status == 200
    assert panel.hosts
    assert panel_health.await_count >= 1
    assert body["display"] == (
        None if setup in {"unreadable", "complete"} else recommendation
    )
    assert (
        body["outcome"]
        == {
            "unreadable": "setup_state_unreadable",
            "complete": "setup_complete",
            "incomplete": "handed_over",
            "refused": "handover_refused",
            "unsupported": "handover_unsupported",
        }[setup]
    )
    assert panel.posted == (
        ["http://192.168.1.5:8123"] if setup == "incomplete" else []
    )
