"""Property tests for the pure decisions in ``panel_assistant.identity``.

Covers the installation and custody checks, identity reservation across
entries, the migration-candidate test, the reinstall link test and the
historical-owner search. Config entries and the hass object are plain fakes
holding only ``entry_id``, ``unique_id`` and ``data``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import identity_records
from custom_components.panel_assistant.client import PanelHealth
from custom_components.panel_assistant.const import (
    CONF_CUTOVER,
    CONF_LOCAL_ACCOUNT_REFRESH_ID,
    CONF_LOCAL_ACCOUNT_SETUP_DID,
)
from custom_components.panel_assistant.identity import (
    has_historical_owner,
    migration_candidate,
    reinstalled,
)
from custom_components.panel_assistant.identity_records import (
    CONF_IDENTITY_PENDING,
    CONF_INSTALL_IDENTITY,
    CONF_LEGACY_DID,
    CONF_PREVIOUS_IDENTITY,
    has_local_account_custody,
    identity_available,
    is_installation,
)

dids = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
maybe_did = st.one_of(st.none(), dids)
junk = st.one_of(st.none(), st.integers(), st.text(max_size=5), st.booleans())


def make_entry(entry_id: str, unique_id: str | None, **data: object):
    return SimpleNamespace(entry_id=entry_id, unique_id=unique_id, data=data)


def make_hass(*entries):
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda _domain: list(entries))
    )


def make_health(did, legacy=None, installation=True) -> PanelHealth:
    return PanelHealth(
        version="1",
        panel_id="p",
        build="b",
        config_hash="h",
        discovery_id=did,
        legacy_discovery_id=legacy,
        installation_identity=installation,
    )


@given(junk)
def test_only_literal_true_marks_an_installation(value):
    """The saved identity counts as an installation only when it is exactly True.

    Promised by ``is_installation`` ("established by the installation protocol").
    """
    entry = make_entry("a", "x", **{CONF_INSTALL_IDENTITY: value})
    assert is_installation(entry) is (value is True)


@given(junk, junk)
def test_custody_is_either_local_account_key_present(setup, refresh):
    """Custody holds when either local-account key is present and not None.

    Promised by ``has_local_account_custody``.
    """
    entry = make_entry(
        "a",
        "x",
        **{
            CONF_LOCAL_ACCOUNT_SETUP_DID: setup,
            CONF_LOCAL_ACCOUNT_REFRESH_ID: refresh,
        },
    )
    assert has_local_account_custody(entry) is (
        setup is not None or refresh is not None
    )


@given(dids, st.lists(st.tuples(st.text(min_size=1, max_size=4), maybe_did)))
def test_identity_reserved_by_any_other_entry_only(did, others):
    """An identity is unavailable exactly when another entry holds it.

    Promised by ``identity_available`` ("include unloaded entries when
    reserving an identity"); the asking entry never blocks itself.
    """
    own = make_entry("own", did)
    entries = [own] + [
        make_entry(f"o{i}-{eid}", uid) for i, (eid, uid) in enumerate(others)
    ]
    assert identity_available(make_hass(*entries), own, did) is not any(
        uid == did for _eid, uid in others
    )


@given(
    dids,
    maybe_did,
    maybe_did,
    st.booleans(),
    st.booleans(),
)
def test_migration_candidate_never_for_installations_or_wrong_links(
    unique, did, legacy, installation, flag
):
    """A candidate is a non-installation entry whose legacy hint names it.

    Promised by ``migration_candidate`` ("a legacy hint identifies a migration
    candidate, never grants admission"): the panel's new id differs from the
    entry's, and the legacy id equals the entry's.
    """
    entry = make_entry("a", unique, **{CONF_INSTALL_IDENTITY: installation or None})
    result = migration_candidate(entry, make_health(did, legacy, flag))
    if result:
        assert not installation
        assert flag
        assert did is not None
        assert did != unique
        assert legacy == unique
    if installation or legacy != unique or did == unique:
        assert not result


@given(dids, dids, dids)
def test_migration_candidate_accepts_the_canonical_case(unique, did, other):
    """A legacy entry answered by a new identity that links back is a candidate.

    Promised by ``migration_candidate``; guards the refusals above from being
    satisfied by a function that always says no.
    """
    entry = make_entry("a", unique)
    if did != unique:
        assert migration_candidate(entry, make_health(did, unique))
        assert not migration_candidate(
            entry, make_health(did, other if other != unique else None)
        )
        assert not migration_candidate(
            entry, make_health(did, unique, installation=False)
        )


@given(dids, dids, dids, st.booleans(), st.booleans(), st.booleans())
def test_reinstall_refused_when_link_shared_owned_or_custodied(
    unique, did, link, custody, shared, owned
):
    """A reinstall is followed only when the link is this entry's alone.

    Promised by ``reinstalled``: refused when the entry holds a local-account
    custody, when another entry records the same link, or when another entry
    already owns the new identity.
    """
    if len({unique, did}) < 2:
        return
    data = {CONF_INSTALL_IDENTITY: True, CONF_LEGACY_DID: link}
    if custody:
        data[CONF_LOCAL_ACCOUNT_SETUP_DID] = unique
    entry = make_entry("a", unique, **data)
    entries = [entry]
    if shared:
        entries.append(make_entry("b", "other-b", **{CONF_LEGACY_DID: link}))
    if owned:
        entries.append(make_entry("c", did))
    result = reinstalled(make_hass(*entries), entry, make_health(did, link))
    assert result is (not custody and not shared and not owned)


@given(dids, dids, dids)
def test_reinstall_needs_the_link_the_entry_recorded(unique, did, link):
    """The panel's reported link must equal the one the entry recorded.

    Promised by ``reinstalled`` ("keeps the legacy identity ... which this
    entry recorded"); a missing or different link never matches.
    """
    if unique == did:
        return
    entry = make_entry(
        "a", unique, **{CONF_INSTALL_IDENTITY: True, CONF_LEGACY_DID: link}
    )
    hass = make_hass(entry)
    assert reinstalled(hass, entry, make_health(did, link))
    assert not reinstalled(hass, entry, make_health(did, None))
    assert not reinstalled(hass, entry, make_health(did, link, installation=False))
    if link != unique:
        assert not reinstalled(hass, entry, make_health(did, unique))


@given(
    dids,
    dids,
    st.sampled_from(
        ["unique", "legacy", "previous", "cutover", "pending", "pending_legacy", "none"]
    ),
    st.booleans(),
)
def test_historical_owner_found_in_any_recorded_field(
    unique, other_id, where, use_legacy_health
):
    """Any identity an entry ever recorded marks the panel as having an owner.

    Promised by ``has_historical_owner`` ("whether any saved identity could
    belong to this installation"), over the unique id, legacy link, previous
    identity, cut-over record and pending record, for either panel identity.
    """
    if unique == other_id:
        return
    data: dict[str, object] = {}
    uid = f"u-{unique[:8]}"
    if where == "unique":
        uid = unique
    elif where == "legacy":
        data[CONF_LEGACY_DID] = unique
    elif where == "previous":
        data[CONF_PREVIOUS_IDENTITY] = unique
    elif where == "cutover":
        data[CONF_CUTOVER] = {"did": unique}
    elif where == "pending":
        data[CONF_IDENTITY_PENDING] = {"did": unique}
    elif where == "pending_legacy":
        data[CONF_IDENTITY_PENDING] = {"legacy_did": unique}
    entry = make_entry("a", uid, **data)
    health = make_health(other_id, unique) if use_legacy_health else make_health(unique)
    stub = SimpleNamespace(
        async_get=lambda _hass: None,
        async_entries_for_config_entry=lambda _reg, _eid: [],
    )
    with patch.object(identity_records, "er", stub):
        assert has_historical_owner(make_hass(entry), health) is (where != "none")


@given(junk, junk)
def test_historical_owner_ignores_malformed_records(cutover, pending):
    """Non-dict cut-over and pending records are skipped, never raised on.

    Promised by ``has_historical_owner`` reading records only when they are dicts.
    """
    entry = make_entry(
        "a", "u", **{CONF_CUTOVER: cutover, CONF_IDENTITY_PENDING: pending}
    )
    stub = SimpleNamespace(
        async_get=lambda _hass: None,
        async_entries_for_config_entry=lambda _reg, _eid: [],
    )
    with patch.object(identity_records, "er", stub):
        assert has_historical_owner(make_hass(entry), make_health("n" * 64)) is False
