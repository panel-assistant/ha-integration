"""Properties of the update-APK temp file and panel target checks.

Source module: ``update_staging.py``.

Covers ``_write_update_apk`` (private temp file holding exactly the bytes),
``_async_update_apk_file`` (the file exists only inside the context, is removed
on every exit including an error and a cancelled caller), and
``BuildDelivery._panel_target_current`` (a delivery only continues for the same
panel installation, and never when the panel identity has changed).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import update_staging
from custom_components.panel_assistant.update_staging import BuildDelivery

_APK = st.binary(max_size=2048)


class _Hass:
    """A stand-in whose executor jobs run on the loop's default executor."""

    def __init__(self, directory: str) -> None:
        self.config = SimpleNamespace(
            path=lambda *parts: os.path.join(directory, *parts)
        )
        self.jobs: list[asyncio.Future] = []

    def async_add_executor_job(self, func, *args):
        job = asyncio.get_running_loop().run_in_executor(None, func, *args)
        self.jobs.append(job)
        return job

    async def settle(self) -> None:
        seen = 0
        while seen != len(self.jobs):
            seen = len(self.jobs)
            await asyncio.gather(*self.jobs, return_exceptions=True)
            await asyncio.sleep(0)


@given(apk=_APK)
@settings(max_examples=25)
def test_write_update_apk_holds_exact_bytes_privately(apk: bytes) -> None:
    """The written file holds exactly the APK, owner-only, under the update prefix.

    Promised by ``_write_update_apk`` ("new private temporary file").
    """
    with tempfile.TemporaryDirectory() as directory:
        path = update_staging._write_update_apk(apk, directory)
        assert path.parent == Path(directory)
        assert path.name.startswith("panel-assistant-update-")
        assert path.suffix == ".apk"
        assert path.read_bytes() == apk
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


@given(apks=st.lists(_APK, min_size=2, max_size=4))
@settings(max_examples=15)
def test_write_update_apk_paths_are_distinct(apks: list[bytes]) -> None:
    """Concurrent deliveries never share a file: each write gets a new path.

    Promised by ``_write_update_apk`` ("a new ... temporary file").
    """
    with tempfile.TemporaryDirectory() as directory:
        paths = [update_staging._write_update_apk(a, directory) for a in apks]
        assert len(set(paths)) == len(paths)
        assert [p.read_bytes() for p in paths] == apks


@given(apk=_APK, fail=st.booleans())
@settings(max_examples=25)
def test_apk_file_exists_inside_and_is_removed_after(apk: bytes, fail: bool) -> None:
    """The file holds the APK inside the context and is gone after, even on error.

    Promised by ``_async_update_apk_file`` ("Hold the APK in a temporary file").
    """

    async def scenario(directory: str) -> None:
        hass = _Hass(directory)
        inside: Path | None = None
        try:
            async with update_staging._async_update_apk_file(hass, apk) as path:
                inside = path
                assert (
                    path.parent
                    == Path(directory) / ".cache" / "panel_assistant" / "updates"
                )
                assert path.read_bytes() == apk
                if fail:
                    raise RuntimeError("delivery failed")
        except RuntimeError:
            assert fail
        assert inside is not None
        assert not inside.exists()
        assert not await asyncio.to_thread(lambda: any(Path(directory).rglob("*.apk")))

    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(scenario(directory))


@given(apk=_APK, steps=st.integers(min_value=0, max_value=3))
@settings(max_examples=25)
def test_cancelled_caller_leaves_no_file_behind(apk: bytes, steps: int) -> None:
    """A caller cancelled while the file is written still has it removed.

    Promised by the ``_async_update_apk_file`` docstring ("A caller cancelled
    while it is being written still has it removed when the write ends").
    """

    async def scenario(directory: str) -> None:
        hass = _Hass(directory)

        async def caller() -> None:
            async with update_staging._async_update_apk_file(hass, apk):
                await asyncio.sleep(3600)

        task = asyncio.ensure_future(caller())
        for _ in range(steps):
            await asyncio.sleep(0)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await hass.settle()
        assert not await asyncio.to_thread(lambda: any(Path(directory).rglob("*.apk")))

    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(scenario(directory))


_TEXT = st.one_of(st.none(), st.text(max_size=12))


def _delivery(mismatch: bool, entry) -> tuple[BuildDelivery, SimpleNamespace]:
    delivery = BuildDelivery.__new__(BuildDelivery)
    delivery._entry_id = "e1"
    delivery._coordinator = SimpleNamespace(identity_mismatch=mismatch)
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda _id: entry)
    )
    return delivery, hass


@given(
    mismatch=st.booleans(),
    address=_TEXT,
    unique_id=_TEXT,
    other_address=_TEXT,
    other_unique_id=_TEXT,
)
def test_panel_target_current_means_same_installation_and_no_mismatch(
    mismatch, address, unique_id, other_address, other_unique_id
) -> None:
    """A target is current only for the same address and unique id, never on mismatch.

    Promised by ``BuildDelivery._panel_target_current`` and its use to refuse an
    update when "the panel changed while preparing the update".
    """
    entry = SimpleNamespace(
        data={update_staging.CONF_ADDRESS: address}, unique_id=unique_id
    )
    delivery, hass = _delivery(mismatch, entry)
    target = delivery._panel_target(hass)
    assert target == (entry, address, unique_id)
    assert delivery._panel_target_current(hass, target) is (not mismatch)
    stale = (entry, other_address, other_unique_id)
    expected = (not mismatch) and (other_address, other_unique_id) == (
        address,
        unique_id,
    )
    assert delivery._panel_target_current(hass, stale) is expected


@given(mismatch=st.booleans(), address=_TEXT, unique_id=_TEXT)
def test_withdrawn_entry_is_never_the_current_target(
    mismatch, address, unique_id
) -> None:
    """A withdrawn config entry yields the empty target and matches no real target.

    Promised by ``BuildDelivery._panel_target`` returning ``(None, None, None)``
    when the entry no longer exists.
    """
    delivery, hass = _delivery(mismatch, None)
    assert delivery._panel_target(hass) == (None, None, None)
    real = (SimpleNamespace(), address, unique_id)
    assert not delivery._panel_target_current(hass, real)
