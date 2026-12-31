"""Constants for the ha-paneld integration."""

import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Final

from yarl import URL

from .build import INTEGRATION_BUILD

DOMAIN = "panel_assistant"
# When this code was first imported in this Home Assistant run: the package
# imports this module before any of its config flows can add a panel, so a
# panel added since was added in this run (panel_updates' new-install test).
LOADED_AT: float = time.time()
# One definition of this integration's public version: its own manifest.
INTEGRATION_VERSION: str = json.loads(
    (Path(__file__).parent / "manifest.json").read_text(encoding="utf-8")
)["version"]

# The native transport range this running integration can serve. Protocol 5 is
# the first without MQTT: an app that speaks only 4 or older is refused, told
# that it needs app 1.0.0-rc1, the first release speaking 5, and offered it.
PROTOCOL_MIN = 5
PROTOCOL_MAX = 5
REQUIRED_APP_VERSION = "1.0.0-rc1"
# The app build released with this Panel Assistant (version name, versionCode),
# which "Update panels automatically" installs. Set by the release that pairs
# the two; None, as between releases, installs nothing automatically.
PAIRED_APP: tuple[str, int] | None = ("1.1.0-rc2", 93640)

# Every outward link goes through the site's own redirect rather than a page
# path, so pages can move. The version and build travel with it, so a later
# site can route an older Panel Assistant somewhere that still makes sense.
_HELP_REDIRECT = "https://panel-assistant.io/go/"


def help_url(topic: str, **parameters: str) -> str:
    """Return the site redirect for one help topic, stamped with this version."""
    query = {"v": INTEGRATION_VERSION, "build": str(INTEGRATION_BUILD), **parameters}
    return str(URL(_HELP_REDIRECT + topic).with_query(query))


def help_address(topic: str) -> str:
    """Return the same redirect as an address a person can type."""
    return _HELP_REDIRECT.removeprefix("https://") + topic


# Every install failure names one page: as a link where Home Assistant renders
# markdown (an abort), as a readable address where it shows plain text (a form
# error).
INSTALL_RECOVERY_PLACEHOLDERS = {
    "recovery_url": help_url("install-recovery"),
    "recovery_address": help_address("install-recovery"),
}


# One definition of where the panel app is published. The repository moved to
# the organisation in 2026, and GitHub redirects the old path indefinitely, but
# nothing here relies on that redirect.
ANDROID_REPOSITORY = "panel-assistant/android"
ANDROID_RELEASES_API = f"https://api.github.com/repos/{ANDROID_REPOSITORY}/releases"
ANDROID_RELEASE_DOWNLOAD_ROOT = (
    f"https://github.com/{ANDROID_REPOSITORY}/releases/download"
)

DEFAULT_PORT = 8888
DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)
DEFAULT_TIMEOUT_SECONDS = 5
MAX_HEALTH_RESPONSE_BYTES = 1024
MAX_STATUS_RESPONSE_BYTES = 64 * 1024
MAX_INSTALL_RESPONSE_BYTES = 1024
# Transfer limits shared by every update carrier, LAN HTTP and native session.
MAX_BACKUP_BYTES = 64 * 1024 * 1024
BACKUP_TIMEOUT_SECONDS = 120.0
# The panel allows 600 s to receive an upload; stop just after it gives up.
APK_STAGE_TIMEOUT_SECONDS = 630.0
MAX_STATUS_WARNINGS = 32
MAX_STATUS_CAPABILITIES = 32
MAX_STATUS_REASON_CODES = 32
MAX_STATUS_WARNING_LENGTH = 2048
MAX_STATUS_TOKEN_LENGTH = 128
MAX_STATUS_FAULT_DETAIL_LENGTH = 40
MAX_STATUS_INTEGER = 2**63 - 1
MIN_ANDROID_INTEGER = -(2**31)
MAX_ANDROID_INTEGER = 2**31 - 1
MAX_ZIGBEE_CPU_PERCENT = 1000

HAND_BACK_HOME_PATH = "/api/v1/hand-back-home"
HEALTH_PATH = "/api/v1/health"
STATUS_PATH = "/api/v1/status"
INSTALL_STATUS_PATH = "/api/v1/install/status"
APK_STAGE_PATH = "/api/v1/install/apk"
APK_COMMIT_PATH = "/api/v1/install/apk/commit"
APK_DISCARD_PATH = "/api/v1/install/apk/discard"
BACKUP_PATH = "/api/v1/backup"
DIAG_PATH = "/api/v1/diag"
SETUP_PATH = "/api/v1/setup"
DISPLAY_PATH = "/api/v1/display"
# The panel's own settings endpoint. This integration writes exactly one thing to
# it: the Home Assistant address a newly installed or adopted panel should use,
# for the panel to verify from its own network before accepting.
CONFIG_PATH = "/api/v1/config"

# The Home Assistant user a panel's native transport session is bound to. The
# first live account the panel signs in as records it, and only an
# administrator's Repairs confirmation changes it; the entry's identity does not
# change.
CONF_TRANSPORT_USER_ID = "transport_user_id"
# The verified installation identity eligible for first-setup account handoff.
CONF_LOCAL_ACCOUNT_SETUP_DID = "local_account_setup_did"
CONF_LOCAL_ACCOUNT_REFRESH_ID = "local_account_refresh_id"
CONF_REST_API_FALLBACK = "rest_api_fallback"
CONF_SESSION_WRITES = "session_writes"
# The entry option that chose who owned a panel's entities while MQTT could.
# Nothing reads it; the entry migration to minor version 2 drops it.
CONF_AUTHORITY = "authority"
# Off: a voice turn leaves the other media players in the panel's area alone.
CONF_DUCK_PLAYERS = "duck_players"
# Off: a reply that asks something back does not open the microphone again.
CONF_FOLLOW_UP = "assist_follow_up"
# Owner choice for Shelly's floating launcher buttons ("hidden" default or "shown").
CONF_SHELLY_OVERLAY = "shelly_overlay"
# Last observed appops mode for cloud.shelly.stargate SYSTEM_ALERT_WINDOW on this panel.
CONF_SHELLY_OVERLAY_STATE = "shelly_overlay_state"
# How many minutes a finished timer rings when nobody stops it: by default about
# as long as the Voice Preview Edition.
CONF_TIMER_RING_MINUTES = "timer_ring_minutes"
DEFAULT_TIMER_RING_MINUTES = 15
# Per-panel labels for on-board relay buttons shown while Home Assistant is
# unreachable, keyed by 1-based relay index string ("1", "2", ...).
CONF_RELAY_LABELS = "relay_labels"
MAX_RELAY_LABELS = 16
MAX_RELAY_LABEL_LENGTH = 64
# The entry data key holding the record Panel Assistant 0.9.0 and earlier wrote
# when they moved a panel's entities off MQTT: which entities moved, and whether
# the move completed. Only read now.
CONF_CUTOVER = "cutover"
# The installed build that last had the device setup pass (the device admin
# claim and the vendor setup, see device_setup.py): {"did", "package",
# "version_code", "root"}. Only its root flag is read afterwards, by the poll's
# recovery restart. DEVICE_SETUP_ADOPT marks an entry from before this record
# existed, whose panel was set up on every start.
CONF_DEVICE_SETUP = "device_setup"
DEVICE_SETUP_ADOPT = "adopt"
# Set only by an operation the owner started, an install ("install") or an
# update ("update"), and removed when its device setup pass finishes. An entry
# without it never gets the pass unless the owner confirms its Repair.
CONF_DEVICE_SETUP_OWED = "device_setup_owed"
# The last try of the newest pass that did not finish, kept beside the marker
# above so the Repair's report still has it after a restart: {"at", "trigger",
# "step", "route", "reason"} and what Android answered. Only ever reported.
CONF_DEVICE_SETUP_LAST_TRY = "device_setup_last_try"
# The build of an update whose Repair the owner cleared before Home Assistant
# confirmed it: {"target_version", "observed_before"}, as its failure report
# saved them. The pass that update owes waits until the panel runs that build.
CONF_DEVICE_SETUP_AWAITS = "device_setup_awaits"
# The WebView transaction (its request id) the panel reported when the owner
# cleared a Repair for an unfinished WebView step alone. That transaction does
# not raise the Repair again; any other one does.
CONF_WEBVIEW_DISMISSED = "webview_dismissed"
# The physical target bound to the entry when the owner confirms removal.
CONF_REMOVAL_TARGET = "removal_target"
# Durable mirror of the panel's bounded WebView rollback ownership record,
# retained across app uninstall until Remove from this panel settles rollback.
CONF_WEBVIEW_OWNERSHIP = "webview_ownership"
# Set together, only when an install Panel Assistant ran succeeds, and each
# cleared once its default from the panel's previous setup is applied: the
# card's Area and the offer of left-over apps. Updates and skips never set them.
CONF_INSTALL_AREA_PENDING = "install_area_pending"
CONF_INSTALL_APPS_PENDING = "install_apps_pending"


def update_unique_id(entry_id: str) -> str:
    """Return the registry unique ID of an entry's ha-paneld update entity."""
    return f"{entry_id}_update"


#: The config flow source the browser USB installer's handover starts, adding
#: the panel it installed.
SOURCE_USB_INSTALL = "usb_install"

SETTING_HA_TRUSTED_CERTIFICATES: Final = "ha_trusted_certificates"

# How long a panel may answer polls without a session before it is reported as
# not signed in: a fresh install signs in within this, and a restart reconnects.
# It also applies again from the moment a once-connected panel's session ends:
# twice the app's reconnect backoff ceiling, so a panel whose path to Home
# Assistant works has always reconnected before it.
NOT_SIGNED_IN_GRACE = timedelta(minutes=2)

_SETUP_POLL_SECONDS = 3

_SETUP_WATCH_SECONDS = 60 * 60
