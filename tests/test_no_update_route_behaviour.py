"""The repair must follow the route, not a remembered answer about it.

These three were proved by review rather than by the unit tests that shipped
with the first attempt. Each one is the difference between a repair that works
and a repair that is merely present: the first is the whole feature, and the
other two leave a panel accused of something that is no longer true.
"""

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant import update_route
from custom_components.panel_assistant.adb_credentials import AdbCredentialMissingError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.provisioning import (
    InstallTargetProbe,
    InstallTargetState,
)
from custom_components.panel_assistant.repairs_failure import panel_failure_issue_id
from custom_components.panel_assistant.repairs_update_route import (
    no_update_route_issue_id,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import (
    PanelSession,
    async_get_sessions,
)
from custom_components.panel_assistant.update_route import ROUTE_UNAVAILABLE_ATTRIBUTE
from tests.test_repair_links import assert_repair_links
from tests.test_update_adb_route import route as route


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id="entry-id", data={}, title="Study display"
    )
    entry.add_to_hass(hass)
    return entry


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, no_update_route_issue_id(entry.entry_id)
    )


def _up_to_date(route):
    route.entity._installed_code = 772
    route.entity.coordinator.data = replace(
        route.entity.coordinator.data,
        health=replace(route.entity.coordinator.data.health, version_code=772),
    )


async def test_a_lost_route_is_noticed_although_nothing_else_changed(
    route, hass: HomeAssistant
) -> None:
    """Losing ADB moves nothing the route key is made of, so the key cannot gate it.

    A panel loses its authorized route when something is done on the panel -- a
    firmware update, a reset turning developer options off. Its identity, build,
    address and artifact are all unchanged, so a check that trusts the previous
    answer for an unchanged key never looks again, and the repair never appears.
    """
    entry = _entry(hass)
    await route.entity._async_refresh_route()
    assert route.entity._has_install_route()

    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_key == "no_update_route"
    assert issue.translation_placeholders == {
        "panel": "Study display",
        "recovery_url": issue.learn_more_url,
        "learn_more_url": issue.learn_more_url,
    }
    assert_repair_links(issue)
    assert issue.severity is ir.IssueSeverity.WARNING
    # Raw details remain available to support without being interpolated into
    # the user's translated Repair.
    assert route.entity.extra_state_attributes["update_unavailable_reason"]


async def test_a_panel_that_can_install_for_itself_again_is_let_off(
    route, hass: HomeAssistant
) -> None:
    """Regaining the privileged route returns early, and must still withdraw."""
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    await route.entity._async_refresh_route()
    assert _issue(hass, entry) is not None

    route.entity.coordinator.data = replace(
        route.entity.coordinator.data,
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="api"
        ),
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert route.entity._has_install_route()
    assert _issue(hass, entry) is None


async def test_a_rootless_panel_that_installs_its_own_update_has_a_route(
    route, hass: HomeAssistant
) -> None:
    """No network ADB, but the app reports it can install its own update.

    A rootless panel holding the install-packages app-op reports "api", so the
    staged upload is its route and no Repair is raised although ADB never
    answers.
    """
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNREACHABLE
    )
    route.entity.coordinator.data = replace(
        route.entity.coordinator.data,
        status=PanelStatus(
            warning_count=0, capability_count=0, install_capability="api"
        ),
    )

    await route.entity._async_refresh_route()

    assert route.entity._has_install_route()
    assert _issue(hass, entry) is None


async def test_removing_the_panel_takes_its_repair_with_it(
    route, hass: HomeAssistant
) -> None:
    """The issue is persistent, so nothing else would ever clear it."""
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    await route.entity._async_refresh_route()
    assert _issue(hass, entry) is not None

    assert await hass.config_entries.async_remove(entry.entry_id)

    assert _issue(hass, entry) is None


async def test_an_unreachable_panel_is_not_accused_of_losing_its_route(
    route, hass: HomeAssistant
) -> None:
    """A failed poll answers "no route" without ever reaching the panel.

    Ordinary network loss and a panel restart both land here, so reconciling on
    that answer would raise a repair saying authorization is unusable every time
    the link blipped. Silence is not evidence.
    """
    entry = _entry(hass)
    await route.entity._async_refresh_route()
    assert route.entity._has_install_route()

    route.entity.coordinator.reachable = False
    route.entity._handle_coordinator_update()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _issue(hass, entry) is None


def _managing_session(route) -> PanelSession:
    """A live session that carries management, as a connected 1.0 app's does."""
    health = route.entity.coordinator.data.health
    return PanelSession(
        entry_id=route.entry.entry_id,
        did="a" * 64,
        token="session-a",
        connection=SimpleNamespace(subscriptions={}, send_message=MagicMock()),
        subscription_id=1,
        user_id="owner",
        app_version=health.version,
        app_version_code=health.version_code,
        contract_digest="c" * 64,
        capabilities=frozenset({"management"}),
        descriptors={},
        opened_at=dt_util.utcnow(),
    )


_ADDRESS, _SESSION = "address", "session"


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param([(_ADDRESS, None), (_ADDRESS, "api")], id="address"),
        pytest.param([(_SESSION, None), (_SESSION, "api")], id="session"),
        pytest.param(
            [(_ADDRESS, None), (_ADDRESS, "none"), (_ADDRESS, "api")],
            id="address-lost-then-api",
        ),
        pytest.param(
            [(_ADDRESS, None), (_ADDRESS, "none"), (_SESSION, "api")],
            id="lost-then-api-once-a-session-manages",
        ),
        pytest.param(
            [(_ADDRESS, None), (_ADDRESS, "none"), (_ADDRESS, None), (_ADDRESS, "api")],
            id="address-lost-then-unread",
        ),
        pytest.param(
            [(_SESSION, None), (_SESSION, "none"), (_SESSION, None), (_SESSION, "api")],
            id="session-none-then-unread",
        ),
        pytest.param(
            [(_ADDRESS, None), (_ADDRESS, "none"), (_SESSION, None), (_SESSION, "api")],
            id="lost-then-unread-once-a-session-manages",
        ),
        pytest.param(
            [
                (_ADDRESS, None),
                (_ADDRESS, "none"),
                (_SESSION, None),
                (_ADDRESS, None),
                (_ADDRESS, "api"),
            ],
            id="lost-then-unread-after-the-session-ends",
        ),
        pytest.param(
            [
                (_ADDRESS, None),
                (_ADDRESS, "none"),
                (_ADDRESS, "unread, check raises"),
                (_ADDRESS, "api"),
            ],
            id="lost-then-unread-and-the-check-raises",
        ),
    ],
)
async def test_an_unread_status_neither_offers_nor_accuses_until_a_poll_reads_it(
    route, hass: HomeAssistant, steps: list[tuple[str, str | None]]
) -> None:
    """Every app this integration admits reports its install capability.

    A poll that could not read the status leaves the route unknown: no update
    is offered that the install would refuse, no Repair accuses the panel and
    no reason is shown. The next poll that reads the status settles all three.
    A route already found lost keeps its Repair through an unread poll, but
    not its reason, whatever carries the panel and however the check ends,
    and both go once the panel can install for itself again.
    """
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    route.client.async_discard_apk = AsyncMock()
    sessions = async_get_sessions(hass)
    session = _managing_session(route)
    readable = route.entity.coordinator.data
    failure_issue = panel_failure_issue_id(f"update:{entry.entry_id}")

    async def poll(carrier: str, read: str | None) -> str | None:
        if carrier == _SESSION and sessions.get(entry.entry_id) is None:
            sessions.open(session)
        elif carrier == _ADDRESS and sessions.get(entry.entry_id) is not None:
            sessions.close(session, "connection_lost")
        capability = read if read in ("api", "none") else None
        route.entity.coordinator.data = replace(
            readable,
            status=None
            if capability is None
            else PanelStatus(
                warning_count=0, capability_count=0, install_capability=capability
            ),
            status_error="unavailable" if capability is None else None,
        )
        with patch.object(
            route.entity._offer.feed,
            "async_verify_build",
            AsyncMock(side_effect=HomeAssistantError("check failed"))
            if read == "unread, check raises"
            else route.entity._offer.feed.async_verify_build,
        ):
            route.entity._handle_coordinator_update()
            await hass.async_block_till_done(wait_background_tasks=True)
        return capability

    await poll(*steps[0])

    assert route.entity.latest_version == route.entity.installed_version
    assert ROUTE_UNAVAILABLE_ATTRIBUTE not in route.entity.extra_state_attributes
    with pytest.raises(HomeAssistantError) as refused:
        await route.entity.async_install(None, False)
    assert refused.value.translation_key == "update_unavailable"
    route.client.async_stage_apk.assert_not_awaited()
    route.adb_install.assert_not_awaited()
    route.probe_target.assert_not_awaited()
    assert ir.async_get(hass).async_get_issue(DOMAIN, failure_issue) is None
    assert _issue(hass, entry) is None

    repaired = False
    for carrier, read in steps[1:]:
        capability = await poll(carrier, read)
        # Only a panel that cannot install for itself, with no session to
        # carry the update and no authorized ADB, has lost its route. Over a
        # session ADB is proved when an update needs it, as before.
        lost = capability == "none" and carrier == _ADDRESS
        if capability is not None:
            repaired = lost
        assert route.entity.latest_version == (
            route.entity.installed_version
            if lost or capability is None
            else "0.9.7-rc4 build 772"
        )
        assert (
            ROUTE_UNAVAILABLE_ATTRIBUTE in route.entity.extra_state_attributes
        ) is lost
        assert (_issue(hass, entry) is not None) is repaired
        assert ir.async_get(hass).async_get_issue(DOMAIN, failure_issue) is None


@pytest.mark.parametrize(
    ("state", "probes"),
    [
        pytest.param(InstallTargetState.INSTALLED, 1, id="authorized-adb-found"),
        pytest.param(InstallTargetState.ADB_UNAUTHORIZED, 2, id="passive-refusal"),
    ],
)
async def test_a_status_read_only_while_the_check_ran_settles_nothing(
    route, hass: HomeAssistant, state: InstallTargetState, probes: int
) -> None:
    """A check that saw a status read is answered by the status it ends under.

    When the status is unread again by then, the check neither offers an update
    the install would refuse nor accuses the panel.
    """
    entry = _entry(hass)
    readable = route.entity.coordinator.data
    unread = replace(readable, status=None, status_error="unavailable")
    route.entity.coordinator.data = unread
    calls = 0

    async def read_while_checking(_build) -> None:
        route.entity.coordinator.data = readable

    async def probe(*_args) -> InstallTargetProbe:
        nonlocal calls
        calls += 1
        if calls == probes:
            route.entity.coordinator.data = unread
        if state is InstallTargetState.INSTALLED:
            return route.probe
        return InstallTargetProbe(state=state)

    route.probe_target.side_effect = probe
    with patch.object(
        route.entity._offer.feed,
        "async_verify_build",
        AsyncMock(side_effect=read_while_checking),
    ):
        await route.entity._async_refresh_route()

    assert calls == probes
    assert route.entity.latest_version == route.entity.installed_version
    assert ROUTE_UNAVAILABLE_ATTRIBUTE not in route.entity.extra_state_attributes
    assert _issue(hass, entry) is None


async def test_an_established_repair_outlives_an_offline_spell(
    route, hass: HomeAssistant
) -> None:
    """The panel really has no route; going quiet must not retract that."""
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    await route.entity._async_refresh_route()
    assert _issue(hass, entry) is not None

    route.entity.coordinator.reachable = False
    route.entity._handle_coordinator_update()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _issue(hass, entry) is not None


@pytest.mark.parametrize("has_offer", [False, True])
async def test_recovered_adb_clears_repair_without_a_pending_update(
    route, hass, has_offer, freezer
):
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, entry) is not None

    freezer.tick(timedelta(minutes=10, seconds=1))
    route.probe_target.return_value = route.probe
    if not has_offer:
        _up_to_date(route)
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, entry) is None
    if not has_offer:
        assert route.entity.latest_version == route.entity.installed_version


async def test_healthy_adb_without_offer_does_not_raise_repair(route, hass):
    entry = _entry(hass)
    _up_to_date(route)
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, entry) is None
    route.probe_target.assert_awaited()
    assert route.entity.latest_version == route.entity.installed_version


async def test_adb_loss_is_reported_without_a_pending_update(route, hass):
    entry = _entry(hass)
    _up_to_date(route)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, entry) is not None


async def test_build_verification_failure_is_not_route_loss(route, hass):
    entry = _entry(hass)
    route.entity._offer.feed.async_verify_build = AsyncMock(
        side_effect=RuntimeError("feed unavailable")
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    route.probe_target.assert_awaited()
    assert _issue(hass, entry) is None


@pytest.mark.parametrize("existing_issue", [False, True])
async def test_wrong_http_identity_preserves_route_issue_state(
    route, hass, existing_issue
):
    entry = _entry(hass)
    if existing_issue:
        route.probe_target.return_value = InstallTargetProbe(
            state=InstallTargetState.ADB_UNAUTHORIZED
        )
        await route.entity._async_refresh_route()
        assert _issue(hass, entry) is not None
    route.probe_target.return_value = route.probe
    route.pinned_health.return_value = replace(
        route.entity.coordinator.data.health, panel_id="another-panel"
    )
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (_issue(hass, entry) is not None) == existing_issue


async def test_open_adb_without_offer_does_not_create_credentials(
    route, hass, monkeypatch
):
    entry = _entry(hass)
    _up_to_date(route)
    route.get_credential.side_effect = AdbCredentialMissingError()
    create_key = AsyncMock(
        side_effect=AssertionError("passive observation must not create credentials")
    )
    monkeypatch.setattr(update_route, "async_get_adb_credential", create_key)
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    route.probe_target.assert_awaited_once_with(route.pinned.pinned)
    create_key.assert_not_awaited()
    assert _issue(hass, entry) is None
    assert route.entity.latest_version == route.entity.installed_version


async def test_package_changed_during_probe_cannot_clear_repair(route, hass):
    entry = _entry(hass)
    route.probe_target.return_value = InstallTargetProbe(
        state=InstallTargetState.ADB_UNAUTHORIZED
    )
    await route.entity._async_refresh_route()
    assert _issue(hass, entry) is not None
    _up_to_date(route)
    route.probe_target.return_value = route.probe

    async def package_changed(*_args):
        route.entity.coordinator.data = replace(
            route.entity.coordinator.data,
            health=replace(route.entity.coordinator.data.health, package="another.app"),
        )
        return route.pinned

    route.revalidate.side_effect = package_changed
    await route.entity._async_refresh_route()
    assert _issue(hass, entry) is not None


@pytest.mark.parametrize("existing_issue", [False, True])
@pytest.mark.parametrize(
    "state", [InstallTargetState.RETAINED_OR_AMBIGUOUS, InstallTargetState.INSTALLED]
)
async def test_unreadable_adb_app_facts_preserve_issue(
    route, hass, existing_issue, state
):
    entry = _entry(hass)
    if existing_issue:
        route.probe_target.return_value = InstallTargetProbe(
            state=InstallTargetState.ADB_UNAUTHORIZED
        )
        await route.entity._async_refresh_route()
        assert _issue(hass, entry) is not None
    _up_to_date(route)
    route.probe_target.return_value = InstallTargetProbe(state=state)
    route.entity._schedule_route_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (_issue(hass, entry) is not None) == existing_issue


async def test_a_route_check_that_raises_waits_for_the_next_poll(route, hass):
    """A failed check is not repeated at once: that spun the event loop."""
    _up_to_date(route)

    async def failed_probe(*_args: object, **_kwargs: object) -> InstallTargetProbe:
        coordinator = route.entity.coordinator
        if route.probe_target.await_count == 1:
            coordinator.data = replace(
                coordinator.data,
                health=replace(coordinator.data.health, build="changed-during-check"),
            )
            raise RuntimeError("unexpected")
        return route.probe_target.return_value

    route.probe_target.side_effect = failed_probe

    route.entity._schedule_route_refresh()
    failed_task = route.entity._route_task
    async with asyncio.timeout(5):
        await hass.async_block_till_done(wait_background_tasks=True)

    assert failed_task is not None
    assert isinstance(failed_task.exception(), RuntimeError)
    assert route.probe_target.await_count == 1
