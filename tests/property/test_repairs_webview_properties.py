"""Properties of the log text for a WebView download failure.

Covers ``_supply_text`` in ``repairs_webview.py``, the only synchronous surface
of that module: it picks the sentence that says what Home Assistant's own copy
of the WebView file did. The rest of the module drives a live config entry and
panel session and is covered elsewhere.
"""

from __future__ import annotations

from dataclasses import replace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.repairs_webview import _supply_text
from custom_components.panel_assistant.webview import (
    WebViewStatus,
    download_cause_text,
)

_causes = st.one_of(
    st.sampled_from(["no_space", "timeout", "unreachable", "http_404", "http_503"]),
    st.from_regex(r"http_[0-9]{1,3}", fullmatch=True),
    st.text(max_size=20),
)
_supplied = st.one_of(
    st.none(),
    st.sampled_from(["fetched", "unavailable", "mismatch"]),
    st.text(max_size=12),
)


@st.composite
def _status(draw: st.DrawFn) -> WebViewStatus:
    return WebViewStatus(
        supported=draw(st.booleans()),
        eligible=draw(st.booleans()),
        reason=None,
        candidate_sha256=None,
        transaction_state=None,
        transaction_reason=None,
        request_id=None,
        transaction_cause=draw(st.none() | _causes),
        transaction_supplied=draw(_supplied),
        accepts_blob=draw(st.booleans()),
    )


@given(_status(), _causes)
def test_supply_failure_is_named_with_its_cause(
    status: WebViewStatus, cause: str
) -> None:
    """A recorded supply failure always reports Home Assistant's own download cause.

    Promised by ``_supply_text``: with a supply cause it says Home Assistant could
    not download the file either, spelled by ``download_cause_text``.
    """
    text = _supply_text(status, cause)
    assert text == (
        "Home Assistant could not download it either: " + download_cause_text(cause)
    )


@given(_status(), _causes)
def test_supply_cause_outranks_panel_report(status: WebViewStatus, cause: str) -> None:
    """The supply cause decides the text whatever the panel reported about the copy.

    Promised by the branch order of ``_supply_text``: the supply cause is
    checked before ``transaction_supplied`` and ``accepts_blob``.
    """
    a = replace(status, transaction_supplied="mismatch", accepts_blob=False)
    b = replace(status, transaction_supplied=None, accepts_blob=True)
    assert _supply_text(a, cause) == _supply_text(b, cause)


@given(
    _status(),
    st.sampled_from(["unavailable", "mismatch"]),
    st.booleans(),
)
def test_panel_rejected_copy_names_the_outcome(
    status: WebViewStatus, supplied: str, accepts: bool
) -> None:
    """Without a supply failure, a panel that refused the copy says how it ended.

    Promised by ``_supply_text``: ``unavailable`` and ``mismatch`` read as the
    panel being unable to take Home Assistant's copy, with the outcome in brackets.
    """
    status = replace(status, transaction_supplied=supplied, accepts_blob=accepts)
    assert _supply_text(status, None) == (
        f"the panel could not take Home Assistant's copy ({supplied})"
    )


@given(_status(), _supplied.filter(lambda s: s not in {"unavailable", "mismatch"}))
def test_blob_capability_decides_the_fallback_sentence(
    status: WebViewStatus, supplied: str | None
) -> None:
    """With no failure on record, the text says whether the panel could take the file.

    Promised by ``_supply_text``: a panel app that does not accept a blob cannot
    take the file from Home Assistant; otherwise Home Assistant did not offer it.
    """
    for accepts, expected in (
        (False, "this panel app cannot take the file from Home Assistant"),
        (True, "Home Assistant did not offer its copy"),
    ):
        s = replace(status, transaction_supplied=supplied, accepts_blob=accepts)
        assert _supply_text(s, None) == expected
