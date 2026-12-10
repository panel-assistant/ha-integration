"""Property tests for ``panel_assistant.store_prerelease``.

Covers how the pre-release switch is located across the two stores
(marketplace first, then hacs), the state reported for it, the navigation URL
and the fallbacks when no switch exists. The Home Assistant registries are
replaced by small plain fakes.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.store_prerelease import store_prerelease

STORE_DOMAINS = ("marketplace", "hacs")
REPO_ID = "1354504334"
QUERY = "owner=panel-assistant&repository=ha-integration&category=integration"
STATES = ("on", "off", "unavailable", "unknown", "", "weird")


class FakeRegistry:
    def __init__(self, entries):
        self.entries = entries

    def async_get_entity_id(self, domain, platform, unique_id):
        entry = self.entries.get(platform)
        if domain != "switch" or unique_id != REPO_ID or entry is None:
            return None
        return entry.entity_id

    def async_get(self, entity_id):
        for entry in self.entries.values():
            if entry.entity_id == entity_id and not entry.dangling:
                return entry
        return None


def make_hass(entries, states, config_entries):
    return SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: (
                SimpleNamespace(state=states[eid]) if eid in states else None
            )
        ),
        config_entries=SimpleNamespace(
            async_entries=lambda domain: ["x"] if domain in config_entries else []
        ),
    )


def run(entries, states=None, config_entries=()):
    hass = make_hass(entries, states or {}, set(config_entries))
    with patch(
        "custom_components.panel_assistant.store_prerelease.er.async_get",
        return_value=FakeRegistry(entries),
    ):
        return store_prerelease(hass)


@st.composite
def entry_for(draw, store):
    return SimpleNamespace(
        entity_id=f"switch.{store}_pre",
        disabled_by=draw(st.sampled_from([None, "integration", "user"])),
        device_id=draw(
            st.one_of(st.none(), st.just(""), st.text(min_size=1, max_size=8))
        ),
        dangling=draw(st.booleans()),
    )


@st.composite
def scenario(draw):
    entries = {}
    states = {}
    for store in STORE_DOMAINS:
        if draw(st.booleans()):
            entries[store] = draw(entry_for(store))
            if draw(st.booleans()):
                states[entries[store].entity_id] = draw(st.sampled_from(STATES))
    config_entries = draw(st.sets(st.sampled_from(STORE_DOMAINS)))
    return entries, states, config_entries


def usable(entries):
    return {s: e for s, e in entries.items() if not e.dangling}


@given(scenario())
def test_result_shape_and_state_vocabulary(case):
    """The result always has the four documented keys, the state is one of
    on/off/unknown/disabled and the store is a known store or None
    (store_prerelease.StorePrerelease, store_prerelease)."""
    entries, states, config_entries = case
    result = run(entries, states, config_entries)
    assert set(result) == {"store", "entity_id", "state", "url"}
    assert result["state"] in {"on", "off", "unknown", "disabled"}
    assert result["store"] in (*STORE_DOMAINS, None)
    assert result["url"].startswith(("/", "https://"))


@given(scenario())
def test_marketplace_is_preferred_over_hacs(case):
    """A usable registered switch in the first store of STORE_DOMAINS wins, and
    the entity returned is the one registered there (store_prerelease)."""
    entries, states, config_entries = case
    found = usable(entries)
    result = run(entries, states, config_entries)
    if found:
        first = next(s for s in STORE_DOMAINS if s in found)
        assert result["store"] == first
        assert result["entity_id"] == found[first].entity_id
    else:
        assert result["entity_id"] is None


@given(scenario())
def test_disabled_switch_never_reports_a_live_state(case):
    """A disabled switch ignores whatever Home Assistant has stored for it, so
    its state is never on or off ('even when it is renamed or disabled' in
    store_prerelease)."""
    entries, states, config_entries = case
    found = usable(entries)
    result = run(entries, states, config_entries)
    if result["entity_id"] is not None and found[result["store"]].disabled_by:
        assert result["state"] in {"unknown", "disabled"}


@given(scenario())
def test_state_comes_from_enabled_switch_only_when_on_or_off(case):
    """An enabled switch reports its stored state when that is on or off and
    unknown otherwise (store_prerelease)."""
    entries, states, config_entries = case
    found = usable(entries)
    result = run(entries, states, config_entries)
    if result["entity_id"] is not None and found[result["store"]].disabled_by is None:
        stored = states.get(result["entity_id"])
        assert result["state"] == (stored if stored in ("on", "off") else "unknown")


@given(scenario())
def test_disabled_state_only_for_hacs_with_device(case):
    """The 'disabled' state is reserved for a disabled hacs switch that has a
    device, where the page has no persistent control (comment in
    store_prerelease)."""
    entries, states, config_entries = case
    found = usable(entries)
    result = run(entries, states, config_entries)
    if result["state"] == "disabled":
        entry = found[result["store"]]
        assert result["store"] == "hacs"
        assert entry.disabled_by is not None and entry.device_id
    elif result["entity_id"] is not None:
        entry = found[result["store"]]
        assert not (
            result["store"] == "hacs"
            and entry.disabled_by is not None
            and entry.device_id
        )


@given(scenario())
def test_url_targets_device_page_or_store_repository(case):
    """The URL is the device page when the switch has a device and is usable
    (enabled, or a hacs switch), and the store's repository page otherwise
    (store_prerelease)."""
    entries, states, config_entries = case
    found = usable(entries)
    result = run(entries, states, config_entries)
    if result["entity_id"] is None:
        return
    entry = found[result["store"]]
    repo = f"/{result['store']}/repository?{QUERY}"
    if entry.device_id and (entry.disabled_by is None or result["store"] == "hacs"):
        assert result["url"] == f"/config/devices/device/{entry.device_id}"
    else:
        assert result["url"] == repo


@given(scenario())
def test_fallbacks_without_a_registered_switch(case):
    """With no usable switch, a store with a config entry is pointed to
    (marketplace first), and with none the external redirect is used; the
    state is unknown and no entity is named (store_prerelease)."""
    entries, states, config_entries = case
    if usable(entries):
        return
    result = run(entries, states, config_entries)
    assert result["entity_id"] is None
    assert result["state"] == "unknown"
    present = [s for s in STORE_DOMAINS if s in config_entries]
    if present:
        assert result["store"] == present[0]
        assert result["url"] == f"/{present[0]}/repository?{QUERY}"
    else:
        assert result["store"] is None
        assert result["url"].startswith("https://my.home-assistant.io/redirect/")
        assert result["url"].endswith(f"?{QUERY}")
