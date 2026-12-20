"""Property tests for the pure surface of ``panel_assistant.embed``.

Covers the client address rule, the language tag filter, the session's embed
header, the page shell reader, base-element rebasing, the scripts injected into
served pages, and the address and entry checks of ``EmbedSessions.admit``.
"""

from __future__ import annotations

import json
import re
from ipaddress import IPv4Address, IPv6Address, IPv6Network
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
    _read_shell,
    _ready_script,
    _rebase,
    _valid_language,
    client_address,
)

v4 = st.integers(0, 2**32 - 1).map(IPv4Address)
v6 = st.integers(0, 2**128 - 1).map(IPv6Address)
prefixes = st.from_regex(r"/[a-z0-9/_-]{0,40}", fullmatch=True)
tokens = st.from_regex(r"[A-Za-z0-9_-]{43}", fullmatch=True)


def _request(remote):
    return SimpleNamespace(remote=remote)


@given(v4)
def test_ipv4_client_is_its_own_address(address):
    """An IPv4 remote is the client itself (client_address)."""
    assert client_address(_request(str(address))) == address


@given(v4)
def test_mapped_ipv6_is_the_ipv4_client(address):
    """A mapped IPv6 remote names the same client as its IPv4 form (client_address)."""
    mapped = IPv6Address(f"::ffff:{address}")
    assert client_address(_request(str(mapped))) == address


@given(v6.filter(lambda a: a.ipv4_mapped is None))
def test_ipv6_client_is_its_slash_64(address):
    """An IPv6 remote is the /64 network holding it, so temporary addresses agree.

    Promised by the comment on ``Client`` and ``client_address`` in embed.py.
    """
    client = client_address(_request(str(address)))
    assert isinstance(client, IPv6Network)
    assert client.prefixlen == 64
    assert address in client
    sibling = IPv6Address(int(address) ^ 1)
    assert client_address(_request(str(sibling))) == client


def _is_address(text):
    for kind in (IPv4Address, IPv6Address):
        try:
            kind(text)
        except ValueError:
            continue
        return True
    return False


@given(st.one_of(st.none(), st.text(max_size=20).filter(lambda t: not _is_address(t))))
def test_unreadable_remote_is_no_client(remote):
    """A missing, empty or non-address remote gives no client (client_address)."""
    assert client_address(_request(remote)) is None
    assert client_address(None) is None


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
        created=0.0,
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
        domain=domain, state=ConfigEntryState.LOADED if loaded else None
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


@given(v4, v4, st.booleans(), st.booleans())
def test_admit_address_rule(owner, other, served, subscribed):
    """A request from a new address is admitted only as the first request of a
    subscribed session; the frame then keeps it (admit).
    """
    session = _session(
        client=owner,
        served=served,
        connection=object() if subscribed else None,
    )
    sessions = _table(session)
    result = sessions.admit(session.token, other)
    if other == owner:
        assert result is not None
    elif served or not subscribed:
        assert result is None
        assert session.frame_client is None
    else:
        assert result is not None
        assert session.frame_client == other
        assert sessions.admit(session.token, other) is not None
    if result is not None:
        assert session.served is True


@given(v4, st.booleans(), st.booleans())
def test_admit_refuses_unknown_clients_and_tokens(address, no_session_client, unknown):
    """A missing client address or an unknown token is never admitted (admit)."""
    session = _session(client=None if no_session_client else address)
    sessions = _table(session)
    token = "z" * 43 if unknown else session.token
    assert sessions.admit(token, None) is None
    if unknown or no_session_client:
        assert sessions.admit(token, address) is None


@given(
    st.sampled_from(
        [
            {"loaded": False},
            {"domain": "other"},
            {"active": False},
            {"admin": False},
            {"user_id": "someone-else"},
        ]
    ),
    v4,
)
def test_admit_refuses_when_entry_or_user_no_longer_qualifies(kw, address):
    """A session is refused unless its entry is loaded and its user an active
    administrator (admit); a refusal does not mark it served.
    """
    session = _session(client=address)
    sessions = _table(session, **kw)
    assert sessions.admit(session.token, address) is None
    assert session.served is False
    assert _table(_session(client=address)).admit("t" * 43, address) is not None
