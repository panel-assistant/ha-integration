"""Panel Assistant's modules must not grow their import loop back.

An import inside a function hides a loop between modules: neither can be read,
tested or moved without the other. The lists of looped imports and modules may
only shrink: needing a new entry is the signal to move what the two modules
share into a module that imports neither. `python tests/import_graph.py` prints
the graph.
"""

from __future__ import annotations

from .import_graph import loops, read_imports

# Deferred for a reason of their own, which a module move would not remove.
KEPT: dict[tuple[str, str], str] = {
    ("notifications", "assist_satellite"): (
        "needs Home Assistant's optional Assist integrations"
    ),
    ("voice_platform", "assist_satellite"): (
        "needs Home Assistant's optional Assist integrations"
    ),
    ("bluetooth_proxy", "bluetooth_scanner"): (
        "needs Home Assistant's optional bluetooth integration"
    ),
}

# Deferred only because the two modules import each other, directly or not.
DEFERRED: dict[str, set[str]] = {
    "config_flow": {"local_account", "options_flow"},
    "coordinator": {
        "device_setup",
        "repairs_failure",
        "transport_binding",
        "vendor_recovery",
    },
    "device_setup": {"config_flow", "install_jobs", "repairs_failure"},
    "discovery": {"install_jobs", "profile_discovery_runtime"},
    "ha_certificate_recovery": {"coordinator", "install_jobs", "repairs_not_signed_in"},
    "identity": {"discovery", "repairs_removal", "transport_binding"},
    "local_account": {"local_account_transport", "removed_panels"},
    "options_flow": {"panel_report", "repairs"},
    "panel_backup": {"panel_backup_durability", "panel_backup_reclaim"},
    "panel_backup_durability": {"panel_backup"},
    "profile_discovery_runtime": {"discovery"},
    "repairs": {"device_setup"},
    "repairs_failure": {
        "device_setup",
        "install_executor",
        "install_jobs",
        "update_errors",
    },
    "repairs_floor": {"repairs_failure"},
    "repairs_not_signed_in": {"local_account"},
    "repairs_removal": {"config_flow"},
    "repairs_root": {"coordinator"},
    "repairs_send": {"repairs"},
    "repairs_webview": {"repairs_failure"},
    "saved_account": {"foreign_ha"},
    "session_carrier": {"repairs_restore"},
    "transport": {
        "install_jobs",
        "profile_convergence",
        "repairs_not_signed_in",
        "wake_clips",
    },
    "transport_binding": {
        "foreign_ha",
        "local_account",
        "local_account_transport",
        "repairs_not_signed_in",
    },
    "ui_relay": {"profile_library", "profile_migration"},
    "update_offer": {"update_route"},
}

# Every module that can reach itself through the imports above.
LOOP: set[str] = {
    "blob",
    "browser_delivery",
    "browser_panel",
    "config_flow",
    "coordinator",
    "device_setup",
    "discovery",
    "embed",
    "foreign_ha",
    "ha_certificate_recovery",
    "identity",
    "install_executor",
    "install_jobs",
    "local_account",
    "local_account_transport",
    "options_flow",
    "panel_backup",
    "panel_backup_durability",
    "panel_backup_reclaim",
    "panel_report",
    "profile_convergence",
    "profile_discovery_runtime",
    "profile_library",
    "profile_migration",
    "removal",
    "removed_panels",
    "repairs",
    "repairs_failure",
    "repairs_floor",
    "repairs_not_signed_in",
    "repairs_removal",
    "repairs_restore",
    "repairs_root",
    "repairs_send",
    "repairs_webview",
    "saved_account",
    "session_carrier",
    "transport",
    "transport_binding",
    "ui_relay",
    "update_coordinator",
    "update_errors",
    "update_offer",
    "update_panel_install",
    "update_route",
    "vendor_recovery",
    "wake_clips",
    "wake_words",
    "webview_supply",
}


def test_deferred_imports_only_shrink() -> None:
    deferred = {found.edge for found in read_imports() if found.function}
    looped = {(source, target) for source in DEFERRED for target in DEFERRED[source]}

    assert not looped & KEPT.keys()
    assert deferred - looped - KEPT.keys() == set(), "import these at module level"
    assert (looped | KEPT.keys()) - deferred == set(), "remove these from the list"


def test_import_loop_only_shrinks() -> None:
    looped = set().union(*loops(found.edge for found in read_imports()))

    assert looped - LOOP == set(), "these joined the import loop"
    assert LOOP - looped == set(), "these left the loop: remove them from the list"
