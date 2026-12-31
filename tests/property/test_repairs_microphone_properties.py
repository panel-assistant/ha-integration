"""Property tests for the microphone repair issue of a panel.

Covers ``custom_components/panel_assistant/repairs_microphone.py``: which
microphone check results raise the issue, which translation key and
placeholders the raised issue carries, and that an issue is withdrawn under the
id it was raised with. The issue registry is replaced by a recording fake.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import repairs_microphone as rm
from custom_components.panel_assistant.const import DOMAIN, help_url
from custom_components.panel_assistant.voice import MicrophoneCheck, VoiceConfiguration

from ..patch_bindings import patch_everywhere

entry_ids = st.text(
    alphabet=st.characters(
        codec="ascii", exclude_characters="/", categories=("L", "N")
    ),
    min_size=1,
    max_size=32,
)
checks = st.sampled_from([None, "ok", "silent", "no_audio", "unknown"])
details = st.one_of(st.none(), st.just(""), st.text(min_size=1, max_size=40))


class _Registry:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict]] = []
        self.deleted: list[str] = []

    def create(self, hass, domain, issue_id, **kwargs) -> None:
        assert domain == DOMAIN
        self.created.append((issue_id, kwargs))

    def delete(self, hass, domain, issue_id) -> None:
        assert domain == DOMAIN
        self.deleted.append(issue_id)


def _run(entry_id: str, enabled: bool, microphone: MicrophoneCheck | None):
    registry = _Registry()
    voice = VoiceConfiguration(
        enabled=enabled,
        wake_words=(),
        active=(),
        pipelines={},
        microphone=microphone,
    )
    entry = SimpleNamespace(entry_id=entry_id, title="Panel")
    with (
        patch.object(rm.ir, "async_create_issue", registry.create),
        patch.object(rm.ir, "async_delete_issue", registry.delete),
        patch_everywhere(
            "custom_components.panel_assistant.panel_names.panel_display_name",
            lambda hass, entry: "Panel",
        ),
    ):
        rm.async_reconcile_microphone_issue(None, entry, voice)
    return registry


@st.composite
def microphones(draw):
    if draw(st.booleans()):
        return None
    return MicrophoneCheck(
        presence=draw(st.sampled_from([None, "present", "absent"])),
        check=draw(checks),
        detail=draw(details),
    )


@given(entry_ids, st.booleans(), microphones())
def test_issue_raised_only_while_enabled_and_check_failed(entry_id, enabled, mic):
    """One issue is raised or one withdrawn, never both, never neither.

    Promised by ``async_reconcile_microphone_issue``: raise while a failed
    check keeps the panel from listening; otherwise delete.
    """
    registry = _run(entry_id, enabled, mic)
    failing = enabled and mic is not None and mic.check in ("silent", "no_audio")
    issue_id = rm.microphone_issue_id(entry_id)
    if failing:
        assert [i for i, _ in registry.created] == [issue_id]
        assert registry.deleted == []
    else:
        assert registry.created == []
        assert registry.deleted == [issue_id]


@given(entry_ids, st.sampled_from(["silent", "no_audio"]), details)
def test_translation_key_and_placeholders_follow_the_finding(entry_id, check, detail):
    """The key names the finding; a detail placeholder rides only a detailed no-audio.

    Promised by ``async_reconcile_microphone_issue`` and its issue constants.
    """
    registry = _run(entry_id, True, MicrophoneCheck("present", check, detail))
    ((_, kwargs),) = registry.created
    if check == "silent":
        expected = rm.ISSUE_MICROPHONE_SILENT
    elif detail:
        expected = rm.ISSUE_MICROPHONE_NO_AUDIO_DETAIL
    else:
        expected = rm.ISSUE_MICROPHONE_NO_AUDIO
    placeholders = kwargs["translation_placeholders"]
    assert kwargs["translation_key"] == expected
    assert ("detail" in placeholders) == (
        expected == rm.ISSUE_MICROPHONE_NO_AUDIO_DETAIL
    )
    if "detail" in placeholders:
        assert placeholders["detail"] == detail
    learn_more = help_url("repair", issue=expected)
    assert kwargs["learn_more_url"] == learn_more
    assert placeholders["learn_more_url"] == learn_more
    assert entry_id in placeholders["configure_url"]
    assert entry_id in placeholders["audio_source_url"]
    assert kwargs["data"] == {"entry_id": entry_id}


@given(entry_ids, entry_ids)
def test_one_issue_per_panel_and_removal_uses_the_same_id(a, b):
    """Issue ids are per panel, and unloading withdraws the id reconcile raises.

    Promised by ``microphone_issue_id`` and ``async_delete_microphone_issue``.
    """
    assert (rm.microphone_issue_id(a) == rm.microphone_issue_id(b)) == (a == b)
    registry = _Registry()
    with patch.object(rm.ir, "async_delete_issue", registry.delete):
        rm.async_delete_microphone_issue(None, a)
    failing = _run(a, True, MicrophoneCheck(None, "silent"))
    assert registry.deleted == [failing.created[0][0]]
