"""Property tests for the pure surface of ``panel_assistant.profile_migration``.

Covers the profile reference check (``_ref``), the selection check
(``_selection``), the effective-configuration metadata check
(``_effective_configuration``), the catalogue validator (``_catalog``) and the
inventory reader (``async_inventory``): malformed panel data is refused, valid
data is returned as an independent copy, and exported bytes must hash to the
revision that was asked for.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import profile_catalog, profile_migration
from custom_components.panel_assistant.profile_catalog import (
    _catalog,
    _effective_configuration,
    _ref,
    _selection,
)
from custom_components.panel_assistant.profile_migration import async_inventory

_ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"
_ids = st.from_regex(profile_catalog._ID, fullmatch=True).filter(
    lambda s: ".." not in s
)
_shas = st.binary(min_size=1, max_size=8).map(lambda b: hashlib.sha256(b).hexdigest())
_refs = st.builds(lambda i, r: {"id": i, "revision": r}, _ids, _shas)
_origins = st.sampled_from(["imported", "bundled"])


@st.composite
def _effective(draw):
    return {"version": 1, "sha256": draw(_shas)}


@st.composite
def _summary(draw, origin=None):
    out = {
        "ref": draw(_refs),
        "origin": origin or draw(_origins),
        "schema": draw(st.integers(0, 3)),
        "compatible": draw(st.booleans()),
    }
    return out


@st.composite
def _catalogs(draw):
    summaries = draw(
        st.lists(_summary(), max_size=6, unique_by=lambda s: tuple(s["ref"].values()))
    )
    rollback_auto = draw(st.booleans())
    rollback = None
    if not rollback_auto:
        rollback = draw(st.none() | _refs)
    return {
        "catalog_revision": draw(st.integers(0, 10**6)),
        "profiles": summaries,
        "selection": draw(
            st.just({"mode": "auto"})
            | _refs.map(lambda r: {"mode": "pinned", "ref": r})
        ),
        "active": draw(st.none() | _summary()),
        "rollback_ref": rollback,
        "rollback_auto": rollback_auto,
        "activation": {
            "state": draw(
                st.sampled_from(["active", "pending", "applying", "rolled_back"])
            )
        },
        "issues": draw(
            st.lists(
                st.fixed_dictionaries(
                    {
                        "severity": st.sampled_from(["error", "warning", "info"]),
                        "path": st.text(max_size=8),
                        "message": st.text(max_size=8),
                    }
                ),
                max_size=3,
            )
        ),
    }


@given(_refs)
def test_ref_accepts_well_formed_reference(ref):
    """A valid id and 64-hex revision come back as an (id, revision) pair.

    Promised by ``_ref`` in profile_catalog.py (accepts only the two-key shape).
    """
    assert _ref(ref) == (ref["id"], ref["revision"])


_bad_ids = st.one_of(
    st.text(alphabet=_ALNUM + ".-", max_size=3).map(lambda s: "-" + s),
    st.text(alphabet=_ALNUM, min_size=1, max_size=4).map(lambda s: s + "."),
    st.text(alphabet=_ALNUM, min_size=1, max_size=4).map(lambda s: s + ".." + s),
    st.text(alphabet=_ALNUM, min_size=1, max_size=3).map(lambda s: s.upper() + "A"),
    st.text(alphabet=_ALNUM, min_size=129, max_size=140),
    st.just(""),
    st.integers(),
    st.none(),
)
_bad_revs = st.one_of(
    _shas.map(str.upper),
    _shas.map(lambda s: s[:-1]),
    _shas.map(lambda s: s + "0"),
    st.integers(),
    st.none(),
)


@given(_refs, _bad_ids)
def test_ref_refuses_bad_id(ref, bad):
    """An id outside the lowercase slug shape, or containing '..', is refused.

    Promised by ``_ref`` in profile_catalog.py.
    """
    with pytest.raises(ValueError):
        _ref({**ref, "id": bad})


@given(_refs, _bad_revs)
def test_ref_refuses_bad_revision(ref, bad):
    """A revision that is not exactly 64 lowercase hex digits is refused.

    Promised by ``_ref`` in profile_catalog.py.
    """
    with pytest.raises(ValueError):
        _ref({**ref, "revision": bad})


@given(_refs, st.text(min_size=1, max_size=5))
def test_ref_refuses_wrong_key_set(ref, extra):
    """Extra or missing keys, and non-dict values, are refused.

    Promised by ``_ref`` in profile_catalog.py (key set must be exact).
    """
    with pytest.raises(ValueError):
        _ref({**ref, "x" + extra: 1})
    with pytest.raises(ValueError):
        _ref({"id": ref["id"]})
    with pytest.raises(ValueError):
        _ref([ref["id"], ref["revision"]])


@given(_refs)
def test_selection_modes(ref):
    """Auto means None, pinned returns its reference, other shapes are refused.

    Promised by ``_selection`` in profile_catalog.py.
    """
    assert _selection({"mode": "auto"}) is None
    assert _selection({"mode": "pinned", "ref": ref}) == _ref(ref)
    with pytest.raises(ValueError):
        _selection({"mode": "auto", "ref": ref})
    with pytest.raises(ValueError):
        _selection({"mode": "pinned"})
    with pytest.raises(ValueError):
        _selection({"mode": "other", "ref": ref})
    with pytest.raises(ValueError):
        _selection(None)


@given(_effective())
def test_effective_configuration_is_independent_copy(eff):
    """Valid metadata comes back equal but is a separate object; absent is None.

    Promised by ``_effective_configuration`` in profile_catalog.py (deepcopy).
    """
    summary = {"schema": 2, "compatible": True, "effective_configuration": eff}
    out = _effective_configuration(summary)
    assert out == eff
    assert out is not eff
    out["version"] = 99
    assert eff["version"] == 1
    assert _effective_configuration({}) is None


@given(
    _effective(),
    st.sampled_from(["schema", "compatible", "version", "sha", "extra"]),
)
def test_effective_configuration_refuses_contract_breaks(eff, which):
    """Wrong schema, incompatibility, version, hash or key set is refused.

    Promised by ``_effective_configuration`` in profile_catalog.py.
    """
    summary = {"schema": 2, "compatible": True, "effective_configuration": dict(eff)}
    if which == "schema":
        summary["schema"] = 1
    elif which == "compatible":
        summary["compatible"] = False
    elif which == "version":
        summary["effective_configuration"]["version"] = True
    elif which == "sha":
        summary["effective_configuration"]["sha256"] = eff["sha256"].upper()
    else:
        summary["effective_configuration"]["more"] = 1
    with pytest.raises(ValueError):
        _effective_configuration(summary)


@given(_catalogs())
def test_catalog_accepts_valid_and_returns_independent_copy(cat):
    """A valid catalogue is returned equal, unmodified in the input, and indexed.

    Promised by ``_catalog`` in profile_catalog.py (validate, then deepcopy).
    """
    before = deepcopy(cat)
    out, indexed = _catalog(cat)
    assert cat == before
    assert out == cat
    assert out is not cat
    assert set(indexed) == {
        (p["ref"]["id"], p["ref"]["revision"]) for p in cat["profiles"]
    }
    out["profiles"].append({})
    assert cat == before


@given(_catalogs(), st.data())
def test_catalog_refuses_duplicate_revision(cat, data):
    """Two summaries with the same immutable (id, revision) are refused.

    Promised by ``_catalog`` in profile_catalog.py (duplicate revisions).
    """
    s = data.draw(_summary())
    cat["profiles"] = [*cat["profiles"], s, deepcopy(s)]
    with pytest.raises(ValueError):
        _catalog(cat)


@given(_catalogs(), _refs)
def test_catalog_refuses_ambiguous_rollback(cat, ref):
    """Rollback cannot be both automatic and name a reference.

    Promised by ``_catalog`` in profile_catalog.py (ambiguous rollback).
    """
    cat["rollback_auto"] = True
    cat["rollback_ref"] = ref
    with pytest.raises(ValueError):
        _catalog(cat)


@settings(max_examples=20)
@given(_catalogs(), st.integers(1, 5))
def test_catalog_import_limit(cat, extra):
    """More than 128 imported revisions is refused; exactly 128 is accepted.

    Promised by ``_catalog`` in profile_catalog.py (128 imported revisions).
    """

    def many(n):
        return [
            {
                "ref": {
                    "id": f"p{i}",
                    "revision": hashlib.sha256(b"%d" % i).hexdigest(),
                },
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            }
            for i in range(n)
        ]

    cat["profiles"] = many(128)
    _catalog(cat)
    cat["profiles"] = many(128 + extra)
    with pytest.raises(ValueError):
        _catalog(cat)


@given(
    _catalogs(),
    st.sampled_from(
        [
            "revision_negative",
            "revision_bool",
            "origin",
            "rollback_auto_type",
            "state",
            "issue_severity",
            "not_dict",
        ]
    ),
)
def test_catalog_refuses_malformed_fields(cat, which):
    """Wrong-typed or out-of-range metadata fields are refused.

    Promised by ``_catalog`` in profile_catalog.py.
    """
    if which == "revision_negative":
        cat["catalog_revision"] = -1
    elif which == "revision_bool":
        cat["catalog_revision"] = True
    elif which == "origin":
        cat["profiles"].append(
            {
                "ref": {"id": "zz", "revision": "0" * 64},
                "origin": "local",
                "schema": 2,
                "compatible": True,
            }
        )
    elif which == "rollback_auto_type":
        cat["rollback_auto"] = 1
    elif which == "state":
        cat["activation"]["state"] = "weird"
    elif which == "issue_severity":
        cat["issues"].append({"severity": "fatal", "path": "", "message": ""})
    else:
        cat = [cat]
    with pytest.raises(ValueError):
        _catalog(cat)


# --- async_inventory -------------------------------------------------------


def _run_inventory(catalog, blobs, drift=None):
    """Run the inventory against a fake panel; blobs map revision -> bytes."""
    session = object()
    state = {"catalog": catalog}

    async def json_manage(hass, conn, entry, action, payload):
        if drift is not None and state.get("seen"):
            state["catalog"] = drift
        state["seen"] = True
        return SimpleNamespace(outcome="applied", result=deepcopy(state["catalog"]))

    async def manage(hass, conn, entry, action, ref):
        data = blobs.get(ref["revision"])
        if data is None:
            return SimpleNamespace(outcome="rejected"), None
        return SimpleNamespace(outcome="applied"), data

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(
                profile_migration, "live_ui_session", lambda hass, entry: session
            )
        )
        return asyncio.run(
            async_inventory(
                None, None, "entry1", json_manage=json_manage, manage=manage
            )
        )


@settings(max_examples=30)
@given(
    st.lists(st.binary(min_size=1, max_size=40), min_size=1, max_size=5, unique=True)
)
def test_inventory_captures_every_imported_revision_exactly(blobs):
    """Each imported revision is captured once, as its decoded exported text.

    Promised by ``async_inventory`` in profile_catalog.py (exact bytes, fenced
    by hash).
    """
    texts = [b.decode("utf-8", "replace").encode() for b in blobs]
    texts = list(dict.fromkeys(texts))
    store = {hashlib.sha256(t).hexdigest(): t for t in texts}
    profiles = [
        {
            "ref": {"id": f"p{i}", "revision": rev},
            "origin": "imported",
            "schema": 2,
            "compatible": True,
        }
        for i, rev in enumerate(store)
    ]
    cat = {
        "catalog_revision": 1,
        "profiles": profiles,
        "selection": {"mode": "auto"},
        "active": None,
        "rollback_ref": None,
        "rollback_auto": False,
        "activation": {"state": "active"},
        "issues": [],
    }
    out = _run_inventory(cat, store)
    assert out["complete"] is True
    assert out["retained_local"] == []
    assert out["snapshot"]["entry_id"] == "entry1"
    got = {d["ref"]["revision"]: d["yaml"] for d in out["documents"]}
    assert got == {rev: t.decode() for rev, t in store.items()}
    assert len(out["documents"]) == len(store)


@settings(max_examples=30)
@given(st.binary(min_size=1, max_size=40), st.binary(min_size=1, max_size=40))
def test_inventory_refuses_bytes_not_matching_revision(real, other):
    """Bytes whose SHA-256 differs from the requested revision are refused.

    Promised by ``async_inventory`` in profile_catalog.py.
    """
    if real == other:
        other = real + b"x"
    rev = hashlib.sha256(real).hexdigest()
    cat = {
        "catalog_revision": 1,
        "profiles": [
            {
                "ref": {"id": "p", "revision": rev},
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            }
        ],
        "selection": {"mode": "auto"},
        "active": None,
        "rollback_ref": None,
        "rollback_auto": False,
        "activation": {"state": "active"},
        "issues": [],
    }
    with pytest.raises(ValueError):
        _run_inventory(cat, {rev: other})


@settings(max_examples=30)
@given(_shas, st.sampled_from(["error", "warning", "info"]))
def test_inventory_incomplete_when_anything_retained(rev, severity):
    """A missing export or a catalogue error makes the result incomplete.

    Promised by ``async_inventory`` in profile_catalog.py (``complete`` is
    true only when nothing is retained locally).
    """
    cat = {
        "catalog_revision": 1,
        "profiles": [
            {
                "ref": {"id": "p", "revision": rev},
                "origin": "imported",
                "schema": 2,
                "compatible": True,
            }
        ],
        "selection": {"mode": "auto"},
        "active": None,
        "rollback_ref": None,
        "rollback_auto": False,
        "activation": {"state": "active"},
        "issues": [{"severity": severity, "path": "a", "message": "m"}],
    }
    out = _run_inventory(cat, {})
    reasons = [r["reason"] for r in out["retained_local"]]
    assert "revision_not_exported" in reasons
    assert ("catalogue_reports_errors" in reasons) == (severity == "error")
    assert out["complete"] is False
    json.dumps(out)


@settings(max_examples=20)
@given(st.integers(0, 1000), st.integers(1, 1000))
def test_inventory_refuses_catalogue_changed_during_read(rev, bump):
    """A catalogue that differs between the first and last read is refused.

    Promised by ``async_inventory`` in profile_catalog.py (fenced by catalogue).
    """
    cat = {
        "catalog_revision": rev,
        "profiles": [],
        "selection": {"mode": "auto"},
        "active": None,
        "rollback_ref": None,
        "rollback_auto": False,
        "activation": {"state": "active"},
        "issues": [],
    }
    drift = {**cat, "catalog_revision": rev + bump}
    with pytest.raises(HomeAssistantError):
        _run_inventory(cat, {}, drift=drift)
