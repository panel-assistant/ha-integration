"""Hypothesis settings for the property tests.

Three profiles. ``default`` (local runs) and ``ci`` (chosen when ``CI`` is set)
are derandomized, so the suite gives the same answer on every run and cannot turn
flaky for other changes, and stop at 50 examples a test so the property suite adds
seconds, not minutes, to every run. ``deep`` searches randomly and harder, for
hunting by hand (``HYPOTHESIS_PROFILE=deep``). None sets a deadline: shared
runners are too uneven for per-example timing to mean anything.
"""

import os

from hypothesis import settings

settings.register_profile(
    "default", deadline=None, max_examples=50, derandomize=True, database=None
)
settings.register_profile(
    "ci", deadline=None, max_examples=50, derandomize=True, database=None
)
settings.register_profile("deep", deadline=None, max_examples=2000)
settings.load_profile(
    os.environ.get("HYPOTHESIS_PROFILE", "ci" if os.environ.get("CI") else "default")
)
