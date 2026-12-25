"""The wrapper every canary uses must keep a failure red and explain it."""

import pytest

from . import core_part


@pytest.mark.parametrize("cause", [ImportError("gone"), AssertionError("changed")])
def test_a_changed_part_names_the_feature_owners_lose(cause: Exception) -> None:
    with (
        pytest.raises(AssertionError, match=r"example\._part.*owners lose: a feature"),
        core_part("example._part", used_in="example.py", owners_lose="a feature"),
    ):
        raise cause
