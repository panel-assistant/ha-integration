"""Property tests for the pure rule parsing in ``profile_discovery_runtime``.

Covers ``_document_rules`` (custom profile ``vendor_mdns`` declarations turned
into matcher rules, with bounded errors) and the rule lookups
``ProfileDiscoveryRuntime._label``, ``vendor_label`` and ``uses_supplied_rule``
on a runtime that holds plain rule tuples and no Home Assistant.
"""

from __future__ import annotations

from types import SimpleNamespace

import yaml
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import profile_discovery_runtime as rt

_ALNUM = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"
instances = st.text(alphabet=_ALNUM, min_size=1, max_size=20)
patterns = st.one_of(instances, instances.map(lambda s: s + "*"))
services = st.builds(
    lambda body, proto: f"_{body}._{proto}",
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-", min_size=1, max_size=15),
    st.sampled_from(["tcp", "udp"]),
)
declarations = st.builds(lambda p, s: f"{p}.{s}", patterns, services)
labels = st.one_of(
    st.text(min_size=1, max_size=300).filter(lambda s: s.strip()),
    st.integers(250, 270).map(lambda n: "L" * n),
)
# Small alphabets so generated rules and announcements often meet.
few_services = st.sampled_from(["_a._tcp", "_b._tcp", "_a._udp"])
few_patterns = st.sampled_from(
    ["x._a._tcp.local.", "xy._b._tcp.local.", "x*", "*", "y*", "xy*"]
)
few_names = st.sampled_from(["x", "xy", "xyz", "y", "yx"])
few_rules = st.lists(st.tuples(few_services, few_patterns, labels), max_size=5)


def _doc(decls: list[str]) -> str:
    return yaml.safe_dump({"schema": 2, "platform": {"vendor_mdns": decls}})


def _profile(decls: list[str], label: str = "Vendor") -> dict:
    return {"display_name": label, "yaml": _doc(decls)}


def _runtime(rules, supplied=(), running=True) -> rt.ProfileDiscoveryRuntime:
    """A runtime built without Home Assistant, holding only plain rule tuples."""
    r = object.__new__(rt.ProfileDiscoveryRuntime)
    r._rules = tuple(rules)
    r._supplied_rules = tuple(supplied)
    r._running = running
    return r


def _label(r, service_type: str, name: str):
    return rt.ProfileDiscoveryRuntime._label(r, service_type, name)


@given(st.lists(declarations, max_size=8), labels)
def test_valid_declarations_become_one_rule_each(decls, label):
    """A valid declaration yields one lower-cased, label-capped rule, no errors.

    Promised by ``_document_rules``: wildcard names stay patterns, other names
    become full ``<instance>.<service>.local.`` names, and the label is cut to
    256 characters.
    """
    rules, errors = rt._document_rules([_profile(decls, label)])
    assert errors == []
    assert len(rules) == len(decls)
    for decl, (service_type, name, got_label) in zip(decls, rules, strict=True):
        instance, service = decl.split(".", 1)
        assert service_type == service + ".local."
        assert name == (
            instance.lower()
            if instance.endswith("*")
            else f"{instance.lower()}.{service_type}"
        )
        assert got_label == str(label)[:256]


@given(st.lists(declarations, min_size=1, max_size=7), st.data())
def test_one_bad_declaration_rejects_the_whole_document(good, data):
    """A document with a bad declaration adds no rules, only a labelled error.

    Promised by ``_document_rules`` (the ``candidate`` list is only added once
    every declaration passed); other documents are still read.
    """
    bad = data.draw(
        st.sampled_from(["", "no-service", "bad name._x._tcp", "a._tcp", "a._x._http"])
    )
    pos = data.draw(st.integers(0, len(good)))
    mixed = [*good[:pos], bad, *good[pos:]]
    rules, errors = rt._document_rules(
        [
            {"key": "broken", "yaml": _doc(mixed)},
            _profile(good, "Fine"),
        ]
    )
    assert [r[2] for r in rules] == ["Fine"] * len(good)
    assert len(errors) == 1
    assert errors[0].startswith("broken: ")


@given(st.integers(0, 600), st.integers(9, 30))
def test_declaration_and_document_counts_are_bounded(extra_docs, count):
    """More than 256 documents or 8 names per document is refused.

    Promised by ``_document_rules`` (``_MAX_DOCUMENTS`` and the "at most 8
    names" error).
    """
    docs = [_profile(["a._x._tcp"])] * (256 + extra_docs)
    if extra_docs:
        assert rt._document_rules(docs) == (
            [],
            ["Too many current profile discovery documents."],
        )
    rules, errors = rt._document_rules([_profile(["a._x._tcp"] * count)])
    assert rules == []
    assert len(errors) == 1
    assert "at most 8" in errors[0]


@given(
    st.one_of(st.text(max_size=200), st.just("schema: 2\nplatform: [1"), st.none()),
    st.one_of(st.none(), st.text(max_size=400)),
)
def test_arbitrary_documents_never_raise_and_errors_stay_bounded(text, label):
    """Any document text yields rules and bounded errors, never an exception.

    Promised by ``_document_rules``: failures are reported as error strings
    capped at 256 label and 512 message characters.
    """
    rules, errors = rt._document_rules([{"display_name": label, "yaml": text}])
    for error in errors:
        assert len(error) <= 256 + 2 + 512
    assert all(isinstance(r, tuple) and len(r) == 3 for r in rules)


@given(declarations, labels, st.data())
def test_a_parsed_rule_matches_its_own_announcement(decl, label, data):
    """A declared name matches an announcement of itself in any letter case.

    Promised by ``_document_rules`` and ``ProfileDiscoveryRuntime._label``:
    rules are lower-cased and matched against the lower-cased announced name.
    """
    (rule,) = rt._document_rules([_profile([decl], label)])[0]
    instance, service = decl.split(".", 1)
    suffix = "x" if instance.endswith("*") else ""
    announced = data.draw(
        st.sampled_from([instance, instance.upper(), instance.lower()])
    )
    announced = announced.replace("*", suffix) + "." + service + ".local."
    r = _runtime([rule])
    assert _label(r, rule[0], announced) == str(label)[:256]
    assert _label(r, rule[0].replace("_", "_z", 1), announced) is None


@given(few_rules, few_services, few_names)
def test_first_matching_rule_wins_and_stopped_runtime_has_no_label(
    raw, service, instance
):
    """The first matching rule's label is used; a stopped runtime labels nothing.

    Promised by ``ProfileDiscoveryRuntime._label`` (first match in rule order)
    and ``vendor_label`` (``None`` while not running).
    """
    rules = [(f"{s}.local.", p.lower(), label) for s, p, label in raw]
    name = f"{instance}.{service}.local."
    r = _runtime(rules)
    expected = next(
        (
            label
            for t, p, label in rules
            if t == f"{service}.local." and rt.fnmatch.fnmatchcase(name.lower(), p)
        ),
        None,
    )
    assert _label(r, f"{service}.local.", name) == expected
    info = SimpleNamespace(type=f"{service}.local.".upper(), name=name)
    live = rt.ProfileDiscoveryRuntime.vendor_label(r, info)
    assert live == _label(r, f"{service}.local.", name)
    r._running = False
    assert rt.ProfileDiscoveryRuntime.vendor_label(r, info) is None


@given(few_rules, few_services, few_names)
def test_supplied_rule_check_agrees_with_label_lookup(raw, service, instance):
    """``uses_supplied_rule`` is true exactly when a supplied rule would label it.

    Promised by ``uses_supplied_rule`` (retains shipped identities) sharing the
    matching rule with ``_label``.
    """
    supplied = [(f"{s}.local.", p.lower(), label) for s, p, label in raw]
    name = f"{instance}.{service}.local."
    info = SimpleNamespace(type=f"{service}.local.", name=name)
    r = _runtime([], supplied)
    assert rt.ProfileDiscoveryRuntime.uses_supplied_rule(r, info) == (
        _label(_runtime(supplied), info.type, name) is not None
    )
