"""Property tests for the Repair ids in ``panel_assistant.repairs_not_signed_in``.

The rest of the module raises and clears Repairs through Home Assistant's issue
registry and is covered by example tests; the pure surface is the three id
builders, which must give each added panel its own Repair of each kind.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.foreign_ha import foreign_ha_issue_id
from custom_components.panel_assistant.repairs_not_signed_in import (
    ISSUE_CANNOT_REACH_HOME_ASSISTANT,
    ISSUE_CERTIFICATE_UNTRUSTED,
    ISSUE_NOT_SIGNED_IN,
    cannot_reach_home_assistant_issue_id,
    certificate_untrusted_issue_id,
    not_signed_in_issue_id,
)

BUILDERS = {
    ISSUE_NOT_SIGNED_IN: not_signed_in_issue_id,
    ISSUE_CANNOT_REACH_HOME_ASSISTANT: cannot_reach_home_assistant_issue_id,
    ISSUE_CERTIFICATE_UNTRUSTED: certificate_untrusted_issue_id,
}

# Config entry ids are ULID-like, but any text must keep the rules below.
entry_ids = st.one_of(
    st.text(alphabet="0123456789ABCDEFGHJKMNPQRSTVWXYZabcdef_", max_size=30),
    st.text(max_size=30),
)


@given(entry_ids, st.sampled_from(sorted(BUILDERS)))
def test_id_is_issue_key_then_entry_id(entry_id, key):
    """The entry id is recoverable from the id (``not_signed_in_issue_id`` and kin).

    Each builder promises "One Repair for each added panel".
    """
    issue_id = BUILDERS[key](entry_id)
    assert issue_id == f"{key}_{entry_id}"


@given(entry_ids, entry_ids)
def test_no_collisions_across_kinds(first, second):
    """No two panels' Repairs of different kinds, nor the other-Home-Assistant
    advisory, can share an id, so withdrawing one never withdraws another.

    Promised by ``async_delete_not_signed_in_issue`` deleting each kind by id.
    """
    builders = [*BUILDERS.values(), foreign_ha_issue_id]
    for i, build_a in enumerate(builders):
        for build_b in builders[i + 1 :]:
            assert build_a(first) != build_b(second)
            assert build_a(second) != build_b(first)
