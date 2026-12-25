"""Support reports copy compactly and send in full to the developer."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.const import __version__ as ha_version
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import DOMAIN, INTEGRATION_VERSION
from custom_components.panel_assistant.failure_reports import (
    async_support_report,
    async_support_report_upload,
)
from custom_components.panel_assistant.failure_store import _failure_store
from custom_components.panel_assistant.issue_ids import panel_failure_issue_id
from custom_components.panel_assistant.repairs import InstallerFailureFlow
from custom_components.panel_assistant.repairs_failure import (
    async_clear_failure,
    async_record_update_failure,
)
from custom_components.panel_assistant.runtime import PanelSnapshot
from custom_components.panel_assistant.status import parse_status_response
from custom_components.panel_assistant.support_links import NEW_ISSUE_URL
from custom_components.panel_assistant.support_report import (
    COMPACT_REPORT_LIMIT,
    SUPPORT_REPORT_MARKER,
    SUPPORT_REPORT_SEND_URL,
)

from .repair_flow_helpers import bind_issue

REFERENCE = "PA-482913"
DID = "d" * 64
SERIAL = "90000000000000002"
MAC = "02:00:00:aa:bb:cc"


def report_field(form: dict[str, Any]) -> str:
    """The copyable report is the default of the Manual step's field."""
    field = next(item for item in form["data_schema"] if item["name"] == "report")
    assert field["selector"]["text"]["multiline"] is True
    return field["default"]


@pytest.fixture
async def repairs_ready(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


async def _update_repair(hass: HomeAssistant) -> str:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Kitchen", data={CONF_ADDRESS: "kitchen.local"}
    )
    entry.add_to_hass(hass)
    await async_record_update_failure(
        hass, entry.entry_id, entry.title, "0.9.10", RuntimeError("download failed")
    )
    return next(
        issue_id for (domain, issue_id) in ir.async_get(hass).issues if domain == DOMAIN
    )


def _event(index: int, *, log_bytes: int = 16 * 1024) -> dict[str, Any]:
    prefix = f"11-26 10:00:00.000  1234  5678 W PanelApp: event {index:02d} line"
    lines = [
        f"{prefix} {line:04d} ".ljust(100, "w") for line in range(log_bytes // 101)
    ]
    return {
        "kind": "update",
        "at": f"2026-11-26T10:{index:02d}:00+00:00",
        "address": "kitchen.local",
        "panel": "Kitchen",
        "reason": f"reason number {index}",
        "entry_id": "entry-1",
        "target_version": f"1.0.{index}",
        "exception": (
            "Traceback (most recent call last):\n"
            + "  frame line\n" * 1100
            + f"RuntimeError: failure number {index}"
        )[-12000:],
        "panel_logs": {"status": "captured", "lines": lines, "truncated": False},
    }


async def _seed(hass: HomeAssistant, issue_id: str, events: list[dict]) -> None:
    for event in events:
        await _failure_store(hass).append(issue_id, event)


async def _open(client: Any, issue_id: str) -> dict[str, Any]:
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert response.status == 200
    return await response.json()


async def _step(client: Any, flow_id: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/repairs/issues/fix/{flow_id}", json=body)
    assert response.status == 200
    return await response.json()


async def _send(client: Any, issue_id: str) -> dict[str, Any]:
    menu = await _open(client, issue_id)
    assert "support" in menu["menu_options"]
    confirm = await _step(client, menu["flow_id"], {"next_step_id": "support"})
    assert confirm["step_id"] == "support"
    assert confirm["errors"] is None or confirm["errors"] == {}
    return await _step(client, menu["flow_id"], {})


async def test_installer_failure_menu_offers_send_before_support_report(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    menu = await _open(await hass_client(), issue_id)
    assert menu["menu_options"] == [
        "retry",
        "support",
        "clear_error",
    ]


async def test_send_uploads_the_full_report_once_and_shows_its_reference(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    issue_id = await _update_repair(hass)
    await _seed(hass, issue_id, [_event(index) for index in range(16)])
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL,
        status=201,
        json={"id": REFERENCE, "received": "2026-11-26T10:00:00Z"},
    )
    client = await hass_client()

    sent = await _send(client, issue_id)
    assert sent["step_id"] == "report_sent"
    assert sent["description_placeholders"]["reference"] == REFERENCE
    # The owner can open an issue that already carries the reference.
    issue = URL(sent["description_placeholders"]["issue_url"])
    assert str(issue.with_query(None)) == NEW_ISSUE_URL
    assert REFERENCE in issue.query["title"]
    assert REFERENCE in issue.query["body"]
    assert len(aioclient_mock.mock_calls) == 1
    _method, _url, body, headers = aioclient_mock.mock_calls[0]
    text = body.decode("utf-8")
    full = await async_support_report(hass, issue_id)
    assert text == f"{SUPPORT_REPORT_MARKER}\n\n{full}"
    assert len(text) > COMPACT_REPORT_LIMIT
    for index in range(16):
        assert f"RuntimeError: failure number {index}" in text
    assert headers["Content-Type"] == "text/markdown; charset=utf-8"
    assert headers["X-Panel-Assistant-Version"] == INTEGRATION_VERSION
    assert headers["X-Panel-Assistant-Build"] == str(INTEGRATION_BUILD)
    assert headers["X-Home-Assistant-Version"] == ha_version
    done = await _step(client, sent["flow_id"], {})
    assert done["type"] == "menu"

    # The same report is never uploaded twice, even from a new dialog.
    again = await _send(client, issue_id)
    assert again["step_id"] == "report_sent"
    assert again["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1

    # A new event is a new report; clearing forgets the reference.
    await _seed(hass, issue_id, [_event(16)])
    await _send(client, issue_id)
    assert len(aioclient_mock.mock_calls) == 2
    await async_clear_failure(hass, issue_id)
    assert issue_id not in await _failure_store(hass).load()


@pytest.mark.parametrize(
    "answer",
    [
        {"exc": aiohttp.ClientConnectionError()},
        {"exc": TimeoutError()},
        {"status": 500, "json": {"error": "unavailable"}},
        {"status": 201, "text": "not json"},
        {"status": 201, "json": {"id": "PA-04829"}},
        {"status": 201, "json": {"id": "PA-7K3M-9QX2"}},
        {"status": 201, "json": ["PA-482913"]},
        {"status": 200, "json": {"id": REFERENCE}},
        {"status": 302, "headers": {"Location": "https://example.com/elsewhere"}},
    ],
)
async def test_send_failure_keeps_the_owner_on_the_confirmation(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    answer: dict[str, Any],
) -> None:
    issue_id = await _update_repair(hass)
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, **answer)
    result = await _send(await hass_client(), issue_id)
    assert result["step_id"] == "support"
    assert result["errors"] == {"base": "send_failed"}
    assert result["description_placeholders"]["issue_url"]
    record = (await _failure_store(hass).load())[issue_id]
    assert "sent" not in record


async def test_support_report_field_is_compact_and_bounded(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    await _seed(hass, issue_id, [_event(index) for index in range(16)])
    client = await hass_client()
    menu = await _open(client, issue_id)
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    form = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    assert form["step_id"] == "support_report"
    assert "report" not in (form["description_placeholders"] or {})
    report = report_field(form)
    full = await async_support_report(hass, issue_id)

    assert len(report) <= COMPACT_REPORT_LIMIT < len(full)
    assert report.startswith("```text\n")
    assert report.endswith("\n```")
    assert f"panel_assistant.version: {INTEGRATION_VERSION}" in report
    # The repair's own first failure (0.9.10) is a distinct build Clear error
    # still waits for, so the cap keeps it.
    assert "events.count: 17" in report
    assert "note: 16 earlier events are summarised" in report
    assert report.count("kitchen.local") == 1
    assert "events[*].panel: Kitchen" in report
    # The newest event keeps its reason, traceback tail and warnings.
    assert "events[16].reason: reason number 15" in report
    assert "RuntimeError: failure number 15" in report
    assert "events[16].panel_logs.lines[0]: 11-26" in report
    # Earlier ones keep time, kind, reason, target and their distinct last line.
    assert "events[4].at: 2026-11-26T10:03:00+00:00" in report
    assert "events[4].reason: reason number 3" in report
    assert "events[4].target_version: 1.0.3" in report
    assert "events[4].exception_final_line: RuntimeError: failure number 3" in report
    assert "events[4].panel_logs" not in report
    for index in range(16):
        assert f"RuntimeError: failure number {index}" in full

    assert (await _step(client, form["flow_id"], {}))["type"] == "menu"


async def test_an_oversized_newest_event_is_trimmed_from_the_front(
    hass: HomeAssistant, repairs_ready: None, hass_client: Any
) -> None:
    issue_id = await _update_repair(hass)
    newest = _event(1, log_bytes=80 * 1024)
    await _seed(hass, issue_id, [_event(0), newest])
    client = await hass_client()
    menu = await _open(client, issue_id)
    await _step(client, menu["flow_id"], {"next_step_id": "support"})
    form = await _step(client, menu["flow_id"], {"how_to_report": "manual"})
    report = report_field(form)

    assert len(report) <= COMPACT_REPORT_LIMIT
    assert "panel log and traceback were shortened by" in report
    # The first event is the real failure that raised the Repair.
    assert "events[2].reason: reason number 1" in report
    assert "RuntimeError: failure number 1" in report
    # The newest warnings survive; only the oldest lines were dropped.
    lines = newest["panel_logs"]["lines"]
    assert lines[-1] in report
    assert lines[0] not in report
    assert newest["panel_logs"]["lines"][-1] in await async_support_report(
        hass, issue_id
    )
    assert lines[0] in await async_support_report(hass, issue_id)


async def test_send_never_follows_a_redirect(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    """The report goes only to the endpoint the confirmation names."""
    issue_id = await _update_repair(hass)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    seen: list[Any] = []
    match = aioclient_mock.match_request

    async def spy(method: str, url: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("allow_redirects"))
        return await match(method, url, **kwargs)

    # The integration's shared session was bound to the mocker at setup.
    object.__setattr__(async_get_clientsession(hass), "_request", spy)
    sent = await _send(await hass_client(), issue_id)
    assert sent["step_id"] == "report_sent"
    assert seen == [False]


async def test_simultaneous_confirmations_upload_once_and_share_the_reference(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    issue_id = await _update_repair(hass)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def held(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        entered.set()
        await release.wait()
        return AiohttpClientMockResponse(
            method, url, status=201, json={"id": REFERENCE, "received": "x"}
        )

    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, side_effect=held)
    client = await hass_client()
    menus = [await _open(client, issue_id) for _ in range(2)]
    for menu in menus:
        await _step(client, menu["flow_id"], {"next_step_id": "support"})
    confirms = [
        asyncio.ensure_future(_step(client, menu["flow_id"], {})) for menu in menus
    ]
    await entered.wait()
    # Both dialogs are waiting on the upload before it answers.
    await asyncio.sleep(0.1)
    release.set()
    results = await asyncio.gather(*confirms)
    assert [result["step_id"] for result in results] == ["report_sent"] * 2
    assert {result["description_placeholders"]["reference"] for result in results} == {
        REFERENCE
    }
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_closed_dialog_still_records_the_upload(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    """A report stored upstream keeps its reference even if no dialog waits."""
    issue_id = await _update_repair(hass)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def held(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        entered.set()
        await release.wait()
        return AiohttpClientMockResponse(
            method, url, status=201, json={"id": REFERENCE, "received": "x"}
        )

    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, side_effect=held)
    flow = InstallerFailureFlow()
    flow.hass = hass
    bind_issue(flow, issue_id)
    # The confirmation was shown for this report.
    await flow.async_step_support()
    # The step's wait is cancelled (dialog gone, Core stopping the flow).
    confirm = asyncio.ensure_future(flow._async_send_report())
    await entered.wait()
    confirm.cancel()
    release.set()
    await hass.async_block_till_done()
    assert confirm.cancelled()
    record = (await _failure_store(hass).load())[issue_id]
    assert list(record["sent"].values()) == [REFERENCE]
    again = await _send(await hass_client(), issue_id)
    assert again["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_late_upload_of_an_older_report_keeps_the_newer_reference(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    """Uploads of two reports finish out of order; each keeps its own reference."""
    issue_id = await _update_repair(hass)
    older, newer = "PA-111111", "PA-222222"
    entered = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]
    calls = 0

    async def held(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        nonlocal calls
        index = calls
        calls += 1
        entered[index].set()
        await release[index].wait()
        reference = (older, newer)[index]
        return AiohttpClientMockResponse(
            method, url, status=201, json={"id": reference, "received": "x"}
        )

    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, side_effect=held)
    client = await hass_client()

    async def confirm() -> asyncio.Future[dict[str, Any]]:
        menu = await _open(client, issue_id)
        await _step(client, menu["flow_id"], {"next_step_id": "support"})
        return asyncio.ensure_future(_step(client, menu["flow_id"], {}))

    first = await confirm()
    await entered[0].wait()
    await _seed(hass, issue_id, [_event(1)])
    second = await confirm()
    await entered[1].wait()
    release[1].set()
    assert (await second)["description_placeholders"]["reference"] == newer
    release[0].set()
    assert (await first)["description_placeholders"]["reference"] == older
    await hass.async_block_till_done()

    # The current report still shows its own reference, with no third upload.
    again = await _send(client, issue_id)
    assert again["description_placeholders"]["reference"] == newer
    assert len(aioclient_mock.mock_calls) == 2


@pytest.mark.parametrize("how", ["automatic", "manual"])
async def test_a_report_cleared_in_another_dialog_is_never_sent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    how: str,
) -> None:
    issue_id = await _update_repair(hass)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    client = await hass_client()
    sender = await _open(client, issue_id)
    clearer = await _open(client, issue_id)
    await _step(client, sender["flow_id"], {"next_step_id": "support"})
    await _step(client, clearer["flow_id"], {"next_step_id": "clear_error"})
    cleared = await _step(client, clearer["flow_id"], {})
    assert cleared["type"] == "create_entry"

    result = await _step(client, sender["flow_id"], {"how_to_report": how})
    assert result["type"] == "create_entry"
    assert aioclient_mock.mock_calls == []
    assert issue_id not in await _failure_store(hass).load()


async def test_a_stale_confirmation_never_sends_a_newer_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    """A Send opened for a cleared report cannot send the failure that replaced it."""
    issue_id = await _update_repair(hass)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    client = await hass_client()
    stale = await _open(client, issue_id)
    await _step(client, stale["flow_id"], {"next_step_id": "support"})
    await async_clear_failure(hass, issue_id)
    entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
    await async_record_update_failure(
        hass, entry_id, "Kitchen", "0.9.11", RuntimeError("a newer failure")
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    result = await _step(client, stale["flow_id"], {})
    assert result["type"] == "menu"
    assert aioclient_mock.mock_calls == []
    # The replacement Repair keeps its report and can still be sent on purpose.
    newer = (await _open(client, issue_id))["flow_id"]
    await _step(client, newer, {"next_step_id": "support"})
    assert "a newer failure" in report_field(
        await _step(client, newer, {"how_to_report": "manual"})
    )
    sent = await _send(client, issue_id)
    assert sent["step_id"] == "report_sent"
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_stale_confirmation_never_sends_an_identical_repeat(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    freezer: Any,
) -> None:
    """A cleared error that recurs identically is a new Repair to confirm."""
    # The frozen clock gives the repeat the same recorded time, so the same report.
    assert freezer is not None
    issue_id = await _update_repair(hass)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    client = await hass_client()
    stale = await _open(client, issue_id)
    await _step(client, stale["flow_id"], {"next_step_id": "support"})
    confirmed = await async_support_report_upload(hass, issue_id)
    await async_clear_failure(hass, issue_id)
    entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
    await async_record_update_failure(
        hass, entry_id, "Kitchen", "0.9.10", RuntimeError("download failed")
    )
    # The repeat's report is byte for byte the one the stale dialog confirmed.
    assert await async_support_report_upload(hass, issue_id) == confirmed

    result = await _step(client, stale["flow_id"], {})
    assert result["type"] == "menu"
    assert aioclient_mock.mock_calls == []
    sent = await _send(client, issue_id)
    assert sent["step_id"] == "report_sent"
    assert len(aioclient_mock.mock_calls) == 1


async def test_a_clear_and_repeat_during_the_confirmation_read_is_never_sent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
    freezer: Any,
) -> None:
    """The confirmation reads its report and Repair generation in one snapshot."""
    assert freezer is not None
    issue_id = await _update_repair(hass)
    entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    store = _failure_store(hass)
    real_lock = store.lock
    armed = False

    async def clear_and_repeat() -> None:
        await async_clear_failure(hass, issue_id)
        await async_record_update_failure(
            hass, entry_id, "Kitchen", "0.9.10", RuntimeError("download failed")
        )

    class RacingLock:
        """The real lock; the first release while armed lets a Clear and repeat in."""

        async def __aenter__(self) -> None:
            await real_lock.acquire()

        async def __aexit__(self, *exc: object) -> None:
            nonlocal armed
            real_lock.release()
            if armed:
                armed = False
                await clear_and_repeat()

    client = await hass_client()
    stale = await _open(client, issue_id)
    store.lock = RacingLock()  # type: ignore[assignment]
    armed = True
    await _step(client, stale["flow_id"], {"next_step_id": "support"})
    store.lock = real_lock
    assert not armed

    result = await _step(client, stale["flow_id"], {})
    assert result["type"] == "menu"
    assert aioclient_mock.mock_calls == []


async def test_sent_report_keeps_its_receipt_when_storage_is_read_only(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    issue_id = await _update_repair(hass)
    _failure_store(hass).store.make_read_only()
    aioclient_mock.post(SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE})
    client = await hass_client()

    for _ in range(2):
        result = await _send(client, issue_id)
        assert result["step_id"] == "report_sent"
        assert result["description_placeholders"]["reference"] == REFERENCE

    assert len(aioclient_mock.mock_calls) == 1


async def test_send_opens_with_the_panel_section_and_survives_its_status_moving(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    repairs_ready: None,
    hass_client: Any,
) -> None:
    """The cached status and its age change with every poll; Send still sends.

    The confirmation is bound to the saved failure only, so a poll between
    confirming and Submit neither blocks the send nor gives it a new reference.
    """
    issue_id = await _update_repair(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    # The worst-case failure record, so the copy must still fit one issue.
    await _seed(
        hass,
        issue_id,
        [{**_event(index), "entry_id": entry.entry_id} for index in range(16)],
    )
    taken = dt_util.utcnow() - timedelta(seconds=30)
    coordinator = SimpleNamespace(
        data=PanelSnapshot(
            health=PanelHealth("1.0.5", "kitchen", "1", "cfg", discovery_id=DID),
            # As the app reports its hardware: serial and network addresses.
            status=parse_status_response(
                '{"warnings":[],"capabilities":[],"panel_assistant_hardware":'
                f'{{"firmware":"2.6.8","android_release":"11","serial_number":'
                f'"{SERIAL}","network_macs":["{MAC}"]}}}}'
            ),
            status_error=None,
        ),
        last_update_success=True,
        last_update_success_time=taken,
        reachable=True,
        connected=True,
    )
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    aioclient_mock.post(
        SUPPORT_REPORT_SEND_URL, status=201, json={"id": REFERENCE, "received": "x"}
    )
    client = await hass_client()
    menu = await _open(client, issue_id)
    confirm = await _step(client, menu["flow_id"], {"next_step_id": "support"})
    assert confirm["step_id"] == "support"
    # A poll answers between the confirmation and Submit.
    coordinator.data = replace(
        coordinator.data, health=replace(coordinator.data.health, version="1.0.6")
    )
    polled = coordinator.last_update_success_time = dt_util.utcnow()
    sent = await _step(client, menu["flow_id"], {})

    assert sent["step_id"] == "report_sent"
    assert len(aioclient_mock.mock_calls) == 1
    text = aioclient_mock.mock_calls[0][2].decode("utf-8")
    assert text.index("repair.issue_id") < text.index("panel.health")
    assert text.index("panel.health") < text.index("events[0]")
    # Sent reports keep the identifiers that reconcile reports about one panel.
    assert f"panel.health.discovery_id: {DID}" in text
    assert f"panel_assistant_hardware.serial_number: {SERIAL}" in text
    assert f"panel_assistant_hardware.network_macs[0]: {MAC}" in text
    assert "panel.address.stored: kitchen.local" in text
    assert "panel.health.version: 1.0.6" in text
    assert f"panel.snapshot_taken: {polled.isoformat()}" in text
    assert re.search(r"^panel\.snapshot_age_seconds: \d+$", text, re.MULTILINE)
    # A newer poll is not a new report: the same reference, no second upload.
    coordinator.last_update_success_time = dt_util.utcnow() + timedelta(seconds=5)
    again = await _send(client, issue_id)
    assert again["description_placeholders"]["reference"] == REFERENCE
    assert len(aioclient_mock.mock_calls) == 1

    # The copy, meant for public pasting, hides them.
    copy_menu = await _open(client, issue_id)
    await _step(client, copy_menu["flow_id"], {"next_step_id": "support"})
    copy = await _step(client, copy_menu["flow_id"], {"how_to_report": "manual"})
    report = report_field(copy)
    for identifier in (DID, SERIAL, MAC):
        assert identifier not in report
    assert "panel.health.discovery_id: **REDACTED**" in report
    assert "serial_number: **REDACTED**" in report
    assert "panel.address" not in report
    # The panel section does not push the newest event out of the copy.
    assert len(report) <= COMPACT_REPORT_LIMIT
    assert "RuntimeError: failure number 15" in report


async def test_an_install_before_the_panel_was_added_says_it_has_no_panel(
    hass: HomeAssistant, repairs_ready: None
) -> None:
    issue_id = panel_failure_issue_id("install:SERIAL-9")
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="installer_failure_transport_failed",
        data={"key": issue_id},
    )
    await _seed(hass, issue_id, [{"kind": "install", "reason": "install_failed"}])
    text = await async_support_report_upload(hass, issue_id)
    assert "panel.note: No panel in Home Assistant matches this report" in text
