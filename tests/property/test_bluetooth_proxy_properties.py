"""Property tests for the pure surface of ``bluetooth_proxy``.

Covers ``derived_source`` (stable locally administered MAC), ``hello_grant``
(which source a hello offers back), ``source_owner`` (config-entry ownership
with plain fake objects) and ``switch_on`` / ``switch_off``.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import bluetooth_proxy as bp

HIDDEN = "02:00:00:00:00:00"
MAC = st.binary(min_size=6, max_size=6).map(lambda b: ":".join(f"{x:02X}" for x in b))
DIDS = st.text(max_size=40)
ENTRY_IDS = st.text(alphabet="abcdef0123456789", min_size=1, max_size=8)


def _hass(entries=()):
    return SimpleNamespace(
        data={},
        config=SimpleNamespace(components=set()),
        config_entries=SimpleNamespace(async_entries=lambda domain: list(entries)),
    )


def _bt_entry(source, owner_entry_id, entry_id="x1"):
    return SimpleNamespace(
        unique_id=source,
        entry_id=entry_id,
        data={bp._CONF_SOURCE_CONFIG_ENTRY_ID: owner_entry_id},
        disabled_by=None,
    )


@given(DIDS)
def test_derived_source_is_a_stable_locally_administered_unicast_mac(did):
    """derived_source promises a stable, locally administered source (docstring)."""
    source = bp.derived_source(did)
    assert re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", source)
    first = int(source[:2], 16)
    assert first & 0x02  # locally administered
    assert not first & 0x01  # unicast
    assert source == bp.derived_source(did)


@given(ENTRY_IDS, st.none() | st.fixed_dictionaries({}, optional={"source": MAC}), DIDS)
def test_hello_grant_without_conflict_prefers_offer_then_derived(entry_id, offer, did):
    """hello_grant grants the offered source, else the derived one; no offer, none."""
    result = bp.hello_grant(_hass(), entry_id, offer, did)
    if offer is None:
        assert result is None
        return
    wanted = offer.get("source")
    expected = wanted if wanted not in (None, HIDDEN) else bp.derived_source(did)
    assert result == {"version": bp.BLUETOOTH_VERSION, "source": expected}


@given(ENTRY_IDS, ENTRY_IDS, MAC, DIDS)
def test_hello_grant_never_shadows_another_entrys_source(entry_id, other, offered, did):
    """An offered address another entry owns is not granted (hello_grant docstring)."""
    if other == entry_id:
        return
    hass = _hass([_bt_entry(offered, other)])
    result = bp.hello_grant(hass, entry_id, {"source": offered}, did)
    derived = bp.derived_source(did)
    if offered == derived:
        assert result is None
    else:
        assert result == {"version": bp.BLUETOOTH_VERSION, "source": derived}


@given(ENTRY_IDS, MAC)
def test_hello_grant_never_grants_the_hidden_address(entry_id, did_mac):
    """The hidden adapter address is never real, so it is never granted."""
    result = bp.hello_grant(_hass(), entry_id, {"source": HIDDEN}, did_mac)
    assert result is not None
    assert result["source"] != HIDDEN


@given(ENTRY_IDS, ENTRY_IDS, MAC)
def test_source_owner_ignores_own_entry_and_names_others(entry_id, other, source):
    """A Bluetooth config entry blocks a source only for other entries."""
    own = _hass([_bt_entry(source, entry_id)])
    assert bp.source_owner(own, entry_id, source) is None
    if other != entry_id:
        foreign = _hass([_bt_entry(source, other, entry_id="zz9")])
        assert "zz9" in bp.source_owner(foreign, entry_id, source)


_VALUES = st.sampled_from([True, False, 1, 0, None, "true", "on"])
_STATES = st.sampled_from(["known", "unknown", "unavailable"])


@given(st.none() | st.builds(SimpleNamespace, state=_STATES, value=_VALUES))
def test_switch_on_and_off_are_exact_and_exclusive(observation):
    """switch_on/off report only a known boolean observation, never both."""
    session = SimpleNamespace(
        observations={} if observation is None else {bp.CHANNEL: observation}
    )
    on, off = bp.switch_on(session), bp.switch_off(session)
    assert not (on and off)
    known = observation is not None and observation.state == "known"
    assert on == (known and observation.value is True)
    assert off == (known and observation.value is False)
