"""Properties of the request validation in ``notifications.py``.

Covers the pure helpers ``_plain``, ``_same_ha_path``, ``_valid_push_sound`` and
``_request``: bounded text and path admission, the Companion sound shape, that
``_request`` only ever refuses with a ``HomeAssistantError``, never mutates the
caller's data, and that what it admits stays inside the documented bounds
(ttl, tag, actions, timeout, sticky, TTS text, command messages, request size).
"""

from __future__ import annotations

import copy
import json

from homeassistant.exceptions import HomeAssistantError
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import notifications as n

_TEXT = st.text(max_size=40)
_JSON = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(-5, 100000)
    | st.floats(allow_nan=False, allow_infinity=False)
    | _TEXT,
    lambda kids: st.lists(kids, max_size=4) | st.dictionaries(_TEXT, kids, max_size=4),
    max_leaves=12,
)
_SMALL_TEXT = st.text(
    alphabet=st.characters(codec="utf-8", categories=("L", "N", "P", "Zs", "Cc")),
    min_size=0,
    max_size=20,
)
_PATHS = st.sampled_from(
    [
        "/local/a.png",
        "/lovelace/0",
        "//evil/x",
        "/a\\b",
        "/a b",
        "/\x7f",
        "/",
        "http://x",
    ]
)
_ACTION = st.fixed_dictionaries(
    {"action": st.sampled_from(["A", "B", "URI", "A", "x" * 129, "a\x7fb"])},
    optional={
        "title": st.sampled_from(["Go", "Open", "", "t" * 97]),
        "uri": _PATHS,
        "behavior": st.just("textInput"),
    },
).map(lambda a: {"title": "Go", **a} if "title" not in a else a)
_DATA = st.fixed_dictionaries(
    {},
    optional={
        "ttl": st.sampled_from([0, 60, 3600, 3601, 36000, -1, True, 1.5]),
        "priority": st.sampled_from(["normal", "high", "low"]),
        "push": st.fixed_dictionaries(
            {},
            optional={
                "interruption-level": st.sampled_from(
                    ["passive", "active", "time-sensitive", "critical", "x"]
                ),
                "sound": st.sampled_from(["default", "a/b"])
                | st.fixed_dictionaries(
                    {"name": st.just("chime")},
                    optional={
                        "critical": st.sampled_from([0, 1, 2, True, 0.0]),
                        "volume": st.sampled_from([0, 1, 0.5, -0.1, 1.5, 2, True]),
                    },
                ),
            },
        ),
        "image": _PATHS,
        "entity_id": _JSON
        | st.sampled_from(["camera.porch", "camera.", "camera.A b", "light.porch"]),
        "actions": st.lists(_ACTION, max_size=5),
        "tag": st.sampled_from(
            ["t1", "", "a\x7fb", "t" * 128, "t" * 129, "\u00e9" * 64]
        ),
        "timeout": st.sampled_from([0, 1, 60, 86400, 86401, -1]),
        "sticky": st.sampled_from([True, False, "true", "false", "yes", 1]),
        "tts_text": _SMALL_TEXT,
        "sound": _JSON,
        "video": _JSON,
        "extra": _JSON,
    },
)
_MESSAGE = (
    _SMALL_TEXT
    | st.sampled_from(["TTS", "hello", "command_x", "clear_notification"])
    | _JSON
)
_TITLE = st.none() | _SMALL_TEXT | _JSON


def _outcome(message, title, data):
    try:
        return n._request(message, title, data), None
    except HomeAssistantError as err:
        return None, err


@given(
    value=_JSON | _SMALL_TEXT | st.sampled_from(["a\x7fb", "\x7f", "ok", "caf\u00e9"]),
    bound=st.integers(1, 200),
)
def test_plain_matches_its_documented_rule(value, bound):
    """_plain admits exactly non-empty text within the UTF-8 byte bound with no
    control characters (docstring of ``_plain``)."""
    expected = (
        isinstance(value, str)
        and 0 < len(value.encode("utf-8", "surrogatepass")) <= bound
        and not any(ord(c) < 32 or c == "\x7f" for c in value)
    )
    try:
        assert n._plain(value, bound) is expected
    except UnicodeEncodeError:
        assert isinstance(value, str)


@given(
    value=_JSON
    | _SMALL_TEXT
    | _PATHS
    | st.text(max_size=12).map(lambda s: "/" + s)
    | st.text(max_size=12).map(lambda s: "//" + s)
)
def test_same_ha_path_admits_only_root_relative_text(value):
    """_same_ha_path only admits a '/'-rooted path with no authority, backslash,
    whitespace or control text (docstring of ``_same_ha_path``)."""
    if not n._same_ha_path(value):
        return
    assert isinstance(value, str)
    assert value.startswith("/") and not value.startswith("//")
    assert len(value) > 1
    assert "\\" not in value
    assert all(c > " " and c != "\x7f" for c in value)


@given(
    value=st.one_of(
        _JSON,
        _SMALL_TEXT,
        st.sampled_from(["chime", "a/b", "_x y.z", "", "x" * 129]),
        st.fixed_dictionaries(
            {},
            optional={
                "name": st.sampled_from(["chime", "a/b", "x" * 129]),
                "critical": st.sampled_from([0, 1, 2, True, False, 0.0, "1"]),
                "volume": st.sampled_from([0, 1, 0.5, -0.1, 1.5, 2, True, "1", None]),
                "other": st.just(1),
            },
        ),
    )
)
@settings(max_examples=400)
def test_push_sound_shape(value):
    """A Companion sound is a name or a dict of only name/critical/volume with
    critical 0 or 1 and volume in 0..1 (docstring of ``_valid_push_sound``)."""
    result = n._valid_push_sound(value)
    if isinstance(value, dict):
        if value.keys() - {"name", "critical", "volume"}:
            assert result is False
        if result:
            assert type(value.get("critical", 0)) is int
            assert value.get("critical", 0) in (0, 1)
            assert 0 <= value.get("volume", 1) <= 1
            assert isinstance(value.get("name"), str)
    elif result:
        assert isinstance(value, str)
        assert value[0].isalnum() or value[0] == "_"
        assert "/" not in value and ":" not in value and len(value) <= 128


@given(message=_MESSAGE, title=_TITLE, data=st.none() | _DATA | _JSON)
@settings(max_examples=200)
def test_request_only_refuses_with_home_assistant_error(message, title, data):
    """_request validates before delivery: any input either yields a _Request or
    raises HomeAssistantError, never another exception (docstring of
    ``_request``)."""
    request, err = _outcome(message, title, data)
    assert (request is None) != (err is None)


@given(message=_MESSAGE, title=_TITLE, data=st.none() | _DATA | _JSON)
@settings(max_examples=200)
def test_request_is_deterministic_and_leaves_input_unchanged(message, title, data):
    """A refused or admitted request never mutates the caller's data and gives
    the same answer twice (``_request`` validates 'before attempting any
    delivery')."""
    before = copy.deepcopy(data)
    first, first_err = _outcome(message, title, data)
    assert data == before
    second, second_err = _outcome(message, title, data)
    assert first == second
    assert (first_err is None) == (second_err is None)
    if first_err is not None:
        assert first_err.translation_key == second_err.translation_key


@given(
    message=st.sampled_from(["TTS", "hello", "hi"]) | _SMALL_TEXT,
    title=st.none() | st.sampled_from([" x ", "t", ""]) | _SMALL_TEXT,
    data=st.none() | _DATA,
)
@settings(max_examples=300)
def test_admitted_request_stays_inside_documented_bounds(message, title, data):
    """An admitted request respects the module bounds: ttl 0..3600, tag within
    128 bytes, at most MAX_ACTIONS actions, timeout 1..MAX_TIMEOUT_S, a
    sticky flag only from true/false, and a prominence level from the known set
    (``_request`` and the MAX_* constants)."""
    request, _ = _outcome(message, title, data)
    if request is None:
        return
    assert 0 <= request.ttl <= 3600
    sticky = data.get("sticky", False) if data else False
    assert request.sticky is (request.speech is None and sticky in (True, "true"))
    assert isinstance(message, str) and message
    assert not message.startswith("command_")
    assert message not in {"clear_notification", "request_location_update"}
    assert request.notification["prominence"] in (
        "passive",
        "active",
        "time-sensitive",
        "critical",
    )
    if request.speech is None:
        assert request.notification["message"] == message
        if title is None:
            assert "title" not in request.notification
        else:
            assert request.notification["title"] == title
        if request.tag is not None:
            assert 0 < len(request.tag.encode()) <= 128
        for action in request.notification.get("actions", []):
            assert 0 < len(action["action"].encode()) <= 128
            assert 0 < len(action["title"].encode()) <= 96
        actions = request.notification.get("actions", [])
        assert len(actions) <= n.MAX_ACTIONS
        names = [a["action"] for a in actions if a["action"] != "URI"]
        assert len(names) == len(set(names))
        for action in actions:
            if "uri" in action:
                assert action["action"] == "URI"
                assert n._same_ha_path(action["uri"])
        if "timeout" in request.notification:
            assert 0 < request.notification["timeout"] <= n.MAX_TIMEOUT_S
        if "image" in request.notification:
            assert n._same_ha_path(request.notification["image"])
    else:
        assert message == "TTS"
        assert request.speech.strip()
        assert len(request.speech.encode()) <= n.MAX_TTS_TEXT_BYTES
        assert set(request.notification) == {"prominence"}
        assert request.tag is None and request.sticky is False


@given(
    suffix=st.text(max_size=10),
    data=st.none() | _DATA,
    title=st.none() | _SMALL_TEXT,
)
def test_companion_commands_are_always_unsupported(suffix, data, title):
    """Companion device commands (a 'command_' message or the two named
    commands) are refused as unsupported, never delivered as text (``_request``)."""
    for message in (
        "command_" + suffix,
        "clear_notification",
        "request_location_update",
    ):
        request, err = _outcome(message, title, data)
        assert request is None
        assert err is not None
        assert err.translation_key in (
            "notification_unsupported",
            "notification_invalid",
        )


@given(pad=st.integers(16300, 16400))
@settings(max_examples=60)
def test_request_size_limit_is_exactly_max_request_bytes(pad):
    """A request is refused exactly when its JSON text exceeds MAX_REQUEST_BYTES;
    unknown options alone never refuse it (``_request`` size check)."""
    message, data = "hi", {"extra": "z" * pad}
    size = len(
        json.dumps(
            {"message": message, "title": None, "data": data}, ensure_ascii=False
        ).encode()
    )
    request, err = _outcome(message, None, data)
    assert (request is not None) == (size <= n.MAX_REQUEST_BYTES)
    if err is not None:
        assert err.translation_key == "notification_invalid"


@given(count=st.integers(0, 6), uri_first=st.booleans())
def test_action_list_holds_one_to_max_actions(count, uri_first):
    """A list of otherwise valid actions is admitted exactly when it holds 1 to
    MAX_ACTIONS entries; several URI buttons may repeat but other ids may not
    (``_actions`` docstring and MAX_ACTIONS)."""
    items = [
        {"action": "URI", "title": "Go", "uri": "/lovelace/0"}
        if uri_first and i == 0
        else {"action": f"ACT{i}", "title": "Go"}
        for i in range(count)
    ]
    request, _ = _outcome("hi", None, {"actions": items})
    assert (request is not None) == (1 <= count <= n.MAX_ACTIONS)
    if request is not None:
        assert request.notification["actions"] == items
    dup = [{"action": "A", "title": "x"}] * 2
    assert _outcome("hi", None, {"actions": dup})[0] is None
    uris = [{"action": "URI", "title": "x", "uri": "/a"}] * 2
    assert _outcome("hi", None, {"actions": uris})[0] is not None


@given(
    ttl=st.integers(-3, 3604),
    timeout=st.integers(-3, 86404),
    sticky=st.sampled_from([True, False, "true", "false"]),
)
def test_ttl_timeout_and_sticky_boundaries(ttl, timeout, sticky):
    """ttl is an integer 0..3600, timeout 1..MAX_TIMEOUT_S and sticky a true or
    false flag, whose string form 'false' stays false (error text of
    ``_request``)."""
    data = {"ttl": ttl, "timeout": timeout, "sticky": sticky}
    request, _ = _outcome("hi", None, data)
    assert (request is not None) == (
        0 <= ttl <= 3600 and 1 <= timeout <= n.MAX_TIMEOUT_S
    )
    if request is not None:
        assert request.ttl == ttl
        assert request.notification["timeout"] == timeout
        assert request.sticky is (sticky in (True, "true"))


@given(
    text=st.text(max_size=30) | st.sampled_from(["", "   ", "\n", "hello", "x" * 2049]),
    other=st.sampled_from(["hello", "tts", "TTS "]),
)
def test_tts_text_is_spoken_only_for_the_tts_message(text, other):
    """A 'TTS' message needs non-blank tts_text within MAX_TTS_TEXT_BYTES and
    becomes speech only; any other message refuses tts_text (``_request``)."""
    request, _ = _outcome("TTS", None, {"tts_text": text})
    fits = len(text.encode("utf-8", "replace")) <= n.MAX_TTS_TEXT_BYTES
    assert (request is not None) == (bool(text.strip()) and fits)
    if request is not None:
        assert request.speech == text
        assert "message" not in request.notification
    refused, err = _outcome(other, None, {"tts_text": text})
    assert refused is None
    assert err.translation_key == "notification_unsupported"
