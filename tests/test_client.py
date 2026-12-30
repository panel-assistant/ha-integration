"""Tests for the read-only ha-paneld client."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError, web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelHealth,
    StagedApk,
    async_panel_clientsession,
    is_newer_stable_version,
    normalize_address,
    parse_health_response,
    parse_panel_install_status,
    parse_staged_apk,
)
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    InvalidAddressError,
    InvalidResponseError,
    PanelSessionRequiredError,
    RequestRefusedError,
    StagingUnavailableError,
    UpdateApprovalRequiredError,
    UpdateBusyError,
    UpdateRejectedError,
    UploadDisabledError,
)
from custom_components.panel_assistant.const import (
    CONF_REST_API_FALLBACK,
    CONF_TRANSPORT_USER_ID,
    DOMAIN,
    MAX_HEALTH_RESPONSE_BYTES,
    MAX_STATUS_CAPABILITIES,
    MAX_STATUS_RESPONSE_BYTES,
    MAX_STATUS_WARNING_LENGTH,
    MAX_STATUS_WARNINGS,
)
from custom_components.panel_assistant.status import parse_status_response

from .http_fakes import FakeResponse, FakeSession
from .test_native import DID, panel_patches

FIXTURE_DIRECTORY = Path(__file__).parent / "fixtures"
HEALTH_FIXTURE = FIXTURE_DIRECTORY / "health.txt"
STATUS_FIXTURE = FIXTURE_DIRECTORY / "status.json"


def _session(
    *, status: int = 200, body: bytes = b"", error: Exception | None = None
) -> FakeSession:
    return FakeSession(FakeResponse(status, body, split=True), error=error)


def test_normalize_address() -> None:
    """Addresses are stored without schemes and with explicit non-default ports."""
    assert normalize_address(" PANEL.local ").stored_value == "panel.local"
    assert normalize_address("192.0.2.1:9999").stored_value == "192.0.2.1:9999"
    assert normalize_address("[fd00::1]").stored_value == "[fd00::1]"
    assert normalize_address("[fd00::1]:9999").stored_value == "[fd00::1]:9999"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://panel.local",
        "panel.local/path",
        "user@panel.local",
        "panel local",
        "panel.local:",
        "panel.local:0",
        "wall^panel",
        "wall^panel:9999",
        "panel<1>.local",
        "panel\u200b.local",
    ],
)
def test_reject_invalid_address(value: str) -> None:
    """URLs, paths, credentials and whitespace are not panel addresses."""
    with pytest.raises(InvalidAddressError):
        normalize_address(value)


@pytest.mark.parametrize(
    ("value", "stored"),
    [
        ("192.168.1.20", "192.168.1.20"),
        ("fd00::1", "[fd00::1]"),
        ("[fe80::1%eth0]", "[fe80::1%eth0]"),
        ("wall_panel.local", "wall_panel.local"),
        ("KÜCHE.local", "küche.local"),
        ("küche.local:9999", "küche.local:9999"),
    ],
)
def test_usable_addresses_stay_accepted(value: str, stored: str) -> None:
    """Every kind of name a panel can have keeps working."""
    address = normalize_address(value)
    assert address.stored_value == stored
    assert address.base_url.scheme == "http"


def test_parse_health_fixture() -> None:
    """The replay fixture follows the exact Android health contract."""
    health = parse_health_response(HEALTH_FIXTURE.read_text(encoding="utf-8"))
    assert health.version == "0.9.0"
    assert health.panel_id == "alpha"
    assert health.build == "1000"
    assert health.config_hash == "1a2b3c4d"
    assert health.ha_state == "normal"


@pytest.mark.parametrize(
    "token, expected",
    [
        ("", False),
        ("setup_complete=0", False),
        ("setup_complete=1", True),
        ("setup_complete=true", False),
        ("setup_complete=2", False),
    ],
)
def test_health_requires_explicit_durable_setup_completion(
    token: str, expected: bool
) -> None:
    health = parse_health_response(
        f"ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd {token}".strip()
    )
    assert health.setup_complete is expected


def test_restart_health_token_is_bounded_optional_status() -> None:
    base = "ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd"
    assert parse_health_response(
        base + " pa_restarting=app,update,45000\n"
    ).restart == ("app", "update", 45000)
    for token in (
        "app,update,0",
        "app,unknown,45000",
        "panel,reboot,300001",
        "app,update,1x",
    ):
        assert parse_health_response(base + f" pa_restarting={token}\n").restart is None


def test_parser_ignores_future_tokens_and_values() -> None:
    """Additive health tokens do not invalidate an otherwise stable response."""
    health = parse_health_response(
        "ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd "
        "ha=future_state ha_src=future_source future=value ha_refused=1\n"
    )
    assert health.panel_id == "test"
    assert health.ha_state is None


def test_parser_accepts_current_android_network_suffix() -> None:
    """Current unconsumed Android health fields remain additive and harmless."""
    health = parse_health_response(
        "ha-paneld 0.9.7-rc3 panel=test_panel build=1725312345678 "
        "cfg=0123abcd ha=normal ha_net=healthy ha_resp=warning "
        "ha_net_p95=4200 ha_net_n=30 ha_net_miss=3 ha_net_age=4000\n"
    )

    assert health == PanelHealth(
        version="0.9.7-rc3",
        panel_id="test_panel",
        build="1725312345678",
        config_hash="0123abcd",
        ha_state="normal",
    )


# The longest line the app can produce: every optional token present at its
# widest (LocalAdminEndpointTest renders the same line from the app's own token
# builders). Over 512 bytes, the bound this replaces (PMARCH-18).
LONGEST_HEALTH = (
    "ha-paneld 1.0.0-preview1 panel=" + "p" * 63 + " build=1725312345678 cfg=0123abcd"
    f" did={'a' * 64} identity=install legacy_did={'b' * 64}"
    " pkg=io.panelassistant.android vc=2147483647 proto=999-999"
    " ha=connection_lost ha_src=native ha_refused=1 ha_reason=host_reboot"
    " ha_elapsed_ms=9999999999 ha_expected_ms=9999999999 ha_grace_ms=9999999999"
    " ha_net=critical ha_net_cause=latency ha_resp=critical ha_net_p95=9999999"
    " ha_net_n=9999999 ha_net_miss=9999999 ha_net_age=9999999999"
    " pa_restarting=panel,recovery,999999 pa_notice=1\n"
)


def test_parser_accepts_the_longest_line_the_app_produces() -> None:
    """A restart notice on a panel with a long ID is read, not refused."""
    assert len(LONGEST_HEALTH) > 512

    health = parse_health_response(LONGEST_HEALTH)

    assert health.panel_id == "p" * 63
    assert health.discovery_id == "a" * 64
    assert health.legacy_discovery_id == "b" * 64


def test_parser_still_bounds_the_line() -> None:
    """The bound still holds one byte past it."""
    padding = " x=" + "y" * (MAX_HEALTH_RESPONSE_BYTES - len(LONGEST_HEALTH) - 3)
    at_bound = LONGEST_HEALTH[:-1] + padding + "\n"
    assert len(at_bound) == MAX_HEALTH_RESPONSE_BYTES
    parse_health_response(at_bound)

    with pytest.raises(InvalidResponseError):
        parse_health_response(LONGEST_HEALTH[:-1] + padding + "y\n")


def test_parser_accepts_the_bounded_panel_assistant_discovery_id() -> None:
    """The new Android identity is consumed only after its strict grammar passes."""
    discovery_id = "a" * 64

    health = parse_health_response(
        "ha-paneld 0.9.7-rc4 panel=test_panel build=1725312345678 "
        f"cfg=0123abcd did={discovery_id}\n"
    )

    assert health.discovery_id == discovery_id


@pytest.mark.parametrize("discovery_id", ["A" * 64, "a" * 63, "a" * 65, "not-a-id"])
def test_parser_rejects_malformed_panel_assistant_discovery_id(
    discovery_id: str,
) -> None:
    """Malformed identity tokens cannot reach the config flow or diagnostics."""
    with pytest.raises(InvalidResponseError):
        parse_health_response(
            "ha-paneld 0.9.7-rc4 panel=test_panel build=1725312345678 "
            f"cfg=0123abcd did={discovery_id}\n"
        )


def test_parser_accepts_metadata_boundaries_and_build_fallback() -> None:
    """The response envelope, version limit and Android fallback remain valid."""
    version = f"1.2.3-{'a' * 57}"
    health = parse_health_response(
        f"ha-paneld {version} panel=test build={version} cfg=0123abcd"
    )
    assert health == PanelHealth(version, "test", version, "0123abcd")

    legacy_panel_id = "a" * 469
    legacy_health = parse_health_response(
        f"ha-paneld 0.0.0 panel={legacy_panel_id} build=0 cfg=0123abcd"
    )
    assert legacy_health == PanelHealth("0.0.0", legacy_panel_id, "0", "0123abcd")

    maximum_install_time = str(2**63 - 1)
    timestamp_health = parse_health_response(
        f"ha-paneld 1.2.3 panel=test build={maximum_install_time} cfg=0123abcd"
    )
    assert timestamp_health.build == maximum_install_time


@pytest.mark.parametrize(
    "duplicate",
    [
        "panel=other",
        "build=5678",
        "cfg=89abcdef",
        f"did={'a' * 64} did={'a' * 64}",
        "ha=normal ha=starting",
        "ha_net=healthy ha_net=warning",
    ],
)
def test_parser_rejects_duplicate_known_fields(duplicate: str) -> None:
    """Consumed fields cannot carry an order-dependent second value."""
    body = f"ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd {duplicate}"

    with pytest.raises(InvalidResponseError):
        parse_health_response(body)


@pytest.mark.parametrize("suffix", ["future", "future=", "=value"])
def test_parser_rejects_malformed_suffix_tokens(suffix: str) -> None:
    """Every additive suffix remains an explicit key-value token."""
    body = f"ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd {suffix}"

    with pytest.raises(InvalidResponseError):
        parse_health_response(body)


@pytest.mark.parametrize(
    "body",
    [
        "ha-paneld 1.2.3 panel=Test-Panel build=1234 cfg=0123abcd",
        f"ha-paneld 1.2.3 panel={'a' * 1000} build=1234 cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test build=arbitrary cfg=0123abcd",
        f"ha-paneld 1.2.3 panel=test build=1.2.3-{'a' * 58} cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test build=9223372036854775808 cfg=0123abcd",
    ],
)
def test_parser_rejects_metadata_outside_android_bounds(body: str) -> None:
    """Registry-facing metadata must match the current Android producer bounds."""
    with pytest.raises(InvalidResponseError):
        parse_health_response(body)


@pytest.mark.parametrize(
    "version",
    ["1.2.3", "1.2.3-rc4", "1.2", "01.2.3", "0.9.8+abc", f"1.2.3-{'a' * 58}"],
)
def test_parser_accepts_any_version_name_the_producer_can_report(version: str) -> None:
    """A dev build from the signed feed names itself freely, and still connects.

    The build feed admits exactly this version-name shape, so a panel running
    one reports a name that is not SemVer. The browser installer has always
    accepted it; refusing it here made Home Assistant unable to read a panel it
    can already install.
    """
    health = parse_health_response(
        f"ha-paneld {version} panel=test build=1234 cfg=0123abcd"
    )

    assert health.version == version


@pytest.mark.parametrize(
    "version",
    ["1.2.3!", "1.2.3 ", "-1.2.3", "a" * 65, "", "1.2.3\u2014rc1"],
)
def test_parser_still_refuses_a_version_no_producer_can_report(version: str) -> None:
    """The union widened to the producer's bound, not past it."""
    with pytest.raises(InvalidResponseError):
        parse_health_response(f"ha-paneld {version} panel=test build=1234 cfg=0123abcd")


@pytest.mark.parametrize(
    "body",
    [
        "ha-paneld\t1.2.3 panel=test build=1234 cfg=0123abcd",
        "ha-paneld  1.2.3 panel=test build=1234 cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test\x7f build=1234 cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test build=1234\x1b cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd future=value\x00",
        "ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd\nsecond=line",
    ],
)
def test_parser_rejects_control_bearing_lines(body: str) -> None:
    """Control characters cannot reach HA diagnostics or registry metadata."""
    with pytest.raises(InvalidResponseError):
        parse_health_response(body)


@pytest.mark.parametrize(
    "body",
    [
        "ok",
        "other 1.2.3 panel=test build=1234 cfg=0123abcd",
        "ha-paneld 1.2.3 panel=test build=1234",
        "ha-paneld 1.2.3 panel=test build=1234 cfg=not-a-hash",
    ],
)
def test_reject_invalid_health(body: str) -> None:
    """Malformed or non-ha-paneld bodies do not establish identity."""
    with pytest.raises(InvalidResponseError):
        parse_health_response(body)


async def test_client_fetches_canonical_endpoint() -> None:
    """The client uses the versioned health route without redirects."""
    session = _session(body=HEALTH_FIXTURE.read_bytes())
    client = HaPaneldClient(session, normalize_address("panel.local"))  # type: ignore[arg-type]

    health = await client.async_get_health()

    assert health.panel_id == "alpha"
    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/health"
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"] == {"Cache-Control": "no-cache"}


@pytest.mark.parametrize("status", [301, 403, 500])
async def test_client_rejects_non_success(status: int) -> None:
    """Only an HTTP 200 response validates a panel."""
    client = HaPaneldClient(  # type: ignore[arg-type]
        _session(status=status), normalize_address("panel.local")
    )
    with pytest.raises(CannotConnectError):
        await client.async_get_health()


async def test_a_refused_read_keeps_the_status_and_the_panels_words() -> None:
    """A 4xx is the panel saying no; whoever reports it can say what it said."""
    client = HaPaneldClient(  # type: ignore[arg-type]
        _session(status=403, body=b"host not\n  allowed\n"),
        normalize_address("panel.local"),
    )
    with pytest.raises(RequestRefusedError) as refused:
        await client.async_get_setup_state()
    assert refused.value.status == 403
    assert str(refused.value) == "HTTP 403 host not allowed"


async def test_a_failing_panel_is_not_a_refusal() -> None:
    """A 5xx is the panel failing, not refusing; it stays a plain failure."""
    client = HaPaneldClient(  # type: ignore[arg-type]
        _session(status=500, body=b"boom"), normalize_address("panel.local")
    )
    with pytest.raises(CannotConnectError) as failed:
        await client.async_get_setup_state()
    assert not isinstance(failed.value, RequestRefusedError)


async def test_client_maps_network_failure() -> None:
    """Network failures use the expected config-flow exception."""
    client = HaPaneldClient(  # type: ignore[arg-type]
        _session(error=ClientConnectionError()),
        normalize_address("panel.local"),
    )
    with pytest.raises(CannotConnectError):
        await client.async_get_health()


async def test_client_rejects_oversized_response_without_reading_the_rest() -> None:
    """A streamed health response stops at the cap, before parsing or draining it."""
    padding = " x=" + "y" * (MAX_HEALTH_RESPONSE_BYTES - len(LONGEST_HEALTH) - 3)
    at_bound = (LONGEST_HEALTH[:-1] + padding + "\n").encode()
    assert len(at_bound) == MAX_HEALTH_RESPONSE_BYTES
    accepted = await _client(_session(body=at_bound)).async_get_health()
    assert accepted.panel_id == "p" * 63

    response = FakeResponse(body=[at_bound, b"y", b"unread remainder"])
    client = _client(FakeSession(response))
    with pytest.raises(InvalidResponseError):
        await client.async_get_health()

    assert response.content.yielded_chunks == 2


@pytest.mark.parametrize(
    ("candidate", "installed", "expected"),
    [
        ("0.9.10", "0.9.9", True),
        ("0.9.10", "0.9.10-rc3", True),
        ("0.9.10", "0.9.10", False),
        ("0.9.9", "0.9.10", False),
        ("0.9.10", "invalid", False),
        ("0.9.11-rc1", "0.9.10", False),
        ("invalid", "0.9.10", False),
    ],
)
def test_stable_update_comparison_never_offers_a_downgrade(
    candidate: str, installed: str, expected: bool
) -> None:
    """A stable target can replace the equivalent release candidate only."""
    assert is_newer_stable_version(candidate, installed) is expected


def test_parse_panel_install_status_keeps_only_progress_ownership() -> None:
    """Operation prose remains on the panel, outside Home Assistant state."""
    status = parse_panel_install_status(
        b'{"running":true,"component":"ha-paneld","message":"untrusted prose"}'
    )

    assert status.running is True
    assert status.component == "ha-paneld"


def test_parse_panel_install_status_reads_a_wait_for_the_owners_tap() -> None:
    """Only the awaiting-confirmation code on a running operation counts."""
    awaiting = (
        b'{"running":true,"component":"ha-paneld","presentation":'
        b'{"code":"install-awaiting-confirmation","params":{"component":"paneld"}}}'
    )
    assert parse_panel_install_status(awaiting).awaiting_confirmation is True
    assert (
        parse_panel_install_status(
            b'{"running":true,"component":"ha-paneld"}'
        ).awaiting_confirmation
        is False
    )
    assert (
        parse_panel_install_status(
            awaiting.replace(b'running":true', b'running":false')
        ).awaiting_confirmation
        is False
    )


@pytest.mark.parametrize(
    "body",
    [
        b'{"running":true,"running":false,"component":"ha-paneld"}',
        b'{"running":true,"component":"ha-paneld","progress":NaN}',
        b'{"running":true,"component":"ha-paneld","progress":-Infinity}',
    ],
)
def test_panel_json_with_a_duplicate_key_or_non_finite_number_is_refused(
    body: bytes,
) -> None:
    """Order-dependent or non-standard panel JSON is refused, never resolved."""
    with pytest.raises(InvalidResponseError):
        parse_panel_install_status(body)


def test_status_parser_projects_every_device_card_fact() -> None:
    """The device projection fills the card and stays presentation-only."""
    status = parse_status_response(
        '{"warnings":[],"capabilities":[],"panel_assistant_device":'
        '{"name":"Alpha panel","manufacturer":"Acme","model":"AP-1",'
        '"hw_version":"Android 14 · TQ3A","area":"Study"}}'
    )

    device = status.panel_assistant_device
    assert device is not None
    assert device.name == "Alpha panel"
    assert device.manufacturer == "Acme"
    assert device.model == "AP-1"
    assert device.hw_version == "Android 14 · TQ3A"
    assert device.area == "Study"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('"memory_group_foreign"', "memory_group_foreign"),
        ("null", None),
        ('"Not A Code"', None),
        ("7", None),
        (None, None),
    ],
)
def test_status_parser_keeps_only_a_fixed_recovery_reason(
    value: str | None, expected: str | None
) -> None:
    """GH-I38: the helper's reason recovery is unavailable reaches diagnostics."""
    extra = "" if value is None else f',"adb_recovery_unavailable":{value}'
    status = parse_status_response(f'{{"warnings":[],"capabilities":[]{extra}}}')
    assert status.adb_recovery_unavailable == expected
    assert status.as_dict()["adb_recovery_unavailable"] == expected


@pytest.mark.parametrize("area", ["null", " NuLl "])
def test_status_parser_omits_legacy_literal_null_area(area: str) -> None:
    """A legacy panel's bad area never reaches cards or diagnostics."""
    body = json.dumps(
        {
            "warnings": [],
            "capabilities": [],
            "panel_assistant_device": {"name": "Alpha panel", "area": area},
        }
    )

    device = parse_status_response(body).panel_assistant_device
    assert device is not None
    assert device.name == "Alpha panel"
    assert device.area is None


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('{"warnings":[],"capabilities":[]}', None),
        ('{"warnings":[],"capabilities":[],"panel_assistant_device":{}}', None),
    ],
)
def test_status_parser_treats_a_silent_panel_as_no_device_facts(
    body: str, expected: None
) -> None:
    """Older panels omit the object and a bounded panel may have nothing safe to say."""
    assert parse_status_response(body).panel_assistant_device is expected


@pytest.mark.parametrize(
    "device",
    [
        {"serial_number": "abc"},
        {"name": ""},
        {"name": "   Alpha"},
        {"name": "Alpha   "},
        {"name": "a" * 129},
        {"name": "Two\nLines"},
        {"name": "Bell\u0007"},
        {"name": 17},
        {"name": None},
        {"manufacturer": ["Acme"]},
    ],
)
def test_status_parser_refuses_a_device_field_the_panel_should_have_dropped(
    device: dict[str, object],
) -> None:
    """The panel omits what it cannot state safely, so a bad value breaks contract."""
    body = json.dumps(
        {"warnings": [], "capabilities": [], "panel_assistant_device": device}
    )

    with pytest.raises(InvalidResponseError):
        parse_status_response(body)


@pytest.mark.parametrize(
    "cached_update",
    [
        {
            "state": "available",
            "current_version": "0.9.8",
            "target_version": "0.9.10",
            "tag": "v0.9.10",
        },
        {"state": "none"},
        {"state": "future", "tag": "bad/tag"},
    ],
)
def test_status_parser_ignores_the_retired_panel_update_projection(
    cached_update: dict[str, str],
) -> None:
    """A body from an app up to 0.9.8 that still offers its own update parses."""
    status = parse_status_response(
        json.dumps(
            {
                "warnings": [],
                "capabilities": [],
                "panel_assistant_update": cached_update,
            }
        )
    )

    assert status.warning_count == 0
    assert "panel_assistant_update" not in status.as_dict()


def test_parse_current_status_fixture_projects_only_safe_fields() -> None:
    """The current Android shape is retained without free-form or opaque data."""
    document = json.loads(STATUS_FIXTURE.read_text(encoding="utf-8"))
    document["database_observation_nonce"] = "0123456789abcdef0123456789abcdef"
    document["future_section"] = {"nested": {"value": "ignored"}}
    status = parse_status_response(json.dumps(document))
    diagnostics = status.as_dict()

    assert diagnostics["warning_count"] == 1
    assert diagnostics["capability_count"] == 2
    assert diagnostics["renderer"]["state"] == "rendered"  # type: ignore[index]
    assert diagnostics["storage_health"]["used_percent"] == 50.0  # type: ignore[index]
    assert diagnostics["camera"]["stream_port"] == 8554  # type: ignore[index]
    assert diagnostics["power_safety"]["reason_codes"] == [  # type: ignore[index]
        "doze_not_exempt",
        "stay_on_disabled",
    ]

    serialized = json.dumps(diagnostics)
    assert "192.0.2.10" not in serialized
    assert "192.0.2.11" not in serialized
    assert "rtsp://" not in serialized
    acknowledgement = "a" * 64
    assert acknowledgement not in serialized
    assert "0123456789abcdef0123456789abcdef" not in serialized
    assert "future_section" not in serialized
    for component in (
        "renderer",
        "storage_health",
        "camera",
        "power_safety",
    ):
        assert "summary" not in diagnostics[component]  # type: ignore[operator]
        assert "action" not in diagnostics[component]  # type: ignore[operator]


@pytest.mark.parametrize(
    "addition",
    [
        {},
        {"zigbee_gateway": None},
        {"zigbee_gateway": {"state": "healthy", "future": "ignored"}},
        {"storage_health": {"state": "healthy"}},
        {"power_safety": {"state": "safe"}},
        {"renderer": {"mode": "builtin", "state": "rendered"}},
        {"camera": {"state": "absent"}},
    ],
)
def test_status_parser_accepts_historical_additive_shapes(
    addition: dict[str, object],
) -> None:
    """Sections added after 0.9.0 remain optional and unknown fields are ignored."""
    document: dict[str, object] = {"warnings": [], "capabilities": []}
    document.update(addition)

    status = parse_status_response(json.dumps(document))

    assert status.warning_count == 0
    assert status.capability_count == 0


@pytest.mark.parametrize("capability", ["api", "none"])
def test_status_parser_retains_panel_install_capability(capability: str) -> None:
    """The update route reads a bounded panel decision, not display rows."""
    status = parse_status_response(
        json.dumps(
            {"warnings": [], "capabilities": [], "install_capability": capability}
        )
    )

    assert status.install_capability == capability
    assert status.as_dict()["install_capability"] == capability


def test_status_parser_treats_missing_install_capability_as_unknown() -> None:
    """Older panels never claim a route they did not report."""
    status = parse_status_response('{"warnings":[],"capabilities":[]}')

    assert status.install_capability is None


def test_status_parser_accepts_android_zigbee_and_signed_setting_bounds() -> None:
    """Current multicore CPU and signed OEM settings remain valid evidence."""
    document = {
        "warnings": [],
        "capabilities": [],
        "zigbee_gateway": {
            "state": "healthy",
            "role": "End Device",
            "gateway_cpu_percent": 1000,
            "guard_cpu_percent": 101,
        },
        "power_safety": {
            "state": "unknown",
            "screen_off_timeout_ms": -1,
            "stay_on_while_plugged_in": -1,
        },
    }

    diagnostics = parse_status_response(json.dumps(document)).as_dict()

    assert diagnostics["zigbee_gateway"]["gateway_cpu_percent"] == 1000  # type: ignore[index]
    assert diagnostics["zigbee_gateway"]["role"] == "End Device"  # type: ignore[index]
    assert diagnostics["power_safety"]["screen_off_timeout_ms"] == -1  # type: ignore[index]


@pytest.mark.parametrize(
    ("failure", "failure_operation", "auto_vacuum"),
    [
        ("busy", "catalog-maintenance", "incremental"),
        (None, None, "none"),
    ],
)
def test_status_parser_retains_storage_attribution_fields(
    failure: str | None, failure_operation: str | None, auto_vacuum: str
) -> None:
    """The failed operation and auto-vacuum mode reach storage diagnostics."""
    body = json.dumps(
        {
            "warnings": [],
            "capabilities": [],
            "storage_health": {
                "state": "database_failure" if failure else "healthy",
                "failure": failure,
                "failure_operation": failure_operation,
                "auto_vacuum": auto_vacuum,
            },
        }
    )

    storage = parse_status_response(body).as_dict()["storage_health"]

    assert storage["failure_operation"] == failure_operation  # type: ignore[index]
    assert storage["auto_vacuum"] == auto_vacuum  # type: ignore[index]


@pytest.mark.parametrize(
    ("component", "field"),
    [
        ("camera", "delivered_fps"),
        ("storage_health", "used_percent"),
    ],
)
def test_status_parser_rejects_huge_integer_numbers(component: str, field: str) -> None:
    """Bounded JSON integers cannot escape the invalid-response contract."""
    huge_integer = 10**400
    body = json.dumps(
        {
            "warnings": [],
            "capabilities": [],
            component: {"state": "ok", field: huge_integer},
        }
    )
    assert len(str(huge_integer)) == 401
    assert len(body.encode()) <= MAX_STATUS_RESPONSE_BYTES

    with pytest.raises(InvalidResponseError):
        parse_status_response(body)


@pytest.mark.parametrize(
    "body",
    [
        "[]",
        "{}",
        '{"warnings":{},"capabilities":[]}',
        '{"warnings":[],"capabilities":{}}',
        '{"warnings":[],"warnings":[],"capabilities":[]}',
        '{"warnings":[],"capabilities":[],"future":NaN}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"healthy","used_percent":1e999}}',
        '{"warnings":[],"capabilities":[],"camera":{"state":"live","clients":true}}',
        '{"warnings":[],"capabilities":[],"camera":{"state":"live","stream_port":70000}}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"ok","used_percent":101}}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"ok","failure_operation":"DROP;TABLE"}}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"ok","failure_operation":7}}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"ok","auto_vacuum":null}}',
        '{"warnings":[],"capabilities":[],"storage_health":{"state":"ok","auto_vacuum":"/data/db"}}',
        '{"warnings":[],"capabilities":[],"zigbee_gateway":{"state":"healthy","gateway_cpu_percent":1001}}',
        '{"warnings":[],"capabilities":[],"renderer":{"mode":"builtin","state":"https://panel.local"}}',
        '{"warnings":[],"capabilities":[],"power_safety":{"state":"ok","reason_codes":[false]}}',
        json.dumps(
            {
                "warnings": ["x" * (MAX_STATUS_WARNING_LENGTH + 1)],
                "capabilities": [],
            }
        ),
    ],
)
def test_status_parser_rejects_malformed_known_data(body: str) -> None:
    """Malformed JSON and invalid known fields never reach diagnostics."""
    with pytest.raises(InvalidResponseError):
        parse_status_response(body)


@pytest.mark.parametrize(
    ("field", "count"),
    [
        ("warnings", MAX_STATUS_WARNINGS + 1),
        ("capabilities", MAX_STATUS_CAPABILITIES + 1),
    ],
)
def test_status_parser_rejects_excessive_original_arrays(
    field: str, count: int
) -> None:
    """The original variable-length arrays have explicit entry limits."""
    document: dict[str, object] = {"warnings": [], "capabilities": []}
    value: object = "warning" if field == "warnings" else {"name": "capability"}
    document[field] = [value] * count

    with pytest.raises(InvalidResponseError):
        parse_status_response(json.dumps(document))


def test_status_parser_ignores_large_or_deep_unknown_fields() -> None:
    """Only the body cap and known-field bounds constrain additive data."""
    wide = {
        "warnings": [],
        "capabilities": [],
        "future": [None] * 512,
    }
    deep: dict[str, object] = {"value": "x" * 4096}
    for _index in range(50):
        deep = {"nested": deep}

    for document in (
        wide,
        {"warnings": [], "capabilities": [], "future": deep},
    ):
        status = parse_status_response(json.dumps(document))
        assert status.as_dict()["warning_count"] == 0


async def test_client_fetches_canonical_status_endpoint() -> None:
    """Status polling is a plain read with no refresh or nonce query."""
    session = _session(body=STATUS_FIXTURE.read_bytes())
    client = HaPaneldClient(session, normalize_address("panel.local"))  # type: ignore[arg-type]

    status = await client.async_get_status()

    assert status.warning_count == 1
    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/status"
    assert url.query_string == ""
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"] == {"Cache-Control": "no-cache"}


async def test_client_requests_fresh_home_proof_only_when_asked() -> None:
    """Install completion pays for foreground observation on its own request."""
    body = (
        b'{"warnings":[],"capabilities":[],"home_ui":'
        b'{"state":"blocked","reason":"chooser","evidence":"resolver"}}'
    )
    session = _session(body=body)
    client = HaPaneldClient(session, normalize_address("panel.local"))  # type: ignore[arg-type]

    status = await client.async_get_status(home_proof=True)

    assert status.home_ui == {
        "state": "blocked",
        "reason": "chooser",
        "evidence": "resolver",
    }
    assert session.requests
    url, _ = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/status?home_proof=1"


async def test_client_asks_for_the_setup_screen_only_with_a_home_proof() -> None:
    """A fresh panel may prove its setup screen instead of owned HOME."""
    body = b'{"warnings":[],"capabilities":[]}'
    session = _session(body=body)
    client = HaPaneldClient(session, normalize_address("panel.local"))  # type: ignore[arg-type]

    await client.async_get_status(home_proof=True, setup_foreground=True)
    await client.async_get_status(setup_foreground=True)

    assert [str(url) for url, _ in session.requests] == [
        "http://panel.local:8888/api/v1/status?home_proof=1&setup_foreground=1",
        "http://panel.local:8888/api/v1/status",
    ]


@pytest.mark.parametrize(
    "home_ui",
    [
        {"state": "ready", "reason": "activity"},
        {"state": "healthy", "reason": "activity", "evidence": "foreground"},
        {"state": "ready", "reason": "not a token", "evidence": "foreground"},
    ],
)
def test_status_rejects_incomplete_or_invalid_home_proof(home_ui: object) -> None:
    """A malformed positive proof cannot be silently interpreted as ready."""
    with pytest.raises(InvalidResponseError):
        parse_status_response(
            json.dumps({"warnings": [], "capabilities": [], "home_ui": home_ui})
        )


async def test_client_rejects_invalid_status_utf8() -> None:
    """Invalid UTF-8 is rejected before status parsing."""
    client = HaPaneldClient(  # type: ignore[arg-type]
        _session(body=b"\xff"), normalize_address("panel.local")
    )

    with pytest.raises(InvalidResponseError):
        await client.async_get_status()


async def test_client_rejects_oversized_valid_status_document_without_draining() -> (
    None
):
    """An additive JSON document stops at the body cap instead of being drained."""
    assert MAX_STATUS_RESPONSE_BYTES == 64 * 1024
    prefix = b'{"warnings":[],"capabilities":[],"future":"'
    suffix = b'"}'
    at_bound = (
        prefix + b"x" * (MAX_STATUS_RESPONSE_BYTES - len(prefix + suffix)) + suffix
    )
    assert len(at_bound) == MAX_STATUS_RESPONSE_BYTES
    accepted = await _client(_session(body=at_bound)).async_get_status()
    assert accepted.warning_count == 0
    assert accepted.capability_count == 0

    # Adding JSON whitespace preserves validity, so refusal cannot be attributed
    # to a malformed response. The third chunk must never be requested.
    response = FakeResponse(body=[at_bound, b" ", b"unread remainder"])
    client = _client(FakeSession(response))
    with pytest.raises(InvalidResponseError):
        await client.async_get_status()

    assert response.content.yielded_chunks == 2


# --- maintainer build feed: diagnostics, backup, staged upload ---------------


_SIGNER = "ac6193307fb0b70113aae205d7549406f96e063bc5491b67b1d5694a34b0e339"
_PREVIEW = {
    "ok": True,
    "token": "tok-1",
    "package": "io.github.maxlyth.hapaneld",
    "version": "0.9.7-rc4",
    "signer": _SIGNER,
}


def _client(session: FakeSession) -> HaPaneldClient:
    return HaPaneldClient(session, normalize_address("panel.local"))  # type: ignore[arg-type]


def test_parse_staged_apk_accepts_the_fixed_preview() -> None:
    """A preview is ok:true plus four printable strings."""
    staged = parse_staged_apk(json.dumps(_PREVIEW).encode())

    assert staged == StagedApk(
        token="tok-1",
        package="io.github.maxlyth.hapaneld",
        version="0.9.7-rc4",
        signer=_SIGNER,
    )


@pytest.mark.parametrize(
    "replacement",
    [
        {"ok": False},
        {"ok": "true"},
        {"ok": None},
        {"token": None},
        {"package": 7},
        {"version": ""},
        {"signer": "x" * 257},
        {"version": "0.9.7 rc4"},
        {"package": "io.githubé"},
        {"signer": "abc\x00"},
        {"token": "tok/1"},
    ],
)
def test_parse_staged_apk_refuses_anything_else(replacement: dict[str, Any]) -> None:
    """Missing, empty, long, non-printable or non-string fields are refused."""
    document = {**_PREVIEW, **replacement}
    document = {key: value for key, value in document.items() if value is not None}

    with pytest.raises(InvalidResponseError):
        parse_staged_apk(json.dumps(document).encode())


def test_parse_staged_apk_refuses_a_non_object() -> None:
    """Only a JSON object is a preview."""
    with pytest.raises(InvalidResponseError):
        parse_staged_apk(b"[]")


async def test_stage_uploads_raw_bytes_and_returns_the_preview() -> None:
    """The APK is posted as the raw request body to the staging route."""
    session = _session(body=json.dumps(_PREVIEW).encode())
    apk = b"PK\x03\x04apk"

    staged = await _client(session).async_stage_apk(apk)

    assert staged.token == "tok-1"
    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/install/apk"
    assert kwargs["data"] == apk
    assert isinstance(kwargs["data"], bytes)
    assert kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (403, UploadDisabledError),
        (503, StagingUnavailableError),
        (409, UpdateBusyError),
        (400, UpdateRejectedError),
        (507, UpdateRejectedError),
        (500, CannotConnectError),
    ],
)
async def test_stage_maps_panel_refusals(status: int, error: type[Exception]) -> None:
    """Each staging refusal keeps its own meaning."""
    with pytest.raises(Exception) as raised:
        await _client(_session(status=status, body=b"{}")).async_stage_apk(b"apk")

    assert type(raised.value) is error


async def test_commit_accepts_a_started_install() -> None:
    """Committing names only the staged token."""
    session = _session(body=b'{"status":"started"}')

    await _client(session).async_commit_apk("tok-1")

    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/install/apk/commit"
    assert kwargs["data"] == {"token": "tok-1"}


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (200, b'{"status":"busy"}', UpdateBusyError),
        (200, b'{"status":"unexpected"}', InvalidResponseError),
        (202, b'{"error":"unrecognized"}', InvalidResponseError),
        (
            202,
            b'{"error":"approval-required","approval_id":"opaque"}',
            UpdateApprovalRequiredError,
        ),
        (403, b"{}", UploadDisabledError),
        (400, b"{}", UpdateRejectedError),
        (500, b"{}", CannotConnectError),
    ],
)
async def test_commit_maps_panel_refusals(
    status: int, body: bytes, error: type[Exception]
) -> None:
    """Only a started install is success."""
    with pytest.raises(Exception) as raised:
        await _client(_session(status=status, body=body)).async_commit_apk("tok-1")

    assert type(raised.value) is error


async def test_discard_posts_the_token() -> None:
    """A discard names the staged token on the discard route."""
    session = _session(status=404, body=b"{}")

    await _client(session).async_discard_apk("tok-1")

    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/install/apk/discard"
    assert kwargs["data"] == {"token": "tok-1"}


async def test_backup_returns_bytes_and_allows_plaintext() -> None:
    """The backup is requested as a plaintext archive and returned verbatim."""
    session = _session(body=b"PK\x03\x04zip")

    assert await _client(session).async_backup_panel() == b"PK\x03\x04zip"
    assert session.requests
    url, kwargs = session.requests[-1]
    assert str(url) == "http://panel.local:8888/api/v1/backup"
    assert kwargs["data"]["allow_plaintext"] == "1"
    assert kwargs["data"] == {"allow_plaintext": "1", "include_companion": "false"}


async def test_a_large_backup_is_assembled_in_the_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A backup of several MiB is put together off the event loop, unchanged."""
    body = bytes(range(256)) * (3 * 4096 + 7)  # just over 3 MiB
    loop = asyncio.get_running_loop()
    handed_off: list[object] = []
    run_in_executor = loop.run_in_executor

    def spy(executor: object, func: Any, *args: object) -> Any:
        handed_off.append(func)
        return run_in_executor(executor, func, *args)

    monkeypatch.setattr(loop, "run_in_executor", spy)

    assert await _client(_session(body=body)).async_backup_panel() == body
    assert b"".join in handed_off


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (
            202,
            b'{"error":"approval-required","approval_id":"opaque"}',
            UpdateApprovalRequiredError,
        ),
        (409, b"{}", UpdateBusyError),
        (400, b"{}", UpdateRejectedError),
        (500, b"{}", CannotConnectError),
        (200, b"", CannotConnectError),
    ],
)
async def test_backup_maps_panel_refusals(
    status: int, body: bytes, error: type[Exception]
) -> None:
    """Only a non-empty 200 is a backup."""
    with pytest.raises(Exception) as raised:
        await _client(_session(status=status, body=body)).async_backup_panel()

    assert type(raised.value) is error


def test_the_health_line_carries_the_application_id_the_panel_runs() -> None:
    """Both apps are one build, so the reported package is what tells them apart."""
    base = "ha-paneld 0.9.8 panel=landing build=812 cfg=01234567"
    for package in ("io.github.maxlyth.hapaneld", "io.panelassistant.android"):
        assert parse_health_response(f"{base} pkg={package}\n").package == package
    # A build older than the migration reports none, and is not rejected for it.
    assert parse_health_response(f"{base}\n").package is None
    # Checked for shape only: an unfamiliar id must not make the whole line
    # unreadable, because that would take the panel offline over one token.
    assert parse_health_response(f"{base} pkg=com.example.other\n").package == (
        "com.example.other"
    )
    for malformed in ("pkg=notapackage", "pkg=.leading", "pkg=com..double"):
        with pytest.raises(InvalidResponseError):
            parse_health_response(f"{base} {malformed}\n")
    # One token, once: a second pkg= is a contradictory line.
    with pytest.raises(InvalidResponseError):
        parse_health_response(f"{base} pkg=io.panelassistant.android pkg=a.b\n")


def test_the_health_line_carries_the_build_number_beside_the_version() -> None:
    """Two builds of one release differ only in their build number."""
    base = "ha-paneld 0.9.8-rc2 panel=landing build=1790 cfg=01234567"
    assert parse_health_response(f"{base} pkg=a.b vc=904\n").version_code == 904
    # A build older than the token reports none, and is not rejected for it.
    assert parse_health_response(f"{base}\n").version_code is None
    # Presentation only: an unusable value is dropped, never the whole line.
    for malformed in ("vc=0", "vc=-1", "vc=09", "vc=abc", "vc=2147483648"):
        assert parse_health_response(f"{base} {malformed}\n").version_code is None
    assert parse_health_response(f"{base} vc=2147483647\n").version_code == 2**31 - 1
    # One token, once: a second vc= is a contradictory line.
    with pytest.raises(InvalidResponseError):
        parse_health_response(f"{base} vc=904 vc=905\n")


@pytest.mark.parametrize("close_after_reply", [False, True])
async def test_health_read_remembers_the_actual_http_peer(
    hass: HomeAssistant, socket_enabled: None, close_after_reply: bool
) -> None:
    """A completed short HTTP response still supplies legacy hostname evidence."""

    async def health(request: web.Request) -> web.Response:
        response = web.Response(body=HEALTH_FIXTURE.read_bytes())
        if close_after_reply:
            response.force_close()
        return response

    app = web.Application()
    app.router.add_get("/api/v1/health", health)
    async with TestServer(app, host="127.0.0.1") as server:
        session = async_panel_clientsession(hass)
        client = HaPaneldClient(session, normalize_address(f"127.0.0.1:{server.port}"))
        health = await client.async_get_health()
        assert health.http_peer == (str(client.health_url), "127.0.0.1")
        assert client.health_peer == health.http_peer
        assert "http_peer" not in health.as_dict()


@pytest.mark.parametrize(
    ("variant", "error"),
    [
        ("signed", None),
        ("legacy", None),
        ("foreign_panel", InvalidResponseError),
        ("foreign_legacy_panel", InvalidResponseError),
        ("moved", CannotConnectError),
        ("rebound", CannotConnectError),
    ],
)
async def test_paired_diagnostic_reads_use_only_the_current_panels_challenge(
    variant: str, error: type[Exception] | None
) -> None:
    did = "d" * 64
    key = ec.generate_private_key(ec.SECP256R1())
    credentials = (did, f"{key.private_numbers().private_value:064x}")
    challenge = "a" * 64
    reported = "e" * 64 if variant.startswith("foreign_") else did
    extra = (
        ""
        if variant in ("legacy", "foreign_legacy_panel")
        else f" rest_api_challenge={challenge}"
    )
    health = FakeResponse(
        body=(
            "ha-paneld 1.1.0 panel=test build=1234 cfg=0123abcd"
            f" did={reported}{extra}\n"
        ).encode()
    )

    class ChangingSession(FakeSession):
        def get(self, url: Any, **kwargs: Any) -> FakeResponse:
            nonlocal credentials
            if url.path == "/api/v1/health":
                if variant == "moved":
                    client.address = normalize_address("192.0.2.2")
                if variant == "rebound":
                    credentials = (did, "b" * 64)
            return super().get(url, **kwargs)

    session = ChangingSession(
        [health, FakeResponse(body=STATUS_FIXTURE.read_bytes())], allow_post=False
    )
    client = HaPaneldClient(
        session,
        normalize_address("192.0.2.1"),
        rest_api_fallback=lambda: credentials,
    )
    if error is not None:
        with pytest.raises(error):
            await client.async_get_status(home_proof=True, setup_foreground=True)
        assert [url.raw_path_qs for url, _ in session.requests] == [
            "/api/v1/health?rest_api_challenge=1"
        ]
        return

    status = await client.async_get_status(home_proof=True, setup_foreground=True)
    assert status.warning_count == 1
    target = "/api/v1/status?home_proof=1&setup_foreground=1"
    assert [url.raw_path_qs for url, _ in session.requests] == [
        "/api/v1/health?rest_api_challenge=1",
        target,
    ]
    assert session.requests[0][1]["headers"] == {"Cache-Control": "no-cache"}
    headers = session.requests[1][1]["headers"]
    if variant == "legacy":
        assert headers == {"Cache-Control": "no-cache"}
    else:
        assert headers["X-Panel-REST-Challenge"] == challenge
        key.public_key().verify(
            bytes.fromhex(headers["X-Panel-REST-Proof"]),
            f"rest-api-v1\n{challenge}\nGET\n{target}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )


async def test_removed_entry_aborts_pending_status_read_without_signing(
    hass: HomeAssistant,
) -> None:
    """A set-up entry's client does not sign a read once its entry is removed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DID,
        data={
            CONF_ADDRESS: "192.0.2.1",
            CONF_TRANSPORT_USER_ID: "owner",
            CONF_REST_API_FALLBACK: {
                "did": DID,
                "user_id": "owner",
                "private_key": f"{1:064x}",
            },
        },
    )
    entry.add_to_hass(hass)

    class ChallengeResponse(FakeResponse):
        async def __aenter__(self) -> FakeResponse:
            await hass.config_entries.async_remove(entry.entry_id)
            return self

    health = (
        "ha-paneld 1.1.0 panel=test build=1234 cfg=0123abcd"
        f" did={DID} rest_api_challenge={'a' * 64}\n"
    )
    session = FakeSession(
        [
            ChallengeResponse(body=health.encode()),
            FakeResponse(body=STATUS_FIXTURE.read_bytes()),
        ],
        allow_post=False,
    )
    with (
        panel_patches(),
        patch(
            "custom_components.panel_assistant.async_panel_clientsession",
            return_value=session,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    with pytest.raises(CannotConnectError):
        await entry.runtime_data.coordinator.client.async_get_status()
    assert [url.raw_path_qs for url, _ in session.requests] == [
        "/api/v1/health?rest_api_challenge=1"
    ]


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("async_backup_panel", ()),
        ("async_stage_apk", (b"apk",)),
        ("async_commit_apk", ("staged-token",)),
        ("async_discard_apk", ("staged-token",)),
        ("async_hand_back_home", ()),
        ("async_set_voice_wake_words", (["hey_jarvis"],)),
        ("async_hand_over_ha_url", ("http://homeassistant.local",)),
        ("async_install_webview", ("request-id", "a" * 64)),
    ],
)
@pytest.mark.parametrize("persisted_session_requirement", [False, True])
async def test_paired_client_rejects_http_writes_before_fetching_a_challenge(
    method: str, args: tuple[Any, ...], persisted_session_requirement: bool
) -> None:
    session = FakeSession(allow_post=False)
    credentials = None if persisted_session_requirement else ("d" * 64, "1" * 64)
    client = HaPaneldClient(
        session,
        normalize_address("192.0.2.1"),
        rest_api_fallback=lambda: credentials,
        session_required=lambda: persisted_session_requirement,
    )
    with pytest.raises(PanelSessionRequiredError):
        await getattr(client, method)(*args)
    assert not session.requests


@pytest.mark.parametrize(
    "token, expected",
    [
        ("", False),
        ("home_pending=0", False),
        ("home_pending=1", True),
        ("home_pending=true", False),
    ],
)
def test_health_requires_explicit_pending_home_intent(
    token: str, expected: bool
) -> None:
    health = parse_health_response(
        f"ha-paneld 1.2.3 panel=test build=1234 cfg=0123abcd {token}".strip()
    )
    assert health.home_pending is expected
