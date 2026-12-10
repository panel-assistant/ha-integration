"""Properties of the on-disk readers in ``local_account.py``.

Covers ``_load_bindings`` (the stored ownership document: accepted documents
round trip, any violated invariant or damaged file yields ``None``, a missing
file means "nothing stored", oversize files are refused) and ``_observe_auth``
(the Core auth snapshot check: absence checks agree with the token list and a
damaged snapshot never raises or reports a match).
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import local_account as la

_ID = st.text(alphabet="abcdefghij0123456789_-", min_size=1, max_size=20)
_HEX64 = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
_CREATION = st.text(alphabet="0123456789abcdef", min_size=32, max_size=32).map(
    lambda h: f"Panel Assistant {h}"
)


def _write(path: Path, data: object, key: str = la._STORAGE_KEY) -> None:
    path.write_text(
        json.dumps({"key": key, "version": 1, "minor_version": 1, "data": data})
    )


@st.composite
def _documents(draw):
    """A document that satisfies every rule the loader enforces."""
    user_id = draw(_ID)
    count = draw(st.integers(0, 5))
    entry_ids = draw(st.lists(_ID, min_size=count, max_size=count, unique=True))
    markers = draw(st.lists(_ID, min_size=count, max_size=count, unique=True))
    refresh = draw(st.lists(_ID, min_size=count, max_size=count, unique=True))
    bindings = {}
    for entry_id, marker, rid in zip(entry_ids, markers, refresh, strict=True):
        status = draw(st.sampled_from(["pending", "active", "discarding"]))
        has_refresh = status == "active" or draw(st.booleans())
        prev_user = draw(_ID.filter(lambda v: v != user_id))
        prev_refresh = draw(_ID.filter(lambda v, rid=rid: v != rid))
        bindings[entry_id] = {
            "previous_user_id": prev_user,
            "previous_refresh_id": prev_refresh,
            "client_id": draw(st.text(min_size=1, max_size=40)),
            "marker": marker,
            "refresh_id": rid if has_refresh else None,
            "status": status,
            "did": draw(st.one_of(st.none(), _HEX64)),
        }
    return {
        "user_id": user_id,
        "creation_name": draw(st.one_of(st.none(), _CREATION)),
        "bindings": bindings,
    }


def _load(data: object, key: str = la._STORAGE_KEY):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "doc"
        _write(path, data, key)
        return la._load_bindings(path)


@given(_documents())
def test_valid_document_loads_exactly_as_stored(doc):
    """A document passing every rule loads back field for field.

    Promised by ``LocalAccounts._commit``, which saves ``asdict(row)`` and treats
    any difference on readback from ``_load_bindings`` as a failed write.
    """
    state = _load(doc)
    assert state is not None
    user_id, creation_name, rows = state
    assert user_id == doc["user_id"]
    assert creation_name == doc["creation_name"]
    assert {k: asdict(v) for k, v in rows.items()} == doc["bindings"]


def test_missing_file_means_nothing_stored(tmp_path):
    """A missing store reads as "no user, no name, no bindings", not a failure.

    Promised by ``_load_bindings`` (FileNotFoundError branch) versus ``None``.
    """
    assert la._load_bindings(tmp_path / "absent") == (None, None, {})


_CORRUPTIONS = [
    "marker",
    "refresh_id",
    "prev_user",
    "active_no_refresh",
    "status",
    "refresh_is_previous",
    "empty_client",
    "long_client",
]


@given(_documents().filter(lambda d: len(d["bindings"]) >= 2))
def test_broken_invariant_rejects_whole_document(doc):
    """One violated row rule makes the whole store unreadable (None).

    Promised by ``_load_bindings``: duplicate markers or refresh ids, a previous
    user equal to the managed user, a refresh id equal to the previous one, an
    active row without a refresh id, an unknown status and an empty or oversize
    client id all return ``None``.
    """
    for corruption in _CORRUPTIONS:
        broken = json.loads(json.dumps(doc))
        first, second = list(broken["bindings"].values())[:2]
        if corruption == "marker":
            second["marker"] = first["marker"]
        elif corruption == "refresh_id":
            first["refresh_id"] = second["refresh_id"] = "same"
            first["previous_refresh_id"] = second["previous_refresh_id"] = "other"
        elif corruption == "prev_user":
            first["previous_user_id"] = broken["user_id"]
        elif corruption == "active_no_refresh":
            first["status"] = "active"
            first["refresh_id"] = None
        elif corruption == "status":
            first["status"] = "bogus"
        elif corruption == "refresh_is_previous":
            first["refresh_id"] = first["previous_refresh_id"]
        elif corruption == "empty_client":
            first["client_id"] = ""
        else:
            first["client_id"] = "c" * 1025
        assert _load(broken) is None, corruption


@given(_documents(), st.sampled_from(["version", "key", "minor", "data"]))
def test_wrong_envelope_rejected(doc, fault):
    """An envelope with the wrong key, version, minor version or data is refused.

    Promised by ``_read_store`` ("Unsupported storage"), which ``_load_bindings``
    turns into ``None``.
    """
    envelope = {"key": la._STORAGE_KEY, "version": 1, "minor_version": 1, "data": doc}
    if fault == "version":
        envelope["version"] = 2
    elif fault == "key":
        envelope["key"] = "other"
    elif fault == "minor":
        envelope["minor_version"] = 2
    else:
        envelope["data"] = [doc]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "doc"
        path.write_text(json.dumps(envelope))
        assert la._load_bindings(path) is None


@given(st.binary(max_size=300))
def test_damaged_file_never_raises(raw):
    """Arbitrary bytes read as None and never raise.

    Promised by ``_load_bindings``, which maps every read and shape error to
    ``None`` so setup can treat the store as unavailable.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "doc"
        path.write_bytes(raw)
        assert la._load_bindings(path) is None


@settings(max_examples=10)
@given(st.integers(1, 5))
def test_oversize_file_refused_before_parsing(extra):
    """A file over the limit is refused; one exactly at the limit loads.

    Promised by ``_read_store`` ("Storage is too large").
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "doc"
        prefix = json.dumps(
            {
                "key": la._STORAGE_KEY,
                "version": 1,
                "data": {"user_id": "u", "bindings": {}},
            }
        )
        pad = " " * (la._MAX_DOCUMENT_BYTES + extra - len(prefix))
        path.write_text(prefix + pad)
        assert la._load_bindings(path) is None
        path.write_text(prefix + pad[:-extra])
        assert la._load_bindings(path) == ("u", None, {})


_TOKEN = st.fixed_dictionaries(
    {"id": _ID, "user_id": _ID, "client_name": st.one_of(st.none(), _ID)}
)


def _observe(tokens, *args, **kwargs):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "auth"
        _write(path, {"users": [], "refresh_tokens": tokens}, "auth")
        return la._observe_auth(path, *args, **kwargs)


@given(st.lists(_TOKEN, max_size=6), _ID)
def test_absence_by_refresh_id_matches_token_list(tokens, refresh_id):
    """Absence of a refresh id holds exactly when no token carries that id.

    Promised by ``_observe_auth`` with ``present=False`` and a refresh id, used
    to confirm a managed grant was removed from Core's auth store.
    """
    result = _observe(
        tokens, "u", None, refresh_id, None, present=False, require_expiry=False
    )
    assert result == all(t["id"] != refresh_id for t in tokens)


@given(st.lists(_TOKEN, max_size=6), _ID, st.one_of(st.none(), _ID))
def test_absence_by_user_ignores_other_users(tokens, user_id, marker):
    """Without a refresh id, only the given user's tokens (and marker) count.

    Promised by ``_observe_auth`` with ``present=False``: tokens of other users
    never block absence, and a marker narrows the check to that client name.
    """
    result = _observe(
        tokens, user_id, None, None, marker, present=False, require_expiry=False
    )
    blocking = [
        t
        for t in tokens
        if t["user_id"] == user_id and (marker is None or t["client_name"] == marker)
    ]
    assert result == (not blocking)


@given(st.binary(max_size=200), st.booleans(), st.booleans())
def test_observe_auth_damaged_snapshot_is_false(raw, present, expiry):
    """A damaged auth snapshot reports no match instead of raising.

    Promised by ``_observe_auth`` ("Check a fresh on-disk Core snapshot"): every
    read or shape error returns ``False`` so the caller keeps waiting.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "auth"
        path.write_bytes(raw)
        assert (
            la._observe_auth(
                path, "u", "c", "r", "m", present=present, require_expiry=expiry
            )
            is False
        )
