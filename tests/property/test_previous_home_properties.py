"""Property tests for the HOME custody shell programs in ``previous_home``.

The module builds POSIX shell programs that an installer runs on the panel. The
properties run those programs with ``sh`` against a temporary record file, with
the Android ``cmd``, ``am`` and ``dumpsys`` tools replaced by shell functions.
They cover what snapshot records, that an existing record is never overwritten,
what transfer hands to the receiver and when it keeps the record for a retry, and
that discard removes only an owned record.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.previous_home import (
    _COMPONENT,
    discard_previous_home,
    snapshot_previous_home,
    transfer_previous_home,
)

pytestmark = pytest.mark.skipif(
    os.geteuid() != 0, reason="needs root to own records as the panel does"
)

_COMPONENT_RE = re.compile(_COMPONENT)
_REFUSED_PREFIXES = (
    "android/",
    "com.android.settings/",
    "io.panelassistant.android/",
    "io.github.maxlyth.hapaneld/",
)

_pkg = st.from_regex(r"[A-Za-z][A-Za-z0-9_.]{0,12}", fullmatch=True)
_cls = st.from_regex(r"[A-Za-z.][A-Za-z0-9_.$]{0,12}", fullmatch=True)
components = st.builds("{}/{}".format, _pkg, _cls).filter(
    lambda c: not c.startswith(_REFUSED_PREFIXES)
)
# One line of printable ASCII: what the HOME query's final line can look like.
home_lines = st.one_of(
    components,
    st.builds(
        "{}/{}".format, st.sampled_from(_REFUSED_PREFIXES).map(lambda p: p[:-1]), _cls
    ),
    st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=40),
)
modes = st.sampled_from([0o600, 0o644, 0o666, 0o400, 0o700])

_FAKES = (
    'cmd() { if [ "$1 $2" = "package query-receivers" ]; then '
    'printf "%s\\n" "$HP_QUERY"; return 0; fi; printf "%s\\n" "$HP_HOME"; }; '
    'dumpsys() { printf "%s\\n" "Package [io.panelassistant.android]"; }; '
    'am() { printf "%s\\n" "$*" >> "$HP_LOG"; '
    'echo "Broadcast completed: result=$HP_RESULT"; }; '
)


def _run(
    program: str,
    tmp: str,
    *,
    home: str = "",
    result: int = 1,
    query: str = "unexpected",
) -> int:
    env = {
        "PATH": os.environ["PATH"],
        "LC_ALL": "C",
        "HP_HOME": home,
        "HP_QUERY": query,
        "HP_RESULT": str(result),
        "HP_LOG": str(Path(tmp) / "log"),
    }
    return subprocess.run(
        ["sh", "-c", _FAKES + program], env=env, capture_output=True, check=False
    ).returncode


def _record(tmp: str) -> tuple[str, str]:
    apk = str(Path(tmp) / "job.apk")
    return apk, apk + ".previous-home"


def _put(path: str, content: str, mode: int = 0o600) -> None:
    Path(path).write_bytes(content.encode())
    os.chmod(path, mode)


def _broadcasts(tmp: str) -> list[str]:
    log = Path(tmp) / "log"
    return log.read_text().splitlines() if log.exists() else []


@settings(max_examples=40)
@given(home=home_lines)
def test_snapshot_records_only_a_component_that_can_be_handed_back(
    home: str,
) -> None:
    """snapshot_previous_home stores the HOME component, or ``none`` when the
    component is the resolver, settings, or this app, or is not a component name."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        assert _run(snapshot_previous_home(apk), tmp, home=home) == 0
        keep = home.startswith(_REFUSED_PREFIXES) is False and bool(
            _COMPONENT_RE.fullmatch(home)
        )
        assert Path(path).read_text() == (home if keep else "none") + "\n"
        assert oct(os.stat(path).st_mode & 0o777) == oct(0o600)


@settings(max_examples=40)
@given(
    content=st.one_of(
        st.text(alphabet="abc/. \n", max_size=700),
        st.integers(505, 520).map(lambda n: "a" * n),
    ),
    mode=modes,
    home=home_lines,
)
def test_snapshot_never_overwrites_an_existing_record(
    content: str, mode: int, home: str
) -> None:
    """snapshot_previous_home ("never overwrite one on retry") leaves an existing
    record's bytes unchanged; it succeeds only when the record is owned, mode 600
    and at most 512 bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, content, mode)
        status = _run(snapshot_previous_home(apk), tmp, home=home)
        assert Path(path).read_bytes() == content.encode()
        assert (status == 0) == (mode == 0o600 and len(content.encode()) <= 512)


@settings(max_examples=40)
@given(component=components, result=st.sampled_from([0, 1]))
def test_transfer_hands_over_the_recorded_component_and_keeps_it_on_failure(
    component: str, result: int
) -> None:
    """transfer_previous_home sends exactly the recorded component to the receiver;
    the record is removed only after the receiver reports success, otherwise it
    is kept and the program fails so a retry can resend it."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, component + "\n")
        status = _run(transfer_previous_home(apk), tmp, result=result)
        sent = _broadcasts(tmp)
        assert len(sent) == 1
        assert sent[0].endswith(f"--es previous_home_component {component}")
        assert (status == 0) == (result == 1)
        assert Path(path).exists() == (result == 0)


@settings(max_examples=30)
@given(result=st.sampled_from([0, 1]))
def test_transfer_of_none_sends_no_component(result: int) -> None:
    """transfer_previous_home passes no component when the record says ``none``."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, "none\n")
        status = _run(transfer_previous_home(apk), tmp, result=result)
        sent = _broadcasts(tmp)
        assert len(sent) == 1
        assert "previous_home_component" not in sent[0]
        assert (status == 0) == (result == 1)


@settings(max_examples=40)
@given(
    junk=st.text(
        alphabet=st.characters(min_codepoint=33, max_codepoint=126), max_size=30
    ).filter(lambda s: s != "none" and not _COMPONENT_RE.fullmatch(s))
)
def test_transfer_refuses_a_record_that_is_not_a_component(junk: str) -> None:
    """transfer_previous_home fails closed on record content that is neither
    ``none`` nor a component name: nothing is broadcast and the record stays."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, junk + "\n")
        assert _run(transfer_previous_home(apk), tmp) == 1
        assert _broadcasts(tmp) == []
        assert Path(path).read_text() == junk + "\n"


@settings(max_examples=30)
@given(component=components, mode=modes)
def test_transfer_refuses_a_record_with_unsafe_mode(component: str, mode: int) -> None:
    """transfer_previous_home trusts only an owned mode-600 record: any other mode
    fails without a broadcast and keeps the file."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, component + "\n", mode)
        status = _run(transfer_previous_home(apk), tmp)
        assert (status == 0) == (mode == 0o600)
        assert (_broadcasts(tmp) != []) == (mode == 0o600)
        assert Path(path).exists() == (mode != 0o600)


@settings(max_examples=30)
@given(component=components)
def test_transfer_accepts_a_proven_absent_receiver_only_on_exact_answer(
    component: str,
) -> None:
    """receiver_absence_check, used by transfer_previous_home, admits an old app
    only when the query answer is exactly ``No receivers found``."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        _put(path, component + "\n")
        assert _run(transfer_previous_home(apk), tmp, result=0, query="Error") == 1
        assert Path(path).exists()
        assert (
            _run(
                transfer_previous_home(apk),
                tmp,
                result=0,
                query="No receivers found",
            )
            == 0
        )
        assert not Path(path).exists()


@settings(max_examples=30)
@given(
    content=st.text(alphabet="abc/.\n", max_size=700),
    mode=modes,
    kind=st.sampled_from(["absent", "file", "symlink"]),
)
def test_discard_removes_only_an_owned_record(
    content: str, mode: int, kind: str
) -> None:
    """discard_previous_home succeeds when there is no record, removes an owned
    mode-600 record of at most 512 bytes, and otherwise fails and leaves the
    record (or the symlink's target) untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        apk, path = _record(tmp)
        target = str(Path(tmp) / "target")
        if kind == "file":
            _put(path, content, mode)
        elif kind == "symlink":
            _put(target, content)
            os.symlink(target, path)
        status = _run(discard_previous_home(apk), tmp)
        if kind == "absent":
            assert status == 0
        elif kind == "file":
            ok = mode == 0o600 and len(content.encode()) <= 512
            assert (status == 0) == ok
            assert os.path.lexists(path) != ok
        else:
            assert status == 1
            assert os.path.islink(path)
            assert Path(target).read_text() == content
