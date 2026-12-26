"""A Repair whose Submit failed offers the report steps on the failed page.

Each Repair step that shows itself again with an error also offers Try again,
Ask the developer there, so an owner whose Submit keeps
failing is never left with Submit alone. Every case is driven through the
Repairs API, as the dialog drives it, with the intake answered by the HTTP mock.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.panel_assistant import device_setup, removal
from custom_components.panel_assistant.client_errors import CannotConnectError
from custom_components.panel_assistant.const import CONF_DEVICE_SETUP_OWED, DOMAIN
from custom_components.panel_assistant.failure_issues import (
    async_request_adb_authorization,
)
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs_failure import (
    async_record_update_failure,
)
from custom_components.panel_assistant.support_report import SUPPORT_REPORT_SEND_URL

REFERENCE = "PA-482913"
CHOICES = ["try_again", "support"]
ADB_WAIT = (
    "custom_components.panel_assistant.adb_authorization."
    "async_authorize_existing_panel_adb"
)


@pytest.fixture
async def repairs_ready(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


def _entry(hass: HomeAssistant, **data: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kitchen",
        unique_id="a" * 64,
        data={CONF_ADDRESS: "kitchen.local", **data},
    )
    entry.add_to_hass(hass)
    return entry


def _raise(hass: HomeAssistant, key: str, entry: MockConfigEntry, **data: str) -> str:
    issue_id = f"{key}_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        translation_placeholders={"panel": "Kitchen"},
        data={"entry_id": entry.entry_id, **data},
    )
    return issue_id


async def _open(client: Any, issue_id: str) -> dict[str, Any]:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    return await response.json()


async def _step(
    hass: HomeAssistant, client: Any, flow_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Answer the step shown; a wait is followed to the page it ends on."""
    response = await client.post(f"/api/repairs/issues/fix/{flow_id}", json=body)
    assert response.status == 200, await response.text()
    result = await response.json()
    if result["type"] == "progress":
        await hass.async_block_till_done()
        # The dialog reads the flow again once the wait has finished.
        response = await client.get(f"/api/repairs/issues/fix/{flow_id}")
        assert response.status == 200
        result = await response.json()
    return result


def _choice(form: dict[str, Any]) -> dict[str, Any] | None:
    return next(
        (item for item in form["data_schema"] if item["name"] == "after_failure"),
        None,
    )


def _offered(form: dict[str, Any]) -> list[str]:
    """What a failed page offers besides its error; nothing before a failure."""
    choice = _choice(form)
    return [] if choice is None else choice["selector"]["select"]["options"]


def _setup(hass: HomeAssistant) -> str:
    """A setup Repair on a panel Home Assistant has not loaded."""
    entry = _entry(hass, **{CONF_DEVICE_SETUP_OWED: device_setup.OWED_INSTALL})
    device_setup.async_raise_issue(hass, entry)
    return device_setup.device_setup_issue_id(entry.entry_id)


def _permissions(hass: HomeAssistant) -> str:
    """A permissions Repair on a panel whose status cannot be read."""
    return _raise(hass, "panel_permissions", _entry(hass))


def _identity(hass: HomeAssistant) -> str:
    """An identity confirmation for a panel that does not answer."""
    return _raise(
        hass,
        "panel_identity_confirmation",
        _entry(hass),
        did="b" * 64,
        legacy_did="a" * 64,
        address="kitchen.local",
    )


def _removal(hass: HomeAssistant) -> str:
    """A removal the panel cannot complete."""
    return _raise(hass, "remove_from_panel", _entry(hass))


def _allow_updates(hass: HomeAssistant) -> str:
    """A debugging-consent Repair the panel never approves."""
    return _raise(hass, "adb_update_authorization", _entry(hass))


# The Repair, the step whose Submit fails, the error it shows and the details
# the report keeps for it.
CASES: list[tuple[Callable[[HomeAssistant], str], str, str, dict[str, str]]] = [
    (_setup, "confirm_setup", "panel_not_loaded", {}),
    (_permissions, "commission_permissions", "permissions_unreadable", {}),
    (_identity, "confirm_identity", "cannot_connect", {}),
    (
        _removal,
        "confirm",
        "removal_original_home_missing",
        {"launcher": "com.example.launcher"},
    ),
    (_allow_updates, "authorize_adb", "adb_still_unauthorized", {}),
]


@pytest.fixture
def failing_panel() -> Any:
    """Every panel contact these Repairs make fails."""
    with (
        patch(
            "custom_components.panel_assistant.repairs.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.repairs_removal.async_remove_app",
            AsyncMock(
                side_effect=removal.RemovalError(
                    "original_home_missing", {"launcher": "com.example.launcher"}
                )
            ),
        ),
        patch(
            "custom_components.panel_assistant.repairs_removal.async_read_firmware",
            AsyncMock(return_value=None),
        ),
        patch(ADB_WAIT, AsyncMock(return_value="adb_still_unauthorized")),
    ):
        yield


async def _fail(
    hass: HomeAssistant, client: Any, issue_id: str, step_id: str, error: str
) -> dict[str, Any]:
    """Open the Repair, choose its action and submit it once; it fails."""
    menu = await _open(client, issue_id)
    assert menu["type"] == "menu", menu
    form = await _step(hass, client, menu["flow_id"], {"next_step_id": step_id})
    assert form["step_id"] == step_id
    # Before a Submit has failed the page is the plain confirmation.
    assert _offered(form) == []
    failed = await _step(hass, client, form["flow_id"], {})
    assert failed["step_id"] == step_id
    assert failed["errors"] == {"base": error}
    return failed


@pytest.mark.parametrize(("repair", "step_id", "error", "details"), CASES)
async def test_a_failed_submit_offers_the_report_steps_beside_trying_again(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    failing_panel: None,
    repair: Callable[[HomeAssistant], str],
    step_id: str,
    error: str,
    details: dict[str, str],
) -> None:
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    failed = await _fail(hass, client, repair(hass), step_id, error)
    flow_id = failed["flow_id"]

    assert _offered(failed) == CHOICES
    choice = _choice(failed)
    assert choice is not None
    # Submit alone still tries again, as the error texts say.
    assert choice["default"] == "try_again"
    assert choice["selector"]["select"]["translation_key"] == "after_failure"

    again = await _step(hass, client, flow_id, {"after_failure": "try_again"})
    assert again["step_id"] == step_id
    assert again["errors"] == {"base": error}
    assert _offered(again) == CHOICES

    confirm = await _step(hass, client, flow_id, {"after_failure": "support"})
    # The existing confirmation of what is sent; nothing is sent until Submit.
    assert confirm["step_id"] == "support"
    assert aioclient_mock.call_count == 0
    sent = await _step(hass, client, flow_id, {})
    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    assert aioclient_mock.call_count == 1
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    # Both failed tries of this dialog, as one line that counts them.
    assert f"dialog_failures[0].step: {step_id}" in body
    assert f"dialog_failures[0].error: {error}" in body
    assert "dialog_failures[0].count: 2" in body
    assert "dialog_failures[1]." not in body
    for name, value in details.items():
        assert f"dialog_failures[0].details.{name}: {value}" in body

    # The report steps return to the Repair's menu, which holds the retry.
    menu = await _step(hass, client, flow_id, {})
    assert menu["type"] == "menu"
    assert step_id in menu["menu_options"]


@pytest.mark.parametrize(("repair", "step_id", "error", "details"), CASES)
async def test_a_failed_submit_offers_the_copy_with_the_failure_in_it(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    failing_panel: None,
    repair: Callable[[HomeAssistant], str],
    step_id: str,
    error: str,
    details: dict[str, str],
) -> None:
    client = await hass_client()
    failed = await _fail(hass, client, repair(hass), step_id, error)

    page = await _step(hass, client, failed["flow_id"], {"after_failure": "support"})
    assert page["step_id"] == "support"
    copy = await _step(hass, client, page["flow_id"], {"how_to_report": "manual"})

    assert copy["step_id"] == "support_report"
    report = next(item for item in copy["data_schema"] if item["name"] == "report")
    assert error in report["default"]
    # The copy is for public pasting: the panel's identity stays out of it.
    assert "a" * 64 not in report["default"]
    assert aioclient_mock.call_count == 0


async def test_a_different_failure_is_kept_as_its_own_line(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    reasons = iter(["busy", "app_unreachable"])

    async def refuse(*_args: Any) -> Awaitable[None]:
        raise removal.RemovalError(next(reasons))

    with (
        patch(
            "custom_components.panel_assistant.repairs_removal.async_remove_app", refuse
        ),
        patch(
            "custom_components.panel_assistant.repairs_removal.async_read_firmware",
            AsyncMock(return_value=None),
        ),
    ):
        failed = await _fail(hass, client, _removal(hass), "confirm", "removal_busy")
        flow_id = failed["flow_id"]
        again = await _step(hass, client, flow_id, {})
        assert again["errors"] == {"base": "removal_app_unreachable"}
        await _step(hass, client, flow_id, {"after_failure": "support"})
        await _step(hass, client, flow_id, {})

    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert "dialog_failures[0].error: removal_busy" in body
    assert "dialog_failures[0].count: 1" in body
    assert "dialog_failures[1].error: removal_app_unreachable" in body


@pytest.mark.parametrize("new_failure", [False, True])
async def test_the_failed_update_repairs_consent_page_offers_its_report_steps(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    new_failure: bool,
) -> None:
    """A failed wait belongs only to the update the owner was trying to fix."""
    client = await hass_client()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    entry = _entry(hass)
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "1.0.0", RuntimeError("download failed")
    )
    async_request_adb_authorization(hass, entry.entry_id)
    issue_id = panel_failure_issue_id(f"update:{entry.entry_id}")

    async def wait(*args: Any, **kwargs: Any) -> str:
        if new_failure:
            await async_record_update_failure(
                hass,
                entry.entry_id,
                entry.title,
                "1.0.1",
                RuntimeError("later failure"),
            )
            async_request_adb_authorization(hass, entry.entry_id)
        return "adb_still_unauthorized"

    with patch(ADB_WAIT, wait):
        failed = await _fail(
            hass, client, issue_id, "authorize_adb", "adb_still_unauthorized"
        )
    assert _offered(failed) == CHOICES
    confirm = await _step(hass, client, failed["flow_id"], {"after_failure": "support"})
    assert confirm["step_id"] == "support"
    assert aioclient_mock.call_count == 0
    sent = await _step(hass, client, failed["flow_id"], {})
    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    body = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert "download failed" in body
    if new_failure:
        assert "later failure" in body
        assert "adb_still_unauthorized" not in body
    else:
        assert "authorize_adb.error: adb_still_unauthorized" in body


def test_every_failed_page_names_its_choice_and_what_closing_does() -> None:
    strings = json.loads(
        (
            Path(__file__).parents[1] / "custom_components/panel_assistant/strings.json"
        ).read_text()
    )
    options = strings.get("selector", {}).get("after_failure", {}).get("options", {})
    assert set(options) == set(CHOICES)
    steps = {step_id for _, step_id, _, _ in CASES}
    for key, issue in strings["issues"].items():
        flow = issue.get("fix_flow", {})
        if "support" not in flow.get("step", {}):
            continue
        for step_id in steps & set(flow["step"]):
            step = flow["step"][step_id]
            assert step["data"]["after_failure"], (key, step_id)
            assert "Closing this dialog" in step["data_description"]["after_failure"], (
                key,
                step_id,
            )
