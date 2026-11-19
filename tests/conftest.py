"""Shared pytest fixtures for ha-paneld."""

import asyncio.constants
import linecache
import traceback
from collections.abc import Generator, Sequence
from copy import deepcopy
from functools import cache
from pathlib import Path
from shutil import copytree, ignore_patterns
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import get_test_config_dir

# Pin the Home Assistant test client whatever order pytest loads its plugins in:
# pytest-aiohttp's own fixture freezes the router, so views set up later fail.
from pytest_homeassistant_custom_component.plugins import (  # noqa: F401
    aiohttp_client,
)

from custom_components.panel_assistant import (
    browser_panel,
    config_flow,
    feed_coordinator,
    profile_discovery_runtime,
    profile_library,
    update_policy,
)
from custom_components.panel_assistant.client import (
    HaPaneldClient,
    PanelInstallStatus,
    PanelSetupState,
)


class _TracebackLinecache:
    """linecache for the traceback module, minus the per-frame source mtime check.

    Source files do not change while the suite runs, so re-stating every file
    of every captured stack frame only costs time.
    """

    def __getattr__(self, name: str) -> Any:
        return getattr(linecache, name)

    @staticmethod
    def checkcache(filename: str | None = None) -> None:
        return None


# Home Assistant's test plugin runs every test with the event loop in debug
# mode, which catches loop calls from the wrong thread and coroutines never
# awaited; that stays on. Its cost was the creation stack each future and task
# records: asyncio's own handles stop at DEBUG_STACK_DEPTH frames, but CPython's
# C futures call traceback.extract_stack() with no limit and took every frame
# of pytest's deep stack (as do aiohttp's debug-mode sessions and responses).
# They now keep the same innermost frames handles keep, so a "created at"
# location reads as before.
traceback.extract_stack.__defaults__ = (None, asyncio.constants.DEBUG_STACK_DEPTH)
traceback.linecache = _TracebackLinecache()  # type: ignore[assignment]


@pytest.fixture(autouse=True)
def _no_multicast_sockets(mock_async_zeroconf: object) -> Generator[None]:
    """Keep HA's zeroconf dependency at the declared test network boundary.

    Discovery tests supply service announcements explicitly. Loading a panel
    config flow must not bind a real multicast socket on the test runner.
    """
    browser = MagicMock()
    browser.async_cancel = AsyncMock()
    with patch(
        "custom_components.panel_assistant.profile_discovery_runtime.AsyncServiceBrowser",
        return_value=browser,
    ):
        yield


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
    start-cost budget measures a real setup, so it parses every time.
    """
    if request.path.name == "test_startup_cost.py":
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


@pytest.fixture(autouse=True)
def _enable_custom_integrations(
    enable_custom_integrations: None,
) -> Generator[None]:
    """Allow Home Assistant to load the integration under test."""
    yield


@pytest.fixture(autouse=True)
def _prerelease_panel_assistant(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a pre-release Panel Assistant unless a test says otherwise.

    The update fixtures offer pre-release panel builds, which a stable Panel
    Assistant admits only on a panel's opt-in. Pinning the channel here keeps the
    suite independent of the release being numbered; the stable channel has its
    own tests that set the version explicitly.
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
    if request.path.name not in {"test_client.py", "test_ha_url.py"}:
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


#: Tests of the update route itself, which serve or mock the panel's answer.
_UPDATE_ROUTE_TESTS = frozenset(
    {
        "test_client.py",
        "test_feed_update.py",
        "test_install_executor.py",
        "test_lan_staged_update.py",
        "test_no_update_route_behaviour.py",
        "test_no_update_route_repair.py",
        "test_update.py",
        "test_update_adb_route.py",
        "test_update_candidate_selection.py",
        "test_update_failure_repairs.py",
    }
)


@pytest.fixture(autouse=True)
def _panel_installs_its_own_updates(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Generator[None]:
    """Answer the update entity's route check locally.

    Every poll of a loaded panel asks whether it can install its own updates;
    unanswered, that opens a real socket, and then an ADB probe, to a panel
    that is not there.
    """
    if request.path.name not in _UPDATE_ROUTE_TESTS:
        monkeypatch.setattr(
            HaPaneldClient,
            "async_get_legacy_install_capability",
            AsyncMock(return_value=True),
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
    if request.path.name != "test_profile_runtime.py":
        from custom_components.panel_assistant import profile_runtime

        monkeypatch.setattr(
            profile_runtime,
            "ProfileConvergence",
            MagicMock(return_value=MagicMock(spec=profile_runtime.ProfileConvergence)),
        )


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
