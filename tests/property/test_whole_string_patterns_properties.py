"""Id and value patterns match the whole string: a trailing newline is refused.

In Python ``$`` also matches before a final newline, so ``re.match(r"^a$", "a\\n")``
succeeds. Each pattern below validates one value (an id, a tag, a digest, a token)
and ends with ``\\Z`` instead. The patterns are collected from the package itself,
so a new one that ends with ``$`` fails here.

Modules whose patterns read lines of command output or logs, build shell text,
or follow another language's rules are not value validators and are left out.
"""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

PACKAGE = Path(__file__).parents[2] / "custom_components" / "panel_assistant"

# Patterns here read lines or follow non-Python rules; a value never reaches them.
NOT_VALUE_VALIDATORS = frozenset(
    {
        "entity_filter_analyzer",  # auto-entities selector semantics
        "entity_filter_consumption",  # searches the end of display text
        "entity_filter_streamline",  # YAML implicit resolvers
        "panel_logs",  # logcat lines
        "previous_home",  # an ERE for the panel's grep
        "repairs_restart",  # MULTILINE over a source file
        "vendor_provisioning",  # shell text
        "vendor_recovery",  # logcat lines and shell text
    }
)


def _end_anchored(source: str) -> bool:
    return source.startswith("^") and (
        source.endswith(r"\Z") or (source.endswith("$") and not source.endswith(r"\$"))
    )


def _collect() -> list[tuple[str, re.Pattern[str]]]:
    found: dict[str, re.Pattern[str]] = {}
    seen: set[str] = set()
    for path in sorted(PACKAGE.glob("*.py")):
        module = path.stem
        if module in NOT_VALUE_VALIDATORS:
            continue
        loaded = importlib.import_module(f"custom_components.panel_assistant.{module}")
        # Compiled module constants, f-strings included.
        for name, value in vars(loaded).items():
            if (
                isinstance(value, re.Pattern)
                and isinstance(value.pattern, str)
                and not value.flags & re.MULTILINE
                and _end_anchored(value.pattern)
                and value.pattern not in seen
            ):
                seen.add(value.pattern)
                found[f"{module}.{name}"] = value
        # Literals handed to re or vol.Match inline, and named string patterns.
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else None
            if called not in {"Match", "compile", "match", "fullmatch", "search"}:
                continue
            arg = node.args[0]
            source = None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                source = arg.value
            elif isinstance(arg, ast.Name) and isinstance(
                getattr(loaded, arg.id, None), str
            ):
                source = getattr(loaded, arg.id)
            if (
                source is not None
                and source not in seen
                and _end_anchored(source)
                and not node.keywords
                and (len(node.args) == 1 or called == "Match")
            ):
                seen.add(source)
                found[f"{module}:{node.lineno}"] = re.compile(source)
    return sorted(found.items())


PATTERNS = _collect()


def test_the_collection_finds_the_patterns_named_in_the_report():
    """The scan can see the patterns the newline bug was found in."""
    from custom_components.panel_assistant import (
        status,
        system_settings,
        transport_protocol,
        voice,
        wake_words,
    )

    collected = {id(pattern) for _, pattern in PATTERNS}
    for pattern in (
        wake_words.WAKE_WORD_ID,
        system_settings._LANGUAGE,
        transport_protocol._CHANNEL_PATTERN,
        status._MAC_PATTERN,
    ):
        assert id(pattern) in collected, pattern
    # Inline and string patterns, compared by source: equal ones are run once.
    sources = {pattern.pattern for _, pattern in PATTERNS}
    assert voice.STREAM_ID_PATTERN in sources
    assert r"^[a-z0-9_-]{1,256}\Z" in sources  # entity_filter_admin dashboard


@pytest.mark.parametrize(("name", "pattern"), PATTERNS, ids=[n for n, _ in PATTERNS])
@settings(max_examples=25, suppress_health_check=[HealthCheck.too_slow])
@given(data=st.data())
def test_an_accepted_value_with_a_trailing_newline_is_refused(name, pattern, data):
    """Whatever the pattern accepts, it refuses with a newline after it."""
    value = data.draw(st.from_regex(pattern, fullmatch=True), label=name)
    assert pattern.match(value) is not None
    assert pattern.match(value + "\n") is None, f"{name} accepts {value!r} + newline"
