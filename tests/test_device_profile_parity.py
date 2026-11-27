"""Panel Assistant's supplied device profiles match the app's bundled ones.

Run against the paired app before admission (ordinary pytest stays offline)::

    python tests/test_device_profile_parity.py --app-repository PATH \
        --app-ref integration/110

The ref is read from Git, never from a potentially dirty app checkout.
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
PROFILES = ROOT / "custom_components/panel_assistant/device_profiles"
APP_PROFILES = "app/src/main/assets/device-profiles"


def _git(repository: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repository), *args])


def profile_differences(
    repository: Path, ref: str, profiles: Path = PROFILES
) -> tuple[str, list[str]]:
    """Name every supplied profile whose bytes differ from the app's same id."""
    revision = (
        _git(repository, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    )
    bundled = set(
        _git(repository, "ls-tree", "--name-only", f"{revision}:{APP_PROFILES}")
        .decode()
        .split()
    )
    differ = [
        path.name
        for path in sorted(profiles.glob("*.yaml"))
        if path.name in bundled
        and _git(repository, "show", f"{revision}:{APP_PROFILES}/{path.name}")
        != path.read_bytes()
    ]
    return revision, differ


def test_parity_names_each_differing_profile_and_passes_when_equal(
    tmp_path: Path,
) -> None:
    app, ours = tmp_path / "app", tmp_path / "ours"
    (app / APP_PROFILES).mkdir(parents=True)
    ours.mkdir()
    for name, body in (("a.yaml", b"a\n"), ("b.yaml", b"b\n"), ("c.yaml", b"c\n")):
        (app / APP_PROFILES / name).write_bytes(body)
        (ours / name).write_bytes(body)
    (ours / "only-ours.yaml").write_bytes(b"x\n")
    _git(app, "init", "-q")
    _git(app, "add", ".")
    _git(app, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "p")
    (app / APP_PROFILES / "a.yaml").write_bytes(b"dirty checkout is ignored\n")
    assert profile_differences(app, "HEAD", ours)[1] == []
    (ours / "b.yaml").write_bytes(b"older\n")
    (ours / "c.yaml").write_bytes(b"c\n\n")
    assert profile_differences(app, "HEAD", ours)[1] == ["b.yaml", "c.yaml"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app-repository", type=Path, required=True)
    parser.add_argument("--app-ref", required=True)
    args = parser.parse_args()
    revision, differ = profile_differences(args.app_repository, args.app_ref)
    for name in differ:
        print(f"differs from the app at {revision}: {name}")
    if not differ:
        print(f"every supplied profile matches the app at {revision}")
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
