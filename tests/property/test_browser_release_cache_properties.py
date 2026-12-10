"""Property tests for ``panel_assistant.browser_release_cache``.

The cache is driven through its public async API with plain fakes for the download,
cleanup, reconcile and release-choice services and a fake clock. Random sequences of
prepare, lease, release and time steps check: capacity and on-disk files always
match the cache, leased bundles are never removed, bundles are bound to their user
and expire after the time-to-live, and a repeated prepare reuses the cached record.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import AsyncExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import browser_release_cache as mod
from custom_components.panel_assistant.browser_release_cache import (
    BrowserReleaseCache,
    BrowserReleaseCacheError,
    BrowserReleaseCacheErrorCode,
)
from custom_components.panel_assistant.install_artifacts import InstallArtifact
from custom_components.panel_assistant.release import (
    InstallReleaseBundle,
    ReleaseArtifact,
    SignedReleaseMetadata,
)

USERS = ("alice", "bob", "carol")
TAGS = (None, "v1.2.4-rc1", "v1.2.5-rc2")

prepare_op = st.tuples(
    st.just("prepare"), st.sampled_from(USERS), st.sampled_from(TAGS)
)
lease_op = st.tuples(st.just("lease"), st.sampled_from(USERS), st.integers(0, 5))
drop_op = st.tuples(st.just("drop"), st.integers(0, 5), st.just(None))
time_op = st.tuples(
    st.just("tick"), st.sampled_from((1.0, 300.0, 899.0, 901.0, 5000.0)), st.just(None)
)
ops = st.lists(
    st.one_of(prepare_op, lease_op, drop_op, time_op), min_size=1, max_size=25
)


class World:
    """Fake services plus the model of what the cache must do."""

    def __init__(self):
        self.now = 1000.0
        self.files: set[str] = set()

    async def resolve(self, hass, tag):
        selected = tag or "v1.2.3"
        return InstallReleaseBundle(
            ReleaseArtifact(
                selected,
                selected[1:],
                "release.apk",
                "https://example.com",
                "a" * 64,
                SimpleNamespace(apk_size=17),
                protocol_min=5,
                protocol_max=5,
            ),
            SignedReleaseMetadata(b"c", b"s", b"j", b"k"),
        )

    async def download(self, hass, session, artifact, bundle_id):
        self.files.add(bundle_id)
        return InstallArtifact(bundle_id, "/private/" + bundle_id, 17, "a" * 64)

    async def cleanup(self, hass, bundle_id):
        self.files.discard(bundle_id)

    async def reconcile(self, hass, retained):
        self.files.intersection_update(retained)


def run_world(ops_list, check):
    world = World()

    async def main():
        with (
            patch.object(mod, "async_resolve_install_bundle_choice", world.resolve),
            patch.object(mod, "async_download_browser_artifact", world.download),
            patch.object(mod, "async_cleanup_browser_artifact", world.cleanup),
            patch.object(mod, "async_reconcile_browser_artifacts", world.reconcile),
            patch.object(mod, "monotonic", lambda: world.now),
        ):
            cache = BrowserReleaseCache(SimpleNamespace(), SimpleNamespace())
            async with AsyncExitStack() as outer:
                await check(world, cache, outer)

    asyncio.run(main())


async def drive(world, cache, ops_list, after_step):
    """Apply ``ops_list``; ``after_step`` inspects the state after every step."""
    known: dict[str, tuple[str, float]] = {}  # id -> (user, created)
    leases: list[tuple[str, object]] = []  # (id, exit stack)
    try:
        for kind, a, b in ops_list:
            if kind == "prepare":
                try:
                    record = await cache.async_prepare(a, rc_tag=b)
                except BrowserReleaseCacheError as err:
                    assert err.code is BrowserReleaseCacheErrorCode.BUSY
                    assert len({bid for bid, _ in leases}) == 2
                else:
                    assert record.id in world.files
                    owner, created = known.setdefault(record.id, (a, world.now))
                    assert owner == a
                    assert world.now < created + mod._TTL_SECONDS
            elif kind == "lease" and known:
                bundle_id = sorted(known)[b % len(known)]
                owner, created = known[bundle_id]
                stack = AsyncExitStack()
                try:
                    await stack.enter_async_context(cache.async_lease(a, bundle_id))
                except BrowserReleaseCacheError as err:
                    assert err.code is BrowserReleaseCacheErrorCode.NOT_FOUND
                    assert (
                        a != owner
                        or world.now >= created + mod._TTL_SECONDS
                        or bundle_id not in world.files
                    )
                else:
                    assert a == owner
                    assert world.now < created + mod._TTL_SECONDS
                    leases.append((bundle_id, stack))
            elif kind == "drop" and leases:
                _, stack = leases.pop(a % len(leases))
                await stack.aclose()
            elif kind == "tick":
                world.now += a
            after_step(world, cache, known, leases)
    finally:
        for _, stack in leases:
            await stack.aclose()


@settings(max_examples=150)
@given(ops)
def test_files_match_entries_within_capacity_and_leases_survive(ops_list):
    """On-disk bundles equal cached ids, never exceed capacity, and leased ones stay.

    Promised by the cache's capacity, ``async_lease`` ("Pin an unexpired user's
    bundle for the entire response lifetime") and cleanup in ``_cleanup``.
    """

    def after(world, cache, known, leases):
        assert set(cache._entries) == world.files
        assert len(world.files) <= 2
        for bundle_id, _ in leases:
            assert bundle_id in world.files
            assert cache._entries[bundle_id].leases >= 1

    async def check(world, cache, outer):
        await drive(world, cache, ops_list, after)

    run_world(ops_list, check)


@settings(max_examples=150)
@given(ops)
def test_prepare_returns_user_bound_hex_ids_and_reuses_fresh_records(ops_list):
    """A fresh same-user same-tag prepare returns the identical record; ids are hex.

    Promised by ``async_prepare`` ("Return a cached selection") and the 128-bit
    ``secrets.token_hex`` reservation id.
    """

    async def check(world, cache, outer):
        def after(world, cache, known, leases):
            for bundle_id in known:
                assert re.fullmatch("[0-9a-f]{32}", bundle_id)

        await drive(world, cache, ops_list, after)
        try:
            first = await cache.async_prepare("alice", rc_tag=None)
        except BrowserReleaseCacheError:
            return
        assert await cache.async_prepare("alice", rc_tag=None) is first

    run_world(ops_list, check)


@settings(max_examples=150)
@given(ops)
def test_close_removes_every_unleased_file_and_refuses_new_requests(ops_list):
    """After close with no leases held, every file is removed and requests refused.

    Promised by ``async_close`` ("Refuse new requests and clean files as existing
    leases finish").
    """

    async def check(world, cache, outer):
        await drive(world, cache, ops_list, lambda *a: None)
        await cache.async_close()
        assert world.files == set()
        with pytest.raises(BrowserReleaseCacheError) as err:
            await cache.async_prepare("alice")
        assert err.value.code is BrowserReleaseCacheErrorCode.CLOSED

    run_world(ops_list, check)


@settings(max_examples=30)
@given(
    st.lists(st.sampled_from(USERS), min_size=1, max_size=3),
    st.sampled_from(USERS),
)
def test_other_users_cannot_lease(users, intruder):
    """A bundle can only be leased by the user it was prepared for.

    Promised by ``async_lease`` ("user's bundle") and ``BrowserReleaseRecord``.
    """

    async def check(world, cache, outer):
        record = await cache.async_prepare(users[0])
        if intruder != users[0]:
            with pytest.raises(BrowserReleaseCacheError) as err:
                async with cache.async_lease(intruder, record.id):
                    pytest.fail("foreign lease")
            assert err.value.code is BrowserReleaseCacheErrorCode.NOT_FOUND
        async with cache.async_lease(users[0], record.id) as leased:
            assert leased is record

    run_world([], check)
