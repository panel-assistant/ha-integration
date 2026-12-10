"""Property tests for the pure rules in ``rest_api_fallback``.

Covers ``paired_session_required``, ``fallback_credentials``,
``current_fallback_credentials``, ``async_fallback_public_key`` (key per
authenticated binding, public half only) and ``signed_headers`` (a proof bound
to the exact challenge, method and target). Config entries and the Home
Assistant object are replaced by plain fakes.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import rest_api_fallback as fb
from custom_components.panel_assistant.const import (
    CONF_REST_API_FALLBACK,
    CONF_SESSION_WRITES,
    CONF_TRANSPORT_USER_ID,
)

ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

text = st.text(min_size=1, max_size=20)
scalars = st.integers(min_value=1, max_value=ORDER - 1).map(lambda n: f"{n:064x}")


class FakeConfigEntries:
    """Minimal registry: update replaces data in place, get looks up by id."""

    def __init__(self):
        self.entries = {}
        self.updates = 0

    def async_update_entry(self, entry, data):
        self.updates += 1
        entry.data = data

    def async_get_entry(self, entry_id):
        return self.entries.get(entry_id)


def make_hass():
    return SimpleNamespace(config_entries=FakeConfigEntries())


def make_entry(data=None, unique_id="did-1", entry_id="e1"):
    return SimpleNamespace(
        data=dict(data or {}), unique_id=unique_id, entry_id=entry_id
    )


def paired_entry(did, user_id, private):
    return make_entry(
        {
            CONF_TRANSPORT_USER_ID: user_id,
            CONF_REST_API_FALLBACK: {
                "did": did,
                "user_id": user_id,
                "private_key": private,
            },
        },
        unique_id=did,
    )


def public_of(private):
    return fb._signing_key(private).public_key()


def public_from_hex(value):
    return serialization.load_der_public_key(bytes.fromhex(value))


@given(
    entry_present=st.booleans(),
    session_writes=st.one_of(st.none(), st.booleans(), st.just(1), st.just("true")),
    has_record=st.booleans(),
)
def test_paired_session_required_rule(entry_present, session_writes, has_record):
    """Required when no entry, session_writes is exactly True, or a record exists.

    Promised by the ``paired_session_required`` docstring: native management
    is kept across disconnects once negotiated.
    """
    data = {}
    if session_writes is not None:
        data[CONF_SESSION_WRITES] = session_writes
    if has_record:
        data[CONF_REST_API_FALLBACK] = {}
    entry = make_entry(data) if entry_present else None
    expected = (not entry_present) or session_writes is True or has_record
    assert fb.paired_session_required(entry) is expected


@given(
    did=text,
    user_id=text,
    private=scalars,
    other=text,
    which=st.sampled_from(["none", "did", "user_id", "unique_id", "transport_user"]),
)
def test_fallback_credentials_require_matching_binding(
    did, user_id, private, other, which
):
    """Credentials are returned only when the record matches the entry identity.

    Promised by ``fallback_credentials``: "current panel identity ... when
    paired"; a record for another did or user is not the current binding.
    """
    entry = paired_entry(did, user_id, private)
    changed = other if other != did else other + "x"
    changed_user = other if other != user_id else other + "x"
    if which == "did":
        entry.data[CONF_REST_API_FALLBACK]["did"] = changed
    elif which == "user_id":
        entry.data[CONF_REST_API_FALLBACK]["user_id"] = changed_user
    elif which == "unique_id":
        entry.unique_id = changed
    elif which == "transport_user":
        entry.data[CONF_TRANSPORT_USER_ID] = changed_user
    result = fb.fallback_credentials(entry)
    if which == "none":
        assert result == (did, private)
    else:
        assert result is None


@given(
    private=st.one_of(
        st.text(max_size=70),
        st.integers(),
        st.none(),
        st.text(alphabet="0123456789abcdef", min_size=0, max_size=70),
        st.integers(min_value=1, max_value=63).flatmap(
            lambda n: st.text(alphabet="0123456789abcdef", min_size=n, max_size=n)
        ),
        st.text(alphabet="0123456789abcdef", min_size=65, max_size=70),
        st.text(alphabet="0123456789ABCDEF", min_size=64, max_size=64),
    )
)
def test_fallback_credentials_accept_only_lowercase_64_hex(private):
    """The private scalar must be exactly 64 lowercase hex digits.

    Promised by ``HEX_32_BYTES`` ("32 bytes") and ``fallback_credentials``.
    """
    entry = paired_entry("d", "u", private)
    result = fb.fallback_credentials(entry)
    valid = (
        isinstance(private, str)
        and len(private) == 64
        and all(c in "0123456789abcdef" for c in private)
    )
    assert (result == ("d", private)) if valid else (result is None)


@given(
    garbage=st.one_of(st.none(), st.text(), st.integers(), st.lists(st.text())),
    user_id=st.one_of(st.none(), st.integers(), st.text()),
)
def test_fallback_credentials_ignore_malformed_state(garbage, user_id):
    """Malformed records or non-text identities yield no credentials, no error.

    Promised by ``fallback_credentials`` returning ``None`` unless a paired
    record with text identities is present.
    """
    entry = make_entry({CONF_TRANSPORT_USER_ID: "u", CONF_REST_API_FALLBACK: garbage})
    assert fb.fallback_credentials(entry) is None
    record = {"did": "d", "user_id": user_id, "private_key": "a" * 64}
    entry = make_entry(
        {CONF_TRANSPORT_USER_ID: user_id, CONF_REST_API_FALLBACK: record},
        unique_id="d",
    )
    expected = ("d", "a" * 64) if isinstance(user_id, str) else None
    assert fb.fallback_credentials(entry) == expected


@given(did=text, user_id=text, private=scalars, registered=st.booleans())
def test_current_credentials_need_the_registered_entry(
    did, user_id, private, registered
):
    """Credentials come only from the very entry the registry still holds.

    Promised by ``current_fallback_credentials``: "from an entry still in the
    registry"; a removed or replaced entry yields None.
    """
    hass = make_hass()
    entry = paired_entry(did, user_id, private)
    if registered:
        hass.config_entries.entries[entry.entry_id] = entry
    expected = (did, private) if registered else None
    assert fb.current_fallback_credentials(hass, entry) == expected
    assert fb.current_fallback_credentials(hass, None) is None
    clone = paired_entry(did, user_id, private)
    assert fb.current_fallback_credentials(hass, clone) is None


@settings(max_examples=25)
@given(did=text, user_id=text)
def test_public_key_is_stable_and_never_leaks_private_half(did, user_id):
    """A binding keeps one key: the second call reuses it and writes nothing.

    Promised by ``async_fallback_public_key``: "Keep a key per authenticated
    binding and send only its public half".
    """
    hass = make_hass()
    entry = make_entry({CONF_TRANSPORT_USER_ID: user_id}, unique_id=did)
    first = fb.async_fallback_public_key(hass, entry, user_id)
    assert hass.config_entries.updates == 1
    creds = fb.fallback_credentials(entry)
    assert creds is not None and creds[0] == did
    private = creds[1]
    assert private not in first
    second = fb.async_fallback_public_key(hass, entry, user_id)
    assert second == first
    assert hass.config_entries.updates == 1
    expected = (
        public_of(private)
        .public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .hex()
    )
    assert first == expected


@settings(max_examples=25)
@given(did=text, user_id=text, new_user=text)
def test_public_key_rotates_when_the_binding_changes(did, user_id, new_user):
    """A new authenticated user gets a fresh key, recorded for that binding.

    Promised by ``async_fallback_public_key``: one key "per authenticated
    binding"; the stored record is replaced, keeping other entry data.
    """
    if new_user == user_id:
        new_user += "x"
    hass = make_hass()
    entry = make_entry({CONF_TRANSPORT_USER_ID: user_id, "keep": 1}, unique_id=did)
    first = fb.async_fallback_public_key(hass, entry, user_id)
    entry.data[CONF_TRANSPORT_USER_ID] = new_user
    second = fb.async_fallback_public_key(hass, entry, new_user)
    assert second != first
    record = entry.data[CONF_REST_API_FALLBACK]
    assert record["user_id"] == new_user and record["did"] == did
    assert entry.data["keep"] == 1
    assert fb.fallback_credentials(entry) is not None


@given(bad=st.sampled_from(["0" * 64, "f" * 64]))
def test_public_key_regenerates_from_unusable_scalar(bad):
    """A stored scalar outside the curve order is replaced, not raised on.

    Promised by ``async_fallback_public_key`` suppressing ``ValueError`` from
    reading the stored scalar and generating a new key.
    """
    hass = make_hass()
    entry = paired_entry("d", "u", bad)
    result = fb.async_fallback_public_key(hass, entry, "u")
    assert hass.config_entries.updates == 1
    new_private = entry.data[CONF_REST_API_FALLBACK]["private_key"]
    assert new_private != bad
    assert public_from_hex(result).public_numbers() == (
        public_of(new_private).public_numbers()
    )


@settings(max_examples=40)
@given(private=scalars, challenge=text, method=text, target=text)
def test_signed_headers_verify_against_the_public_key(
    private, challenge, method, target
):
    """The proof verifies under the panel's public key for exactly this operation.

    Promised by ``signed_headers``: "Sign one challenge ... for the exact
    operation"; the challenge is echoed in its header.
    """
    headers = fb.signed_headers(private, challenge, method, target)
    assert headers["X-Panel-REST-Challenge"] == challenge
    assert set(headers) == {"X-Panel-REST-Challenge", "X-Panel-REST-Proof"}
    public = public_of(private)
    proof = bytes.fromhex(headers["X-Panel-REST-Proof"])
    message = f"rest-api-v1\n{challenge}\n{method}\n{target}".encode()
    public.verify(proof, message, ec.ECDSA(hashes.SHA256()))
    for other in (
        f"rest-api-v1\n{challenge}x\n{method}\n{target}",
        f"rest-api-v1\n{challenge}\n{method}x\n{target}",
        f"rest-api-v1\n{challenge}\n{method}\n{target}x",
    ):
        with pytest.raises(InvalidSignature):
            public.verify(proof, other.encode(), ec.ECDSA(hashes.SHA256()))


@settings(max_examples=25)
@given(did=text, user_id=text, challenge=text, method=text, target=text)
def test_provisioned_key_signs_what_the_published_key_verifies(
    did, user_id, challenge, method, target
):
    """The stored scalar and the sent public key agree end to end.

    Promised by ``async_fallback_public_key`` plus ``signed_headers``: the panel
    gets the public half and checks proofs made from the entry's credentials.
    """
    hass = make_hass()
    entry = make_entry({CONF_TRANSPORT_USER_ID: user_id}, unique_id=did)
    published = public_from_hex(fb.async_fallback_public_key(hass, entry, user_id))
    _, private = fb.fallback_credentials(entry)
    headers = fb.signed_headers(private, challenge, method, target)
    message = f"rest-api-v1\n{challenge}\n{method}\n{target}".encode()
    published.verify(
        bytes.fromhex(headers["X-Panel-REST-Proof"]),
        message,
        ec.ECDSA(hashes.SHA256()),
    )
