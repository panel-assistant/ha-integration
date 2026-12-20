"""Properties of the owner hardware report draft in ``owner_report.py``.

Covers ``owner_report_issue_url`` with plain fake snapshots: the URL targets the
issue template, the embedded JSON report round-trips the device and software
facts, missing facts become "unknown", every behavior starts "untested", and
nothing outside the documented device-type facts reaches the draft.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.build import INTEGRATION_BUILD
from custom_components.panel_assistant.const import INTEGRATION_VERSION
from custom_components.panel_assistant.owner_report import owner_report_issue_url

_TEXT = st.text(max_size=30)
_NONEMPTY = st.text(min_size=1, max_size=30)


def _parse(url: str) -> tuple[dict[str, list[str]], dict]:
    parts = urlsplit(url)
    query = parse_qs(parts.query, keep_blank_values=True)
    body = query["body"][0]
    match = re.search(r"```json\n(.*)\n```\n$", body, re.DOTALL)
    assert match, "the body ends in a fenced JSON report"
    return query, json.loads(match.group(1))


def _snapshot(
    *,
    manufacturer="",
    model="",
    hardware=None,
    version="1.0",
    version_code=None,
    extra=None,
):
    device = SimpleNamespace(manufacturer=manufacturer, model=model)
    status = SimpleNamespace(
        panel_assistant_device=device,
        panel_assistant_hardware=hardware,
        **(extra or {}),
    )
    health = SimpleNamespace(version=version, version_code=version_code)
    return SimpleNamespace(status=status, health=health)


@given(
    manufacturer=_NONEMPTY,
    model=_NONEMPTY,
    firmware=_TEXT,
    android=_TEXT,
    version=_TEXT,
    code=st.integers(min_value=0, max_value=10**9),
)
def test_present_facts_round_trip_into_the_report(
    manufacturer, model, firmware, android, version, code
):
    """The embedded JSON carries the cached device and software facts verbatim.

    Promised by ``owner_report_issue_url``: only facts describing a kind of
    device cross the boundary, and they are what the owner reviews.
    """
    snap = _snapshot(
        manufacturer=manufacturer,
        model=model,
        hardware={"firmware": firmware, "android_release": android},
        version=version,
        version_code=code,
    )
    _, report = _parse(owner_report_issue_url(snap))
    assert report["model"] == {"manufacturer": manufacturer, "name": model}
    assert report["firmware"] == {"build": firmware, "android": android}
    assert report["software"]["appVersion"] == version
    assert report["software"]["appBuild"] == str(code)
    assert report["software"]["integrationVersion"] == INTEGRATION_VERSION
    assert report["software"]["integrationBuild"] == str(INTEGRATION_BUILD)


@given(st.none() | st.builds(lambda: _snapshot()))
def test_missing_facts_are_unknown(snap):
    """Absent snapshot, empty device fields or hardware become "unknown".

    Promised by the draft body ("leave unknown facts as unknown") and the
    ``or "unknown"`` fallbacks in ``owner_report_issue_url``.
    """
    _, report = _parse(owner_report_issue_url(snap))
    assert report["model"] == {"manufacturer": "unknown", "name": "unknown"}
    assert report["firmware"] == {"build": "unknown", "android": "unknown"}
    assert report["profile"] == {
        "level": "unknown",
        "id": "unknown",
        "revision": "unknown",
    }
    assert report["software"]["appBuild"] == "unknown"
    if snap is None:
        assert report["software"]["appVersion"] == "unknown"


@given(
    snap=st.none()
    | st.builds(
        _snapshot,
        manufacturer=_TEXT,
        model=_TEXT,
        hardware=st.none() | st.fixed_dictionaries({"firmware": _TEXT}),
        version_code=st.none() | st.integers(0, 10**6),
    )
)
def test_every_behavior_starts_untested_with_no_notes(snap):
    """Runtime state never proves a physical test, so all results are untested.

    Promised by the ``owner_report_issue_url`` docstring ("Runtime availability
    and advertised capabilities cannot prove physical tests") and the body text.
    """
    _, report = _parse(owner_report_issue_url(snap))
    results = report["results"]
    assert len(results) >= 1
    behaviors = [r["behavior"] for r in results]
    assert len(set(behaviors)) == len(behaviors)
    assert all(r["outcome"] == "untested" and r["notes"] == "" for r in results)
    assert report["limitations"] == []
    assert report["schemaVersion"] == 1


@given(
    names=st.lists(_NONEMPTY, min_size=1, max_size=3),
    secret=st.text(
        alphabet=st.characters(min_codepoint=0x21, max_codepoint=0x7E), min_size=12
    ).map(lambda s: "SECRET" + s),
)
def test_other_status_fields_never_reach_the_draft(names, secret):
    """Owner-assigned names, addresses and other status data are not copied.

    Promised by the ``owner_report_issue_url`` docstring: "Never copy a status
    object, diagnostics, entry data, or owner-assigned names into a report."
    """
    extra = {
        "name": secret,
        "host": secret + "h",
        "diagnostics": {"names": names, "token": secret + "t"},
    }
    snap = _snapshot(manufacturer="Acme", model="P1", extra=extra)
    url = owner_report_issue_url(snap)
    query, report = _parse(url)
    assert secret not in url
    assert secret not in query["body"][0]
    assert report["model"] == {"manufacturer": "Acme", "name": "P1"}


@given(
    manufacturer=_TEXT,
    model=_TEXT,
    firmware=_TEXT,
    version=_TEXT,
)
def test_url_targets_the_issue_template_and_is_deterministic(
    manufacturer, model, firmware, version
):
    """The URL opens a new-issue draft from the owner report template.

    Promised by ``owner_report_issue_url`` ("Prepare a GitHub draft"): fixed
    host, path, template and title, a single body, and no network or clock
    inputs so equal snapshots give equal URLs.
    """
    snap = _snapshot(
        manufacturer=manufacturer,
        model=model,
        hardware={"firmware": firmware},
        version=version,
    )
    url = owner_report_issue_url(snap)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc) == ("https", "github.com")
    assert parts.path == "/panel-assistant/ha-integration/issues/new"
    query = parse_qs(parts.query, keep_blank_values=True)
    assert set(query) == {"template", "title", "body"}
    assert query["template"] == ["owner_hardware_report.md"]
    assert query["title"] == ["Owner hardware report"]
    assert len(query["body"]) == 1
    assert owner_report_issue_url(snap) == url


@given(
    hardware=st.fixed_dictionaries(
        {}, optional={"firmware": _TEXT, "android_release": _TEXT}
    )
)
def test_hardware_keys_fall_back_independently(hardware):
    """A hardware cache missing one key reports "unknown" for only that key.

    Promised by the ``.get(..., "unknown")`` lookups in ``owner_report_issue_url``
    and the body text asking owners to leave unknown facts as "unknown".
    """
    snap = _snapshot(manufacturer="Acme", model="P1", hardware=hardware)
    _, report = _parse(owner_report_issue_url(snap))
    assert report["firmware"] == {
        "build": hardware.get("firmware", "unknown"),
        "android": hardware.get("android_release", "unknown"),
    }
