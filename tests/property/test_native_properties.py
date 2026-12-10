"""Property tests for the pure surface of ``native.py``.

Covers ``shown_elsewhere``, ``enum_or_none``, the planner inside
``async_setup_native_platform`` (which channels become entities, de-duplication,
re-adding after a removal signal) and the rule in ``NativeEntity`` that a
session only describes an entity of the same panel identity and a known channel.
Home Assistant is replaced by plain fakes.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.const import EntityCategory, Platform
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant import native

CHANNELS = st.sampled_from(
    ["volume", "media", "update_paneld", "light", "temp", "relay_1", "relay_2", "x"]
)
PLATFORMS = st.sampled_from(sorted(Platform))


def _descriptor(channel, platform, suffix=None):
    return {
        "channel": channel,
        "family": "x",
        "platform": platform,
        "unique_suffix": suffix or channel,
        "translation_key": channel,
        "index": None,
        "entity_category": None,
        "enabled_default": True,
    }


@given(CHANNELS, st.sets(CHANNELS), st.sets(CHANNELS))
def test_shown_elsewhere_only_for_shown_by_channels(channel, described, unknown):
    """Only a SHOWN_BY channel is hidden, while its owner is described and known.

    Promised by ``shown_elsewhere`` and ``SHOWN_BY`` in native.py.
    """
    descriptors = {c: {} for c in described}
    result = native.shown_elsewhere(channel, descriptors, unknown)
    owner = native.SHOWN_BY.get(channel)
    if owner is None:
        assert result is False
    else:
        assert result == (owner in described and owner not in unknown)


@given(st.sampled_from(list(EntityCategory)))
def test_enum_or_none_round_trips_members(member):
    """A member's code maps back to that member (``enum_or_none``)."""
    assert native.enum_or_none(EntityCategory, member.value) is member


@given(
    st.one_of(
        st.none(), st.text(), st.sampled_from(["CONFIG", "config ", "diagnostic"])
    )
)
def test_enum_or_none_total(value):
    """Any string or None gives a member or None, never an error (``enum_or_none``)."""
    result = native.enum_or_none(EntityCategory, value)
    assert result is None or (isinstance(result, EntityCategory) and result == value)
    if value not in {m.value for m in EntityCategory}:
        assert result is None


def _run_setup(descs, unknown, platform):
    session = SimpleNamespace(
        did="d1", descriptors=descs, unknown_channels=frozenset(unknown)
    )
    handlers = {}
    entry = SimpleNamespace(entry_id="e1", async_on_unload=lambda _unsub: None)

    def connect(_hass, signal, handler):
        handlers[signal] = handler

    batches = []
    with (
        patch.object(native, "async_get_sessions", lambda _h: {"e1": session}),
        patch.object(native, "async_dispatcher_connect", connect),
    ):
        native.async_setup_native_platform(
            None,
            entry,
            platform,
            batches.append,
            lambda eid, s, d: SimpleNamespace(
                channel=d["channel"], uid=d["unique_suffix"]
            ),
        )
    return batches, handlers, session


@given(
    st.dictionaries(CHANNELS, PLATFORMS, max_size=8),
    st.sets(CHANNELS),
    PLATFORMS,
)
@example(
    {"volume": Platform.NUMBER, "media": Platform.MEDIA_PLAYER}, set(), Platform.NUMBER
)
@example(
    {"volume": Platform.NUMBER, "media": Platform.MEDIA_PLAYER},
    {"media"},
    Platform.NUMBER,
)
def test_planner_adds_exactly_the_renderable_channels(
    plat_by_channel, unknown, platform
):
    """A platform gets one entity per known, rendered, unshared channel of it.

    Promised by ``async_setup_native_platform`` in native.py.
    """
    descs = {c: _descriptor(c, p) for c, p in plat_by_channel.items()}
    batches, _, _ = _run_setup(descs, unknown, platform)
    got = sorted(e.channel for batch in batches for e in batch)
    expected = sorted(
        c
        for c, p in plat_by_channel.items()
        if p == platform
        and c not in unknown
        and c not in native.NOT_RENDERED
        and not native.shown_elsewhere(c, descs, unknown)
    )
    assert got == expected


@given(st.lists(st.sampled_from(["a", "b"]), min_size=1, max_size=5))
def test_planner_never_adds_one_unique_id_twice(suffixes):
    """Channels sharing a unique ID yield one entity (async_setup_native_platform)."""
    descs = {
        f"c{i}": _descriptor(f"c{i}", Platform.SWITCH, s)
        for i, s in enumerate(suffixes)
    }
    batches, handlers, session = _run_setup(descs, set(), Platform.SWITCH)
    uids = [e.uid for b in batches for e in b]
    assert len(uids) == len(set(uids)) == len(set(suffixes))
    # a later session change with nothing new adds nothing
    with patch.object(native, "async_get_sessions", lambda _h: {"e1": session}):
        handlers[native.signal_session_changed("e1")]()
    assert len([e for b in batches for e in b]) == len(uids)


def test_removed_unique_ids_may_be_added_again():
    """After a removal signal, the next session change adds the entity anew.

    Promised by the module docstring of native.py.
    """
    descs = {"r": _descriptor("r", Platform.SWITCH)}
    batches, handlers, _ = _run_setup(descs, set(), Platform.SWITCH)
    assert len(batches) == 1
    removed = handlers[native.signal_native_removed("e1")]
    changed = handlers[native.signal_session_changed("e1")]
    removed(frozenset({native.native_unique_id("d1", "r")}))
    with (
        patch.object(
            native,
            "async_get_sessions",
            lambda _h: {
                "e1": SimpleNamespace(
                    did="d1", descriptors=descs, unknown_channels=frozenset()
                )
            },
        ),
    ):
        changed()
    assert len(batches) == 2


@given(
    st.text(min_size=1, max_size=5),
    st.text(min_size=1, max_size=5),
    st.sets(CHANNELS),
    CHANNELS,
)
def test_session_describes_only_same_identity_known_channel(did, other, unknown, ch):
    """``NativeEntity.session`` needs the same did and a described, known channel."""
    entity = native.NativeEntity(
        "e1", SimpleNamespace(did=did), _descriptor(ch, Platform.SWITCH)
    )
    entity.hass = None
    session = SimpleNamespace(
        did=other, descriptors={ch: {}}, unknown_channels=frozenset(unknown)
    )
    with patch.object(native, "async_get_sessions", lambda _h: {"e1": session}):
        result = entity.session
    assert (result is session) == (other == did and ch not in unknown)
