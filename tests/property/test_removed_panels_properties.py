"""Property tests for ``panel_assistant.removed_panels``.

Covers the remembered-removal list (load, add, discard, trim, retire) against a
fake store that writes Home Assistant's storage envelope to a temporary file,
and the two file witnesses that confirm a managed removal and a saved
replacement entry.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.util import dt as dt_util
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import removed_panels as rp
from custom_components.panel_assistant.const import DOMAIN

dids = st.text("0123456789abcdef", min_size=64, max_size=64)
stamps = st.text(min_size=1, max_size=12)
json_junk = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda c: (
        st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=6), c, max_size=4)
    ),
    max_leaves=12,
)
json_objects = st.dictionaries(st.text(max_size=6), json_junk, max_size=3)
places = st.builds(
    rp.PanelPlace,
    entry_id=stamps,
    unique_id=dids,
    title=st.text(max_size=8),
    name=st.text(max_size=8),
    area=st.none() | st.text(max_size=8),
    data=json_objects,
    options=json_objects,
    version=st.integers(1, 3),
    minor_version=st.integers(1, 9),
    entities=st.lists(stamps, max_size=3),
    given_up_at=st.builds(lambda: dt_util.utcnow().isoformat()),
)


class FakeStore:
    """Stands in for Core's Store, writing the storage envelope to a file."""

    def __init__(self, hass: Any, version: int, key: str, **_: Any) -> None:
        self.version = version
        self.key = key
        self.path = str(Path(hass.dir) / key)
        self.data: Any = None

    async def async_load(self) -> Any:
        return self.data

    async def async_save(self, data: Any) -> None:
        self.data = data
        Path(self.path).write_text(  # noqa: ASYNC240
            json.dumps({"version": self.version, "key": self.key, "data": data})
        )


class FakeHass:
    def __init__(self, directory: str) -> None:
        self.dir = directory
        self.data: dict[str, Any] = {}
        self.config = SimpleNamespace(
            path=lambda *parts: str(Path(directory, *parts[-1:]))
        )

    def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
        return asyncio.ensure_future(coro)

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)


def run(scenario: Any) -> Any:
    """Run an async scenario with a fresh fake hass in a temporary directory."""

    async def main(directory: str) -> Any:
        with patch.object(rp, "Store", FakeStore):
            return await scenario(FakeHass(directory))

    with tempfile.TemporaryDirectory() as directory:
        return asyncio.run(main(directory))


def raw(did: str, at: str, managed: Any = None) -> dict[str, Any]:
    item: dict[str, Any] = {"did": did, "removed_at": at}
    if managed is not None:
        item["managed"] = managed
    return item


@given(
    records=st.dictionaries(
        dids,
        st.builds(rp._Removal, stamps, st.booleans(), st.none() | places),
        max_size=20,
    ),
)
@settings(max_examples=30)
def test_saved_list_loads_back_unchanged(records: dict[str, rp._Removal]) -> None:
    """A saved list reloads as the same records, as after a restart.

    Promised by ``RemovedPanels._async_save`` and ``async_load``: the module
    remembers removals across restarts, with the managed flag, place and order kept.
    """

    async def scenario(hass: FakeHass) -> None:
        saved = rp.RemovedPanels(hass)
        saved._removed = dict(records)
        await saved._async_save()
        loaded = rp.RemovedPanels(hass)
        loaded._store.data = saved._store.data
        await loaded.async_load()
        for did, record in records.items():
            assert did in loaded
            assert loaded.managed(did) is record.managed
        assert list(loaded._removed.items()) == list(records.items())

    run(scenario)


@given(
    stored=json_junk,
    extra=st.lists(json_junk, max_size=5),
    good=st.lists(dids, max_size=5),
    bad_ids=st.lists(st.text(max_size=70), max_size=4),
    place=json_junk,
)
@settings(max_examples=40)
def test_load_ignores_anything_malformed(
    stored: Any, extra: list[Any], good: list[str], bad_ids: list[str], place: Any
) -> None:
    """Loading never raises and keeps only well-formed records.

    Promised by ``RemovedPanels.async_load``: "ignoring anything malformed".
    """

    async def scenario(hass: FakeHass) -> None:
        removed = rp.RemovedPanels(hass)
        bad = [raw(d, "t", True) for d in bad_ids]
        kept = [raw(d, "t") | {"place": place} for d in good]
        removed._store.data = {"panels": [*extra, *bad, *kept]}
        await removed.async_load()
        assert set(removed._removed) >= set(good)
        assert all(
            rp.is_valid_discovery_id(d) or d not in removed._removed for d in bad_ids
        )
        for did, record in removed._removed.items():
            assert rp.is_valid_discovery_id(did)
            assert isinstance(record.at, str)
            assert isinstance(record.managed, bool)
            assert record.place is None
        removed._store.data = stored
        await removed.async_load()
        assert all(rp.is_valid_discovery_id(d) for d in removed._removed)

    run(scenario)


@given(
    count=st.integers(rp.MAX_REMOVED_PANELS + 1, rp.MAX_REMOVED_PANELS + 20),
    managed_count=st.integers(0, 10),
)
@settings(max_examples=30)
def test_trim_bounds_ordinary_removals_and_keeps_managed(
    count: int, managed_count: int
) -> None:
    """Trim keeps the newest ordinary removals and never drops a managed one.

    Promised by ``RemovedPanels._trim``: managed removals "remain needed for
    explicit re-add until the panel returns"; ``MAX_REMOVED_PANELS`` bounds the rest.
    """
    ordinary = [f"{i:064x}" for i in range(count)]
    managed = [f"{i:064x}" for i in range(1000, 1000 + managed_count)]

    async def scenario(hass: FakeHass) -> None:
        removed = rp.RemovedPanels(hass)
        for d in ordinary:
            removed._removed[d] = rp._Removal("t", False)
        for d in managed:
            removed._removed[d] = rp._Removal("t", True)
        removed._trim()
        kept_ordinary = [d for d in removed._removed if not removed.managed(d)]
        assert kept_ordinary == ordinary[-rp.MAX_REMOVED_PANELS :]
        assert all(d in removed for d in managed)

    run(scenario)


@given(did=dids, first=st.booleans(), second=st.booleans())
@settings(max_examples=30)
def test_managed_removal_survives_a_second_remove_and_discard(
    did: str, first: bool, second: bool
) -> None:
    """A managed record keeps its time and flag through re-add and discard.

    Promised by ``RemovedPanels.async_add`` ("A replacement removed before hello
    still needs managed recovery") and ``async_discard`` (ordinary removals only).
    """

    async def scenario(hass: FakeHass) -> None:
        removed = rp.RemovedPanels(hass)
        assert await removed.async_add(did, managed=first) is True
        stamp = removed._removed[did].at
        assert await removed.async_add(did, managed=second) is True
        await removed.async_discard(did)
        if first:
            assert removed._removed[did] == rp._Removal(stamp, True)
            assert removed.managed(did)
        elif second:
            assert removed.managed(did)
        else:
            assert did not in removed
        # What is on disk agrees with memory.
        text = Path(removed._store.path).read_text()  # noqa: ASYNC240
        on_disk = json.loads(text)["data"]["panels"]
        assert [p["did"] for p in on_disk] == list(removed._removed)

    run(scenario)


@given(
    did=dids,
    others=st.lists(st.tuples(dids, stamps, st.booleans() | st.none()), max_size=6),
    at=stamps,
    managed=st.booleans(),
)
@settings(max_examples=40)
def test_managed_witness_accepts_only_the_exact_managed_record(
    did: str, others: list[tuple[str, str, Any]], at: str, managed: bool
) -> None:
    """The file witness is true only for this identity's exact managed record.

    Promised by ``_managed_removal_is_saved``: it witnesses the managed removal,
    matching the removal time, in the stored file.
    """
    panels = [raw(d, s, m) for d, s, m in others if d != did]
    panels.append(raw(did, at, managed))
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "f.json")
        path.write_text(
            json.dumps(
                {
                    "key": rp.REMOVED_PANELS_STORAGE_KEY,
                    "version": rp.REMOVED_PANELS_STORAGE_VERSION,
                    "data": {"panels": panels},
                }
            )
        )
        assert rp._managed_removal_is_saved(str(path), did, at) is managed
        assert rp._managed_removal_is_saved(str(path), did, at + "x") is False
        # Wrong key or version, or a missing file, never witnesses it.
        for patch_doc in ({"key": "other"}, {"version": 99}):
            doc = json.loads(path.read_text()) | patch_doc
            path.write_text(json.dumps(doc))
            assert rp._managed_removal_is_saved(str(path), did, at) is False
        assert rp._managed_removal_is_saved(str(path) + ".none", did, at) is False


@given(
    entry_id=st.sampled_from(["e1", "e2"]),
    did=st.sampled_from(["a" * 64, "b" * 64]),
    entries=st.lists(
        st.fixed_dictionaries(
            {
                "domain": st.sampled_from([DOMAIN, "other"]),
                "entry_id": st.sampled_from(["e1", "e2"]),
                "unique_id": st.sampled_from(["a" * 64, "b" * 64, None]),
            }
        ),
        max_size=6,
    ),
)
@settings(max_examples=40)
def test_replacement_witness_needs_domain_entry_id_and_did(
    entry_id: str, did: str, entries: list[dict[str, Any]]
) -> None:
    """A replacement is saved only if the file holds this domain's entry with both ids.

    Promised by ``_replacement_is_saved``: the exact replacement (entry id and
    identity) must be in Core's config entries file.
    """
    expected = any(
        e["domain"] == DOMAIN and e["entry_id"] == entry_id and e["unique_id"] == did
        for e in entries
    )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory, "core.config_entries")
        doc = {
            "key": rp.STORAGE_KEY,
            "version": rp.STORAGE_VERSION,
            "data": {"entries": entries},
        }
        path.write_text(json.dumps(doc))
        assert rp._replacement_is_saved(str(path), entry_id, did) is expected
        doc["version"] = rp.STORAGE_VERSION + 1
        path.write_text(json.dumps(doc))
        assert rp._replacement_is_saved(str(path), entry_id, did) is False
        assert rp._replacement_is_saved(str(path) + ".none", entry_id, did) is False


@given(did=dids)
@settings(max_examples=20)
def test_retire_only_forgets_the_record_it_witnessed(did: str) -> None:
    """Retiring with a stale record leaves a later removal in place.

    Promised by ``RemovedPanels.async_retire_replacement`` ("A later Remove owns
    its own record").
    """

    async def scenario(hass: FakeHass) -> None:
        removed = rp.RemovedPanels(hass)
        await removed.async_add(did, managed=True)
        stale = ("old", True)
        await removed.async_retire_replacement(did, stale)
        assert did in removed
        await removed.async_retire_replacement(did, removed._removed[did])
        assert did not in removed

    run(scenario)
