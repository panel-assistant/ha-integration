"""Vendor setup Panel Assistant applies during installation, and hands back.

This is Panel Assistant's custom support: the panel- and vendor-specific steps
on its install, update, repair and removal paths live here and in the browser
twin ``vendor-provisioning.mjs``, so generic code holds no vendor names. The
grant step that every install, update and repair runs appends
``VENDOR_PROBE`` and asks ``needs_vendor_setup``; removal runs the restore
program, which acts only on a record a setup left. A device profile cannot
select these steps, because they run over ADB before the app answers and on
panels whose installed build predates any such profile field.

Panels that use it, and why:

- Meta Portal (every codename in ``META_PORTAL_DEVICES``): Meta's dream,
  swipe-up bar and package verifier, below.
- Shelly Wall Display (any with Shelly's ``cloud.shelly.stargate`` launcher):
  the launcher's corner overlay, below.

Two vendor recipes. Meta's Portal: Meta's dream service starts on every sleep
whatever ``screensaver_enabled`` says and sends HOME, and Meta's control centre
draws a swipe-up bar over the panel app. Installation blanks both dream
components and denies that bar its overlay; removal puts back what was there
before. Shelly's Wall Displays: Shelly's launcher draws a corner overlay over
every app; installation denies it that overlay, which leaves the launcher
itself installed and reachable from the panel app's launcher button. It is
found by its package, not a codename, so every Wall Display on that firmware
gets it, and removal puts its overlay mode back.

Meta also ships a package verifier (``com.facebook.appverifier``) that rejects
every app Meta did not sign, so the Panel Assistant app could never update
itself through Android's tap-confirmed installer. Meta has ended support, so
installation switches the global ``package_verifier_enable`` off and removal
puts back the value it found. That value has its own record: Portals set up
before it hold the screensaver record, written once, and gain this one on
their next setup.

The values Meta had are recorded on the panel itself before anything changes,
in a file the panel's shell owns. That record is the one place both install
paths (network ADB here, browser USB in ``vendor-provisioning.mjs``) write and
the removal path reads: a USB-installed panel has nothing in Home Assistant to
carry it, and the record outlives the app it was made for. It is written once:
a retry reads the blanked values back, and must never record those as Meta's.
Nothing is changed until the record reads back, so a panel never holds a
change it could not undo.

The programs are shell text sent unchanged by both installers; the browser
module states them again by value and a test compares the two.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar, Final

from .app_identity import is_launch_component

#: Meta's device codenames for the Portals with a screen: ``omni`` is the
#: Android 10 image of the 10" (2nd gen), ``aloha`` the Android 9 (1st gen) one,
#: ``cipher`` the Portal+ (2nd gen) and ``terry`` the Portal Go. The app's
#: ``MetaPortalSupport.PORTAL_FAMILY_DEVICES`` names the same four.
META_PORTAL_DEVICES: Final = ("omni", "aloha", "cipher", "terry")
#: Meta's own values, recorded in place of a value someone already blanked.
META_SCREENSAVER_COMPONENTS: Final = (
    "com.facebook.alohaapps.launcher/"
    "com.facebook.aloha.app.home.touch.HomeDreamService,"
    "com.facebook.alohaapps.superframe/"
    "com.facebook.alohaapps.superframe.SuperframeDream"
)
META_SCREENSAVER_DEFAULT_COMPONENT: Final = (
    "com.facebook.alohaapps.launcher/com.facebook.aloha.app.home.touch.HomeDreamService"
)
META_CONTROL_CENTER: Final = "com.facebook.alohaapps.controlcenter"
META_RESTORE_RECORD: Final = "/data/local/tmp/panel-assistant-meta-portal-restore"
#: Shelly's launcher, which draws the corner overlay on every Wall Display.
SHELLY_LAUNCHER: Final = "cloud.shelly.stargate"
#: Shelly Wall Display codenames whose 2.8.6+ firmware keeps Stargate as HOME.
SHELLY_HOME_LOCKDOWN_DEVICES: Final = ("jenna", "blake", "cally", "maverick", "dayna")
#: Hardware model prefixes for the same V2 Wall Display family.
_SHELLY_V2_MODEL_PREFIXES: Final = ("sawd-3", "sawd-4", "sawd-5", "sawd-6")
_SHELLY_HOME_LOCKDOWN_MIN_VERSION: Final = (2, 8, 6)
_SHELLY_VERSION = re.compile(
    r"^(?:[^/\s]+/)?([0-9]+)\.([0-9]+)\.([0-9]+)(?:[-+.][^\s]*)?$", flags=re.ASCII
)
#: Shell read of Shelly's installed launcher versionName.
SHELLY_VERSION_QUERY: Final = (
    f"dumpsys package {SHELLY_LAUNCHER} 2>/dev/null "
    "| sed -n 's/^ *versionName=//p' | head -n 1"
)
#: Removal hands HOME to the vendor's launcher over ADB when the app could not
#: hand it back. Shelly's Wall Displays only: Stargate is a protected
#: device-owner package, so an ordinary app cannot make it HOME, but the
#: panel's shell can. Elsewhere the command fails and changes nothing.
VENDOR_HOME_COMMAND: Final = (
    f"cmd package set-home-activity {SHELLY_LAUNCHER}/.activities.SplashActivity"
)
#: The launchers that command makes HOME.
VENDOR_HOME_PACKAGES: Final = frozenset({SHELLY_LAUNCHER})
SHELLY_RESTORE_RECORD: Final = "/data/local/tmp/panel-assistant-shelly-restore"
META_VERIFIER_RECORD: Final = (
    "/data/local/tmp/panel-assistant-meta-portal-verifier-restore"
)
_VERIFIER: Final = "package_verifier_enable"

_SETTINGS: Final = ("screensaver_components", "screensaver_default_component")
_OVERLAY_MODES: Final = ("allow", "ignore", "deny", "default", "foreground")
_RECORD_VALUE = re.compile(r"[\x20-\x7e]{0,4096}", flags=re.ASCII)

# The control centre's overlay mode as one word: absent when Meta's package is
# not there, unknown when Android's answer cannot be read.
_OVERLAY_FUNCTION: Final = (
    "hp_overlay() { "
    f'if [ -z "$(pm path {META_CONTROL_CENTER} 2>/dev/null)" ]; '
    "then echo absent; return; fi; "
    f"hp_mode=$(appops get {META_CONTROL_CENTER} SYSTEM_ALERT_WINDOW 2>/dev/null)"
    " || { echo unknown; return; }; "
    'case "$hp_mode" in "SYSTEM_ALERT_WINDOW: "*) '
    "hp_mode=${hp_mode#SYSTEM_ALERT_WINDOW: }; hp_mode=${hp_mode%%;*} ;; "
    '*"Default mode: "*) hp_mode=${hp_mode##*Default mode: } ;; '
    "*) hp_mode=unknown ;; esac; "
    f'case "$hp_mode" in {"|".join(_OVERLAY_MODES)}) echo "$hp_mode" ;; '
    "*) echo unknown ;; esac; }"
)
_QUIET: Final = ">/dev/null 2>&1"
# The same word for Shelly's launcher.
_SHELLY_OVERLAY_FUNCTION: Final = _OVERLAY_FUNCTION.replace(
    "hp_overlay()", "hp_shelly_overlay()"
).replace(META_CONTROL_CENTER, SHELLY_LAUNCHER)


#: Read by the install grant step after its HOME readback: the device codename
#: and whether Shelly's launcher is installed. ``needs_vendor_setup`` reads the
#: two lines back.
VENDOR_PROBE: Final = (
    'echo "device:$(getprop ro.product.device)"',
    f'if [ -n "$(pm path {SHELLY_LAUNCHER} 2>/dev/null)" ]; '
    "then echo vendor:shelly; else echo vendor:none; fi",
)


def is_shelly_home_lockdown_device(device: str | None) -> bool:
    """Whether ``device`` names a Shelly V2 Wall Display whose 2.8.6+ keeps HOME."""
    if not device:
        return False
    normalized = device.strip().casefold()
    return normalized in SHELLY_HOME_LOCKDOWN_DEVICES or normalized.startswith(
        _SHELLY_V2_MODEL_PREFIXES
    )


def shelly_keeps_home_screen(device: str | None, stargate_version: str | None) -> bool:
    """Whether a Shelly panel's firmware keeps Stargate as Android's home screen."""
    if not is_shelly_home_lockdown_device(device) or not stargate_version:
        return False
    match = _SHELLY_VERSION.fullmatch(stargate_version.strip())
    if match is None:
        return False
    parsed = (int(match[1]), int(match[2]), int(match[3]))
    return parsed >= _SHELLY_HOME_LOCKDOWN_MIN_VERSION


#: Shell lines reading the device codename and Shelly's installed versionName.
SHELLY_HOME_LOCKDOWN_PROBE: Final = (
    'echo "device:$(getprop ro.product.device 2>/dev/null)"',
    f'echo "stargate_version:$({SHELLY_VERSION_QUERY})"',
)


def shelly_home_lockdown_command(nonce: str) -> str:
    """Read the device codename and Shelly's installed version in one shell."""
    if not re.fullmatch(r"[a-f0-9]{32}", nonce):
        raise VendorResponseError
    return "; ".join(
        (
            f"echo HAPANELD_SHELLY_LOCKDOWN_BEGIN:{nonce}",
            *SHELLY_HOME_LOCKDOWN_PROBE,
            f"echo HAPANELD_SHELLY_LOCKDOWN_END:{nonce}:0",
        )
    )


def parse_shelly_home_lockdown(lines: list[str]) -> bool:
    """Whether the framed probe proves Shelly keeps the home screen."""
    if (
        len(lines) != 2
        or not lines[0].startswith("device:")
        or not lines[1].startswith("stargate_version:")
    ):
        raise VendorResponseError
    return shelly_keeps_home_screen(
        lines[0].removeprefix("device:"),
        lines[1].removeprefix("stargate_version:"),
    )


def needs_vendor_setup(device: str, vendor: str) -> bool | None:
    """Whether ``VENDOR_PROBE`` found a panel a recipe here serves.

    None when either line is not one the probe prints.
    """
    if not device.startswith("device:") or vendor not in (
        "vendor:shelly",
        "vendor:none",
    ):
        return None
    return device.removeprefix("device:") in META_PORTAL_DEVICES or (
        vendor == "vendor:shelly"
    )


def _read_back() -> tuple[str, ...]:
    return (
        *(
            f"hp_value=$(settings get secure {name}) "
            f'&& echo "{name}=$hp_value" || echo unreadable:{name}'
            for name in _SETTINGS
        ),
        'echo "controlcenter_overlay=$(hp_overlay)"',
        f"hp_value=$(settings get global {_VERIFIER}) "
        f'&& echo "{_VERIFIER}=$hp_value" || echo unreadable:{_VERIFIER}',
    )


def _verifier_setup() -> tuple[str, str, str]:
    """Record Meta's verifier setting once, show the record, then switch it off.

    A value already off is recorded as Meta's default, on, as a blanked dream
    is recorded as Meta's dream.
    """
    path = META_VERIFIER_RECORD
    record = (
        f"if [ ! -f {path} ]; then "
        f"if hp_v=$(settings get global {_VERIFIER}); then "
        '[ "$hp_v" != 0 ] || hp_v=1; '
        f"printf '{_VERIFIER}=%s\\n' \"$hp_v\" "
        f"> {path}.part && mv {path}.part {path}; "
        f"rm -f {path}.part; fi; fi"
    )
    show_record = (
        f"if [ -f {path} ]; then "
        'while IFS= read -r hp_line; do echo "verifier_record:$hp_line"; '
        f"done < {path}; fi"
    )
    apply = (
        f"if [ -f {path} ]; then "
        f'hp_value=$(settings get global {_VERIFIER}) && [ "$hp_value" = 0 ] || '
        f"settings put global {_VERIFIER} 0 {_QUIET}; fi"
    )
    return record, show_record, apply


def _shelly_setup() -> str:
    """Record the launcher's overlay mode once, then deny it, and read it back.

    Only a mode Android actually reports is recorded. When the mode cannot be
    read nothing is recorded and nothing is denied, so removal can always put
    back the launcher's real mode; the next launch or update tries again.
    """
    path = SHELLY_RESTORE_RECORD
    return "; ".join(
        (
            _SHELLY_OVERLAY_FUNCTION,
            "echo vendor:shelly",
            f"if [ ! -f {path} ]; then "
            'hp_o=$(hp_shelly_overlay); case "$hp_o" in '
            "allow|ignore|deny|default|foreground) "
            f"printf 'stargate_overlay=%s\\n' \"$hp_o\" > {path}.part && "
            f"mv {path}.part {path}; rm -f {path}.part ;; esac; fi",
            f"if [ -f {path} ]; then "
            'while IFS= read -r hp_line; do echo "record:$hp_line"; '
            f"done < {path}; "
            'case "$(hp_shelly_overlay)" in absent|deny) ;; '
            f"*) appops set {SHELLY_LAUNCHER} SYSTEM_ALERT_WINDOW deny {_QUIET} ;; "
            "esac; fi",
            'echo "stargate_overlay=$(hp_shelly_overlay)"',
        )
    )


def shelly_overlay_read_command(nonce: str) -> str:
    """Read Shelly's launcher overlay mode and any restore record without writing."""
    path = SHELLY_RESTORE_RECORD
    return "; ".join(
        (
            f"echo HAPANELD_SHELLY_OVERLAY_BEGIN:{nonce}",
            _SHELLY_OVERLAY_FUNCTION,
            "echo vendor:shelly",
            f"if [ -f {path} ]; then "
            'while IFS= read -r hp_line; do echo "record:$hp_line"; done '
            f"< {path}; fi",
            'echo "stargate_overlay=$(hp_shelly_overlay)"',
            f"echo HAPANELD_SHELLY_OVERLAY_END:{nonce}:0",
        )
    )


def shelly_overlay_set_command(nonce: str, *, show: bool) -> str:
    """Hide or show Shelly's launcher overlay while preserving the undo record."""
    if not show:
        return "; ".join(
            (
                f"echo HAPANELD_SHELLY_OVERLAY_BEGIN:{nonce}",
                _shelly_setup(),
                f"echo HAPANELD_SHELLY_OVERLAY_END:{nonce}:0",
            )
        )
    path = SHELLY_RESTORE_RECORD
    return "; ".join(
        (
            f"echo HAPANELD_SHELLY_OVERLAY_BEGIN:{nonce}",
            _SHELLY_OVERLAY_FUNCTION,
            "echo vendor:shelly",
            'hp_now=$(hp_shelly_overlay); case "$hp_now" in absent|allow) ;; '
            "ignore|deny|default|foreground) "
            f"if [ ! -f {path} ]; then "
            f"printf 'stargate_overlay=%s\\n' \"$hp_now\" > {path}.part && "
            f"mv {path}.part {path}; rm -f {path}.part; fi; "
            f"if [ -f {path} ]; then "
            f"appops set {SHELLY_LAUNCHER} SYSTEM_ALERT_WINDOW allow {_QUIET}; "
            "fi ;; esac",
            f"if [ -f {path} ]; then "
            'while IFS= read -r hp_line; do echo "record:$hp_line"; done '
            f"< {path}; fi",
            'echo "stargate_overlay=$(hp_shelly_overlay)"',
            f"echo HAPANELD_SHELLY_OVERLAY_END:{nonce}:0",
        )
    )


def vendor_setup_command(nonce: str) -> str:
    """Record Meta's values once, then blank the dreams and deny the bar.

    Every write is skipped when Android already reads the wanted value, so a
    retry writes nothing; each value is read back after.
    """
    path = META_RESTORE_RECORD
    record = (
        f"if [ ! -f {path} ]; then "
        "if hp_c=$(settings get secure screensaver_components) && "
        "hp_d=$(settings get secure screensaver_default_component); then "
        f"[ -n \"$hp_c\" ] || hp_c='{META_SCREENSAVER_COMPONENTS}'; "
        f"[ -n \"$hp_d\" ] || hp_d='{META_SCREENSAVER_DEFAULT_COMPONENT}'; "
        'hp_o=$(hp_overlay); case "$hp_o" in deny|unknown) hp_o=allow ;; esac; '
        "printf 'screensaver_components=%s\\nscreensaver_default_component=%s\\n"
        'controlcenter_overlay=%s\\n\' "$hp_c" "$hp_d" "$hp_o" '
        f"> {path}.part && mv {path}.part {path}; "
        f"rm -f {path}.part; fi; fi"
    )
    show_record = (
        f"if [ -f {path} ]; then "
        'while IFS= read -r hp_line; do echo "record:$hp_line"; '
        f"done < {path}; fi"
    )
    apply = (
        f"if [ -f {path} ]; then "
        + "".join(
            f'hp_value=$(settings get secure {name}) && [ -z "$hp_value" ] || '
            f"settings put secure {name} '' {_QUIET}; "
            for name in _SETTINGS
        )
        + 'case "$(hp_overlay)" in absent|deny) ;; '
        f"*) appops set {META_CONTROL_CENTER} SYSTEM_ALERT_WINDOW deny {_QUIET} ;; "
        "esac; fi"
    )
    return "; ".join(
        (
            f"echo HAPANELD_VENDOR_BEGIN:{nonce}",
            f'case "$(getprop ro.product.device)" in '
            f"{'|'.join(META_PORTAL_DEVICES)}) "
            + "; ".join(
                (
                    _OVERLAY_FUNCTION,
                    record,
                    show_record,
                    apply,
                    *_verifier_setup(),
                    *_read_back(),
                )
            )
            + f' ;; *) if [ -n "$(pm path {SHELLY_LAUNCHER} 2>/dev/null)" ]; then '
            + _shelly_setup()
            + "; else echo device:other; fi ;; esac",
            f"echo HAPANELD_VENDOR_END:{nonce}:0",
        )
    )


def vendor_restore_command(nonce: str) -> str:
    """Put back the recorded values, then forget the record once they read back.

    Each record is deleted only when every value it holds, the overlay mode
    included, reads back exactly as recorded; otherwise it stays for the next
    attempt. A panel without either record had nothing changed, and is left
    alone. One line answers for both: ``restored`` only when no record is left.
    """
    path = META_RESTORE_RECORD
    load = (
        'while IFS= read -r hp_line; do case "$hp_line" in '
        + " ".join(
            f"{name}=*) {var}=${{hp_line#*=}} ;;"
            for name, var in (
                ("screensaver_components", "hp_c"),
                ("screensaver_default_component", "hp_d"),
                ("controlcenter_overlay", "hp_o"),
            )
        )
        + f" esac; done < {path}"
    )
    put_back = "; ".join(
        f'if [ "${var}" = null ]; then settings delete secure {name} {_QUIET}; '
        f'else settings put secure {name} "${var}" {_QUIET}; fi'
        for name, var in (
            ("screensaver_components", "hp_c"),
            ("screensaver_default_component", "hp_d"),
        )
    )
    allow = (
        'case "$hp_o" in allow|ignore|default|foreground) '
        f'[ -n "$(pm path {META_CONTROL_CENTER} 2>/dev/null)" ] && '
        f'appops set {META_CONTROL_CENTER} SYSTEM_ALERT_WINDOW "$hp_o" {_QUIET} ;; esac'
    )
    # The overlay must read back as the mode recorded, not merely as something
    # other than deny: an unknown, absent or different answer keeps the record,
    # so a later hand-back can try again. A control centre recorded absent was
    # never denied, so it is restored only while it is still absent.
    verify = (
        "hp_now=$(hp_overlay); "
        'if [ "$(settings get secure screensaver_components)" = "$hp_c" ] && '
        '[ "$(settings get secure screensaver_default_component)" = "$hp_d" ] && '
        'case "$hp_o" in absent|allow|ignore|default|foreground) '
        '[ "$hp_now" = "$hp_o" ] ;; *) false ;; esac; '
        f"then rm -f {path}; else hp_r=unrestored; fi"
    )
    verifier = META_VERIFIER_RECORD
    put_back_verifier = (
        f"if [ -f {verifier} ]; then hp_v=; "
        f'while IFS= read -r hp_line; do case "$hp_line" in '
        f"{_VERIFIER}=*) hp_v=${{hp_line#*=}} ;; esac; done < {verifier}; "
        'if [ -z "$hp_v" ]; then hp_r=unrestored; else '
        f'if [ "$hp_v" = null ]; then settings delete global {_VERIFIER} {_QUIET}; '
        f'else settings put global {_VERIFIER} "$hp_v" {_QUIET}; fi; '
        f'if [ "$(settings get global {_VERIFIER})" = "$hp_v" ]; '
        f"then rm -f {verifier}; else hp_r=unrestored; fi; fi; fi"
    )
    shelly = SHELLY_RESTORE_RECORD
    shelly_restore = "; ".join(
        (
            "hp_o=",
            'while IFS= read -r hp_line; do case "$hp_line" in '
            f"stargate_overlay=*) hp_o=${{hp_line#*=}} ;; esac; done < {shelly}",
            'case "$hp_o" in allow|ignore|deny|default|foreground) '
            f'[ -n "$(pm path {SHELLY_LAUNCHER} 2>/dev/null)" ] && '
            f'appops set {SHELLY_LAUNCHER} SYSTEM_ALERT_WINDOW "$hp_o" {_QUIET} '
            ";; esac",
            'hp_now=$(hp_shelly_overlay); if [ "$hp_now" = absent ] || '
            '[ "$hp_now" = "$hp_o" ]; then '
            f"rm -f {shelly}; echo restored; else echo unrestored; fi",
        )
    )
    return "; ".join(
        (
            f"echo HAPANELD_VENDOR_RESTORE_BEGIN:{nonce}",
            _OVERLAY_FUNCTION,
            _SHELLY_OVERLAY_FUNCTION,
            f"if [ -f {path} ] || [ -f {verifier} ]; then hp_r=restored; "
            f"if [ -f {path} ]; then hp_c=; hp_d=; hp_o=; "
            + "; ".join((load, put_back, allow, verify))
            + "; fi; "
            + put_back_verifier
            + '; echo "$hp_r"; '
            + f"elif [ -f {shelly} ]; then {shelly_restore}; else echo none; fi",
            f"echo HAPANELD_VENDOR_RESTORE_END:{nonce}:0",
        )
    )


@dataclass(frozen=True, slots=True)
class VendorSetup:
    """What a Portal reported after its vendor setup, read in the same shell."""

    #: Logged when the setup did not converge.
    warning: ClassVar[str] = (
        "The panel did not take Panel Assistant's Meta Portal setup: Meta's "
        "screensaver or its swipe-up bar may still show over the panel app"
    )

    #: Meta's values as recorded before the change, or None with no record.
    record: tuple[str, str, str] | None
    screensaver_components: str | None
    screensaver_default_component: str | None
    #: allow, deny, ..., ``absent`` without Meta's package, or ``unknown``.
    control_center_overlay: str
    #: Meta's ``package_verifier_enable`` as recorded, or None with no record.
    verifier_record: str | None
    package_verifier_enable: str | None

    @property
    def converged(self) -> bool:
        """Dreams blank, bar denied, verifier off, and the undo on record."""
        return (
            self.record is not None
            and self.screensaver_components == ""
            and self.screensaver_default_component == ""
            and self.control_center_overlay in ("deny", "absent")
            and self.verifier_record is not None
            and self.package_verifier_enable == "0"
        )


@dataclass(frozen=True, slots=True)
class ShellySetup:
    """What a panel with Shelly's launcher reported after its vendor setup."""

    #: Logged when the setup did not converge.
    warning: ClassVar[str] = (
        "The panel did not take Panel Assistant's Shelly setup: Shelly's "
        "corner overlay may still show over the panel app"
    )

    #: The launcher's overlay mode as recorded before the change, or None.
    record: str | None
    #: allow, deny, ..., ``absent`` without the launcher, or ``unknown``.
    launcher_overlay: str

    @property
    def converged(self) -> bool:
        """Overlay denied, and the mode to undo it on record."""
        return self.record is not None and self.launcher_overlay in ("deny", "absent")


#: Logged when the panel's answer to the setup could not be read.
UNREAD_SETUP_WARNING: Final = (
    "The panel did not take Panel Assistant's vendor setup: on a Meta "
    "Portal, Meta's screensaver or its swipe-up bar may still show over "
    "the panel app; on a Shelly Wall Display, Shelly's corner overlay"
)
#: Logged by removal, with the restore outcome, when a record was not put back.
RESTORE_WARNING: Final = (
    "Could not put back the vendor settings Panel Assistant changed on "
    "this panel (%s): Meta's screensaver and swipe-up bar, or Shelly's "
    "corner overlay, stay off after the app is removed"
)


class VendorResponseError(ValueError):
    """The panel's answer was not one of the shapes the program prints."""


def _parse_shelly_setup(lines: list[str]) -> ShellySetup:
    modes = (*_OVERLAY_MODES, "absent", "unknown")
    records = [line for line in lines if line.startswith("record:")]
    rest = [line for line in lines if not line.startswith("record:")]
    if len(records) > 1 or len(rest) != 1:
        raise VendorResponseError
    overlay = rest[0].removeprefix("stargate_overlay=")
    if overlay == rest[0] or overlay not in modes:
        raise VendorResponseError
    record = None
    if records:
        record = records[0].removeprefix("record:stargate_overlay=")
        if record == records[0] or record not in _OVERLAY_MODES:
            raise VendorResponseError
    return ShellySetup(record, overlay)


def parse_shelly_overlay(lines: list[str]) -> ShellySetup:
    """Parse ``shelly_overlay_read_command`` or ``shelly_overlay_set_command``."""
    if lines[:1] != ["vendor:shelly"]:
        raise VendorResponseError
    return _parse_shelly_setup(lines[1:])


def parse_vendor_setup(lines: list[str]) -> VendorSetup | ShellySetup | None:
    """Return the vendor's state, or None for a panel with no vendor setup."""
    if lines == ["device:other"]:
        return None
    if lines[:1] == ["vendor:shelly"]:
        return _parse_shelly_setup(lines[1:])
    records = [line.removeprefix("record:") for line in lines if line[:7] == "record:"]
    verifier_tag = "verifier_record:"
    verifier_records = [
        line.removeprefix(verifier_tag)
        for line in lines
        if line.startswith(verifier_tag)
    ]
    rest = [
        line
        for line in lines
        if line[:7] != "record:" and not line.startswith(verifier_tag)
    ]
    if len(rest) != 4 or len(records) not in (0, 3) or len(verifier_records) > 1:
        raise VendorResponseError
    values: list[str | None] = []
    for name, line in zip((*_SETTINGS, _VERIFIER), (*rest[:2], rest[3]), strict=True):
        if line == f"unreadable:{name}":
            values.append(None)
        elif line.startswith(f"{name}=") and _RECORD_VALUE.fullmatch(line):
            values.append(line.removeprefix(f"{name}="))
        else:
            raise VendorResponseError
    overlay = rest[2].removeprefix("controlcenter_overlay=")
    if overlay == rest[2] or overlay not in (*_OVERLAY_MODES, "absent", "unknown"):
        raise VendorResponseError
    record: tuple[str, str, str] | None = None
    if records:
        keys = (*_SETTINGS, "controlcenter_overlay")
        if not all(
            line.startswith(f"{key}=") and _RECORD_VALUE.fullmatch(line)
            for key, line in zip(keys, records, strict=True)
        ):
            raise VendorResponseError
        first, second, third = (line.split("=", 1)[1] for line in records)
        record = (first, second, third)
    verifier_record: str | None = None
    if verifier_records:
        line = verifier_records[0]
        if not (line.startswith(f"{_VERIFIER}=") and _RECORD_VALUE.fullmatch(line)):
            raise VendorResponseError
        verifier_record = line.removeprefix(f"{_VERIFIER}=")
    return VendorSetup(
        record, values[0], values[1], overlay, verifier_record, values[2]
    )


def parse_vendor_restore(lines: list[str]) -> str:
    """``restored``, ``unrestored``, or ``none`` when nothing was recorded."""
    if len(lines) != 1 or lines[0] not in ("restored", "unrestored", "none"):
        raise VendorResponseError
    return lines[0]


# A client activity dump runs on Stargate's main Looper, after its synchronous
# onResume. Display changes leave a durable restart flag whose consumption
# exits that process and force-stops third-party apps. First observe the final
# configuration while foreground (Android delays stopped activity callbacks),
# then pause/resume again to consume even a flag set after the warmup resume.
# Final app launch follows that completed resume or tracked process death.
_DISPLAY_SETTLEMENT_PROGRAM: Final = r"""
hp_component=cloud.shelly.stargate/.activities.MainActivity
hp_vendor_dump() {
  hp_dump=$(timeout 2 dumpsys activity "$hp_component" 2>/dev/null) || return 1
  hp_dump_pid=$(printf '%s\n' "$hp_dump" |
    grep -F "ACTIVITY $hp_component " | sed 's/.* pid=//')
  hp_dump_state=$(printf '%s\n' "$hp_dump" |
    sed -n 's/^[[:space:]]*\(mResumed=.* mFinished=.*\)$/\1/p')
  hp_dump_config=$(printf '%s\n' "$hp_dump" |
    sed -n 's/^[[:space:]]*mCurrentConfig={\(.*\)$/\1/p')
  case "$hp_dump_pid" in ''|*[!0-9]*) return 1 ;; esac
  [ "$hp_dump_pid" = "$(pidof cloud.shelly.stargate)" ] &&
    [ -n "$hp_dump_state" ]
}
hp_font() {
  printf '%s\n' "$1" | grep -Eq '^[0-9]+([.][0-9]+)?$' || return 1
  case "$1" in *.*) printf '%s\n' "$1" | sed 's/0*$//;s/\.$//' ;;
    *) printf '%s\n' "$1" ;; esac
}
hp_config_matches() {
  hp_wm=$(wm density) || return 1
  hp_density=$(printf '%s\n' "$hp_wm" | sed -n 's/^Override density: //p')
  if [ -z "$hp_density" ]; then
    hp_density=$(printf '%s\n' "$hp_wm" | sed -n 's/^Physical density: //p')
  fi
  case "$hp_density" in ''|*[!0-9]*) return 1 ;; esac
  hp_density_token="$hp_density"dpi
  case "$hp_dump_config" in *" $hp_density_token "*) ;; *) return 1 ;; esac
  hp_scale=$(settings get system font_scale) || return 1
  [ "$hp_scale" != null ] || hp_scale=1
  hp_scale=$(hp_font "$hp_scale") || return 1
  hp_client_scale=$(printf '%s\n' "$hp_dump_config" | cut -d ' ' -f 1)
  hp_client_scale=$(hp_font "$hp_client_scale") || return 1
  [ "$hp_scale" = "$hp_client_scale" ]
}
hp_vendor_start() {
  [ "$(date +%s)" -lt "$hp_deadline" ] || return 1
  hp_start=$(timeout 5 am start -W -n "$hp_component" 2>&1)
  # toybox before Android 10 returns 127 plus the signal, not 124.
  case $? in 0) ;; 124|142) hp_why="$1"_timeout; return 1 ;;
    *) hp_why=$1; return 1 ;; esac
  case "$hp_start" in *'Status: ok'*) return 0 ;; *) hp_why=$1; return 1 ;; esac
}
hp_settle_vendor_display() {
  hp_why=packages_unread
  hp_packages=$(pm list packages cloud.shelly.stargate) || return 1
  hp_package=$(printf '%s\n' "$hp_packages" |
    grep -Fx 'package:cloud.shelly.stargate')
  if [ -z "$hp_package" ]; then echo skipped; return; fi
  hp_deadline=$(( $(date +%s) + 20 ))
  hp_matched=
  hp_why=vendor_not_resumed
  for hp_attempt in 1 2; do
    hp_old=$(pidof cloud.shelly.stargate)
    case "$hp_old" in *[!0-9]*) hp_why=vendor_pids; return 1 ;; esac
    hp_vendor_start vendor_start || return 1
    while [ "$(date +%s)" -lt "$hp_deadline" ]; do
      if hp_vendor_dump &&
        [ "$hp_dump_state" = 'mResumed=true mStopped=false mFinished=false' ] &&
        hp_config_matches; then hp_matched=$hp_dump_pid; break; fi
      hp_pid=$(pidof cloud.shelly.stargate)
      case "$hp_pid" in *[!0-9]*) hp_why=vendor_pids; return 1 ;; esac
      if [ -z "$hp_old" ] && [ -n "$hp_pid" ]; then hp_old=$hp_pid; fi
      if [ -n "$hp_old" ] && [ ! -d "/proc/$hp_old" ]; then break; fi
      sleep 0.2
    done
    [ -z "$hp_matched" ] || break
  done
  [ -n "$hp_matched" ] || return 1
  # Starting the app pauses the vendor whatever the home screen is. Pressing
  # HOME would not where the vendor itself is the home screen.
  hp_why=app_start
  am start -n __LAUNCH_COMPONENT__ >/dev/null || return 1
  hp_why=vendor_not_paused
  hp_paused=0
  while [ "$(date +%s)" -lt "$hp_deadline" ]; do
    if hp_vendor_dump && [ "$hp_dump_pid" = "$hp_matched" ] &&
      hp_config_matches; then
      case "$hp_dump_state" in
        'mResumed=false mStopped=true mFinished=false'|\
        'mResumed=false mStopped=false mFinished=false') hp_paused=1; break ;;
      esac
    fi
    [ -d "/proc/$hp_matched" ] || return 1
    sleep 0.2
  done
  [ "$hp_paused" = 1 ] || return 1
  hp_why=vendor_not_settled
  hp_vendor_start vendor_restart || return 1
  while [ "$(date +%s)" -lt "$hp_deadline" ]; do
    if [ ! -d "/proc/$hp_matched" ]; then echo settled; return; fi
    if hp_vendor_dump && [ "$hp_dump_pid" = "$hp_matched" ] &&
      [ "$hp_dump_state" = 'mResumed=true mStopped=false mFinished=false' ] &&
      hp_config_matches; then echo settled; return; fi
    sleep 0.2
  done
  return 1
}
""".strip()


def vendor_display_settlement_command(
    nonce: str, package_id: str, launch_component: str
) -> str:
    """Finish Shelly's pending display restart while setup still owns ADB."""
    if not re.fullmatch(r"[a-f0-9]{32}", nonce) or not is_launch_component(
        package_id, launch_component
    ):
        raise VendorResponseError
    return "\n".join(
        (
            f"echo HAPANELD_VENDOR_DISPLAY_SETTLEMENT_BEGIN:{nonce}",
            _DISPLAY_SETTLEMENT_PROGRAM.replace(
                "__LAUNCH_COMPONENT__", launch_component
            ),
            'hp_settle_vendor_display 2>/dev/null || echo "error:${hp_why:-unknown}"',
            f"echo HAPANELD_VENDOR_DISPLAY_SETTLEMENT_END:{nonce}:0",
        )
    )


#: The step a refused settlement stopped at, as the program names it.
DISPLAY_SETTLEMENT_STEPS: Final = frozenset(
    {
        "packages_unread",
        "vendor_pids",
        "vendor_start",
        "vendor_start_timeout",
        "vendor_not_resumed",
        "app_start",
        "vendor_not_paused",
        "vendor_restart",
        "vendor_restart_timeout",
        "vendor_not_settled",
    }
)


class DisplaySettlementRefused(VendorResponseError):
    """The program ran to its end and named the step it could not finish."""

    def __init__(self, step: str) -> None:
        self.step = step
        super().__init__(step)


def parse_vendor_display_settlement(lines: list[str]) -> str:
    """Only positive completion or a different vendor may accept setup."""
    if len(lines) == 1 and lines[0].startswith("error:"):
        step = lines[0].removeprefix("error:")
        if step in DISPLAY_SETTLEMENT_STEPS:
            raise DisplaySettlementRefused(step)
    if len(lines) != 1 or lines[0] not in ("settled", "skipped"):
        raise VendorResponseError
    return lines[0]
