"""Property tests for the channel catalogue lookups in ``panel_assistant.contract``.

Covers ``catalogue_entry`` (descriptor to catalogue entry, all identity fields
must agree) and ``catalogue_entry_for_channel`` (channel ID to entry and
unique suffix, with the family index bound).
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.contract import (
    CONTRACT,
    catalogue_entry,
    catalogue_entry_for_channel,
)

SINGLES = [e for e in CONTRACT["channels"] if e["family"] is None]
FAMILIES = [e for e in CONTRACT["channels"] if e["family"] is not None]
MAX_INDEX = CONTRACT["max_family_index"]

singles = st.sampled_from(SINGLES)
families = st.sampled_from(FAMILIES)
member_index = st.integers(1, MAX_INDEX)
other_text = st.text(min_size=1, max_size=20)


def single_descriptor(entry):
    return {
        "family": None,
        "index": None,
        "channel": entry["channel"],
        "platform": entry["platform"],
        "translation_key": entry["translation_key"],
        "unique_suffix": entry["unique_suffix"],
    }


def member_descriptor(entry, index):
    return {
        "family": entry["family"],
        "index": index,
        "channel": f"{entry['family']}{index}",
        "platform": entry["platform"],
        "translation_key": entry["translation_key"],
        "unique_suffix": entry["unique_suffix"].format(index=index),
    }


@given(singles)
def test_every_single_channel_descriptor_resolves_to_its_entry(entry):
    """A descriptor copied from a catalogue entry resolves to that entry.

    Promised by ``catalogue_entry``: channel, platform, translation key and
    unique suffix agreeing means the catalogue knows the descriptor.
    """
    assert catalogue_entry(single_descriptor(entry)) is entry


@given(families, member_index)
def test_family_member_descriptor_resolves_to_family_entry(entry, index):
    """A well-formed family member descriptor resolves to its family entry."""
    assert catalogue_entry(member_descriptor(entry, index)) is entry


@given(
    st.one_of(
        singles.map(single_descriptor),
        st.builds(member_descriptor, families, member_index),
    ),
    st.sampled_from(["platform", "translation_key", "unique_suffix"]),
    other_text,
)
def test_any_identity_field_mismatch_makes_descriptor_unknown(descriptor, field, junk):
    """Changing platform, translation key or suffix makes the descriptor unknown.

    ``catalogue_entry`` docstring: a descriptor that reuses a known channel for
    another shape is unknown.
    """
    if junk == descriptor[field]:
        junk += "x"
    assert catalogue_entry({**descriptor, field: junk}) is None


@given(families, st.integers(-5, 0))
def test_family_index_below_one_is_unknown(entry, index):
    """A family descriptor with an index below 1 is unknown (``catalogue_entry``)."""
    descriptor = member_descriptor(entry, index)
    assert catalogue_entry(descriptor) is None


@given(families, member_index, member_index)
def test_family_channel_must_match_family_and_index(entry, index, other):
    """A family descriptor whose channel is not ``<family><index>`` is unknown."""
    if other == index:
        other = index % MAX_INDEX + 1
    descriptor = member_descriptor(entry, index)
    descriptor["channel"] = f"{entry['family']}{other}"
    assert catalogue_entry(descriptor) is None


@given(singles)
def test_channel_lookup_returns_single_entry_and_suffix(entry):
    """A plain channel ID maps to its entry and unchanged unique suffix."""
    found = catalogue_entry_for_channel(entry["channel"])
    assert found == (entry, entry["unique_suffix"])


@given(families, member_index)
def test_channel_lookup_agrees_with_descriptor_lookup(entry, index):
    """The entry and suffix found for a member channel ID describe a known descriptor.

    Both functions claim the same catalogue rule: ``catalogue_entry_for_channel``
    names the suffix the entities carry, which ``catalogue_entry`` demands.
    """
    found = catalogue_entry_for_channel(f"{entry['family']}{index}")
    assert found is not None
    got_entry, suffix = found
    assert got_entry is entry
    descriptor = member_descriptor(entry, index)
    assert suffix == descriptor["unique_suffix"]
    assert catalogue_entry(descriptor) is entry


@given(
    families,
    st.one_of(
        st.integers(MAX_INDEX + 1, 10**6).map(str),
        st.integers(0, 99).map(lambda n: f"0{n}"),
        st.just("0"),
        st.just(""),
        st.sampled_from(["٣", "+3", " 3", "3 ", "-1", "1.0", "x", "³"]),
    ),
)
def test_channel_lookup_refuses_out_of_bound_or_malformed_index(entry, tail):
    """Indexes above the bound, zero, padded or non-canonical are nothing.

    ``catalogue_entry_for_channel`` docstring: ``relay0`` and ``relay065`` are
    nothing; the index is within the contract's ``max_family_index``.
    """
    assert catalogue_entry_for_channel(f"{entry['family']}{tail}") is None
