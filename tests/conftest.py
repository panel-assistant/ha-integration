"""Shared pytest fixtures for ha-paneld."""

import asyncio.constants
import importlib
import pkgutil
import sys
import threading
import traceback
from collections.abc import Callable, Generator, Sequence
from copy import deepcopy
from functools import cache
from pathlib import Path
from shutil import copytree, ignore_patterns
from typing import Any
from unittest.mock import AsyncMock, MagicMock, NonCallableMock, patch

import pytest
from aiosendspin.server import push_stream
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from pytest_homeassistant_custom_component.common import get_test_config_dir

# Pin the Home Assistant test client whatever order pytest loads its plugins in:
# pytest-aiohttp's own fixture freezes the router, so views set up later fail.
from pytest_homeassistant_custom_component.plugins import (  # noqa: F401
    aiohttp_client,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components import panel_assistant
from custom_components.panel_assistant import (
    browser_panel,
    config_flow,
    failure_store,
    feed_coordinator,
    known_panel_search,
    profile_discovery_runtime,
    profile_library,
    update_policy,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelInstallStatus,
    PanelSetupState,
)

from . import CORE_DEPRECATIONS, connection_messages

# Before any test: a module first loaded while a test has replaced a function
# would keep that stand-in for every later test.
for _module in pkgutil.iter_modules(panel_assistant.__path__):
    importlib.import_module(f"{panel_assistant.__name__}.{_module.name}")

# Every real reply has these; Home Assistant's mocked one lacks them on some of
# the tested versions, and the integration's bounded reader checks both.
for _name, _value in (("history", ()), ("content_length", None)):
    if not hasattr(AiohttpClientMockResponse, _name):
        setattr(AiohttpClientMockResponse, _name, _value)

# Home Assistant's test plugin runs every event loop in asyncio's debug mode, which
# records the stack of each callback, future and task. Whole stacks took a third of
# test_transport.py's time. Every debug check stays on. asyncio drops up to three
# frames of its own, so six still name the line that left a task or timer behind.
asyncio.constants.DEBUG_STACK_DEPTH = 6
traceback.extract_stack.__defaults__ = (None, 6)


@pytest.fixture(autouse=True)
def _no_multicast_sockets(
    mock_async_zeroconf: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep HA's zeroconf dependency at the declared test network boundary.

    Discovery tests supply service announcements explicitly. Loading a panel
    config flow must not bind a real multicast socket on the test runner.
    """
    browser = MagicMock()
    browser.async_cancel = AsyncMock()
    monkeypatch.setattr(
        profile_discovery_runtime,
        "AsyncServiceBrowser",
        MagicMock(return_value=browser),
    )


@pytest.fixture(scope="session", autouse=True)
def _converter_threads() -> None:
    """Start aiosendspin's shared audio threads before a test can.

    They serve every server in the process and never end, so the first test to
    play audio would be told that it left them behind.
    """
    together = threading.Barrier(push_stream._DSP_WORKERS)
    list(
        push_stream._DSP_EXECUTOR.map(
            lambda _: together.wait(5), range(together.parties)
        )
    )


@pytest.fixture(autouse=True)
def _no_background_panel_search(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Never arm the background search for known panels, except in its own tests.

    It is on by default and runs 15 minutes after start. A test that moves a
    frozen clock past that would wait forever for its idle test, whose short
    sleeps never end while the clock stands still.
    """
    if request.path.name not in (
        "test_known_panel_search.py",
        "test_upgrade_from_released.py",
    ):
        monkeypatch.setattr(known_panel_search, "async_at_started", lambda *_: None)


_stock_profiles = cache(profile_library._stock)
_real_document_rules = profile_discovery_runtime._document_rules


def _rules_of(
    documents: Sequence[dict[str, Any]],
) -> tuple[list[profile_discovery_runtime.Rule], list[str]]:
    """The real rules, parsed once per worker for each distinct set of documents.

    The rules read only each document's label and YAML text, so those two are
    the whole key; anything else goes to the real function unchanged.
    """
    if not all(isinstance(profile.get("yaml"), str) for profile in documents):
        return _real_document_rules(documents)
    key = tuple(
        (
            str(profile.get("display_name") or profile.get("key") or "Profile"),
            profile["yaml"],
        )
        for profile in documents
    )
    return deepcopy(_cached_rules(key))


@cache
def _cached_rules(
    documents: tuple[tuple[str, str], ...],
) -> tuple[list[profile_discovery_runtime.Rule], list[str]]:
    return _real_document_rules(
        [{"display_name": label, "yaml": text} for label, text in documents]
    )


@pytest.fixture(autouse=True)
def _stock_profiles_parsed_once(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Parse the shipped profiles and their discovery rules once per worker.

    Every integration setup reads the same packaged YAML four times with the
    pure-Python parser, which was a third of a loaded entry's setup. Each worker
    still runs the real parser over the real files once and hands every test its
    own copy, so a test that mutates what it gets cannot affect another. The
    cost budgets measure the real parses, so they do every one.
    """
    if request.path.name in ("test_startup_cost.py", "test_steady_state_cost.py"):
        return
    monkeypatch.setattr(profile_library, "_stock", lambda: deepcopy(_stock_profiles()))
    monkeypatch.setattr(profile_discovery_runtime, "_document_rules", _rules_of)


@pytest.fixture
def hass_config_dir(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Give every test its own config directory.

    The fixture default is one directory inside the installed test package,
    shared by every process, so parallel workers deleted each other's
    `.storage` files. Stored state left there by earlier runs is not copied.
    """
    path = tmp_path_factory.mktemp("hass_config")
    # pytest-homeassistant (Home Assistant 2026.11) points this at the project's
    # own tests/testing_config, which this project does not have.
    if Path(source := get_test_config_dir()).is_dir():
        copytree(
            source,
            path,
            symlinks=True,
            dirs_exist_ok=True,
            ignore=ignore_patterns(".storage"),
        )
    return str(path)


@pytest.fixture
def hass_storage(hass_storage: dict[str, Any]) -> Generator[dict[str, Any]]:
    """Keep conditional report saves on the fixture's in-memory backend.

    That backend has no file to rename. The real storage tests override this
    fixture to exercise the atomic rename in their own config directories.
    """

    async def save_if_current(
        store: failure_store._AcknowledgedStore,
        data: dict[str, Any],
        when: Callable[[], bool],
    ) -> bool:
        if not when():
            return False
        await store.async_save(data)
        return True

    with patch.object(
        failure_store._AcknowledgedStore, "async_save_if_current", save_if_current
    ):
        yield hass_storage


@pytest.fixture
def fill_disk(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Make direct saves of a key raise, as Core 2027.1 does on a full disk.

    Standing in for the raise here keeps the older supported Cores, which log it,
    testing the same promise.
    """

    def fill(key: str) -> None:
        save = Store.async_save

        async def full(self: Store[Any], data: Any) -> None:
            if self.key.startswith(key):
                raise WriteError(f"controlled full disk for {self.key}")
            await save(self, data)

        monkeypatch.setattr(Store, "async_save", full)

    return fill


@pytest.fixture
def load_registries(request: pytest.FixtureRequest) -> bool:
    """Only tests that ask for Core, directly or via a fixture, need registries."""
    return "hass" in request.fixturenames


@pytest.fixture(autouse=True)
def _enable_custom_integrations(request: pytest.FixtureRequest) -> None:
    """Keep Core's loop, time zone and teardown checks in every test."""
    # A static dependency here adds hass to every test's fixture list.
    # Request it after load_registries can see the test's own dependencies.
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture(autouse=True)
def _prerelease_panel_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a pre-release Panel Assistant unless a test says otherwise.

    The update fixtures offer pre-release panel builds. Pin the channel
    independently of the manifest and set a stable version in channel tests.
    """
    monkeypatch.setattr(update_policy, "INTEGRATION_VERSION", "0.0.0-test")


@pytest.fixture(autouse=True)
def _no_stable_release_from_github(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Generator[None]:
    """Know of no stable release unless a test serves one.

    Every panel set up would otherwise open a real socket to GitHub. The LAN
    update tests serve a signed release over a fake GitHub instead.
    """
    if request.path.name not in (
        "test_lan_staged_update.py",
        "test_session_first.py",
        "test_session_update.py",
        "test_steady_state_cost.py",
        "test_upgrade_from_released.py",
    ) and request.node.name != (
        "test_coordinator_routes_by_package_and_ignores_the_old_app"
    ):
        monkeypatch.setattr(
            feed_coordinator.StableReleaseCoordinator,
            "_async_update_data",
            AsyncMock(return_value=None),
        )
    yield


@pytest.fixture(autouse=True)
def _installer_copy_published(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Every release's installer copy exists unless a test serves the site."""
    if "installer_copy" not in request.node.name:
        monkeypatch.setattr(
            browser_panel, "_async_copy_missing", AsyncMock(return_value=False)
        )


@pytest.fixture(autouse=True)
def _stub_panel_update_operation_in_lifecycle_tests(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Generator[None]:
    """Keep lifecycle tests on their declared local panel fixtures."""
    # Both of these exercise the real client contract rather than a flow that
    # merely needs a panel to answer, so stubbing it out would test the stub.
    if request.path.name not in {
        "test_client.py",
        "test_ha_url.py",
        "test_upgrade_from_released.py",
    }:
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_panel_install_status",
            AsyncMock(return_value=PanelInstallStatus(running=False, component="")),
        )
        # A found panel reports its setup as done unless a test says otherwise.
        monkeypatch.setattr(
            HaPaneldClient, "async_get_setup_complete", AsyncMock(return_value=True)
        )
        # The same default in the richer form the handover path reads: setup done,
        # so nothing is handed over. Stubbed for the same reason as its sibling —
        # otherwise every install and adoption test would open a real socket to
        # ask a panel that is not there. The handover's own tests override it.
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_setup_state",
            AsyncMock(return_value=PanelSetupState(complete=True)),
        )
        # Reachability is answered locally; only its own tests open that path.
        monkeypatch.setattr(
            config_flow, "_async_host_answers", AsyncMock(return_value=True)
        )
    yield


@pytest.fixture(autouse=True)
def _no_saved_foreign_account_unless_served(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Existing lifecycle fixtures have no saved account to inspect over HTTP.

    The account advisory's own tests serve the real config and identity
    endpoints; unrelated entry-creation tests retain their declared panel
    fixtures instead of opening an undeclared socket after adding an entry.
    """
    if request.path.name not in {
        "test_client.py",
        "test_ha_url.py",
        "test_foreign_ha.py",
        "test_upgrade_from_released.py",
    }:
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_configured_ha_url",
            AsyncMock(return_value=None),
        )


@pytest.fixture(autouse=True)
def _profile_following_only_with_its_native_endpoint(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Keep automatic profile reads inside their declared panel boundary.

    Protocol and profile transaction fixtures answer only the operations they
    exercise. The background owner otherwise adds a catalogue request to every
    managing session, consuming those fixtures' next expected request.
    Runtime tests serve that catalogue and exercise the actual startup owner.
    Worker tests construct their own real owner; only runtime construction is
    replaced here, so their convergence and native Auto checks stay intact.
    """
    if request.path.name not in (
        "test_profile_runtime.py",
        "test_upgrade_from_released.py",
    ):
        from custom_components.panel_assistant import profile_runtime

        monkeypatch.setattr(
            profile_runtime,
            "ProfileConvergence",
            MagicMock(return_value=MagicMock(spec=profile_runtime.ProfileConvergence)),
        )


@pytest.fixture(autouse=True)
def _panel_messages_are_the_shared_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None]:
    """Fail a test in which Panel Assistant sends a panel an unlisted message."""
    found = connection_messages.watch(monkeypatch)
    yield
    assert found == [], "not in tests/fixtures/connection_messages_v5.json"


def _stand_ins() -> set[str]:
    """What tests have put in the place of Panel Assistant's own code."""

    def ours(value: Any) -> bool:
        module = getattr(getattr(value, "__func__", value), "__module__", None)
        return isinstance(value, NonCallableMock) or str(module).startswith("tests.")

    return {
        f"{holder.__name__}.{name}"
        for key, module in list(sys.modules.items())
        if key.startswith("custom_components.panel_assistant")
        for holder in (
            module,
            *(
                held
                for held in vars(module).values()
                if isinstance(held, type) and held.__module__ == key
            ),
        )
        for name, value in list(vars(holder).items())
        if ours(value)
    }


@pytest.fixture(scope="module", autouse=True)
def _panel_assistant_is_itself_again() -> Generator[None]:
    """Fail a file that leaves a stand-in behind, which later files would meet.

    A fixture that uses patch() where its tests use monkeypatch does that: pytest
    undoes monkeypatch last, which puts the fixture's stand-in back.
    """
    before = _stand_ins()
    yield
    assert _stand_ins() <= before


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(
    call: pytest.CallInfo[None],
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Fail the test after which Home Assistant has blamed Panel Assistant.

    On the report of its teardown, which also covers what the fixtures log as
    they end, a teardown that fails by itself and a test expected to fail. A
    deprecated import fails the first test each worker runs.
    """
    report = yield
    if call.when == "teardown" and CORE_DEPRECATIONS.found:
        found = "\n".join(CORE_DEPRECATIONS.found)
        CORE_DEPRECATIONS.found.clear()
        report.outcome = "failed"
        report.longrepr = (
            f"Home Assistant blames Panel Assistant:\n{found}\n{report.longrepr or ''}"
        )
        if hasattr(report, "wasxfail"):
            del report.wasxfail
    return report


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        default=None,
        help="run one part of the suite, as INDEX/COUNT (1/2 and 2/2 cover every test)",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Keep every COUNT-th test from INDEX, in collection order.

    Taking tests in turn spreads each file and each parametrized test, which
    is where the slow ones sit, evenly across the parts.
    """
    shard = config.getoption("--shard")
    if not shard:
        return
    index, count = (int(part) for part in shard.split("/"))
    if not 1 <= index <= count:
        raise pytest.UsageError(f"--shard {shard}: INDEX must be 1 to COUNT")
    keep = [item for n, item in enumerate(items) if n % count == index - 1]
    config.hook.pytest_deselected(
        items=[item for n, item in enumerate(items) if n % count != index - 1]
    )
    items[:] = keep
