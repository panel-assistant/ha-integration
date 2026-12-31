"""Live vendor discovery from supplied and current custom profile declarations."""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import json
import logging
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from homeassistant.components.zeroconf import async_get_async_instance
from homeassistant.components.zeroconf.discovery import info_from_service
from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import discovery_flow
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from zeroconf import BadTypeInNameException, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from .const import DOMAIN
from .profile_schema import FIELDS, field_pattern

_LOGGER = logging.getLogger(__name__)
DATA_PROFILE_DISCOVERY = "profile_discovery_runtime"
_VENDOR_MDNS = FIELDS["platform.vendor_mdns"]
_PATTERN = field_pattern("platform.vendor_mdns")
_MAX_DOCUMENTS = 256
_MAX_CACHED_SERVICES = 512
_REQUEST_TIMEOUT = 3000
_RETRY_SECONDS = 30
Rule = tuple[str, str, str]
ServiceKey = tuple[str, str]


def _document_rules(
    documents: Sequence[dict[str, Any]],
) -> tuple[list[Rule], list[str]]:
    """Bound custom declarations with the same grammar as the supplied projection."""
    rules: list[Rule] = []
    errors: list[str] = []
    if len(documents) > _MAX_DOCUMENTS:
        return [], ["Too many current profile discovery documents."]
    for profile in documents:
        label = str(profile.get("display_name") or profile.get("key") or "Profile")
        try:
            document = profile["yaml"]
            if not isinstance(document, str) or len(document.encode()) > 128 * 1024:
                raise ValueError("Invalid profile discovery document size.")
            parsed = yaml.safe_load(document)
            if not isinstance(parsed, dict) or parsed.get("schema") != 2:
                raise ValueError("Expected a schema 2 profile.")
            platform = parsed.get("platform", {})
            if not isinstance(platform, dict):
                raise ValueError(
                    "The platform line must have its settings indented below it."
                )
            declarations = platform.get("vendor_mdns", [])
            limit = _VENDOR_MDNS["maximum_items"]
            if not isinstance(declarations, list) or len(declarations) > limit:
                raise ValueError(
                    f"vendor_mdns must be a list of at most {limit} names."
                )
            candidate: list[Rule] = []
            for declaration in declarations:
                if (
                    not isinstance(declaration, str)
                    or _PATTERN.fullmatch(declaration) is None
                ):
                    raise ValueError(
                        "Each vendor_mdns entry must look like "
                        "ShellyWallDisplay-*._shelly._tcp."
                    )
                instance, _, service = declaration.lower().partition(".")
                service_type = f"{service}.local."
                name = (
                    instance if instance.endswith("*") else f"{instance}.{service_type}"
                )
                candidate.append((service_type, name, label[:256]))
            rules.extend(candidate)
        except (ValueError, KeyError, yaml.YAMLError) as err:
            errors.append(f"{label[:256]}: {str(err)[:512]}")
    return rules, errors


class ProfileDiscoveryRuntime:
    """Own only our browsers and work; share Home Assistant's zeroconf instance."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._rules: tuple[Rule, ...] = ()
        self._supplied_rules: tuple[Rule, ...] = ()
        self._errors: list[str] = []
        self._subscription_error: str | None = None
        self._generation = 0
        self._requested_generation = 0
        self._browser_generation = 0
        self._browser: AsyncServiceBrowser | None = None
        self._zeroconf: AsyncZeroconf | None = None
        self._types: frozenset[str] = frozenset()
        self._cache: OrderedDict[ServiceKey, ZeroconfServiceInfo | None] = OrderedDict()
        self._tasks: dict[ServiceKey, asyncio.Task[None]] = {}
        self._dirty: set[ServiceKey] = set()
        self._delivered: dict[ServiceKey, ZeroconfServiceInfo] = {}
        self._retry: asyncio.TimerHandle | None = None
        self._running = False
        self._lock = asyncio.Lock()
        self._lookup_slots = asyncio.Semaphore(4)

    async def async_start(self, documents: Sequence[dict[str, Any]]) -> None:
        """Restore current rules at integration setup, independently of a browser UI."""
        self._running = True
        self.hass.data.setdefault(DOMAIN, {})[DATA_PROFILE_DISCOVERY] = self
        await self.async_reconcile(documents)

    async def async_reconcile(self, documents: Sequence[dict[str, Any]]) -> None:
        """Publish a committed current-head snapshot and reconsider cached services."""
        self._requested_generation += 1
        requested_generation = self._requested_generation
        supplied = await self.hass.async_add_executor_job(_vendor_service_rules)
        custom, errors = await self.hass.async_add_executor_job(
            _document_rules, documents
        )
        rules = tuple(dict.fromkeys((*supplied, *custom)))
        async with self._lock:
            if not self._running or requested_generation != self._requested_generation:
                return
            self._supplied_rules = supplied
            if rules != self._rules:
                self._generation += 1
                self._rules = rules
                self._delivered.clear()
                await self._async_cancel_lookups()
            self._errors = errors
            await self._async_subscribe()
            # Unmatched announcements are cached too. A new name matcher on an
            # existing type must work without another packet from the device.
            for service_type, name in tuple(self._cache):
                self._queue(service_type, name)

    def vendor_label(self, info: ZeroconfServiceInfo) -> str | None:
        """Resolve against the current rules at the config flow's effect boundary."""
        if not self._running:
            return None
        return self._label(info.type.lower(), info.name)

    def uses_supplied_rule(self, info: ZeroconfServiceInfo) -> bool:
        """Retain existing shipped discovery identities and Ignore entries."""
        return any(
            rule_type == info.type.lower()
            and fnmatch.fnmatchcase(info.name.lower(), pattern)
            for rule_type, pattern, _label in self._supplied_rules
        )

    def _label(self, service_type: str, name: str) -> str | None:
        return next(
            (
                label
                for rule_type, pattern, label in self._rules
                if rule_type == service_type
                and fnmatch.fnmatchcase(name.lower(), pattern)
            ),
            None,
        )

    def view(self) -> dict[str, Any]:
        """Report registration failures rather than claiming the rule is active."""
        errors = [*self._errors]
        if self._subscription_error:
            errors.append(self._subscription_error)
        return {
            "state": "stopped"
            if not self._running
            else "failed"
            if errors
            else "active",
            "errors": errors,
            "service_types": sorted(self._types),
            "generation": self._generation,
        }

    async def _async_subscribe(self) -> None:
        types = frozenset(rule[0] for rule in self._rules)
        if self._browser is not None and types == self._types:
            return
        self._browser_generation += 1
        browser_generation = self._browser_generation
        if self._browser is not None:
            await self._browser.async_cancel()
            self._browser = None
        self._types = frozenset()
        for key in self._cache:
            # A removed subscription can miss goodbye packets. Resolve its
            # current shared-cache state again if that type is later restored.
            if key[0] in types:
                self._cache[key] = None
        self._subscription_error = None
        if not types:
            return

        @callback
        def changed(
            zeroconf: Zeroconf,
            service_type: str,
            name: str,
            state_change: ServiceStateChange,
        ) -> None:
            if not self._running or browser_generation != self._browser_generation:
                return
            key = (service_type.lower(), name)
            if state_change is ServiceStateChange.Removed:
                self._cache.pop(key, None)
                self._delivered.pop(key, None)
                if task := self._tasks.pop(key, None):
                    task.cancel()
                self._dirty.discard(key)
                return
            if key not in self._cache:
                if len(self._cache) >= _MAX_CACHED_SERVICES:
                    old_key, _ = self._cache.popitem(last=False)
                    self._delivered.pop(old_key, None)
                self._cache[key] = None
            else:
                # A changed address/property must be resolved again.
                self._cache[key] = None
                self._cache.move_to_end(key)
            self._queue(*key)

        try:
            self._zeroconf = await async_get_async_instance(self.hass)
            self._browser = AsyncServiceBrowser(
                self._zeroconf.zeroconf, sorted(types), handlers=[changed]
            )
            self._types = types
            if self._retry:
                self._retry.cancel()
                self._retry = None
        except Exception as err:  # An unavailable shared network is retryable.
            self._subscription_error = (
                "Panel Assistant could not use these rules to look for panels. "
                f"It tries again every {_RETRY_SECONDS} seconds."
            )
            _LOGGER.warning("Profile discovery subscription failed: %s", err)
            self._schedule_retry()

    @callback
    def _schedule_retry(self) -> None:
        if self._retry or not self._running:
            return

        @callback
        def retry() -> None:
            self._retry = None
            if self._running:
                self.hass.async_create_background_task(
                    self._async_retry(), "panel_assistant profile discovery retry"
                )

        self._retry = self.hass.loop.call_later(_RETRY_SECONDS, retry)

    async def _async_retry(self) -> None:
        async with self._lock:
            if self._running:
                await self._async_subscribe()
                for service_type, name in tuple(self._cache):
                    self._queue(service_type, name)

    @callback
    def _queue(self, service_type: str, name: str) -> None:
        key = (service_type, name)
        if key in self._tasks:
            self._dirty.add(key)
            return
        if (
            not self._running
            or service_type not in self._types
            or self._label(service_type, name) is None
            or len(self._tasks) >= _MAX_CACHED_SERVICES
        ):
            return
        generation = self._generation
        task = self.hass.async_create_background_task(
            self._async_resolve(key, generation),
            f"panel_assistant profile discovery {name}",
        )
        self._tasks[key] = task

        @callback
        def done(completed: asyncio.Task[None]) -> None:
            if self._tasks.get(key) is completed:
                self._tasks.pop(key, None)
                if key in self._dirty:
                    self._dirty.discard(key)
                    self._cache[key] = None
                    self._queue(*key)

        task.add_done_callback(done)

    async def _async_resolve(self, key: ServiceKey, generation: int) -> None:
        async with self._lookup_slots:
            if self._zeroconf is None or key not in self._cache:
                return
            info = self._cache[key]
            if info is None:
                try:
                    service = AsyncServiceInfo(*key)
                    if not service.load_from_cache(self._zeroconf.zeroconf):
                        await service.async_request(
                            self._zeroconf.zeroconf, _REQUEST_TIMEOUT
                        )
                    info = info_from_service(service)
                except BadTypeInNameException, OSError, ValueError:
                    return
                if info is None:
                    return
            if (
                not self._running
                or generation != self._generation
                or key not in self._cache
                or key[0] not in self._types
            ):
                return
            self._cache[key] = info
            if self.vendor_label(info) is None or self._delivered.get(key) == info:
                return
            self._delivered[key] = info
            discovery_flow.async_create_flow(
                self.hass, DOMAIN, {"source": SOURCE_ZEROCONF}, info
            )

    async def _async_cancel_lookups(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        self._dirty.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def async_stop(self) -> None:
        """Cancel PA work without closing Home Assistant's shared network owner."""
        async with self._lock:
            self._running = False
            self._generation += 1
            self._browser_generation += 1
            if self._retry:
                self._retry.cancel()
                self._retry = None
            if self._browser:
                await self._browser.async_cancel()
                self._browser = None
            await self._async_cancel_lookups()
            self._types = frozenset()
            self._cache.clear()
            self._delivered.clear()
            with contextlib.suppress(KeyError):
                if self.hass.data[DOMAIN].get(DATA_PROFILE_DISCOVERY) is self:
                    del self.hass.data[DOMAIN][DATA_PROFILE_DISCOVERY]


# Services a panel's own vendor software announces, whether or not the app runs,
# with the label its card shows. Each mirrors a device profile's
# `platform.vendor_mdns`; the manifest's zeroconf matchers narrow it by name.
VENDOR_SERVICE_TYPES: dict[str, str] = {"_shelly._tcp.local.": "Shelly Wall Display"}


def _vendor_service_rules() -> tuple[tuple[str, str, str], ...]:
    """Read supplied full-name matchers without widening a shared service type."""
    projection = json.loads(
        Path(__file__).with_name("profile_discovery.json").read_text()
    )
    return tuple(
        (
            service["matcher"]["type"],
            service["matcher"]["name"],
            VENDOR_SERVICE_TYPES.get(
                service["matcher"]["type"], service["display_name"]
            ),
        )
        for service in projection["services"]
    )
