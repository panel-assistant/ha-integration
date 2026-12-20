"""Property tests for the pure rules in ``local_commands``.

Covers the request grammar (``valid_args``), the reply bounds
(``bounded_fields``), the launcher index (``launch_index``), the grant
composition (``permission_grant_from_fields``), the identity pin and root
posture (``require_target``, ``root_mode_from_fields``) and the small reply
mappers (``notifications_state``, ``vendor_setup_warning``,
``restore_from_fields``, ``admin_from_fields``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import local_commands as lc
from custom_components.panel_assistant.adb_protocol import (
    AdbRootMode,
    InstallAdbError,
    InstallAdbErrorCode,
    _MalformedAdbResponse,
)
from custom_components.panel_assistant.app_identity import (
    EQUIVALENT_HOME_COMPONENTS,
    LAUNCH_COMPONENTS,
    PACKAGE_ID,
)
from custom_components.panel_assistant.vendor_provisioning import (
    UNREAD_SETUP_WARNING,
    ShellySetup,
    VendorSetup,
)

ARG = st.text(
    alphabet=st.characters(min_codepoint=0x21, max_codepoint=0x7E),
    min_size=1,
    max_size=159,
)
KEY = st.from_regex(r"[A-Za-z][A-Za-z0-9_.]{0,63}", fullmatch=True)
VALUE = st.text(
    alphabet=st.characters(
        min_codepoint=0x20, max_codepoint=0x7E, exclude_characters="="
    ),
    max_size=255,
)
FIELDS = st.dictionaries(KEY, VALUE, max_size=64)
WORDS = st.text(max_size=12)

IDENTITY = {"model": "NSPanel", "serial": "ABC123", "abi": "arm64-v8a", "sdk": "27"}
LAUNCHER = LAUNCH_COMPONENTS[PACKAGE_ID][0]


def _ok(fields):
    return {"ok": True, "fields": fields}


@given(st.sampled_from(sorted(lc.VERBS)), st.lists(ARG, max_size=3))
def test_valid_args_accepts_the_documented_grammar(verb, args):
    """Up to three printable, space-free ASCII args pass (``valid_args``)."""
    assert lc.valid_args(verb, tuple(args))


@given(
    st.sampled_from(sorted(lc.VERBS)),
    st.lists(ARG, max_size=2),
    st.one_of(
        st.just(""),
        st.text(min_size=1, max_size=5).map(lambda s: s + " "),
        st.text(alphabet="ab", min_size=160, max_size=170),
        st.text(alphabet="é\x7f\x00\t\n", min_size=1, max_size=3),
    ),
)
def test_valid_args_refuses_one_bad_argument(verb, good, bad):
    """Empty, spaced, overlong or non-ASCII args fail (``valid_args``)."""
    assert not lc.valid_args(verb, (*good, bad))


@given(
    st.sampled_from(sorted(lc.VERBS)),
    st.lists(ARG, min_size=4, max_size=6),
)
def test_valid_args_refuses_too_many_arguments(verb, args):
    """More than MAX_ARGS arguments are refused (``valid_args``)."""
    assert not lc.valid_args(verb, tuple(args))


@given(
    st.text(max_size=20).filter(lambda s: s not in lc.VERBS),
    st.lists(ARG, max_size=3),
)
def test_valid_args_refuses_unknown_verbs(verb, args):
    """A verb outside VERBS is refused whatever its arguments (``valid_args``)."""
    assert not lc.valid_args(verb, tuple(args))


@given(FIELDS)
def test_bounded_fields_returns_a_copy_of_in_bounds_replies(fields):
    """An in-bounds reply comes back unchanged (``bounded_fields``)."""
    size = sum(len(k) + len(v) + 2 for k, v in fields.items())
    if size > 4096:
        with pytest.raises(InstallAdbError) as err:
            lc.bounded_fields(_ok(fields))
        assert err.value.code is InstallAdbErrorCode.TARGET_RESPONSE_INVALID
    else:
        out = lc.bounded_fields(_ok(fields))
        assert out == fields
        assert out is not fields


@given(
    FIELDS,
    st.sampled_from(
        [
            lambda f: {"ok": True, "fields": f, "extra": 1},
            lambda f: {"ok": False, "fields": f},
            lambda f: {"ok": 1, "fields": f},
            lambda f: {"fields": f},
            lambda f: {"ok": True, "fields": list(f)},
            lambda f: [f],
        ]
    ),
)
def test_bounded_fields_refuses_malformed_envelopes(fields, shape):
    """Only ok-true plus a dict of fields passes (``bounded_fields``)."""
    with pytest.raises(InstallAdbError) as err:
        lc.bounded_fields(shape(fields))
    assert err.value.code is InstallAdbErrorCode.TARGET_RESPONSE_INVALID


@given(
    FIELDS,
    st.one_of(
        st.tuples(st.sampled_from(["1bad", "", "a b", "k=v", "é"]), VALUE),
        st.tuples(KEY, st.sampled_from(["a=b", "é", "x\ny", "x" * 256])),
        st.tuples(KEY, st.integers().map(str).map(int)),
    ),
)
def test_bounded_fields_refuses_one_bad_pair(fields, pair):
    """A key or value outside the helper's character rules refuses the whole reply."""
    key, value = pair
    with pytest.raises(InstallAdbError):
        lc.bounded_fields(_ok({**fields, key: value}))


@given(st.integers(65, 70))
def test_bounded_fields_refuses_too_many_fields(count):
    """More than MAX_FIELDS fields are refused (``bounded_fields``)."""
    with pytest.raises(InstallAdbError):
        lc.bounded_fields(_ok({f"k{i}": "" for i in range(count)}))


@given(st.sampled_from(sorted(LAUNCH_COMPONENTS)), st.data())
def test_launch_index_is_the_position_in_the_launch_table(package, data):
    """The index is the launcher's position in LAUNCH_COMPONENTS (``launch_index``)."""
    table = LAUNCH_COMPONENTS[package]
    i = data.draw(st.integers(0, len(table) - 1))
    assert lc.launch_index(package, table[i]) == str(i)


@given(WORDS, WORDS)
def test_launch_index_refuses_unknown_launchers(package, component):
    """An unknown package or launcher is INVALID_REQUEST (``launch_index``)."""
    if package in LAUNCH_COMPONENTS and component in LAUNCH_COMPONENTS[package]:
        return
    with pytest.raises(InstallAdbError) as err:
        lc.launch_index(package, component)
    assert err.value.code is InstallAdbErrorCode.INVALID_REQUEST


OPS = st.sampled_from(["allow", "deny", "ignore", "errored", "foreground", "default"])
GRANT = st.sampled_from(["granted", "denied", "unsupported", "unknown"])


@st.composite
def _grant_inputs(draw):
    repair = {
        f"op.{op}": draw(OPS)
        for op in ("WRITE_SETTINGS", "SYSTEM_ALERT_WINDOW", "REQUEST_INSTALL_PACKAGES")
    }
    repair |= {
        "camera": draw(GRANT),
        "microphone": draw(GRANT),
        "secure_settings": draw(GRANT),
        "accessibility": draw(st.sampled_from(["granted", "unknown"])),
        "accessibility_enabled": draw(st.sampled_from(["0", "1", "unknown"])),
        "device": draw(st.sampled_from(["meta", "shelly", "other"])),
        "vendor": draw(st.sampled_from(["shelly", "meta", "other"])),
    }
    home = {
        "policy": draw(st.sampled_from(lc._HOME_POLICIES)),
        "chooser": draw(st.sampled_from([*lc.CHOOSER_OUTCOMES, "bogus"])),
        "home": draw(st.sampled_from(["x/y", *EQUIVALENT_HOME_COMPONENTS[LAUNCHER]])),
    }
    return repair, home


@given(_grant_inputs())
def test_grant_never_lists_a_denied_grant_as_missing(inputs):
    """Grants the owner turned off are kept in ``denied``, not ``missing``."""
    repair, home = inputs
    grant = lc.permission_grant_from_fields(repair, home, LAUNCHER)
    assert not set(grant.denied) & set(grant.missing)
    for name, key in zip(
        lc._OP_NAMES,
        ("WRITE_SETTINGS", "SYSTEM_ALERT_WINDOW", "REQUEST_INSTALL_PACKAGES"),
        strict=True,
    ):
        op = repair[f"op.{key}"]
        assert (name in grant.denied) == (op in lc._OP_DENIED)
        assert (name in grant.missing) == (op != "allow" and op not in lc._OP_DENIED)
    assert ("accessibility service" in grant.missing) == (
        repair["accessibility"] != "granted" or repair["accessibility_enabled"] != "1"
    )
    for key in ("camera", "microphone"):
        assert (key in grant.denied) == (repair[key] == "denied")
        assert (key in grant.missing) == (
            repair[key] not in ("granted", "unsupported", "denied")
        )
    assert ("secure settings" in grant.missing) == (
        repair["secure_settings"] not in ("granted", "unsupported")
    )


@given(_grant_inputs())
def test_grant_denials_read_home_and_chooser(inputs):
    """Denial, home and chooser flags follow the replies (grant composition)."""
    repair, home = inputs
    grant = lc.permission_grant_from_fields(repair, home, LAUNCHER)
    unknown = any(
        repair[f"op.{k}"] not in ("allow", *lc._OP_DENIED)
        for k in ("WRITE_SETTINGS", "SYSTEM_ALERT_WINDOW", "REQUEST_INSTALL_PACKAGES")
    ) or "unknown" in (repair["camera"], repair["microphone"])
    assert grant.denials_read == (not unknown)
    assert grant.home == (home["home"] in EQUIVALENT_HOME_COMPONENTS[LAUNCHER])
    assert grant.chooser == (
        home["chooser"] if home["chooser"] in lc.CHOOSER_OUTCOMES else None
    )


@given(_grant_inputs(), st.data())
def test_grant_with_a_missing_field_is_the_refused_readback(inputs, data):
    """A reply lacking any required field reads as one unread ``grant readback``."""
    repair, home = inputs
    which, source = data.draw(
        st.sampled_from([(k, "repair") for k in repair] + [(k, "home") for k in home])
    )
    target = repair if source == "repair" else home
    del target[which]
    grant = lc.permission_grant_from_fields(repair, home, LAUNCHER)
    assert grant.missing == ("grant readback",)
    assert not grant.home
    assert grant.chooser is None


@given(
    _grant_inputs(),
    st.sampled_from(["accessibility", "accessibility_enabled", "vendor", "policy"]),
    WORDS,
)
def test_grant_with_an_out_of_vocabulary_value_is_refused(inputs, key, word):
    """A value outside the helper's vocabulary refuses the whole readback."""
    repair, home = inputs
    allowed = {
        "accessibility": ("granted", "unknown"),
        "accessibility_enabled": ("0", "1", "unknown"),
        "vendor": ("shelly", "meta", "other"),
        "policy": ("builtin", "retained", "restore", "claimed", "shell", "none"),
    }[key]
    if word in allowed:
        return
    (home if key == "policy" else repair)[key] = word
    grant = lc.permission_grant_from_fields(repair, home, LAUNCHER)
    assert grant.missing == ("grant readback",)


@given(WORDS)
def test_notifications_state_only_passes_granted_or_denied(word):
    """Other than granted or denied is unknown (``notifications_state``)."""
    out = lc.notifications_state({"notifications": word})
    assert out == (word if word in ("granted", "denied") else "unknown")
    assert lc.notifications_state({}) == "unknown"


@given(
    st.one_of(st.none(), WORDS, st.sampled_from(["meta", "shelly", "other"])),
    st.one_of(st.none(), WORDS, st.sampled_from(["0", "1"])),
)
def test_vendor_setup_warning_follows_the_shell_routes_rule(device, converged):
    """Unreadable fields warn as unread; converged or other vendors do not."""
    fields = {}
    if device is not None:
        fields["device"] = device
    if converged is not None:
        fields["converged"] = converged
    out = lc.vendor_setup_warning(fields)
    if device not in ("meta", "shelly", "other") or converged not in ("0", "1"):
        assert out == UNREAD_SETUP_WARNING
    elif device == "other" or converged == "1":
        assert out is None
    else:
        assert out == (VendorSetup.warning if device == "meta" else ShellySetup.warning)


@given(st.one_of(st.none(), WORDS, st.sampled_from(["restored", "unrestored", "none"])))
def test_restore_from_fields_returns_only_known_results(result):
    """A known result is returned as is; any other reply is unreachable."""
    fields = {} if result is None else {"result": result}
    if result in ("restored", "unrestored", "none"):
        assert lc.restore_from_fields(fields) == result
    else:
        with pytest.raises(InstallAdbError) as err:
            lc.restore_from_fields(fields)
        assert err.value.code is InstallAdbErrorCode.TARGET_UNREACHABLE


@given(st.one_of(st.none(), WORDS, st.just("active")), WORDS)
def test_admin_from_fields_is_active_only_for_active(admin, home):
    """Only the word ``active`` reads as active (``admin_from_fields``)."""
    fields = {"home": home}
    if admin is not None:
        fields["admin"] = admin
    assert lc.admin_from_fields(fields) == (admin == "active", home)
    assert lc.admin_from_fields({}) == (False, "")


@given(st.one_of(st.text(max_size=20), st.just("absent")))
def test_refusal_code_decides_the_error_code(refusal):
    """Only ``absent`` maps to installed-package-missing; the code is kept."""
    err = lc.LocalCommandRefused(refusal)
    assert err.refusal == refusal
    assert err.code is (
        InstallAdbErrorCode.INSTALLED_PACKAGE_MISSING
        if refusal == "absent"
        else InstallAdbErrorCode.TARGET_UNREACHABLE
    )


ROOT_CASES = [
    ("0", "0", "0", "absent", AdbRootMode.ROOT_ADBD),
    ("0", "1", "1", "present", AdbRootMode.ROOT_ADBD),
    ("2000", "1", "0", "present", AdbRootMode.ROOT_SU),
    ("2000", "0", "1", "present", AdbRootMode.ROOT_SU),
    ("2000", "1", "0", "absent", AdbRootMode.ROOTLESS),
]


@given(st.sampled_from(ROOT_CASES), st.sampled_from(["x", "arm64-v8a"]))
def test_root_mode_and_target_pin(case, abi):
    """Postures classify as the shell readback; a different panel is TARGET_CHANGED."""
    uid, secure, debuggable, su, mode = case
    fields = {
        **IDENTITY,
        "uid": uid,
        "secure": secure,
        "debuggable": debuggable,
        "su": su,
    }
    assert lc.root_mode_from_fields(fields) is mode
    target = SimpleNamespace(
        model=IDENTITY["model"],
        serial=IDENTITY["serial"],
        primary_abi="arm64-v8a",
        android_sdk=27,
    )
    other = SimpleNamespace(**{**vars(target), "primary_abi": abi})
    if abi == "arm64-v8a":
        assert lc.require_target(fields, other) is mode
    else:
        with pytest.raises(InstallAdbError) as err:
            lc.require_target(fields, other)
        assert err.value.code is InstallAdbErrorCode.TARGET_CHANGED


@given(st.sampled_from(["model", "serial", "abi", "sdk", "uid", "su"]))
def test_missing_reply_field_is_malformed(key):
    """A reply lacking identity or posture fields is a malformed response."""
    fields = {**IDENTITY, "uid": "0", "secure": "0", "debuggable": "0", "su": "absent"}
    del fields[key]
    with pytest.raises(_MalformedAdbResponse):
        lc.root_mode_from_fields(fields)


@given(st.integers(0, 64), st.integers(0, 3))
def test_bounded_fields_key_and_size_limits_are_exact(extra, slack):
    """Keys of 64 chars pass, 65 fail; a reply is within 4096 bytes, not over."""
    key = "k" * (1 + extra)
    if len(key) <= 64:
        assert lc.bounded_fields(_ok({key: ""})) == {key: ""}
    with pytest.raises(InstallAdbError):
        lc.bounded_fields(_ok({"k" * 65: ""}))
    # 16 fields of 255 chars: each costs len(key) + 255 + 2.
    base = {f"f{i:02d}": "v" * 255 for i in range(15)}
    used = sum(len(k) + len(v) + 2 for k, v in base.items())
    pad = 4096 - used - 3 - 2  # key "pad" and the 2 separator bytes
    assert lc.bounded_fields(_ok({**base, "pad": "v" * pad}))
    with pytest.raises(InstallAdbError):
        lc.bounded_fields(_ok({**base, "pad": "v" * (pad + 1 + slack)}))
