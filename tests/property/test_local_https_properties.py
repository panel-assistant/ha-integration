"""Property tests for the certificate rules in ``panel_assistant.local_https``.

Covers the self-signed authority issued for the opt-in TLS site and the
short-lived server certificate issued for one IP address: names, validity
windows, chain of trust, key usage, and the refusal of an unusable authority.
The clock is replaced by a plain value; the OpenSSL context is replaced by a
recorder so the issued certificate can be read back.
"""

from __future__ import annotations

import ipaddress
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import local_https as lh

SLOW = settings(max_examples=20)

clocks = st.datetimes(
    min_value=datetime(2021, 1, 1), max_value=datetime(2090, 1, 1)
).map(lambda d: d.replace(microsecond=0, tzinfo=UTC))
addresses = st.one_of(
    st.integers(0, 2**32 - 1).map(ipaddress.IPv4Address),
    st.integers(0, 2**128 - 1).map(ipaddress.IPv6Address),
)


class _Recorder:
    """Stands in for ``ssl.SSLContext`` and keeps the chain it was asked to load."""

    def __init__(self, *_args: object) -> None:
        self.minimum_version = None
        self.certificate: bytes = b""
        self.key: bytes = b""

    def load_cert_chain(self, certificate_path, key_path) -> None:
        with open(certificate_path, "rb") as handle:
            self.certificate = handle.read()
        with open(key_path, "rb") as handle:
            self.key = handle.read()


def _authority_at(now: datetime) -> dict[str, str]:
    with patch.object(lh.dt_util, "utcnow", lambda: now):
        return lh._new_authority()


def _issue_at(authority: dict[str, str], address, now: datetime):
    with (
        patch.object(lh.dt_util, "utcnow", lambda: now),
        patch.object(lh.ssl, "SSLContext", _Recorder),
    ):
        context, expires = lh._issue_server_certificate(authority, address)
    return context, expires, x509.load_pem_x509_certificate(context.certificate)


@SLOW
@given(now=clocks)
def test_authority_is_a_self_signed_ca_that_matches_its_key(now: datetime) -> None:
    """A new authority is a self-signed signing-only CA valid for its lifetime.

    Promised by ``_new_authority``: path length zero CA, key usage restricted to
    certificate signing, ten year life, and a key pair that belongs together.
    """
    authority = _authority_at(now)
    cert = x509.load_pem_x509_certificate(authority["certificate"].encode("ascii"))
    key = serialization.load_pem_private_key(authority["key"].encode("ascii"), None)
    assert cert.subject == cert.issuer
    cert.verify_directly_issued_by(cert)
    assert key.public_key() == cert.public_key()
    constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints)
    assert constraints.value.ca is True
    assert constraints.value.path_length == 0
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    assert usage.key_cert_sign and not usage.digital_signature
    assert cert.not_valid_after_utc == now + lh._CA_LIFETIME
    assert cert.not_valid_before_utc == now - lh._CLOCK_TOLERANCE


@SLOW
@given(now=clocks, address=addresses)
def test_server_certificate_is_a_leaf_for_exactly_that_address(
    now: datetime, address
) -> None:
    """The issued certificate names only the given IP, as a server-auth leaf.

    Promised by ``_issue_server_certificate``: subject alternative name holds
    the one address, the certificate is not a CA, is used for server
    authentication only, and chains to the supplied authority.
    """
    authority = _authority_at(now)
    issuer = x509.load_pem_x509_certificate(authority["certificate"].encode("ascii"))
    _context, _expires, leaf = _issue_at(authority, address, now)
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    assert san.value.get_values_for_type(x509.IPAddress) == [address]
    assert len(list(san.value)) == 1
    assert (
        leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    )
    eku = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(eku) == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert leaf.issuer == issuer.subject
    leaf.verify_directly_issued_by(issuer)


@SLOW
@given(
    now=clocks,
    address=addresses,
    age=st.integers(0, 3649 * 86400).map(lambda s: timedelta(seconds=s)),
)
def test_leaf_never_outlives_authority_and_reports_its_expiry(
    now: datetime, address, age: timedelta
) -> None:
    """The returned expiry is the leaf's end, capped at the authority's end.

    Promised by ``_issue_server_certificate``: ``expires`` is the smaller of the
    leaf lifetime and the issuer's own expiry, and the certificate carries it.
    """
    authority = _authority_at(now)
    issuer = x509.load_pem_x509_certificate(authority["certificate"].encode("ascii"))
    later = now + age
    _context, expires, leaf = _issue_at(authority, address, later)
    assert expires == min(later + lh._LEAF_LIFETIME, issuer.not_valid_after_utc)
    assert leaf.not_valid_after_utc == expires
    assert leaf.not_valid_after_utc <= issuer.not_valid_after_utc
    assert leaf.not_valid_before_utc == later - lh._CLOCK_TOLERANCE


@SLOW
@given(
    now=clocks,
    address=addresses,
    past=st.timedeltas(min_value=timedelta(0), max_value=timedelta(days=4000)),
)
def test_expired_authority_is_refused(now: datetime, address, past: timedelta) -> None:
    """An authority at or past its expiry issues nothing.

    Promised by ``_issue_server_certificate``: raises ``ValueError`` for an
    invalid authority, and expiry counts as invalid.
    """
    authority = _authority_at(now)
    end = now + lh._CA_LIFETIME
    with pytest.raises(ValueError, match="authority"):
        _issue_at(authority, address, end + past)


@SLOW
@given(now=clocks, address=addresses)
def test_authority_with_foreign_key_is_refused(now: datetime, address) -> None:
    """A certificate paired with another authority's key is not accepted.

    Promised by ``_issue_server_certificate``: the key must match the issuer.
    """
    first = _authority_at(now)
    second = _authority_at(now)
    mixed = {"certificate": first["certificate"], "key": second["key"]}
    with pytest.raises(ValueError, match="authority"):
        _issue_at(mixed, address, now)


@SLOW
@given(now=clocks, address=addresses)
def test_recorded_leaf_key_matches_certificate(now: datetime, address) -> None:
    """The key handed to OpenSSL is the one the certificate was issued for."""
    authority = _authority_at(now)
    context, _expires, leaf = _issue_at(authority, address, now)
    key = serialization.load_pem_private_key(context.key, None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    assert key.public_key() == leaf.public_key()
    assert context.minimum_version == lh.ssl.TLSVersion.TLSv1_2
