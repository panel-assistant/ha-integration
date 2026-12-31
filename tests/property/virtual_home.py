"""A private Home Assistant on simulated time, whose restarts are real.

A sequence test needs hours of waiting, many restarts and the same answer every
run. ``VirtualHome`` gives it a real Home Assistant with real registries, config
entries and ``.storage`` files, on an event loop whose clock jumps to the next
timer instead of waiting for it. Executor work runs in line, so nothing depends
on thread timing and a failing sequence replays exactly.

- ``restart`` stops Home Assistant as its owner does: its final writes land.
- ``crash`` is a power cut: the loop is abandoned where it stands, so a delayed
  save that was not yet written is lost, and no cleanup runs.
"""

from __future__ import annotations

import asyncio
import selectors
import time
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import atomicwrites
from homeassistant import loader
from homeassistant.components.http import HomeAssistantHTTP
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import (
    area_registry,
    category_registry,
    device_registry,
    entity_registry,
    floor_registry,
    frame,
    issue_registry,
    label_registry,
    restore_state,
    storage,
)
from homeassistant.helpers import event as event_helper
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    INSTANCES,
    async_test_home_assistant,
)

#: Where simulated time starts; any fixed instant gives the same run every day.
EPOCH = datetime(2026, 1, 5, 12, tzinfo=UTC).timestamp()
#: Longer than any wait the product bounds, so passing it means a hang.
STUCK_AFTER_SECONDS = 6 * 60 * 60


class _JumpingSelector(selectors.DefaultSelector):
    """Report ready files at once, and move the clock on instead of waiting."""

    loop: VirtualLoop

    def select(self, timeout: float | None = None) -> list[Any]:
        if (ready := super().select(0)) or timeout == 0:
            return ready
        if timeout is None:
            raise AssertionError("Home Assistant waits for something never coming")
        self.loop.clock.now += max(timeout, 0)
        return []


# The test suite keeps every Store in memory; a home here has its own real files.
_REAL_STORAGE = [
    (owner, name, getattr(owner, name))
    for owner, name in (
        (storage.Store, "_async_load"),
        (storage.Store, "_async_write_data"),
        (storage.Store, "async_remove"),
        (storage, "_FileStoreIO"),
        (storage.json_helper, "prepare_save_json"),
    )
    if hasattr(owner, name)
]


class Clock:
    """Seconds since the simulation began; it outlives every restart."""

    def __init__(self) -> None:
        self.now = 0.0

    def timestamp(self) -> float:
        return EPOCH + self.now

    def utcnow(self) -> datetime:
        return datetime.fromtimestamp(self.timestamp(), UTC)

    def monotonic(self) -> float:
        # Well above zero, as on a machine that has been up for a while.
        return 1_000_000.0 + self.now


class VirtualLoop(asyncio.SelectorEventLoop):
    """An event loop on a ``Clock``, running executor jobs in line."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        selector = _JumpingSelector()
        selector.loop = self
        super().__init__(selector)
        # Adding a float timeout can land a hair before the timer it was for.
        self._clock_resolution = 1e-4

    def time(self) -> float:
        return self.clock.monotonic()

    def run_in_executor(  # type: ignore[override]
        self, _executor: Any, func: Callable[..., Any], *args: Any
    ) -> asyncio.Future[Any]:
        future: asyncio.Future[Any] = self.create_future()
        # The work is done in line, but its answer arrives a loop turn later, as
        # from a real thread, so a cancel or another task can come in between.
        try:
            answer, value = future.set_result, func(*args)
        except Exception as err:
            answer, value = future.set_exception, err
        self.call_soon(lambda: future.done() or answer(value))
        return future


class VirtualHome:
    """One installation: its config directory, its clock and its current Core."""

    hass: HomeAssistant

    def __init__(
        self, config_dir: Path, setup: Callable[[HomeAssistant], Awaitable[None]]
    ) -> None:
        self._config_dir = config_dir
        # What every start sets up, once the registries and entries are read.
        self._setup = setup
        self.clock = Clock()
        self._stack = ExitStack()
        self._abandoned: list[VirtualLoop] = []
        self._loop: VirtualLoop | None = None
        self._core: Any = None

    def __enter__(self) -> Self:
        clock = self.clock
        for target, name, value in (
            (time, "time", clock.timestamp),
            (time, "monotonic", clock.monotonic),
            (dt_util, "utcnow", clock.utcnow),
            (event_helper, "time_tracker_utcnow", clock.utcnow),
            (event_helper, "time_tracker_timestamp", clock.timestamp),
            # Home Assistant's own web server listens to nobody here.
            (HomeAssistantHTTP, "async_bind", AsyncMock()),
            (HomeAssistantHTTP, "start", AsyncMock()),
            *_REAL_STORAGE,
            # A power cut here loses what was never written, not the disk's cache.
            (atomicwrites, "_proper_fsync", lambda _file: None),
        ):
            self._stack.enter_context(patch.object(target, name, value))
        self._start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        try:
            if self._loop is not None:
                self._abandon()
            for loop in self._abandoned:
                _dispose(loop)
        finally:
            asyncio.set_event_loop(None)
            self._stack.close()

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Run one piece of work to its end; time passes only as it must."""

        async def bounded() -> T:
            async with asyncio.timeout(STUCK_AFTER_SECONDS):
                return await work

        assert self._loop is not None
        return self._loop.run_until_complete(bounded())

    def pass_time(self, seconds: float) -> None:
        """Let Home Assistant and the panels carry on for this long."""
        # Not bounded as ``run`` is: a wait may be longer than any hang.
        assert self._loop is not None
        self._loop.run_until_complete(asyncio.sleep(seconds))

    def restart(self) -> None:
        """Stop Home Assistant cleanly, then start it again on the same files."""
        self.stop()
        self.start()

    def crash(self) -> None:
        """Cut the power, then start Home Assistant again on the same files."""
        self.cut_power()
        self.start()

    def stop(self) -> None:
        self.run(self.hass.async_stop(force=True))
        self._abandon()

    def cut_power(self) -> None:
        self._abandon()

    def start(self) -> None:
        self._start()

    def _abandon(self) -> None:
        # Kept, not closed: closing a coroutine runs its cleanup, which a power
        # cut never does.
        assert self._loop is not None
        if self.hass in INSTANCES:
            INSTANCES.remove(self.hass)
        self._abandoned.append(self._loop)
        self._loop = None

    def _start(self) -> None:
        assert self._loop is None
        self._loop = VirtualLoop(self.clock)
        asyncio.set_event_loop(self._loop)
        self.run(self._boot())

    async def _boot(self) -> None:
        self._core = async_test_home_assistant(
            config_dir=str(self._config_dir),
            load_registries=False,
            initial_state=CoreState.starting,
        )
        hass = self.hass = await self._core.__aenter__()
        frame.async_setup(hass)
        # Find the integration under test, as ``enable_custom_integrations`` does.
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS)
        device_registry.async_setup(hass)
        for registry in (
            area_registry,
            category_registry,
            device_registry,
            entity_registry,
            floor_registry,
            issue_registry,
            label_registry,
            restore_state,
        ):
            await registry.async_load(hass)
        hass.config_entries._initialized.clear()
        await hass.config_entries.async_initialize()
        await self._setup(hass)
        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await asyncio.sleep(0)


def _dispose(loop: VirtualLoop) -> None:
    """Close an abandoned loop without the warnings a real process never lives to."""
    loop.set_exception_handler(lambda _loop, _context: None)
    asyncio.set_event_loop(loop)
    for _ in range(3):
        if not (tasks := asyncio.all_tasks(loop)):
            break
        for task in tasks:
            task.cancel()
        loop.run_until_complete(asyncio.wait(tasks, timeout=60))
    loop.run_until_complete(loop.shutdown_asyncgens())
    loop.close()
