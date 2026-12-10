"""Property tests for the pure rules in ``adb_credentials``.

Covers the Android public-key encoding (``_encode_android_public_key``), the
generation id (``_credential_generation_id``), validation of the persisted
credential (``_parse_stored_credential``), the Store document parser
(``_parse_store_document``), the pre-save round trip
(``_validated_credential_for_save``), the exact-file reader
(``_read_durable_credential``) and ``_store_presence``.
"""

from __future__ import annotations

import base64
import json
import os
import struct
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import adb_credentials as ac

# Two real keys, made once: RSA generation is too slow to repeat per example.
KEY_A = ac._generate_credential()
KEY_B = ac._generate_credential()


def wrap(data, **overrides):
    """Build a Store document around ``data`` with optional field overrides."""
    document = {
        "version": 1,
        "minor_version": 1,
        "key": ac._STORE_KEY,
        "data": data,
    }
    document.update(overrides)
    return document


def body_of(document) -> bytes:
    return json.dumps(document, indent=2).encode()


GOOD_DATA = ac._serialize_credential(KEY_A)
GOOD_BODY = body_of(wrap(GOOD_DATA))

odd_moduli = st.integers(min_value=(1 << 2047) + 1, max_value=(1 << 2048) - 1).filter(
    lambda n: n % 2 == 1
)
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=12), children, max_size=4)
    ),
    max_leaves=8,
)


@settings(max_examples=30)
@given(n=odd_moduli, e=st.sampled_from([3, 17, 65537]))
def test_public_key_encoding_follows_android_layout(n, e):
    """The ADB public key packs word count, -1/n mod 2^32, n, R^2 mod n and e.

    Promised by ``_encode_android_public_key`` (Android's ADB representation).
    """
    encoded = ac._encode_android_public_key(ac.rsa.RSAPublicNumbers(e=e, n=n))
    key, separator, comment = encoded.partition(" ")
    assert separator + comment == ac._PUBLIC_KEY_COMMENT
    raw = base64.b64decode(key, validate=True)
    assert len(raw) == struct.calcsize(ac._PUBLIC_KEY_STRUCT)
    words, n0inv, n_bytes, rr_bytes, exponent = struct.unpack(
        ac._PUBLIC_KEY_STRUCT, raw
    )
    assert words == 64
    assert (n0inv * n) % (1 << 32) == (1 << 32) - 1
    assert int.from_bytes(n_bytes, "little") == n
    assert int.from_bytes(rr_bytes, "little") == pow(2, 4096, n)
    assert exponent == e


@given(
    raw=st.binary(min_size=1, max_size=300),
    comment_a=st.text(alphabet="abc @-", max_size=20),
    comment_b=st.text(alphabet="xyz @-", max_size=20),
)
def test_generation_id_binds_only_the_key_bytes(raw, comment_a, comment_b):
    """The generation id is a SHA-256 hex of the key bytes, whatever the comment.

    Promised by ``_credential_generation_id``: hash only the canonical bytes.
    """
    encoded = base64.b64encode(raw).decode("ascii")
    first = ac._credential_generation_id(f"{encoded} {comment_a}")
    second = ac._credential_generation_id(f"{encoded} {comment_b}")
    assert first == second
    assert len(first) == 64
    assert set(first) <= set("0123456789abcdef")


@given(a=st.binary(min_size=1, max_size=64), b=st.binary(min_size=1, max_size=64))
def test_generation_id_distinguishes_keys(a, b):
    """Different public-key bytes give different generation ids."""
    ida = ac._credential_generation_id(base64.b64encode(a).decode() + " c")
    idb = ac._credential_generation_id(base64.b64encode(b).decode() + " c")
    assert (ida == idb) == (a == b)


@pytest.mark.parametrize("key", [KEY_A, KEY_B])
def test_generated_credential_survives_save_round_trip(key):
    """A valid credential is accepted for save and parses back to itself.

    Promised by ``_validated_credential_for_save`` ("strictly round-trip").
    """
    document = ac._validated_credential_for_save(key)
    assert ac._parse_stored_credential(document) == key
    assert document == ac._serialize_credential(key)


@given(
    private=st.sampled_from([KEY_A.private_key, KEY_B.private_key]),
    public=st.sampled_from([KEY_A.public_key, KEY_B.public_key]),
)
def test_save_refuses_mismatched_key_pair(private, public):
    """A private key paired with another key's public half is never saved.

    Promised by ``_parse_stored_credential`` (public must be the private key's
    encoding) and enforced before writing by ``_validated_credential_for_save``.
    """
    candidate = ac._StoredCredential(private_key=private, public_key=public)
    matched = (private, public) in {
        (KEY_A.private_key, KEY_A.public_key),
        (KEY_B.private_key, KEY_B.public_key),
    }
    if matched:
        assert ac._validated_credential_for_save(candidate) == (
            ac._serialize_credential(candidate)
        )
    else:
        with pytest.raises(ac.AdbCredentialError):
            ac._validated_credential_for_save(candidate)


@given(data=json_values)
def test_parse_stored_credential_only_raises_credential_error(data):
    """Arbitrary persisted data is refused with AdbCredentialError, nothing else.

    Promised by ``_parse_stored_credential`` ("validate ... before using").
    """
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_stored_credential(data)


@given(
    private=st.text(max_size=60),
    public=st.text(max_size=60),
    format_=st.one_of(st.just(ac._FORMAT), st.text(max_size=20)),
)
def test_parse_stored_credential_refuses_garbage_strings(private, public, format_):
    """Well-shaped records with junk key text are refused, never crash.

    Promised by ``_parse_stored_credential``: only AdbCredentialError escapes.
    """
    data = {
        "format": format_,
        "private_key_pkcs8_pem": private,
        "public_key_adb": public,
    }
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_stored_credential(data)


@given(
    drop=st.sampled_from(sorted(GOOD_DATA)),
    extra=st.text(min_size=1, max_size=8).filter(lambda s: s not in GOOD_DATA),
    add=st.booleans(),
)
def test_parse_stored_credential_requires_exact_keys(drop, extra, add):
    """A record with a missing or additional field is refused.

    Promised by ``_parse_stored_credential`` (exact key set).
    """
    data = dict(GOOD_DATA)
    if add:
        data[extra] = "x"
    else:
        del data[drop]
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_stored_credential(data)


@given(comment=st.text(max_size=30).filter(lambda s: f" {s}" != ac._PUBLIC_KEY_COMMENT))
def test_parse_stored_credential_refuses_altered_comment(comment):
    """The public key must carry exactly the integration's comment.

    Promised by ``_parse_stored_credential``.
    """
    key = KEY_A.public_key.partition(" ")[0] + " " + comment
    data = dict(GOOD_DATA, public_key_adb=key)
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_stored_credential(data)


@given(blob=st.binary(max_size=200))
def test_store_document_arbitrary_bytes_only_credential_error(blob):
    """Arbitrary bytes never escape _parse_store_document as another exception.

    Promised by ``_parse_store_document`` (all decode failures map to
    AdbCredentialError).
    """
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_store_document(blob)


def test_store_document_accepts_the_serialised_credential():
    """The canonical Store body parses back to the credential."""
    assert ac._parse_store_document(GOOD_BODY) == KEY_A


@given(
    field=st.sampled_from(["version", "minor_version", "key"]),
    value=json_values,
)
def test_store_document_refuses_wrong_envelope(field, value):
    """Version, minor version and key must match exactly (bool is not an int).

    Promised by ``_parse_store_document``.
    """
    good = {"version": 1, "minor_version": 1, "key": ac._STORE_KEY}
    if value == good[field] and type(value) is type(good[field]):
        return
    document = wrap(GOOD_DATA, **{field: value})
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_store_document(body_of(document))


@given(field=st.sampled_from(["version", "minor_version", "key", "data"]))
def test_store_document_refuses_duplicate_keys(field):
    """A duplicate JSON key is refused rather than last-one-wins.

    Promised by ``_parse_store_document`` (unique_json_object hook).
    """
    text = GOOD_BODY.decode()
    needle = f'"{field}":'
    duplicated = text.replace(needle, f'{needle} null, "{field}":', 1)
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_store_document(duplicated.encode())


def write_store(directory, body, mode=0o600):
    path = Path(directory, "store")
    path.write_bytes(body)
    os.chmod(path, mode)
    return str(path)


@given(mode=st.integers(0, 0o777).filter(lambda m: m != 0o600))
def test_reader_refuses_any_mode_but_0600(mode):
    """Only a file with permissions exactly 0600 is read.

    Promised by ``_read_durable_credential`` (exact Store file checks).
    """
    with tempfile.TemporaryDirectory() as directory:
        path = write_store(directory, GOOD_BODY, mode)
        with pytest.raises(ac.AdbCredentialError):
            ac._read_durable_credential(path)


def test_reader_round_trips_a_valid_store_file():
    """A 0600 file holding the canonical body reads back as the credential."""
    with tempfile.TemporaryDirectory() as directory:
        path = write_store(directory, GOOD_BODY)
        assert ac._read_durable_credential(path) == KEY_A


@settings(max_examples=20)
@given(
    extra=st.one_of(
        st.integers(0, 40000),
        st.integers(-3, 3).map(lambda d: 16 * 1024 - len(GOOD_BODY) + d),
    ).filter(lambda n: n >= 0)
)
def test_reader_enforces_the_size_bound(extra):
    """A valid body padded beyond 16 KiB is refused; within it, accepted.

    Promised by ``_read_durable_credential`` (_MAX_STORE_BYTES bound).
    """
    body = GOOD_BODY + b" " * extra
    with tempfile.TemporaryDirectory() as directory:
        path = write_store(directory, body)
        if len(body) <= ac._MAX_STORE_BYTES:
            assert ac._read_durable_credential(path) == KEY_A
        else:
            with pytest.raises(ac.AdbCredentialError):
                ac._read_durable_credential(path)


def test_reader_missing_file_is_the_missing_subclass_only():
    """Only an absent file raises AdbCredentialMissingError; empty or a link do not.

    Promised by the AdbCredentialMissingError docstring.
    """
    with tempfile.TemporaryDirectory() as directory:
        with pytest.raises(ac.AdbCredentialMissingError):
            ac._read_durable_credential(str(Path(directory, "absent")))
        empty = write_store(directory, b"")
        with pytest.raises(ac.AdbCredentialError) as empty_err:
            ac._read_durable_credential(empty)
        assert not isinstance(empty_err.value, ac.AdbCredentialMissingError)
        link = Path(directory, "link")
        link.symlink_to(Path(directory, "store"))
        with pytest.raises(ac.AdbCredentialError) as link_err:
            ac._read_durable_credential(str(link))
        assert not isinstance(link_err.value, ac.AdbCredentialMissingError)


@given(
    name=st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True),
    others=st.lists(
        st.from_regex(r"[a-z]{1,6}(\.[a-z0-9]{1,5}){0,2}", fullmatch=True),
        max_size=5,
        unique=True,
    ),
    suffix=st.from_regex(r"[0-9a-z]{0,8}", fullmatch=True),
    create=st.booleans(),
    corrupt=st.booleans(),
)
def test_store_presence_reports_exact_file_and_corrupt_siblings(
    name, others, suffix, create, corrupt
):
    """Presence is the exact store file; corruption is a ``<name>.corrupt.*`` sibling.

    Promised by ``_store_presence`` ("exact-store and prior-corruption presence").
    """
    with tempfile.TemporaryDirectory() as directory:
        for other in others:
            if other != name and not other.startswith(f"{name}.corrupt."):
                Path(directory, other).touch()
        if create:
            Path(directory, name).touch()
        if corrupt:
            Path(directory, f"{name}.corrupt.{suffix}").touch()
        assert ac._store_presence(str(Path(directory, name))) == (create, corrupt)


def test_store_presence_missing_directory_is_absent_and_clean():
    """A missing parent directory reads as not present and not corrupt."""
    with tempfile.TemporaryDirectory() as directory:
        assert ac._store_presence(str(Path(directory, "nope", "store"))) == (
            False,
            False,
        )


@given(format_=st.text(max_size=24).filter(lambda s: s != ac._FORMAT))
def test_parse_stored_credential_requires_the_format_tag(format_):
    """A valid key pair under any other format tag is refused.

    Promised by ``_parse_stored_credential`` (only the v1 format is accepted).
    """
    with pytest.raises(ac.AdbCredentialError):
        ac._parse_stored_credential(dict(GOOD_DATA, format=format_))


def test_reader_refuses_a_hard_linked_store():
    """A store file with a second hard link is refused.

    Promised by ``_read_durable_credential`` (exact single-link regular file).
    """
    with tempfile.TemporaryDirectory() as directory:
        path = write_store(directory, GOOD_BODY)
        os.link(path, str(Path(directory, "other")))
        with pytest.raises(ac.AdbCredentialError):
            ac._read_durable_credential(path)
