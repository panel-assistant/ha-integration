"""Observe and explicitly request the panel-owned pinned WebView operation.

The signed Android app owns provider selection, package admission and the
durable transaction. Home Assistant never supplies a URL or APK trust root: it
may carry the file the panel names, whose SHA-256 the panel checks against the
update compiled into it (``webview_supply``).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
from collections.abc import Collection
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import yaml  # type: ignore[import-untyped]

from .client_errors import InvalidResponseError
from .const import CONF_CUTOVER, DOMAIN
from .identity_records import (
    CONF_IDENTITY_PENDING,
    CONF_LEGACY_DID,
    CONF_PREVIOUS_IDENTITY,
    _native_identities,
)
from .profile_schema import FIELDS, field_pattern, field_values
from .runtime import async_get_profile_library
from .webview_ownership import (
    async_mirror_and_ack_webview_ownership,
    parse_webview_ownership,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .client import HaPaneldClient

_LOGGER = logging.getLogger(__name__)
#: The supplied device profiles by id, in order. Read with the module, which Home
#: Assistant imports off its event loop: entities ask for one on every state write.
SUPPLIED_PROFILES: Final = {
    path.stem: path.read_bytes().decode("utf-8")
    for path in sorted(Path(__file__).with_name("device_profiles").glob("*.yaml"))
}
#: How long an install waits for its browser-engine step.
WEBVIEW_STEP_SECONDS = 120
_SHA256 = re.compile(r"[0-9a-f]{64}")
_KNOWN_ABIS = frozenset(field_values("provisioning.software.webview.abis"))
_PACKAGE = field_pattern("provisioning.software.webview.providers")
_MAX_MAJOR = FIELDS["provisioning.software.webview.max_major"]["maximum"]
ACTIVE_STATES = frozenset({"downloading", "verified", "installing"})
ATTENTION_STATES = frozenset({"submitted_unknown", "deferred", "rejected"})
TRANSACTION_STATES = ACTIVE_STATES | ATTENTION_STATES | {"installed"}
# The panel's refusals of a new attempt that a Retry cannot change.
FINAL_REFUSALS = frozenset(
    {
        "current",
        "no_candidate",
        "insufficient_storage",
        "no_install_route",
        "unsupported_install_class",
        "unsupported_sdk",
        "unsupported_abi",
        "different_provider",
        "play_managed",
        "signer_mismatch",
    }
)
# The panel's final refusals that leave its WebView as good as it will get:
# already updated, nothing to install, or kept current by Google Play.
WEBVIEW_ACHIEVED = frozenset({"current", "no_candidate", "play_managed"})


@dataclass(frozen=True, slots=True)
class WebViewPolicy:
    """Profile-declared WebView ABI, provider whitelist and Chromium major ceiling."""

    abis: tuple[str, ...] = ()
    providers: tuple[str, ...] = ()
    max_major: int | None = None

    def admits_package(self, package: str) -> bool:
        """Return whether the panel's profile allows this WebView package."""
        return not self.providers or package in self.providers

    def admits_abis(self, apk_abis: Collection[str]) -> bool:
        """Return whether the APK provides every ABI the panel's profile requires."""
        return not self.abis or set(self.abis).issubset(apk_abis)

    def admits_major(self, major: int | None) -> bool:
        """Return whether the Chromium major stays within the profile ceiling."""
        return self.max_major is None or (
            major is not None and 1 <= major <= self.max_major
        )

    @property
    def is_empty(self) -> bool:
        return not self.abis and not self.providers and self.max_major is None


EMPTY_WEBVIEW_POLICY = WebViewPolicy()
# The panel app's own floor (PanelHealth.MIN_CHROMIUM): the dashboard can stay
# blank in an older WebView.
_MIN_DASHBOARD_CHROMIUM = 110
_ENGINE_VERSION_READS = 5


def parse_chromium_major(version: str | None) -> int | None:
    """Parse the leading Chromium major integer from a version string."""
    if not version:
        return None
    head = version.partition(".")[0]
    if not head.isdigit():
        return None
    major = int(head)
    return major if major > 0 else None


@functools.lru_cache(maxsize=64)
def parse_profile_webview_policy(document: str) -> WebViewPolicy:
    """Read ``provisioning.software.webview`` constraints from one profile YAML."""
    try:
        parsed = yaml.safe_load(document)
    except yaml.YAMLError:
        return EMPTY_WEBVIEW_POLICY
    if not isinstance(parsed, dict):
        return EMPTY_WEBVIEW_POLICY
    provisioning = parsed.get("provisioning")
    software = provisioning.get("software") if isinstance(provisioning, dict) else None
    webview = software.get("webview") if isinstance(software, dict) else None
    if not isinstance(webview, dict):
        return EMPTY_WEBVIEW_POLICY
    raw_abis = webview.get("abis")
    abis = (
        tuple(abi for abi in raw_abis if isinstance(abi, str) and abi in _KNOWN_ABIS)
        if isinstance(raw_abis, list)
        else ()
    )
    raw_providers = webview.get("providers")
    providers = (
        tuple(
            pkg
            for pkg in raw_providers
            if isinstance(pkg, str) and _PACKAGE.fullmatch(pkg) is not None
        )
        if isinstance(raw_providers, list)
        else ()
    )
    raw_major = webview.get("max_major")
    max_major = (
        raw_major if type(raw_major) is int and 1 <= raw_major <= _MAX_MAJOR else None
    )
    return WebViewPolicy(abis=abis, providers=providers, max_major=max_major)


def supplied_profile_yaml(profile_id: str | None) -> str | None:
    """Return Panel Assistant's supplied device profile with this id, if it has one."""
    return None if profile_id is None else SUPPLIED_PROFILES.get(profile_id)


def supplied_webview_policy(profile_id: str | None) -> WebViewPolicy:
    """Read WebView constraints from Panel Assistant's supplied device profile."""
    document = supplied_profile_yaml(profile_id)
    if document is None:
        return EMPTY_WEBVIEW_POLICY
    return parse_profile_webview_policy(document)


def stored_profile_yaml(
    hass: HomeAssistant | None,
    entry_id: str | None,
    profile_id: str | None,
) -> str | None:
    """Return the panel's active profile revision from the library, if stored."""
    if hass is None:
        return None
    library = async_get_profile_library(hass)
    if library is not None:
        return library.yaml_for_entry(entry_id, profile_id)
    return None


def resolve_webview_policy(
    hass: HomeAssistant | None,
    entry_id: str | None,
    profile_id: str | None,
) -> WebViewPolicy:
    """Resolve a panel's WebView policy from the profile library or stock YAML."""
    document = stored_profile_yaml(hass, entry_id, profile_id)
    if document is not None:
        return parse_profile_webview_policy(document)
    return supplied_webview_policy(profile_id)


def abis_compatible(
    supported_abis: Collection[str],
    apk_abis: Collection[str],
    policy: WebViewPolicy = EMPTY_WEBVIEW_POLICY,
) -> bool:
    """Return whether an APK's native ABIs match both the device and its profile."""
    if not apk_abis:
        return False
    if supported_abis:
        if not set(supported_abis).intersection(apk_abis):
            return False
        if "arm64-v8a" in supported_abis and "arm64-v8a" not in apk_abis:
            return False
    return policy.admits_abis(apk_abis)


@dataclass(frozen=True, slots=True)
class WebViewStatus:
    """Small additive projection; no provider URL or mutable install authority."""

    supported: bool
    eligible: bool
    reason: str | None
    candidate_sha256: str | None
    transaction_state: str | None
    transaction_reason: str | None
    request_id: str | None
    # A fixed download or package install failure reported by the panel.
    transaction_cause: str | None = None
    # How Home Assistant's file ended (`fetched`, `unavailable`, `mismatch`);
    # None when none was offered.
    transaction_supplied: str | None = None
    # The panel takes the file from Home Assistant on `webview.install`.
    accepts_blob: bool = False
    candidate_size: int | None = None
    profile_id: str | None = None
    android_sdk: int | None = None
    supported_abis: tuple[str, ...] = ()
    provider_package: str | None = None
    candidate_package: str | None = None
    candidate_abis: tuple[str, ...] = ()
    candidate_version: str | None = None
    candidate_min_sdk: int | None = None
    candidate_max_sdk: int | None = None
    # The Chromium version the provider's own user agent reports.
    provider_engine_version: str | None = None
    # The installed provider's package version and signing certificates.
    provider_version: str | None = None
    provider_signers: tuple[str, ...] = ()
    # The engine the panel app bundles to draw the dashboard, when it has one.
    renderer_engine: str | None = None
    renderer_version: str | None = None
    # Bounded rollback ownership record projected by the panel app (schema v1).
    ownership: dict[str, Any] | None = None
    # The app found that its WebView is missing, or cannot open any dashboard.
    bridge_unavailable: bool = False

    @property
    def dashboard_engine(self) -> tuple[str, str | None]:
        """The engine that draws the dashboard, and its version.

        A bundled engine draws it when the panel reports one; otherwise the
        system WebView (Chromium) does.
        """
        if self.renderer_engine is not None:
            return self.renderer_engine, self.renderer_version
        return "chromium", self.provider_engine_version

    @property
    def shows_dashboard(self) -> bool | None:
        """Whether the WebView can show the dashboard; None while that is unread.

        Only the engine's own version counts: a replaced WebView can carry the
        package version of the one before.
        """
        if self.bridge_unavailable:
            return False
        major = parse_chromium_major(self.provider_engine_version)
        return None if major is None else major >= _MIN_DASHBOARD_CHROMIUM

    @property
    def refused(self) -> bool:
        """The panel will not start this WebView update now, whatever its owner retries.

        Only a reason the panel decided from facts it read counts: an observation
        it could not make (unknown version or installer, unreadable receipt) may
        change, so it still leaves the owner a Retry.
        """
        return (
            not self.eligible
            and self.reason in FINAL_REFUSALS
            and self.transaction_state not in ACTIVE_STATES
            and not (
                self.reason == "insufficient_storage"
                and self.transaction_state == "deferred"
                and self.transaction_reason == "install_unavailable"
                and self.transaction_cause == "no_space"
            )
        )

    @property
    def needs_attention(self) -> bool:
        """A known candidate or deferred operation needs its owner's attention."""
        if self.refused:
            return False
        return (
            self.supported
            and self.candidate_sha256 is not None
            and (self.eligible or self.transaction_state in ATTENTION_STATES)
        )

    @property
    def download_failed(self) -> bool:
        """The panel's last WebView attempt ended because the file did not arrive."""
        return (
            self.transaction_state == "deferred"
            and self.transaction_reason == "download_failed"
        )

    @property
    def download_unpublished(self) -> bool:
        """The WebView file is not published yet: the server answered HTTP 404.

        An app older than 1.0.3 names no cause, and is read as before. The app
        update is complete and only the WebView is missing, so this is a WARNING
        log line, never a Repair. Any other download failure is a Repair.
        """
        return self.download_failed and self.transaction_cause in (None, "not_found")

    @property
    def settled(self) -> bool:
        """No WebView work is running or left for the owner to finish."""
        return (
            self.transaction_state not in ACTIVE_STATES
            and (
                self.transaction_state != "submitted_unknown"
                # Only the panel's own current provider proves how it ended.
                or (self.reason == "current" and self.candidate_sha256 is not None)
            )
            and (not self.needs_attention or self.download_unpublished)
        )

    def as_dict(self) -> dict[str, Any]:
        """Return only bounded diagnostic facts."""
        return asdict(self)


WEBVIEW_HOST = "panel-assistant.io"

_CAUSES = {
    "not_found": f"{WEBVIEW_HOST} answered that the file does not exist",
    "unresolved": f"the name {WEBVIEW_HOST} could not be resolved",
    "unreachable": f"{WEBVIEW_HOST} could not be reached",
    "timed_out": f"the download from {WEBVIEW_HOST} timed out",
    "too_large": "the server sent more bytes than the file's size",
    "insecure_redirect": "the server redirected to a plain HTTP address",
    "no_space": "there is too little free storage to stage it",
    "mismatch": "the file did not match its SHA-256",
}


def download_cause_text(cause: str | None) -> str:
    """Name a WebView download failure the way a log line reads it."""
    if cause is not None and cause.startswith("http_") and cause[5:].isdigit():
        return f"{WEBVIEW_HOST} answered HTTP {cause[5:]}"
    return _CAUSES.get(cause or "", "the download failed")


def _text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        raise InvalidResponseError
    return value


def _text_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise InvalidResponseError
    items: list[str] = []
    for item in value:
        text = _text(item)
        if text is None:
            raise InvalidResponseError
        items.append(text)
    return tuple(items)


def _positive_int(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value <= 0:
        return None
    return value


def candidate_refusal(
    status: WebViewStatus, policy: WebViewPolicy = EMPTY_WEBVIEW_POLICY
) -> str | None:
    """Refuse a WebView candidate whose ABI, package or ceiling fails the panel."""
    if status.candidate_package is not None and not policy.admits_package(
        status.candidate_package
    ):
        return "different_provider"
    if status.provider_package is not None and not policy.admits_package(
        status.provider_package
    ):
        return "different_provider"
    if (
        status.candidate_sha256 is not None
        and policy.providers
        and status.candidate_package is None
        and status.provider_package is None
    ):
        return "different_provider"
    if (
        status.candidate_package is not None
        and status.provider_package is not None
        and status.candidate_package != status.provider_package
    ):
        return "different_provider"
    if status.candidate_abis and not abis_compatible(
        status.supported_abis, status.candidate_abis, policy
    ):
        return "unsupported_abi"
    if (
        status.candidate_sha256 is not None
        and policy.abis
        and not status.candidate_abis
    ):
        return "unsupported_abi"
    if policy.max_major is not None and (
        (status.candidate_sha256 is not None and status.candidate_version is None)
        or (
            status.candidate_version is not None
            and not policy.admits_major(parse_chromium_major(status.candidate_version))
        )
    ):
        return "unsupported_sdk"
    if status.android_sdk is not None:
        if (
            status.candidate_min_sdk is not None
            and status.android_sdk < status.candidate_min_sdk
        ):
            return "unsupported_sdk"
        if (
            status.candidate_max_sdk is not None
            and status.android_sdk > status.candidate_max_sdk
        ):
            return "unsupported_sdk"
    return None


def matching_entry_ids(
    hass: HomeAssistant,
    discovery_id: str | None = None,
    legacy_discovery_id: str | None = None,
) -> tuple[str, ...]:
    """Return registered panel entry IDs matching reported health identities."""

    entries = hass.config_entries.async_entries(DOMAIN)
    if discovery_id is not None:
        direct: list[str] = []
        for entry in entries:
            cutover = entry.data.get(CONF_CUTOVER)
            pending = entry.data.get(CONF_IDENTITY_PENDING)
            recorded = (
                entry.unique_id,
                entry.data.get(CONF_PREVIOUS_IDENTITY),
                cutover.get("did") if isinstance(cutover, dict) else None,
                pending.get("did") if isinstance(pending, dict) else None,
            )
            if discovery_id in recorded or discovery_id in _native_identities(
                hass, entry
            ):
                direct.append(entry.entry_id)
        if direct:
            return tuple(direct)
    if legacy_discovery_id is not None:
        linked: list[str] = []
        for entry in entries:
            pending = entry.data.get(CONF_IDENTITY_PENDING)
            legacy_recorded = (
                entry.unique_id,
                entry.data.get(CONF_LEGACY_DID),
                pending.get("legacy_did") if isinstance(pending, dict) else None,
            )
            if (
                legacy_discovery_id in legacy_recorded
                or legacy_discovery_id in _native_identities(hass, entry)
            ):
                linked.append(entry.entry_id)
        if linked:
            return tuple(linked)
    return ()


def candidate_refusal_for_identities(
    hass: HomeAssistant | None,
    status: WebViewStatus,
    *,
    entry_id: str | None = None,
    discovery_id: str | None = None,
    legacy_discovery_id: str | None = None,
) -> str | None:
    """Refuse a WebView candidate under the panel's identity-bound canonical policy."""
    if entry_id is not None:
        return candidate_refusal(
            status, resolve_webview_policy(hass, entry_id, status.profile_id)
        )
    if hass is None:
        return candidate_refusal(
            status, resolve_webview_policy(None, None, status.profile_id)
        )
    if discovery_id is not None or legacy_discovery_id is not None:
        matched = matching_entry_ids(hass, discovery_id, legacy_discovery_id)
        if matched:
            for matched_entry_id in matched:
                if refusal := candidate_refusal(
                    status,
                    resolve_webview_policy(hass, matched_entry_id, status.profile_id),
                ):
                    return refusal
            return None
        return candidate_refusal(
            status, resolve_webview_policy(hass, None, status.profile_id)
        )
    if refusal := candidate_refusal(
        status, resolve_webview_policy(hass, None, status.profile_id)
    ):
        return refusal
    # Without a reported panel identity we cannot prove this panel is not a
    # registered entry with a stricter panel-scoped cap; fail closed if any refuses.
    for entry in hass.config_entries.async_entries(DOMAIN):
        if candidate_refusal(
            status, resolve_webview_policy(hass, entry.entry_id, status.profile_id)
        ):
            return "policy_unavailable"
    return None


def parse_webview(value: object) -> WebViewStatus:
    """Accept the optional v1 contract without keeping arbitrary remote fields."""
    if (
        not isinstance(value, dict)
        or type(value.get("schema")) is not int
        or value["schema"] != 1
    ):
        raise InvalidResponseError
    if (
        type(value.get("supported")) is not bool
        or type(value.get("eligible")) is not bool
    ):
        raise InvalidResponseError
    profile_id = _text(value.get("profile_id"))
    android_sdk = _positive_int(value.get("android_sdk"))
    supported_abis = _text_tuple(value.get("supported_abis"))
    provider = value.get("provider")
    provider_package = (
        _text(provider.get("package")) if isinstance(provider, dict) else None
    )
    # Informational only: an unexpected value is dropped, never a parse failure.
    engine = provider.get("engine_version") if isinstance(provider, dict) else None
    provider_engine_version = (
        engine
        if isinstance(engine, str) and re.fullmatch(r"\d+(?:\.\d+){1,3}", engine)
        else None
    )
    provider_version = (
        provider.get("version_name") if isinstance(provider, dict) else None
    )
    if not isinstance(provider_version, str) or not re.fullmatch(
        r"[A-Za-z0-9_.:+~() -]{1,64}", provider_version
    ):
        provider_version = None
    signers = provider.get("signer_sha256") if isinstance(provider, dict) else None
    provider_signers = (
        tuple(s for s in signers[:4] if isinstance(s, str) and _SHA256.fullmatch(s))
        if isinstance(signers, list)
        else ()
    )
    renderer = value.get("renderer")
    renderer_engine = (
        _text(renderer.get("engine")) if isinstance(renderer, dict) else None
    )
    version = renderer.get("version") if isinstance(renderer, dict) else None
    renderer_version = (
        version
        if renderer_engine is not None
        and isinstance(version, str)
        and re.fullmatch(r"\d+(?:\.\d+){1,3}", version)
        else None
    )
    candidate = value.get("candidate")
    digest = size = candidate_package = candidate_version = None
    candidate_abis: tuple[str, ...] = ()
    candidate_min_sdk = candidate_max_sdk = None
    if candidate is not None:
        if not isinstance(candidate, dict) or not isinstance(
            candidate.get("sha256"), str
        ):
            raise InvalidResponseError
        digest = candidate["sha256"]
        if _SHA256.fullmatch(digest) is None:
            raise InvalidResponseError
        if type(candidate.get("size")) is int and candidate["size"] > 0:
            size = candidate["size"]
        candidate_package = _text(candidate.get("package"))
        candidate_abis = _text_tuple(candidate.get("abis"))
        candidate_version = _text(
            candidate.get("engine_version") or candidate.get("version_name")
        )
        candidate_min_sdk = _positive_int(candidate.get("min_sdk"))
        candidate_max_sdk = _positive_int(candidate.get("max_sdk"))
    transaction = value.get("transaction")
    state = reason = request_id = cause = supplied = None
    if transaction is not None:
        if (
            not isinstance(transaction, dict)
            or not isinstance(transaction.get("state"), str)
            or transaction.get("state") not in TRANSACTION_STATES
        ):
            raise InvalidResponseError
        state = transaction["state"]
        reason = _text(transaction.get("reason"))
        request_id = _text(transaction.get("request_id"))
        cause = _text(transaction.get("cause"))
        supplied = _text(transaction.get("supplied"))
    ownership = (
        parse_webview_ownership(value.get("ownership"))
        if value.get("ownership") is not None
        else None
    )
    return WebViewStatus(
        value["supported"],
        value["eligible"],
        _text(value.get("reason")),
        digest,
        state,
        reason,
        request_id,
        cause,
        supplied,
        value.get("accepts_blob") is True,
        size,
        profile_id,
        android_sdk,
        supported_abis,
        provider_package,
        candidate_package,
        candidate_abis,
        candidate_version,
        candidate_min_sdk,
        candidate_max_sdk,
        provider_engine_version,
        provider_version,
        provider_signers,
        renderer_engine,
        renderer_version,
        ownership,
    )


async def async_provision_webview(
    client: HaPaneldClient,
    request_id: str,
    *,
    hass: HomeAssistant | None = None,
    entry_id: str | None = None,
    discovery_id: str | None = None,
    legacy_discovery_id: str | None = None,
) -> WebViewStatus | None:
    """One optional first-install request; lost replies never trigger a replay.

    A persisted transaction belongs to the panel. A resumed installer only reads
    it; a failed/unknown operation waits for an explicit owner-started Repair.
    Unsupported older apps and all optional failures still permit app setup.
    Returns the panel's last answer, or None when it gave none.
    """
    loop = asyncio.get_running_loop()
    started = loop.time()
    state: str | None = None
    latest: WebViewStatus | None = None
    entry = (
        hass.config_entries.async_get_entry(entry_id)
        if hass is not None and entry_id is not None
        else None
    )
    try:
        async with asyncio.timeout(WEBVIEW_STEP_SECONDS):
            status = latest = parse_webview(await client.async_get_webview())
            _LOGGER.debug(
                "WebView step %s: supported=%s eligible=%s reason=%s "
                "candidate=%s state=%s",
                request_id,
                status.supported,
                status.eligible,
                status.reason,
                bool(status.candidate_sha256),
                status.transaction_state,
            )
            if (
                status.transaction_state is None
                and status.supported
                and status.eligible
                and status.candidate_sha256
            ):
                if mismatch := candidate_refusal_for_identities(
                    hass,
                    status,
                    entry_id=entry_id,
                    discovery_id=discovery_id,
                    legacy_discovery_id=legacy_discovery_id,
                ):
                    _LOGGER.warning(
                        "WebView step %s: refusing incompatible WebView for %s (%s)",
                        request_id,
                        status.profile_id or "panel",
                        mismatch,
                    )
                    return latest
                _LOGGER.debug("WebView step %s: requesting the update", request_id)
                status = latest = parse_webview(
                    await client.async_install_webview(
                        request_id, status.candidate_sha256
                    )
                )
            state = status.transaction_state
            while status.transaction_state in ACTIVE_STATES:
                await asyncio.sleep(1)
                try:
                    status = latest = parse_webview(await client.async_get_webview())
                except Exception:
                    # A known active replacement can restart the native HTTP
                    # owner. Keep reading until the existing deadline; never POST.
                    continue
                if status.transaction_state != state:
                    _LOGGER.debug(
                        "WebView step %s: %s after %.0f s",
                        request_id,
                        status.transaction_state,
                        loop.time() - started,
                    )
                    state = status.transaction_state
            # A slow panel's engine can miss the app's first question, and the
            # choice of the app's own engine turns on its version.
            for _ in range(_ENGINE_VERSION_READS):
                if (
                    not status.refused
                    or status.reason in WEBVIEW_ACHIEVED
                    or status.provider_engine_version is not None
                ):
                    break
                await asyncio.sleep(1)
                status = latest = parse_webview(await client.async_get_webview())
    except Exception as err:
        # A timeout can follow package submission. The app's durable record, not
        # a second POST or app-job failure, owns the unknown outcome.
        _LOGGER.debug(
            "WebView step %s: stopped waiting after %.0f s in state %s (%s)",
            request_id,
            loop.time() - started,
            state,
            type(err).__name__,
        )
        return latest
    finally:
        if hass is not None and latest is not None and latest.ownership is not None:
            try:
                await async_mirror_and_ack_webview_ownership(
                    hass,
                    latest.ownership,
                    entry=entry,
                    discovery_id=discovery_id,
                    client=client,
                )
            except Exception:
                _LOGGER.debug(
                    "WebView step %s: could not mirror ownership",
                    request_id,
                    exc_info=True,
                )
    _LOGGER.debug(
        "WebView step %s: finished after %.0f s in state %s (%s)",
        request_id,
        loop.time() - started,
        status.transaction_state,
        status.transaction_reason,
    )
    return latest
