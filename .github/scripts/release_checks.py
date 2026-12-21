"""Require a tested release commit before publishing the ZIP or USB installer."""

import json
import os
import subprocess
import sys
from pathlib import Path

from verify_release_version import (
    DEFAULT_MANIFEST,
    RELEASE_VERSION,
    verify_release_version,
)

REQUIRED = {"Python tests", "Hassfest", "HACS", "USB installer"}


def release_branch(tag: str) -> str | None:
    match = RELEASE_VERSION.fullmatch(tag)
    if not match:
        raise ValueError(f"Invalid release tag {tag!r}")
    major, minor, prerelease = match.groups()
    if (int(major), int(minor)) < (1, 2):
        return None  # Earlier lines predate branch enforcement.
    return f"release/{major}.{minor}" if prerelease else "main"


def passed(branch: str, sha: str) -> set[str]:
    response = subprocess.check_output(
        [
            "gh",
            "api",
            "-X",
            "GET",
            f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs",
            "-f",
            f"branch={branch}",
            "-f",
            f"head_sha={sha}",
            "-f",
            "event=push",
            "-f",
            "per_page=100",
        ]
    )
    latest = {
        run["name"]: run
        for run in sorted(json.loads(response)["workflow_runs"], key=lambda r: r["id"])
        if run["head_branch"] == branch
        and run["head_sha"] == sha
        and run["event"] == "push"
    }
    return {
        name
        for name, run in latest.items()
        if run["status"] == "completed" and run["conclusion"] == "success"
    }


def check_release(tag: str) -> None:
    branch = release_branch(tag)
    if not branch:
        return
    verify_release_version(tag, DEFAULT_MANIFEST)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, f"refs/remotes/origin/{branch}"],
        check=True,
    )
    missing = REQUIRED - passed(branch, sha)
    if missing:
        raise SystemExit(
            f"Missing successful push checks on {branch} at {sha}: {sorted(missing)}"
        )


def skip_passed() -> None:
    env = os.environ
    skip = False
    if env["GITHUB_EVENT_NAME"] == "push" and env["GITHUB_REF_TYPE"] == "tag":
        try:
            branch = release_branch(env["GITHUB_REF_NAME"]) or "main"
            skip = env["GITHUB_WORKFLOW"] in passed(branch, env["GITHUB_SHA"])
        except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as err:
            print(f"::warning::Could not verify earlier runs ({err}); running checks.")
    with Path(env["GITHUB_OUTPUT"]).open("a") as output:
        print(f"run={str(not skip).lower()}", file=output)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        skip_passed()
    else:
        check_release(sys.argv[1])
