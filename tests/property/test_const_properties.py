"""Property tests for ``custom_components/panel_assistant/const.py``.

Covers ``help_url`` (the stamped site redirect), ``update_unique_id`` and the
internal consistency of the module's published constants (protocol range,
integer bounds, endpoint paths, install-recovery placeholders).
"""

import string
from urllib.parse import parse_qs, urlsplit

from hypothesis import given
from hypothesis import strategies as st

from custom_components.panel_assistant import const
from custom_components.panel_assistant.build import INTEGRATION_BUILD

_SLUG = st.text(
    alphabet=string.ascii_lowercase + string.digits + "-_", min_size=1, max_size=30
)
_PARAM_NAME = st.text(
    alphabet=string.ascii_lowercase + "_", min_size=1, max_size=12
).filter(lambda n: n not in {"v", "build"})
_PARAM_VALUE = st.text(max_size=40)


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


@given(topic=_SLUG, params=st.dictionaries(_PARAM_NAME, _PARAM_VALUE, max_size=5))
def test_help_url_round_trips_topic_and_parameters(topic, params):
    """help_url sends every parameter, unchanged, through the site's /go/ redirect.

    Promised by help_url's docstring and the _HELP_REDIRECT comment in const.py.
    """
    parts = urlsplit(const.help_url(topic, **params))
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https",
        "panel-assistant.io",
        f"/go/{topic}",
    )
    query = _query(const.help_url(topic, **params))
    for name, value in params.items():
        assert query[name] == [value]


@given(topic=_SLUG, params=st.dictionaries(_PARAM_NAME, _PARAM_VALUE, max_size=5))
def test_help_url_is_stamped_with_version_and_build(topic, params):
    """Every help link carries this integration's version and build exactly once.

    Promised by the _HELP_REDIRECT comment and help_url's docstring in const.py.
    """
    query = _query(const.help_url(topic, **params))
    assert query["v"] == [const.INTEGRATION_VERSION]
    assert query["build"] == [str(INTEGRATION_BUILD)]


def test_install_recovery_placeholders_name_the_same_page():
    """The link and the readable address of the install-recovery page agree.

    Promised by the INSTALL_RECOVERY_PLACEHOLDERS comment in const.py.
    """
    link = urlsplit(const.INSTALL_RECOVERY_PLACEHOLDERS["recovery_url"])
    address = const.INSTALL_RECOVERY_PLACEHOLDERS["recovery_address"]
    assert address == f"{link.netloc}{link.path}"
    assert "://" not in address


@given(entry_id=st.text(min_size=1, max_size=40))
def test_update_unique_id_is_injective_and_keeps_the_entry_id(entry_id):
    """update_unique_id embeds the entry id, so distinct entries never collide.

    Promised by update_unique_id's docstring (a per-entry registry unique ID).
    """
    unique_id = const.update_unique_id(entry_id)
    assert unique_id.endswith("_update")
    assert unique_id.removesuffix("_update") == entry_id
    assert const.update_unique_id(entry_id + "x") != unique_id


def test_published_constants_are_internally_consistent():
    """Ranges and bounds the module publishes must be well formed.

    Promised by the protocol-range comment and the integer bound names in const.py.
    """
    assert const.PROTOCOL_MIN <= const.PROTOCOL_MAX
    assert const.MIN_ANDROID_INTEGER == -(2**31)
    assert const.MAX_ANDROID_INTEGER == 2**31 - 1
    assert const.MAX_ANDROID_INTEGER < const.MAX_STATUS_INTEGER
    assert const.APK_STAGE_TIMEOUT_SECONDS > 600
    for path in (
        const.HEALTH_PATH,
        const.STATUS_PATH,
        const.INSTALL_STATUS_PATH,
        const.APK_STAGE_PATH,
        const.APK_COMMIT_PATH,
        const.APK_DISCARD_PATH,
        const.BACKUP_PATH,
        const.DIAG_PATH,
        const.SETUP_PATH,
        const.DISPLAY_PATH,
        const.CONFIG_PATH,
        const.HAND_BACK_HOME_PATH,
    ):
        assert path.startswith("/api/v1/")
    assert const.ANDROID_RELEASES_API.endswith(f"{const.ANDROID_REPOSITORY}/releases")
    assert const.ANDROID_RELEASE_DOWNLOAD_ROOT.endswith(
        f"{const.ANDROID_REPOSITORY}/releases/download"
    )
