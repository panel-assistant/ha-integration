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

    A name the integration imports as it loads is different: once Home Assistant
    removes it, no test here can start, because tests/conftest.py imports the
    integration. pytest then stops at "ImportError while loading conftest", which
    means that owners lose the whole integration.
    """
    try:
        yield
    except Exception as err:
        raise AssertionError(
            f"Home Assistant changed {part}, a private part used in {used_in}."
            f" Until that is adapted, owners lose: {owners_lose}. ({err!r})"
        ) from err
