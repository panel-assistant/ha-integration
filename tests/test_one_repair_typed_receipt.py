"""An APK sent after Clear error replaces the wait through the real panel poll."""

import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.panel_assistant import (
    device_setup,
    update_progress,
    update_staging,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelAddress,
    parse_panel_install_status,
)
from custom_components.panel_assistant.const import (
    CONF_DEVICE_SETUP_AWAITS,
    CONF_TRANSPORT_USER_ID,
)
from custom_components.panel_assistant.coordinator import HaPaneldDataUpdateCoordinator
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_failure_events,
    async_record_update_failure,
)
from custom_components.panel_assistant.update_errors import (
    PanelInstallOutcomeUnknownError,
)
from custom_components.panel_assistant.webview import WebViewStatus
from tests import test_update_failure_repairs as update_fixtures
from tests.test_one_repair_failed_update import (  # noqa: F401
    HOME_READY,
    SETUP,
    UPDATE,
    Panel,
    panel,
)

ATTEMPT_ID = "d724ba94-07f1-4369-b519-19010b2b0f86"


@pytest.mark.parametrize("clear_later", [False, True], ids=["open", "second-clear"])
@pytest.mark.parametrize(
    "status_attempt",
    [
        pytest.param(None, id="generic-timeout"),
        pytest.param(
            "69723241-7fc4-418a-bfc5-cfea3e850cf0", id="unrelated-typed-reply"
        ),
        pytest.param(ATTEMPT_ID, id="matching-typed-unknown-reply"),
    ],
)
async def test_later_committed_apk_replaces_old_wait(
    panel: Panel,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    status_attempt: str | None,
    clear_later: bool,
) -> None:
    hass, entry = panel.hass, panel.entry
    hass.config_entries.async_update_entry(
        entry,
        data={
            key: value
            for key, value in entry.data.items()
            if key != CONF_TRANSPORT_USER_ID
        },
    )
    device_setup.async_mark_owed(hass, entry, device_setup.OWED_UPDATE)
    await async_record_update_failure(
        hass,
        entry.entry_id,
        entry.title,
        "0.9.11 build 103",
        RuntimeError("download failed"),
    )
    await panel.clear_error()
    assert entry.data[CONF_DEVICE_SETUP_AWAITS] == [
        {"target_version": "0.9.11 build 103"}
    ]
    assert panel.visible() == set()

    constructor = update_fixtures.HaPaneldUpdateEntity
    monkeypatch.setattr(
        update_fixtures,
        "HaPaneldUpdateEntity",
        lambda _old, *args, **kwargs: constructor(entry.entry_id, *args, **kwargs),
    )
    entity, transport = update_fixtures._entity(hass, feed=True)
    # An entry and its update entity share one coordinator.
    entry.runtime_data.coordinator = entity.coordinator
    monkeypatch.setattr(update_staging, "async_store_panel_backup", AsyncMock())
    monkeypatch.setattr(update_progress, "_ANDROID_PACKAGE_INSTALL_MAX_SECONDS", 0.1)
    monkeypatch.setattr(update_progress, "_RESTART_HEALTH_GRACE_SECONDS", 0)
    monkeypatch.setattr(update_progress, "_UPDATE_RECHECK_SECONDS", 0.001)

    async def commit(_token):
        if status_attempt is not None:
            transport.async_get_panel_install_status.return_value = (
                parse_panel_install_status(
                    json.dumps(
                        {
                            "running": False,
                            "component": "APK",
                            "attempt_id": status_attempt,
                            "message": "install outcome unknown: daemon reply missing",
                            "presentation": {
                                "code": "install-retryable-failure",
                                "params": {"install_reason": "unknown_reply"},
                            },
                        }
                    ).encode()
                )
            )
        return ATTEMPT_ID

    transport.async_commit_apk.side_effect = commit
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_install(None, backup=False)
    matching_unknown_reply = status_attempt == ATTEMPT_ID
    assert (
        isinstance(error.value, PanelInstallOutcomeUnknownError)
        == matching_unknown_reply
    )
    transport.async_commit_apk.assert_awaited_once_with("token-1")
    await panel.settle()
    assert panel.visible() == {UPDATE}
    assert panel.attempt.await_count == 0

    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")
    events = await async_failure_events(hass, issue_id)
    assert any(event.get("replaces_awaited") is True for event in events), events
    if matching_unknown_reply:
        assert events[-1].get("install_reason") == "unknown_reply", events
        assert events[-1].get("apk_attempt_scoped") is True, events
        assert events[-1].get("replaces_awaited") is True, events

    if clear_later:
        await panel.clear_error()
        assert panel.visible() == set()
        assert {
            goal["target_version"] for goal in entry.data[CONF_DEVICE_SETUP_AWAITS]
        } >= {"0.9.10 build 102", "0.9.11 build 103"}

    running = replace(
        entity.coordinator.data.health,
        version="0.9.10",
        version_code=102,
        build="102",
        discovery_id=entry.unique_id,
    )
    client = HaPaneldClient(
        async_get_clientsession(hass), PanelAddress("panel.local", 8888)
    )
    client.async_get_health = AsyncMock(return_value=running)
    status = replace(
        HOME_READY,
        webview=WebViewStatus(False, False, "current", None, None, None, None),
    )
    client.async_get_status = AsyncMock(return_value=status)
    coordinator = HaPaneldDataUpdateCoordinator(hass, client, entry.entry_id)
    assert (await coordinator._async_poll_address()).health == running
    await panel.settle()
    actual = (panel.visible(), entry.data.get(CONF_DEVICE_SETUP_AWAITS))
    assert actual == ({SETUP}, None), (
        f"visible and awaited after exact delivery: {actual!r}; "
        f"status requests: {client.async_get_status.await_args_list!r}"
    )
    client.async_get_status.assert_awaited_with(home_proof=True)
