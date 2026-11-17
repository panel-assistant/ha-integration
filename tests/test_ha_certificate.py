"""What Panel Assistant hands a panel for a Home Assistant on its own certificate."""

from pathlib import Path

from custom_components.panel_assistant import ha_certificate

FIXTURES = Path(__file__).parent / "fixtures" / "ha_certificate"


def _pem(name: str) -> str:
    return (FIXTURES / f"{name}.pem").read_text()


def test_only_certificates_leave_home_assistant() -> None:
    key_block = (
        "-----BEGIN PRIVATE" + " KEY-----\nAAAA\n-----END PRIVATE" + " KEY-----\n"
    )
    blocks = ha_certificate._pem_blocks(key_block + _pem("leaf1") + _pem("ca"))
    assert len(blocks) == 2
    assert all("PRIVATE" not in block for block in blocks)


def test_bundle_keeps_each_certificate_once_in_order() -> None:
    served = ha_certificate._pem_blocks(_pem("leaf1"))
    configured = ha_certificate._pem_blocks(_pem("leaf1") + _pem("ca"))
    text = ha_certificate.bundle(served, configured)
    assert text is not None
    assert text.count("BEGIN CERTIFICATE") == 2
    assert text.index(served[0]) < text.index(configured[1])


def test_reflowed_pem_is_the_same_certificate() -> None:
    one_line = "".join(_pem("selfA").split("\n")[1:-2])
    reflowed = f"-----BEGIN CERTIFICATE-----\n{one_line}\n-----END CERTIFICATE-----"
    assert ha_certificate._pem_blocks(reflowed) == ha_certificate._pem_blocks(
        _pem("selfA")
    )


def test_nothing_or_too_much_is_no_bundle() -> None:
    assert ha_certificate.bundle([], []) is None
    huge = [ha_certificate._pem_blocks(_pem("selfA"))[0] + "\n" * 17000]
    assert ha_certificate.bundle(huge) is None
