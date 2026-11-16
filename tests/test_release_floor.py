"""Ordinary clean installs cannot replay an older admitted stable release."""

import json

import pytest

from custom_components.panel_assistant import release_catalog as catalog
from custom_components.panel_assistant.release import ReleaseResolutionError

from .http_fakes import FakeResponse
from .test_release_catalog import authenticated_session


@pytest.fixture
def release_key(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import rsa

    from .test_release import _install_test_key

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _install_test_key(monkeypatch, key)
    return key


def _client(key, rows, *, site=True):
    client = authenticated_session(key, rows)
    if site:
        docs = json.loads(client.responses[str(catalog._RECENT_RELEASES_URL)].body)
        latest = next(row for row in docs if not row["prerelease"])
        client.responses[str(catalog._SITE_RELEASES_URL)] = FakeResponse(
            200,
            json.dumps({"schema": 1, "latest": latest, "releases": docs}).encode(),
            catalog._SITE_RELEASES_URL,
        )
    return client


@pytest.mark.parametrize("site", [True, False], ids=["site", "github-fallback"])
@pytest.mark.parametrize("caller", ["menu", "default", "explicit"])
async def test_deleted_newest_stable_cannot_reappear_as_an_older_clean_install(
    hass, monkeypatch, release_key, site, caller
):
    """A persisted admission survives a runtime reload and loss of the newest row."""
    client = _client(release_key, [("v1.2.0", (5, 5))], site=site)
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.2.0"

    # Discard the process cache: the next operation must use Home Assistant storage.
    hass.data.pop("panel_assistant_release_floor", None)
    client = _client(release_key, [("v1.1.0", (5, 5))], site=site)
    if caller == "menu":
        assert await catalog.async_list_install_choices(hass) == []
    else:
        with pytest.raises(ReleaseResolutionError):
            await catalog.async_resolve_install_choice(
                hass, "v1.1.0" if caller == "explicit" else None
            )


async def test_reordered_catalog_remembers_the_highest_authenticated_stable(
    hass, monkeypatch, release_key
):
    client = _client(
        release_key,
        [("v1.1.0", (5, 5)), ("v1.3.0", (5, 5)), ("v1.2.0", (5, 5))],
    )
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    assert [row["tag"] for row in await catalog.async_list_install_choices(hass)] == [
        "v1.3.0"
    ]
    client = _client(release_key, [("v1.2.0", (5, 5))])
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, None)


async def test_fresh_storage_bootstraps_then_only_advances_the_stable_floor(
    hass, monkeypatch, release_key
):
    client = _client(release_key, [("v1.1.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.1.0"
    client = _client(release_key, [("v1.2.0", (5, 5))])
    assert (await catalog.async_resolve_install_choice(hass, "v1.2.0")).tag == "v1.2.0"
    client = _client(release_key, [("v1.1.0", (5, 5))])
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, None)


@pytest.mark.parametrize("invalid", ["incompatible", "signature"])
async def test_ineligible_head_does_not_poison_the_stable_floor(
    hass, monkeypatch, release_key, invalid
):
    client = _client(
        release_key,
        [
            ("v1.3.0", (6, 6) if invalid == "incompatible" else (5, 5)),
            ("v1.1.0", (5, 5)),
        ],
    )
    if invalid == "signature":
        url = next(
            url
            for url in client.responses
            if "/v1.3.0/" in url and url.endswith("install.json.sig")
        )
        original = client.responses[url]
        client.responses[url] = FakeResponse(200, b"invalid", original.url)
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.1.0"
    client = _client(release_key, [("v1.2.0", (5, 5))])
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.2.0"
    client = _client(release_key, [("v1.1.0", (5, 5))])
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, None)


async def test_prerelease_observation_does_not_raise_the_stable_floor(
    hass, monkeypatch, release_key
):
    client = _client(release_key, [("v1.4.0-rc1", (5, 5)), ("v1.1.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.4.0-rc1"
    client = _client(release_key, [("v1.2.0", (5, 5))])
    assert (await catalog.async_resolve_install_choice(hass, None)).tag == "v1.2.0"
    client = _client(release_key, [("v1.1.0", (5, 5))])
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, None)


@pytest.mark.parametrize("cancel_newer", [False, True])
async def test_concurrent_stable_admissions_cannot_overwrite_a_newer_floor(
    hass, monkeypatch, release_key, cancel_newer
):
    import asyncio
    import threading

    client = _client(release_key, [("v1.2.0", (5, 5)), ("v1.1.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    entered = asyncio.Event()
    release = threading.Event()
    original_save = catalog.save_json

    def paused_save(filename, data, **kwargs):
        if data["tag"] == "v1.2.0":
            hass.loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise TimeoutError("controlled release floor write deadline")
        return original_save(filename, data, **kwargs)

    monkeypatch.setattr(catalog, "save_json", paused_save)
    newer = asyncio.create_task(catalog.async_resolve_install_choice(hass, "v1.2.0"))
    older = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        older = asyncio.create_task(
            catalog.async_resolve_install_choice(hass, "v1.1.0")
        )
        if cancel_newer:
            newer.cancel()
        # Cancellation must also retain custody until the executor write completes.
        done, _ = await asyncio.wait([older], timeout=0.1)
        assert not done
    finally:
        release.set()
        results = await asyncio.gather(
            newer, *([older] if older else []), return_exceptions=True
        )
    if cancel_newer:
        assert isinstance(results[0], asyncio.CancelledError)
    else:
        assert results[0].tag == "v1.2.0"
    assert isinstance(results[1], ReleaseResolutionError)
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, "v1.1.0")


@pytest.mark.parametrize("cancel_waiter", [False, True])
@pytest.mark.parametrize("write_failure", [False, True])
async def test_repeated_cancellation_cannot_release_a_running_floor_transaction(
    hass, monkeypatch, release_key, cancel_waiter, write_failure
):
    import asyncio
    import threading
    from pathlib import Path

    from homeassistant.util.file import WriteError

    client = _client(release_key, [("v1.2.0", (5, 5)), ("v1.1.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    entered = asyncio.Event()
    completed = asyncio.Event()
    release = threading.Event()
    original_save = catalog.save_json

    def paused_save(filename, data, **kwargs):
        if data["tag"] == "v1.1.0":
            hass.loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise TimeoutError("controlled older floor write deadline")
            try:
                if write_failure:
                    raise WriteError("controlled cancelled floor write failure")
                return original_save(filename, data, **kwargs)
            finally:
                hass.loop.call_soon_threadsafe(completed.set)
        return original_save(filename, data, **kwargs)

    monkeypatch.setattr(catalog, "save_json", paused_save)
    older = asyncio.create_task(catalog.async_resolve_install_choice(hass, "v1.1.0"))
    newer = None
    try:
        await asyncio.wait_for(entered.wait(), 5)
        for _ in range(3):
            older.cancel()
            await asyncio.sleep(0)
        with pytest.raises(asyncio.CancelledError):
            await older
        newer = asyncio.create_task(
            catalog.async_resolve_install_choice(hass, "v1.2.0")
        )
        done, _ = await asyncio.wait([newer], timeout=0.1)
        assert any("/v1.2.0/" in str(url) for url, _ in client.requests)
        assert not done, "a newer admission passed an unfinished floor transaction"
        if cancel_waiter:
            for _ in range(3):
                newer.cancel()
                await asyncio.sleep(0)
            with pytest.raises(asyncio.CancelledError):
                await newer
    finally:
        release.set()
        results = await asyncio.gather(
            older, *([newer] if newer else []), return_exceptions=True
        )
    await asyncio.wait_for(completed.wait(), 5)
    if not cancel_waiter:
        assert results[1].tag == "v1.2.0"
    # A cancelled queued operation may or may not run; a fresh caller must safely
    # converge after it, then survive a runtime reload and refuse the old tag.
    assert (await catalog.async_resolve_install_choice(hass, "v1.2.0")).tag == "v1.2.0"
    path = Path(hass.config.path(".storage", "panel_assistant.release_floor"))
    saved = json.loads(await hass.async_add_executor_job(path.read_text))
    assert saved == {"schema": 1, "tag": "v1.2.0"}
    hass.data.pop("panel_assistant_release_floor", None)
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, "v1.1.0")


async def test_stable_install_is_refused_when_floor_cannot_be_persisted(
    hass, monkeypatch, release_key
):
    from homeassistant.util.file import WriteError

    client = _client(release_key, [("v1.2.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)

    def refused_write(*args, **kwargs):
        raise WriteError("controlled release floor storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(catalog, "save_json", refused_write)
        with pytest.raises(ReleaseResolutionError):
            await catalog.async_resolve_install_choice(hass, "v1.2.0")
    # Retry has to persist successfully before the selection is admitted.
    assert (await catalog.async_resolve_install_choice(hass, "v1.2.0")).tag == "v1.2.0"


@pytest.mark.parametrize(
    "body",
    [
        "{",
        "null",
        "[]",
        '{"schema":true,"tag":"v1.2.0"}',
        '{"schema":1,"tag":"invalid"}',
        '{"schema":1,"tag":"v1.2.0-rc1"}',
    ],
)
async def test_invalid_floor_never_bootstraps_an_ordinary_install(
    hass, monkeypatch, release_key, body
):
    from pathlib import Path

    path = Path(hass.config.path(".storage", "panel_assistant.release_floor"))
    path.parent.mkdir(parents=True, exist_ok=True)
    await hass.async_add_executor_job(path.write_text, body)
    client = _client(release_key, [("v1.1.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, None)
    assert await hass.async_add_executor_job(path.read_text) == body


@pytest.mark.parametrize("failure", ["corrupt", "write"])
async def test_floor_failure_preserves_independent_feed_for_every_install_caller(
    hass, monkeypatch, release_key, failure
):
    from dataclasses import replace
    from pathlib import Path

    from homeassistant.util.file import WriteError

    from .test_feed_install_paths import _build, _install_feed

    client = _client(release_key, [("v1.2.0", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    _install_feed(hass, replace(_build(), version_name="1.1.0"))
    path = Path(hass.config.path(".storage", "panel_assistant.release_floor"))
    if failure == "corrupt":
        path.parent.mkdir(parents=True, exist_ok=True)
        await hass.async_add_executor_job(path.write_text, "{")
    else:

        def refused_write(*args, **kwargs):
            raise WriteError("controlled release floor storage failure")

        monkeypatch.setattr(catalog, "save_json", refused_write)

    # A lower feed version remains independently eligible; the failed public
    # stable admission must not remain in the default's ranking candidates.
    assert [row["tag"] for row in await catalog.async_list_install_choices(hass)] == [
        "build-772-successor"
    ]
    for tag in ("build-772-successor", None):
        assert (await catalog.async_resolve_install_choice(hass, tag)).tag == (
            "build-772-successor"
        )
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, "v1.2.0")
    if failure == "corrupt":
        assert await hass.async_add_executor_job(path.read_text) == "{"


@pytest.mark.parametrize("failure", ["corrupt", "write"])
@pytest.mark.parametrize("allow_rc", [True, False])
async def test_stable_floor_failure_preserves_independent_rc_policy(
    hass, monkeypatch, release_key, failure, allow_rc
):
    from pathlib import Path

    from homeassistant.util.file import WriteError

    # Rank stable above RC to prove failed stable admission cannot remain eligible.
    client = _client(release_key, [("v1.2.0", (5, 5)), ("v1.1.0-rc1", (5, 5))])
    monkeypatch.setattr(catalog, "async_get_clientsession", lambda _: client)
    monkeypatch.setattr(catalog, "prereleases_allowed", lambda: allow_rc)
    path = Path(hass.config.path(".storage", "panel_assistant.release_floor"))
    if failure == "corrupt":
        path.parent.mkdir(parents=True, exist_ok=True)
        await hass.async_add_executor_job(path.write_text, "{")
    else:

        def refused_write(*args, **kwargs):
            raise WriteError("controlled release floor storage failure")

        monkeypatch.setattr(catalog, "save_json", refused_write)

    if allow_rc:
        assert [
            row["tag"] for row in await catalog.async_list_install_choices(hass)
        ] == ["v1.1.0-rc1"]
        assert (
            await catalog.async_resolve_install_choice(hass, None)
        ).tag == "v1.1.0-rc1"
    else:
        with pytest.raises(ReleaseResolutionError):
            await catalog.async_list_install_choices(hass)
        with pytest.raises(ReleaseResolutionError):
            await catalog.async_resolve_install_choice(hass, None)
    # Explicit RC choice retains its existing policy even on a stable PA channel.
    assert (await catalog.async_resolve_install_choice(hass, "v1.1.0-rc1")).tag == (
        "v1.1.0-rc1"
    )
    with pytest.raises(ReleaseResolutionError):
        await catalog.async_resolve_install_choice(hass, "v1.2.0")
    if failure == "corrupt":
        assert await hass.async_add_executor_job(path.read_text) == "{"
