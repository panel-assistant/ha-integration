"""The vendored transport contract: conformance, and English for every surface."""

import ast
import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
import voluptuous as vol

from custom_components.panel_assistant import (
    release,
    transport,
    transport_binding,
    transport_protocol,
    voice,
)
from custom_components.panel_assistant.contract import CONTRACT, catalogue_entry
from custom_components.panel_assistant.native import NOT_RENDERED

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "panel_assistant"
VECTORS = json.loads(
    (
        Path(__file__).parent / "fixtures" / "panel_assistant_transport_v1_vectors.json"
    ).read_text(encoding="utf-8")
)
ANDROID_PRODUCER = json.loads(
    (Path(__file__).parent / "fixtures" / "android_producer_v1.json").read_text(
        encoding="utf-8"
    )
)
ENGLISH: dict[str, Any] = json.loads(
    (INTEGRATION / "translations" / "en.json").read_text(encoding="utf-8")
)
SCHEMAS = {
    transport_protocol.COMMAND_HELLO: transport_protocol.HELLO_SCHEMA,
    transport_protocol.COMMAND_REPORT_STATE: transport_protocol.REPORT_STATE_SCHEMA,
    transport_protocol.COMMAND_REPORT_EVENT: transport_protocol.REPORT_EVENT_SCHEMA,
    transport_protocol.COMMAND_COMMAND_RESULT: transport_protocol.COMMAND_RESULT_SCHEMA,
    transport_protocol.COMMAND_RESTART_NOTICE: transport_protocol.RESTART_NOTICE_SCHEMA,
    transport_protocol.COMMAND_SEND_SUPPORT_REPORT: (
        transport_protocol.SEND_SUPPORT_REPORT_SCHEMA
    ),
}
# Requests outside the panel-owned v1 catalogue that the vectors also cover.
VOICE_SCHEMAS = {
    voice.COMMAND_VOICE_STREAM_FRAME: voice.VOICE_STREAM_FRAME_SCHEMA,
    voice.COMMAND_VOICE_STREAM_STOP: voice.VOICE_STREAM_STOP_SCHEMA,
}

_HA_VECTOR_REVISION = "c95e969c8baede53fa2202d64880910d323902df"
_ANDROID_PRODUCER_REVISION = "a0c618e2cc3673444539d2a00136b2cf203216fc"


def test_shared_vectors_name_the_ha_source_revision_vendored_by_android() -> None:
    """The HA-authored vectors name the source revision Android vendors."""
    assert VECTORS["sourceRevision"] == _HA_VECTOR_REVISION


def test_reply_vectors_carry_the_actual_parser_inputs() -> None:
    """Kotlin receives each result together with the capabilities it offered."""
    for vector in VECTORS["results"]:
        offered = vector["offeredCapabilities"]
        assert isinstance(offered, list)
        assert len(offered) == len(set(offered))
        if "request" in vector:
            assert offered == vector["request"]["capabilities"]


def test_android_producer_fixture_names_its_exact_source_revision() -> None:
    """The consumer pin names the committed Android source that produced it."""
    assert ANDROID_PRODUCER["sourceRevision"] == _ANDROID_PRODUCER_REVISION
    # Wire-format reason: pin the committed export byte-for-byte without making
    # offline public CI depend on an Android checkout or network access. Live
    # integration-ref parity is the admission CLI in test_android_producer_hello.
    assert (
        hashlib.sha256(
            (
                Path(__file__).parent / "fixtures" / "android_producer_v1.json"
            ).read_bytes()
        ).hexdigest()
        == "13e429c403a9db541c478e39c642e02dfc78def85e588a7c95eed8b1505c0332"
    )


def test_android_install_descriptors_pass_the_independent_release_parser() -> None:
    """Real producer output crosses the signed-release trust boundary unchanged."""
    for document in ANDROID_PRODUCER["installDescriptors"]:
        body = (
            json.dumps(
                document, ensure_ascii=True, separators=(",", ":"), sort_keys=True
            )
            + "\n"
        ).encode("ascii")
        descriptor = release._parse_install_descriptor(
            body,
            tag=document["releaseTag"],
            apk_name=document["apkName"],
            apk_sha256=document["apkSha256"],
        )
        assert descriptor.version_code == document["versionCode"]
        assert descriptor.package_id == document["packageId"]


@pytest.mark.parametrize(
    "vector",
    ANDROID_PRODUCER["transportMessages"],
    ids=lambda vector: vector["name"],
)
def test_real_android_transport_messages_pass_ha_schemas(
    vector: dict[str, Any],
) -> None:
    """The independent HA boundary accepts messages made by the real producer."""
    message = vector["message"]
    validated = SCHEMAS[message["type"]](message)
    assert "id" not in validated
    if message["type"] == transport_protocol.COMMAND_HELLO:
        local_digest = hashlib.sha256(
            (INTEGRATION / "panel_assistant_transport_v1.json").read_bytes()
        ).hexdigest()
        assert message["contract_digest"] != local_digest
        # The channels the producer states it cannot serve reach the handler.
        assert validated["unsupported"] == message.get("unsupported", [])
        assert validated.get("http_port") == message.get("http_port")
        # The support report offer survives validation to reach the grant.
        assert validated.get("support_report") == message.get("support_report")


def _old_panel(channel: str, platform: str, **facts: Any) -> dict[str, Any]:
    return {
        "channel": channel,
        "platform": platform,
        "translation_key": channel,
        "unique_suffix": channel,
        **facts,
    }


# Catalogue channels the current app no longer describes; older panels still do.
OLD_PANEL_DESCRIPTORS = [
    *(
        _old_panel(
            channel,
            "select",
            entity_category="config",
            enabled_default=False,
            options=["stable", "prerelease"],
        )
        for channel in ("update_channel", "companion_update_channel")
    ),
    *(
        _old_panel(channel, "switch", entity_category="config", enabled_default=False)
        for channel in ("self_update", "companion_auto_update", "webview_auto_update")
    ),
    _old_panel(
        "update_companion",
        "update",
        entity_category="config",
        unique_suffix="ha_companion_update",
    ),
]
# Every channel descriptor a panel sends, validated as the hello handler does.
CHANNEL_DESCRIPTORS: list[dict[str, Any]] = [
    transport_protocol.DESCRIPTOR_SCHEMA(descriptor)
    for descriptor in (
        *ANDROID_PRODUCER["channelDescriptors"],
        *OLD_PANEL_DESCRIPTORS,
    )
]
_BY_CHANNEL = {descriptor["channel"]: descriptor for descriptor in CHANNEL_DESCRIPTORS}


def _descriptor(entry: dict[str, Any], index: int = 1) -> dict[str, Any]:
    """Return the validated identity a panel sends for a catalogue entry."""
    family = entry["family"]
    fields = {
        key: entry[key]
        for key in ("channel", "family", "platform", "translation_key", "unique_suffix")
    }
    if family is not None:
        fields |= {
            "channel": f"{family}{index}",
            "index": index,
            "unique_suffix": entry["unique_suffix"].format(index=index),
        }
    if entry["platform"] in ("event", "select"):
        fields["options"] = ["keycode_home"]
    descriptor: dict[str, Any] = transport_protocol.DESCRIPTOR_SCHEMA(fields)
    return descriptor


def test_the_protocol_is_5_alone_and_outcomes_with_a_code_are_outcomes() -> None:
    """Protocol 5 is the first without MQTT, and the only one served."""
    assert (transport.PROTOCOL_MIN, transport.PROTOCOL_MAX) == (5, 5)
    assert set(transport_protocol.OUTCOMES) > transport_protocol.OUTCOMES_WITH_CODE


@pytest.mark.parametrize(
    "entry", CONTRACT["channels"], ids=lambda entry: entry["translation_key"]
)
def test_every_catalogue_entry_is_a_known_descriptor(entry: dict[str, Any]) -> None:
    """A descriptor built from the catalogue validates and resolves to its entry."""
    indices = [1, CONTRACT["max_family_index"]] if entry["family"] else [1]
    for index in indices:
        assert catalogue_entry(_descriptor(entry, index)) is entry
    if entry["family"]:
        with pytest.raises(vol.Invalid):
            _descriptor(entry, CONTRACT["max_family_index"] + 1)


@pytest.mark.parametrize(
    "descriptor",
    ANDROID_PRODUCER["channelDescriptors"],
    ids=lambda descriptor: descriptor["channel"],
)
def test_every_android_channel_descriptor_is_its_catalogue_entry(
    descriptor: dict[str, Any],
) -> None:
    """Each channel Android describes is a catalogue entry, identity for identity."""
    entry = catalogue_entry(descriptor)
    if descriptor["channel"] in {"voice_enabled", "voice_state"}:
        # HA replaced these old entities with the Assist satellite.
        assert entry is None
        return
    assert entry is not None
    assert entry["family"] == descriptor["family"]


def test_the_catalogue_preserves_old_panel_channels_absent_from_current_android() -> (
    None
):
    """The compatibility catalogue retains retired and hardware-only channels."""
    described = {
        entry["translation_key"]
        for descriptor in ANDROID_PRODUCER["channelDescriptors"]
        if (entry := catalogue_entry(descriptor)) is not None
    }
    missing = {
        entry["translation_key"]
        for entry in CONTRACT["channels"]
        if entry["translation_key"] not in described
    }
    assert missing == {
        # The pinned Android export predates this channel.
        "bluetooth_proxy",
        "self_update",
        "update_channel",
        "companion_auto_update",
        "companion_update_channel",
        "update_companion",
        "webview_auto_update",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"platform": "binary_sensor"},
        {"translation_key": "other"},
        {"unique_suffix": "other"},
        {"channel": "other"},
    ],
)
def test_a_known_channel_in_another_shape_is_unknown(change: dict[str, str]) -> None:
    """The channel, platform, key and suffix must all match the catalogue."""
    descriptor = _BY_CHANNEL["relay1"] | change
    assert catalogue_entry(descriptor) is None
    family = _BY_CHANNEL["relay1"] | {"channel": "relay2"}
    assert catalogue_entry(family) is None


_SAMPLES: dict[str, list[Any]] = {
    "number": [21.5],
    "option": [],
    "timestamp": ["2026-09-14T08:00:00+00:00"],
    "text": ["192.0.2.4"],
}


# The value type each sensor the app describes carries.
_SENSOR_KINDS = {
    "battery_health": "option",
    "battery_status": "option",
    "diag_app_exit": "text",
    "diag_app_start": "timestamp",
    "diag_boot": "timestamp",
    "diag_ip": "text",
    "current_route": "text",
    "diag_wifi_ssid": "text",
    "storage_health": "option",
    "zigbee_gateway_health": "option",
    **dict.fromkeys(
        (
            "battery_level",
            "battery_temperature",
            "diag_cpu",
            "diag_memory",
            "diag_soc_temp",
            "diag_wifi_outages_24h",
            "diag_wifi_rssi",
            "humidity",
            "illuminance",
            "proximity_level",
            "room_humidity",
            "room_noise_level",
            "room_temp",
            "temperature",
        ),
        "number",
    ),
}


@pytest.mark.parametrize(
    "descriptor",
    [item for item in CHANNEL_DESCRIPTORS if item["platform"] == "sensor"],
    ids=lambda descriptor: descriptor["channel"],
)
def test_sensor_values_are_typed_as_the_descriptor_declares(
    descriptor: dict[str, Any],
) -> None:
    """The validator types each producer sensor's values from its descriptor."""
    validate = transport_protocol._VALUE_VALIDATORS["sensor"]
    kind = _SENSOR_KINDS[descriptor["channel"]]
    samples = {**_SAMPLES, "option": list(descriptor["options"] or ())}
    for accepted in samples[kind]:
        assert validate(accepted, descriptor) == accepted
    for other_kind, values in samples.items():
        if other_kind == kind or (kind == "text" and other_kind == "number"):
            continue
        for value in values:
            # A text sensor carries any bounded string, including a timestamp.
            if kind == "text" and isinstance(value, str):
                continue
            with pytest.raises(transport_protocol.ValueRejected):
                validate(value, descriptor)


@pytest.mark.parametrize(
    "vector", VECTORS["messages"], ids=lambda vector: vector["name"]
)
def test_message_conformance_vectors(vector: dict[str, Any]) -> None:
    """Each vector message validates, or fails, exactly as the vector says."""
    message = vector["message"]
    schema = {**SCHEMAS, **VOICE_SCHEMAS}[message["type"]]
    if vector["valid"]:
        schema(message)
    else:
        with pytest.raises(vol.Invalid):
            schema(message)


def _stream_key(value: Any) -> str:
    """Return one wire-format stream key, or reject it like the panel does."""
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{43}", value) is None:
        raise vol.Invalid("invalid stream key")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except ValueError as err:
        raise vol.Invalid("invalid stream key") from err
    if len(decoded) != 32:
        raise vol.Invalid("invalid stream key")
    return value


def _hello_result_conforms(
    result: dict[str, Any], offered_capabilities: list[str]
) -> None:
    """Check a hello result as a panel reads it, raising on what it refuses."""
    integration = vol.Schema({vol.Required("version"): str}, extra=vol.ALLOW_EXTRA)
    channels = vol.Schema(
        {
            vol.Required("accepted"): int,
            vol.Required("unknown"): [str],
        },
        extra=vol.ALLOW_EXTRA,
    )
    voice_stream = vol.Schema(
        {
            vol.Required("server_id"): vol.Match(r"^[A-Za-z0-9_-]{43}$"),
            vol.Required("psk"): _stream_key,
        },
        extra=vol.ALLOW_EXTRA,
    )
    vol.Schema(
        {
            vol.Required("protocol"): vol.All(
                int, vol.Range(transport.PROTOCOL_MIN, transport.PROTOCOL_MAX)
            ),
            vol.Required("session"): transport_protocol._session_token,
            vol.Required("capabilities"): [
                vol.In(transport_protocol.KNOWN_CAPABILITIES)
            ],
            vol.Optional("voice_stream_session"): object,
            vol.Required("integration"): integration,
            vol.Required("channels"): channels,
        },
        extra=vol.ALLOW_EXTRA,
    )(result)
    if not set(result["capabilities"]) <= set(offered_capabilities):
        raise vol.Invalid(
            "the integration granted a capability the panel did not offer"
        )
    if transport_protocol.CAPABILITY_VOICE_STREAM_SESSION in result["capabilities"]:
        if "voice_stream_session" not in result:
            raise vol.Invalid("a voice stream grant needs its server and key")
        voice_stream(result["voice_stream_session"])


_STREAM_ID = vol.Match(voice.STREAM_ID_PATTERN)


def _base64(value: Any) -> str:
    if type(value) is not str:
        raise vol.Invalid("not base64")
    try:
        base64.b64decode(value, validate=True)
    except ValueError as err:
        raise vol.Invalid("not base64") from err
    return value


def _true(value: Any) -> bool:
    if value is not True:
        raise vol.Invalid("stream is true when present")
    return True


_VOICE_STREAM_EVENTS = {
    "sendspin": vol.Schema(
        {
            vol.Required("kind"): "sendspin",
            vol.Required("frame"): _base64,
            vol.Required("text"): bool,
            vol.Required("stream_id"): vol.Any(None, _STREAM_ID),
        }
    ),
    "voice_stream_end": vol.Schema(
        {
            vol.Required("kind"): "voice_stream_end",
            vol.Required("stream_id"): _STREAM_ID,
            vol.Required("outcome"): vol.In(["played", "preempted", "failed"]),
            vol.Required("listen_after"): bool,
        }
    ),
}


def _voice_stream_event_conforms(payload: dict[str, Any]) -> None:
    """Read a voice stream event, or a play that names a stream, as a panel does.

    ``sendspin`` and ``voice_stream_end`` events have exact shapes. A
    ``voice_announce`` event, a voice run ``play`` event or a media ``play``
    command value streams only with ``stream: true`` and the ``stream_id`` it
    names; without both the panel plays its URL.
    """
    if (schema := _VOICE_STREAM_EVENTS.get(payload.get("kind", ""))) is not None:
        schema(payload)
        return
    vol.Schema(
        {
            vol.Inclusive("stream", "stream"): _true,
            vol.Inclusive("stream_id", "stream"): _STREAM_ID,
        },
        extra=vol.ALLOW_EXTRA,
    )(payload)


@pytest.mark.parametrize(
    "vector", VECTORS["voiceStream"], ids=lambda vector: vector["name"]
)
def test_voice_stream_conformance_vectors(vector: dict[str, Any]) -> None:
    """Each voice stream event or streamed play is read, or refused, as it says."""
    if vector["valid"]:
        _voice_stream_event_conforms(vector["payload"])
    else:
        with pytest.raises(vol.Invalid):
            _voice_stream_event_conforms(vector["payload"])


@pytest.mark.parametrize(
    "vector", VECTORS["results"], ids=lambda vector: vector["name"]
)
def test_hello_result_conformance_vectors(vector: dict[str, Any]) -> None:
    """Each hello result vector is read, or refused, exactly as it says."""
    if "request" in vector:
        transport_protocol.HELLO_SCHEMA(vector["request"])
    if vector["valid"]:
        _hello_result_conforms(vector["result"], vector["offeredCapabilities"])
    else:
        with pytest.raises(vol.Invalid):
            _hello_result_conforms(vector["result"], vector["offeredCapabilities"])


@pytest.mark.parametrize(
    "vector", VECTORS["observations"], ids=lambda vector: vector["name"]
)
def test_observation_conformance_vectors(vector: dict[str, Any]) -> None:
    """Each vector value is accepted, or rejected, for its catalogue channel."""
    descriptor = _BY_CHANNEL[vector["channel"]]
    validate = transport_protocol._VALUE_VALIDATORS[descriptor["platform"]]
    if vector["accepted"]:
        validate(vector["value"], descriptor)
    else:
        with pytest.raises(transport_protocol.ValueRejected):
            validate(vector["value"], descriptor)


# ---------------------------------------------------------------------------
# English text for every surface this integration ships.


@pytest.mark.parametrize(
    "descriptor",
    [
        descriptor
        for descriptor in CHANNEL_DESCRIPTORS
        if descriptor["channel"] not in NOT_RENDERED
        and catalogue_entry(descriptor) is not None
    ],
    ids=lambda descriptor: descriptor["channel"],
)
def test_every_rendered_channel_has_english_text(descriptor: dict[str, Any]) -> None:
    """Name, option states and attribute names resolve under the entity tree."""
    entry = catalogue_entry(descriptor)
    assert entry is not None
    node = ENGLISH["entity"].get(entry["platform"], {}).get(entry["translation_key"])
    assert isinstance(node, dict)
    name = node.get("name")
    assert isinstance(name, str) and name.strip()
    assert ("{index}" in name) == (entry["family"] is not None)
    codes = {*(descriptor["options"] or ()), *entry.get("options", ())}
    if entry["platform"] == "event":
        # Event types name the panel's keys; they have no state text.
        codes = set()
    for code in codes:
        if entry["platform"] == "light":
            states = node.get("state_attributes", {}).get("effect", {}).get("state", {})
        else:
            states = node.get("state", {})
        assert str(states.get(code, "")).strip(), code
    for attribute in entry["attributes"]:
        names = node.get("state_attributes", {}).get(attribute, {})
        assert str(names.get("name", "")).strip(), attribute


def _module_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for node in tree.body:
        target = value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if (
            isinstance(target, ast.Name)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            constants[target.id] = value.value
    # Constants that alias another constant, such as an issue key naming an error.
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(
            getattr(node, "value", None), ast.Name
        ):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            source = node.value
            assert isinstance(source, ast.Name)
            if isinstance(target, ast.Name) and source.id in constants:
                constants[target.id] = constants[source.id]
    return constants


def _resolve(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    return None


def _raised_translation_keys() -> dict[str, set[str]]:
    """Return every translation key the integration raises or reports, by category."""
    # Source-text reason: check the published English catalogue against static
    # producer keys without manufacturing every exceptional runtime condition.
    keys: dict[str, set[str]] = {"exceptions": set(), "issues": set()}
    trees = {
        path.stem: ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(INTEGRATION.glob("*.py"))
    }
    own = {module: _module_constants(tree) for module, tree in trees.items()}
    for module, tree in trees.items():
        parents = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }
        path = INTEGRATION / f"{module}.py"
        constants = dict(own[module])
        # A key may be raised with a constant defined in a sibling module.
        for statement in tree.body:
            if isinstance(statement, ast.ImportFrom) and statement.level == 1:
                sibling = own.get(statement.module or "", {})
                for alias in statement.names:
                    if alias.name in sibling:
                        constants[alias.asname or alias.name] = sibling[alias.name]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else getattr(node.func, "id", "")
            )
            if name == "_update_error" and node.args:
                argument = node.args[0]
                branches = (
                    (argument.body, argument.orelse)
                    if isinstance(argument, ast.IfExp)
                    else (argument,)
                )
                for branch in branches:
                    key = _resolve(branch, constants)
                    assert key is not None, f"{path.name}:{node.lineno}"
                    keys["exceptions"].add(key)
                continue
            for keyword in node.keywords:
                if keyword.arg != "translation_key":
                    continue
                if name in {"send_error", "SelectSelectorConfig"}:
                    # Panel errors and selector options have separate catalogues.
                    continue
                value = keyword.value
                if isinstance(value, ast.Name) and _resolve(value, constants) is None:
                    scope = parents[node]
                    while not isinstance(
                        scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Module
                    ):
                        scope = parents[scope]
                    choices = [
                        assignment.value
                        for assignment in ast.walk(scope)
                        if isinstance(assignment, ast.Assign)
                        and assignment.lineno < node.lineno
                        and len(assignment.targets) == 1
                        and isinstance(assignment.targets[0], ast.Name)
                        and assignment.targets[0].id == value.id
                    ]
                    if len(choices) != 1 or not isinstance(choices[0], ast.IfExp):
                        # A helper's parameter or dynamic key; callers cover it.
                        continue
                    value = choices[0]
                # A choice between two keys needs words for both.
                for branch in (
                    (value.body, value.orelse)
                    if isinstance(value, ast.IfExp)
                    else (value,)
                ):
                    key = _resolve(branch, constants)
                    assert key is not None, f"{path.name}:{node.lineno}"
                    category = (
                        "issues" if name == "async_create_issue" else "exceptions"
                    )
                    keys[category].add(key)
    return keys


def test_every_raised_exception_and_issue_has_english_text() -> None:
    """A translated error or Repairs issue can never ship without its words."""
    keys = _raised_translation_keys()

    assert "health_update_failed" in keys["exceptions"]
    assert "update_busy" in keys["exceptions"]
    assert keys["issues"], "No raised Repairs issues were discovered"
    # The binding issue is raised under a constant, which the scan above misses.
    issues = keys["issues"] | {transport_binding.ISSUE_PANEL_USER_MISMATCH}
    assert "panel_user_mismatch" in issues
    for key in keys["exceptions"]:
        assert str(ENGLISH["exceptions"].get(key, {}).get("message", "")).strip(), key
    for key in issues:
        assert str(ENGLISH["issues"].get(key, {}).get("title", "")).strip(), key


# Codes a native command raises, held in variables the scan above cannot follow.
COMMAND_ERROR_KEYS = sorted(
    {*CONTRACT["outcome_codes"], "panel_unavailable", "approval_pending"}
)


def test_command_error_keys_are_the_integrations_own() -> None:
    """The translated command errors are the outcome codes and two of its own."""
    assert set(COMMAND_ERROR_KEYS) == transport_protocol.COMMAND_ERRORS
    assert {
        transport_protocol.ERR_PANEL_UNAVAILABLE,
        transport_protocol.ERR_APPROVAL_PENDING,
        transport_protocol.ERR_NOT_COMMANDABLE,
    } <= transport_protocol.COMMAND_ERRORS


@pytest.mark.parametrize("key", COMMAND_ERROR_KEYS)
def test_every_command_error_has_english_text(key: str) -> None:
    """A command outcome can never raise an untranslated error."""
    assert str(ENGLISH["exceptions"].get(key, {}).get("message", "")).strip(), key


APP_MANAGE_REPLIES = {
    "command_result_manage_local_adb_unavailable": "local_adb_unavailable",
    "command_result_manage_local_adb_busy": "busy",
    "command_result_manage_backup_store_unsupported": "unsupported",
    "command_result_manage_backup_invalid_request": "invalid-request",
    "command_result_manage_backup_session_closed": "session_closed",
    "command_result_manage_backup_changed": "changed",
    "command_result_manage_backup_busy": "busy",
    "command_result_manage_backup_local_recovery_required": "local-recovery-required",
    "command_result_manage_backup_blob_unavailable": "blob-unavailable",
}


def test_app_manage_replies_carry_a_contract_code_and_their_reason() -> None:
    vectors = {v["name"]: v for v in VECTORS["messages"]}
    assert not set(APP_MANAGE_REPLIES) - set(vectors)
    for name, reason in APP_MANAGE_REPLIES.items():
        message = vectors[name]["message"]
        transport_protocol.COMMAND_RESULT_SCHEMA(message)
        assert message["code"] in transport_protocol.OUTCOME_CODES, name
        assert message["result"]["code"] == reason, name
