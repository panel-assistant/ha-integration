"""Exercise the tag workflow against local branch history and recorded push runs."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize(
    ("tag", "branch", "change", "allowed"),
    [
        ("1.1.0-rc2", "main", "missing", True),
        ("1.2.0-rc1", "release/1.2", "", True),
        ("1.10.2-preview1", "release/1.10", "", True),
        ("2.0.0b1", "release/2.0", "", True),
        ("1.2.0", "main", "", True),
        ("1.2.0", "release/1.2", "", False),
        ("1.2.0-rc1", "main", "", False),
        ("1.2.0-rc1", "release/1.2", "unrelated", False),
        ("1.2.0-rc1", "release/1.2", "missing", False),
        ("1.2.0-rc1", "release/1.2", "wrong_branch", False),
        ("1.2.0-rc1", "release/1.2", "wrong_sha", False),
        ("1.2.0-rc1", "release/1.2", "manual", False),
        ("1.2.0-rc1", "release/1.2", "failed", False),
        ("1.2.0-rc1", "release/1.2", "stale", False),
    ],
)
def test_tag_checks(tmp_path, monkeypatch, tag, branch, change, allowed):
    """A valid manifest alone cannot authorize a release from a different line."""
    root = Path(__file__).resolve().parents[1]
    (tmp_path / ".github").symlink_to(root / ".github")
    monkeypatch.chdir(tmp_path)
    copy = tmp_path / ".installer-site" / tag / "index.html"
    copy.parent.mkdir(parents=True)
    copy.touch()
    manifest = Path("custom_components/panel_assistant/manifest.json")
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"version": tag}))

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    git("init", "-q", "-b", branch)
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "--allow-empty", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-qm", "candidate")
    sha = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-qm", "later")
    git(
        "update-ref",
        f"refs/remotes/origin/{branch}",
        base if change == "unrelated" else "HEAD",
    )
    git("checkout", "-q", "--detach", sha)

    runs = [
        dict(
            id=10,
            name=name,
            status="completed",
            head_branch=branch,
            head_sha=sha,
            event="push",
            conclusion="success",
        )
        for name in ("Python tests", "Hassfest", "USB installer", "HACS")
    ]
    if change == "missing":
        runs.pop()
    else:
        runs[-1].update(
            {
                "wrong_branch": {"head_branch": "main"},
                "wrong_sha": {"head_sha": base},
                "manual": {"event": "workflow_dispatch"},
                "failed": {"conclusion": "failure"},
            }.get(change, {})
        )
    if change == "stale":
        runs.insert(0, dict(runs[-1], id=11, conclusion="failure"))
    Path("runs.json").write_text(json.dumps({"workflow_runs": runs}))
    Path("gh").write_text("#!/bin/sh\ncat runs.json\n")
    Path("gh").chmod(0o755)
    env = dict(
        os.environ,
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        RELEASE_TAG=tag,
        GITHUB_WORKSPACE=str(tmp_path),
        GITHUB_SHA=sha,
        GITHUB_EVENT_NAME="push",
        GITHUB_REF_NAME=tag,
        GITHUB_REF_TYPE="tag",
        GITHUB_WORKFLOW="HACS",
        GITHUB_OUTPUT="out",
        GITHUB_REPOSITORY="org/repo",
    )
    workflow = yaml.safe_load(Path(".github/workflows/usb-installer.yml").read_text())
    steps = workflow["jobs"]["site"]["steps"]
    guard = next(step["run"] for step in steps if "RELEASE_TAG" in step.get("env", {}))
    result = subprocess.run(["bash", "-ec", guard], env=env)
    assert (result.returncode == 0) == allowed
    if change in ("wrong_branch", "wrong_sha", "stale") or (allowed and not change):
        steps = yaml.safe_load(Path(".github/workflows/hacs.yml").read_text())["jobs"][
            "validate"
        ]["steps"]
        gate = next(step["run"] for step in steps if step.get("id") == "gate")
        subprocess.run(["bash", "-ec", gate], env=env, check=True)
        assert Path("out").read_text().strip() == (
            "run=false" if allowed else "run=true"
        )
