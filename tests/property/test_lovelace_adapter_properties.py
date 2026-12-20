"""Property tests for ``panel_assistant.lovelace_adapter``.

Covers the owned-snapshot behaviour of ``LoadedDashboard``, the dashboard
listing order and naming, the load refusals and non-mutation guarantees, and
the frontend registry snapshot, using plain fake Home Assistant objects.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.components.lovelace.const import LOVELACE_DATA, ConfigNotFound
from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant.lovelace_adapter import (
    AnalysisUnavailable,
    LoadedDashboard,
    async_list_dashboards,
    async_load_dashboard,
    dashboard_registry,
)

text = st.text(
    alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]), max_size=12
)
scalars = st.one_of(
    st.none(), st.booleans(), st.integers(-1000, 1000), st.floats(allow_nan=False), text
)
values = st.recursive(
    scalars,
    lambda inner: st.one_of(
        st.lists(inner, max_size=3), st.dictionaries(text, inner, max_size=3)
    ),
    max_leaves=10,
)
configs = st.dictionaries(text, values, max_size=4)
views = st.lists(st.dictionaries(text, values, max_size=3), max_size=3)
dash_configs = st.builds(
    lambda rest, v: {**rest, "views": v},
    st.dictionaries(text, values, max_size=3),
    views,
)
names = st.text(alphabet="abcdefABCDEF_-", min_size=1, max_size=6)


class Loader:
    def __init__(self, config=None, meta=None, mode="storage", missing=False):
        self._cfg = config
        self.config = meta
        self.mode = mode
        self.missing = missing
        self.force_seen = None

    async def async_load(self, force):
        self.force_seen = force
        if self.missing:
            raise ConfigNotFound
        return self._cfg


class Hass:
    def __init__(self, dashboards, panels=None):
        self.data = {LOVELACE_DATA: SimpleNamespace(dashboards=dashboards)}
        if panels is not None:
            self.data[DATA_PANELS] = panels

    async def async_add_executor_job(self, func, *args):
        return func(*args)


@given(configs)
def test_loaded_dashboard_owns_independent_snapshots(config):
    """LoadedDashboard docstring; mutation of input or of a returned copy never leaks
    (lovelace_adapter).
    """
    original = copy.deepcopy(config)
    loaded = LoadedDashboard("d", config)
    config["injected"] = 1
    first = loaded.config
    assert first == original
    first["other"] = 2
    assert loaded.config == original
    assert loaded.config is not loaded.config


def test_loaded_dashboard_keeps_none_config():
    """LoadedDashboard.config returns a copy of an absent config as None
    (lovelace_adapter).
    """
    assert LoadedDashboard(None, None).config is None


@given(
    st.lists(
        st.tuples(
            st.one_of(names, st.just("lovelace")),
            st.one_of(st.none(), st.sampled_from(["", "Alpha", "alpha", "Beta"])),
        ),
        unique_by=lambda t: t[0],
        max_size=6,
    ),
    st.booleans(),
)
def test_list_dashboards_sorted_and_named(entries, with_default):
    """async_list_dashboards sorts by casefolded title then dashboard and maps None to
    lovelace (lovelace_adapter).
    """
    dashboards = {
        name: Loader(meta={"title": title} if title is not None else None)
        for name, title in entries
    }
    if with_default:
        dashboards[None] = Loader(meta={"title": "Home"})
    rows = asyncio.run(async_list_dashboards(Hass(dashboards)))
    keys = [(r["title"].casefold(), r["dashboard"]) for r in rows]
    assert keys == sorted(keys)
    assert all(r["title"] for r in rows)
    ids = [r["dashboard"] for r in rows]
    assert len(ids) == len(set(ids))
    if with_default and "lovelace" not in dashboards:
        assert "lovelace" in ids
    if with_default and "lovelace" in dashboards:
        assert ids.count("lovelace") == 1
    untitled = [n for n, t in entries if not t]
    for row in rows:
        if row["dashboard"] in untitled:
            assert row["title"] == row["dashboard"]


@given(dash_configs, st.booleans())
def test_load_dashboard_returns_equal_copy_without_touching_source(config, force):
    """async_load_dashboard builds an owned snapshot; Core's cached config is never
    mutated (lovelace_adapter).
    """
    cached = copy.deepcopy(config)
    loader = Loader(config=cached)
    hass = Hass({None: loader})
    loaded = asyncio.run(
        async_load_dashboard(hass, None, force=force, include_streamline=False)
    )
    assert cached == config
    assert loaded.config == config
    assert loaded.dashboard is None
    assert loaded.streamline is None
    assert loader.force_seen is force


@given(dash_configs, st.sampled_from([None, "lovelace"]), st.booleans())
def test_load_dashboard_resolves_default_name(config, requested, has_lovelace):
    """async_load_dashboard resolves None or 'lovelace' to whichever default key is
    registered (lovelace_adapter).
    """
    dashboards = {("lovelace" if has_lovelace else None): Loader(config=config)}
    loaded = asyncio.run(
        async_load_dashboard(Hass(dashboards), requested, include_streamline=False)
    )
    assert loaded.dashboard == ("lovelace" if has_lovelace else None)
    assert loaded.config == config


@given(names)
def test_load_dashboard_missing_config_yields_none(name):
    """async_load_dashboard turns ConfigNotFound into an empty LoadedDashboard
    (lovelace_adapter).
    """
    hass = Hass({name: Loader(missing=True)})
    loaded = asyncio.run(async_load_dashboard(hass, name))
    assert (loaded.dashboard, loaded.config, loaded.source) == (name, None, None)


@given(
    st.lists(st.dictionaries(text, values, max_size=2), max_size=3),
    st.one_of(st.integers(), text, st.none(), st.lists(st.integers(), min_size=1)),
    st.data(),
)
def test_load_dashboard_refuses_malformed_views(good, bad_item, data):
    """async_load_dashboard refuses views that are not a list of mappings
    (lovelace_adapter).
    """
    pos = data.draw(st.integers(0, len(good)))
    broken = [*good[:pos], bad_item, *good[pos:]]
    for bad in (broken, bad_item, {}, ""):
        hass = Hass({None: Loader(config={"views": bad})})
        with pytest.raises(AnalysisUnavailable):
            asyncio.run(async_load_dashboard(hass, None))


@given(names)
def test_load_dashboard_unknown_name_is_unavailable(name):
    """async_load_dashboard wraps any unexpected failure, such as an unknown key, as
    AnalysisUnavailable (lovelace_adapter).
    """
    with pytest.raises(AnalysisUnavailable):
        asyncio.run(async_load_dashboard(Hass({}), name))


@given(
    st.dictionaries(
        st.one_of(names, st.just("lovelace"), st.just(None)),
        st.tuples(
            st.one_of(st.none(), st.just({}), st.just({"id": "x1", "title": "T"})),
            st.sampled_from(["storage", "yaml"]),
        ),
        max_size=5,
    ),
    st.lists(st.one_of(names, st.just("home"), st.just("lovelace")), max_size=8),
)
def test_dashboard_registry_only_dashboards_and_home(loaders, panels):
    """dashboard_registry keeps only dashboard pages (plus home) from the frontend
    panels, naming each by its metadata id and title or else its key
    (lovelace_adapter).
    """
    dashboards = {k: Loader(meta=m, mode=mode) for k, (m, mode) in loaders.items()}
    registry = dashboard_registry(Hass(dashboards, {p: object() for p in panels}))
    for p in set(panels):
        loader = dashboards.get(p)
        if loader is None and p == "lovelace":
            loader = dashboards.get(None)
        if loader is None and p != "home":
            assert p not in registry
            continue
        meta = (loader.config if loader else None) or {}
        assert registry[p] == {
            "identity": meta.get("id", p),
            "mode": loader.mode if loader else "builtin",
            "title": meta.get("title", p),
        }
    assert set(registry) <= set(panels)


@given(dash_configs)
def test_load_dashboard_snapshot_survives_core_mutation_while_encoding(config):
    """async_load_dashboard captures an owned snapshot before yielding, so a Core
    mutation of its cached config during the executor hop does not alter the result
    (lovelace_adapter).
    """
    cached = copy.deepcopy(config)

    class MutatingHass(Hass):
        async def async_add_executor_job(self, func, *args):
            cached["views"] = ["mutated"]
            cached["extra"] = 1
            return func(*args)

    loaded = asyncio.run(
        async_load_dashboard(
            MutatingHass({None: Loader(config=cached)}), None, include_streamline=False
        )
    )
    assert loaded.config == config


@given(dash_configs)
def test_load_dashboard_can_skip_streamline_inputs(config):
    """async_load_dashboard never loads external streamline inputs when
    include_streamline is false, even if the configuration uses the card
    (lovelace_adapter).
    """
    config = {**config, "card": {"type": "custom:streamline-card"}}
    loaded = asyncio.run(
        async_load_dashboard(
            Hass({None: Loader(config=config)}), None, include_streamline=False
        )
    )
    assert loaded.streamline is None
    assert loaded.config == config
