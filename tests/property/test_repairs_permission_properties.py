"""Property tests for ``panel_assistant.repairs_permission``.

Covers the grant-completeness check (``permissions_held``), the rule that
dormant or owner-disabled grants are not reported as missing
(``permission_observations``), the issue-id helpers, the feature list wording,
and the create/delete/retain decisions of the two Repair reconcilers, using
plain fakes for Home Assistant and the issue registry.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_permission as rp
from custom_components.panel_assistant.adb_protocol import OwnerDenials
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.status import PERMISSION_NAMES

from ..patch_bindings import patch_everywhere

NAMES = sorted(PERMISSION_NAMES)
STATES = ["held", "missing", "not_required", "unknown", "denied"]
OK_STATES = ["held", "not_required"]

ids = st.text(
    alphabet=st.characters(codec="ascii", categories=("L", "N")),
    min_size=1,
    max_size=12,
)
full_maps = st.fixed_dictionaries({n: st.sampled_from(STATES) for n in NAMES})
held_maps = st.fixed_dictionaries({n: st.sampled_from(OK_STATES) for n in NAMES})
known_features = sorted(rp._TURNED_OFF_PERMISSIONS)
feature_tuples = st.lists(
    st.sampled_from([*known_features, "other thing"]), unique=True, max_size=6
).map(tuple)


@contextmanager
def fake_ha(*, stored=None, entry_exists=True):
    """Patch the registry, sessions and display name; yield the issue mocks."""
    ir = MagicMock()
    issue = None if stored is None else SimpleNamespace(data=stored)
    ir.async_get.return_value.async_get_issue.return_value = issue
    with (
        patch.object(rp, "ir", ir),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name",
            return_value="Panel",
        ),
    ):
        hass = MagicMock()
        hass.config_entries.async_get_entry.return_value = (
            MagicMock() if entry_exists else None
        )
        yield hass, ir


def make_status(permissions, camera_state=None):
    camera = None if camera_state is None else {"state": camera_state}
    return SimpleNamespace(permissions=permissions, camera=camera)


def observe(permissions, camera_state, voice_enabled, stored=None, did_match=True):
    entry = SimpleNamespace(entry_id="e1", unique_id="did")
    session = (
        None
        if voice_enabled == "none"
        else SimpleNamespace(
            did="did" if did_match else "other",
            voice=SimpleNamespace(enabled=voice_enabled),
        )
    )
    with (
        fake_ha(stored=stored) as (hass, _),
        patch.object(rp, "async_get_sessions", return_value={"e1": session}),
    ):
        # A missing session is expressed as no table entry.
        if session is None:
            with patch.object(rp, "async_get_sessions", return_value={}):
                return rp.permission_observations(
                    hass, entry, make_status(permissions, camera_state)
                )
        return rp.permission_observations(
            hass, entry, make_status(permissions, camera_state)
        )


@given(full_maps)
def test_permissions_held_only_when_every_grant_is_ok(perms):
    """Held means a complete readback where each state is held or not_required.

    Promised by ``permissions_held`` ("complete readback for every grant").
    """
    expected = all(v in OK_STATES for v in perms.values())
    assert rp.permissions_held(perms) is expected


@given(held_maps, st.sampled_from(NAMES), st.sampled_from(["missing", "unknown", "x"]))
def test_permissions_held_rejects_one_bad_grant(perms, name, bad):
    """One grant that is neither held nor not_required defeats an otherwise held map.

    Promised by ``permissions_held``.
    """
    assert rp.permissions_held(perms) is True
    assert rp.permissions_held({**perms, name: bad}) is False


@given(held_maps, st.sampled_from(NAMES), ids)
def test_permissions_held_needs_exactly_the_known_names(perms, name, extra):
    """A missing grant or an unknown extra grant is an incomplete readback.

    Promised by ``permissions_held`` ("complete readback") and its None case.
    """
    dropped = {k: v for k, v in perms.items() if k != name}
    assert rp.permissions_held(dropped) is False
    assert rp.permissions_held({**perms, f"zz_{extra}": "held"}) is False
    assert rp.permissions_held(None) is False


@given(ids, ids)
def test_issue_ids_are_per_entry_and_distinct(a, b):
    """Issue ids are stable per entry and never collide between the two Repairs.

    Promised by ``permission_issue_id`` and ``turned_off_issue_id``.
    """
    assert rp.permission_issue_id(a) == rp.permission_issue_id(a)
    assert rp.permission_issue_id(a).endswith(a)
    assert rp.turned_off_issue_id(a).endswith(a)
    assert rp.permission_issue_id(a) != rp.turned_off_issue_id(a)
    if a != b:
        assert rp.permission_issue_id(a) != rp.permission_issue_id(b)
        assert rp.turned_off_issue_id(a) != rp.turned_off_issue_id(b)


@given(
    full_maps,
    st.sampled_from([None, "enabled", "disabled", "absent"]),
    st.sampled_from([True, False, None, "none"]),
    st.sets(st.sampled_from(NAMES)),
    st.booleans(),
)
def test_observations_only_relax_missing_or_dormant_media(
    perms, camera_state, voice, off_names, did_match
):
    """Only missing grants or dormant camera/microphone are rewritten, to not_required.

    Promised by ``permission_observations`` ("ignore dormant media grants only
    when current feature state proves off"); the input is left untouched.
    """
    before = dict(perms)
    stored = {"permissions": ",".join(sorted(off_names))}
    out = observe(perms, camera_state, voice, stored, did_match)
    assert perms == before
    assert set(out) == set(perms)
    for name, state in out.items():
        if state != perms[name]:
            assert state == "not_required"
            assert perms[name] == "missing" or name in ("camera", "microphone")
    # A held grant outside the dormant media pair is never changed.
    for n in perms:
        if perms[n] == "held" and n not in ("camera", "microphone"):
            assert out[n] == "held"


@given(
    full_maps,
    st.sampled_from([None, "enabled", "disabled", "absent"]),
    st.sampled_from([True, False, None, "none"]),
    st.booleans(),
)
def test_media_grants_ignored_only_with_proof(perms, camera_state, voice, did_match):
    """Camera is ignored only when its feature is off; microphone also needs voice off.

    Promised by ``permission_observations``.
    """
    out = observe(perms, camera_state, voice, None, did_match)
    camera_off = camera_state in ("disabled", "absent")
    voice_off = voice is False and did_match
    if not camera_off:
        assert out == perms
    else:
        assert out["camera"] == "not_required"
        expected_mic = "not_required" if voice_off else perms["microphone"]
        assert out["microphone"] == expected_mic


@given(full_maps, st.sets(st.sampled_from(NAMES)))
def test_owner_turned_off_missing_grants_are_not_requested(perms, off_names):
    """Grants the owner turned off never keep the missing-permission Repair open.

    Promised by the comment in ``permission_observations`` ("this one never asks
    to undo it"); only missing states are relaxed.
    """
    stored = {"permissions": ",".join(sorted(off_names))}
    out = observe(perms, None, "none", stored)
    for name in NAMES:
        if name in off_names and perms[name] == "missing":
            assert out[name] == "not_required"
        else:
            assert out[name] == perms[name]


def test_observations_without_readback_is_none():
    """No permission readback yields no observation.

    Promised by ``permission_observations`` (returns ``ComponentStatus | None``).
    """
    assert observe(None, "disabled", False) is None


@given(full_maps | st.none(), st.sampled_from([None, "enabled", "disabled"]))
def test_permission_issue_decision(perms, camera_state):
    """A missing grant creates the Repair, a full readback deletes it, else retained.

    Promised by ``async_reconcile_permission_issue`` ("unknown readings retain
    the issue").
    """
    entry = SimpleNamespace(entry_id="e1", unique_id="did")
    with (
        fake_ha() as (hass, ir),
        patch.object(rp, "async_get_sessions", return_value={}),
    ):
        rp.async_reconcile_permission_issue(
            hass, entry, make_status(perms, camera_state)
        )
        observed = rp.permission_observations(
            hass, entry, make_status(perms, camera_state)
        )
    creates = ir.async_create_issue.call_count
    deletes = ir.async_delete_issue.call_count
    if observed is not None and "missing" in observed.values():
        assert (creates, deletes) == (1, 0)
        assert ir.async_create_issue.call_args.args[2] == "panel_permissions_e1"
        assert ir.async_create_issue.call_args.kwargs["data"] == {"entry_id": "e1"}
    elif rp.permissions_held(observed):
        assert (creates, deletes) == (0, 1)
        assert ir.async_delete_issue.call_args.args[:3] == (
            hass,
            DOMAIN,
            "panel_permissions_e1",
        )
    else:
        assert (creates, deletes) == (0, 0)


@given(
    st.lists(
        st.text(alphabet="abcdefg ", min_size=1, max_size=8), min_size=1, max_size=6
    )
)
def test_feature_list_names_every_feature_in_order(features):
    """The sentence lists every feature in order, joining the last with 'and'.

    Promised by ``_feature_list`` as the owner-facing ``features`` placeholder.
    """
    text = rp._feature_list(tuple(features))
    if len(features) == 1:
        assert text == features[0]
    else:
        head, _, last = text.rpartition(" and ")
        assert last == features[-1]
        assert head == ", ".join(features[:-1])


@given(
    feature_tuples,
    st.booleans(),
    st.one_of(
        st.none(),
        st.sets(st.sampled_from(sorted(set(rp._TURNED_OFF_PERMISSIONS.values())))),
    ),
)
def test_turned_off_reconcile_decision_and_data(features, complete, previous):
    """Reading what the owner turned off creates, clears or keeps the Repair.

    Promised by ``async_reconcile_turned_off_issue``: nothing off plus a complete
    reading clears it, a partial empty reading leaves it, a complete reading
    stores exactly the current names, a partial one keeps earlier choices.
    """
    stored = None if previous is None else {"permissions": ",".join(sorted(previous))}
    denials = OwnerDenials(features=features, complete=complete)
    with fake_ha(stored=stored) as (hass, ir):
        rp.async_reconcile_turned_off_issue(hass, "e1", denials)
    issue_id = "permissions_turned_off_e1"
    if not features:
        assert ir.async_create_issue.call_count == 0
        if complete:
            assert ir.async_delete_issue.call_args.args == (hass, DOMAIN, issue_id)
        else:
            assert ir.async_delete_issue.call_count == 0
        return
    assert ir.async_delete_issue.call_count == 0
    kwargs = ir.async_create_issue.call_args.kwargs
    assert ir.async_create_issue.call_args.args[:3] == (hass, DOMAIN, issue_id)
    assert kwargs["data"]["entry_id"] == "e1"
    stored_names = set(filter(None, kwargs["data"]["permissions"].split(",")))
    current = {
        rp._TURNED_OFF_PERMISSIONS[f]
        for f in features
        if f in rp._TURNED_OFF_PERMISSIONS
    }
    if complete:
        assert stored_names == current
    else:
        assert stored_names == current | (previous or set())
    # Names reported are never duplicated.
    perm_list = kwargs["data"]["permissions"]
    assert (
        len(perm_list.split(",")) == len(set(perm_list.split(","))) or perm_list == ""
    )


@given(feature_tuples, st.booleans())
def test_turned_off_reconcile_removes_issue_for_missing_entry(features, complete):
    """A panel whose entry is gone has its Repair deleted whatever was read.

    Promised by ``async_reconcile_turned_off_issue``.
    """
    with fake_ha(entry_exists=False) as (hass, ir):
        rp.async_reconcile_turned_off_issue(
            hass, "e1", OwnerDenials(features=features, complete=complete)
        )
    assert ir.async_create_issue.call_count == 0
    assert ir.async_delete_issue.call_args.args == (
        hass,
        DOMAIN,
        "permissions_turned_off_e1",
    )


@given(feature_tuples, st.booleans())
def test_turned_off_reporter_forwards_denials(features, complete):
    """The reporter hands each reading to the reconciler for its own panel.

    Promised by ``turned_off_reporter``.
    """
    denials = OwnerDenials(features=features, complete=complete)
    hass = MagicMock()
    with patch.object(rp, "async_reconcile_turned_off_issue") as reconcile:
        rp.turned_off_reporter(hass, "e9")(denials)
    reconcile.assert_called_once_with(hass, "e9", denials)
