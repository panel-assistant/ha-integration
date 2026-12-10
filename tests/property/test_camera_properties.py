"""Property tests for the panel camera entity's pure gating rules.

Covers ``custom_components/panel_assistant/camera.py``: availability gating,
``is_on`` strictness, the streaming feature flag, the RTSP source URL and the
media-generation bump on observation. The entity is built without Home
Assistant; its session and base availability are plain fakes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from homeassistant.components.camera import CameraEntityFeature
from homeassistant.helpers.entity import EntityPlatformState
from hypothesis import given
from hypothesis import strategies as st
from yarl import URL

from custom_components.panel_assistant.camera import NativeCamera
from custom_components.panel_assistant.native import NativeEntity

hosts = st.one_of(
    st.ip_addresses(v=4).map(str),
    st.from_regex(r"[a-z][a-z0-9]{0,10}(\.[a-z][a-z0-9]{0,8}){0,2}", fullmatch=True),
)
states = st.sampled_from(list(EntityPlatformState))
values = st.one_of(
    st.none(), st.booleans(), st.integers(-2, 2), st.text(max_size=4), st.floats()
)


class _Cam(NativeCamera):
    """Camera whose inputs are plain attributes."""

    session = None  # type: ignore[assignment]
    reported_value = None  # type: ignore[assignment]


def _make(state, session, value, base, host="192.168.1.5"):
    cam = object.__new__(_Cam)
    cam._platform_state = state
    cam.session = session
    cam.reported_value = value
    cam._media_generation = 0
    cam.stream = None
    cam._entry = SimpleNamespace(
        runtime_data=SimpleNamespace(
            client=SimpleNamespace(
                address=SimpleNamespace(host=host, base_url=f"http://{host}:8888")
            )
        )
    )
    return cam, patch.object(
        NativeEntity, "available", new_callable=PropertyMock, return_value=base
    )


sessions = st.one_of(
    st.none(), st.booleans().map(lambda b: SimpleNamespace(full_sync_complete=b))
)


@given(states, sessions, values, st.booleans())
def test_available_requires_every_condition(state, session, value, base):
    """Camera media is available only for a live, synced, non-removed session.

    Promised by NativeCamera.available.
    """
    cam, p = _make(state, session, value, base)
    with p:
        expected = (
            state is not EntityPlatformState.REMOVED
            and session is not None
            and session.full_sync_complete
            and base
        )
        assert cam.available is expected


@given(values)
def test_is_on_only_for_true(value):
    """Only a reported True means on; truthy look-alikes do not.

    Promised by NativeCamera.is_on.
    """
    cam, _ = _make(EntityPlatformState.ADDED, None, value, True)
    assert cam.is_on is (value is True)


@given(states, sessions, values, st.booleans())
def test_features_stream_only_when_available_and_on(state, session, value, base):
    """ON_OFF is always offered; STREAM only while available and on.

    Promised by NativeCamera.supported_features.
    """
    cam, p = _make(state, session, value, base)
    with p:
        features = cam.supported_features
        assert CameraEntityFeature.ON_OFF in features
        live = cam.available and cam.is_on
        assert (CameraEntityFeature.STREAM in features) is live


@given(
    st.one_of(states, st.just(EntityPlatformState.ADDED)),
    st.one_of(sessions, st.just(SimpleNamespace(full_sync_complete=True))),
    st.one_of(values, st.just(True)),
    st.one_of(st.booleans(), st.just(True)),
    hosts,
)
def test_stream_source_is_panel_rtsp_or_none(state, session, value, base, host):
    """The source is rtsp://<panel host>:8554/live while live, otherwise None.

    Promised by NativeCamera.stream_source.
    """
    cam, p = _make(state, session, value, base, host)
    with p:
        source = asyncio.run(cam.stream_source())
        if cam.available and cam.is_on:
            url = URL(source)
            assert (url.scheme, url.host, url.port, url.path) == (
                "rtsp",
                host,
                8554,
                "/live",
            )
        else:
            assert source is None


@given(states, sessions, values, st.booleans())
def test_observation_invalidates_media_exactly_when_not_live(
    state, session, value, base
):
    """An observation bumps the media generation iff the camera is not live.

    Promised by NativeCamera.handle_observation and _media_identity.
    """
    cam, p = _make(state, session, value, base)
    with p:
        live = cam.available and cam.is_on
        before = cam._media_identity()
        cam.handle_observation()
        after = cam._media_identity()
        assert cam._media_generation == (0 if live else 1)
        assert (before == after) is live
