"""Tests for the config flow network ADB install path."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.data_entry_flow import FlowManagerIndexView
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panel_assistant.adb_credentials import (
    AdbCredentialError,
)
from custom_components.panel_assistant.client import PanelSetupState
from custom_components.panel_assistant.client_errors import (
    CannotConnectError,
    InvalidAddressError,
    InvalidResponseError,
)
from custom_components.panel_assistant.config_flow import (
    HaPaneldConfigFlow,
)
from custom_components.panel_assistant.const import (
    DOMAIN,
    INSTALL_RECOVERY_PLACEHOLDERS,
    help_url,
)
from custom_components.panel_assistant.install_jobs import async_get_install_job_manager
from custom_components.panel_assistant.install_network import (
    InstallNetworkError,
    InstallNetworkErrorCode,
)
from custom_components.panel_assistant.release import (
    ReleaseResolutionError,
)

from . import config_flow_helpers
from .config_flow_helpers import (
    BETA_HEALTH,
    HEALTH,
    RELEASE,
    _choose_version,
    _connect_found,
    _probe,
    _start_step,
)
from .install_recovery_text import assert_names_recovery_page
from .patch_bindings import patch_everywhere

# Bind the shared autouse fixtures here so pytest applies them to this module.
install_release_catalog = config_flow_helpers.install_release_catalog
install_network_pin = config_flow_helpers.install_network_pin


async def test_install_rejects_invalid_address_before_network_calls(
    hass: HomeAssistant,
) -> None:
    """An invalid target returns to the install form without probing it."""
    health_mock = AsyncMock()
    probe_mock = AsyncMock()
    form = await _start_step(hass, "add_panel")
    with (
        patch(
            "custom_components.panel_assistant.config_flow.normalize_address",
            side_effect=InvalidAddressError,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            health_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "bad"}
        )

    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": "invalid_address"}
    assert result["description_placeholders"] == {
        **INSTALL_RECOVERY_PLACEHOLDERS,
        "panel_access_url": help_url("panel-access"),
        "panel_help_url": help_url("panel-unreachable"),
        "old_app_help_url": help_url("repair", issue="old_app_needs_090"),
        "old_app_help_address": "panel-assistant.io/go/repair?issue=old_app_needs_090",
    }
    health_mock.assert_not_awaited()
    probe_mock.assert_not_awaited()


@pytest.mark.parametrize(
    ("code", "expected_error"),
    [
        (InstallNetworkErrorCode.INVALID_HOST, "invalid_install_address"),
        (InstallNetworkErrorCode.RESOLUTION_FAILED, "install_resolution_failed"),
        (InstallNetworkErrorCode.RESOLUTION_TIMEOUT, "install_resolution_timeout"),
        (InstallNetworkErrorCode.TOO_MANY_RESULTS, "install_too_many_addresses"),
        (InstallNetworkErrorCode.PINNED_TARGET_REMOVED, "install_target_changed"),
    ],
)
async def test_install_network_refusal_precedes_all_panel_contact(
    hass: HomeAssistant,
    code: InstallNetworkErrorCode,
    expected_error: str,
) -> None:
    """Unsafe or unresolved targets cannot reach HTTP or ADB from the install flow."""
    health_mock = AsyncMock()
    probe_mock = AsyncMock()
    with (
        patch(
            "custom_components.panel_assistant.config_flow.async_pin_install_target",
            AsyncMock(side_effect=InstallNetworkError(code)),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            health_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": expected_error}
    health_mock.assert_not_awaited()
    probe_mock.assert_not_awaited()


def _port_8888_refused() -> CannotConnectError:
    """The health read's error when the panel's port 8888 refuses the connection."""
    error = CannotConnectError()
    error.__cause__ = ConnectionRefusedError(111, "Connection refused")
    return error


async def test_install_uses_pinned_address_for_health_and_adb(
    hass: HomeAssistant, install_network_pin: SimpleNamespace
) -> None:
    """The display identity stays original while both protocols use the LAN pin."""
    health_mock = AsyncMock(side_effect=_port_8888_refused())
    probe_mock = AsyncMock(return_value=_probe("adb_unreachable"))
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient"
        ) as client_class,
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        client_class.return_value.async_get_health = health_mock
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "Panel.local"}
        )

    assert result["errors"] == {"base": "app_port_refused"}
    install_network_pin.pin.assert_awaited_once()
    assert install_network_pin.pin.await_args.args[1].stored_value == "panel.local"
    assert client_class.call_args.args[1].stored_value == "192.168.1.23"
    assert probe_mock.await_args.args[0].stored_value == "192.168.1.23"
    assert health_mock.await_count == 1


async def test_install_existing_panel_requires_confirmation(
    hass: HomeAssistant,
) -> None:
    """A healthy installation is connected only after an explicit confirmation."""
    probe_mock = AsyncMock()
    health_mock = AsyncMock(return_value=HEALTH)
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            health_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        confirm = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: " PANEL.local "}
        )

        assert confirm["type"] is FlowResultType.MENU
        assert confirm["step_id"] == "found_panel"
        assert confirm["menu_options"] == ["connect_found", "add_panel"]
        assert confirm["description_placeholders"] == {
            "address": "panel.local",
            "version": "0.9.0",
        }
        assert not hass.config_entries.async_entries(DOMAIN)
        probe_mock.assert_not_awaited()

        result = await _connect_found(hass, confirm)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "alpha"
    assert result["data"] == {CONF_ADDRESS: "panel.local"}
    assert result["result"].unique_id is None
    # Entry setup checks health and operation ownership after the two flow checks.
    assert health_mock.await_count == 4


async def test_install_existing_panel_rechecks_health_before_create(
    hass: HomeAssistant,
) -> None:
    """Confirmation refuses an installation that stopped answering meanwhile."""
    health_mock = AsyncMock(side_effect=[HEALTH, CannotConnectError])
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        form = await _start_step(hass, "add_panel")
        confirm = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        result = await _connect_found(hass, confirm)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": "cannot_connect"}
    assert health_mock.await_count == 2
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_existing_panel_revalidates_pin_before_confirmation(
    hass: HomeAssistant,
) -> None:
    """A healthy endpoint cannot be connected through a changed DNS target."""
    health_mock = AsyncMock(return_value=HEALTH)
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        form = await _start_step(hass, "add_panel")
        confirm = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        with patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_revalidate_install_target",
            AsyncMock(
                side_effect=InstallNetworkError(
                    InstallNetworkErrorCode.PINNED_TARGET_REMOVED
                )
            ),
        ):
            result = await _connect_found(hass, confirm)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": "install_target_changed"}
    assert health_mock.await_count == 1
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_existing_panel_handles_unexpected_confirmation_failure(
    hass: HomeAssistant,
) -> None:
    """An unexpected revalidation failure creates no entry."""
    health_mock = AsyncMock(side_effect=[HEALTH, RuntimeError("unexpected")])
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        form = await _start_step(hass, "add_panel")
        confirm = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        result = await _connect_found(hass, confirm)

    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": "unknown"}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_found_panel_back_option_returns_to_prefilled_address_form(
    hass: HomeAssistant,
) -> None:
    """Going back from a found panel keeps the typed address and connects nothing."""
    health_mock = AsyncMock(return_value=HEALTH)
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: " PANEL.local "}
        )
        assert found["step_id"] == "found_panel"
        back = await hass.config_entries.flow.async_configure(
            found["flow_id"], {"next_step_id": "add_panel"}
        )

    assert back["type"] is FlowResultType.FORM
    assert back["step_id"] == "add_panel"
    assert back["errors"] == {}
    [address_key] = back["data_schema"].schema
    assert address_key == CONF_ADDRESS
    assert address_key.description == {"suggested_value": "panel.local"}
    assert health_mock.await_count == 1
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_connect_found_failure_returns_to_address_form_and_can_retry(
    hass: HomeAssistant,
) -> None:
    """A failed connect lands on the prefilled address form, never a dead end."""
    # Found, failed connect, found again, connect, then the new entry's refresh.
    health_mock = AsyncMock(
        side_effect=[HEALTH, CannotConnectError, HEALTH, HEALTH, HEALTH]
    )
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        form = await _start_step(hass, "add_panel")
        found = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        failed = await _connect_found(hass, found)

        assert failed["type"] is FlowResultType.FORM
        assert failed["step_id"] == "add_panel"
        assert failed["errors"] == {"base": "cannot_connect"}
        [address_key] = failed["data_schema"].schema
        assert address_key.description == {"suggested_value": "panel.local"}
        assert not hass.config_entries.async_entries(DOMAIN)

        again = await hass.config_entries.flow.async_configure(
            failed["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        result = await _connect_found(hass, again)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: "panel.local"}


@pytest.mark.parametrize(
    ("address", "port"),
    [("panel.local", 8888), ("panel.local:17242", 17242)],
    ids=["default", "custom"],
)
@pytest.mark.parametrize(
    "health",
    [HEALTH, CannotConnectError, InvalidResponseError],
    ids=["healthy", "unreachable", "invalid"],
)
async def test_install_requires_a_verified_port_or_host_only_first_contact(
    hass: HomeAssistant,
    install_network_pin: SimpleNamespace,
    address: str,
    port: int,
    health: object,
) -> None:
    """Never install against an unverified custom listener the app cannot honor."""
    healthy = health is HEALTH
    health_mock = (
        AsyncMock(return_value=health) if healthy else AsyncMock(side_effect=health)
    )
    probe_mock = AsyncMock(
        return_value=_probe(
            "install_candidate",
            model="WF1589T",
            serial="serial-123",
            primary_abi="arm64-v8a",
            android_sdk=31,
        )
    )
    pinned = "192.168.1.23" if port == 8888 else f"192.168.1.23:{port}"
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient"
        ) as client_class,
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        client_class.return_value.async_get_health = health_mock
        client_class.return_value.async_get_setup_state = AsyncMock(
            return_value=PanelSetupState(complete=True)
        )
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: address}
        )

    if healthy:
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "found_panel"
        assert result["description_placeholders"] == {
            "address": address,
            "version": "0.9.0",
        }
        probe_mock.assert_not_awaited()
    elif port == 8888:
        assert result.get("errors") in (None, {})
        assert result["step_id"] == "choose_version"
        probe_mock.assert_awaited_once()
        assert probe_mock.await_args.args[0].stored_value == pinned
        assert len(probe_mock.await_args.args) == 1
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "add_panel"
        assert result["errors"] == {"base": "custom_port_no_panel"}
        probe_mock.assert_not_awaited()
    health_mock.assert_awaited_once()
    assert client_class.call_args.args[1].stored_value == pinned
    install_network_pin.pin.assert_awaited_once()
    manager = await async_get_install_job_manager(hass)
    assert await manager.async_list() == ()
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_existing_duplicate_address_is_rejected(
    hass: HomeAssistant,
) -> None:
    """The install path shares the exact existing endpoint identity."""
    health_mock = AsyncMock(
        side_effect=[HEALTH, HEALTH, BETA_HEALTH, BETA_HEALTH, BETA_HEALTH]
    )
    with patch(
        "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
        health_mock,
    ):
        connect = await _start_step(hass, "add_panel")
        first = await _connect_found(
            hass,
            await hass.config_entries.flow.async_configure(
                connect["flow_id"], {CONF_ADDRESS: "PANEL.local"}
            ),
        )
        install = await _start_step(hass, "add_panel")
        duplicate = await hass.config_entries.flow.async_configure(
            install["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert duplicate["type"] is FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"


@pytest.mark.parametrize(
    "state",
    ["adb_unreachable", "installed", "migration_candidate", "retained_or_ambiguous"],
)
async def test_install_unavailable_duplicate_without_clean_probe_is_rejected(
    hass: HomeAssistant,
    state: str,
) -> None:
    """An unavailable endpoint is not proof that its app was removed."""
    MockConfigEntry(
        domain=DOMAIN,
        title="Configured panel",
        data={CONF_ADDRESS: "panel.local"},
    ).add_to_hass(hass)
    health_mock = AsyncMock(side_effect=CannotConnectError)
    probe_mock = AsyncMock(return_value=_probe(state))
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            health_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        install = await _start_step(hass, "add_panel")
        duplicate = await hass.config_entries.flow.async_configure(
            install["flow_id"], {CONF_ADDRESS: "PANEL.local"}
        )

    assert duplicate["type"] is FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"
    health_mock.assert_awaited_once()
    probe_mock.assert_awaited_once()


@pytest.mark.parametrize("health_error", [CannotConnectError, InvalidResponseError])
@pytest.mark.parametrize(
    "choice", [{}, {"release_candidate": "stable"}, {"release_candidate": "v0.9.7"}]
)
async def test_install_candidate_readiness_is_non_mutating_until_confirmation(
    hass: HomeAssistant,
    health_error: type[Exception],
    choice: dict[str, str],
    install_release_catalog: AsyncMock,
) -> None:
    """Both absent and invalid health fall through to a clean ADB classification."""
    probe_mock = AsyncMock(
        return_value=_probe(
            "install_candidate",
            model="WF1589T",
            serial="serial-123",
            primary_abi="arm64-v8a",
            android_sdk=31,
        )
    )
    release_mock = AsyncMock(return_value=RELEASE)
    if choice.get("release_candidate") == "v0.9.7":
        install_release_catalog.return_value = [
            {"tag": "v0.9.8-rc1", "prerelease": True},
            {"tag": RELEASE.tag, "prerelease": False},
        ]
    install_release_catalog.return_value[0]["name"] = "Panel Assistant 0.9.7 (stable)"
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=health_error),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            release_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        choose = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "Panel.local"}
        )
        assert choose["step_id"] == "choose_version"
        release_mock.assert_not_awaited()
        fields = FlowManagerIndexView(hass.config_entries.flow)._prepare_result_json(
            choose
        )["data_schema"]
        release_field = next(
            field for field in fields if field["name"] == "release_candidate"
        )
        assert release_field["default"] == "stable"
        assert [
            option["label"] for option in release_field["selector"]["select"]["options"]
        ] == [
            release.get("name", release["tag"])
            for release in install_release_catalog.return_value
        ]
        # An omitted choice takes the recommended PA-channel release.
        confirm = await hass.config_entries.flow.async_configure(
            choose["flow_id"], choice
        )

        assert confirm["type"] is FlowResultType.FORM
        assert confirm["step_id"] == "confirm_install_candidate"
        assert confirm["description_placeholders"] == {
            **INSTALL_RECOVERY_PLACEHOLDERS,
            "address": "panel.local",
            "model": "WF1589T",
            "serial": "serial-123",
            "abi": "arm64-v8a",
            "sdk": "31",
            "version": "0.9.7",
            "tag": "v0.9.7",
            "sha256": "a" * 64,
            "portal_note": "",
        }
        assert not hass.config_entries.async_entries(DOMAIN)
        probe_mock.assert_awaited_once()
        assert len(probe_mock.await_args.args) == 1
        assert probe_mock.await_args.args[0].stored_value == "192.168.1.23"
        release_mock.assert_awaited_once_with(
            hass, "v0.9.7" if choice.get("release_candidate") == "v0.9.7" else None
        )

        refreshed = await hass.config_entries.flow.async_configure(confirm["flow_id"])
        assert (
            refreshed["description_placeholders"] == confirm["description_placeholders"]
        )

        assert refreshed["type"] is FlowResultType.FORM

    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_classification_error_can_retry_to_candidate(
    hass: HomeAssistant,
) -> None:
    """The same address form can recover from a transient classification failure."""
    probe_mock = AsyncMock(
        side_effect=[
            _probe("adb_unreachable"),
            _probe(
                "install_candidate",
                model="WF1589T",
                serial="serial-123",
                primary_abi="arm64-v8a",
                android_sdk=31,
            ),
        ]
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=_port_8888_refused()),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        refused = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        recovered = await _choose_version(
            hass,
            await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            ),
        )

    assert refused["errors"] == {"base": "app_port_refused"}
    assert recovered["type"] is FlowResultType.FORM
    assert recovered["step_id"] == "confirm_install_candidate"
    assert probe_mock.await_count == 2


async def test_install_candidate_without_identity_fails_closed(
    hass: HomeAssistant,
) -> None:
    """A backend cannot promote package absence without complete target facts."""
    release_mock = AsyncMock()
    incomplete = _probe(
        "install_candidate",
        model=None,
        serial=None,
        primary_abi=None,
        android_sdk=None,
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            AsyncMock(return_value=incomplete),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            release_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert result["errors"] == {"base": "retained_or_ambiguous"}
    await assert_names_recovery_page(hass, "config.error.retained_or_ambiguous", result)
    release_mock.assert_not_awaited()
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    ("state", "expected_error"),
    [
        ("adb_unreachable", "app_port_refused"),
        ("retained_or_ambiguous", "retained_or_ambiguous"),
        ("incompatible", "incompatible"),
    ],
)
async def test_install_classification_refusals_return_to_address_form(
    hass: HomeAssistant, state: str, expected_error: str
) -> None:
    """Every unsafe target state is specific, actionable, and retryable."""
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=_port_8888_refused()),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            AsyncMock(return_value=_probe(state)),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": expected_error}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_unauthorized_requires_physical_approval_without_creating_key(
    hass: HomeAssistant,
) -> None:
    """The read-only first probe cannot create or offer Home Assistant's ADB key.

    Only choosing a version to install starts the authorization.
    """
    signer_mock = AsyncMock()
    probe_mock = AsyncMock(return_value=_probe("adb_unauthorized"))
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_adb_signer",
            signer_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        choose = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "Panel.local"}
        )
        assert choose["step_id"] == "choose_version"
        assert choose["description_placeholders"] == {"address": "panel.local"}

    signer_mock.assert_not_awaited()
    probe_mock.assert_awaited_once()
    assert len(probe_mock.await_args.args) == 1
    assert probe_mock.await_args.args[0].stored_value == "192.168.1.23"
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_authorization_revalidates_pin_before_loading_key(
    hass: HomeAssistant,
) -> None:
    """DNS drift blocks the authorization attempt before a key can be offered."""
    signer_mock = AsyncMock()
    probe_mock = AsyncMock(return_value=_probe("adb_unauthorized"))
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_adb_signer",
            signer_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        choose = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        with patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_revalidate_install_target",
            AsyncMock(
                side_effect=InstallNetworkError(
                    InstallNetworkErrorCode.PINNED_TARGET_REMOVED
                )
            ),
        ) as revalidate_mock:
            result = await _choose_version(hass, choose)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "authorize_adb"
    assert result["errors"] == {"base": "install_target_changed"}
    revalidate_mock.assert_awaited_once()
    signer_mock.assert_not_awaited()
    assert probe_mock.await_count == 1
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    ("model", "display"),
    [
        ("WF1589T", "WF1589T"),
        (
            "![Panel](https://example.invalid) <img> &amp; `x` \\ *_{}",
            "&#33;&#91;Panel&#93;&#40;https&#58;&#47;&#47;example&#46;invalid&#41; "
            "&#60;img&#62; &#38;amp; &#96;x&#96; &#92; &#42;&#95;&#123;&#125;",
        ),
    ],
)
async def test_install_confirmation_device_facts_are_literal(
    hass: HomeAssistant, model: str, display: str
) -> None:
    """The confirmation shown to the owner escapes device-provided facts."""
    probe = _probe(
        "install_candidate",
        model=model,
        serial="serial_123",
        primary_abi="arm64-v8a",
        android_sdk=31,
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            AsyncMock(return_value=probe),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        choose = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )
        confirm = await _choose_version(hass, choose)

    assert confirm["type"] is FlowResultType.FORM
    assert confirm["step_id"] == "confirm_install_candidate"
    assert confirm["description_placeholders"] == {
        **INSTALL_RECOVERY_PLACEHOLDERS,
        "address": "panel.local",
        "model": display,
        "serial": "serial&#95;123",
        "abi": "arm64-v8a",
        "sdk": "31",
        "version": "0.9.7",
        "tag": "v0.9.7",
        "sha256": "a" * 64,
        "portal_note": "",
    }


async def test_install_authorization_credential_storage_error_is_actionable(
    hass: HomeAssistant,
) -> None:
    """Failure to durably load the ADB identity does not probe or create an entry."""
    probe_mock = AsyncMock(return_value=_probe("adb_unauthorized"))
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_adb_signer",
            AsyncMock(side_effect=AdbCredentialError),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(return_value=RELEASE),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await _choose_version(
            hass,
            await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            ),
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "authorize_adb"
    assert result["errors"] == {"base": "adb_credential_error"}
    assert probe_mock.await_count == 1
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    ("failure_at", "expected_error"),
    [
        ("signer", "unknown"),
        ("probe", "unknown"),
    ],
)
async def test_install_authorization_failures_create_no_config_entry(
    hass: HomeAssistant, failure_at: str, expected_error: str
) -> None:
    """Authorization retry failures stay in the trust checkpoint without an entry."""
    signer = object()
    signer_mock = AsyncMock(
        side_effect=RuntimeError("signer") if failure_at == "signer" else None,
        return_value=signer,
    )
    candidate = _probe(
        "install_candidate",
        model="WF1589T",
        serial="serial-123",
        primary_abi="arm64-v8a",
        android_sdk=31,
    )
    second_probe: object = RuntimeError("probe") if failure_at == "probe" else candidate
    probe_mock = AsyncMock(side_effect=[_probe("adb_unauthorized"), second_probe])
    release_mock = AsyncMock(
        side_effect=ReleaseResolutionError if failure_at == "release" else None,
        return_value=RELEASE,
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_get_adb_signer",
            signer_mock,
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            release_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await _choose_version(
            hass,
            await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            ),
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "authorize_adb"
    assert result["errors"] == {"base": expected_error}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_install_candidate_release_resolution_failure_is_non_mutating(
    hass: HomeAssistant,
) -> None:
    """An install candidate is not presented without an exact verified release."""
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            AsyncMock(
                return_value=_probe(
                    "install_candidate",
                    model="WF1589T",
                    serial="serial-123",
                    primary_abi="arm64-v8a",
                    android_sdk=31,
                )
            ),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(side_effect=ReleaseResolutionError),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await _choose_version(
            hass,
            await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            ),
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "choose_version"
    assert result["errors"] == {"base": "cannot_resolve_release"}
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_unexpected_release_failure_is_not_misclassified(
    hass: HomeAssistant,
) -> None:
    """Only the resolver's expected refusal becomes a release availability error."""
    clean = _probe(
        "install_candidate",
        model="WF1589T",
        serial="serial-123",
        primary_abi="arm64-v8a",
        android_sdk=31,
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=CannotConnectError),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            AsyncMock(return_value=clean),
        ),
        patch(
            "custom_components.panel_assistant.config_flow.async_resolve_install_choice",
            AsyncMock(side_effect=RuntimeError("unexpected")),
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await _choose_version(
            hass,
            await hass.config_entries.flow.async_configure(
                form["flow_id"], {CONF_ADDRESS: "panel.local"}
            ),
        )

    assert result["step_id"] == "choose_version"
    assert result["errors"] == {"base": "unknown"}
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    ("health_error", "probe_result"),
    [
        (RuntimeError("health"), _probe("install_candidate")),
        (CannotConnectError(), RuntimeError("probe")),
        (
            CannotConnectError(),
            SimpleNamespace(state=SimpleNamespace(value="future_state")),
        ),
    ],
)
async def test_install_unexpected_failures_are_safe(
    hass: HomeAssistant, health_error: Exception, probe_result: object
) -> None:
    """Unknown failures and future states neither escape nor create an entry."""
    probe_mock = (
        AsyncMock(side_effect=probe_result)
        if isinstance(probe_result, Exception)
        else AsyncMock(return_value=probe_result)
    )
    with (
        patch(
            "custom_components.panel_assistant.config_flow.HaPaneldClient.async_get_health",
            AsyncMock(side_effect=health_error),
        ),
        patch_everywhere(
            "custom_components.panel_assistant.config_flow.async_probe_install_target",
            probe_mock,
        ),
    ):
        form = await _start_step(hass, "add_panel")
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_ADDRESS: "panel.local"}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_panel"
    assert result["errors"] == {"base": "unknown"}
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize(
    "step_method",
    [
        "async_step_authorize_adb",
        "async_step_connect_found",
        "async_step_confirm_install_candidate",
    ],
)
async def test_stale_confirmation_submission_fails_closed(
    hass: HomeAssistant, step_method: str
) -> None:
    """A confirmation cannot succeed after its retained flow state is lost."""
    flow = HaPaneldConfigFlow()
    flow.hass = hass
    result = await getattr(flow, step_method)({})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unknown"
