"""What Submit leaves the owner with when a panel's answers are unusual.

Each case scripts one panel's answers and presses Submit on the Repair.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import issue_registry as ir

from custom_components.panel_assistant import device_setup, install_jobs
from custom_components.panel_assistant.client import (
    CannotConnectError,
    HaPaneldClient,
    normalize_address,
)
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP, DOMAIN
from custom_components.panel_assistant.coordinator import (
    HaPaneldDataUpdateCoordinator,
)
from custom_components.panel_assistant.install_receipt import InstallJobConflictError
from custom_components.panel_assistant.status import PanelStatus

from .test_deferred_admin import PACKAGE, panel  # noqa: F401
from .test_device_setup_network_fallback import _open_setup_repair
from .test_device_setup_repair import _prepare_repair
from .test_device_setup_replays import (
    _submit,
    no_wait_between_tries,  # noqa: F401
)
from .test_device_setup_trigger import _issue, _owed

OWN_HOME = f"{PACKAGE}/.DashboardActivity"
VENDOR_HOME = "com.vendor.launcher/.Home"
CHOOSER_HOME = "android/com.android.internal.app.ResolverActivity"


async def _ready(panel: Any, home: str = OWN_HOME, pending: bool = False) -> Any:  # noqa: F811
    """The open Repair of a panel whose HOME and HOME request are as given."""
    await _prepare_repair(panel)
    (panel.directory / "home").write_text(f"{home}\n")
    panel.state.health = replace(panel.state.health, home_pending=pending)
    return await _open_setup_repair(panel.hass, panel.entry)


def _assert_refused(panel: Any, result: Any, error: str, reason: str) -> None:  # noqa: F811
    assert result["type"] == "form"
    assert result["errors"] == {"base": error}
    assert _owed(panel.entry)
    assert _issue(panel.hass, panel.entry) is not None
    assert reason in device_setup.recent_tries(panel.entry.entry_id)[-1]["reason"]


def _assert_done(panel: Any, result: Any) -> None:  # noqa: F811
    assert result["type"] == "create_entry"
    assert not _owed(panel.entry)
    assert _issue(panel.hass, panel.entry) is None


def _notice(panel: Any) -> Any:  # noqa: F811
    return ir.async_get(panel.hass).async_get_issue(
        DOMAIN, device_setup.home_screen_kept_issue_id(panel.entry.entry_id)
    )


async def _kept(panel: Any) -> None:  # noqa: F811
    """Finish setup on a panel whose Android keeps its own launcher."""
    flow = await _ready(panel, VENDOR_HOME, pending=True)
    (panel.directory / "refuse.home").touch()
    _assert_done(panel, await _submit(flow))
    assert _notice(panel) is not None


@pytest.mark.parametrize("app", ["says-refused", "older"])
async def test_setup_ends_when_the_app_says_android_refused_its_own_claim(
    panel: Any,  # noqa: F811
    app: str,
) -> None:
    """A rooted app claims HOME itself; an older one cannot say what happened."""
    flow = await _ready(panel, VENDOR_HOME, pending=True)
    answer = "native.refused" if app == "says-refused" else "incomplete.setup"
    (panel.directory / answer).touch()

    result = await _submit(flow)

    assert (panel.directory / "home").read_text().strip() == VENDOR_HOME
    if app == "older":
        _assert_refused(panel, result, "panel_home_pending", "home screen")
        assert _notice(panel) is None
        return
    _assert_done(panel, result)
    assert _notice(panel) is not None


async def test_choosing_the_app_ends_setup_beside_another_dashboard(
    panel: Any,  # noqa: F811
) -> None:
    """The app shows another dashboard and has no earlier launcher recorded."""
    flow = await _ready(panel, CHOOSER_HOME, pending=True)
    (panel.directory / "incomplete.setup").touch()
    _assert_refused(panel, await _submit(flow), "panel_home_pending", "home screen")

    # The owner chooses the app; it answers that the request is over.
    (panel.directory / "home").write_text(f"{OWN_HOME}\n")
    (panel.directory / "incomplete.setup").unlink()
    (panel.directory / "home.policy").write_text(
        'Broadcast completed: result=2, data="panel-assistant-home-retained"\n'
    )
    _assert_done(panel, await _submit(flow))
    assert _notice(panel) is None
    assert (panel.directory / "home").read_text().strip() == OWN_HOME


async def _choosing(panel: Any, offered: str) -> Any:  # noqa: F811
    """The open Repair of a panel whose Android asks which home screen to use."""
    flow = await _ready(panel, CHOOSER_HOME, pending=True)
    fixture = Path(__file__).parent / "fixtures" / "portal_home_chooser.xml"
    (panel.directory / "refuse.home").touch()
    (panel.directory / "chooser.xml").write_text(
        fixture.read_text().replace(
            "Use Panel Assistant as Home", f"Use {offered} as Home"
        )
    )
    (panel.directory / "chooser.tap").write_text("817 623\n")
    (panel.directory / "chooser.home").write_text(f"{OWN_HOME}\n")
    return flow


def _inputs(panel: Any) -> list[str]:  # noqa: F811
    calls = (panel.directory / "calls").read_text().splitlines()
    return [line for line in calls if line.startswith("input ")]


async def test_a_chooser_that_shows_the_dashboards_own_name_is_answered(
    panel: Any,  # noqa: F811
) -> None:
    """Android 8.1 names the activity in the title, not the app."""
    flow = await _choosing(panel, "Home Assistant Dashboard")

    _assert_done(panel, await _submit(flow))

    assert _inputs(panel) == ["input keyevent 3", "input tap 817 623"]
    assert (panel.directory / "home").read_text().strip() == OWN_HOME


@pytest.mark.parametrize("app", ["ready", "declines-the-first-try"])
async def test_later_tries_leave_the_chooser_to_the_owner(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    app: str,
) -> None:
    """Submit and a pass each press Home once; the owner then chooses the app."""
    flow = await _choosing(panel, "Portal Launcher")
    pressed = ["input keyevent 3", "input keyevent 4"]
    _assert_refused(panel, await _submit(flow), "panel_home_pending", "home screen")
    assert _inputs(panel) == pressed

    declined = panel.directory / "incomplete.setup"
    if app == "declines-the-first-try":
        declined.touch()
    before = panel.state.connections

    async def health(client: Any) -> Any:
        if panel.state.connections > before:
            declined.unlink(missing_ok=True)
        if (panel.directory / "home_ack").exists():
            return replace(panel.state.health, home_pending=False)
        return panel.state.health

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    device_setup.async_request(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await panel.hass.async_block_till_done(wait_background_tasks=True)

    assert panel.state.connections - before == device_setup.SETUP_ATTEMPTS
    assert _inputs(panel) == pressed * 2
    assert _owed(panel.entry)

    (panel.directory / "home").write_text(f"{OWN_HOME}\n")
    _assert_done(
        panel, await _submit(await _open_setup_repair(panel.hass, panel.entry))
    )
    assert _inputs(panel) == pressed * 2


@pytest.mark.parametrize("first_try", ["withdrawn", "unreadable"])
async def test_a_first_try_that_ends_after_home_is_not_asked_again(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    first_try: str,
) -> None:
    """Home was pressed although the answer says no claim, or cannot be read."""
    offered = "Panel Assistant" if first_try == "withdrawn" else "Portal Launcher"
    await _choosing(panel, offered)
    unreadable = panel.directory / "unreadable.WRITE_SETTINGS"
    if first_try == "withdrawn":
        (panel.directory / "withdraw.once").touch()
    else:
        unreadable.write_text("two\nlines\n")

    async def health(client: Any) -> Any:
        if panel.state.connections:
            unreadable.unlink(missing_ok=True)
        return panel.state.health

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)
    # The poll has told Home Assistant about the request before the pass starts.
    await panel.coordinator.async_refresh()
    device_setup.async_request(panel.hass, panel.entry, device_setup.OWED_UPDATE)
    await panel.hass.async_block_till_done(wait_background_tasks=True)

    assert panel.state.connections == device_setup.SETUP_ATTEMPTS
    assert not (panel.directory / "withdraw.once").exists()
    assert not unreadable.exists()
    assert _inputs(panel) == ["input keyevent 3", "input keyevent 4"]
    assert _owed(panel.entry)


@pytest.mark.parametrize(
    "wizard",
    [
        "com.google.android.setupwizard/.SetupWizardActivity",
        "com.android.provision/.DefaultActivity",
    ],
)
@pytest.mark.parametrize("claim", ["refused", "app-says-refused"])
async def test_androids_own_setup_is_not_a_home_screen_it_keeps(
    panel: Any,  # noqa: F811
    wizard: str,
    claim: str,
) -> None:
    flow = await _ready(panel, wizard, pending=True)
    refusal = panel.directory / (
        "refuse.home" if claim == "refused" else "native.refused"
    )
    refusal.touch()
    _assert_refused(
        panel, await _submit(flow), "panel_setup_incomplete", "Android's own setup"
    )
    assert _notice(panel) is None

    # Somebody finishes it, and Android accepts the claim.
    refusal.unlink()
    _assert_done(panel, await _submit(flow))
    assert _notice(panel) is None
    assert (panel.directory / "home").read_text().strip() == OWN_HOME


async def test_the_kept_home_notice_ends_once_the_panel_app_is_home(
    panel: Any,  # noqa: F811
) -> None:
    await _kept(panel)
    (panel.directory / "home").write_text(f"{OWN_HOME}\n")
    panel.state.health = replace(panel.state.health, home_pending=False)

    await panel.coordinator.async_refresh()

    assert _notice(panel) is None
    assert "home_screen" not in panel.entry.data[CONF_DEVICE_SETUP]


@pytest.mark.parametrize("answer", ["still-asks", "says-nothing"])
async def test_the_kept_home_notice_stays_until_the_panel_says_so(
    panel: Any,  # noqa: F811
    answer: str,
) -> None:
    await _kept(panel)
    if answer == "says-nothing":
        panel.state.health = replace(
            panel.state.health, home_pending=False, home_pending_known=False
        )
    await panel.coordinator.async_refresh()

    assert _notice(panel) is not None
    assert "home_screen" in panel.entry.data[CONF_DEVICE_SETUP]


async def test_a_panel_silent_since_the_restart_leaves_the_notice_alone(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _kept(panel)
    monkeypatch.setattr(
        HaPaneldClient, "async_get_health", AsyncMock(side_effect=CannotConnectError)
    )
    restarted = HaPaneldDataUpdateCoordinator(
        panel.hass, panel.coordinator.client, panel.entry.entry_id
    )

    await restarted.async_refresh()

    assert restarted.data is None
    assert _notice(panel) is not None


async def test_an_unfinished_install_under_another_address_says_to_wait(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = await _ready(panel)
    manager = await install_jobs.async_get_install_job_manager(panel.hass)
    find = manager.async_find_active

    async def conflict(*args: Any) -> Any:
        raise InstallJobConflictError

    monkeypatch.setattr(manager, "async_find_active", conflict)
    _assert_refused(
        panel, await _submit(flow), "panel_installing", "InstallJobConflictError"
    )
    assert panel.state.connections == 0

    monkeypatch.setattr(manager, "async_find_active", find)
    _assert_done(panel, await _submit(flow))


async def test_a_status_lost_at_the_end_does_not_ask_for_an_unneeded_admin(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = await _ready(panel)

    async def status(client: Any, **kwargs: Any) -> Any:
        if panel.state.closes:
            raise CannotConnectError
        return PanelStatus(0, 0, device_admin_required=False)

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)

    _assert_done(panel, await _submit(flow))
    assert not (panel.directory / "admin").exists()


async def test_a_status_that_now_asks_for_admin_is_not_ignored(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = await _ready(panel)

    async def status(client: Any, **kwargs: Any) -> Any:
        return PanelStatus(0, 0, device_admin_required=bool(panel.state.closes))

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)

    _assert_refused(
        panel, await _submit(flow), "panel_admin_unconfirmed", "requires device admin"
    )


@pytest.mark.parametrize("verifier", ["1", "0", None])
async def test_a_portal_setup_that_is_not_in_place_stays_with_the_owner(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    verifier: str | None,
) -> None:
    """The app reads it back; one that reports no verifier always says required."""
    flow = await _ready(panel)

    async def status(client: Any, **kwargs: Any) -> Any:
        # What counts is the reading after the pass, which switches it off.
        reading = "1" if verifier == "0" and not panel.state.closes else verifier
        return PanelStatus(
            0,
            0,
            device_admin_active=True,
            device_admin_required=True,
            device_codename="omni",
            package_verifier_enable=reading,
            vendor_setup_required=reading != "0",
        )

    monkeypatch.setattr(HaPaneldClient, "async_get_status", status)

    result = await _submit(flow)

    if verifier == "1":
        _assert_refused(
            panel,
            result,
            "panel_portal_setup_incomplete",
            "package_verifier_enable=1",
        )
    else:
        _assert_done(panel, result)


@pytest.mark.parametrize("claim", ["declined", "unreadable"])
async def test_the_vendor_step_runs_when_the_owner_already_chose_the_app(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    claim: str,
) -> None:
    """The panel's request ends during the pass, so its claim does nothing."""
    flow = await _ready(panel, pending=True)
    if claim == "declined":
        (panel.directory / "incomplete.setup").touch()
    else:
        (panel.directory / "unreadable.WRITE_SETTINGS").write_text("two\nlines\n")

    async def health(client: Any) -> Any:
        if panel.state.connections:
            return replace(panel.state.health, home_pending=False)
        return panel.state.health

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)

    _assert_done(panel, await _submit(flow))
    assert panel.state.vendor_passes == 1


async def test_the_vendor_step_is_not_repeated_after_a_claim(
    panel: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hardware with vendor steps gets them from the claim itself."""
    flow = await _ready(panel, VENDOR_HOME, pending=True)
    (panel.directory / "prop.ro.product.device").write_text("omni\n")

    async def health(client: Any) -> Any:
        if panel.state.connections:
            return replace(panel.state.health, home_pending=False)
        return panel.state.health

    monkeypatch.setattr(HaPaneldClient, "async_get_health", health)

    _assert_done(panel, await _submit(flow))
    assert panel.state.vendor_passes == 1


@pytest.mark.parametrize("address", ["100.100.1.23", "[2001:db8::5]:8888"])
async def test_an_address_setup_may_not_use_is_named_as_the_problem(
    panel: Any,  # noqa: F811
    address: str,
) -> None:
    flow = await _ready(panel)
    moved = normalize_address(address)
    panel.hass.config_entries.async_update_entry(
        panel.entry, data={**panel.entry.data, CONF_ADDRESS: moved.stored_value}
    )
    panel.coordinator.client._address = moved

    _assert_refused(panel, await _submit(flow), "unsafe_install_target", "unsafe")
    assert panel.state.connections == 0
