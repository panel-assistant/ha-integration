"""One small test for each private part of Home Assistant this integration uses.

Home Assistant may change these parts in any release without a deprecation period.
Most uses here degrade quietly when a part moves, so an owner loses a feature and
nothing fails. Each canary uses the real part and names the feature that goes with it.
"""

from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def core_part(part: str, *, used_in: str, owners_lose: str) -> Iterator[None]:
    """Explain a failure inside the block as a changed Home Assistant part.

    Put the import of the part inside the block too, so a removed name is
    explained in the same way as a changed one.
    """
    try:
        yield
    except Exception as err:
        raise AssertionError(
            f"Home Assistant changed {part}, a private part used in {used_in}."
            f" Until that is adapted, owners lose: {owners_lose}. ({err!r})"
        ) from err
