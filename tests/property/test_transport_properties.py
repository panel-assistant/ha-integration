"""Property tests for the pure identity helpers of ``panel_assistant.transport``.

Covers the identity a panel entry is known by (saved identity first, the
health-reported one only for entries predating it), the lookup of the one loaded
entry for an identity (never a guess when several claim it) and the Repairs
issue ID of a shared identity. Plain namespaces stand in for config entries and
Home Assistant.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import transport as tr
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.wire_values import is_valid_discovery_id

valid_did = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
junk = st.one_of(
    st.text(max_size=80),
    st.text(alphabet="0123456789abcdef", min_size=1, max_size=63),
    st.text(alphabet="0123456789ABCDEF", min_size=64, max_size=64),
    valid_did.map(lambda s: s + "\n"),
)
reported_values = st.one_of(valid_did, junk, st.none(), st.integers(), st.binary())


def make_entry(unique_id, reported, tag=0):
    health = SimpleNamespace(discovery_id=reported)
    coordinator = SimpleNamespace(data=SimpleNamespace(health=health))
    return SimpleNamespace(
        unique_id=unique_id,
        entry_id=f"e{tag}",
        runtime_data=SimpleNamespace(coordinator=coordinator),
    )


def make_hass(entries):
    config_entries = SimpleNamespace(
        async_loaded_entries=lambda domain: list(entries) if domain == DOMAIN else []
    )
    return SimpleNamespace(config_entries=config_entries)


@given(did=st.text(max_size=100))
def test_issue_id_is_one_per_identity(did):
    """The shared-identity issue ID is deterministic and names the identity.

    Promised by ``merged_identity_issue_id``: "the one Repairs issue ID".
    """
    issue_id = tr.merged_identity_issue_id(did)
    assert issue_id == tr.merged_identity_issue_id(did)
    assert issue_id.endswith(did)
    assert tr.ISSUE_MERGED_PANEL_IDENTITY in issue_id


@given(unique_id=st.one_of(valid_did, junk, st.none()), reported=reported_values)
def test_panel_did_prefers_saved_identity(unique_id, reported):
    """A valid saved identity wins; only otherwise the reported one is used.

    Promised by ``_panel_did``: "only entries predating it may use reported
    identity". The result is None or a string.
    """
    entry = make_entry(unique_id, reported)
    result = tr._panel_did(entry)
    if unique_id is not None and is_valid_discovery_id(unique_id):
        assert result == unique_id
    else:
        assert result == (reported if isinstance(reported, str) else None)


@given(reported=reported_values)
def test_reported_did_is_a_string_or_none(reported):
    """The reported identity is the health string, or None for anything else.

    Promised by ``_reported_did`` (return type ``str | None``).
    """
    assert tr._reported_did(make_entry("x", reported)) == (
        reported if isinstance(reported, str) else None
    )


def test_reported_did_tolerates_missing_runtime_data():
    """An entry with no runtime data, coordinator or health reports nothing.

    Promised by ``_reported_did``: every layer is read defensively.
    """
    assert tr._reported_did(SimpleNamespace()) is None
    assert tr._reported_did(SimpleNamespace(runtime_data=None)) is None
    bare = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=None))
    assert tr._reported_did(bare) is None


entry_specs = st.lists(
    st.tuples(st.sampled_from(["mine", "other", "none"]), st.booleans()),
    max_size=5,
)


@given(did=valid_did, other=valid_did, specs=entry_specs)
def test_entry_for_did_never_guesses(did, other, specs):
    """One entry is returned only when it is unambiguous, else the lookup refuses.

    Promised by ``_entry_for_did``: "the one loaded entry for a panel identity,
    never a guess"; one answering entry outranks remembering ones, several
    answering (or none answering) matches raise ``SharedPanelIdentityError``.
    """
    entries = []
    for i, (kind, reports) in enumerate(specs):
        saved = {"mine": did, "other": other, "none": None}[kind]
        entries.append(make_entry(saved, did if reports else None, tag=i))
    matches = [e for e in entries if tr._panel_did(e) == did]
    answering = [e for e in matches if tr._reported_did(e) == did]
    hass = make_hass(entries)
    if len(matches) <= 1:
        expected = matches[0] if matches else None
        assert tr._entry_for_did(hass, did) is expected
    elif len(answering) == 1:
        assert tr._entry_for_did(hass, did) is answering[0]
    else:
        with pytest.raises(tr.SharedPanelIdentityError) as err:
            tr._entry_for_did(hass, did)
        assert err.value.entries == matches
