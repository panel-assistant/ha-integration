"""Name the Home Assistant build that owners get next, for the scheduled tests.

That is the newest beta while one is ahead of the latest release, and Home
Assistant's development branch for the rest of the month.
"""

import json
import math
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path
from urllib.request import urlopen

RELEASES = "https://pypi.org/pypi/pytest-homeassistant/json"
CORE = "https://github.com/home-assistant/core"


_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:b(\d+))?")


def _order(version: str) -> tuple[float, ...]:
    """A release comes after every beta of the same version."""
    match = _VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"Unknown Home Assistant version {version!r}")
    return tuple(math.inf if part is None else int(part) for part in match.groups())


def newest_beta(releases: Iterable[str]) -> str | None:
    """The newest published version when it is a beta, otherwise None."""
    newest = max(releases, key=_order)
    return newest if "b" in newest else None


def main() -> None:
    with urlopen(RELEASES, timeout=30) as response:
        releases = json.load(response)["releases"]
    # A version with no files was withdrawn or is still being uploaded.
    beta = newest_beta(version for version, files in releases.items() if files)
    if beta:
        fixture = f"pytest-homeassistant=={beta}"
    else:
        branch = subprocess.check_output(
            ["git", "ls-remote", "--exit-code", CORE, "refs/heads/dev"], text=True
        )
        fixture = f"core@{branch.split()[0]}"
    print(f"Testing against {fixture}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"fixture={fixture}", file=output)


if __name__ == "__main__":
    main()
