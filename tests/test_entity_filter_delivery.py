"""Dormant filter delivery through accepted Core management sessions."""

import asyncio
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.panel_assistant import transport_sessions
from custom_components.panel_assistant.blob import BlobRegistry, async_get_blobs
from custom_components.panel_assistant.entity_filter_delivery import (
    EntityFilterDelivery,
)
from custom_components.panel_assistant.entity_filter_transport import (
    async_setup_native_filter_transport,
)
from custom_components.panel_assistant.transport_sessions import (
    async_get_sessions,
    async_manage,
)
from tests.test_management import MANAGED, Panel, _connect
from tests.test_transport import WsClientFactory
from tests.test_transport import entry as entry

_FIRST_TARGET = ("b" * 16, "/lovelace", "c" * 64)


@dataclass
class Native:
    hass: HomeAssistant
    panel: Panel
    session: Any
    delivery: EntityFilterDelivery


@pytest.fixture
async def native(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> Native:
    async_setup_native_filter_transport(hass, entry_ids=frozenset({entry.entry_id}))
    panel = await _connect(
        hass, hass_ws_client, hass_read_only_access_token, [*MANAGED, "entity_filter"]
    )
    assert "entity_filter" in panel.result["capabilities"]
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    return Native(hass, panel, session, EntityFilterDelivery(hass, session))


def _hash(ids: list[str]) -> str:
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16]


def _large_ids() -> list[str]:
    return [f"sensor.long_filter_entity_{number:05}" for number in range(10_000)]


async def _quiet(panel: Panel) -> None:
    """A subsequent Core response must arrive without an intervening command."""
    await panel.client.send_json_auto_id({"type": "ping"})
    async with asyncio.timeout(5):
        message = await panel.client.receive_json()
    assert message["type"] == "pong", message


async def test_normalized_inline_empty_and_release_have_native_envelopes(
    native: Native,
) -> None:
    before = native.session.filter_status = {"diagnostic": "unchanged"}
    for supplied, expected in (
        ([" sensor.z ", "sensor.a", "sensor.z", ""], ["sensor.a", "sensor.z"]),
        ([], []),
    ):
        applying = asyncio.create_task(
            native.delivery.async_apply(supplied, current=lambda: True)
        )
        event = await native.panel.manage()
        assert event["op"] == "entity_filter.apply"
        assert event["args"] == {"hash": _hash(expected), "entity_ids": expected}
        assert event["command_id"] and event["deadline_ms"] > 0
        assert (await native.panel.answer(event, "applied", result={"pending": False}))[
            "success"
        ]
        result = await applying
        assert (result.status, result.reason, result.filter_hash, result.pending) == (
            "applied",
            None,
            _hash(expected),
            False,
        )
    releasing = asyncio.create_task(native.delivery.async_release(current=lambda: True))
    event = await native.panel.manage()
    assert (event["op"], event["args"]) == ("entity_filter.release", {})
    await native.panel.answer(event, "applied", result={"pending": True})
    result = await releasing
    assert (result.status, result.reason, result.filter_hash, result.pending) == (
        "applied",
        None,
        None,
        True,
    )
    assert native.session.filter_status is before


@pytest.mark.parametrize(
    "body", [{}, {"pending": 0}, {"pending": "false"}, {"pending": False, "extra": 1}]
)
async def test_applied_requires_exact_boolean_pending(
    native: Native, body: Any
) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(["sensor.a"], current=lambda: True)
    )
    event = await native.panel.manage()
    await native.panel.answer(event, "applied", result=body)
    result = await applying
    assert (result.status, result.reason, result.pending) == (
        "unavailable",
        "invalid_result",
        None,
    )


async def test_one_outstanding_and_last_emitted_operation_dedup(native: Native) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(["sensor.a"], current=lambda: True)
    )
    event = await native.panel.manage()
    busy = await native.delivery.async_apply(["sensor.b"], current=lambda: True)
    assert (busy.status, busy.reason) == ("unavailable", "busy")
    await _quiet(native.panel)
    await native.panel.answer(event, "applied", result={"pending": True})
    assert (await applying).pending is True
    repeated = await native.delivery.async_apply(["sensor.a"], current=lambda: True)
    assert (repeated.status, repeated.reason) == ("already_sent", None)
    await _quiet(native.panel)
    # A rejected concurrent call was never emitted and remains eligible.
    for ids in (["sensor.b"], ["sensor.a"]):
        changed = asyncio.create_task(
            native.delivery.async_apply(ids, current=lambda: True)
        )
        event = await native.panel.manage()
        assert event["args"]["entity_ids"] == ids
        await native.panel.answer(event, "applied", result={"pending": False})
        assert (await changed).status == "applied"


async def test_refused_first_set_does_not_suppress_ordinary_same_hash_apply(
    native: Native,
) -> None:
    ids = ["sensor.a"]
    ordinary_args = {"hash": _hash(ids), "entity_ids": ids}
    first_offer = asyncio.create_task(
        native.delivery.async_apply(
            ids, current=lambda: True, first_set_target=_FIRST_TARGET
        )
    )
    event = await native.panel.manage()
    assert event["op"] == "entity_filter.apply"
    assert event["args"]["hash"] == ordinary_args["hash"]
    assert "first_set_target" in event["args"]
    await native.panel.answer(event, "refused", code="not_commandable")
    assert (await first_offer).reason == "not_commandable"
    async with asyncio.timeout(5):
        repeated = await native.delivery.async_apply(
            ids, current=lambda: True, first_set_target=_FIRST_TARGET
        )
    assert repeated.status == "already_sent"
    await _quiet(native.panel)

    ordinary_offer = asyncio.create_task(
        native.delivery.async_apply(ids, current=lambda: True)
    )
    event = await native.panel.manage()
    assert (event["op"], event["args"]) == ("entity_filter.apply", ordinary_args)
    await native.panel.answer(event, "applied", result={"pending": False})
    assert (await ordinary_offer).status == "applied"


async def test_first_offer_tracks_the_exact_consumed_render(native: Native) -> None:
    ids = ["sensor.a"]
    for consumption in ("render-a", "render-b"):
        offered = asyncio.create_task(
            native.delivery.async_apply(
                ids,
                current=lambda: True,
                first_set_target=_FIRST_TARGET,
                consumption=consumption,
            )
        )
        event = await native.panel.manage()
        assert event["args"]["consumption"] == consumption
        assert event["args"]["entity_ids"] == ids
        await native.panel.answer(event, "refused", code="not_commandable")
        assert (await offered).reason == "not_commandable"
        repeated = await native.delivery.async_apply(
            ids,
            current=lambda: True,
            first_set_target=_FIRST_TARGET,
            consumption=consumption,
        )
        assert repeated.status == "already_sent"
        await _quiet(native.panel)


@pytest.mark.parametrize("consumption", ["", "x" * 129, "a/b", True])
async def test_invalid_consumed_render_never_emits(
    native: Native, consumption: Any
) -> None:
    result = await native.delivery.async_apply(
        ["sensor.a"],
        current=lambda: True,
        first_set_target=_FIRST_TARGET,
        consumption=consumption,
    )
    assert (result.status, result.reason) == ("unavailable", "invalid_consumption")
    await _quiet(native.panel)


async def test_consumption_cannot_guard_an_ordinary_handover(native: Native) -> None:
    result = await native.delivery.async_apply(
        ["sensor.a"], current=lambda: True, consumption="render-a"
    )
    assert (result.status, result.reason) == ("unavailable", "invalid_consumption")
    await _quiet(native.panel)


async def test_apply_requires_offered_capability_and_exact_owner_authorization(
    hass: HomeAssistant,
    entry: Any,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    panel = await _connect(hass, hass_ws_client, hass_read_only_access_token, MANAGED)
    session = async_get_sessions(hass).get(entry.entry_id)
    assert session is not None
    assert "entity_filter" not in session.capabilities
    delivery = EntityFilterDelivery(hass, session)
    result = await delivery.async_apply(["sensor.a"], current=lambda: True)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    await _quiet(panel)


async def test_truthy_owner_response_cannot_authorize_delivery(native: Native) -> None:
    result = await native.delivery.async_apply(["sensor.a"], current=lambda: 1)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    await _quiet(native.panel)


@pytest.mark.parametrize("fence", ["owner", "token", "connection", "user"])
async def test_preparation_rechecks_original_owner_and_session_identity(
    native: Native, monkeypatch: pytest.MonkeyPatch, fence: str
) -> None:
    prepared = asyncio.Event()
    resume = asyncio.Event()
    original_executor = native.hass.async_add_executor_job
    owner_current = True

    async def paused_executor(target: Callable[..., Any], *args: Any) -> Any:
        result = await original_executor(target, *args)
        prepared.set()
        await resume.wait()
        return result

    monkeypatch.setattr(native.hass, "async_add_executor_job", paused_executor)
    applying = asyncio.create_task(
        native.delivery.async_apply(["sensor.a"], current=lambda: owner_current)
    )
    async with asyncio.timeout(5):
        await prepared.wait()
    attribute = {"token": "token", "connection": "connection", "user": "user_id"}.get(
        fence
    )
    previous = getattr(native.session, attribute) if attribute else None
    if attribute:
        setattr(native.session, attribute, object() if fence == "connection" else "new")
    else:
        owner_current = False
    resume.set()
    try:
        result = await applying
    finally:
        if attribute:
            setattr(native.session, attribute, previous)
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    await _quiet(native.panel)


async def test_replaced_accepted_connection_cannot_receive_old_delivery(
    native: Native,
    hass_ws_client: WsClientFactory,
    hass_read_only_access_token: str,
) -> None:
    replacement = await _connect(
        native.hass,
        hass_ws_client,
        hass_read_only_access_token,
        [*MANAGED, "entity_filter"],
    )
    assert replacement.token != native.panel.token
    result = await native.delivery.async_apply(["sensor.a"], current=lambda: True)
    assert result.status == "unavailable"
    await _quiet(replacement)


async def test_large_filter_is_checked_one_use_json_array_blob(
    native: Native, hass_client: Any, hass_read_only_access_token: str
) -> None:
    reader = await hass_client(hass_read_only_access_token)
    administrator = await hass_client()
    ids = _large_ids()
    applying = asyncio.create_task(
        native.delivery.async_apply(ids, current=lambda: True)
    )
    event = await native.panel.manage()
    assert event["op"] == "entity_filter.apply"
    assert set(event["args"]) == {"hash", "blob"}
    reference = event["args"]["blob"]
    assert (await administrator.get(reference["url"])).status == 404
    response = await reader.get(reference["url"])
    assert response.status == 200
    data = await response.read()
    assert data == json.dumps(ids, separators=(",", ":")).encode()
    assert reference == {
        "url": reference["url"],
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "type": "application/json",
    }
    assert event["args"]["hash"] == _hash(ids)
    assert len(data) > 256 * 1024
    assert (await reader.get(reference["url"])).status == 404
    await native.panel.answer(event, "applied", result={"pending": False})
    assert (await applying).status == "applied"
    assert not async_get_blobs(native.hass)._transfers


@pytest.mark.parametrize("extra_bytes", [0, 1])
@pytest.mark.parametrize(
    ("first_set_target", "consumption"),
    [(None, None), (_FIRST_TARGET, None), (_FIRST_TARGET, "render-a")],
    ids=["ordinary", "first", "consumed-first"],
)
async def test_inline_limit_counts_complete_encoded_arguments(
    native: Native,
    hass_client: Any,
    hass_read_only_access_token: str,
    extra_bytes: int,
    first_set_target: tuple[str, str, str] | None,
    consumption: str | None,
) -> None:
    ids = [f"sensor.{number:05}_" + "x" * 242 for number in range(1015)]
    ids.append("sensor.z")
    suffix = {}
    if consumption is not None:
        suffix["consumption"] = consumption
    if first_set_target is not None:
        instance, path, custody_hash = first_set_target
        suffix["first_set_target"] = {
            "instance": instance,
            "path": path,
            "custody_hash": custody_hash,
        }

    def native_size(args: dict[str, Any]) -> int:
        # Android JSONObject inserts an escape byte before the path slash.
        encoded = json.dumps(args, separators=(",", ":")).encode()
        return len(encoded) + encoded.count(b"/")

    placeholder = {"hash": "0" * 16, "entity_ids": ids, **suffix}
    missing = 256 * 1024 - native_size(placeholder)
    ids[-1] += "x" * (missing + extra_bytes)
    expected = {"hash": _hash(ids), "entity_ids": ids, **suffix}
    assert native_size(expected) == 256 * 1024 + extra_bytes
    applying = asyncio.create_task(
        native.delivery.async_apply(
            ids,
            current=lambda: True,
            first_set_target=first_set_target,
            consumption=consumption,
        )
    )
    event = await native.panel.manage()
    if extra_bytes:
        blob = event["args"].get("blob")
        assert blob is not None
        assert event["args"] == {"hash": expected["hash"], "blob": blob, **suffix}
        reader = await hass_client(hass_read_only_access_token)
        response = await reader.get(blob["url"])
        assert response.status == 200
        assert await response.read() == json.dumps(ids, separators=(",", ":")).encode()
    else:
        assert event["args"] == expected
    await native.panel.answer(event, "applied", result={"pending": False})
    assert (await applying).status == "applied"
    assert not async_get_blobs(native.hass)._transfers


async def test_owner_loss_after_blob_mint_discards_unemitted_bytes(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_current = True
    references = []
    original_download = BlobRegistry.download

    def lose_owner(registry: BlobRegistry, *args: Any, **kwargs: Any) -> Any:
        nonlocal owner_current
        result = original_download(registry, *args, **kwargs)
        references.append(result[1])
        owner_current = False
        return result

    monkeypatch.setattr(BlobRegistry, "download", lose_owner)
    result = await native.delivery.async_apply(
        _large_ids(), current=lambda: owner_current
    )
    assert references
    assert (result.status, result.reason) == (
        "unavailable",
        "identity_or_permission_changed",
    )
    assert not async_get_blobs(native.hass)._transfers
    await _quiet(native.panel)


async def test_cancelled_emission_keeps_blob_until_late_native_result(
    native: Native, hass_client: Any, hass_read_only_access_token: str
) -> None:
    reader = await hass_client(hass_read_only_access_token)
    applying = asyncio.create_task(
        native.delivery.async_apply(_large_ids(), current=lambda: True)
    )
    event = await native.panel.manage()
    reference = event["args"]["blob"]
    applying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await applying
    assert event["command_id"] in native.session.late
    assert async_get_blobs(native.hass)._transfers
    response = await reader.get(reference["url"])
    assert response.status == 200
    assert hashlib.sha256(await response.read()).hexdigest() == reference["sha256"]
    repeated = await native.delivery.async_release(current=lambda: True)
    assert (repeated.status, repeated.reason) == ("unavailable", "busy")
    await _quiet(native.panel)
    assert (await native.panel.answer(event, "applied", result={"pending": True}))[
        "success"
    ]
    assert event["command_id"] not in native.session.late
    assert not async_get_blobs(native.hass)._transfers
    repeated = await native.delivery.async_apply(_large_ids(), current=lambda: True)
    assert repeated.status == "already_sent"
    releasing = asyncio.create_task(native.delivery.async_release(current=lambda: True))
    release = await native.panel.manage()
    assert release["op"] == "entity_filter.release"
    await native.panel.answer(release, "applied", result={"pending": False})
    assert (await releasing).status == "applied"


async def test_unknown_command_disables_changed_operations_for_captured_session(
    native: Native,
) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(["sensor.a"], current=lambda: True)
    )
    event = await native.panel.manage()
    await native.panel.answer(event, "failed", code="unknown_command")
    result = await applying
    assert (result.status, result.reason) == ("unavailable", "unknown_command")
    for result in (
        await native.delivery.async_apply(["sensor.b"], current=lambda: True),
        await native.delivery.async_release(current=lambda: True),
    ):
        assert (result.status, result.reason) == ("unavailable", "unknown_command")
    await _quiet(native.panel)


async def test_late_unknown_command_disables_cancelled_adapter(native: Native) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(["sensor.a"], current=lambda: True)
    )
    event = await native.panel.manage()
    applying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await applying
    assert event["command_id"] in native.session.late
    assert (await native.panel.answer(event, "failed", code="unknown_command"))[
        "success"
    ]
    result = await native.delivery.async_apply(["sensor.b"], current=lambda: True)
    assert (result.status, result.reason) == ("unavailable", "unknown_command")
    await _quiet(native.panel)


async def test_late_record_eviction_closes_adapter_and_discards_blob(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport_sessions, "MAX_LATE_COMMANDS", 1)
    applying = asyncio.create_task(
        native.delivery.async_apply(_large_ids(), current=lambda: True)
    )
    event = await native.panel.manage()
    applying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await applying
    assert event["command_id"] in native.session.late
    assert async_get_blobs(native.hass)._transfers
    # An unrelated production management caller fills the bounded late table.
    snapshot = asyncio.create_task(
        async_manage(native.hass, native.session, "snapshot")
    )
    reading = await native.panel.manage()
    assert reading["op"] == "snapshot"
    snapshot.cancel()
    with pytest.raises(asyncio.CancelledError):
        await snapshot
    assert event["command_id"] not in native.session.late
    assert reading["command_id"] in native.session.late
    assert not async_get_blobs(native.hass)._transfers
    result = await native.delivery.async_apply(["sensor.b"], current=lambda: True)
    assert (result.status, result.reason) == ("unavailable", "closed")
    await _quiet(native.panel)
    await native.panel.answer(reading, "applied", result={})


async def test_result_then_waiter_cancellation_releases_exact_operation(
    native: Native, monkeypatch: pytest.MonkeyPatch
) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(_large_ids(), current=lambda: True)
    )
    event = await native.panel.manage()
    command = native.session.pending[event["command_id"]]
    connection_class = type(native.session.connection)
    original_send_result = connection_class.send_result
    cancelled_after_outcome = False
    successor: asyncio.Task[Any] | None = None

    def cancel_before_waiter_resumes(connection: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal cancelled_after_outcome, successor
        # Core acknowledges command_result synchronously after setting its result.
        # Cancel here to control scheduling while retaining the actual WS handler.
        if (
            connection is native.session.connection
            and command.future.done()
            and not cancelled_after_outcome
        ):
            cancelled_after_outcome = True
            # This task enters before the canceled waiter resumes its finally.
            successor = asyncio.create_task(
                native.delivery.async_release(current=lambda: True)
            )
            applying.cancel()
        return original_send_result(connection, *args, **kwargs)

    monkeypatch.setattr(connection_class, "send_result", cancel_before_waiter_resumes)
    assert (await native.panel.answer(event, "applied", result={"pending": False}))[
        "success"
    ]
    assert cancelled_after_outcome
    with pytest.raises(asyncio.CancelledError):
        await applying
    assert event["command_id"] not in native.session.pending
    assert event["command_id"] not in native.session.late
    assert not async_get_blobs(native.hass)._transfers
    assert successor is not None
    release = await native.panel.manage()
    assert release["op"] == "entity_filter.release"
    concurrent = await native.delivery.async_apply(["sensor.b"], current=lambda: True)
    assert (concurrent.status, concurrent.reason) == ("unavailable", "busy")
    await native.panel.answer(release, "applied", result={"pending": False})
    assert (await successor).status == "applied"


async def test_pending_session_disconnect_releases_blob_and_waiter(
    native: Native,
) -> None:
    applying = asyncio.create_task(
        native.delivery.async_apply(_large_ids(), current=lambda: True)
    )
    event = await native.panel.manage()
    assert event["command_id"] in native.session.pending
    assert async_get_blobs(native.hass)._transfers
    await native.panel.client.close()
    result = await applying
    assert (result.status, result.reason) == ("unavailable", "panel_unavailable")
    assert native.session.closed_at is not None
    assert not native.session.pending
    assert not native.session.late
    assert not async_get_blobs(native.hass)._transfers
    assert (await native.delivery.async_release(current=lambda: True)).status == (
        "unavailable"
    )
