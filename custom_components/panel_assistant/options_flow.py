"""The options flow for a configured panel: its Configure menu."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .adb_authorization import AdbAuthorization, async_authorize_adb_form
from .client import (
    HaPaneldClient,
    PanelHealth,
    normalize_address,
)
from .const import (
    _SETUP_POLL_SECONDS,
    _SETUP_WATCH_SECONDS,
    CONF_DUCK_PLAYERS,
    CONF_FOLLOW_UP,
    CONF_RELAY_LABELS,
    CONF_SHELLY_OVERLAY,
    CONF_TIMER_RING_MINUTES,
    CONF_TRANSPORT_USER_ID,
    DEFAULT_TIMER_RING_MINUTES,
    DOMAIN,
    MAX_RELAY_LABEL_LENGTH,
    help_url,
)
from .ha_facts import relay_labels_from_options, session_relay_count
from .ha_url import async_offer_ha_url
from .local_https import (
    CONF_LOCAL_HTTPS,
    ERROR_CORE_SSL,
    async_local_https_enabled,
    async_set_local_https_enabled,
)
from .owner_report import owner_report_issue_url
from .panel_names import panel_display_name
from .panel_report import async_panel_report, panel_report_copy
from .removal import (
    REASON_ADB_AUTHORIZATION,
    RemovalError,
    async_read_firmware,
    async_remove_app,
)
from .repairs_removal import async_request_removal
from .repairs_update_route import help_parameters
from .replacement import REASON_BUSY, ReplaceRefusedError, async_undo, undoable
from .shelly_overlay import (
    SHELLY_OVERLAY_CHOICES,
    SHELLY_OVERLAY_SHOWN,
    async_apply_shelly_overlay,
    has_shelly_launcher,
    shelly_overlay_preference,
)
from .status import PanelStatus
from .store_prerelease import store_prerelease
from .support_links import REPORT_ISSUE_URL, SUPPORT_REPORT_GUIDE_URL, report_issue_url
from .support_page import SUPPORT_STEP, chose_manual, support_page_schema
from .support_report import async_send_support_report
from .transport_sessions import async_get_sessions
from .update_policy import prereleases_allowed


def _relay_count(flow: Any) -> int:
    """Return how many relay labels this panel can configure, or 0."""
    entry = flow.config_entry
    saved = relay_labels_from_options(entry.options)
    highest = max((int(key) for key in saved), default=0)
    hass = getattr(flow, "hass", None)
    entry_id = getattr(entry, "entry_id", None)
    if hass is not None and entry_id is not None:
        session = async_get_sessions(hass).rendered(entry_id)
        highest = max(highest, session_relay_count(session))
    return highest


class HaPaneldOptionsFlow(OptionsFlow):
    """Complete setup, view update settings, authorise ADB or remove the app."""

    _removal_risks_url: str | None = None
    _onboarding_waiter: asyncio.Task[None] | None = None
    _panel_report_reference: str | None = None
    _replacement: str | None = None
    _pending_shelly_overlay: str | None = None

    def __init__(self) -> None:
        self._adb_authorization = AdbAuthorization()

    def _current_panel_health(self) -> PanelHealth | None:
        """Use the loaded entry's panel identity for ADB consent."""
        coordinator = getattr(
            getattr(self.config_entry, "runtime_data", None), "coordinator", None
        )
        health = getattr(getattr(coordinator, "data", None), "health", None)
        return health if isinstance(health, PanelHealth) else None

    def _onboarding_client(self) -> HaPaneldClient:
        return HaPaneldClient(
            async_get_clientsession(self.hass),
            normalize_address(self.config_entry.data[CONF_ADDRESS]),
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer this panel's setup, updates and available ADB consent."""
        if self.context.get("source") == "onboarding":
            return await self.async_step_onboarding()
        options = ["updates", "voice", "local_https", SUPPORT_STEP]
        if _relay_count(self) > 0:
            options.insert(2, "relays")
        if has_shelly_launcher(self.config_entry):
            options.insert(2, "shelly_buttons")
        options.append("owner_report")
        if self._current_panel_health() is not None:
            options.append("authorize_adb")
        if CONF_TRANSPORT_USER_ID not in self.config_entry.data:
            options.insert(0, "onboarding")
        if undoable(self.config_entry) is not None:
            options.append("undo_replacement")
        # Offered whether or not the app answers: a run cut short may already
        # have removed it, and the retry finishes over ADB.
        options.append("remove_app")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_support(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how to report; Automatic reads the panel and sends once submitted."""
        from hashlib import sha256

        if chose_manual(user_input):
            return await self.async_step_support_report()
        errors: dict[str, str] = {}
        if user_input is not None:
            entry = self.config_entry
            body = await async_panel_report(self.hass, entry)

            async def remember(_reference: str) -> None:
                """Each confirmation reads the panel anew: nothing to reuse."""

            reference = await async_send_support_report(
                self.hass,
                ("panel", entry.entry_id, sha256(body.encode("utf-8")).hexdigest()),
                body,
                remember,
            )
            if reference is not None:
                self._panel_report_reference = reference
                return await self.async_step_report_sent()
            errors["base"] = "send_failed"
        return self.async_show_form(
            step_id=SUPPORT_STEP,
            data_schema=support_page_schema(),
            errors=errors,
            description_placeholders={
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def async_step_report_sent(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the reference the developer's intake gave the report."""
        reference = self._panel_report_reference
        if user_input is not None or reference is None:
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="report_sent",
            data_schema=vol.Schema({}),
            description_placeholders={
                "reference": reference,
                "issue_url": report_issue_url(reference, title="Panel problem"),
            },
        )

    async def async_step_support_report(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show this panel's report to copy, identifiers hidden for pasting."""
        if user_input is not None:
            return self.async_create_entry(data=dict(self.config_entry.options))
        report = panel_report_copy(self.hass, self.config_entry)
        return self.async_show_form(
            step_id="support_report",
            # A field, unlike the description, lets Select All take only the report.
            data_schema=vol.Schema(
                {
                    vol.Optional("report", default=report): TextSelector(
                        TextSelectorConfig(multiline=True)
                    )
                }
            ),
            description_placeholders={
                "guide_url": SUPPORT_REPORT_GUIDE_URL,
                "issue_url": REPORT_ISSUE_URL,
            },
        )

    async def async_step_owner_report(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the owner review a draft without changing or contacting the panel."""
        if user_input is not None:
            return self.async_create_entry(data=dict(self.config_entry.options))
        coordinator = getattr(
            getattr(self.config_entry, "runtime_data", None), "coordinator", None
        )
        return self.async_show_form(
            step_id="owner_report",
            data_schema=vol.Schema({}),
            description_placeholders={
                "issue_url": owner_report_issue_url(getattr(coordinator, "data", None))
            },
        )

    async def async_step_updates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the store's pre-release setting without saving entry options."""
        setting = store_prerelease(self.hass)
        reason = f"store_prerelease_{setting['state']}"
        if setting["state"] == "off" and prereleases_allowed():
            reason = "store_prerelease_off_running_prerelease"
        return self.async_abort(
            reason=reason,
            description_placeholders={"store_url": setting["url"]},
        )

    async def async_step_local_https(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Turn Panel Assistant's local HTTPS listener on or off."""
        api = self.hass.config.api
        if api is not None and api.use_ssl:
            return self.async_abort(reason="local_https_core_ssl")
        errors: dict[str, str] = {}
        enabled = await async_local_https_enabled(self.hass)
        if user_input is not None:
            enabled = bool(user_input[CONF_LOCAL_HTTPS])
            error = await async_set_local_https_enabled(self.hass, enabled)
            if error is None:
                return self.async_create_entry(data=dict(self.config_entry.options))
            if error == ERROR_CORE_SSL:
                return self.async_abort(reason="local_https_core_ssl")
            errors["base"] = error
        return self.async_show_form(
            step_id="local_https",
            data_schema=vol.Schema(
                {vol.Required(CONF_LOCAL_HTTPS, default=enabled): BooleanSelector()}
            ),
            errors=errors,
        )

    async def async_step_voice(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how the panel behaves around a voice turn and a finished timer."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    **self.config_entry.options,
                    CONF_DUCK_PLAYERS: user_input[CONF_DUCK_PLAYERS],
                    CONF_FOLLOW_UP: user_input[CONF_FOLLOW_UP],
                    CONF_TIMER_RING_MINUTES: int(user_input[CONF_TIMER_RING_MINUTES]),
                }
            )
        return self.async_show_form(
            step_id="voice",
            data_schema=vol.Schema(
                {
                    **{
                        vol.Required(
                            key, default=self.config_entry.options.get(key, True)
                        ): BooleanSelector()
                        for key in (CONF_DUCK_PLAYERS, CONF_FOLLOW_UP)
                    },
                    vol.Required(
                        CONF_TIMER_RING_MINUTES,
                        default=self.config_entry.options.get(
                            CONF_TIMER_RING_MINUTES, DEFAULT_TIMER_RING_MINUTES
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1,
                            max=60,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
        )

    async def async_step_relays(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set labels shown on the panel's relay buttons while offline."""
        if user_input is not None:
            count = max(getattr(self, "_relay_count_offered", 0), _relay_count(self))
            if count <= 0:
                return self.async_create_entry(data=dict(self.config_entry.options))
            labels: dict[str, str] = {}
            for index in range(1, count + 1):
                raw = user_input.get(f"relay_{index}")
                cleaned = raw.strip() if isinstance(raw, str) else ""
                if cleaned:
                    labels[str(index)] = cleaned[:MAX_RELAY_LABEL_LENGTH]
            updated = dict(self.config_entry.options)
            if labels:
                updated[CONF_RELAY_LABELS] = labels
            else:
                updated.pop(CONF_RELAY_LABELS, None)
            return self.async_create_entry(data=updated)
        count = _relay_count(self)
        if count <= 0:
            return self.async_create_entry(data=dict(self.config_entry.options))
        self._relay_count_offered = count
        saved = relay_labels_from_options(self.config_entry.options)
        schema = {
            vol.Optional(
                f"relay_{index}",
                description={"suggested_value": saved.get(str(index), "")},
            ): TextSelector(TextSelectorConfig())
            for index in range(1, count + 1)
        }
        return self.async_show_form(
            step_id="relays",
            data_schema=vol.Schema(schema),
        )

    async def async_step_shelly_buttons(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether Shelly's floating buttons appear over the dashboard."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {
            "panel": panel_display_name(self.hass, self.config_entry)
        }
        choice = shelly_overlay_preference(self.config_entry)
        if user_input is not None:
            choice = user_input[CONF_SHELLY_OVERLAY]
            result = await async_apply_shelly_overlay(
                self.hass,
                self.config_entry,
                show=(choice == SHELLY_OVERLAY_SHOWN),
            )
            if result.applied:
                self._pending_shelly_overlay = None
                return self.async_create_entry(data=dict(self.config_entry.options))
            if result.needs_adb_authorization:
                self._pending_shelly_overlay = choice
                return await self.async_step_authorize_adb(user_input={})
            errors["base"] = result.error or "shelly_overlay_failed"
            if result.placeholders:
                placeholders.update(result.placeholders)
        return self.async_show_form(
            step_id="shelly_buttons",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SHELLY_OVERLAY,
                        default=choice,
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=list(SHELLY_OVERLAY_CHOICES),
                            mode=SelectSelectorMode.LIST,
                            translation_key="shelly_overlay",
                        )
                    )
                }
            ),
            description_placeholders=placeholders,
            errors=errors,
        )

    async def async_step_authorize_adb(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer HA's durable ADB key only after explicit existing-panel consent."""
        entry = self.config_entry
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            user_input,
            self._adb_authorization,
        )
        if form is not None:
            return form
        if (pending := self._pending_shelly_overlay) is not None:
            self._pending_shelly_overlay = None
            return await self.async_step_shelly_buttons({CONF_SHELLY_OVERLAY: pending})
        return self.async_create_entry(data=dict(entry.options))

    async def async_step_authorize_adb_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show where the wait ended; forwarded input is never a press."""
        entry = self.config_entry
        form = await async_authorize_adb_form(
            self,
            entry,
            panel_display_name(self.hass, entry),
            None,
            self._adb_authorization,
            done=True,
        )
        if form is not None:
            return form
        if (pending := self._pending_shelly_overlay) is not None:
            self._pending_shelly_overlay = None
            return await self.async_step_shelly_buttons({CONF_SHELLY_OVERLAY: pending})
        return self.async_create_entry(data=dict(entry.options))

    def _onboarded(self) -> bool:
        """Return whether the panel has signed in, which binds its account."""
        return CONF_TRANSPORT_USER_ID in self.config_entry.data

    async def async_step_onboarding(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait, in a step that moves on by itself, for the panel to sign in.

        A form never moved on: Done only showed the same words again while the
        panel had not connected. Each refetch of the dialog runs this step
        again, so the wait and the address offer start once.
        """
        if self._onboarding_waiter is None and self._onboarded():
            # Only before the wait starts: a progress step may only end in
            # progress done, which leads to the same answer.
            return self.async_abort(reason="panel_connected")
        client = self._onboarding_client()
        waiter = self._onboarding_waiter
        if waiter is None:
            # Created before any await, so a second request sees this wait.
            waiter = self._onboarding_waiter = self.hass.async_create_background_task(
                self._async_wait_for_sign_in(client),
                f"{DOMAIN} wait for panel sign-in {self.flow_id}",
            )
        if not waiter.done():
            return self.async_show_progress(
                step_id="onboarding",
                progress_action="onboarding",
                description_placeholders={"setup_url": client.setup_url},
                progress_task=waiter,
            )
        self._onboarding_waiter = None
        return self.async_show_progress_done(
            next_step_id="onboarding_done" if self._onboarded() else "onboarding_check"
        )

    async def _async_wait_for_sign_in(self, client: HaPaneldClient) -> None:
        """Return once the panel has signed in, or the wait is given up on."""
        # Inside the wait, so closing the dialog cancels the offer too.
        await async_offer_ha_url(self.hass, client)
        deadline = asyncio.get_running_loop().time() + _SETUP_WATCH_SECONDS
        while not self._onboarded():
            if asyncio.get_running_loop().time() >= deadline:
                return
            await asyncio.sleep(_SETUP_POLL_SECONDS)

    async def async_step_onboarding_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The panel signed in while the dialog waited."""
        return self.async_abort(reason="panel_connected")

    async def async_step_onboarding_check(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Say the wait ended; Done checks, then waits again."""
        if user_input is not None:
            return await self.async_step_onboarding()
        return self.async_show_form(
            step_id="onboarding_check",
            data_schema=vol.Schema({}),
            description_placeholders={"setup_url": self._onboarding_client().setup_url},
            errors={"base": "panel_not_connected"},
        )

    def async_remove(self) -> None:
        """Stop waiting for the panel when the dialog closes."""
        if self._onboarding_waiter is not None and not self._onboarding_waiter.done():
            self._onboarding_waiter.cancel()

    async def async_step_undo_replacement(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give the place back to the panel this one took it from."""
        if self._replacement is None:
            # The one this form shows, whatever happens while it is open.
            self._replacement = self.config_entry.unique_id
        errors: dict[str, str] = {}
        if user_input is not None and self._replacement is not None:
            try:
                await async_undo(self.hass, self.config_entry, self._replacement)
            except ReplaceRefusedError as err:
                if err.reason != REASON_BUSY:
                    return self.async_abort(reason="replacement_changed")
                errors["base"] = "replacement_busy"
            else:
                return self.async_abort(
                    reason="replacement_undone",
                    description_placeholders={
                        "panel": panel_display_name(self.hass, self.config_entry)
                    },
                )
        return self.async_show_form(
            step_id="undo_replacement",
            data_schema=vol.Schema({}),
            description_placeholders={
                "panel": panel_display_name(self.hass, self.config_entry)
            },
            errors=errors,
        )

    async def async_step_remove_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove the app on the one Submit under the risks link."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            # Options flows close with their entry; keep the owner's request in
            # Repairs until the scheduled entry deletion has actually completed.
            await async_request_removal(self.hass, self.config_entry, notify=False)
            try:
                await async_remove_app(self.hass, self.config_entry)
            except RemovalError as err:
                errors["base"] = f"removal_{err.reason}"
                placeholders = err.placeholders
                if (
                    err.reason == REASON_ADB_AUTHORIZATION
                    and self._current_panel_health() is None
                ):
                    # Allow updates is offered only while the panel answers.
                    errors["base"] = "removal_adb_authorization_unavailable"
            else:
                # Forget the panel once this flow, which belongs to it, has closed.
                self.hass.async_create_task(
                    self.hass.config_entries.async_remove(self.config_entry.entry_id)
                )
                return self.async_abort(reason="removed_entry_deleted")
        if self._removal_risks_url is None:
            coordinator = getattr(
                getattr(self.config_entry, "runtime_data", None), "coordinator", None
            )
            status = getattr(getattr(coordinator, "data", None), "status", None)
            parameters = help_parameters(
                status if isinstance(status, PanelStatus) else None
            )
            firmware = await async_read_firmware(self.hass, self.config_entry)
            if firmware is not None:
                parameters["fw"] = firmware
            self._removal_risks_url = help_url("removal-risks", **parameters)
        return self.async_show_form(
            step_id="remove_app",
            data_schema=vol.Schema({}),
            description_placeholders={
                "panel": panel_display_name(self.hass, self.config_entry),
                "risks_url": self._removal_risks_url,
                **placeholders,
            },
            errors=errors,
        )
