"""Property tests for the HOME claim script built by ``panel_assistant.home_chooser``.

Covers ``home_claim_command``: the descriptor redirection that keeps a
caller's lock open, the optional authority recheck, the words the script may leave in
``hp_chooser``, POSIX shell syntax, and the outcome of the script run against a stub
``cmd`` for the "already home", "set-home-activity took" and "another launcher" paths.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.app_identity import (
    EQUIVALENT_HOME_COMPONENTS,
    HOME_COMPONENTS,
)
from custom_components.panel_assistant.home_chooser import (
    CHOOSER_OUTCOMES,
    home_claim_command,
)

launches = st.sampled_from(sorted(HOME_COMPONENTS))
stdins = st.none() | st.integers(3, 9)
allowed_conditions = st.none() | st.sampled_from(
    ["[ -f /tmp/allow ]", "true", "false", 'hp_x=$(echo 1) && [ "$hp_x" = 1 ]']
)

SH = shutil.which("dash") or shutil.which("sh")


@given(launches, stdins, allowed_conditions)
def test_script_only_assigns_documented_outcomes(launch, stdin, allowed):
    """Every hp_chooser value the script can assign is in CHOOSER_OUTCOMES.

    Promised by the CHOOSER_OUTCOMES comment "Every word the program leaves in
    ``hp_chooser``" in home_chooser.py, and by the caller in adb_protocol that
    discards values outside it.
    """
    script = home_claim_command(launch, claim_allowed=allowed, claim_stdin=stdin)
    words = set(re.findall(r"hp_chooser=([a-z_]+)", script))
    assert words
    assert words <= set(CHOOSER_OUTCOMES)
    # The claim always can report these two, whatever the options.
    assert {"kept", "set", "other_home", "tapped", "other_app", "no_button"} <= words


@given(launches, allowed_conditions)
def test_deferred_only_when_authority_recheck_requested(launch, allowed):
    """``deferred`` is reachable only when claim_allowed supplies a recheck.

    Promised by the ``claim_allowed`` parameter ("rechecking optional automatic
    authority") and the CHOOSER_OUTCOMES note for ``deferred``.
    """
    script = home_claim_command(launch, claim_allowed=allowed)
    assert ("hp_chooser=deferred" in script) == (allowed is not None)
    if allowed is not None:
        assert f"if {allowed}; then" in script


@given(launches, allowed_conditions, st.integers(3, 9))
def test_every_package_command_keeps_the_lock_descriptor(launch, allowed, fd):
    """With claim_stdin, each ``cmd`` child gets ``<&fd``; without it none does.

    Promised by the comment in home_claim_command that explicit stdin redirection
    retains the lock in each HOME command child.
    """
    with_fd = home_claim_command(launch, claim_allowed=allowed, claim_stdin=fd)
    without = home_claim_command(launch, claim_allowed=allowed)
    assert "<&" not in without
    assert with_fd.replace(f" <&{fd}", "") == without
    for needle in ("set-home-activity", "resolve-activity", "query-activities"):
        assert re.search(rf"cmd <&{fd} package {needle}|{needle} \S+ <&{fd} ", with_fd)
    assert f"pm list packages -s <&{fd}" in with_fd
    assert f"keyevent 3 <&{fd}" in with_fd
    assert f"keyevent 4 <&{fd}" in with_fd
    assert re.search(rf"input tap [^;]*<&{fd} ", with_fd)


@settings(max_examples=20)
@given(launches, stdins, allowed_conditions)
def test_script_is_valid_posix_shell(launch, stdin, allowed):
    """The generated script parses with a POSIX shell (``sh -n``).

    Promised by its use as a panel shell command in adb_protocol, run by Android's
    mksh.
    """
    if SH is None:
        pytest.skip("no POSIX shell")
    script = home_claim_command(launch, claim_allowed=allowed, claim_stdin=stdin)
    done = subprocess.run(
        [SH, "-n", "-c", script], capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 0, done.stderr


@settings(max_examples=10)
@given(launches)
def test_home_already_dashboard_sends_nothing(launch):
    """When HOME already names the dashboard, nothing is changed.

    Promised by the CHOOSER_OUTCOMES note: ``kept`` is "HOME was already the
    dashboard; nothing was sent".
    """
    for component in EQUIVALENT_HOME_COMPONENTS[launch]:
        result, log = _run(launch, initial=component, takes=False)
        assert result == "kept"
        assert log == []


@settings(max_examples=10)
@given(launches, st.sampled_from(["com.other.launcher/.Home", "x.y/.Z"]))
def test_set_home_activity_took_or_other_launcher(launch, other):
    """A foreign HOME is replaced via set-home-activity with the dashboard component.

    Promised by the module docstring ("``cmd package set-home-activity`` is asked
    first") and the ``set``/``other_home`` outcome notes.
    """
    result, log = _run(launch, initial=other, takes=True)
    assert result == "set"
    assert log == [HOME_COMPONENTS[launch]]
    result, log = _run(launch, initial=other, takes=False)
    assert result == "other_home"
    assert log == [HOME_COMPONENTS[launch]]


@settings(max_examples=10)
@given(launches)
def test_denied_authority_sends_nothing(launch):
    """A false claim_allowed condition defers and sends no HOME change.

    Promised by the ``deferred`` outcome note ("First setup has not authorized
    ownership yet") and the claim_allowed docstring.
    """
    result, log = _run(launch, initial="com.other/.Home", takes=True, allowed="false")
    assert result == "deferred"
    assert log == []


@given(launches)
def test_unknown_launch_component_is_refused(launch):
    """A launch component with no HOME mapping raises instead of building a script."""
    with pytest.raises(KeyError):
        home_claim_command(launch + ".nope")


def _run(launch, *, initial, takes, allowed=None):
    """Run the script against a stub ``cmd`` and return (hp_chooser, set calls)."""
    script = home_claim_command(launch, claim_allowed=allowed)
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "log"
        state = Path(tmp) / "state"
        stub = (
            'cmd() { case "$2" in '
            f"set-home-activity) echo \"$3\" >> '{log}'; : > '{state}' ;; "
            "resolve-activity) "
            f"if [ -e '{state}' ] && [ {1 if takes else 0} = 1 ]; "
            f"then echo '{HOME_COMPONENTS[launch]}'; else echo '{initial}'; fi ;; "
            "esac; }; "
        )
        done = subprocess.run(
            [SH, "-c", stub + script + '; printf "%s" "$hp_chooser"'],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=tmp,
        )
        calls = log.read_text().split() if log.exists() else []
    assert done.returncode == 0, done.stderr
    return done.stdout.strip(), calls
