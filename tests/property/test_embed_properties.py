"""Property tests for the pure surface of ``panel_assistant.embed``.

Covers the language tag filter, the session's embed header, the page shell
reader, base-element rebasing, the scripts and styles put into served pages, and
the entry and user checks of ``EmbedSessions.admit``.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntryState
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.embed import (
    BASE_ELEMENT,
    BASE_WINDOW,
    EMBED_PREFIX,
    PAGES,
    EmbedSession,
    EmbedSessions,
    _move_script,
    _page_body,
    _read_shell,
    _ready_script,
    _rebase,
    _valid_language,
)

prefixes = st.from_regex(r"/[a-z0-9/_-]{0,40}", fullmatch=True)
tokens = st.from_regex(r"[A-Za-z0-9_-]{43}", fullmatch=True)


@given(st.text(max_size=60))
def test_language_is_returned_whole_or_refused(value):
    """A language is returned whole only when it fits the grammar (_valid_language)."""
    result = _valid_language(value)
    if result is not None:
        assert result == value
        assert len(value) <= 35
        assert re.fullmatch(r"[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*", value)


@given(
    st.from_regex(r"[A-Za-z]{1,8}(-[A-Za-z0-9]{1,8}){0,3}", fullmatch=True).filter(
        lambda s: len(s) <= 35
    )
)
def test_well_formed_language_is_accepted(value):
    """A well-formed tag of at most 35 characters is accepted (_valid_language)."""
    assert _valid_language(value) == value


@given(
    st.from_regex(r"[A-Za-z]{1,8}(-[A-Za-z0-9]{1,8}){4,8}", fullmatch=True).filter(
        lambda s: len(s) > 35
    )
)
def test_overlong_language_is_refused(value):
    """A tag longer than 35 characters is refused though its characters fit."""
    assert _valid_language(value) is None


@given(
    st.text(max_size=60).filter(lambda s: "\n" in s or ";" in s or "," in s or " " in s)
)
def test_language_cannot_inject_header_separators(value):
    """A language that could split the embed header is refused (_valid_language)."""
    assert _valid_language(value) is None


def _session(**over) -> EmbedSession:
    fields = dict(
        token="t" * 43,
        entry_id="e",
        user_id="u",
        refresh_token_id="r",
        language=None,
        theme="dark",
        hidden_tabs=("api", "profiles", "logs"),
    )
    fields.update(over)
    return EmbedSession(**fields)


@given(
    tokens,
    st.one_of(st.none(), st.from_regex(r"[a-z]{2}(-[A-Z]{2})?", fullmatch=True)),
    st.sampled_from(["dark", "light"]),
    st.lists(st.sampled_from(["api", "profiles", "logs", "setup"]), unique=True),
)
def test_embed_header_round_trips(token, language, theme, hidden):
    """The embed header carries version, language, theme and hidden tabs."""
    session = _session(
        token=token, language=language, theme=theme, hidden_tabs=tuple(hidden)
    )
    parts = dict(p.split("=", 1) for p in session.embed_header.split(";"))
    assert parts["v"] == "1"
    assert parts.get("lang") == language
    assert parts["theme"] == theme
    assert parts["hide"] == ",".join(hidden)
    assert session.url == f"{EMBED_PREFIX}/{token}/"


names = st.sampled_from(["nav", "active", "x", "tab"])
class_attr = st.lists(names, max_size=3).map(" ".join)


@given(st.text(alphabet="abcdef0123456789", min_size=1, max_size=12), st.booleans())
def test_shell_build_comes_from_body(build, with_build):
    """The shell's build is the body's data-build, or None (_PageShell)."""
    attr = f' data-build="{build}"' if with_build else ""
    shell = _read_shell(f"<html><body{attr}></body></html>".encode())
    assert shell.build == (build if with_build else None)


@given(st.integers(0, 4), st.booleans(), st.booleans())
def test_active_tab_only_counts_inside_nav(depth, inside, active):
    """An active link marks the tab only inside the nav div (_PageShell)."""
    link = f'<a class="{"active" if active else "tab"}" href="x">t</a>'
    nested_open = "<div>" * depth
    nested_close = "</div>" * depth
    nav = f'<div class="nav">{nested_open}{link if inside else ""}{nested_close}</div>'
    outside = "" if inside else link
    shell = _read_shell(f"<body>{nav}{outside}</body>".encode())
    assert shell.has_nav is True
    assert shell.active_tab is (inside and active)


@given(st.binary(max_size=200))
def test_read_shell_accepts_any_bytes(page):
    """A page of any bytes is read without raising (_read_shell)."""
    _read_shell(page)


@given(st.binary(max_size=300).filter(lambda b: BASE_ELEMENT not in b), prefixes)
def test_rebase_without_base_is_identity(page, prefix):
    """A page with no base element is returned unchanged (_rebase)."""
    assert _rebase(page, prefix) == page


@given(
    st.binary(max_size=300).filter(lambda b: BASE_ELEMENT not in b),
    st.binary(max_size=300).filter(lambda b: BASE_ELEMENT not in b),
    prefixes,
)
def test_rebase_replaces_only_the_base(head, tail, prefix):
    """The base element in the window is replaced and the rest kept (_rebase)."""
    page = head + BASE_ELEMENT + tail
    out = _rebase(page, prefix)
    assert out == head + f'<base href="{prefix}/">'.encode() + tail


@given(st.binary(min_size=1, max_size=100), prefixes)
def test_rebase_ignores_a_base_past_the_window(filler, prefix):
    """A base element beyond the scanned window is left alone (_rebase)."""
    pad = (filler * (BASE_WINDOW // len(filler) + 2))[:BASE_WINDOW]
    pad = pad.replace(b"<", b"x")
    page = pad + BASE_ELEMENT
    assert _rebase(page, prefix) == page


@given(st.one_of(st.none(), st.sampled_from(sorted(set(PAGES.values())))))
def test_ready_script_carries_its_page(page):
    """The ready script posts a message naming its page, if any (_ready_script)."""
    script = _ready_script(page).decode()
    match = re.search(r"postMessage\((\{.*?\}),\"\*\"\)", script)
    message = json.loads(match.group(1))
    assert message["type"] == "panel-assistant-ready"
    assert message.get("page") == page


@given(prefixes)
def test_move_script_embeds_prefix_and_pages_as_json(prefix):
    """The move script lists exactly the served pages and the prefix (_move_script)."""
    script = _move_script(prefix).decode()
    assert json.dumps(prefix) + '+"/"' in script
    assert json.dumps(list(PAGES), separators=(",", ":")) in script
    assert script.count("<script>") == 1
    assert script.count("</script>") == 1


# --- EmbedSessions.admit -------------------------------------------------


def _hass(*, loaded=True, domain=DOMAIN, active=True, admin=True, user_id="u"):
    entry = SimpleNamespace(
        domain=domain,
        state=ConfigEntryState.LOADED if loaded else None,
        title="Kitchen",
    )
    user = SimpleNamespace(id=user_id, is_active=active, is_admin=admin)
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda _id: entry),
        auth=SimpleNamespace(
            async_get_refresh_token=lambda _id: SimpleNamespace(user=user)
        ),
    )


def _table(session, **hass_kw):
    sessions = EmbedSessions(_hass(**hass_kw))
    sessions._by_token[session.token] = session
    return sessions


@given(
    st.sampled_from(
        [
            {},
            {"loaded": False},
            {"domain": "other"},
            {"active": False},
            {"admin": False},
            {"user_id": "someone-else"},
        ]
    ),
    st.booleans(),
)
def test_admit_needs_the_token_a_loaded_entry_and_an_active_administrator(kw, known):
    """Nothing else is asked, and every request is checked anew (admit)."""
    session = _session()
    sessions = _table(session, **kw)
    token = session.token if known else "z" * 43
    assert (sessions.admit(token) is not None) is (known and not kw)


breakers = st.lists(
    st.sampled_from(
        [
            "</script>",
            "</SCRIPT ",
            "<!--",
            "-->",
            "<script>",
            "</style>",
            "</Style ",
            "<",
            *"a \n/'\\",
        ]
    ),
    max_size=12,
).map("".join)


@given(breakers, breakers)
def test_a_page_ends_its_scripts_and_styles_where_it_says(script, style):
    """No text of a file can close its element or hide what follows (_page_body)."""
    page = (
        b'<html><link rel="stylesheet" href="s.css"><body>'
        b'<script src="s.js"></script><p id="after"></p></body></html>'
    )
    files = {"s.css": style.encode(), "s.js": script.encode()}
    body = _page_body(page, _read_shell(page), files, "/x", None)
    assert body is not None
    html = body.decode()
    styled = html.partition("<style>")[2].partition("</style>")
    assert styled[0].replace("\\3C ", "<") == style.replace("\\3C ", "<")
    assert styled[2].startswith("<body><script>")
    scripted = styled[2].removeprefix("<body><script>").partition("</script>")
    assert scripted[0].replace("\\x3C", "<") == script.replace("\\x3C", "<")
    assert "<!--" not in scripted[0]
    assert scripted[2].startswith('<p id="after"></p></body></html>')
