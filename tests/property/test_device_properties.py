"""Property tests for the pure device-card projection in ``panel_assistant.device``.

Covers ``sidebar_url``, ``version_with_build``, the firmware line chosen by
``panel_device_info`` and the card's name, link, hardware and
leave-out-what-is-unstated rules, plus ``panel_reported_name``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.panel_assistant.const import DOMAIN
from custom_components.panel_assistant.device import (
    panel_device_info as _panel_device_info,
)
from custom_components.panel_assistant.device import (
    panel_reported_name,
    version_with_build,
)
from custom_components.panel_assistant.panel_names import sidebar_url
from tests.device_info_helpers import device_info_fields


def panel_device_info(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """The device info's set fields, read alike on every supported Core."""
    return device_info_fields(_panel_device_info(*args, **kwargs))


seg = st.text("abcdefghijklmnopqrstuvwxyz0123456789-_", min_size=1, max_size=20)
text = st.text(min_size=1, max_size=20).filter(lambda s: s.strip() == s and s)
opt_text = st.one_of(st.none(), st.just(""), text)
builds = st.integers(0, 10**6)


def health(version="1.0", panel_id="pid", version_code=None):
    return SimpleNamespace(
        version=version, panel_id=panel_id, version_code=version_code
    )


def snapshot(h=None, device=None, hardware=None):
    status = SimpleNamespace(
        panel_assistant_device=device, panel_assistant_hardware=hardware
    )
    return SimpleNamespace(health=h, status=status)


device_st = st.one_of(
    st.none(),
    st.builds(
        SimpleNamespace,
        name=opt_text,
        manufacturer=opt_text,
        model=opt_text,
        area=opt_text,
    ),
)
hardware_st = st.one_of(
    st.none(),
    st.fixed_dictionaries(
        {},
        optional={
            "firmware": opt_text,
            "android_release": opt_text,
            "serial_number": st.one_of(opt_text, st.integers(1, 10**6)),
            "model_variant": opt_text,
            "network_macs": st.lists(text, max_size=4),
        },
    ),
)
health_st = st.one_of(
    st.none(),
    st.builds(
        health,
        version=text,
        panel_id=text,
        version_code=st.one_of(st.none(), builds),
    ),
)
build_st = st.one_of(st.none(), st.tuples(text, builds))


@given(seg, seg, seg)
def test_sidebar_url_is_entry_page_anchor_path(entry_id, page, anchor):
    """The sidebar path is /panel-assistant/<entry>, then page, then anchor.

    Promised by ``sidebar_url`` ("the sidebar path that opens a panel, optionally at
    one of its pages") and the callers that append "/" to it.
    """
    assert sidebar_url(entry_id) == f"/panel-assistant/{entry_id}"
    assert sidebar_url(entry_id, page) == f"/panel-assistant/{entry_id}/{page}"
    assert sidebar_url(entry_id, page, anchor) == (
        f"/panel-assistant/{entry_id}/{page}/{anchor}"
    )


@given(text, builds)
def test_version_with_build_shows_both_exactly(version, build):
    """The version and the build number both appear, verbatim, in one string.

    Promised by ``version_with_build`` ("the exact version and build number").
    """
    out = version_with_build(version, build)
    assert out.startswith(version)
    assert str(build) in out[len(version) :]
    assert out == f"{version} ({build})"


@given(seg, build_st, health_st, st.one_of(st.none(), text))
def test_sw_version_precedence(entry_id, app_build, h, fallback):
    """The session's own version and build lead; else the health line's; else absent.

    Promised by the ``panel_device_info`` docstring ("the session's own version and
    build fill the firmware line whether or not the address answers") and
    ``_software_version``.
    """
    info = panel_device_info(entry_id, snapshot(h) if h else None, fallback, app_build)
    if app_build is not None:
        assert info["sw_version"] == version_with_build(*app_build)
    elif h is None:
        assert "sw_version" not in info
    elif h.version_code is not None:
        assert info["sw_version"] == version_with_build(h.version, h.version_code)
    else:
        assert info["sw_version"] == h.version


@given(seg, health_st, device_st, hardware_st, opt_text, build_st, opt_text)
def test_card_identity_name_and_link(
    entry_id, h, device, hardware, fallback, app_build, panel_url
):
    """Identifiers are the entry's own; name and link follow the stated precedence.

    Promised by the comments above ``panel_device_info`` (identifier is the entry's
    own) and its docstring (name fallbacks and the ``panel_url`` link).
    """
    snap = snapshot(h, device, hardware) if (h or device or hardware) else None
    info = panel_device_info(entry_id, snap, fallback or None, app_build, panel_url)
    assert info["identifiers"] == {(DOMAIN, entry_id)}
    if device is not None and device.name:
        assert info["name"] == device.name
    elif snap is not None and h is not None:
        assert info["name"] == h.panel_id
    else:
        assert info["name"] == (fallback or None)
    if panel_url:
        assert info["configuration_url"] == panel_url
    else:
        assert info["configuration_url"] == f"homeassistant:/{sidebar_url(entry_id)}"


@given(seg, health_st, device_st, hardware_st)
def test_unstated_facts_are_left_out_not_cleared(entry_id, h, device, hardware):
    """A fact nobody has stated is absent from the card, never an empty value.

    Promised by the ``panel_device_info`` docstring ("left out rather than cleared").
    """
    snap = snapshot(h, device, hardware)
    info = panel_device_info(entry_id, snap)
    for key in ("manufacturer", "model", "suggested_area"):
        if key in info:
            assert info[key]
    for key in ("hw_version", "serial_number", "model_id"):
        if key in info:
            assert info[key]
    if device is None or not device.manufacturer:
        assert "manufacturer" not in info
    if device is None or not device.model:
        assert "model" not in info
    if device is None or not device.area:
        assert "suggested_area" not in info
    hw = hardware or {}
    if not hw.get("serial_number"):
        assert "serial_number" not in info
    if not hw.get("model_variant"):
        assert "model_id" not in info
    if not isinstance(hw.get("network_macs"), list):
        assert "connections" not in info


@example("e", {"firmware": "fw", "android_release": "9"})
@given(seg, hardware_st)
def test_hardware_line_leads_with_firmware_then_android(entry_id, hardware):
    """The hardware line is firmware first, then 'Android <release>', when stated.

    Promised by the comment in ``panel_device_info`` ("The vendor firmware leads").
    """
    info = panel_device_info(entry_id, snapshot(health(), None, hardware))
    hw = hardware or {}
    release = hw.get("android_release")
    expected = [hw.get("firmware"), f"Android {release}" if release else None]
    expected = [p for p in expected if p]
    if expected:
        assert info["hw_version"] == " · ".join(expected)
    else:
        assert "hw_version" not in info


@given(seg, st.lists(text, max_size=5))
def test_connections_are_the_reported_macs(entry_id, macs):
    """Every reported MAC becomes one network-MAC connection and nothing else does.

    Promised by the comments above ``panel_device_info`` (MAC connections are the
    panel's hardware addresses).
    """
    info = panel_device_info(entry_id, snapshot(health(), None, {"network_macs": macs}))
    got = info.get("connections", set())
    assert {mac for _kind, mac in got} == set(macs)
    assert len({kind for kind, _mac in got}) <= 1


@given(health_st, device_st)
def test_reported_name_agrees_with_card_name(h, device):
    """``panel_reported_name`` is the card's name exactly when the panel reports one.

    Promised by the two functions sharing the panel's friendly name
    (``panel_reported_name`` docstring and ``panel_device_info``).
    """
    snap = snapshot(h, device)
    reported = panel_reported_name(snap)
    assert reported == (device.name if device is not None and device.name else None)
    if reported is not None:
        assert panel_device_info("e", snap)["name"] == reported
    assert panel_reported_name(None) is None
