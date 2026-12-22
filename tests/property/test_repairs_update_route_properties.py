"""Property tests for ``panel_assistant.repairs_update_route``.

Covers the issue id rule, the privacy-limited help parameters, the help link
that carries them, the raise-or-withdraw reconcile rule and the route proof
revision counter.
"""

from __future__ import annotations

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_update_route as mod
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.status import PanelDevice, PanelStatus

from ..patch_bindings import patch_everywhere

text = st.text(max_size=20)
opt = st.one_of(st.none(), text)
devices = st.one_of(
    st.none(),
    st.builds(
        PanelDevice,
        name=opt,
        manufacturer=opt,
        model=opt,
        hw_version=opt,
        area=opt,
    ),
)
statuses = st.one_of(
    st.none(),
    st.builds(
        PanelStatus,
        warning_count=st.integers(0, 5),
        capability_count=st.integers(0, 5),
        install_capability=st.one_of(st.none(), st.sampled_from(["api", "none"])),
        panel_assistant_device=devices,
    ),
)


class FakeEntry:
    """Hashable, weak-referenceable stand-in for a config entry."""

    def __init__(self, entry_id: str, title: str = "t") -> None:
        self.entry_id = entry_id
        self.title = title


class FakeHass:
    """Minimal hass with a data dict and an entry lookup."""

    def __init__(self, entries: list[FakeEntry]) -> None:
        self.data: dict = {}
        self._entries = {e.entry_id: e for e in entries}
        self.config_entries = self

    def async_get_entry(self, entry_id: str):
        return self._entries.get(entry_id)


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


@given(a=text, b=text)
def test_issue_id_is_prefixed_and_distinct_per_entry(a, b):
    """The issue id embeds the entry id and differs per entry

    Promised in repairs_update_route.no_update_route_issue_id.
    """
    ia, ib = mod.no_update_route_issue_id(a), mod.no_update_route_issue_id(b)
    assert ia.startswith(mod.ISSUE_NO_UPDATE_ROUTE) and ia.endswith(a)
    assert (ia == ib) == (a == b)


@given(status=statuses)
def test_help_parameters_carry_only_device_kind_facts(status):
    """Only make, model, hw and cap are ever sent; name, area, identity are never

    Promised in help_parameters.
    """
    params = mod.help_parameters(status)
    assert set(params) <= {"make", "model", "hw", "cap"}
    assert all(isinstance(v, str) and v for v in params.values())


@given(status=statuses)
def test_help_parameters_report_each_present_fact_verbatim(status):
    """Each non-empty reported fact appears under its key and empty ones are omitted

    Promised in help_parameters.
    """
    params = mod.help_parameters(status)
    device = status.panel_assistant_device if status else None
    for key, value in (
        ("make", device.manufacturer if device else None),
        ("model", device.model if device else None),
        ("hw", device.hw_version if device else None),
        ("cap", status.install_capability if status else None),
    ):
        if value:
            assert params[key] == value
        else:
            assert key not in params


@given(
    name=text.filter(bool),
    area=text.filter(bool),
    model=st.just("m"),
)
def test_help_parameters_ignore_name_and_area_values(name, area, model):
    """Name and area never influence the parameters (help_parameters docstring)."""
    base = PanelStatus(0, 0, panel_assistant_device=PanelDevice(model=model))
    named = PanelStatus(
        0,
        0,
        panel_assistant_device=PanelDevice(model=model, name=name, area=area),
    )
    assert mod.help_parameters(base) == mod.help_parameters(named)


@given(entry_id=text, status=statuses)
def test_reconcile_with_route_withdraws_and_never_raises(entry_id, status):
    """With a route the issue is deleted and not created

    Promised in async_reconcile_update_route_issue.
    """
    entry = FakeEntry(entry_id)
    with (
        patch.object(mod.ir, "async_delete_issue") as delete,
        patch.object(mod.ir, "async_create_issue") as create,
    ):
        mod.async_reconcile_update_route_issue(
            FakeHass([entry]), entry, has_route=True, status=status
        )
    create.assert_not_called()
    delete.assert_called_once()
    assert delete.call_args.args[1:] == (
        DOMAIN,
        mod.no_update_route_issue_id(entry_id),
    )


@given(entry_id=text, status=statuses, title=text)
def test_reconcile_without_route_raises_one_consistent_issue(entry_id, status, title):
    """Without a route the issue is created, not deleted, and every link agrees

    Promised in async_reconcile_update_route_issue.
    """
    entry = FakeEntry(entry_id, title)
    with (
        patch.object(mod.ir, "async_delete_issue") as delete,
        patch.object(mod.ir, "async_create_issue") as create,
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name"
        ) as name,
    ):
        name.return_value = title
        mod.async_reconcile_update_route_issue(
            FakeHass([entry]), entry, has_route=False, status=status
        )
    delete.assert_not_called()
    create.assert_called_once()
    args, kwargs = create.call_args
    assert args[1:] == (DOMAIN, mod.no_update_route_issue_id(entry_id))
    holders = kwargs["translation_placeholders"]
    assert (
        kwargs["learn_more_url"] == holders["learn_more_url"] == holders["recovery_url"]
    )
    assert holders["panel"] == title
    query = _query(kwargs["learn_more_url"])
    assert query["issue"] == [mod.ISSUE_NO_UPDATE_ROUTE]
    assert {k: v[0] for k, v in query.items() if k not in {"v", "build", "issue"}} == (
        mod.help_parameters(status)
    )
    assert kwargs["is_fixable"] is True


@given(ids=st.lists(st.sampled_from("abc"), max_size=15))
def test_confirmed_route_revision_counts_confirmations_per_entry(ids):
    """Each confirmation raises only that entry's revision by one

    Promised in async_confirm_update_route, update_route_issue_revision.
    """
    entries = {i: FakeEntry(i) for i in "abc"}
    hass = FakeHass(list(entries.values()))
    expected = dict.fromkeys("abc", 0)
    with patch.object(mod.ir, "async_delete_issue"):
        for i in ids:
            mod.async_confirm_update_route(hass, entries[i])
            expected[i] += 1
            for key, entry in entries.items():
                got_entry, revision = mod.update_route_issue_revision(hass, key)
                assert got_entry is entry
                assert revision == expected[key]


@given(entry_id=text)
def test_unknown_entry_has_no_route_revision(entry_id):
    """An entry that does not exist reports no entry and revision zero

    Promised in update_route_issue_revision.
    """
    hass = FakeHass([])
    assert mod.update_route_issue_revision(hass, entry_id) == (None, 0)
