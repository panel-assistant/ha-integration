"""Hand an install the ADB shell may not make to the panel's own Files app.

Tuya's TPA10 firmware 3.6.023 refuses every install the ADB shell starts, while
Android's Files app may still install one after the owner taps it.
"""

from __future__ import annotations

#: What the vendor's package manager answers instead of installing.
SHELL_REFUSAL = "SHELL Not Allowed"
#: One name of our own, so a leftover copy is always ours to replace or remove.
FILES_APK = "/sdcard/Download/panel-assistant-setup.apk"
_FILES_APP = "com.android.documentsui"
_INSTALL_OP = f"{_FILES_APP} REQUEST_INSTALL_PACKAGES"
#: Written before the copy, so cleanup touches nothing on a panel this never ran
#: on; not empty once the Files app's permission is ours to take back.
_RECORD = "/data/local/tmp/ha-paneld-files-install"


def open_files_install(remote_apk: str, apk_sha256: str) -> str:
    """Copy the staged APK to Download, let the Files app install, and open it.

    Android can name a missing Files app in its text without failing the command.
    """
    return (
        f"if : >> {_RECORD} && cp {remote_apk} {FILES_APK} && "
        f"[ \"$(sha256sum {FILES_APK})\" = '{apk_sha256}  {FILES_APK}' ] && "
        f"{{ appops get {_INSTALL_OP} | grep -q ': allow' || "
        f"{{ echo given >> {_RECORD} && appops set {_INSTALL_OP} allow; }}; }} && "
        "input keyevent KEYCODE_WAKEUP; then "
        f"hp_files=$(am start -n {_FILES_APP}/.files.FilesActivity 2>&1); "
        'hp_opened=$?; echo "$hp_files"; '
        'case "$hp_files" in *Error*) false ;; *) [ "$hp_opened" -eq 0 ] ;; esac; '
        "else false; fi"
    )


def clear_files_install() -> str:
    """Remove the copy and take back only a permission this installer gave.

    Best effort: it never fails the cleanup or install it runs in, and the
    record stays until both are done, so the next cleanup tries again.
    """
    return (
        f"{{ if [ -e {_RECORD} ]; then rm -f {FILES_APK}; "
        f"if [ -s {_RECORD} ]; then appops set {_INSTALL_OP} default; fi && "
        f"[ ! -e {FILES_APK} ] && rm -f {_RECORD}; fi; }} "
        ">/dev/null 2>&1"
    )
