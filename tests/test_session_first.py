"""Panel Assistant asks the panel's session first, and its address only as the fallback.

The fake panel of ``test_session_update`` holds a real session with the
management grant; here its stored address answers as well, so these tests show
which carrier each call of an update takes, and that HTTP carries a call only
when the session cannot.
"""

# ruff: noqa: F811  (pytest fixtures shared from test_session_update)
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import (
    session_carrier,
    transport_protocol,
    update_progress,
)
from custom_components.panel_assistant.app_identity import PACKAGE_ID
from custom_components.panel_assistant.client import (
    PanelInstallStatus,
    parse_health_response,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    PanelSessionRequiredError,
)
from custom_components.panel_assistant.const import CONF_REST_API_FALLBACK, DOMAIN
from custom_components.panel_assistant.failure_reports import async_support_report
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.rest_api_fallback import paired_session_required
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_errors import _UpdateRefusalError
from tests.backup_helpers import kept_backups

from .test_lan_staged_update import (  # noqa: F401
    APK,
    _backup,
    _preview,
    backups_in_tmp,
    key,
    trust,
)
from .test_session_update import (  # noqa: F401
    _HOME,
    _HTTP_STAGING_CALLS,
    _STATUS,
    NEW,
    VERSION,
    Answer,
    FakePanel,
    _health,
    _install,
    _refused,
    offline,
    paired,
)


def _answering_address(entity: HaPaneldUpdateEntity, panel: FakePanel) -> MagicMock:
    """The panel's address answers every update call, as the app would."""
    coordinator = entity.coordinator
    client = MagicMock()
    client.address = coordinator.client.address
    client.async_get_health = AsyncMock(
        side_effect=lambda: parse_health_response(_health(*panel.build))
    )
    client.async_backup_panel = AsyncMock(return_value=_backup())
    client.async_stage_apk = AsyncMock(return_value=_preview(package=PACKAGE_ID))
    client.async_commit_apk = AsyncMock()
    client.async_discard_apk = AsyncMock()
    client.async_get_panel_install_status = AsyncMock(side_effect=CannotConnectError)
    # Asked by the setup an update leaves behind, which outlives most of these tests.
    client.async_get_setup_state = AsyncMock(side_effect=CannotConnectError)
    client.async_get_status = AsyncMock(
        return_value=PanelStatus(warning_count=0, capability_count=0, home_ui=_HOME)
    )
    coordinator.client = client
    coordinator.reachable = True
    return client


async def test_a_reachable_managed_panel_updates_over_its_session(
    hass: HomeAssistant, offline: Any
) -> None:
    """The address answering no longer chooses HTTP: the session goes first."""
    entity, panel = offline
    client = _answering_address(entity, panel)

    await _install(entity)

    assert panel.fetched == APK
    assert panel.ops.index("backup") < panel.ops.index("install.apk")
    assert panel.ops.index("install.apk") < panel.ops.index("install.apk.commit")
    for name in _HTTP_STAGING_CALLS:
        getattr(client, name).assert_not_awaited()
    assert entity.extra_state_attributes == {
        "update_route": "pulled_from_home_assistant"
    }
    assert entity.installed_version == VERSION


async def test_a_session_that_cannot_carry_the_update_falls_back_to_http(
    hass: HomeAssistant, offline: Any
) -> None:
    """A build whose session does not serve the update's names stages over HTTP."""
    entity, panel = offline
    client = _answering_address(entity, panel)

    async def unknown(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "unknown_command", None)]

    for op in ("backup", "install.apk", "install.apk.commit"):
        panel.answers[op] = unknown
    started = False

    async def commit(_token: str) -> None:
        nonlocal started
        started = True
        # The app replaces itself, so its session ends and it returns on NEW.
        await panel.close()
        await panel.connect(NEW)

    client.async_commit_apk.side_effect = commit

    await _install(entity)

    assert started
    # Each was asked once on the session, then exactly once over HTTP.
    assert panel.ops.count("backup") == 1
    assert panel.ops.count("install.apk") == 1
    assert panel.ops.count("install.apk.commit") == 1
    client.async_backup_panel.assert_awaited_once_with()
    client.async_stage_apk.assert_awaited_once_with(APK)
    client.async_commit_apk.assert_awaited_once_with("tok-1")
    assert panel.fetched is None
    assert entity.extra_state_attributes == {"update_route": "staged_by_home_assistant"}
    assert entity.installed_version == VERSION


async def test_a_session_required_during_a_backup_prevents_the_http_fallback(
    hass: HomeAssistant, offline: Any
) -> None:
    """A panel that pairs while its backup runs is no longer asked over HTTP."""
    entity, panel = offline
    http = MagicMock(return_value=_answering_address(entity, panel))
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    assert not paired_session_required(entry)
    replaced, serving = panel._ws, panel._serving

    async def pair(_args: dict[str, Any]) -> list[Answer]:
        # The panel's new hello replaces this connection, so the backup gets no answer.
        panel.offer_optional_rest = True
        await panel.connect()
        return []

    panel.answers["backup"] = pair
    carrier = session_carrier.SessionFirst(hass, entity._entry_id, http)
    try:
        with pytest.raises(PanelSessionRequiredError):
            await carrier.async_backup_panel()
    finally:
        serving.cancel()
        await replaced.close()

    assert paired_session_required(entry)
    assert panel.ops.count("backup") == 1
    http.assert_not_called()


async def test_a_stage_keeps_to_the_session_its_backup_required(
    hass: HomeAssistant, paired: tuple[HaPaneldUpdateEntity, FakePanel]
) -> None:
    """A changed entry cannot reopen HTTP halfway through a paired update.

    Rare: only deleting the panel's managed account before its entry is rebound
    leaves the marker off until the panel's next hello.
    """
    entity, panel = paired
    client = _answering_address(entity, panel)
    entry = hass.config_entries.async_get_entry(entity._entry_id)

    async def unknown(_args: dict[str, Any]) -> list[Answer]:
        return [("refused", "unknown_command", None)]

    panel.answers["install.apk"] = unknown
    carrier = session_carrier.SessionFirst(hass, entity._entry_id, lambda: client)
    assert await carrier.async_backup_panel() == panel.backup

    data = {k: v for k, v in entry.data.items() if k != CONF_REST_API_FALLBACK}
    hass.config_entries.async_update_entry(entry, data=data)
    assert not paired_session_required(entry)

    with pytest.raises(PanelSessionRequiredError):
        await carrier.async_stage_apk(APK)
    assert panel.ops.count("install.apk") == 1
    client.async_stage_apk.assert_not_awaited()

    # An update that starts now has no such history and may use the address.
    fresh = session_carrier.SessionFirst(hass, entity._entry_id, lambda: client)
    assert await fresh.async_stage_apk(APK) == _preview(package=PACKAGE_ID)
    assert panel.ops.count("install.apk") == 2
    client.async_stage_apk.assert_awaited_once_with(APK)


@pytest.mark.parametrize("use_http", [False, True], ids=["session", "http-fallback"])
async def test_staged_commit_returns_the_panels_attempt_id(
    hass: HomeAssistant, offline: Any, use_http: bool
) -> None:
    entity, panel = offline
    client = _answering_address(entity, panel)
    attempt_id = "861cba46-4295-406a-bc09-4ff840629cc8"
    client.async_commit_apk.return_value = attempt_id if use_http else None

    async def commit(_args: dict[str, Any]) -> list[Answer]:
        if use_http:
            return [("refused", "unknown_command", None)]
        return [("applied", None, {"status": "started", "attempt_id": attempt_id})]

    panel.answers["install.apk.commit"] = commit
    carrier = session_carrier.SessionFirst(hass, entity._entry_id, lambda: client)

    assert await carrier.async_commit_apk("tok-1") == attempt_id
    assert panel.ops.count("install.apk.commit") == 1
    if use_http:
        client.async_commit_apk.assert_awaited_once_with("tok-1")
    else:
        client.async_commit_apk.assert_not_awaited()


async def test_a_stage_the_session_left_unanswered_is_staged_again_over_http(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Staging again is harmless, and both carriers share the panel's store."""
    entity, panel = offline
    client = _answering_address(entity, panel)
    monkeypatch.setattr(session_carrier, "APK_STAGE_TIMEOUT_SECONDS", 0.2)

    async def silent(_args: dict[str, Any]) -> list[Answer]:
        return []

    panel.answers["install.apk"] = silent

    await _install(entity)

    client.async_stage_apk.assert_awaited_once_with(APK)
    # The token HTTP staged is committed on the session.
    assert panel.ops.count("install.apk.commit") == 1
    client.async_commit_apk.assert_not_awaited()
    assert entity.extra_state_attributes == {
        "update_route": "pulled_from_home_assistant"
    }


async def test_a_commit_the_session_left_unanswered_is_never_sent_again(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel may already be installing; a second commit could only fail."""
    entity, panel = offline
    client = _answering_address(entity, panel)
    client.async_commit_apk.side_effect = AssertionError(
        "an unanswered session commit was replayed over HTTP"
    )
    monkeypatch.setattr(transport_protocol, "COMMAND_TIMEOUT", 0.2)

    async def silent(_args: dict[str, Any]) -> list[Answer]:
        return []

    panel.answers["install.apk.commit"] = silent

    error = await _refused(entity)

    assert error.translation_key == "update_not_accepted"
    assert panel.ops.count("install.apk.commit") == 1
    client.async_commit_apk.assert_not_awaited()
    issue_id = panel_failure_issue_id(f"update:{entity._entry_id}")
    report = await async_support_report(hass, issue_id)
    assert report is not None and ".apk_submission: True" in report


async def test_a_refusal_after_the_commit_shows_at_once_over_the_session(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The install progress is read over the session, so a refusal is not waited out."""
    entity, panel = offline
    panel.refuse_install = "the panel's own reason"
    # A refusal missed would wait out the whole restart window instead.
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 2)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 2)

    error = await _refused(entity)

    assert isinstance(error, _UpdateRefusalError)
    assert "the panel's own reason" in str(error)
    assert "install.status" in panel.ops
    assert all(not session_up for _name, session_up in panel.http_calls)


async def test_install_progress_and_identity_are_polled_over_the_session(
    hass: HomeAssistant, offline: Any
) -> None:
    """The 30 s progress poll and its Repair owner's health ride the session."""
    entity, panel = offline
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    updates = entry.runtime_data.update_coordinator
    panel.install = {"running": True, "component": "APK", "message": "installing"}

    await updates.async_refresh()

    assert updates.data.operation is not None
    assert updates.data.operation.running
    assert updates.restore_snapshot is not None
    assert {"install.status", "health"} <= set(panel.ops)
    assert panel.http_calls == []


async def test_a_backup_the_owner_approves_goes_on_in_one_go(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The panel binds its approval to this backup's upload token.

    A retry would be a new request to approve, so the update waits on the
    session for the owner, here past the backup's own deadline, and goes on
    once approved, without asking HTTP.
    """
    entity, panel = offline
    client = _answering_address(entity, panel)
    monkeypatch.setattr(session_carrier, "BACKUP_TIMEOUT_SECONDS", 0.5)
    panel.approve_first = {"backup"}
    panel.approval_delay = 1.0

    await _install(entity)

    assert panel.ops.count("backup") == 1
    client.async_backup_panel.assert_not_awaited()
    assert len(await kept_backups(hass, entity._entry_id)) == 1
    assert entity.installed_version == VERSION


async def test_unapproved_session_backup_warns_and_update_continues(
    hass: HomeAssistant,
    offline: Any,
    monkeypatch: pytest.MonkeyPatch,
    hass_ws_client: Any,
) -> None:
    """An unanswered backup approval warns without retrying the capture over HTTP."""
    entity, panel = offline
    client = _answering_address(entity, panel)
    monkeypatch.setattr(session_carrier, "BACKUP_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 0.2)

    async def pending(_args: dict[str, Any]) -> list[Answer]:
        return [("pending_approval", None, None)]

    panel.answers["backup"] = pending

    await _install(entity)

    assert panel.ops.count("backup") == 1
    assert panel.ops.index("backup") < panel.ops.index("install.apk")
    client.async_backup_panel.assert_not_awaited()
    assert "install.apk.commit" in panel.ops
    assert entity.installed_version == VERSION
    assert await kept_backups(hass, entity._entry_id) == []
    admin = await hass_ws_client(hass)
    await admin.send_json_auto_id({"type": "persistent_notification/get"})
    notices = (await admin.receive_json())["result"]
    assert any(
        notice["notification_id"] == f"{DOMAIN}_update_backup_failed_{entity._entry_id}"
        and "recovery" in notice["message"].lower()
        for notice in notices
    )


async def test_an_unreadable_session_answer_is_asked_again_over_http(
    hass: HomeAssistant, offline: Any
) -> None:
    """A read whose session answer will not parse falls back to the address."""
    entity, panel = offline
    entry = hass.config_entries.async_get_entry(entity._entry_id)
    updates = entry.runtime_data.update_coordinator
    client = _answering_address(entity, panel)
    updates.client = client
    client.async_get_panel_install_status = AsyncMock(
        return_value=PanelInstallStatus(
            running=True,
            component="APK",
            awaiting_confirmation=False,
            message="installing",
        )
    )
    panel.install = {"running": "not a boolean"}

    await updates.async_refresh()

    assert "install.status" in panel.ops
    client.async_get_panel_install_status.assert_awaited_once_with()
    assert updates.data.operation is not None
    assert updates.data.operation.running
