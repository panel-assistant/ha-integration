"""Property tests for the pure surface of ``panel_assistant.release_catalog``.

Covers the strict JSON decoder for release lists (``_decode``), the discovery
wire-shape check (``_catalog_release``), the stable tag ranking
(``_stable_release_key``) and the durable stable-release floor
(``_retain_stable_floor``): the floor only rises, reports the greatest stable
tag seen, and refuses unreadable or malformed stored state without touching it.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
from pathlib import Path
from threading import Lock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.release import (
    _MAX_RELEASE_ASSETS,
    ReleaseResolutionError,
)
from custom_components.panel_assistant.release_catalog import (
    _catalog_release,
    _decode,
    _retain_stable_floor,
    _stable_release_key,
)

_part = st.integers(min_value=0, max_value=10_000)
_stable_tags = st.tuples(_part, _part, _part).map(lambda t: f"v{t[0]}.{t[1]}.{t[2]}")
_rc_tags = st.tuples(_part, _part, _part, st.integers(1, 99)).map(
    lambda t: f"v{t[0]}.{t[1]}.{t[2]}-rc{t[3]}"
)

_json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**53), 2**53) | st.text(max_size=10),
    lambda inner: (
        st.lists(inner, max_size=4)
        | st.dictionaries(st.text(max_size=6), inner, max_size=4)
    ),
    max_leaves=12,
)

_asset = st.fixed_dictionaries(
    {"name": st.text(max_size=20), "browser_download_url": st.text(max_size=40)}
)


def _floor_state(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


@given(a=_stable_tags, b=_stable_tags)
def test_stable_key_orders_numerically(a: str, b: str) -> None:
    """Stable tags rank by numeric parts, not text (_stable_release_key)."""
    ka, kb = _stable_release_key(a), _stable_release_key(b)
    na = tuple(int(p) for p in a[1:].split("."))
    nb = tuple(int(p) for p in b[1:].split("."))
    assert (ka < kb) == (na < nb)
    assert (ka == kb) == (a == b)


@given(value=_json_values)
def test_decode_round_trips_plain_json(value: object) -> None:
    """A document json.dumps wrote decodes to the same value (_decode)."""
    assert _decode(json.dumps(value).encode()) == value


@given(
    key=st.text(min_size=1, max_size=5),
    first=st.integers(),
    second=st.integers(),
)
def test_decode_refuses_duplicate_keys(key: str, first: int, second: int) -> None:
    """A release list repeating an object key is refused (_decode)."""
    body = f"{{{json.dumps(key)}: {first}, {json.dumps(key)}: {second}}}"
    with pytest.raises(ReleaseResolutionError):
        _decode(body.encode())


@given(constant=st.sampled_from(["NaN", "Infinity", "-Infinity"]), nest=st.booleans())
def test_decode_refuses_non_finite_numbers(constant: str, nest: bool) -> None:
    """NaN and infinity are refused as invalid release JSON (_decode)."""
    body = f'{{"a": [{constant}]}}' if nest else constant
    with pytest.raises(ReleaseResolutionError):
        _decode(body.encode())


@given(body=st.binary(max_size=40))
def test_decode_only_raises_resolution_error(body: bytes) -> None:
    """Arbitrary bytes either decode or raise ReleaseResolutionError, nothing else."""
    with contextlib.suppress(ReleaseResolutionError):
        _decode(body)


@given(
    tag=st.text(max_size=12),
    draft=st.booleans(),
    prerelease=st.booleans(),
    assets=st.lists(_asset, max_size=5),
)
def test_catalog_release_accepts_wire_shape(
    tag: str, draft: bool, prerelease: bool, assets: list[dict[str, str]]
) -> None:
    """A document with the documented discovery shape is accepted (_catalog_release)."""
    doc = {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": assets}
    assert _catalog_release(doc) is True


@given(
    flag=st.sampled_from(["draft", "prerelease"]),
    bad=st.sampled_from([0, 1, "true", None, [], {}]),
)
def test_catalog_release_flags_must_be_real_booleans(flag: str, bad: object) -> None:
    """Draft and prerelease must be booleans, not truthy values (_catalog_release)."""
    doc: dict[str, object] = {
        "tag_name": "v1.0.0",
        "draft": False,
        "prerelease": False,
        "assets": [],
    }
    doc[flag] = bad
    assert _catalog_release(doc) is False


@settings(max_examples=20)
@given(extra=st.integers(1, 5))
def test_catalog_release_bounds_asset_count(extra: int) -> None:
    """More assets than the release module's bound is refused (_catalog_release)."""
    asset = {"name": "a", "browser_download_url": "u"}
    doc = {"tag_name": "v1.0.0", "draft": False, "prerelease": False}
    assert _catalog_release({**doc, "assets": [asset] * _MAX_RELEASE_ASSETS})
    assert not _catalog_release(
        {**doc, "assets": [asset] * (_MAX_RELEASE_ASSETS + extra)}
    )


@settings(max_examples=40)
@given(tags=st.lists(_stable_tags, min_size=1, max_size=8))
def test_floor_only_rises_and_reports_greatest_seen(tags: list[str]) -> None:
    """The floor reports the greatest stable tag admitted so far and persists it.

    Promised by _retain_stable_floor and _async_apply_release_floor: monotone
    admission per store.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ".storage" / "floor"
        lock = Lock()
        best = None
        for tag in tags:
            result = _retain_stable_floor(path, tag, lock)
            best = (
                tag
                if best is None or _stable_release_key(tag) > _stable_release_key(best)
                else best
            )
            assert result == best
            assert json.loads(path.read_text()) == {"schema": 1, "tag": best}


@settings(max_examples=40)
@given(
    stored=st.one_of(
        st.just(b"null"),
        st.just(b"[]"),
        st.just(b"not json"),
        st.just(b'{"schema": 2, "tag": "v1.0.0"}'),
        st.just(b'{"schema": true, "tag": "v1.0.0"}'),
        st.just(b'{"schema": 1}'),
        st.just(b'{"schema": 1, "tag": 5}'),
        st.just(b'{"schema": 1, "tag": "latest"}'),
        st.just(b'{"schema": 1, "tag": "v1.0.0", "tag": "v2.0.0"}'),
    ),
    tag=_stable_tags,
)
def test_malformed_floor_refuses_and_leaves_state(stored: bytes, tag: str) -> None:
    """Unreadable or invalid stored floors refuse admission, file untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "floor"
        path.write_bytes(stored)
        with pytest.raises(ReleaseResolutionError):
            _retain_stable_floor(path, tag, Lock())
        assert _floor_state(path) == stored


@settings(max_examples=40)
@given(floor=_stable_tags, tag=_stable_tags)
def test_lower_or_equal_tag_keeps_stored_floor(floor: str, tag: str) -> None:
    """A tag not above the stored floor returns the floor and writes nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "floor"
        stored = json.dumps({"schema": 1, "tag": floor}).encode()
        path.write_bytes(stored)
        result = _retain_stable_floor(path, tag, Lock())
        if _stable_release_key(tag) > _stable_release_key(floor):
            assert result == tag
        else:
            assert result == floor
            assert path.read_bytes() == stored


@given(floor=_rc_tags, tag=_stable_tags)
def test_prerelease_floor_is_refused(floor: str, tag: str) -> None:
    """A stored prerelease tag is not a valid stable floor (_retain_stable_floor)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "floor"
        stored = json.dumps({"schema": 1, "tag": floor}).encode()
        path.write_bytes(stored)
        with pytest.raises(ReleaseResolutionError):
            _retain_stable_floor(path, tag, Lock())
        assert path.read_bytes() == stored
