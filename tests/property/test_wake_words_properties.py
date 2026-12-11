"""Property tests for the pure surface of ``wake_words``.

Covers file-name to id derivation, shared model decoding, manifest validation,
community catalogue entry parsing, and the two small file helpers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import wake_words as ww

_HEX = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
_ID = st.from_regex(ww.WAKE_WORD_ID, fullmatch=True)
_PLAIN = st.text(
    alphabet=st.characters(blacklist_categories=("Cc", "Cs")), min_size=1, max_size=20
).filter(lambda s: s.strip())


@given(st.text(max_size=120))
def test_id_for_is_none_or_a_valid_id(name):
    """id_for returns None or an id the app's id pattern accepts (id_for)."""
    result = ww.id_for(name)
    assert result is None or ww.WAKE_WORD_ID.match(result)


@given(_ID.filter(lambda s: not s.endswith("_") and "__" not in s))
def test_id_for_keeps_a_valid_id_and_is_stable(wake_word_id):
    """A valid id (with or without a .tflite suffix) maps to itself (id_for)."""
    assert ww.id_for(wake_word_id) == wake_word_id
    assert ww.id_for(wake_word_id + ".tflite") == wake_word_id


@given(st.binary(min_size=1, max_size=300))
def test_decode_model_round_trips_with_its_hash(model):
    """Base64 of a model decodes to the bytes and their sha256 (_decode_model)."""
    encoded = base64.b64encode(model).decode()
    assert ww._decode_model(encoded) == (model, hashlib.sha256(model).hexdigest())


def test_decode_model_enforces_the_size_bound():
    """Empty and over-size models are refused, the largest is kept (_decode_model)."""
    big = b"\0" * ww.MAX_MODEL_BYTES
    assert ww._decode_model("") is None
    assert ww._decode_model(base64.b64encode(big).decode()) is not None
    assert ww._decode_model(base64.b64encode(big + b"\0").decode()) is None


@pytest.mark.xfail(
    strict=True,
    reason="_decode_model raises ValueError for non-ASCII text instead of None",
)
def test_decode_model_refuses_non_ascii_text_with_none():
    """Text that is not base64 at all is refused like any other bad model."""
    assert ww._decode_model("\x80") is None


def _manifest(**overrides):
    root = {
        "type": "micro",
        "wake_word": "Hey Test",
        "model": "model.tflite",
        "trained_languages": ["en"],
        "micro": {
            "probability_cutoff": 0.5,
            "feature_step_size": 10,
            "sliding_window_size": 5,
            "tensor_arena_size": 1000,
        },
    }
    root.update(overrides)
    return root


@given(
    cutoff=st.floats(min_value=0, max_value=1),
    step=st.integers(min_value=1, max_value=ww.MAX_FEATURE_STEP_SIZE_MS),
    window=st.integers(min_value=1, max_value=ww.MAX_SLIDING_WINDOW_SIZE),
    arena=st.integers(min_value=0, max_value=1048576),
    phrase=_PLAIN.map(lambda s: s[: ww.MAX_PHRASE]),
    languages=st.lists(
        st.text(alphabet="abcdefghijklmnop-", max_size=16), max_size=ww.MAX_LANGUAGES
    ),
)
def test_parse_manifest_accepts_a_well_formed_manifest(
    cutoff, step, window, arena, phrase, languages
):
    """A manifest within every bound is returned as its parsed JSON (parse_manifest)."""
    root = _manifest(
        wake_word=phrase,
        trained_languages=languages,
        micro={
            "probability_cutoff": cutoff,
            "feature_step_size": step,
            "sliding_window_size": window,
            "tensor_arena_size": arena,
        },
    )
    text = json.dumps(root)
    assert ww.parse_manifest("other", text) == json.loads(text)


@given(st.text(max_size=300))
def test_parse_manifest_refuses_only_with_wake_word_refused(text):
    """Text that is not a manifest is refused with WakeWordRefused (parse_manifest)."""
    try:
        result = ww.parse_manifest("id", text)
    except ww.WakeWordRefused:
        return
    assert isinstance(result, dict) and result["type"] == "micro"


_JSON = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(-(10**9), 10**9)
    | st.floats(allow_nan=False)
    | st.text(max_size=10),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=8,
)


@given(
    cutoff=_JSON,
    step=_JSON,
    window=_JSON,
    arena=_JSON,
    model=_JSON,
    phrase=_JSON,
    languages=_JSON,
)
def test_parse_manifest_mutated_fields_never_escape(
    cutoff, step, window, arena, model, phrase, languages
):
    """Mistyped manifest fields are refused or kept whole (parse_manifest)."""
    root = _manifest(
        model=model,
        wake_word=phrase,
        trained_languages=languages,
        micro={
            "probability_cutoff": cutoff,
            "feature_step_size": step,
            "sliding_window_size": window,
            "tensor_arena_size": arena,
        },
    )
    try:
        result = ww.parse_manifest("id", json.dumps(root))
    except ww.WakeWordRefused:
        return
    assert result == root


@given(_ID)
def test_parse_manifest_refuses_a_model_named_like_the_manifest(wake_word_id):
    """The model file may not be the manifest's own name (parse_manifest)."""
    text = json.dumps(_manifest(model=f"{wake_word_id}.json"))
    try:
        ww.parse_manifest(wake_word_id, text)
    except ww.WakeWordRefused:
        return
    raise AssertionError("accepted a model named like its manifest")


def _entry(**overrides):
    item = {
        "id": "some_word",
        "wake_word": "Some Word",
        "author": "A",
        "license": "MIT",
        "license_url": "https://example.com/l",
        "source": "https://example.com/s",
        "manifest_url": "https://example.com/m.json",
        "manifest_sha256": "a" * 64,
        "model_sha256": "b" * 64,
        "model_bytes": 1234,
    }
    item.update(overrides)
    return item


@given(
    wake_word_id=_ID,
    manifest_sha=_HEX,
    model_sha=_HEX,
    size=st.integers(min_value=1, max_value=10**9),
    text=_PLAIN,
)
def test_community_entry_keeps_every_field_of_a_good_entry(
    wake_word_id, manifest_sha, model_sha, size, text
):
    """A well-formed entry parses with its fields unchanged (_community_entry)."""
    item = _entry(
        id=wake_word_id,
        wake_word=text,
        manifest_sha256=manifest_sha,
        model_sha256=model_sha,
        model_bytes=size,
    )
    entry = ww._community_entry(item)
    assert entry is not None
    assert entry.id == wake_word_id
    assert entry.wake_word == text
    assert entry.manifest_sha256 == manifest_sha
    assert entry.model_sha256 == model_sha
    assert entry.model_bytes == size


@given(
    key=st.sampled_from(["license_url", "source", "manifest_url"]),
    value=st.text(max_size=30).filter(lambda s: not s.startswith("https://")),
)
def test_community_entry_refuses_non_https_urls(key, value):
    """A link that is not https makes the entry unusable (_community_entry)."""
    assert ww._community_entry(_entry(**{key: value})) is None


@given(
    key=st.sampled_from(["manifest_sha256", "model_sha256"]),
    value=st.text(max_size=70).filter(lambda s: not ww._SHA256.match(s)),
)
def test_community_entry_refuses_a_bad_digest(key, value):
    """A digest that is not 64 lowercase hex is refused (_community_entry)."""
    assert ww._community_entry(_entry(**{key: value})) is None


@given(
    st.one_of(
        st.none(),
        st.integers(),
        st.text(max_size=10),
        st.lists(_JSON, max_size=3),
        st.dictionaries(st.text(max_size=12), _JSON, max_size=6),
    )
)
def test_community_entry_never_raises(item):
    """Any JSON value gives an entry or None (_community_entry)."""
    result = ww._community_entry(item)
    assert result is None or isinstance(result, ww.CommunityWakeWord)


@given(st.binary(max_size=2000), st.binary(max_size=2000))
def test_write_atomically_replaces_content_and_leaves_no_partial(first, second):
    """The file holds the last data and no .partial stays (_write_atomically)."""
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "nested" / "model.tflite"
        ww._write_atomically(path, first)
        ww._write_atomically(path, second)
        assert path.read_bytes() == second
        assert [p.name for p in path.parent.iterdir()] == ["model.tflite"]


@given(
    named=st.sets(_ID, max_size=4),
    other=st.sets(_ID, max_size=4),
    stray=st.sets(st.sampled_from(["a.json", "b.txt", "c.partial"]), max_size=3),
)
def test_remove_unnamed_keeps_only_named_models(named, other, stray):
    """Only .tflite files outside the named set are removed (_remove_unnamed)."""
    with tempfile.TemporaryDirectory() as root:
        directory = Path(root)
        for stem in named | other:
            (directory / f"{stem}.tflite").write_bytes(b"x")
        for name in stray:
            (directory / name).write_bytes(b"x")
        ww._remove_unnamed(directory, set(named))
        left = {p.name for p in directory.iterdir()}
        assert left == {f"{s}.tflite" for s in named} | set(stray)


def _micro(**overrides):
    micro = dict(_manifest()["micro"])
    micro.update(overrides)
    return {"micro": micro}


_VIOLATIONS = st.one_of(
    st.floats(min_value=1.0001, max_value=1e6).map(
        lambda v: _micro(probability_cutoff=v)
    ),
    st.floats(max_value=-0.0001, min_value=-1e6).map(
        lambda v: _micro(probability_cutoff=v)
    ),
    st.integers(max_value=0).map(lambda v: _micro(feature_step_size=v)),
    st.integers(min_value=ww.MAX_FEATURE_STEP_SIZE_MS + 1, max_value=10**6).map(
        lambda v: _micro(feature_step_size=v)
    ),
    st.integers(max_value=0).map(lambda v: _micro(sliding_window_size=v)),
    st.integers(min_value=ww.MAX_SLIDING_WINDOW_SIZE + 1, max_value=10**9).map(
        lambda v: _micro(sliding_window_size=v)
    ),
    st.integers(min_value=1048577, max_value=10**9).map(
        lambda v: _micro(tensor_arena_size=v)
    ),
    (st.just(-1) | st.integers(max_value=-1)).map(
        lambda v: _micro(tensor_arena_size=v)
    ),
    st.text(max_size=5).map(lambda s: {"model": f"{s}/x.tflite"}),
    st.just({"model": ""}),
    st.integers(min_value=ww.MAX_PHRASE + 1, max_value=200).map(
        lambda n: {"wake_word": "a" * n}
    ),
    st.sampled_from(["\x00", "\n", "\x7f", "\x1f"]).map(
        lambda c: {"wake_word": f"a{c}b"}
    ),
    st.integers(min_value=ww.MAX_LANGUAGES + 1, max_value=40).map(
        lambda n: {"trained_languages": ["en"] * n}
    ),
    st.integers(min_value=17, max_value=40).map(
        lambda n: {"trained_languages": ["e" * n]}
    ),
    st.just({"trained_languages": ["e\nn"]}),
)


@given(_VIOLATIONS)
def test_parse_manifest_refuses_each_out_of_bound_field(change):
    """A manifest breaking one stated bound is refused (parse_manifest)."""
    root = _manifest()
    for key, value in change.items():
        if key == "micro":
            root["micro"] = value
        else:
            root[key] = value
    try:
        ww.parse_manifest("other", json.dumps(root))
    except ww.WakeWordRefused:
        return
    raise AssertionError(f"accepted {change}")


@given(st.text(max_size=120))
def test_id_for_has_no_edge_underscores_or_runs(name):
    """An id never starts or ends with, or repeats, an underscore (id_for)."""
    result = ww.id_for(name)
    if result is not None:
        assert not result.endswith("_")
        assert "__" not in result


@given(
    key=st.sampled_from(["id", "wake_word", "author", "license"]),
    value=st.one_of(st.just(""), st.text(alphabet=" \t\n", max_size=4)),
)
def test_community_entry_refuses_blank_text_fields(key, value):
    """A blank required text field makes the entry unusable (_community_entry)."""
    assert ww._community_entry(_entry(**{key: value})) is None


@given(
    st.one_of(
        st.integers(max_value=0),
        st.booleans(),
        st.floats(allow_nan=False),
        st.none(),
        st.text(max_size=4),
    )
)
def test_community_entry_refuses_a_bad_model_size(size):
    """Only a positive integer model size is accepted (_community_entry)."""
    assert ww._community_entry(_entry(model_bytes=size)) is None


@given(
    st.text(max_size=70).filter(lambda s: not ww.WAKE_WORD_ID.match(s) and s.strip())
)
def test_community_entry_refuses_an_invalid_id(value):
    """An id outside the wake word id pattern is refused (_community_entry)."""
    assert ww._community_entry(_entry(id=value)) is None
