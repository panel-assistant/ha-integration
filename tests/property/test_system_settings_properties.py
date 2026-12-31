"""Properties of the System settings the panels follow (``system_settings``).

Covers the value check (``valid_value``), reading what a panel reports
(``panel_value``), the Keep ADB off seeding rule, the extra reads of the group
and the first All panels values (``SYSTEM.seed``) built from them.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
import voluptuous as vol
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.central_group import CentralPanel
from custom_components.panel_assistant.system_settings import (
    ADB_KEEP_OFF,
    DEFAULTS,
    KEYS,
    LANGUAGE,
    NETWORK_ADB,
    NETWORK_WARNING,
    NOTIFICATIONS,
    SYSTEM,
    _differs_extra,
    _extra,
    _view_extra,
    panel_value,
    valid_value,
)
from custom_components.panel_assistant.transport_sessions import PanelSession

BOOL_KEYS = (NOTIFICATIONS, NETWORK_WARNING, ADB_KEEP_OFF)
ALNUM = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

tags = st.builds(
    lambda parts: "-".join(parts),
    st.lists(st.text(ALNUM, min_size=1, max_size=8), min_size=1, max_size=4),
)
junk_text = st.text(max_size=30)
anything = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(),
    junk_text,
    tags,
    st.lists(st.booleans(), max_size=2),
)
raw_bool_text = st.builds(
    lambda word, pad: pad + word + pad,
    st.sampled_from(["true", "True", "TRUE", "false", "False", "FALSE"]),
    st.sampled_from(["", " ", "\t", "\n "]),
)


@given(tags)
def test_a_language_tag_is_accepted_unchanged(tag: str) -> None:
    """Every BCP 47 shaped tag passes and is returned as given.

    Promised by ``valid_value`` and the language pattern in system_settings.
    """
    assert valid_value(LANGUAGE, tag) == tag


@given(
    junk_text.filter(
        lambda s: not re.fullmatch(r"[A-Za-z0-9]{1,8}(-[A-Za-z0-9]{1,8}){0,3}", s)
    )
)
def test_a_non_tag_language_is_refused(text: str) -> None:
    """Text that is not a language tag raises ``vol.Invalid``.

    Promised by ``valid_value`` ("expected an interface language").
    """
    with pytest.raises(vol.Invalid):
        valid_value(LANGUAGE, text)


too_long_tags = st.one_of(
    st.lists(st.text(ALNUM, min_size=1, max_size=8), min_size=5, max_size=8).map(
        "-".join
    ),
    st.text(ALNUM, min_size=9, max_size=12),
    st.builds("{}-{}".format, tags, st.text(ALNUM, min_size=9, max_size=12)),
    st.builds("{}-".format, tags),
    st.builds("-{}".format, tags),
)


@given(too_long_tags)
def test_a_tag_with_too_many_or_too_long_parts_is_refused(text: str) -> None:
    """A tag of over four parts, a part over eight characters or an empty part fails.

    Promised by the language pattern in system_settings ("the shape of a
    language a panel may offer").
    """
    with pytest.raises(vol.Invalid):
        valid_value(LANGUAGE, text)


@given(st.sampled_from(BOOL_KEYS), anything)
def test_boolean_keys_take_only_real_booleans(key: str, value: object) -> None:
    """On and off keys accept a real bool and refuse everything else (1, "true").

    Promised by ``valid_value`` ("expected on or off"): the value is sent to a
    panel as JSON.
    """
    if type(value) is bool:
        assert valid_value(key, value) is value
    else:
        with pytest.raises(vol.Invalid):
            valid_value(key, value)


@given(st.text(max_size=20).filter(lambda k: k not in KEYS), anything)
def test_an_unknown_key_is_refused(key: str, value: object) -> None:
    """A key outside the four System settings is never a valid value.

    Promised by ``valid_value`` ("not a central system setting").
    """
    with pytest.raises(vol.Invalid):
        valid_value(key, value)


def test_the_defaults_are_valid_values() -> None:
    """Every default passes the check for its own key.

    The group seeds from ``DEFAULTS`` when no panel has a say, so a default the
    check refused would make seeding fail.
    """
    assert set(DEFAULTS) == set(KEYS)
    for key in KEYS:
        assert valid_value(key, DEFAULTS[key]) == DEFAULTS[key]


@given(st.sampled_from(KEYS), anything)
def test_a_usable_panel_value_is_a_valid_value(key: str, raw: object) -> None:
    """Whatever ``panel_value`` keeps is accepted by ``valid_value`` as is.

    A panel's reported value is "as sent": read-back values are sent back to
    panels, so the two functions must agree on what is usable.
    """
    value = panel_value(key, raw)
    if value is not None:
        assert valid_value(key, value) == value


@given(st.sampled_from(KEYS), anything)
def test_panel_value_is_idempotent(key: str, raw: object) -> None:
    """Reading an already read value gives it back.

    Promised by ``panel_value``: the result is the value "as sent".
    """
    once = panel_value(key, raw)
    if once is not None:
        assert panel_value(key, once) == once


@given(st.sampled_from(KEYS), anything)
def test_a_valid_value_reads_back_as_itself(key: str, value: object) -> None:
    """A value the check accepts is a value ``panel_value`` reads unchanged."""
    try:
        valid = valid_value(key, value)
    except vol.Invalid:
        return
    assert panel_value(key, valid) == valid


@given(st.sampled_from(BOOL_KEYS), st.booleans(), st.sampled_from(["", " ", "\t"]))
def test_stored_boolean_strings_are_read_ignoring_case_and_padding(
    key: str, flag: bool, pad: str
) -> None:
    """A panel's stored "true"/"false" string reads as that bool in any case.

    Promised by ``panel_value`` ("often its stored string").
    """
    word = str(flag).lower()
    for text in (word, word.upper(), word.capitalize()):
        assert panel_value(key, pad + text + pad) is flag


@given(tags, st.sampled_from(["", " ", "\t", "\n "]))
def test_a_stored_language_is_read_stripped(tag: str, pad: str) -> None:
    """Padding around a stored language is dropped; the tag itself is kept."""
    assert panel_value(LANGUAGE, pad + tag + pad) == tag


@given(st.text(max_size=20).filter(lambda k: k not in KEYS), anything)
def test_panel_value_ignores_unknown_keys(key: str, raw: object) -> None:
    """A key that is not a System setting has no usable value."""
    assert panel_value(key, raw) is None


@given(st.one_of(st.none(), st.booleans(), junk_text, raw_bool_text, st.integers()))
def test_extra_reports_network_adb_only_when_readable(raw: object) -> None:
    """The extra read carries Network ADB exactly when it is a usable on/off.

    Promised by ``_extra`` through ``panel_value``; a missing or unusable value
    adds nothing, and the status and session arguments play no part.
    """
    expected = panel_value(ADB_KEEP_OFF, raw)
    session = cast(PanelSession, None)
    result = _extra({NETWORK_ADB: raw}, {}, session)
    assert result == ({} if expected is None else {NETWORK_ADB: expected})
    assert _extra({}, {}, session) == {}


def _panel(
    name: str, values: dict, unavailable: frozenset[str] = frozenset(), extra=None
) -> CentralPanel:
    return CentralPanel(
        entry_id=f"id-{name}",
        panel=name,
        values=values,
        own=frozenset(),
        unavailable=unavailable,
        extra=extra or {},
    )


@given(st.lists(st.booleans(), min_size=0, max_size=6))
def test_view_counts_panels_that_can_control_adb(capable: list[bool]) -> None:
    """``adb_capable`` counts the panels that do not list Keep ADB off as unavailable.

    Promised by ``_view_extra`` ("the panels that answered and can control ADB").
    """
    panels = [
        _panel(f"p{i}", {}, frozenset() if ok else frozenset({ADB_KEEP_OFF}))
        for i, ok in enumerate(capable)
    ]
    assert _view_extra(panels) == {"adb_capable": sum(capable)}


@given(st.sampled_from(KEYS), st.one_of(st.none(), st.booleans()))
def test_only_keep_adb_off_with_network_adb_on_is_explained(
    key: str, network_adb: bool | None
) -> None:
    """A difference is explained by Network ADB only for Keep ADB off, and only when on.

    Promised by ``_differs_extra``.
    """
    extra = {} if network_adb is None else {NETWORK_ADB: network_adb}
    result = _differs_extra(_panel("a", {}, extra=extra), key)
    if key == ADB_KEEP_OFF and network_adb is True:
        assert result == {NETWORK_ADB: True}
    else:
        assert result == {}


panel_values = st.fixed_dictionaries(
    {},
    optional={
        LANGUAGE: tags,
        NOTIFICATIONS: st.booleans(),
        NETWORK_WARNING: st.booleans(),
        ADB_KEEP_OFF: st.booleans(),
    },
)


@st.composite
def fleets(draw: st.DrawFn) -> list[CentralPanel]:
    names = draw(
        st.lists(
            st.text(ALNUM, min_size=1, max_size=4), min_size=1, max_size=5, unique=True
        )
    )
    return [
        _panel(
            name,
            draw(panel_values),
            frozenset(draw(st.sets(st.sampled_from(KEYS)))),
        )
        for name in names
    ]


@given(fleets())
def test_seeding_gives_every_key_a_valid_value(panels: list[CentralPanel]) -> None:
    """The first All panels values hold exactly the four keys, each valid.

    Promised by ``CentralGroup.seed`` ending in ``valid`` and by the module
    docstring ("Seeding takes, per key, the value most panels use now").
    """
    seeded = SYSTEM.seed(panels)
    assert seeded is not None
    assert list(seeded) == list(KEYS)
    for key in KEYS:
        assert valid_value(key, seeded[key]) == seeded[key]


@given(fleets())
def test_keep_adb_off_seeds_on_only_when_every_offering_panel_has_it_on(
    panels: list[CentralPanel],
) -> None:
    """All panels starts Keep ADB off Off unless every offering panel has it On.

    Promised by the module docstring: an update never closes ADB on a panel
    that had it open. A fleet with no offering panel gets the default.
    """
    votes = [
        p.values[ADB_KEEP_OFF]
        for p in panels
        if ADB_KEEP_OFF not in p.unavailable and ADB_KEEP_OFF in p.values
    ]
    seeded = SYSTEM.seed(panels)
    assert seeded is not None
    if votes and all(v is True for v in votes):
        assert seeded[ADB_KEEP_OFF] is True
    elif votes:
        assert seeded[ADB_KEEP_OFF] is False
    else:
        assert seeded[ADB_KEEP_OFF] is DEFAULTS[ADB_KEEP_OFF]
