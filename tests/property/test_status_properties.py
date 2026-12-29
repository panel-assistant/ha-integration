"""Property tests for ``custom_components/panel_assistant/status.py``.

Covers the status parser's promises: unknown content is discarded, malformed
input raises only ``InvalidResponseError``, lenient fields (features, MAC
addresses, backup fingerprint, transport refusal, network ADB) never fail the
whole status, strict fields refuse out-of-contract values, and the helper
predicates on ``PanelStatus`` agree with the stored fields.
"""

from __future__ import annotations

import json
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client_errors import InvalidResponseError
from custom_components.panel_assistant.const import (
    MAX_STATUS_INTEGER,
    MAX_STATUS_WARNINGS,
)
from custom_components.panel_assistant.status import (
    PanelStatus,
    home_ui_allows,
    parse_backup_fingerprint,
    parse_status_response,
)

BASE = {"warnings": [], "capabilities": []}

json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**70), 2**70) | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)


def _parse(**extra: object) -> PanelStatus:
    return parse_status_response(json.dumps({**BASE, **extra}))


@given(
    key=st.text(min_size=1, max_size=20).filter(
        lambda k: (
            k
            not in {
                "warnings",
                "capabilities",
                "install_capability",
                "features",
                "root_lost_since_boot",
                "screen_lock_secure",
                "panel_assistant_transport",
                "network_adb",
                "backup",
                "device_setup",
                "zigbee_gateway",
                "storage_health",
                "storage_usage",
                "renderer",
                "home_ui",
                "camera",
                "power_safety",
                "panel_assistant_device",
                "panel_assistant_hardware",
                "permissions",
                "proximity",
                "webview",
            }
        )
    ),
    value=json_values,
)
def test_unknown_top_level_keys_are_discarded(key: str, value: object) -> None:
    """Unknown top-level keys never change the result (status.py, hardware comment)."""
    assert _parse(**{key: value}) == _parse()


@given(body=st.text(max_size=60) | json_values.map(json.dumps))
def test_malformed_body_raises_only_invalid_response(body: str) -> None:
    """parse_status_response fails only with InvalidResponseError (status.py)."""
    try:
        result = parse_status_response(body)
    except InvalidResponseError:
        return
    assert isinstance(result, PanelStatus)


@given(
    root=st.dictionaries(
        st.sampled_from(
            [
                "warnings",
                "capabilities",
                "install_capability",
                "features",
                "network_adb",
                "backup",
                "panel_assistant_transport",
                "device_setup",
                "zigbee_gateway",
                "storage_health",
                "renderer",
                "home_ui",
                "camera",
                "power_safety",
                "panel_assistant_device",
                "panel_assistant_hardware",
                "permissions",
                "proximity",
                "root_lost_since_boot",
            ]
        ),
        json_values,
        max_size=6,
    )
)
def test_structured_garbage_raises_only_invalid_response(root: dict) -> None:
    """Known keys carrying arbitrary JSON never escape as another exception."""
    try:
        result = parse_status_response(json.dumps(root))
    except InvalidResponseError:
        return
    assert isinstance(result, PanelStatus)


@given(value=json_values)
def test_lenient_sections_never_fail_the_status(value: object) -> None:
    """Features, backup, transport and network ADB degrade to absent, never raise.

    Promised by the docstrings of _features, _network_adb and
    parse_backup_fingerprint ("anything malformed counts as absent").
    """
    status = _parse(
        features=value,
        backup=value,
        panel_assistant_transport=value,
        network_adb=value,
        device_setup=value,
    )
    assert isinstance(status, PanelStatus)
    assert status.features == frozenset() or isinstance(value, list)
    assert status.backup_fingerprint is None or isinstance(value, dict)


@given(value=json_values | st.text(max_size=70) | st.from_regex(r"[0-9a-f]{64}"))
def test_backup_fingerprint_is_a_digest_or_none(value: object) -> None:
    """parse_backup_fingerprint returns only a 64 lowercase-hex string, else None."""
    result = parse_backup_fingerprint({"fingerprint": value})
    if result is not None:
        assert re.fullmatch(r"[0-9a-f]{64}", result)
        assert result == value
    elif isinstance(value, str):
        assert re.fullmatch(r"[0-9a-f]{64}", value) is None


@given(digest=st.from_regex(r"[0-9a-f]{64}", fullmatch=True))
def test_backup_fingerprint_digest_is_kept(digest: str) -> None:
    """A well-formed digest survives the whole parse unchanged."""
    assert _parse(backup={"fingerprint": digest}).backup_fingerprint == digest


_MAC = st.from_regex(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", fullmatch=True)


@given(items=st.lists(_MAC | st.text(max_size=20) | st.integers(), max_size=12))
def test_network_macs_keeps_valid_in_order_capped_at_four(items: list) -> None:
    """_network_macs keeps grammar-valid addresses in order, at most four.

    Promised by its docstring: a bad address costs only that link.
    """
    status = _parse(panel_assistant_hardware={"network_macs": items})
    kept = status.panel_assistant_hardware["network_macs"]
    valid = [
        i
        for i in items
        if isinstance(i, str) and re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", i)
    ]
    assert kept == valid[:4]


@given(
    refusal=st.from_regex(r"[a-z_]{1,64}", fullmatch=True)
    | st.just("certificate_untrusted"),
    phase=st.sampled_from(["waiting", "connecting", "idle", None]),
)
def test_certificate_refusal_only_counts_while_waiting(
    refusal: str, phase: str | None
) -> None:
    """A certificate refusal is kept only in the waiting phase (status.py).

    certificate_untrusted must agree with the retained refusal.
    """
    status = _parse(panel_assistant_transport={"refusal": refusal, "phase": phase})
    if refusal == "certificate_untrusted" and phase != "waiting":
        assert status.transport_refusal is None
        assert not status.certificate_untrusted
    else:
        assert status.transport_refusal == refusal
        assert status.certificate_untrusted == (refusal == "certificate_untrusted")


@given(
    managed=json_values,
    wait=st.sampled_from([-1, 0, 1, 30, MAX_STATUS_INTEGER, MAX_STATUS_INTEGER + 1])
    | st.booleans()
    | st.none(),
)
def test_network_adb_fields_are_typed_or_none(managed: object, wait: object) -> None:
    """network_adb_* are a real bool or in-range int, else None (_network_adb)."""
    status = _parse(network_adb={"managed": managed, "owner_switch_wait_s": wait})
    assert status.network_adb_managed == (
        managed if isinstance(managed, bool) else None
    )
    ok = (
        isinstance(wait, int)
        and not isinstance(wait, bool)
        and 0 <= wait <= MAX_STATUS_INTEGER
    )
    assert status.network_adb_switch_wait_s == (wait if ok else None)


@given(n=st.integers(0, MAX_STATUS_WARNINGS + 3))
def test_warning_count_is_bounded(n: int) -> None:
    """The warning count equals the list length and over-long lists are refused."""
    body = json.dumps({"warnings": ["w"] * n, "capabilities": []})
    if n > MAX_STATUS_WARNINGS:
        with pytest.raises(InvalidResponseError):
            parse_status_response(body)
    else:
        assert parse_status_response(body).warning_count == n


@given(
    value=st.integers(-3, 3)
    | st.sampled_from([MAX_STATUS_INTEGER, MAX_STATUS_INTEGER + 1])
    | st.booleans()
    | st.floats(),
)
def test_integer_fields_refuse_bool_float_and_out_of_range(value: object) -> None:
    """Counters take only true ints within 0..MAX_STATUS_INTEGER (status.py)."""
    root = {
        "zigbee_gateway": {
            "state": "ok",
            "restart_count_10m": value,
        }
    }
    body = json.dumps({**BASE, **root}, allow_nan=True)
    valid = (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 0 <= value <= MAX_STATUS_INTEGER
    )
    if valid:
        result = parse_status_response(body)
        assert result.zigbee_gateway["restart_count_10m"] == value
    else:
        with pytest.raises(InvalidResponseError):
            parse_status_response(body)


def test_network_macs_non_list_is_empty_not_an_error() -> None:
    """A non-list network_macs yields no addresses, never a failure (_network_macs)."""
    for bad in ("aa:bb:cc:dd:ee:ff", {"a": 1}, 5, None, True):
        status = _parse(panel_assistant_hardware={"network_macs": bad})
        assert status.panel_assistant_hardware == {"network_macs": []}


_SETUP_FLAG = st.sampled_from([True, False, None, 0, 1, "true"])


@given(admin=_SETUP_FLAG, vendor=_SETUP_FLAG)
def test_device_setup_complete_needs_both_explicit_booleans(
    admin: object, vendor: object
) -> None:
    """device_setup_complete is True only for admin_active true and vendor false."""
    status = _parse(
        device_setup={"admin_active": admin, "vendor_setup_required": vendor}
    )
    assert status.device_setup_complete == (admin is True and vendor is False)
    assert status.device_admin_active == (admin if isinstance(admin, bool) else None)
    assert status.device_admin_required is None
    assert _parse().device_setup_complete is False


@given(fact=st.sampled_from(["0", "1", "unset", "", "x" * 5000, "a\nb", None, 1, []]))
def test_setup_facts_reach_diagnostics_and_a_bad_one_never_fails_the_status(
    fact: object,
) -> None:
    status = _parse(device_setup={"device": fact, "package_verifier_enable": fact})
    expected = fact if fact in ("0", "1", "unset") else None
    assert status.as_dict()["device_codename"] == expected
    assert status.as_dict()["package_verifier_enable"] == expected


@given(admin=_SETUP_FLAG, required=_SETUP_FLAG, vendor=_SETUP_FLAG)
def test_device_setup_complete_respects_admin_required(
    admin: object, required: object, vendor: object
) -> None:
    """When admin_required is present, admin_active must equal it as strict booleans."""
    status = _parse(
        device_setup={
            "admin_active": admin,
            "admin_required": required,
            "vendor_setup_required": vendor,
        }
    )
    expected = (
        isinstance(admin, bool)
        and isinstance(required, bool)
        and vendor is False
        and admin is required
    )
    assert status.device_setup_complete is expected
    assert status.device_admin_active == (admin if isinstance(admin, bool) else None)
    assert status.device_admin_required == (
        required if isinstance(required, bool) else None
    )
    assert status.as_dict()["device_admin"] == {
        "active": status.device_admin_active,
        "required": status.device_admin_required,
    }


@given(
    codes=st.lists(
        st.from_regex(r"[a-z][a-z0-9_]{0,20}", fullmatch=True), max_size=6, unique=True
    )
)
def test_valid_feature_codes_are_all_kept(codes: list) -> None:
    """A list of well-formed feature codes is kept whole (_features)."""
    assert _parse(features=codes).features == frozenset(codes)
    assert _parse(features=[*codes, "Bad Code"]).features == frozenset()


_DEVICE_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("C",)), min_size=1, max_size=20
).filter(lambda s: s == s.strip())


@given(
    fields=st.dictionaries(
        st.sampled_from(["name", "manufacturer", "model", "hw_version", "area"]),
        _DEVICE_TEXT | st.sampled_from(["null", "NULL"]),
        max_size=5,
    )
)
def test_device_projection_round_trips(fields: dict) -> None:
    """A clean device object parses to those fields; empty means no device."""
    status = _parse(panel_assistant_device=fields)
    if not fields or (
        set(fields) == {"area"} and fields["area"].strip().casefold() == "null"
    ):
        assert status.panel_assistant_device is None
        return
    device = status.panel_assistant_device.as_dict()
    for key, value in fields.items():
        if key == "area" and value.strip().casefold() == "null":
            assert device[key] is None
        else:
            assert device[key] == value


@given(
    value=st.builds(
        lambda core, pad: core + pad,
        st.text(alphabet="ab", max_size=4),
        st.sampled_from([" ", "  ", "\t", "\n"]),
    ),
    field=st.sampled_from(["name", "manufacturer", "model", "hw_version"]),
)
def test_device_field_with_outer_whitespace_is_a_contract_breach(
    value: str, field: str
) -> None:
    """A present but unusable device field fails the status (_panel_device)."""
    with pytest.raises(InvalidResponseError):
        _parse(panel_assistant_device={field: value})


@given(
    home=st.sampled_from(["ready", "setup", "blocked", "unknown"]),
    mode=st.sampled_from(["builtin", "web", None]),
    rstate=st.sampled_from(["rendered", "loading"]),
    setup=st.booleans(),
)
def test_home_ui_allows_matches_its_rule(
    home: str, mode: str | None, rstate: str, setup: bool
) -> None:
    """home_ui_allows: setup takes ready or setup; else ready and rendered."""
    extra: dict[str, object] = {
        "home_ui": {"state": home, "reason": "r", "evidence": "e"}
    }
    if mode is not None:
        extra["renderer"] = {"mode": mode, "state": rstate}
    status = _parse(**extra)
    if setup:
        expected = home in ("ready", "setup")
    else:
        expected = home == "ready" and (mode != "builtin" or rstate == "rendered")
    assert home_ui_allows(status, setup=setup) is expected
    assert home_ui_allows(_parse(), setup=setup) is False


@given(
    macs=st.lists(_MAC, max_size=4),
    features=st.lists(st.from_regex(r"[a-z][a-z_]{0,10}", fullmatch=True), max_size=4),
)
def test_as_dict_is_json_serialisable_and_detached(macs: list, features: list) -> None:
    """as_dict is JSON-serialisable and copies lists (PanelStatus.as_dict)."""
    status = _parse(
        features=features,
        panel_assistant_hardware={"network_macs": macs},
        power_safety={"state": "ok", "reason_codes": ["a"]},
    )
    data = status.as_dict()
    json.dumps(data)
    assert data["features"] == sorted(status.features)
    data["power_safety"]["reason_codes"].append("zzz")
    assert status.power_safety["reason_codes"] == ["a"]
