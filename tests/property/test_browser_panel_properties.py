"""Property tests for the plain-value surface of the browser panel registration.

Covers which installer copy the USB panel is told to open (``_async_installer_url``
and ``_async_copy_missing``) and the retry contract of
``async_register_browser_panel`` (each registration step runs once, however many
times a failed attempt is retried), all against plain fake objects.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.panel_assistant import browser_panel as mod


class _Response:
    def __init__(self, status):
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    """A session whose ``head`` answers a status or raises, and counts calls."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = 0

    def head(self, url, timeout=None):
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return _Response(self.outcome)


_errors = st.sampled_from(
    [aiohttp.ClientError(), aiohttp.ClientConnectionError(), TimeoutError()]
)
_statuses = st.sampled_from([404, 403, 405, 410]) | st.integers(100, 599)


def _run(coro):
    return asyncio.run(coro)


def _copy_missing(outcome):
    session = _Session(outcome)
    with patch.object(mod, "async_get_clientsession", return_value=session):
        return _run(mod._async_copy_missing(object(), "https://x.test/1/")), session


@given(_statuses)
def test_installer_copy_is_missing_only_on_a_definite_404(status):
    """``_async_copy_missing`` answers True exactly when the site says 404."""
    missing, _ = _copy_missing(status)
    assert missing is (status == 404)


@given(_errors)
def test_installer_copy_unreachable_site_is_not_missing(error):
    """A network error or timeout is never read as "the copy does not exist"."""
    missing, _ = _copy_missing(error)
    assert missing is False


@given(_statuses | _errors)
def test_installer_copy_default_url_falls_back_only_on_a_404(outcome):
    """The release copy is opened unless the site definitely answers 404.

    Promised by the ``_async_installer_url`` docstring: only a definite 404 falls
    back to the published root; a check that cannot reach the site changes nothing.
    """
    session = _Session(outcome)
    with patch.object(mod, "async_get_clientsession", return_value=session):
        url = _run(mod._async_installer_url(object()))
    expected = (
        mod.PUBLISHED_INSTALLER_ROOT if outcome == 404 else mod.DEFAULT_INSTALLER_URL
    )
    assert url == expected
    assert session.calls == 1


@given(
    st.sampled_from(["http://localhost:8123/", "https://self.example/inst/", ""]),
    _statuses | _errors,
)
def test_installer_copy_overridden_url_is_returned_untouched_without_a_request(
    custom, outcome
):
    """A self-hosted installer address is returned as is and the site is not asked.

    Promised by the comment above ``INSTALLER_URL`` and the guard in
    ``_async_installer_url`` (only the default address is probed).
    """
    session = _Session(outcome)
    with (
        patch.object(mod, "INSTALLER_URL", custom),
        patch.object(mod, "async_get_clientsession", return_value=session),
    ):
        url = _run(mod._async_installer_url(object()))
    assert url == custom
    assert session.calls == 0


_STEPS = ["view", "scripts", "static", "panel", "sidebar"]


class _Http:
    def __init__(self, log, fail):
        self.log, self.fail = log, fail

    def register_view(self, view):
        self._step("scripts" if isinstance(view, mod._ScriptView) else "view")

    async def async_register_static_paths(self, paths):
        self._step("static")

    def _step(self, name):
        self.log.append(name)
        if self.fail.get(name, 0) > 0:
            self.fail[name] -= 1
            raise RuntimeError(name)


@settings(max_examples=40)
@given(
    st.fixed_dictionaries(
        {name: st.integers(min_value=0, max_value=2) for name in _STEPS}
    )
)
def test_retries_run_each_registration_step_once_and_end_complete(failures):
    """A failed registration can be retried and no completed step repeats.

    Promised by the ``_Registration`` docstring: successful steps are retained
    across concurrent calls and retries, so each step succeeds exactly once.
    """
    log: list[str] = []
    fail = dict(failures)
    http = _Http(log, fail)

    async def executor_job(job, *args):
        return job(*args)

    hass = SimpleNamespace(data={}, http=http, async_add_executor_job=executor_job)

    async def panel(hass_, **kwargs):
        name = (
            "sidebar"
            if kwargs["frontend_url_path"] == mod.SIDEBAR_PANEL_PATH
            else "panel"
        )
        http._step(name)

    async def go():
        for _ in range(sum(failures.values()) + 1):
            try:
                await mod.async_register_browser_panel(hass)
            except RuntimeError:
                continue
            return True
        return False

    with (
        patch.object(mod, "EmbedView", lambda h: object()),
        patch.object(mod, "_register_commands", lambda h: None),
        patch.object(mod, "_read_scripts", lambda folder: {}),
        patch.object(mod.panel_custom, "async_register_panel", panel),
        patch.object(mod, "StaticPathConfig", lambda *a, **k: None),
    ):
        assert _run(go())
        before = list(log)
        _run(mod.async_register_browser_panel(hass))
    registration = hass.data[mod.DOMAIN][mod.DATA_BROWSER_PANEL]
    assert all(
        (
            registration.view_registered,
            registration.scripts_registered,
            registration.static_registered,
            registration.panel_registered,
            registration.sidebar_registered,
        )
    )
    assert log == before  # a further call registers nothing
    for name in _STEPS:
        assert log.count(name) == failures[name] + 1
