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
    CannotConnectError,
    PanelInstallStatus,
    parse_health_response,
)
from custom_components.panel_assistant.status import PanelStatus
from custom_components.panel_assistant.transport_sessions import async_get_sessions
from custom_components.panel_assistant.update import HaPaneldUpdateEntity
from custom_components.panel_assistant.update_errors import _UpdateRefusalError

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
    client.async_get_version_code = AsyncMock(side_effect=CannotConnectError)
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
    monkeypatch.setattr(transport_protocol, "COMMAND_TIMEOUT", 0.2)

    async def silent(_args: dict[str, Any]) -> list[Answer]:
        return []

    panel.answers["install.apk.commit"] = silent

    error = await _refused(entity)

    assert error.translation_key == "update_not_accepted"
    assert panel.ops.count("install.apk.commit") == 1
    client.async_commit_apk.assert_not_awaited()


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


async def test_a_build_number_missing_from_health_is_read_over_the_session(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The diagnostics header proves the build when the health line cannot."""
    entity, panel = offline
    panel.health_names_new_code = False
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 2)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 2)

    await _install(entity)

    assert "diag" in panel.ops
    assert entity.installed_version == VERSION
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


async def test_an_older_panel_reports_its_install_route_over_the_session(
    hass: HomeAssistant, offline: Any
) -> None:
    """Without the typed field, the legacy capability is read on the session."""
    entity, panel = offline
    client = _answering_address(entity, panel)
    asked_with_session_up: list[bool] = []

    async def legacy() -> bool:
        session = async_get_sessions(hass).get(entity._entry_id)
        asked_with_session_up.append(session is not None)
        raise CannotConnectError

    client.async_get_legacy_install_capability = AsyncMock(side_effect=legacy)
    panel.status = {
        name: value for name, value in _STATUS.items() if name != "install_capability"
    }
    await entity.coordinator.async_refresh()

    await _install(entity)

    assert "info" in panel.ops
    # Only while the app restarted, its session gone, was the address asked.
    assert True not in asked_with_session_up
    assert entity.installed_version == VERSION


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
    assert entity.installed_version == VERSION


async def test_a_backup_waiting_for_approval_asks_for_it(
    hass: HomeAssistant, offline: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An approval never given is the panel's answer: HTTP is not asked instead."""
    entity, panel = offline
    client = _answering_address(entity, panel)
    monkeypatch.setattr(session_carrier, "BACKUP_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(session_carrier, "APPROVAL_SECONDS", 0.2)

    async def pending(_args: dict[str, Any]) -> list[Answer]:
        return [("pending_approval", None, None)]

    panel.answers["backup"] = pending

    error = await _refused(entity)

    assert isinstance(error, _UpdateRefusalError)
    assert error.translation_key == "update_approval_required"
    client.async_backup_panel.assert_not_awaited()
    assert "install.apk" not in panel.ops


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
