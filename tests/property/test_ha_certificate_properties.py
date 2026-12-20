"""Property tests for the pure certificate rules in ``panel_assistant.ha_certificate``.

Covers PEM block extraction and re-wrapping, bundle assembly (distinct,
first-seen order, size limit), subject-alternative-name host matching and the
session gate for handing a panel the certificate.
"""

from __future__ import annotations

import base64
import datetime
import ipaddress
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant.ha_certificate import (
    _BEGIN,
    _END,
    MAX_BUNDLE_BYTES,
    _pem_blocks,
    bundle,
    certificate_names,
    takes_certificates,
)
from custom_components.panel_assistant.transport_protocol import (
    FEATURE_HA_TRUSTED_CERTIFICATES,
)
from custom_components.panel_assistant.transport_sessions import (
    CAPABILITY_MANAGEMENT,
)

_KEY = ec.generate_private_key(ec.SECP256R1())
_NOW = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)


def _cert(sans: list[x509.GeneralName], cn: str = "ignored.example") -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(_KEY.public_key())
        .serial_number(1)
        .not_valid_before(_NOW)
        .not_valid_after(_NOW + datetime.timedelta(days=30))
    )
    if sans:
        builder = builder.add_extension(x509.SubjectAlternativeName(sans), False)
    cert = builder.sign(_KEY, hashes.SHA256())
    return cert.public_bytes(serialization.Encoding.PEM).decode()


label = st.from_regex(r"[a-z][a-z0-9]{0,8}", fullmatch=True)
domain = st.lists(label, min_size=2, max_size=4).map(".".join)
ips = st.one_of(
    st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address),
    st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address),
)

body = st.one_of(
    st.binary(min_size=1, max_size=20), st.binary(min_size=60, max_size=300)
).map(lambda b: base64.b64encode(b).decode())


def _wrap(b64: str, width: int, sep: str) -> str:
    lines = [b64[i : i + width] for i in range(0, len(b64), width)]
    return f"{_BEGIN}{sep}" + sep.join(lines) + f"{sep}{_END}"


wrapped = st.builds(
    lambda b, w, s: (b, _wrap(b, w, s)),
    body,
    st.integers(1, 200),
    st.sampled_from(["\n", "\r\n", " \n"]),
)
noise = st.text(alphabet="abc \n#:-", max_size=30)
pem_blocks = body.map(lambda b: _pem_blocks(_wrap(b, 64, "\n"))[0])


@given(st.lists(wrapped, max_size=5), noise)
def test_pem_blocks_rewrap_each_certificate_at_64_columns(items, junk):
    """Each certificate block is found in surrounding text and re-wrapped at 64 columns.

    Promised by ``_pem_blocks`` ("re-wrapped at 64 columns").
    """
    text = junk + junk.join(pem for _, pem in items) + junk
    blocks = _pem_blocks(text)
    assert len(blocks) == len(items)
    for block, (b64, _) in zip(blocks, items, strict=True):
        lines = block.split("\n")
        assert lines[0] == _BEGIN
        assert lines[-1] == _END
        assert all(len(line) <= 64 for line in lines[1:-1])
        assert all(len(line) == 64 for line in lines[1:-2])
        assert "".join(lines[1:-1]) == b64


@given(body, st.integers(1, 200))
def test_pem_blocks_are_idempotent(b64, width):
    """Re-extracting from already-extracted blocks changes nothing.

    Promised by ``_pem_blocks``: output blocks are canonical, and ``bundle``
    output is read back through the same function.
    """
    first = _pem_blocks(_wrap(b64, width, "\n"))
    assert _pem_blocks("\n".join(first)) == first


@given(body, noise)
def test_pem_blocks_never_return_a_private_key(b64, junk):
    """A private key in the same text is never returned.

    Promised by ``_pem_blocks`` ("never a key").
    """
    label = "PRIVATE" + " KEY"  # split so a credential scanner does not match a fake
    key = f"-----BEGIN {label}-----\n{b64}\n-----END {label}-----"
    cert = _wrap(b64, 64, "\n")
    for text in (key + junk + cert, cert + junk + key, key):
        for block in _pem_blocks(text):
            assert "PRIVATE" not in block
            assert block.startswith(_BEGIN)
    assert _pem_blocks(key) == []


@given(st.lists(st.lists(pem_blocks, max_size=4), max_size=4))
def test_bundle_is_distinct_in_first_seen_order(groups):
    """The bundle holds each block once, in first-seen order, or is None when empty.

    Promised by ``bundle`` ("distinct certificates in first-seen order, or None").
    """
    expected = list(dict.fromkeys(b for g in groups for b in g))
    result = bundle(*groups)
    if not expected:
        assert result is None
        return
    assert result is not None
    assert result.endswith("\n")
    assert _pem_blocks(result) == expected


@given(st.lists(pem_blocks, min_size=1, max_size=3), st.integers(0, 40))
def test_bundle_refuses_only_oversize_text(blocks, repeat):
    """A bundle over the size limit is None; one within it is returned whole.

    Promised by ``MAX_BUNDLE_BYTES`` and ``bundle`` (a chain over 16 KB is not one).
    """
    more = [
        _wrap(base64.b64encode(bytes([i % 256]) * 90).decode(), 64, "\n")
        for i in range(repeat * 10)
    ]
    all_blocks = list(dict.fromkeys(blocks + [b for m in more for b in _pem_blocks(m)]))
    size = len(("\n".join(all_blocks) + "\n").encode())
    result = bundle(blocks, all_blocks)
    if size <= MAX_BUNDLE_BYTES:
        assert result is not None
        assert len(result.encode()) <= MAX_BUNDLE_BYTES
    else:
        assert result is None


@settings(max_examples=25)
@given(ips, ips, domain)
def test_certificate_names_ip_matches_ip_entry_exactly(wanted, other, dns):
    """An IP host matches only an identical IP entry, never a DNS entry.

    Promised by ``certificate_names`` ("an IP address matches an IP entry exactly").
    """
    pem = _cert([x509.IPAddress(wanted), x509.DNSName(dns)])
    assert certificate_names(pem, str(wanted))
    assert certificate_names(pem, wanted.exploded)
    if other != wanted:
        assert not certificate_names(pem, str(other))
    only_dns = _cert([x509.DNSName(dns)])
    assert not certificate_names(only_dns, str(wanted))


@settings(max_examples=25)
@given(domain, label, st.booleans(), st.booleans())
def test_certificate_names_dns_exact_and_case_insensitive(name, other, upper, dot):
    """A DNS name matches its entry regardless of case or a trailing dot.

    Promised by ``certificate_names`` ("a name matches a DNS entry").
    """
    pem = _cert([x509.DNSName(name)])
    host = name.upper() if upper else name
    host = host + "." if dot else host
    assert certificate_names(pem, host)
    assert not certificate_names(pem, other + "." + name)


@settings(max_examples=25)
@given(domain, label, label)
def test_certificate_names_wildcard_covers_exactly_one_label(base, one, two):
    """A wildcard covers exactly one leftmost label, not zero and not two.

    Promised by ``certificate_names`` ("a wildcard standing for one leftmost label").
    """
    pem = _cert([x509.DNSName("*." + base)])
    assert certificate_names(pem, f"{one}.{base}")
    assert not certificate_names(pem, base)
    assert not certificate_names(pem, f"{two}.{one}.{base}")


@settings(max_examples=25)
@given(domain, domain)
def test_certificate_names_ignore_common_name_and_missing_san(cn, host):
    """The common name never counts, and a certificate without a SAN covers nothing.

    Promised by ``certificate_names`` ("The common name is never consulted").
    """
    assert not certificate_names(_cert([], cn=cn), cn)
    assert not certificate_names(
        _cert([x509.DNSName("zz-other.invalid")], cn=host), host
    )


@given(st.text(max_size=200))
def test_certificate_names_garbage_is_a_refusal_not_an_error(text):
    """Text that is not a certificate yields False rather than raising.

    Promised by ``certificate_names`` returning bool for any ``pem`` string.
    """
    assert certificate_names(text, "192.168.1.5") is False


@given(
    st.sets(st.sampled_from(["a", "b", FEATURE_HA_TRUSTED_CERTIFICATES])),
    st.sets(st.sampled_from(["x", CAPABILITY_MANAGEMENT])),
)
def test_takes_certificates_needs_feature_and_management(features, capabilities):
    """A session takes certificates only with the feature and management.

    Promised by ``takes_certificates`` ("Whether a session can be handed it").
    """
    assert takes_certificates(None) is False
    session = SimpleNamespace(features=features, capabilities=capabilities)
    assert takes_certificates(session) == (
        FEATURE_HA_TRUSTED_CERTIFICATES in features
        and CAPABILITY_MANAGEMENT in capabilities
    )
