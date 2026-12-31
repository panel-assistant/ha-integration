"""Property tests for the update errors in ``panel_assistant.update_errors``.

Covers how a panel's refusal text becomes an error (reason extraction, message
and translation placeholders), the keyed refusal and install failure errors,
the verification error choice by tag, and the route-unavailable reason.
"""

from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.client_errors import UpdateRejectedError
from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.release import (
    ReleaseArtifact,
    feed_build_tag,
)
from custom_components.panel_assistant.update_errors import (
    PanelInstallFailureError,
    PanelInstallOutcomeUnknownError,
    _KeyedUpdateRefusalError,
    _update_error,
    _verification_error,
    older_panel_approval_refusal,
    refusal_error,
    route_unavailable_reason,
)

text = st.text(max_size=40)
nonempty = st.text(min_size=1, max_size=40)


@given(panel=text, reason=nonempty)
def test_wrapped_reason_is_unwrapped(panel: str, reason: str) -> None:
    """A "refused (<reason>)" install result names exactly that reason.

    Promised by ``refusal_error`` ("The panel's own reason").
    """
    err = refusal_error(panel, UpdateRejectedError(f"refused ({reason})"))
    assert err.translation_key == "update_refused_by_panel"
    assert err.translation_placeholders == {"panel": panel, "reason": reason}
    assert str(err.text) == f"{panel} refused the update: {reason}"


@given(panel=text, reason=nonempty)
def test_unwrapped_reason_is_used_as_is(panel: str, reason: str) -> None:
    """A result without the "refused (" wrapper is the reason itself.

    Promised by ``refusal_error``: only the wrapper is stripped.
    """
    if reason.startswith("refused ("):
        reason = "x" + reason
    err = refusal_error(panel, UpdateRejectedError(reason))
    assert err.translation_placeholders == {"panel": panel, "reason": reason}


@given(panel=text)
def test_empty_reason_gives_generic_refusal(panel: str) -> None:
    """With no reason the generic keyed refusal is used and names the panel.

    Promised by ``_UpdateRefusalError.__init__`` (the ``update_rejected`` key).
    """
    for raw in ("", "refused ()"):
        err = refusal_error(panel, UpdateRejectedError(raw))
        assert err.translation_key == "update_rejected"
        assert err.translation_placeholders == {"panel": panel}
        assert panel in str(err.text)


@given(panel=text, reason=st.one_of(st.none(), text))
def test_refusal_is_translatable_and_http_bad_request(
    panel: str, reason: str | None
) -> None:
    """Every refusal carries the integration domain and a 400 for HTTP callers.

    Promised by the ``_UpdateRefusalError`` docstring (both HA transports).
    """
    from custom_components.panel_assistant.update_errors import _UpdateRefusalError

    err = _UpdateRefusalError(panel, reason)
    assert err.translation_domain == DOMAIN
    assert err.status == 400
    expected = "update_refused_by_panel" if reason else "update_rejected"
    assert err.translation_key == expected
    assert err._message == err.text


@given(key=nonempty, fallback=text)
def test_keyed_refusal_carries_key_and_fallback(key: str, fallback: str) -> None:
    """A keyed refusal keeps its key, domain and fallback text unchanged.

    Promised by ``_KeyedUpdateRefusalError`` ("keyed like ``_update_error``").
    """
    err = _KeyedUpdateRefusalError(key, fallback, {"a": "b"})
    assert err.translation_key == key
    assert err.translation_domain == DOMAIN
    assert err.translation_placeholders == {"a": "b"}
    assert err.text == fallback


def test_older_panel_approval_is_keyed() -> None:
    """The older-panel approval refusal uses the approval-required key."""
    err = older_panel_approval_refusal()
    assert err.translation_key == "update_approval_required"
    assert err.translation_domain == DOMAIN


@given(panel=text, reason=text, message=text, unknown=st.booleans())
def test_install_failure_fields(
    panel: str, reason: str, message: str, unknown: bool
) -> None:
    """An install failure names the panel and the panel's message, keeps its reason.

    Promised by ``PanelInstallFailureError`` and its unknown-outcome subclass
    (reason ``unknown_reply``).
    """
    if unknown:
        err = PanelInstallOutcomeUnknownError(panel, message)
        reason = "unknown_reply"
    else:
        err = PanelInstallFailureError(panel, reason, message)
    assert err.install_reason == reason
    assert err.translation_key == "update_failed_on_panel"
    assert err.translation_placeholders == {"panel": panel, "reason": message}
    assert panel in str(err.text)
    assert str(err.text).endswith(message)


@given(key=nonempty, fallback=text)
def test_update_error_is_localized(key: str, fallback: str) -> None:
    """A localized update error keeps the key, domain and fallback log text.

    Promised by the ``_update_error`` docstring.
    """
    err = _update_error(key, fallback)
    assert isinstance(err, HomeAssistantError)
    assert err.translation_key == key
    assert err.translation_domain == DOMAIN
    assert str(err) == fallback


@given(code=st.integers(1, 10**6), tag=text)
def test_verification_error_follows_tag(code: int, tag: str) -> None:
    """A feed build tag gets the build error; any other tag the release error.

    Promised by the ``_verification_error`` docstring.
    """
    feed = ReleaseArtifact(feed_build_tag(code), "1", "a.apk", "u", "0" * 64)
    assert _verification_error(feed).translation_key == "build_verification_failed"
    other = ReleaseArtifact("v" + tag, "1", "a.apk", "u", "0" * 64)
    assert _verification_error(other).translation_key == "release_verification_failed"


@given(message=text, has_adb=st.booleans())
def test_route_reason_prefers_the_error_text(message: str, has_adb: bool) -> None:
    """A Home Assistant error's own text is the reason, whatever else is known.

    Promised by ``route_unavailable_reason``.
    """
    reason = route_unavailable_reason(
        HomeAssistantError(message), has_adb_artifact=has_adb
    )
    assert reason == message


@given(
    error=st.sampled_from([None, ValueError("boom"), RuntimeError("")]),
    has_adb=st.booleans(),
)
def test_route_reason_is_never_empty(error: Exception | None, has_adb: bool) -> None:
    """Without a Home Assistant error the reason is a fixed, non-empty sentence.

    Promised by ``route_unavailable_reason``; the artifact flag picks the wording.
    """
    reason = route_unavailable_reason(error, has_adb_artifact=has_adb)
    assert reason
    assert "boom" not in reason
    assert ("no app update it can send" in reason) == (not has_adb)
