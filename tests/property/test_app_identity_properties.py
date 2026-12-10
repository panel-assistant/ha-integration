"""Property tests for the tables and checks in ``panel_assistant.app_identity``.

Covers the launcher keyed lookup tables (home, accessibility and their
equivalent spellings), the launcher check, the obsolete-service table, the
schema spelling pairs and the health package comparison.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.app_identity import (
    ACCESSIBILITY_COMPONENTS,
    BUILD_FEED_SCHEMAS,
    EQUIVALENT_ACCESSIBILITY_COMPONENTS,
    EQUIVALENT_HOME_COMPONENTS,
    HOME_COMPONENTS,
    INSTALL_DESCRIPTOR_SCHEMAS,
    INSTALL_PLAN_SCHEMAS,
    LAUNCH_COMPONENTS,
    LEGACY_LAUNCH_COMPONENT,
    LEGACY_PACKAGE_ID,
    OBSOLETE_ACCESSIBILITY_COMPONENTS,
    PACKAGE_ID,
    PROTOCOL_METADATA_SCHEMAS,
    is_launch_component,
    reports_package,
)

LAUNCHERS = LAUNCH_COMPONENTS[PACKAGE_ID]
launchers = st.sampled_from(LAUNCHERS)
junk = st.one_of(st.none(), st.integers(), st.text(), st.binary(), st.lists(st.text()))
packages = st.one_of(
    st.none(), st.text(), st.sampled_from([PACKAGE_ID, LEGACY_PACKAGE_ID])
)
ALL_SCHEMAS = (
    INSTALL_DESCRIPTOR_SCHEMAS,
    PROTOCOL_METADATA_SCHEMAS,
    BUILD_FEED_SCHEMAS,
    INSTALL_PLAN_SCHEMAS,
)


@given(launchers)
def test_every_launcher_has_every_lookup_entry(launcher):
    """Callers index each table directly by a launcher the check accepts.

    Promised by ``LAUNCH_COMPONENTS`` ("Every launcher activity a signed build
    may name") and the lookups in ``adb_protocol`` that index by it.
    """
    assert launcher in HOME_COMPONENTS
    assert launcher in ACCESSIBILITY_COMPONENTS
    assert launcher in EQUIVALENT_HOME_COMPONENTS
    assert launcher in EQUIVALENT_ACCESSIBILITY_COMPONENTS


@given(launchers)
def test_written_component_is_one_of_its_read_back_spellings(launcher):
    """What is written to the panel must be recognised when Android reads it back.

    Promised by ``EQUIVALENT_HOME_COMPONENTS`` and
    ``EQUIVALENT_ACCESSIBILITY_COMPONENTS`` ("Every spelling Android reads back").
    """
    assert HOME_COMPONENTS[launcher] in EQUIVALENT_HOME_COMPONENTS[launcher]
    assert (
        ACCESSIBILITY_COMPONENTS[launcher]
        in EQUIVALENT_ACCESSIBILITY_COMPONENTS[launcher]
    )


@given(launchers)
def test_shorthand_only_where_class_lives_in_the_id_package(launcher):
    """The ``<id>/.Class`` shorthand appears only for classes in the id's package.

    Promised by the module docstring: Android resolves the shorthand against
    the application id. Each shorthand must also be followed by its full form.
    """
    new_classes = launcher.endswith("/io.panelassistant.android.MainActivity")
    for table in (EQUIVALENT_HOME_COMPONENTS, EQUIVALENT_ACCESSIBILITY_COMPONENTS):
        spellings = table[launcher]
        shorthand = [s for s in spellings if s.startswith(f"{PACKAGE_ID}/.")]
        assert bool(shorthand) == new_classes
        for short in shorthand:
            cls = short.split("/", 1)[1]
            assert f"{PACKAGE_ID}/{PACKAGE_ID}{cls}" in spellings
        for spelling in spellings:
            assert spelling.startswith(f"{PACKAGE_ID}/")


@given(launchers)
def test_components_share_the_launchers_class_package(launcher):
    """Home and accessibility classes live in the same Kotlin package as the launcher.

    Promised by ``HOME_COMPONENTS`` ("lives in the same package as the
    launcher") and the docstring: every component is looked up from the launcher.
    """
    class_package = launcher.split("/", 1)[1].rsplit(".", 1)[0]
    for component in (HOME_COMPONENTS[launcher], ACCESSIBILITY_COMPONENTS[launcher]):
        assert component.startswith(f"{PACKAGE_ID}/{class_package}.")


@given(launchers)
def test_obsolete_accessibility_service_is_never_a_current_spelling(launcher):
    """The service class removed by the update is never also a kept spelling.

    Promised by ``OBSOLETE_ACCESSIBILITY_COMPONENTS``: both installers drop it
    from the device-wide list, so it must not equal the service they enable.
    """
    obsolete = OBSOLETE_ACCESSIBILITY_COMPONENTS.get(launcher, ())
    assert not set(obsolete) & set(EQUIVALENT_ACCESSIBILITY_COMPONENTS[launcher])
    assert ACCESSIBILITY_COMPONENTS[launcher] not in obsolete


@given(
    st.one_of(junk, st.sampled_from([PACKAGE_ID, LEGACY_PACKAGE_ID])),
    st.one_of(junk, launchers, st.just(LEGACY_LAUNCH_COMPONENT)),
)
def test_is_launch_component_is_exact_membership(package_id, component):
    """A launcher is accepted only for the new id and a shipped component.

    Promised by ``is_launch_component`` and ``LAUNCH_COMPONENTS`` ("never
    replace the one a descriptor names"); the legacy launcher is read back only.
    """
    expected = (
        isinstance(package_id, str)
        and package_id == PACKAGE_ID
        and isinstance(component, str)
        and component in LAUNCHERS
    )
    assert is_launch_component(package_id, component) is expected


@given(packages, st.one_of(st.none(), st.text(), st.just(PACKAGE_ID)))
def test_reports_package_rules(reported, package_id):
    """The new app must report its own id; only the old app may report nothing.

    Promised by ``reports_package``: "The app always reports its own
    application id, so it is never assumed. Builds older than the move report
    no package at all, and every one of them is the old app."
    """
    result = reports_package(reported, package_id)
    if package_id == PACKAGE_ID:
        assert result is (reported == PACKAGE_ID)
        assert not (result and reported is None)
    else:
        assert result is (reported is None or reported == package_id)


@given(st.sampled_from([s for group in ALL_SCHEMAS for s in group]))
def test_schema_spellings_pair_up_new_first(schema):
    """Each schema tuple holds the new-id spelling first and the legacy one second.

    Promised by the comment on ``INSTALL_DESCRIPTOR_SCHEMAS``: readers accept
    every entry and writers use the first; both differ only by id prefix.
    """
    group = next(g for g in ALL_SCHEMAS if schema in g)
    assert len(group) == 2
    new, legacy = group
    assert new.startswith(f"{PACKAGE_ID}.")
    assert legacy.startswith(f"{LEGACY_PACKAGE_ID}.")
    assert new.removeprefix(PACKAGE_ID) == legacy.removeprefix(LEGACY_PACKAGE_ID)
