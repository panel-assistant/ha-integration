"""Panel Assistant's supplied device profiles match the app's bundled ones.

Ordinary pytest checks the supplied catalog against the exact reviewed SHA-256
golden (catching missing, extra or modified profiles in single-repo CI). To
verify directly against a paired app Git checkout, run::

    python tests/test_device_profile_parity.py --app-repository PATH \
        --app-ref integration/110

or set ``PANEL_ASSISTANT_APP_REPO`` (and optionally ``PANEL_ASSISTANT_APP_REF``,
default ``integration/110``) when running pytest. The ref is read from Git,
never from a potentially dirty app checkout.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).parents[1]
PROFILES = ROOT / "custom_components/panel_assistant/device_profiles"
APP_PROFILES = "app/src/main/assets/device-profiles"

# Must stay byte-identical to BundledProfileParityTest.EXPECTED_BUNDLED_SHA256
# in the Android repository.
EXPECTED_SUPPLIED_SHA256: dict[str, str] = {
    "amazon-fire-hd-10-trona.yaml": (
        "7fae391cdefadcb42dbc20b8765e8f2538e0c8691042bf03235a07712edfd7ce"
    ),
    "generic.yaml": (
        "16088624128aa375bc28fb747e535f93aa43c65881b5041a6fedc3ce4de056d2"
    ),
    "meta-portal-10-gen1.yaml": (
        "9cbd812ab15ff777dfecf8ef63ae350f58445cf08a353f8b58575f76f9b721e2"
    ),
    "meta-portal-10-gen2.yaml": (
        "2927dfce784b9beb9ed30a9b82338297b648a7d73bcd4a0326d137941f52cd33"
    ),
    "meta-portal-go.yaml": (
        "414a13248292791f32e257ab442e6d5240c54ea4820f184154ecbc24e5a34e54"
    ),
    "meta-portal-plus-gen1.yaml": (
        "54dc80ffc6b92181c7c0487829b3a96c41d14fe519831f3e247f4878a62371e4"
    ),
    "meta-portal.yaml": (
        "2ea15bb298b4533cafa1cf96c9a58c26112499d88d77bb1117348a3cc5d3e411"
    ),
    "nspanel-pro-gen2.yaml": (
        "ce93d84541a3b9d62a0d4bac6a247123c248666b6e83d0d608b32315c600921d"
    ),
    "nspanel-pro.yaml": (
        "229515a941c6c7531daa0a69b24c27cf206a41b510523e2237d0f830f6335843"
    ),
    "s9e.yaml": ("93076b408f615f7494768d8502c51361d3e09ffaf6df13375d9a2df925134c3a"),
    "shelly-wall-display-d1.yaml": (
        "226c2c075b07f451fd44dc97c605c071227565fa44a1b150452c6e58048a5eeb"
    ),
    "shelly-wall-display-u1.yaml": (
        "2349728d86bacb814eff65244f8de4296ca334de92e16997e59eeac94a282228"
    ),
    "shelly-wall-display-v2.yaml": (
        "68520dc16295d169039c61f02df9aa38a39c28f47da6cefe7cb01b9d3caa117b"
    ),
    "shelly-wall-display-x1.yaml": (
        "15859d49a5655923258ba3ddd0964dab605b946e7a4f6e4a581307cb56e9a97b"
    ),
    "shelly-wall-display-x1i.yaml": (
        "7b48d01a568636f91a7108424f4a7d33e612b44830106fb32bcadb8b795893f7"
    ),
    "shelly-wall-display-x2.yaml": (
        "bc2dc72cd1f68e4babdab69277d1e02330b17e95b93184d333c152defc7807ba"
    ),
    "shelly-wall-display-x2i.yaml": (
        "7065c4ec52c170262d86da7fe6cfbc8723288e53d038067d6ed2aaea9701fd73"
    ),
    "shelly-wall-display-xl.yaml": (
        "18b5a68b1e692d6bc0e4f8dbd1ae1d53daea57d3388a7561f88aa729515d70b9"
    ),
    "shelly-wall-display.yaml": (
        "8e9b5db87620de5756888198c7232d16b33f1fe345c57dff7d830e4f0680c4f7"
    ),
    "smatek-t6e-s6e.yaml": (
        "4d0d5946f6af74a40a397a31d42c187a49ab20fbb1acb8ed252f0846af9963c3"
    ),
    "smt1019.yaml": (
        "59f2694919a30ebdeb60b0a5321a09416b5f5ba09967647877497ebcf882a76b"
    ),
    "sunworld-p76s01.yaml": (
        "7eca6a4e1e280ea6c1d3860e0de2740d256dc25704ff6469f640032d22234ef1"
    ),
    "sznaner-px30.yaml": (
        "b62f1f7f91099cc6b569b57f2a675e8663237e721b2753d01e62158ea5b5f52d"
    ),
    "sznaner-q10-pro.yaml": (
        "546320a7b8965e51adbb2c59d7f6c5155d45460b2a506184318f30e1eea1af40"
    ),
    "tpa10.yaml": ("1c485c579ef647f8efd03a238c8d50a288b594c11d0017abc2b3d11aeb23fd58"),
    "wf1589t.yaml": (
        "d899f9fce75bcd5dc55f10a546896a0164642ba3e4b93aec0300bbb217bfd0a2"
    ),
    "zx-smt156.yaml": (
        "444d23336d7d0f551ed32296db400f3113fd40644f7165baa27c434103e6ae33"
    ),
    "zx-smt97.yaml": (
        "376d9fcde08908daf0d7d7f52c4f0cf279ca08247e2fa619d6b69c4d02482eee"
    ),
}


@dataclass(frozen=True)
class ProfileParityDiff:
    """Every missing, extra, invalid or byte-differing profile between app and PA."""

    revision: str
    missing_in_pa: list[str]
    missing_in_app: list[str]
    differing: list[str]
    invalid_entries: list[str]

    @property
    def ok(self) -> bool:
        return not (
            self.missing_in_pa
            or self.missing_in_app
            or self.differing
            or self.invalid_entries
        )

    def messages(self) -> list[str]:
        lines: list[str] = []
        for name in self.invalid_entries:
            lines.append(f"non-yaml or nested entry at {self.revision}: {name}")
        for name in self.missing_in_pa:
            lines.append(
                f"missing in Panel Assistant (in app at {self.revision}): {name}"
            )
        for name in self.missing_in_app:
            lines.append(
                f"missing in app at {self.revision} (in Panel Assistant): {name}"
            )
        for name in self.differing:
            lines.append(f"differs from the app at {self.revision}: {name}")
        return lines


def _git(repository: Path, *args: str) -> bytes:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }
    return subprocess.check_output(["git", "-C", str(repository), *args], env=env)


def _is_flat_yaml(rel_posix: str) -> bool:
    return "/" not in rel_posix and rel_posix.endswith(".yaml")


def profile_parity(
    repository: Path, ref: str, profiles: Path = PROFILES
) -> ProfileParityDiff:
    """Compare every profile in PA against the app's bundled catalog at ``ref``."""
    revision = (
        _git(repository, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    )
    bundled_raw = _git(
        repository, "ls-tree", "-r", "--name-only", f"{revision}:{APP_PROFILES}"
    ).decode()
    bundled_entries = {line for line in bundled_raw.splitlines() if line}
    supplied_entries = {
        path.relative_to(profiles).as_posix()
        for path in profiles.rglob("*")
        if path.is_file()
    }
    invalid_entries = sorted(
        [f"app:{entry}" for entry in bundled_entries if not _is_flat_yaml(entry)]
        + [f"pa:{entry}" for entry in supplied_entries if not _is_flat_yaml(entry)]
    )
    bundled = {entry for entry in bundled_entries if _is_flat_yaml(entry)}
    supplied = {entry for entry in supplied_entries if _is_flat_yaml(entry)}

    missing_in_pa = sorted(bundled - supplied)
    missing_in_app = sorted(supplied - bundled)
    differing = [
        name
        for name in sorted(bundled & supplied)
        if _git(repository, "show", f"{revision}:{APP_PROFILES}/{name}")
        != (profiles / name).read_bytes()
    ]
    return ProfileParityDiff(
        revision=revision,
        missing_in_pa=missing_in_pa,
        missing_in_app=missing_in_app,
        differing=differing,
        invalid_entries=invalid_entries,
    )


def profile_differences(
    repository: Path, ref: str, profiles: Path = PROFILES
) -> tuple[str, list[str]]:
    """Return ``(revision, problems)``; empty ``problems`` means full parity."""
    report = profile_parity(repository, ref, profiles)
    return report.revision, report.messages()


def test_supplied_profiles_match_expected_catalog() -> None:
    """CI fails on any missing, extra, non-yaml or byte-modified supplied profile."""
    entries = sorted(
        path.relative_to(PROFILES).as_posix()
        for path in PROFILES.rglob("*")
        if path.is_file()
    )
    assert all(_is_flat_yaml(entry) for entry in entries), (
        f"Unexpected non-yaml or nested entries in {PROFILES}: "
        f"{[entry for entry in entries if not _is_flat_yaml(entry)]}"
    )
    actual_sha256 = {
        name: hashlib.sha256((PROFILES / name).read_bytes()).hexdigest()
        for name in entries
    }
    assert actual_sha256 == EXPECTED_SUPPLIED_SHA256
    for name in entries:
        parsed = yaml.safe_load((PROFILES / name).read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)
        assert parsed.get("schema") == 2
        assert parsed.get("id") == Path(name).stem


def test_supplied_profiles_match_paired_app_ref() -> None:
    """Verify live byte-for-byte parity against an app repo when configured."""
    app_repo = os.environ.get("PANEL_ASSISTANT_APP_REPO")
    if not app_repo:
        pytest.skip(
            "Set PANEL_ASSISTANT_APP_REPO to check live parity against the app repo."
        )
    app_ref = os.environ.get("PANEL_ASSISTANT_APP_REF", "integration/110")
    report = profile_parity(Path(app_repo), app_ref, PROFILES)
    assert report.ok, "\n".join(report.messages())


def test_parity_fails_on_missing_extra_invalid_and_differing_profiles(
    tmp_path: Path,
) -> None:
    app, ours = tmp_path / "app", tmp_path / "ours"
    (app / APP_PROFILES).mkdir(parents=True)
    ours.mkdir()
    for name, body in (("a.yaml", b"a\n"), ("b.yaml", b"b\n"), ("c.yaml", b"c\n")):
        (app / APP_PROFILES / name).write_bytes(body)
        (ours / name).write_bytes(body)
    _git(app, "init", "-q")
    _git(app, "add", ".")
    _git(app, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "p")
    # Dirty app checkout is ignored; git ref is authoritative.
    (app / APP_PROFILES / "a.yaml").write_bytes(b"dirty checkout is ignored\n")

    clean = profile_parity(app, "HEAD", ours)
    assert clean.ok
    assert profile_differences(app, "HEAD", ours)[1] == []
    assert (
        main(
            [
                "--app-repository",
                str(app),
                "--app-ref",
                "HEAD",
                "--profiles",
                str(ours),
            ]
        )
        == 0
    )

    # Content skew fails and names each differing file.
    (ours / "b.yaml").write_bytes(b"older\n")
    (ours / "c.yaml").write_bytes(b"c\n\n")
    content_diff = profile_parity(app, "HEAD", ours)
    assert not content_diff.ok
    assert content_diff.differing == ["b.yaml", "c.yaml"]
    assert content_diff.missing_in_pa == []
    assert content_diff.missing_in_app == []
    assert (
        main(
            [
                "--app-repository",
                str(app),
                "--app-ref",
                "HEAD",
                "--profiles",
                str(ours),
            ]
        )
        == 1
    )

    # Missing profile in PA fails.
    (ours / "b.yaml").unlink()
    (ours / "c.yaml").write_bytes(b"c\n")
    missing_pa = profile_parity(app, "HEAD", ours)
    assert not missing_pa.ok
    assert missing_pa.missing_in_pa == ["b.yaml"]
    assert missing_pa.missing_in_app == []
    assert missing_pa.differing == []

    # Extra profile in PA (missing in app) fails.
    (ours / "b.yaml").write_bytes(b"b\n")
    (ours / "only-ours.yaml").write_bytes(b"x\n")
    missing_app = profile_parity(app, "HEAD", ours)
    assert not missing_app.ok
    assert missing_app.missing_in_pa == []
    assert missing_app.missing_in_app == ["only-ours.yaml"]
    assert missing_app.differing == []

    # Non-yaml stray file fails.
    (ours / "only-ours.yaml").unlink()
    (ours / "README.txt").write_bytes(b"stray\n")
    stray = profile_parity(app, "HEAD", ours)
    assert not stray.ok
    assert stray.invalid_entries == ["pa:README.txt"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--app-repository", type=Path, required=True)
    parser.add_argument("--app-ref", required=True)
    parser.add_argument("--profiles", type=Path, default=PROFILES)
    args = parser.parse_args(argv)
    report = profile_parity(args.app_repository, args.app_ref, args.profiles)
    for line in report.messages():
        print(line)
    if report.ok:
        print(f"every supplied profile matches the app at {report.revision}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
