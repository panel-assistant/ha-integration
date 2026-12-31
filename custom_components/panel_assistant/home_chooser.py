"""Make the installed build's dashboard the panel's HOME, both install paths.

``cmd package set-home-activity`` is asked first. Some firmware answers
Success and still resolves HOME to Android's chooser (Meta's Portal does): the
command only preselects the app there. On those panels the program presses
HOME, reads the chooser Android shows, and presses its Always button, but only
when the chooser's title names this app. A Portal names the app, whose
``app_name`` is not translated, so that title is matched in any language. Android
8.1 names the activity, which the app translates: only its English label is
matched. A chooser that offers another app, or has no Always button, is dismissed
and never pressed.

Nothing here decides an install. The program sets ``hp_chooser`` to what it
did, the caller prints it beside the HOME readback, and a HOME that is still not
the dashboard is reported. The browser installer's ``home-chooser.mjs`` builds
the same text, and a test compares the two by value.
"""

from __future__ import annotations

from typing import Final

from .app_identity import (
    EQUIVALENT_HOME_COMPONENTS,
    HOME_COMPONENTS,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
)
from .wire_values import is_package_name

#: What HOME resolves to now: the last line names one component, or Android's
#: chooser (``android/…ResolverActivity``) when nothing is preferred.
HOME_QUERY: Final = (
    "cmd package resolve-activity --brief "
    "-a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null"
    " | tail -n 1"
)
#: The app's ``app_name`` (not translated) by application id. Builds up to
#: 0.9.11 still carry the old name.
APP_LABELS: Final = {PACKAGE_ID: ("Panel Assistant", "ha-paneld")}
#: The dashboard activity's own English label, which Android 8.1 was seen to put
#: in the chooser's title instead of the app's.
ACTIVITY_LABEL: Final = "Home Assistant Dashboard"
#: Where the chooser's window is dumped; removed straight after it is read.
CHOOSER_DUMP: Final = "/data/local/tmp/panel-assistant-home-chooser.xml"
#: Every word the program leaves in ``hp_chooser``.
CHOOSER_OUTCOMES: Final = (
    "deferred",  # First setup has not authorized ownership yet.
    "retained",  # The external renderer keeps its valid Android HOME.
    "kept",  # HOME was already the dashboard; nothing was sent.
    "set",  # set-home-activity took.
    "tapped",  # the chooser offered this app and Always was pressed.
    "other_app",  # the chooser offered another app; nothing was pressed.
    "no_button",  # no enabled Always button was read, or none may be pressed.
    "other_home",  # HOME names another launcher outright; no chooser to press.
)

#: Every HOME candidate, one component per line among Android's other lines.
HOME_CANDIDATES_QUERY: Final = (
    "cmd package query-activities --brief "
    "-a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null"
)


def other_home_launcher(component: str) -> str | None:
    """The package ``HOME_QUERY`` named, unless it is this app or no app at all."""
    package, _, activity = component.partition("/")
    if not activity or package == PACKAGE_ID or not is_package_name(package):
        return None
    return package


_QUIET: Final = ">/dev/null 2>&1"
_ALWAYS: Final = 'resource-id="android:id/button_always"'


def home_claim_command(
    launch_component: str,
    *,
    claim_allowed: str | None = None,
    claim_stdin: int | None = None,
    press_home: bool = True,
    withdrawn: str = "deferred",
) -> str:
    """Claim HOME and set hp_chooser, rechecking optional automatic authority.

    Without ``press_home`` a chooser is left as it is: the owner may be using it.
    ``withdrawn`` is the outcome when the authority goes after HOME was pressed.
    """
    homes = "|".join(
        f"'{name}'" for name in EQUIVALENT_HOME_COMPONENTS[launch_component]
    )
    dashboard = HOME_COMPONENTS[launch_component]
    labels = "|".join(
        f"*'{label}'*"
        for label in (*APP_LABELS[launch_component.partition("/")[0]], ACTIVITY_LABEL)
    )
    # mksh closes shell-only descriptors when starting an external command.
    # Explicit stdin redirection retains the lock in each HOME command child.
    stdin = f" <&{claim_stdin}" if claim_stdin is not None else ""
    home_query = HOME_QUERY.replace("cmd ", f"cmd{stdin} ", 1)
    dump = CHOOSER_DUMP
    # The window cannot say which package Always selects (every node is
    # package="android", and another app may carry this app's label), so the
    # package manager must: every HOME candidate is this app or preinstalled,
    # and this app is among them. An unexpected line presses nothing.
    candidates = HOME_CANDIDATES_QUERY.replace("cmd ", f"cmd{stdin} ", 1)
    trusted = (
        "hp_own=0; hp_bad=0; hp_sys=$(pm list packages -s"
        f"{stdin} 2>/dev/null); "
        f'for hp_c in $({candidates} | grep -F /); do case "$hp_c" in '
        f"'{PACKAGE_ID}'/*|'{LEGACY_PACKAGE_ID}'/*) hp_own=1 ;; "
        "*[!A-Za-z0-9_.$/]*|/*) hp_bad=1 ;; "
        '*) printf \'%s\\n\' "$hp_sys" | grep -qxF "package:${hp_c%%/*}" '
        "|| hp_bad=1 ;; esac; done"
    )
    tap = (
        "input tap $(((hp_l+hp_r)/2)) $(((hp_t+hp_b)/2))"
        f"{stdin} {_QUIET}; hp_chooser=tapped; sleep 1"
    )
    if claim_allowed is not None:
        # Chooser discovery waits on Android. Re-read automatic setup intent
        # immediately before pressing Always, after those waits.
        tap = f"if {claim_allowed}; then {tap}; else hp_chooser={withdrawn}; fi"
    chooser = "; ".join(
        (
            "hp_chooser=no_button",
            f"input keyevent 3{stdin} {_QUIET}",
            "hp_ui=",
            "hp_try=0",
            'while [ "$hp_try" -lt 3 ]; do hp_try=$((hp_try+1)); sleep 1; '
            f"rm -f {dump}; uiautomator dump {dump} {_QUIET}; "
            f"hp_ui=$(tr '>' '\\n' < {dump} 2>/dev/null); rm -f {dump}; "
            f"case \"$hp_ui\" in *'{_ALWAYS}'*) break ;; esac; done",
            "hp_always=$(printf '%s\\n' \"$hp_ui\" | "
            f"grep -F '{_ALWAYS}' | grep -F 'package=\"android\"' | "
            "grep -F 'enabled=\"true\"')",
            "hp_title=$(printf '%s\\n' \"$hp_ui\" | "
            "grep -F 'resource-id=\"android:id/title\"' | "
            "grep -F 'package=\"android\"' | "
            'sed -n \'s/.* text="\\([^"]*\\)".*/\\1/p\')',
            "hp_box=$(printf '%s\\n' \"$hp_always\" | sed -n "
            "'s/.* bounds=\"\\[\\([0-9]\\{1,5\\}\\),\\([0-9]\\{1,5\\}\\)\\]"
            "\\[\\([0-9]\\{1,5\\}\\),\\([0-9]\\{1,5\\}\\)\\]\".*/\\1 \\2 \\3 \\4/p')",
            # One Always button and one title, or nothing is pressed.
            "case \"$hp_always$hp_title$hp_box\" in *'\n'*) hp_always= ;; esac",
            'if [ -n "$hp_always" ] && [ -n "$hp_box" ]; then '
            f'case "$hp_title" in {labels}) {trusted}; '
            'if [ "$hp_own$hp_bad" != 10 ]; then hp_chooser=other_app; else '
            "hp_l=${hp_box%% *}; hp_box=${hp_box#* }; hp_t=${hp_box%% *}; "
            "hp_box=${hp_box#* }; hp_r=${hp_box%% *}; hp_b=${hp_box#* }; "
            'if [ "$hp_r" -gt "$hp_l" ] && [ "$hp_b" -gt "$hp_t" ]; then '
            f"{tap}; fi; fi ;; "
            "*) hp_chooser=other_app ;; esac; fi",
            # Always opens the dashboard itself. Otherwise the chooser is
            # dismissed, which returns the panel to the app it showed before;
            # starting the app stays the caller's choice (an update never does).
            'if [ "$hp_chooser" != tapped ]; then '
            'case "$hp_ui" in *\'resource-id="android:id/button_\'*) '
            f"input keyevent 4{stdin} {_QUIET} ;; esac; fi",
        )
    )
    if not press_home:
        chooser = "hp_chooser=no_button"
    # Android's package shell command receives stdin across Binder. A deferred
    # caller supplies its lock descriptor so remote completion retains custody
    # even if the local cmd process exits before the service finishes.
    claim = (
        f"cmd package set-home-activity {dashboard}{stdin} {_QUIET}; "
        f'case "$({home_query})" in {homes}) hp_chooser=set ;; '
        f"android/*) {chooser} ;; "
        "*) hp_chooser=other_home ;; esac"
    )
    if claim_allowed is not None:
        claim = f"if {claim_allowed}; then {claim}; else hp_chooser=deferred; fi"
    return f'case "$({home_query})" in {homes}) hp_chooser=kept ;; *) {claim} ;; esac'
